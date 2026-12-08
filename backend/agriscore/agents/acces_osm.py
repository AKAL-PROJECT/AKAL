"""
Agent accès — distance à la route carrossable la plus proche, en local (OSM).

Remplace par défaut (2026-12-08) l'agent OSRM : le serveur de démonstration
``router.project-osrm.org`` interdit l'usage commercial et intensif, et les
instances Overpass publiques demandent aux usages commerciaux de s'héberger
eux-mêmes. Les routes viennent d'un extrait OpenStreetMap (Geofabrik, ODbL)
chargé dans PostGIS par ``manage.py importer_routes_osm`` ; la distance est
calculée par PostGIS (géodésique, en mètres).

Mêmes clés et même confiance que l'agent OSRM (même donnée OSM). Aucune route
dans ``RAYON_MAX_M`` ⇒ ``distance_route_m = RAYON_MAX_M`` avec
``distance_minimale=True`` (« au moins ») : la fonction ``score_acces`` est
déjà sur son plateau à cette distance, la note est donc exacte. Table vide
(import jamais lancé) ⇒ ``indisponible``.

Seul agent qui lit la base : la connexion ouverte dans le thread de collecte
est refermée à la fin (les threads de l'orchestrateur ne la réutilisent pas).
"""

from __future__ import annotations

import logging

from agriscore.agents._cache import TTL_MOYEN
from agriscore.agents.base import Agent

logger = logging.getLogger(__name__)

RAYON_MAX_M = 10_000
_CONFIANCE_NOMINALE = 0.75  # même donnée OSM que l'agent OSRM : couverture rurale variable

_SQL = """
SELECT r.highway, ST_Distance(r.geom::geography, p.g::geography) AS d, i.date_donnees
FROM (SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326) AS g) p
JOIN agriscore_routeosm r ON ST_DWithin(r.geom::geography, p.g::geography, %s)
LEFT JOIN LATERAL (SELECT date_donnees FROM agriscore_importroutesosm ORDER BY importe_le DESC LIMIT 1) i ON TRUE
ORDER BY r.geom <-> p.g
LIMIT 8
"""


class AgentAccesOSM(Agent):
    dimension = "acces"
    source = "OpenStreetMap (extrait Geofabrik, ODbL), calcul PostGIS"
    resolution_m = None
    zone_tampon_m = 0
    mode = "reel"
    cache_ttl_s = TTL_MOYEN
    cle_variante = "osm_local"
    nature = "donnée cartographique contributive (OSM), distance calculée"

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        from django.db import connection

        try:
            with connection.cursor() as cur:
                cur.execute("SELECT EXISTS (SELECT 1 FROM agriscore_routeosm)")
                if not cur.fetchone()[0]:
                    raise RuntimeError("table des routes OSM vide : lancer importer_routes_osm")
                cur.execute(_SQL, [lon, lat, RAYON_MAX_M])
                lignes = cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent accès OSM indisponible en (%s, %s) : %s", lat, lon, exc)
            raise
        finally:
            if not connection.in_atomic_block:
                connection.close()

        if not lignes:
            return {"distance_route_m": float(RAYON_MAX_M), "distance_minimale": True,
                    "type_route": None}, _CONFIANCE_NOMINALE
        highway, distance, date_donnees = min(lignes, key=lambda l: l[1])
        return {
            "distance_route_m": round(float(distance), 1),
            "type_route": highway,
            "donnees_osm_du": date_donnees,
        }, _CONFIANCE_NOMINALE
