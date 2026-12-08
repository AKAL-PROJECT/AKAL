"""
Collecte automatique des données d'une parcelle pour AgriScore v2.

AKAL renseigne lui-même ce qu'il peut, à partir des sources DÉJÀ intégrées au
pipeline v1 (agriscore.agents) — aucune nouvelle API, aucun nouveau service :

    ==================  ===============================  ======================
    Facteur v2          Agent réutilisé                  Source
    ==================  ===============================  ======================
    ph_eau              AgentSolIsda  (``ph_eau``)       iSDAsoil, 30 m
                        puis AgentSolReel (secours)      SoilGrids 2.0, 250 m
    texture_sol         AgentSolIsda  (``type_sol``)     iSDAsoil, 30 m
                        puis AgentSolReel (secours)      SoilGrids 2.0, 250 m
    profondeur_sol_cm   AgentSolIsda                     iSDAsoil, 30 m
    pluviometrie_mm     AgentClimatChirps                CHIRPS v3, ≈ 5 km
    pente_pct           AgentTopoCopernicus              Copernicus DEM GLO-30
    ==================  ===============================  ======================

Quand deux sources fournissent le même facteur, la première de ``SOURCES``
qui renvoie une valeur l'emporte ; les suivantes ne servent qu'en secours.

Qualification (aucune donnée n'est présentée plus solide qu'elle n'est) :

* Toute valeur collectée est ``estime`` : un modèle ou un raster, pas une
  mesure sur la parcelle. Le moteur applique alors sa marge forfaitaire.
  La ``confiance`` des agents v1 n'est PAS convertie en incertitude ±u :
  ce serait inventer une marge d'erreur. Seule exception : un écart-type
  PUBLIÉ par le producteur de la donnée (iSDAsoil) devient ``incertitude``
  (± 1 écart-type) ; le moteur retient alors la plus large des deux marges.
* Une valeur n'est utilisée que si la LOCALISATION de la parcelle est assez
  précise pour la source. Les annonces importées n'ont souvent que le
  centre de leur commune (``metadata.geoloc_precision = "commune"``) : un
  sol ou une pente lus en ce point ne décrivent pas la parcelle, ils sont
  donc écartés ; seule la pluie (maille ≈ 11 km) reste exploitable.
* Interrupteur admin v1 (``ConfigurationAgriScore.actif``) décoché ⇒ aucune
  API appelée. Les agents SIMULÉS de la v1 ne sont jamais utilisés ici :
  leurs valeurs fixes seraient des données inventées.
* Source en panne ⇒ facteur laissé ``inconnu`` (fail-open des agents v1),
  avec une note.

Les collectes réussies sont mises en cache par les agents v1 (Redis, 30 j par
coordonnées arrondies) : réévaluer une parcelle ne retape pas les API.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from agriscore.agents import AgentSolReel
from agriscore.agents.climat_chirps import AgentClimatChirps
from agriscore.agents.topo_copernicus import AgentTopoCopernicus
from agriscore.agents.base import Agent
from agriscore.agents.sol_isda import AgentSolIsda
from agriscore.v2 import Observation, StatutPreuve
from agriscore.v2.profiles import PENTE, PH, PLUVIO, PROFONDEUR, TEXTURE

#: Précision de la localisation d'une parcelle, de la meilleure à la pire.
PRECISION_PARCELLE = 'parcelle'   # point posé lors du dépôt de l'annonce
PRECISION_COMMUNE = 'commune'     # centre de la commune (annonce importée)
PRECISION_REGION = 'region'       # centre de la région (annonce importée)
PRECISION_ABSENTE = 'absente'     # aucune coordonnée

_RANG = {PRECISION_PARCELLE: 0, PRECISION_COMMUNE: 1, PRECISION_REGION: 2, PRECISION_ABSENTE: 3}

LIBELLE_PRECISION = {
    PRECISION_PARCELLE: "position de la parcelle indiquée dans l'annonce",
    PRECISION_COMMUNE: "centre de la commune (position exacte de la parcelle inconnue)",
    PRECISION_REGION: "centre de la région (position exacte de la parcelle inconnue)",
    PRECISION_ABSENTE: "aucune position connue",
}


@dataclass(frozen=True)
class SourceAutomatique:
    """Une source exploitée automatiquement, décrite pour l'utilisateur."""

    code: str
    #: Libellé stable, posé dans ``Observation.source`` (et donc persisté).
    libelle: str
    fournisseur: str
    nature: str
    resolution: str
    periode: str
    limites: str
    conditions: str
    #: Précision de localisation la plus grossière acceptable pour cette source.
    precision_max: str
    #: facteur v2 → (clé dans AgentResult.valeurs, unité)
    facteurs: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: facteur v2 → clé de l'écart-type PUBLIÉ par la source (devient ``incertitude``).
    incertitudes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            'code': self.code,
            'libelle': self.libelle,
            'fournisseur': self.fournisseur,
            'nature': self.nature,
            'resolution': self.resolution,
            'periode': self.periode,
            'limites': self.limites,
            'conditions': self.conditions,
            'statut_attribue': StatutPreuve.ESTIME.value,
            'precision_requise': self.precision_max,
            'facteurs': sorted(self.facteurs),
        }


