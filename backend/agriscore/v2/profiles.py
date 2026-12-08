"""
Profils de cultures d'AgriScore v2 — critères FAO par facteur.

⚠️ TOUS LES SEUILS CI-DESSOUS SONT DES HYPOTHÈSES DE TRAVAIL (``valide=False``).
Ils s'inspirent du cadre FAO d'évaluation des terres (classes S1/S2/S3/N par
facteur limitant) mais n'ont été validés par aucun agronome. Le moteur les
signale dans ``seuils_non_valides`` de chaque résultat. Valider un seuil =
passer son ``valide`` à True et incrémenter ``PROFIL_VERSION``.

Modèle : un critère numérique est une liste de *bandes* ``(classe, min, max)``
fermées. Une valeur prend la MEILLEURE classe parmi les bandes qui la
contiennent, ``N`` si aucune. Cela couvre les facteurs croissants (profondeur),
décroissants (pente, salinité) et à optimum central (pluie, pH).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from agriscore.v2.schemas import Aptitude

S1, S2, S3, N = Aptitude.S1, Aptitude.S2, Aptitude.S3, Aptitude.N
INF = math.inf

PROFIL_VERSION = "profils-2026-12-04-hypotheses"

#: Facteurs évalués par le moteur (clé dans EntreeParcelle.observations).
PROFONDEUR = "profondeur_sol_cm"
TEXTURE = "texture_sol"
PENTE = "pente_pct"
SALINITE = "salinite_ece_dsm"      # ECe (extrait de pâte saturée) uniquement
PLUVIO = "pluviometrie_mm"         # cumul annuel moyen
PH = "ph_eau"

FACTEURS = (PROFONDEUR, TEXTURE, PENTE, SALINITE, PLUVIO, PH)

Bande = tuple[Aptitude, float, float]

_DOMAINE_PH = (0.0, 14.0)


@dataclass(frozen=True)
class CritereNumerique:
    bandes: tuple[Bande, ...]
    #: Domaine physique (bornes incluses). Une valeur hors domaine est une
    #: saisie invalide (ValueError), jamais une classe N.
    domaine: tuple[float, float] = (0.0, INF)
    valide: bool = False

    def valider(self, x: float) -> None:
        mini, maxi = self.domaine
        if not mini <= x <= maxi:
            raise ValueError(f"valeur {x:g} hors du domaine physique [{mini:g}, {maxi:g}]")

    def classer(self, x: float) -> Aptitude:
        self.valider(x)
        classes = [c for c, lo, hi in self.bandes if lo <= x <= hi]
        return min(classes) if classes else N

    def classer_intervalle(self, a: float, b: float) -> tuple[Aptitude, Aptitude]:
        """(plancher, plafond) sur [a, b] : pire et meilleure classe atteintes.

        L'intervalle est d'abord ramené au domaine physique : une marge
        d'erreur qui déborde (pente 1 ± 2 %) ne crée pas de valeur impossible.
        """
        mini, maxi = self.domaine
        a, b = max(a, mini), min(b, maxi)
        points = {a, b}
        for _, lo, hi in self.bandes:
            for borne in (lo, hi):
                if a < borne < b:
                    eps = 1e-9 * max(1.0, abs(borne))
                    points.update({borne, borne - eps, borne + eps})
        classes = [self.classer(p) for p in points]
        return max(classes), min(classes)

    def plage(self, classe: Aptitude) -> tuple[float, float] | None:
        """Étendue (min, max) des bandes d'une classe, ``None`` si absente."""
        bornes = [(lo, hi) for c, lo, hi in self.bandes if c == classe]
        if not bornes:
            return None
        return min(lo for lo, _ in bornes), max(hi for _, hi in bornes)


@dataclass(frozen=True)
class CritereCategoriel:
    """Catégories reconnues → classe. Une catégorie inconnue est une saisie
    invalide (ValueError), jamais une classe N."""

    classes: Mapping[str, Aptitude]
    valide: bool = False

    def normaliser(self, x: str) -> str:
        cle = x.strip().lower()
        if cle not in self.classes:
            raise ValueError(
                f"catégorie inconnue : {x!r} (attendu : {', '.join(sorted(self.classes))})"
            )
        return cle

    def classer(self, x: str) -> Aptitude:
        return self.classes[self.normaliser(x)]


Critere = CritereNumerique | CritereCategoriel


@dataclass(frozen=True)
class ProfilCulture:
    code: str
    nom: str
    criteres: Mapping[str, Critere]
    #: Culture conduite normalement en irrigué : la pluie seule ne suffit pas.
    irrigation_attendue: bool = False
    #: Dotation brute couvrant le besoin SANS compter la pluie (m³/ha/an).
    #: Hypothèse conservatrice : un volume ≥ à ce seuil rend l'eau non limitante.
    besoin_irrigation_m3_ha_an: float = INF
    #: ECw maximale (dS/m) de l'eau d'irrigation sans perte notable.
    ecw_max_dsm: float = 0.0
    notes: str = ""
    sources: tuple[str, ...] = field(default=("hypothèse de travail — à valider par un agronome",))


def _croissant(s1: float, s2: float, s3: float) -> CritereNumerique:
    """Plus c'est grand, mieux c'est (ex. profondeur ≥ s1 → S1)."""
    return CritereNumerique(((S1, s1, INF), (S2, s2, s1), (S3, s3, s2)))


