"""
Agent climat — pluviométrie annuelle moyenne et variabilité depuis CHIRPS v3.

Remplace par défaut (2026-12-08) l'agent Open-Meteo (archive ERA5), dont
l'API gratuite est réservée à un usage non commercial. CHIRPS v3 (Climate
Hazards Center, UCSB) combine satellite et stations, maille 0,05° (≈ 5,5 km),
conçu pour les zones semi-arides ; domaine public / CC BY 4.0, citation :
doi:10.15780/G2JQ0P. Le CHC arrête la v2 fin 2026.

Lit les 30 cumuls annuels 1991–2020 (normale climatique, même période que
l'agent ERA5) dans les GeoTIFF publics « africa », en parallèle, avec GDAL
``/vsicurl/``. Renvoie la moyenne (``pluviometrie_mm``, seule clé notée par
la v1) et, à titre informatif, le coefficient de variation interannuel.
Moins de 25 années lisibles ⇒ ``indisponible`` (jamais de valeur partielle
présentée comme une normale).

Ne fournit pas la température (la v1 ne la note pas) : aucune source gratuite
compatible avec un usage commercial n'est branchée pour elle à ce jour.
"""

from __future__ import annotations

import logging
import statistics
from concurrent.futures import ThreadPoolExecutor

from agriscore.agents._cache import TTL_STABLE
from agriscore.agents._config import reglage
from agriscore.agents.base import Agent
from agriscore.agents.raster import ouvrir, pixel

logger = logging.getLogger(__name__)

RACINE_PUBLIQUE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/annual/africa/tifs"
ANNEES = tuple(range(1991, 2021))
_ANNEES_MIN = 25
_CONFIANCE_NOMINALE = 0.85  # même rôle et même confiance que l'agent ERA5 remplacé


def chemin_annee(racine: str, annee: int) -> str:
    chemin = f"{racine.rstrip('/')}/chirps-v3.0.{annee}.tif"
    return f"/vsicurl/{chemin}" if chemin.startswith(("http://", "https://")) else chemin


def normale(cumuls: list[float | None]) -> dict:
    """Cumuls annuels (None = illisible) → valeurs de l'AgentResult."""
    valides = [c for c in cumuls if c is not None and c >= 0]
    if len(valides) < _ANNEES_MIN:
        raise ValueError(f"seulement {len(valides)} années CHIRPS lisibles sur {len(cumuls)}")
    moyenne = statistics.fmean(valides)
    cv = statistics.stdev(valides) / moyenne * 100 if moyenne > 0 else None
    return {
        "pluviometrie_mm": round(moyenne, 1),
        "variabilite_cv_pct": None if cv is None else round(cv, 1),
        "annees": len(valides),
        "periode": "moyenne annuelle 1991-2020",
    }


class AgentClimatChirps(Agent):
    dimension = "climat"
    source = "CHIRPS v3 (Climate Hazards Center, UCSB), normale 1991-2020"
    resolution_m = 5_500
    zone_tampon_m = 0
    mode = "reel"
    cache_ttl_s = TTL_STABLE
    cle_variante = "chirps3"
    nature = "estimation satellite combinée aux stations (moyenne sur 30 ans)"

    def __init__(self, *, racine: str | None = None, ouvreur=None, workers: int = 10) -> None:
        self._racine = racine
        self._ouvreur = ouvreur or ouvrir
        self._workers = workers

    def _lire(self, racine: str, annee: int, lat: float, lon: float) -> float | None:
        try:
            valeur = pixel(self._ouvreur(chemin_annee(racine, annee)), lon, lat)
        except Exception as exc:  # noqa: BLE001 — une année illisible n'arrête pas les autres
            logger.info("CHIRPS %s illisible en (%s, %s) : %s", annee, lat, lon, exc)
            return None
        return None if valeur is None or valeur < 0 else valeur

    def _collecter_valeurs(self, lat: float, lon: float) -> tuple[dict, float]:
        try:
            racine = self._racine or reglage("AGRISCORE_CHIRPS_RACINE") or RACINE_PUBLIQUE
            with ThreadPoolExecutor(max_workers=self._workers) as executor:
                cumuls = list(executor.map(lambda a: self._lire(racine, a, lat, lon), ANNEES))
            valeurs = normale(cumuls)
        except Exception as exc:  # noqa: BLE001
            logger.warning("agent climat CHIRPS indisponible en (%s, %s) : %s", lat, lon, exc)
            raise
        return valeurs, round(_CONFIANCE_NOMINALE * valeurs["annees"] / len(ANNEES), 2)
