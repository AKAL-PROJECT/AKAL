"""
Agent sol par défaut — iSDAsoil d'abord, SoilGrids en secours (2026-12-08).

L'API REST de SoilGrids, seule source de sol de la v1 jusqu'ici, est
suspendue par l'ISRIC sans date de reprise. iSDAsoil (30 m, CC BY 4.0) fournit
les mêmes clés (``ph_eau``, ``type_sol``) et en plus la profondeur jusqu'à la
roche, affichée à titre informatif : la v1 continue de noter le sol sur le
seul pH, aucune ancre n'est ajoutée pour la profondeur (seuils non validés).

Mêmes valeurs, même score qu'avant pour une même donnée ; seule la source
change. Chaque résultat garde le nom de la source effectivement utilisée.
"""

from __future__ import annotations

from dataclasses import replace

from agriscore.agents._cache import TTL_STABLE
from agriscore.agents.base import Agent
from agriscore.agents.sol_isda import AgentSolIsda
from agriscore.agents.sol_reel import AgentSolReel


class AgentSolPrioritaire(Agent):
    dimension = "sol"
    source = "iSDAsoil, puis SoilGrids en secours"
    resolution_m = 30
    zone_tampon_m = 0
    mode = "reel"
    cache_ttl_s = TTL_STABLE
    cle_variante = "isda_puis_soilgrids"
    nature = "estimation de modèle (cartographie numérique des sols)"

    def __init__(self, *, sources: tuple[Agent, ...] | None = None) -> None:
        self._sources = sources or (AgentSolIsda(), AgentSolReel())

    def collecter(self, lat: float, lon: float):
        """Le résultat porte la source et la résolution EFFECTIVEMENT utilisées."""
        resultat = super().collecter(lat, lon)
        if resultat.statut != "ok":
            return resultat
        return replace(
            resultat,
            source=resultat.valeurs.get("source_effective") or resultat.source,
            resolution_m=resultat.valeurs.get("resolution_effective_m") or resultat.resolution_m,
        )

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        erreurs = []
        for agent in self._sources:
            res = agent.collecter(lat, lon)
            if res.statut == "ok":
                valeurs = dict(res.valeurs)
                valeurs["source_effective"] = res.source
                valeurs["resolution_effective_m"] = res.resolution_m
                return valeurs, res.confiance
            erreurs.append(agent.source)
        raise RuntimeError(f"aucune source de sol disponible ({', '.join(erreurs)})")