SOURCES: tuple[SourceAutomatique, ...] = (
    SourceAutomatique(
        code='isdasoil',
        libelle='iSDAsoil v1 (iSDA)',
        fournisseur='iSDA — Innovative Solutions for Decision Agriculture',
        nature="Carte des sols d'Afrique produite par apprentissage automatique",
        resolution='maille de 30 m',
        periode='prédictions 2001–2017 ; horizon 0–20 cm pour le pH et la texture',
        limites=(
            "Prédiction d'un modèle, pas une analyse de la parcelle ; qualité au Maroc non "
            "documentée (échantillons d'entraînement surtout subsahariens). La profondeur est "
            "celle de la roche, plafonnée à 200 cm ; les affleurements rocheux sont masqués. "
            "Le type de sol est ramené des 12 classes USDA aux 4 catégories du moteur."
        ),
        conditions=(
            "Gratuit, sans clé, licence CC BY 4.0 (attribution). Fichiers publics lus "
            "localement ou à distance, sans API."
        ),
        precision_max=PRECISION_PARCELLE,
        facteurs={
            PH: ('ph_eau', 'pH'),
            TEXTURE: ('type_sol', ''),
            PROFONDEUR: ('profondeur_sol_cm', 'cm'),
        },
        incertitudes={PH: 'ph_eau_ecart_type', PROFONDEUR: 'profondeur_sol_ecart_type'},
    ),
    SourceAutomatique(
        code='soilgrids',
        libelle='SoilGrids 2.0 (ISRIC)',
        fournisseur='ISRIC — World Soil Information',
        nature="Carte mondiale des sols produite par un modèle statistique",
        resolution='maille de 250 m',
        periode='carte publiée en 2020 ; horizon 0–5 cm',
        limites=(
            "Prédiction d'un modèle, pas une analyse de la parcelle ; seule la couche de "
            "surface (0–5 cm) est lue. Le type de sol est déduit des taux d'argile, de sable "
            "et de limon par une règle simplifiée."
        ),
        conditions=(
            "Gratuit, sans clé, licence CC BY 4.0 (attribution). API en version bêta, "
            "sans garantie de disponibilité, usage raisonnable limité à 5 requêtes/minute."
        ),
        precision_max=PRECISION_PARCELLE,
        facteurs={PH: ('ph_eau', 'pH'), TEXTURE: ('type_sol', '')},
    ),
    SourceAutomatique(
        code='chirps',
        libelle='CHIRPS v3 (Climate Hazards Center, UCSB)',
        fournisseur='Climate Hazards Center — University of California, Santa Barbara',
        nature='Pluie estimée par satellite et recalée sur des pluviomètres au sol',
        resolution='maille de 0,05° (≈ 5 km)',
        periode='moyenne annuelle 1991–2020 (au moins 25 années lues)',
        limites=(
            "Valeur moyenne d'une maille d'environ 5 km : les variations locales "
            "(relief, vallée) ne sont pas captées. Estimation, pas un relevé de pluviomètre."
        ),
        conditions=(
            "Gratuit, sans clé, domaine public / CC BY 4.0 (doi:10.15780/G2JQ0P). "
            "Fichiers annuels publics lus à distance, sans API ; usage commercial permis."
        ),
        precision_max=PRECISION_COMMUNE,
        facteurs={PLUVIO: ('pluviometrie_mm', 'mm')},
    ),
    SourceAutomatique(
        code='copdem30',
        libelle='Copernicus DEM GLO-30',
        fournisseur='Copernicus (ESA / Airbus), fichiers publics AWS Open Data',
        nature="Modèle numérique de terrain (altitude mesurée par satellite)",
        resolution='maille de 30 m ; pente calculée sur ± 90 m',
        periode='relevé satellite 2011–2015',
        limites=(
            "Pente moyenne sur environ 180 m : les ruptures de pente à l'intérieur "
            "de la parcelle ne sont pas visibles. Surface (bâtiments, arbres) et non sol nu."
        ),
        conditions=(
            "Gratuit, sans clé, licence Copernicus DEM (usage commercial autorisé avec "
            "attribution « © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH "
            "2014-2018 provided under COPERNICUS by the European Union and ESA »)."
        ),
        precision_max=PRECISION_PARCELLE,
        facteurs={PENTE: ('pente_pct', '%')},
    ),
)

