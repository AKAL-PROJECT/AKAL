"""
Lecture d'une fenêtre de pixels dans un raster (fichier local ou COG distant).

Utilisé par les agents qui lisent des fichiers ouverts plutôt qu'une API
(Copernicus DEM, CHIRPS) : un seul ``GDALRaster`` ouvert, une seule lecture
de bloc, pas de dépendance hors GeoDjango.
"""

from __future__ import annotations

import math

from agriscore.agents._config import METRES_PAR_DEGRE


def ouvrir(chemin: str):
    from django.contrib.gis.gdal import GDALRaster

    return GDALRaster(chemin)


def fenetre(raster, lon: float, lat: float, demi_cote_px: int) -> tuple[list[list[float | None]], float, float]:
    """Grille ``(2n+1)²`` centrée sur le pixel contenant (lon, lat), rangée 0 au nord.

    Raster en EPSG:4326 non tourné uniquement. Renvoie aussi la taille d'un
    pixel en mètres (x, y). Lève ``ValueError`` si la fenêtre sort du raster.
    Les pixels « sans donnée » valent ``None``.
    """
    x0, px_x, rot_x, y0, rot_y, px_y = raster.geotransform
    if rot_x or rot_y:
        raise ValueError("raster tourné non pris en charge")
    if raster.srs is not None and raster.srs.srid not in (None, 4326):
        raise ValueError(f"raster attendu en EPSG:4326, reçu {raster.srs.srid}")
    colonne = math.floor((lon - x0) / px_x)
    ligne = math.floor((lat - y0) / px_y)
    n = demi_cote_px
    c0, l0, cote = colonne - n, ligne - n, 2 * n + 1
    if c0 < 0 or l0 < 0 or c0 + cote > raster.width or l0 + cote > raster.height:
        raise ValueError("fenêtre hors du raster (bord de tuile)")
    bande = raster.bands[0]
    brut = list(bande.data(offset=(c0, l0), size=(cote, cote)))
    plat = [float(v) for v in (brut if not hasattr(brut[0], "__len__") else [x for r in brut for x in r])]
    sans_donnee = bande.nodata_value
    grille = [
        [None if (sans_donnee is not None and v == sans_donnee) or v != v else v
         for v in plat[r * cote:(r + 1) * cote]]
        for r in range(cote)
    ]
    taille_x = abs(px_x) * METRES_PAR_DEGRE * math.cos(math.radians(lat))
    taille_y = abs(px_y) * METRES_PAR_DEGRE
    return grille, taille_x, taille_y


def pixel(raster, lon: float, lat: float) -> float | None:
    grille, _, _ = fenetre(raster, lon, lat, 0)
    return grille[0][0]
