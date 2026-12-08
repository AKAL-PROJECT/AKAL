"""
Agents SYNTHÉTIQUES — parcelles de démonstration uniquement (2026-12-08).

Construisent, à partir des observations fictives d'une parcelle de démo
(fichier versionné ``agriscore_v2/demo/profils_demo.json``), cinq agents en
mode ``simule`` qui renvoient ces valeurs telles quelles, sans aucun appel
réseau ni lecture de fichier : le Passeport v1 d'une parcelle de démonstration
est calculé par les MÊMES fonctions de score et d'agrégation que les autres,
sur des données explicitement fictives. Pas de cache (valeurs déterministes).

Une dimension absente des observations produit un résultat ``indisponible``
(jamais une valeur par défaut).
"""

from __future__ import annotations

from collections.abc import Mapping

from agriscore.agents.base import AgentSimule

SOURCE_SYNTHETIQUE = "synthetic_demo — données fictives de démonstration"
NATURE_SYNTHETIQUE = "donnée fictive (parcelle de démonstration)"
DIMENSIONS_V1 = ("sol", "climat", "ndvi", "topo", "acces")


class AgentSynthetique(AgentSimule):
    source = SOURCE_SYNTHETIQUE
    nature = NATURE_SYNTHETIQUE
    zone_tampon_m = 0

    def __init__(self, dimension: str, valeurs: Mapping | None, confiance: float | None) -> None:
        self.dimension = dimension
        self._valeurs = dict(valeurs) if valeurs else None
        self._confiance = confiance

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        if not self._valeurs or self._confiance is None:
            raise ValueError(f"aucune donnée synthétique pour la dimension {self.dimension}")
        return dict(self._valeurs), float(self._confiance)


def agents_synthetiques(observations: Mapping[str, Mapping]) -> tuple[AgentSynthetique, ...]:
    """``{dimension: {"valeurs": {...}, "confiance": 0.x}}`` → 5 agents, ordre v1."""
    agents = []
    for dimension in DIMENSIONS_V1:
        bloc = observations.get(dimension) or {}
        agents.append(AgentSynthetique(dimension, bloc.get("valeurs"), bloc.get("confiance")))
    return tuple(agents)
