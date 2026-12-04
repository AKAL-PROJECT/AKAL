"""Scénarios bout en bout sur des parcelles fictives."""

import json
import unittest

from agriscore.v2 import PROFILS, Aptitude, EntreeParcelle, Observation, StatutPreuve, evaluer
from agriscore.v2.profiles import PENTE, PH, PLUVIO, PROFONDEUR, SALINITE, TEXTURE
from agriscore.v2.factors import ECW, IRRIGATION, VOLUME_EAU

S1, S2, S3, N = Aptitude.S1, Aptitude.S2, Aptitude.S3, Aptitude.N
M, D, E, V = StatutPreuve.MESURE, StatutPreuve.DECLARE, StatutPreuve.ESTIME, StatutPreuve.VERIFIE


def parcelle(statut=M, **valeurs):
    return EntreeParcelle(
        parcelle_id="test",
        observations={k: Observation(valeur=v, statut=statut) for k, v in valeurs.items()},
    )


def eau(valeurs, irrigation=None, volume=None, ecw=None):
    """Parcelle mesurée + observations sur l'eau : (valeur, statut[, incertitude])."""
    obs = {k: Observation(valeur=v, statut=M) for k, v in valeurs.items()}
    for cle, spec in ((IRRIGATION, irrigation), (VOLUME_EAU, volume), (ECW, ecw)):
        if spec:
            obs[cle] = Observation(valeur=spec[0], statut=spec[1],
                                   incertitude=spec[2] if len(spec) > 2 else None)
    return EntreeParcelle(observations=obs)


SAISS = dict(**{PROFONDEUR: 120, TEXTURE: "franc", PENTE: 3, SALINITE: 1.0, PLUVIO: 550, PH: 7.2})


