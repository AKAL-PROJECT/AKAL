"""
Agent sol iSDAsoil — pH, texture et profondeur jusqu'à la roche, maille 30 m.

Alternative à l'API REST de SoilGrids (suspendue par ISRIC) pour les trois
facteurs de sol qu'une carte peut estimer. iSDAsoil (Innovative Solutions for
Decision Agriculture) publie des prédictions des propriétés des sols de toute
l'Afrique, sous forme de GeoTIFF optimisés pour le cloud (COG), sous licence
CC BY 4.0 : https://registry.opendata.aws/isdasoil/ .

Pas d'API : l'agent lit directement la valeur du pixel avec GDAL (déjà présent
via GeoDjango), dans des fichiers rangés ainsi :

    <racine>/ph/ph.tif                         4 bandes
    <racine>/texture_class/texture_class.tif   2 bandes
    <racine>/bedrock_depth/bedrock_depth.tif   2 bandes

``<racine>`` (réglage ``AGRISCORE_ISDASOIL_RACINE``) est :

* soit un dossier local contenant l'extrait du Maroc (recommandé, cf.
  ``scripts/isdasoil_maroc.sh``) ;
* soit l'URL publique ``https://isdasoil.s3.amazonaws.com/soil_data`` : GDAL
  lit alors seulement les morceaux utiles des fichiers à distance
  (``/vsicurl/``), sans téléchargement complet.

Réglage vide ⇒ agent non configuré ⇒ ``statut="indisponible"`` (aucun appel).

Ce que l'agent renvoie (toujours une ESTIMATION de modèle, jamais une mesure) :

* ``ph_eau`` (0–20 cm) et ``ph_eau_ecart_type`` ;
* ``type_sol`` : classe USDA ramenée aux 4 catégories du moteur v2
  (franc, limoneux, argileux, sableux) — correspondance en HYPOTHÈSE,
  cf. ``TEXTURES_USDA`` ; ``texture_usda`` garde la classe d'origine ;
* ``profondeur_sol_cm`` : profondeur jusqu'à la roche, plafonnée à 200
  (200 signifie « au moins 200 cm », ``profondeur_plafonnee=True``), et
  ``profondeur_sol_ecart_type``.

Pixel sans donnée ⇒ la clé est absente (jamais une valeur par défaut). Pour la
profondeur, iSDAsoil masque les affleurements rocheux : ``remarques`` le
signale. Si aucune des trois couches n'a de valeur, l'agent lève ⇒
``statut="indisponible"``.

Pas de cache Redis : la clé de cache de la classe de base dépend de la seule
dimension (``sol``) et entrerait en collision avec l'agent SoilGrids. La
lecture d'un pixel dans un fichier local est de toute façon immédiate.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from agriscore.agents._config import reglage
from agriscore.agents.base import Agent

logger = logging.getLogger(__name__)

#: URL publique des fichiers iSDAsoil (bucket S3 ouvert, sans compte).
RACINE_PUBLIQUE = "https://isdasoil.s3.amazonaws.com/soil_data"

#: Confiance transmise au pipeline v1 uniquement (le moteur v2 l'ignore).
#: HYPOTHÈSE : prédiction de modèle à 30 m, non validée au Maroc.
_CONFIANCE_NOMINALE = 0.6


@dataclass(frozen=True)
class Couche:
    """Une bande d'un fichier iSDAsoil."""

    dossier: str
    bande: int  # numérotation GDAL, à partir de 1


#: Ordre des bandes documenté sur Earth Engine (mean_0_20, mean_20_50,
#: stdev_0_20, stdev_20_50 pour le pH). À contrôler sur les fichiers avec
#: ``gdalinfo`` : ``scripts/isdasoil_maroc.sh`` l'affiche.
COUCHES: MappingProxyType = MappingProxyType({
    "ph": Couche("ph", 1),
    "ph_ecart_type": Couche("ph", 3),
    "texture": Couche("texture_class", 1),
    "roche": Couche("bedrock_depth", 1),
    "roche_ecart_type": Couche("bedrock_depth", 2),
})

