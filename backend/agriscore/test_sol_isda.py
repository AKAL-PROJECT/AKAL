"""Tests de l'agent sol iSDAsoil (agriscore.agents.sol_isda).

* Fonctions pures : retransformations, correspondance des textures, pixels
  sans donnée, valeurs hors domaine.
* Agent : non configuré, lecteur en panne, aucun cache partagé avec SoilGrids.
* Lecture GDAL réelle sur de petits GeoTIFF synthétiques (EPSG:3857, comme une
  projection quelconque) : sautée si GDAL est absent.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

from django.test import SimpleTestCase

from agriscore.agents.sol_isda import (
    COUCHES,
    RACINE_PUBLIQUE,
    TEXTURES_USDA,
    AgentSolIsda,
    Couche,
    chemin_couche,
    interpreter,
)

LAT, LON = 33.95, -6.6

BRUTES_COMPLETES = {
    "ph": 78.0, "ph_ecart_type": 5.0, "texture": 7.0, "roche": 120.0, "roche_ecart_type": 40.0,
}


def _lecteur(valeurs_par_dossier_bande):
    """Faux lecteur : {(dossier, bande): valeur}."""
    def lire(chemin, bande, lon, lat):
        dossier = Path(chemin).parent.name
        return valeurs_par_dossier_bande.get((dossier, bande))
    return lire


def _lecteur_depuis_brutes(brutes):
    return _lecteur({(COUCHES[nom].dossier, COUCHES[nom].bande): v for nom, v in brutes.items()})


class CheminTests(SimpleTestCase):
    def test_dossier_local(self):
        self.assertEqual(chemin_couche("/data/isdasoil/", Couche("ph", 1)), "/data/isdasoil/ph/ph.tif")

    def test_url_publique_lue_par_vsicurl(self):
        self.assertEqual(
            chemin_couche(RACINE_PUBLIQUE, Couche("bedrock_depth", 1)),
            "/vsicurl/https://isdasoil.s3.amazonaws.com/soil_data/bedrock_depth/bedrock_depth.tif",
        )


class InterpreterTests(SimpleTestCase):
    def test_valeurs_completes(self):
        v = interpreter(BRUTES_COMPLETES)
        self.assertEqual(v["ph_eau"], 7.8)
        self.assertEqual(v["ph_eau_ecart_type"], 0.5)
        self.assertEqual((v["texture_usda"], v["type_sol"]), ("limon (loam)", "franc"))
        self.assertEqual(v["profondeur_sol_cm"], 120)
        self.assertFalse(v["profondeur_plafonnee"])
        self.assertEqual(v["profondeur_sol_ecart_type"], 40)
        self.assertNotIn("remarques", v)

    def test_profondeur_200_signifie_au_moins_200(self):
        v = interpreter({**BRUTES_COMPLETES, "roche": 200.0})
        self.assertEqual(v["profondeur_sol_cm"], 200)
        self.assertTrue(v["profondeur_plafonnee"])

    def test_profondeur_sans_donnee_cle_absente_et_affleurement_signale(self):
        v = interpreter({**BRUTES_COMPLETES, "roche": None, "roche_ecart_type": None})
        self.assertNotIn("profondeur_sol_cm", v)
        self.assertIn("affleurements rocheux", v["remarques"][0])
        self.assertEqual(v["ph_eau"], 7.8)  # les autres propriétés restent

    def test_ecart_type_absent_jamais_invente(self):
        v = interpreter({"ph": 81.0, "texture": None, "roche": None})
        self.assertEqual(v["ph_eau"], 8.1)
        self.assertNotIn("ph_eau_ecart_type", v)
        self.assertNotIn("type_sol", v)

    def test_aucune_propriete_leve(self):
        with self.assertRaises(ValueError):
            interpreter({nom: None for nom in COUCHES})

    def test_nan_traite_comme_sans_donnee(self):
        with self.assertRaises(ValueError):
            interpreter({"ph": float("nan"), "texture": None, "roche": None})

    def test_ph_non_retransforme_refuse(self):
        # 7.8 brut donnerait pH 0.78 : signe d'une mauvaise bande ou d'un mauvais fichier.
        with self.assertRaises(ValueError):
            interpreter({**BRUTES_COMPLETES, "ph": 7.8})

    def test_texture_inconnue_refusee(self):
        with self.assertRaises(ValueError):
            interpreter({**BRUTES_COMPLETES, "texture": 13.0})

    def test_profondeur_hors_domaine_refusee(self):
        with self.assertRaises(ValueError):
            interpreter({**BRUTES_COMPLETES, "roche": 254.0})


class TexturesTests(SimpleTestCase):
    def test_les_12_classes_usda_sont_couvertes(self):
        self.assertEqual(set(TEXTURES_USDA), set(range(1, 13)))

    def test_categories_reconnues_par_tous_les_profils_v2(self):
        from agriscore.v2.profiles import TEXTURE, _PROFILS

        categories = {cat for _, cat in TEXTURES_USDA.values()}
        for profil in _PROFILS:
            self.assertTrue(
                categories <= set(profil.criteres[TEXTURE].classes),
                f"{profil.code} : catégorie de texture non reconnue",
            )


class AgentTests(SimpleTestCase):
    def test_non_configure_indisponible_sans_appel(self):
        appels = []

        def lecteur(*args):
            appels.append(args)
            return 1.0

        resultat = AgentSolIsda(racine="", lecteur=lecteur).collecter(LAT, LON)
        self.assertEqual(resultat.statut, "indisponible")
        self.assertEqual(resultat.valeurs, {})
        self.assertEqual(appels, [])

    def test_collecte_ok(self):
        agent = AgentSolIsda(racine="/data/isdasoil", lecteur=_lecteur_depuis_brutes(BRUTES_COMPLETES))
        resultat = agent.collecter(LAT, LON)
        self.assertEqual(resultat.statut, "ok")
        self.assertEqual(resultat.dimension, "sol")
        self.assertEqual(resultat.mode, "reel")
        self.assertEqual(resultat.resolution_m, 30)
        self.assertEqual(resultat.valeurs["ph_eau"], 7.8)
        self.assertEqual(resultat.valeurs["profondeur_sol_cm"], 120)

    def test_lecteur_en_panne_indisponible(self):
        def lecteur(*args):
            raise OSError("fichier introuvable")

        resultat = AgentSolIsda(racine="/data/isdasoil", lecteur=lecteur).collecter(LAT, LON)
        self.assertEqual(resultat.statut, "indisponible")
        self.assertEqual(resultat.confiance, 0.0)

    def test_pas_de_cache_partage_avec_soilgrids(self):
        # La clé de cache de la classe de base ne dépend que de la dimension « sol ».
        self.assertIsNone(AgentSolIsda.cache_ttl_s)


def _gdal_disponible() -> bool:
    try:
        from django.contrib.gis.gdal import GDALRaster  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 — bibliothèque GDAL absente
        return False


@unittest.skipUnless(_gdal_disponible(), "GDAL absent")
class LectureGdalTests(SimpleTestCase):
    """Fichiers 3 × 3 pixels en EPSG:3857 centrés sur le point testé."""

    NODATA = 255

    def setUp(self):
        from django.contrib.gis.gdal import OGRGeometry

        self.dossier = Path(tempfile.mkdtemp(prefix="isdasoil-test-"))
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        centre = OGRGeometry(f"POINT ({LON} {LAT})", srs=4326)
        centre.transform(3857)
        # Le point tombe au milieu du pixel central (colonne 1, ligne 1).
        self.origine = [centre.x - 45.0, centre.y + 45.0]

    def _ecrire(self, dossier, bandes, datatype=1):
        from django.contrib.gis.gdal import GDALRaster

        (self.dossier / dossier).mkdir()
        GDALRaster({
            "driver": "GTiff",
            "name": str(self.dossier / dossier / f"{dossier}.tif"),
            "srid": 3857, "width": 3, "height": 3,
            "origin": self.origine, "scale": [30.0, -30.0],
            "datatype": datatype, "nr_of_bands": len(bandes),
            "bands": [{"data": valeurs, "nodata_value": self.NODATA} for valeurs in bandes],
        })

    def _neuf(self, centre, autour=0):
        return [autour] * 4 + [centre] + [autour] * 4

    def _ecrire_tout(self, ph=78, texture=7, roche=120):
        self._ecrire("ph", [self._neuf(ph), self._neuf(70), self._neuf(5), self._neuf(5)])
        self._ecrire("texture_class", [self._neuf(texture), self._neuf(texture)])
        self._ecrire("bedrock_depth", [self._neuf(roche), self._neuf(40)], datatype=2)

    def test_lecture_du_pixel_contenant_le_point(self):
        self._ecrire_tout()
        resultat = AgentSolIsda(racine=str(self.dossier)).collecter(LAT, LON)
        self.assertEqual(resultat.statut, "ok", resultat)
        v = resultat.valeurs
        self.assertEqual((v["ph_eau"], v["ph_eau_ecart_type"]), (7.8, 0.5))
        self.assertEqual(v["type_sol"], "franc")
        self.assertEqual((v["profondeur_sol_cm"], v["profondeur_sol_ecart_type"]), (120, 40))

    def test_pixel_sans_donnee_cle_absente(self):
        self._ecrire_tout(roche=self.NODATA)
        v = AgentSolIsda(racine=str(self.dossier)).collecter(LAT, LON).valeurs
        self.assertNotIn("profondeur_sol_cm", v)
        self.assertIn("remarques", v)

    def test_point_hors_fichier_indisponible(self):
        self._ecrire_tout()
        resultat = AgentSolIsda(racine=str(self.dossier)).collecter(31.0, -8.0)
        self.assertEqual(resultat.statut, "indisponible")

    def test_fichier_absent_indisponible(self):
        resultat = AgentSolIsda(racine=str(self.dossier)).collecter(LAT, LON)
        self.assertEqual(resultat.statut, "indisponible")
