"""
Agent topo — altitude et pente depuis le DEM Copernicus GLO-30 (fichiers COG ouverts).

Remplace par défaut (2026-12-08) l'agent Open-Meteo Elevation, dont l'API
gratuite est réservée à un usage non commercial, et l'agent OpenTopography
(clé requise). Même donnée que ce dernier (Copernicus DEM GLO-30, maille
30 m, licence libre Copernicus, usage commercial permis avec attribution),
lue directement dans les tuiles COG publiques du bucket AWS Open Data
``copernicus-dem-30m`` (aucun compte, aucune clé), avec GDAL ``/vsicurl/``.

Méthode : fenêtre de 7×7 pixels (~210 m) autour du point ; pente par
différences centrées à ±3 pixels (~90 m), soit la même échelle que l'agent
GLO-90 qu'il remplace — les ancres de ``score_topo`` restent applicables
sans être modifiées. Le DEM est un modèle de SURFACE (bâti et arbres inclus).

Réglage ``AGRISCORE_COPDEM_RACINE`` : URL publique par défaut, ou dossier
local contenant les mêmes tuiles. Tout incident ⇒ ``indisponible``.
"""

from __future__ import annotations

import logging
import math

from agriscore.agents._cache import TTL_STABLE
from agriscore.agents._config import reglage
from agriscore.agents.base import Agent
from agriscore.agents.raster import fenetre, ouvrir

logger = logging.getLogger(__name__)

RACINE_PUBLIQUE = "https://copernicus-dem-30m.s3.eu-central-1.amazonaws.com"
_DEMI_COTE_PX = 3
_CONFIANCE_NOMINALE = 0.9  # même DEM que l'agent OpenTopography (GLO-30)


def nom_tuile(lat: float, lon: float) -> str:
    """Nom de la tuile 1°×1° contenant le point (convention Copernicus DEM COG)."""
    lat_s, lon_s = math.floor(lat), math.floor(lon)
    ns = f"{'N' if lat_s >= 0 else 'S'}{abs(lat_s):02d}_00"
    ew = f"{'E' if lon_s >= 0 else 'W'}{abs(lon_s):03d}_00"
    return f"Copernicus_DSM_COG_10_{ns}_{ew}_DEM"


def chemin_tuile(racine: str, lat: float, lon: float) -> str:
    tuile = nom_tuile(lat, lon)
    base = racine.rstrip("/")
    chemin = f"{base}/{tuile}/{tuile}.tif"
    return f"/vsicurl/{chemin}" if base.startswith(("http://", "https://")) else chemin


def altitude_et_pente(grille, taille_x_m: float, taille_y_m: float) -> tuple[float, float]:
    """(altitude centrale, pente %) ; différences centrées à ±n pixels."""
    n = len(grille) // 2
    centre, est, ouest = grille[n][n], grille[n][2 * n], grille[n][0]
    nord, sud = grille[0][n], grille[2 * n][n]
    if any(v is None for v in (centre, est, ouest, nord, sud)):
        raise ValueError("pixel sans donnée dans la fenêtre du DEM")
    dz_dx = (est - ouest) / (2 * n * taille_x_m)
    dz_dy = (nord - sud) / (2 * n * taille_y_m)
    return centre, math.hypot(dz_dx, dz_dy) * 100.0


class AgentTopoCopernicus(Agent):
    dimension = "topo"
    source = "Copernicus DEM GLO-30 (ESA), tuiles COG AWS Open Data"
    resolution_m = 30
    zone_tampon_m = 90
    mode = "reel"
    cache_ttl_s = TTL_STABLE
    cle_variante = "copdem30"
    nature = "modèle numérique de surface (radar TanDEM-X), valeur dérivée"

    def __init__(self, *, racine: str | None = None, ouvreur=None) -> None:
        self._racine = racine
        self._ouvreur = ouvreur or ouvrir

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        try:
            racine = self._racine or reglage("AGRISCORE_COPDEM_RACINE") or RACINE_PUBLIQUE
            raster = self._ouvreur(chemin_tuile(racine, lat, lon))
            grille, tx, ty = fenetre(raster, lon, lat, _DEMI_COTE_PX)
            altitude, pente = altitude_et_pente(grille, tx, ty)
        except Exception as exc:  # noqa: BLE001 — tracé puis relancé (base → "indisponible")
            logger.warning("agent topo Copernicus indisponible en (%s, %s) : %s", lat, lon, exc)
            raise
        return {
            "altitude_m": round(altitude, 1),
            "pente_pct": round(pente, 2),
            "dem": "GLO-30",
            "echelle_pente_m": round(2 * _DEMI_COTE_PX * tx),
        }, _CONFIANCE_NOMINALE