#: Les valeurs de pH sont stockées multipliées par 10 (« back-transformed
#: with x/10 », catalogue Earth Engine). Appliquer la même division à
#: l'écart-type est une INFÉRENCE, à vérifier dans ph.json.
DIVISEUR_PH = 10.0

#: Profondeur jusqu'à la roche : en cm, plafonnée à 200 (« >= 200 »).
PLAFOND_PROFONDEUR_CM = 200.0

#: Classe de texture USDA (valeur du pixel) → (nom USDA, catégorie du moteur v2).
#: HYPOTHÈSE à valider par un agronome : les classes intermédiaires (limons
#: argileux, limons sableux…) n'ont pas d'équivalent exact dans les 4 catégories
#: du moteur. Le choix suit la règle de ``sol_reel._classe_texture`` (argile
#: ≥ 35 % → argileux ; sable ≥ 65 % → sableux ; limon ≥ 50 % → limoneux ; sinon
#: franc) en l'appliquant au cœur de chaque classe USDA.
TEXTURES_USDA: MappingProxyType = MappingProxyType({
    1: ("argile", "argileux"),
    2: ("argile limoneuse", "argileux"),
    3: ("argile sableuse", "argileux"),
    4: ("limon argileux", "franc"),
    5: ("limon argilo-limoneux", "limoneux"),
    6: ("limon argilo-sableux", "franc"),
    7: ("limon (loam)", "franc"),
    8: ("limon fin", "limoneux"),
    9: ("limon sableux", "franc"),
    10: ("limon très fin (silt)", "limoneux"),
    11: ("sable limoneux", "sableux"),
    12: ("sable", "sableux"),
})

#: Lecteur : (chemin du fichier, numéro de bande, longitude, latitude) → valeur
#: du pixel, ou None (pixel sans donnée, ou point hors du fichier).
Lecteur = Callable[[str, int, float, float], "float | None"]


class AgentSolIsda(Agent):
    dimension = "sol"
    nature = "estimation de modèle (cartographie numérique des sols)"
    source = "iSDAsoil v1 (iSDA), maille 30 m, horizon 0-20 cm"
    resolution_m = 30
    zone_tampon_m = 0
    mode = "reel"
    cache_ttl_s = None  # cf. docstring du module : collision de clé avec SoilGrids

    def __init__(self, *, racine: str | None = None, lecteur: Lecteur | None = None) -> None:
        self._racine = racine
        self._lecteur = lecteur

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        try:
            racine = (self._racine if self._racine is not None else reglage("AGRISCORE_ISDASOIL_RACINE")).strip()
            if not racine:
                raise RuntimeError(
                    "AGRISCORE_ISDASOIL_RACINE non renseigné : agent iSDAsoil non configuré"
                )
            lecteur = self._lecteur or lire_pixel_gdal
            brutes = {
                nom: lecteur(chemin_couche(racine, couche), couche.bande, lon, lat)
                for nom, couche in COUCHES.items()
            }
            valeurs = interpreter(brutes)
        except Exception as exc:  # noqa: BLE001 — tracé puis relancé (base → "indisponible")
            logger.warning("agent sol iSDAsoil indisponible en (%s, %s) : %s", lat, lon, exc)
            raise
        return valeurs, _CONFIANCE_NOMINALE


# ──────────────────────────────────────────────────────────────────────
# Fonctions pures (testables sans GDAL)
# ──────────────────────────────────────────────────────────────────────

def chemin_couche(racine: str, couche: Couche) -> str:
    """Chemin lisible par GDAL : fichier local, ou ``/vsicurl/`` pour une URL."""
    base = racine.rstrip("/")
    chemin = f"{base}/{couche.dossier}/{couche.dossier}.tif"
    if base.startswith(("http://", "https://")):
        return f"/vsicurl/{chemin}"
    return chemin


def _fini(valeur: float | None) -> float | None:
    if valeur is None or isinstance(valeur, bool):
        return None
    valeur = float(valeur)
    return valeur if math.isfinite(valeur) else None