class ScenariosTests(unittest.TestCase):
    def test_parcelle_ideale_ble_s1_certain(self):
        r = evaluer(parcelle(**SAISS), "ble_dur")
        self.assertEqual(r.classe, S1)
        self.assertFalse(r.conditionnel)
        self.assertEqual(r.facteurs_limitants, ())

    def test_salinite_inconnue_rend_conditionnel(self):
        valeurs = {k: v for k, v in SAISS.items() if k != SALINITE}
        valeurs[PENTE] = 12  # S2 pour le blé
        r = evaluer(parcelle(**valeurs), "ble_dur")
        self.assertIsNone(r.classe)
        self.assertEqual((r.plancher, r.plafond), (N, S2))
        self.assertEqual(r.facteurs_limitants, (PENTE,))
        self.assertEqual(r.facteurs_incertains, (SALINITE,))

    def test_meme_parcelle_toutes_declarees_moins_sure(self):
        r = evaluer(parcelle(statut=D, **SAISS), "ble_dur")
        self.assertEqual((r.plancher, r.plafond), (S2, S1))
        self.assertIn("donnees_declaratives", [x.code for x in r.risques])

    def test_agrumes_sans_irrigation_connue(self):
        r = evaluer(parcelle(**SAISS), "agrumes")
        self.assertEqual((r.plancher, r.plafond), (N, S1))
        self.assertIn(PLUVIO, r.facteurs_incertains)

    def test_agrumes_irrigation_declaree_ne_releve_pas_le_plancher(self):
        e = parcelle(**SAISS)
        obs = dict(e.observations, irrigation_disponible=Observation(valeur=True, statut=D))
        r = evaluer(EntreeParcelle(observations=obs), "agrumes")
        self.assertEqual((r.plancher, r.plafond), (N, S1))
        self.assertIn("droit_eau_non_verifie", [x.code for x in r.risques])

    def test_agrumes_irrigation_mesuree_sans_volume_plancher_inchange(self):  # P0-2
        r = evaluer(eau(SAISS, irrigation=(True, M)), "agrumes")
        self.assertEqual((r.plancher, r.plafond), (N, S1))

    def test_eau_verifiee_mais_insuffisante_ou_saline(self):  # P0-2
        insuffisante = eau(SAISS, irrigation=(True, V), volume=(2000, M), ecw=(0.5, M))
        saline = eau(SAISS, irrigation=(True, V), volume=(9000, M), ecw=(8.0, M))
        ecw_declaree = eau(SAISS, irrigation=(True, V), volume=(9000, M), ecw=(0.5, D))
        volume_estime = eau(SAISS, irrigation=(True, V), volume=(9000, E), ecw=(0.5, M))
        for e in (insuffisante, saline, ecw_declaree, volume_estime):
            r = evaluer(e, "agrumes")
            self.assertEqual((r.plancher, r.plafond), (N, S1))

    def test_volume_limite_avec_incertitude_insuffisant(self):
        e = eau(SAISS, irrigation=(True, M), volume=(8500, M, 1000), ecw=(0.5, M))
        self.assertEqual(evaluer(e, "agrumes").plancher, N)

    def test_eau_prouvee_releve_le_plancher(self):
        e = eau(SAISS, irrigation=(True, M), volume=(9000, M), ecw=(0.5, M))
        r = evaluer(e, "agrumes")
        self.assertEqual((r.plancher, r.plafond), (S1, S1))
        self.assertIn("droit_eau_non_verifie", [x.code for x in r.risques])

    def test_pluie_inconnue_eau_prouvee_plancher_inchange(self):
        valeurs = {k: v for k, v in SAISS.items() if k != PLUVIO}
        e = eau(valeurs, irrigation=(True, M), volume=(9000, M), ecw=(0.5, M))
        self.assertEqual((evaluer(e, "agrumes").plancher, evaluer(e, "agrumes").plafond), (N, S1))

    def test_irrigation_ne_compense_pas_exces_de_pluie(self):  # P0-1
        trop = dict(SAISS, **{PLUVIO: 1500})
        sans = evaluer(parcelle(**trop), "ble_dur")
        self.assertEqual(sans.classe, N)
        for statut in (D, M, V):
            avec = evaluer(eau(trop, irrigation=(True, statut), volume=(9000, M), ecw=(0.5, M)), "ble_dur")
            self.assertEqual((avec.plancher, avec.plafond), (N, N), statut)

    def test_exces_plausible_bloque_le_plancher(self):
        e = eau({**SAISS}, irrigation=(True, M), volume=(9000, M), ecw=(0.5, M))
        obs = dict(e.observations, **{PLUVIO: Observation(valeur=800, statut=M, incertitude=100)})
        r = evaluer(EntreeParcelle(observations=obs), "ble_dur")
        f = next(x for x in r.facteurs if x.nom == PLUVIO)
        self.assertEqual((f.plancher, f.plafond), (S2, S1))

    def test_irrigation_non_booleenne_rejetee(self):
        for valeur in (1, "oui"):
            e = parcelle(**SAISS)
            obs = dict(e.observations, irrigation_disponible=Observation(valeur=valeur, statut=M))
            with self.assertRaises(TypeError):
                evaluer(EntreeParcelle(observations=obs), "agrumes")

    def test_saisie_invalide_rejetee_bout_en_bout(self):  # P0-5
        for k, v in ((TEXTURE, "Frnac"), (PENTE, -3), (PH, 20)):
            with self.assertRaises(ValueError):
                evaluer(parcelle(**dict(SAISS, **{k: v})), "ble_dur")

    def test_amandier_sur_sol_sale_n(self):
        r = evaluer(parcelle(**dict(SAISS, **{SALINITE: 6.0})), "amandier")
        self.assertEqual(r.classe, N)
        self.assertEqual(r.facteurs_limitants, (SALINITE,))

    def test_ecw_jamais_convertie_en_ece(self):
        valeurs = {k: v for k, v in SAISS.items() if k != SALINITE}
        r = evaluer(parcelle(**valeurs, **{ECW: 4.0}), "orge")
        f = next(x for x in r.facteurs if x.nom == SALINITE)
        self.assertEqual(f.statut, StatutPreuve.INCONNU)
        codes = [x.code for x in r.risques]
        self.assertIn("ecw_non_convertie", codes)
        self.assertIn("salinisation_eau", codes)

    def test_risques_n_influencent_pas_la_classe(self):
        base = evaluer(parcelle(**dict(SAISS, **{PENTE: 14})), "olivier")
        self.assertIn("erosion", [x.code for x in base.risques])
        self.assertEqual(base.classe, S1)  # 14 % reste S1 pour l'olivier

    def test_six_cultures_evaluables_et_seuils_signales(self):
        self.assertEqual(len(PROFILS), 6)
        for code in PROFILS:
            r = evaluer(parcelle(**SAISS), code)
            self.assertEqual(len(r.seuils_non_valides), 6, code)

    def test_resultat_persistable_json(self):
        r = evaluer(parcelle(statut=E, **SAISS), "olivier")
        d = r.to_dict()
        json.dumps(d)
        self.assertEqual(d["moteur_version"], r.moteur_version)
        self.assertEqual(d["donnees_utilisees"][PENTE]["statut"], "estime")
        self.assertEqual(len(d["facteurs"]), 6)
        self.assertIn(d["classe"], (None, "S1", "S2", "S3", "N"))

    def test_culture_inconnue(self):
        with self.assertRaises(ValueError):
            evaluer(parcelle(**SAISS), "cafe")


if __name__ == "__main__":
    unittest.main()