#: Agent v1 réutilisé pour chaque source (fabriques, pour pouvoir les remplacer en test).
AGENTS: dict[str, Callable[[], Agent]] = {
    'isdasoil': AgentSolIsda,
    'soilgrids': AgentSolReel,
    'chirps': AgentClimatChirps,
    'copdem30': AgentTopoCopernicus,
}

#: Facteurs pour lesquels AKAL ne dispose aujourd'hui d'AUCUNE source automatique.
FACTEURS_SANS_SOURCE = {
    'salinite_ece_dsm': "Aucune source intégrée ne fournit la salinité du sol (ECe).",
    'eau_volume_m3_ha_an': "Le volume d'eau mobilisable ne se lit dans aucune base publique.",
    'ecw_irrigation_dsm': "La salinité de l'eau d'irrigation demande une analyse.",
    'jours_gel_printemps': "Non calculé : la période de floraison à retenir par culture reste à définir.",
}


@dataclass
class Collecte:
    observations: dict[str, Observation] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    precision: str = PRECISION_ABSENTE


#: Précisions déclarées dans ``Parcelle.metadata['geoloc_precision']`` qui ne
#: désignent AUCUNE position réelle : jamais de collecte (2026-12-08).
PRECISIONS_FICTIVES = frozenset({'synthetic_demo'})


def precision_localisation(parcelle) -> str:
    """Précision de la position, au plus prudent.

    Pas de précision déclarée (dépôt d'un vendeur, position saisie sur la
    carte) ⇒ parcelle. Une précision déclarée INCONNUE (``fichier``,
    ``demo:…``) n'est jamais traitée comme précise (correctif du
    2026-12-08) : elle ramène à la région. Parcelle de démonstration ou
    précision fictive ⇒ aucune position réelle.
    """
    if getattr(parcelle, 'is_demo', False):
        return PRECISION_ABSENTE
    if parcelle.latitude is None or parcelle.longitude is None:
        return PRECISION_ABSENTE
    declaree = (parcelle.metadata or {}).get('geoloc_precision')
    if declaree is None:
        return PRECISION_PARCELLE
    declaree = str(declaree)
    if declaree in PRECISIONS_FICTIVES or declaree.startswith('demo'):
        return PRECISION_ABSENTE
    if declaree == 'commune':
        return PRECISION_COMMUNE
    return PRECISION_REGION


