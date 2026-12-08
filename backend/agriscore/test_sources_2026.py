"""
Sources gratuites compatibles avec un usage commercial (2026-12-08) :
CHIRPS v3, Copernicus DEM GLO-30, iSDAsoil→SoilGrids, OSM local — et
fourchette de score quand une dimension manque. Aucun appel réseau.
"""

from __future__ import annotations

import math

from django.contrib.gis.geos import LineString
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase

from agriscore.agents.acces_osm import AgentAccesOSM
from agriscore.agents.climat_chirps import chemin_annee, normale
from agriscore.agents.sol_prioritaire import AgentSolPrioritaire
from agriscore.agents.synthetiques import SOURCE_SYNTHETIQUE, AgentSynthetique, agents_synthetiques
from agriscore.agents.topo_copernicus import altitude_et_pente, chemin_tuile, nom_tuile
from agriscore.aggregation import fourchette_score
from agriscore.models import RouteOSM
from agriscore.orchestrateur import generer_passeport


class ChirpsTests(SimpleTestCase):
    def test_normale_moyenne_et_variabilite(self):
        cumuls = [400.0, 600.0] * 15
        v = normale(cumuls)
        self.assertEqual(v["pluviometrie_mm"], 500.0)
        self.assertEqual(v["annees"], 30)
        self.assertAlmostEqual(v["variabilite_cv_pct"], 20.3, places=1)

    def test_trop_peu_d_annees_lisibles_refuse(self):
        with self.assertRaises(ValueError):
            normale([500.0] * 24 + [None] * 6)

    def test_chemins(self):
        self.assertEqual(chemin_annee("/data", 1991), "/data/chirps-v3.0.1991.tif")
        self.assertTrue(chemin_annee("https://x/y", 2000).startswith("/vsicurl/https://x/y/"))


class CopernicusTests(SimpleTestCase):
    def test_nom_de_tuile(self):
        self.assertEqual(nom_tuile(33.95, -5.21), "Copernicus_DSM_COG_10_N33_00_W006_00_DEM")
        self.assertIn("/vsicurl/", chemin_tuile("https://bucket", 33.9, -5.2))

    def test_pente_plan_incline(self):
        # +3 m par pixel vers l'est, pixels de 30 m : pente 10 %.
        grille = [[100.0 + 3 * x for x in range(7)] for _ in range(7)]
        alt, pente = altitude_et_pente(grille, 30.0, 30.0)
        self.assertEqual(alt, 109.0)
        self.assertAlmostEqual(pente, 10.0)

    def test_pixel_sans_donnee_refuse(self):
        grille = [[100.0] * 7 for _ in range(7)]
        grille[3][6] = None
        with self.assertRaises(ValueError):
            altitude_et_pente(grille, 30.0, 30.0)


class SolPrioritaireTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_premiere_source_disponible_et_source_effective(self):
        panne = AgentSynthetique("sol", None, None)
        ok = AgentSynthetique("sol", {"ph_eau": 7.1}, 0.6)
        r = AgentSolPrioritaire(sources=(panne, ok)).collecter(10.123, 10.456)
        self.assertEqual(r.statut, "ok")
        self.assertEqual(r.valeurs["ph_eau"], 7.1)
        self.assertEqual(r.source, SOURCE_SYNTHETIQUE)
        self.assertEqual(r.confiance, 0.6)

    def test_aucune_source_donne_indisponible(self):
        r = AgentSolPrioritaire(sources=(AgentSynthetique("sol", None, None),)).collecter(11.1, 11.2)
        self.assertNotEqual(r.statut, "ok")


class AccesOSMTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_table_vide_donne_indisponible(self):
        self.assertNotEqual(AgentAccesOSM().collecter(33.0, -7.0).statut, "ok")

    def test_distance_a_la_route_la_plus_proche(self):
        # Route nord-sud à lon -7.0 ; point ~0,01° plus à l'est (≈ 930 m à 33°N).
        RouteOSM.objects.create(osm_id=1, highway="primary", geom=LineString((-7.0, 32.9), (-7.0, 33.1), srid=4326))
        r = AgentAccesOSM().collecter(33.0, -6.99)
        self.assertEqual(r.statut, "ok")
        self.assertAlmostEqual(r.valeurs["distance_route_m"], 0.01 * 111_320 * math.cos(math.radians(33)), delta=30)

    def test_aucune_route_dans_le_rayon_borne_a_10_km(self):
        RouteOSM.objects.create(osm_id=2, highway="primary", geom=LineString((-8.0, 32.9), (-8.0, 33.1), srid=4326))
        r = AgentAccesOSM().collecter(33.0, -6.5)
        self.assertEqual(r.valeurs["distance_route_m"], 10000)
        self.assertTrue(r.valeurs["distance_minimale"])


def _passeport(observations):
    return generer_passeport(34.0, -5.0, agents=agents_synthetiques(observations))


_COMPLET = {
    "sol": {"valeurs": {"ph_eau": 7.4}, "confiance": 0.6},
    "climat": {"valeurs": {"pluviometrie_mm": 550}, "confiance": 0.85},
    "ndvi": {"valeurs": {"ndvi_moyen": 0.62}, "confiance": 0.9},
    "topo": {"valeurs": {"pente_pct": 2.0}, "confiance": 0.9},
    "acces": {"valeurs": {"distance_route_m": 400}, "confiance": 0.75},
}


class FourchetteScoreTests(SimpleTestCase):
    def test_complet_score_inchange_et_fourchette_nulle(self):
        p = _passeport(_COMPLET)
        self.assertFalse(p["score_provisoire"])
        self.assertEqual(p["score_plancher"], p["score_global"])
        self.assertEqual(p["score_plafond"], p["score_global"])

    def test_dimension_manquante_n_augmente_pas_le_score_sans_le_dire(self):
        sans_sol = {k: v for k, v in _COMPLET.items() if k != "sol"}
        p = _passeport(sans_sol)
        self.assertTrue(p["score_provisoire"])
        self.assertIn("sol", p["dimensions_indisponibles"])
        self.assertLess(p["score_plancher"], p["score_global"])
        self.assertGreater(p["score_plafond"], p["score_global"])
        self.assertTrue(p["potentiel_agronomique"]["partiel"])
        self.assertEqual(p["potentiel_agronomique"]["dimensions_manquantes"], ["sol"])

    def test_formule_plancher_plafond(self):
        detail = {
            "a": {"statut": "ok", "sous_score": 80.0, "poids_nominal": 50, "confiance": 1.0},
            "b": {"statut": "indisponible", "sous_score": None, "poids_nominal": 50, "confiance": 0.0},
        }
        f = fourchette_score(detail)
        self.assertEqual((f["score"], f["plancher"], f["plafond"]), (80.0, 40.0, 90.0))

    def test_lecture_separee_ndvi_et_acces(self):
        p = _passeport(_COMPLET)
        self.assertEqual(p["lecture_dimensions"]["etat_vegetation"], ["ndvi"])
        self.assertEqual(p["lecture_dimensions"]["accessibilite"], ["acces"])
        self.assertNotIn("ndvi", p["potentiel_agronomique"]["dimensions"])