def interpreter(brutes: dict[str, float | None]) -> dict:
    """Valeurs brutes des pixels → ``valeurs`` de l'AgentResult.

    Lève ``ValueError`` si aucune des trois propriétés n'a de valeur, ou si une
    valeur sort de son domaine physique (signe d'une mauvaise bande ou d'une
    mauvaise retransformation : mieux vaut « indisponible » qu'une valeur fausse).
    """
    valeurs: dict = {}
    remarques: list[str] = []

    ph = _fini(brutes.get("ph"))
    if ph is not None:
        ph_eau = ph / DIVISEUR_PH
        if not 2.0 <= ph_eau <= 12.0:
            raise ValueError(f"pH iSDAsoil hors domaine plausible : {ph_eau:g} (brut {ph:g})")
        valeurs["ph_eau"] = round(ph_eau, 1)
        ecart = _fini(brutes.get("ph_ecart_type"))
        if ecart is not None and ecart >= 0:
            valeurs["ph_eau_ecart_type"] = round(ecart / DIVISEUR_PH, 2)

    texture = _fini(brutes.get("texture"))
    if texture is not None:
        code = int(round(texture))
        if code not in TEXTURES_USDA:
            raise ValueError(f"classe de texture iSDAsoil inconnue : {texture:g}")
        nom, categorie = TEXTURES_USDA[code]
        valeurs["texture_usda"] = nom
        valeurs["type_sol"] = categorie

    roche = _fini(brutes.get("roche"))
    if roche is not None:
        if not 0.0 <= roche <= PLAFOND_PROFONDEUR_CM:
            raise ValueError(f"profondeur iSDAsoil hors domaine : {roche:g} cm")
        valeurs["profondeur_sol_cm"] = round(roche)
        valeurs["profondeur_plafonnee"] = roche >= PLAFOND_PROFONDEUR_CM
        ecart = _fini(brutes.get("roche_ecart_type"))
        if ecart is not None and ecart >= 0:
            valeurs["profondeur_sol_ecart_type"] = round(ecart)
    else:
        remarques.append(
            "profondeur sans donnée : iSDAsoil masque les affleurements rocheux, "
            "un sol très mince ou de la roche nue est possible"
        )

    if not any(k in valeurs for k in ("ph_eau", "type_sol", "profondeur_sol_cm")):
        raise ValueError("aucune propriété iSDAsoil disponible en ce point")
    if remarques:
        valeurs["remarques"] = remarques
    return valeurs


# ──────────────────────────────────────────────────────────────────────
# Lecture d'un pixel avec GDAL (GeoDjango)
# ──────────────────────────────────────────────────────────────────────

def lire_pixel_gdal(chemin: str, bande: int, lon: float, lat: float) -> float | None:
    """Valeur du pixel contenant (lon, lat) WGS84, ou None (sans donnée / hors fichier).

    Le point est reprojeté dans le système du fichier, quel qu'il soit. Le
    fichier est ouvert à chaque appel : un objet GDAL partagé entre threads
    n'est pas sûr, et l'ouverture d'un fichier local est négligeable.
    """
    from django.contrib.gis.gdal import GDALRaster, OGRGeometry

    raster = GDALRaster(chemin)
    point = OGRGeometry(f"POINT ({lon} {lat})", srs=4326)
    if raster.srs is not None and raster.srs.srid != 4326:
        point.transform(raster.srs)

    x0, largeur_px, rot_x, y0, rot_y, hauteur_px = raster.geotransform
    if rot_x or rot_y:
        raise ValueError(f"raster tourné non pris en charge : {chemin}")
    colonne = math.floor((point.x - x0) / largeur_px)
    ligne = math.floor((point.y - y0) / hauteur_px)
    if not (0 <= colonne < raster.width and 0 <= ligne < raster.height):
        return None

    gdal_bande = raster.bands[bande - 1]
    donnees = gdal_bande.data(offset=(colonne, ligne), size=(1, 1))
    valeur = donnees[0]
    while hasattr(valeur, "__len__"):  # tableau numpy 2-D si numpy est installé
        valeur = valeur[0]
    valeur = float(valeur)
    nodata = gdal_bande.nodata_value
    if nodata is not None and valeur == float(nodata):
        return None
    return valeur if math.isfinite(valeur) else None