def _pipeline_actif() -> bool:
    from agriscore.models import ConfigurationAgriScore

    return ConfigurationAgriScore.pipeline_actif()


def collecter(parcelle, sources: Sequence[SourceAutomatique] = SOURCES) -> Collecte:
    """Observations ``estime`` tirées des sources automatiques, avec notes."""
    collecte = Collecte(precision=precision_localisation(parcelle))

    if getattr(parcelle, 'is_demo', False):
        collecte.notes.append(
            "Parcelle de démonstration fictive : aucune collecte réelle n'est effectuée "
            "sur ses coordonnées inventées."
        )
        return collecte
    if collecte.precision == PRECISION_ABSENTE:
        collecte.notes.append(
            "Collecte automatique impossible : la parcelle n'a pas de position connue."
        )
        return collecte
    if not _pipeline_actif():
        collecte.notes.append(
            "Collecte automatique désactivée par l'administration (interrupteur AgriScore) : "
            "aucune source externe interrogée."
        )
        return collecte

    if collecte.precision != PRECISION_PARCELLE:
        collecte.notes.append(
            f"Localisation approximative : {LIBELLE_PRECISION[collecte.precision]}."
        )

    retenues = []
    for source in sources:
        if _RANG[collecte.precision] > _RANG[source.precision_max]:
            noms = ', '.join(sorted(source.facteurs))
            collecte.notes.append(
                f"{source.libelle} non utilisé ({noms}) : position trop imprécise pour cette source."
            )
            continue
        retenues.append(source)
    if not retenues:
        return collecte

    lat, lon = float(parcelle.latitude), float(parcelle.longitude)
    with ThreadPoolExecutor(max_workers=len(retenues)) as executor:
        resultats = list(executor.map(lambda s: AGENTS[s.code]().collecter(lat, lon), retenues))

    suffixe = '' if collecte.precision == PRECISION_PARCELLE else ' — centre de la commune'
    deja_tentes: set[str] = set()  # facteurs qu'une source prioritaire devait fournir
    for source, resultat in zip(retenues, resultats):
        if resultat.statut != 'ok':
            collecte.notes.append(
                f"{source.libelle} sans valeur exploitable (source indisponible ou zone non "
                f"couverte) : {', '.join(sorted(source.facteurs))}."
            )
            deja_tentes.update(source.facteurs)
            continue
        for remarque in resultat.valeurs.get('remarques') or ():
            collecte.notes.append(f"{source.libelle} : {remarque}.")
        for facteur, (cle, unite) in source.facteurs.items():
            if facteur in collecte.observations:
                continue  # déjà fourni par une source prioritaire
            valeur = resultat.valeurs.get(cle)
            if valeur is None or isinstance(valeur, bool):
                collecte.notes.append(f"{source.libelle} : {facteur} absent de la réponse.")
                continue
            incertitude = resultat.valeurs.get(source.incertitudes.get(facteur, ''))
            if isinstance(incertitude, bool) or not isinstance(incertitude, (int, float)):
                incertitude = None
            try:
                collecte.observations[facteur] = Observation(
                    valeur=valeur,
                    statut=StatutPreuve.ESTIME,
                    source=source.libelle + suffixe,
                    unite=unite,
                    incertitude=incertitude,
                    date=resultat.date_collecte,
                )
            except (TypeError, ValueError):
                collecte.notes.append(f"{source.libelle} : {facteur} illisible.")
                continue
            if facteur in deja_tentes:
                collecte.notes.append(f"{facteur} : {source.libelle} utilisé en secours.")
        deja_tentes.update(source.facteurs)

    manquants = sorted({f for s in retenues for f in s.facteurs} - set(collecte.observations))
    if manquants:
        collecte.notes.append(
            f"Aucune source automatique n'a fourni : {', '.join(manquants)} — laissé(s) inconnu(s)."
        )
    return collecte