def _decroissant(s1: float, s2: float, s3: float) -> CritereNumerique:
    """Plus c'est petit, mieux c'est (ex. pente ≤ s1 → S1)."""
    return CritereNumerique(((S1, 0.0, s1), (S2, s1, s2), (S3, s2, s3)))


def _optimum(
    s1: tuple[float, float], s2: tuple[float, float], s3: tuple[float, float],
    domaine: tuple[float, float] = (0.0, INF),
) -> CritereNumerique:
    """Optimum central : s1 ⊂ s2 ⊂ s3, chacun (min, max)."""
    return CritereNumerique(((S1, *s1), (S2, *s2), (S3, *s3)), domaine=domaine)


def _texture(**classes: Aptitude) -> CritereCategoriel:
    return CritereCategoriel(MappingProxyType(classes))


_PROFILS = (
    ProfilCulture(
        code="ble_dur", nom="Blé dur (bour)",
        besoin_irrigation_m3_ha_an=2000, ecw_max_dsm=3.8,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(60, 40, 25),
            TEXTURE: _texture(franc=S1, limoneux=S1, argileux=S1, sableux=S3),
            PENTE: _decroissant(8, 16, 30),
            SALINITE: _decroissant(4, 6, 10),
            PLUVIO: _optimum((400, 800), (300, 1000), (250, 1200)),
            PH: _optimum((6.0, 8.0), (5.5, 8.5), (5.0, 9.0), domaine=_DOMAINE_PH),
        }),
    ),
    ProfilCulture(
        code="orge", nom="Orge (bour)",
        besoin_irrigation_m3_ha_an=1500, ecw_max_dsm=5.3,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(50, 30, 20),
            TEXTURE: _texture(franc=S1, limoneux=S1, argileux=S2, sableux=S2),
            PENTE: _decroissant(8, 16, 30),
            SALINITE: _decroissant(6, 10, 14),
            PLUVIO: _optimum((300, 700), (220, 900), (180, 1100)),
            PH: _optimum((6.0, 8.5), (5.5, 8.8), (5.0, 9.2), domaine=_DOMAINE_PH),
        }),
    ),
    ProfilCulture(
        code="olivier", nom="Olivier",
        besoin_irrigation_m3_ha_an=4000, ecw_max_dsm=2.7,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(100, 60, 40),
            TEXTURE: _texture(franc=S1, limoneux=S1, argileux=S2, sableux=S2),
            PENTE: _decroissant(15, 25, 45),
            SALINITE: _decroissant(4, 6, 8),
            PLUVIO: _optimum((450, 800), (300, 1000), (200, 1200)),
            PH: _optimum((6.5, 8.5), (6.0, 8.8), (5.5, 9.0), domaine=_DOMAINE_PH),
        }),
    ),
    ProfilCulture(
        code="amandier", nom="Amandier",
        besoin_irrigation_m3_ha_an=5000, ecw_max_dsm=1.0,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(100, 70, 50),
            TEXTURE: _texture(franc=S1, limoneux=S1, sableux=S1, argileux=S3),
            PENTE: _decroissant(15, 25, 40),
            SALINITE: _decroissant(1.5, 3, 5),
            PLUVIO: _optimum((400, 700), (300, 900), (200, 1100)),
            PH: _optimum((6.5, 8.0), (6.0, 8.5), (5.5, 8.8), domaine=_DOMAINE_PH),
        }),
    ),
    ProfilCulture(
        code="agrumes", nom="Agrumes",
        besoin_irrigation_m3_ha_an=8000, ecw_max_dsm=1.1,
        irrigation_attendue=True,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(100, 75, 50),
            TEXTURE: _texture(franc=S1, limoneux=S1, sableux=S2, argileux=S3),
            PENTE: _decroissant(8, 15, 25),
            SALINITE: _decroissant(1.7, 3, 5),
            PLUVIO: _optimum((1000, 2000), (800, 2500), (600, 3000)),
            PH: _optimum((6.0, 7.5), (5.5, 8.0), (5.0, 8.5), domaine=_DOMAINE_PH),
        }),
    ),
    ProfilCulture(
        code="tomate", nom="Tomate (maraîchage)",
        besoin_irrigation_m3_ha_an=6000, ecw_max_dsm=1.7,
        irrigation_attendue=True,
        criteres=MappingProxyType({
            PROFONDEUR: _croissant(60, 40, 25),
            TEXTURE: _texture(franc=S1, limoneux=S1, sableux=S1, argileux=S2),
            PENTE: _decroissant(5, 10, 20),
            SALINITE: _decroissant(2.5, 4, 7),
            PLUVIO: _optimum((900, 1500), (700, 2000), (500, 2500)),
            PH: _optimum((6.0, 7.5), (5.5, 8.0), (5.0, 8.5), domaine=_DOMAINE_PH),
        }),
    ),
)

PROFILS: Mapping[str, ProfilCulture] = MappingProxyType({p.code: p for p in _PROFILS})


def profil(code: str) -> ProfilCulture:
    try:
        return PROFILS[code]
    except KeyError:
        raise ValueError(f"culture inconnue : {code!r} (attendu : {', '.join(PROFILS)})") from None
