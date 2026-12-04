"""
Structures d'entrée/sortie d'AgriScore v2 — objets valeur immuables.

Aucune dépendance Django : le moteur se teste et se rejoue sans base.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from enum import Enum, IntEnum
from typing import Any

MOTEUR_VERSION = "agriscore-v2.0.0-dev"


class Aptitude(IntEnum):
    """Classes FAO d'aptitude. Plus la valeur est grande, plus c'est défavorable :
    l'agrégation par facteur limitant est donc un simple ``max``."""

    S1 = 0  # très apte
    S2 = 1  # moyennement apte
    S3 = 2  # marginalement apte
    N = 3   # inapte

    def degrader(self, crans: int) -> "Aptitude":
        return Aptitude(min(Aptitude.N, self + crans))

    def ameliorer(self, crans: int) -> "Aptitude":
        return Aptitude(max(Aptitude.S1, self - crans))


class StatutPreuve(str, Enum):
    """Fiabilité d'une observation, du plus au moins solide."""

    VERIFIE = "verifie"    # contrôlé par un tiers (labo agréé, agronome AKAL)
    MESURE = "mesure"      # mesure instrumentale (analyse, relevé GPS/DEM)
    OBSERVE = "observe"    # constat visuel terrain
    ESTIME = "estime"      # estimation par modèle / raster (iSDAsoil, CHIRPS…)
    DECLARE = "declare"    # déclaration du vendeur, non contrôlée
    INCONNU = "inconnu"    # aucune donnée


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    """Une donnée d'entrée et sa provenance.

    ``incertitude`` (optionnelle) : demi-largeur absolue de l'intervalle de
    confiance, dans l'unité de ``valeur`` (ex. pente 7 ± 2 %). Si elle est
    fournie, elle prime sur la marge forfaitaire liée au statut.
    """

    valeur: float | str | bool | None
    statut: StatutPreuve
    source: str = ""
    unite: str = ""
    incertitude: float | None = None
    date: str | None = None  # ISO 8601

    def __post_init__(self) -> None:
        if not isinstance(self.statut, StatutPreuve):
            raise TypeError("statut doit être un StatutPreuve")
        if self.valeur is None and self.statut is not StatutPreuve.INCONNU:
            raise ValueError("valeur None impose statut INCONNU")
        if self.valeur is not None and self.statut is StatutPreuve.INCONNU:
            raise ValueError("statut INCONNU impose valeur None")
        if self.valeur is not None and not isinstance(self.valeur, (bool, int, float, str)):
            raise TypeError(f"type de valeur non supporté : {type(self.valeur).__name__}")
        if isinstance(self.valeur, float) and (math.isnan(self.valeur) or math.isinf(self.valeur)):
            raise ValueError("valeur doit être finie")
        if isinstance(self.valeur, str) and not self.valeur.strip():
            raise ValueError("valeur texte vide")
        if self.incertitude is not None:
            if isinstance(self.incertitude, bool) or not isinstance(self.incertitude, (int, float)):
                raise TypeError("incertitude doit être un nombre")
            if not math.isfinite(self.incertitude) or self.incertitude < 0:
                raise ValueError("incertitude doit être un nombre fini >= 0")
            if not isinstance(self.valeur, (int, float)) or isinstance(self.valeur, bool):
                raise ValueError("incertitude réservée aux valeurs numériques")

    @classmethod
    def inconnue(cls) -> "Observation":
        return cls(valeur=None, statut=StatutPreuve.INCONNU)

    @property
    def est_connue(self) -> bool:
        return self.statut is not StatutPreuve.INCONNU


@dataclass(frozen=True, slots=True, kw_only=True)
class ResultatFacteur:
    """Évaluation d'un facteur pour une culture, après prise en compte de la preuve."""

    nom: str
    plancher: Aptitude   # pire classe plausible
    plafond: Aptitude    # meilleure classe plausible
    statut: StatutPreuve
    valeur: Any = None
    raison: str = ""
    seuil_valide: bool = False  # False = seuil encore hypothèse de travail

    def __post_init__(self) -> None:
        if self.plafond > self.plancher:
            raise ValueError(f"{self.nom} : plafond plus défavorable que le plancher")

    @property
    def est_certain(self) -> bool:
        return self.plancher == self.plafond


@dataclass(frozen=True, slots=True, kw_only=True)
class Risque:
    """Alerte indépendante de l'aptitude : n'influence jamais la classe."""

    code: str
    niveau: str  # "info" | "attention" | "eleve"
    message: str
    facteur: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class EntreeParcelle:
    """Observations disponibles pour une parcelle, indexées par facteur."""

    observations: dict[str, Observation] = field(default_factory=dict)
    parcelle_id: str | None = None

    def get(self, facteur: str) -> Observation:
        return self.observations.get(facteur) or Observation.inconnue()


@dataclass(frozen=True, slots=True, kw_only=True)
class ResultatAgriScoreV2:
    """Résultat persistable (sérialisable JSON) d'une évaluation."""

    moteur_version: str
    profil_version: str
    culture: str
    plancher: Aptitude
    plafond: Aptitude
    facteurs_limitants: tuple[str, ...]    # fixent le plafond (limite certaine)
    facteurs_incertains: tuple[str, ...]   # tirent le plancher sous le plafond
    facteurs: tuple[ResultatFacteur, ...]
    risques: tuple[Risque, ...]
    donnees_utilisees: dict[str, Observation]
    seuils_non_valides: tuple[str, ...]
    parcelle_id: str | None = None

    @property
    def conditionnel(self) -> bool:
        return self.plancher != self.plafond

    @property
    def classe(self) -> Aptitude | None:
        """Classe définitive, ou ``None`` si l'aptitude reste une fourchette."""
        return None if self.conditionnel else self.plancher

    def to_dict(self) -> dict[str, Any]:
        def obs(o: Observation) -> dict[str, Any]:
            d = asdict(o)
            d["statut"] = o.statut.value
            return d

        donnees = {
            "moteur_version": self.moteur_version,
            "profil_version": self.profil_version,
            "parcelle_id": self.parcelle_id,
            "culture": self.culture,
            "classe": self.classe.name if self.classe is not None else None,
            "plancher": self.plancher.name,
            "plafond": self.plafond.name,
            "conditionnel": self.conditionnel,
            "facteurs_limitants": list(self.facteurs_limitants),
            "facteurs_incertains": list(self.facteurs_incertains),
            "facteurs": [
                {
                    "nom": f.nom,
                    "plancher": f.plancher.name,
                    "plafond": f.plafond.name,
                    "statut": f.statut.value,
                    "valeur": f.valeur,
                    "raison": f.raison,
                    "seuil_valide": f.seuil_valide,
                }
                for f in self.facteurs
            ],
            "risques": [asdict(r) for r in self.risques],
            "donnees_utilisees": {k: obs(v) for k, v in self.donnees_utilisees.items()},
            "seuils_non_valides": list(self.seuils_non_valides),
        }
        return json.loads(json.dumps(donnees))  # garantit du JSON pur
