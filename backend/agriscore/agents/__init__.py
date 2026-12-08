"""Couche COLLECTE du pipeline AgriScore : interface commune et agents."""

from agriscore.agents.acces_osm import AgentAccesOSM
from agriscore.agents.acces_reel import AgentAccesReel
from agriscore.agents.climat_chirps import AgentClimatChirps
from agriscore.agents.base import Agent, AgentSimule, horodatage_iso, valider_coordonnees
from agriscore.agents.climat_reel import AgentClimatReel
from agriscore.agents.ndvi_reel import AgentNdviReel
from agriscore.agents.simules import (
    AGENTS_SIMULES,
    AgentAccesSimule,
    AgentClimatSimule,
    AgentNdviSimule,
    AgentSolSimule,
    AgentTopoSimule,
)
from agriscore.agents.sol_prioritaire import AgentSolPrioritaire
from agriscore.agents.sol_reel import AgentSolReel
from agriscore.agents.synthetiques import agents_synthetiques
from agriscore.agents.topo_copernicus import AgentTopoCopernicus
from agriscore.agents.topo_openmeteo import AgentTopoOpenMeteo
from agriscore.agents.topo_reel import AgentTopoReel

#: Composition courante du pipeline. Les 5 agents sont réels ; on peut
#: toujours forcer un run 100 % hors-ligne avec ``AGENTS_SIMULES``.
#: Sans provisionnement (clés d'API), les agents concernés se mettent
#: proprement en ``statut="indisponible"`` — le pipeline reste debout.
#:
#: Topo : agent Open-Meteo (GLO-90, keyless) par défaut ; OpenTopography
#: (``AgentTopoReel``, GLO-30, clé requise) reste dispo en passant
#: ``agents=`` explicitement à l'orchestrateur.
#: Sources par défaut révisées le 2026-12-08 (gratuites ET compatibles avec un
#: usage commercial, cf. docs/plans/2026-12-08-agriscore-v1-sources.md) :
#: sol iSDAsoil (SoilGrids en secours, son API REST est suspendue), pluie
#: CHIRPS v3 (au lieu d'Open-Meteo, non commercial en gratuit), relief
#: Copernicus DEM 30 m en COG (au lieu d'Open-Meteo), accès OSM local dans
#: PostGIS (au lieu du serveur de démo OSRM). NDVI inchangé (Sentinel-2 via
#: CDSE, compte gratuit). Les anciens agents restent importables.
AGENTS_DEFAUT: tuple[Agent, ...] = (
    AgentSolPrioritaire(),
    AgentClimatChirps(),
    AgentNdviReel(),
    AgentTopoCopernicus(),
    AgentAccesOSM(),
)

__all__ = [
    "Agent",
    "AgentSimule",
    "valider_coordonnees",
    "horodatage_iso",
    "AGENTS_SIMULES",
    "AGENTS_DEFAUT",
    "AgentSolSimule",
    "AgentClimatSimule",
    "AgentNdviSimule",
    "AgentTopoSimule",
    "AgentAccesSimule",
    "AgentSolReel",
    "AgentClimatReel",
    "AgentNdviReel",
    "AgentTopoOpenMeteo",
    "AgentTopoReel",
    "AgentAccesReel",
    "AgentSolPrioritaire",
    "AgentClimatChirps",
    "AgentTopoCopernicus",
    "AgentAccesOSM",
    "agents_synthetiques",
]
