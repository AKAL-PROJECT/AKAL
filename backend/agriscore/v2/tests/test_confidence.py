"""Encadrement plancher/plafond selon le statut de preuve."""

import unittest

from agriscore.v2.confidence import encadrer
from agriscore.v2.profiles import PENTE, PH, SALINITE, TEXTURE, profil
from agriscore.v2.schemas import Aptitude, Observation, StatutPreuve

S1, S2, S3, N = Aptitude.S1, Aptitude.S2, Aptitude.S3, Aptitude.N
BLE = profil("ble_dur")  # pente : S1 ≤ 8, S2 ≤ 16, S3 ≤ 30


def obs(valeur, statut, **kw):
    return Observation(valeur=valeur, statut=statut, **kw)


class EncadrerTests(unittest.TestCase):
    pente = BLE.criteres[PENTE]

    def test_inconnu_non_borne(self):
        self.assertEqual(encadrer(self.pente, Observation.inconnue())[:2], (N, S1))

    def test_mesure_exacte(self):
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.MESURE))[:2], (S2, S2))

    def test_borne_incluse_dans_meilleure_classe(self):
        self.assertEqual(encadrer(self.pente, obs(8, StatutPreuve.MESURE))[:2], (S1, S1))

    def test_declare_jamais_traite_comme_mesure(self):
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.DECLARE))[:2], (S3, S2))

    def test_estime_ouvre_des_deux_cotes(self):
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.ESTIME))[:2], (S3, S1))

    def test_marge_bornee_a_n_et_s1(self):
        self.assertEqual(encadrer(self.pente, obs(2, StatutPreuve.ESTIME))[:2], (S2, S1))
        self.assertEqual(encadrer(self.pente, obs(50, StatutPreuve.ESTIME))[:2], (N, S3))

    def test_incertitude_croisee_avec_statut(self):
        # 7 ± 2 estimé → [5, 9] chevauche la borne 8 : S1…S2
        self.assertEqual(
            encadrer(self.pente, obs(7, StatutPreuve.ESTIME, incertitude=2))[:2], (S2, S1)
        )
        # 3 ± 1 estimé : l'intervalle est S1 pur, mais le statut impose sa marge
        self.assertEqual(
            encadrer(self.pente, obs(3, StatutPreuve.ESTIME, incertitude=1))[:2], (S2, S1)
        )

    def test_marge_nulle_ne_transforme_pas_en_mesure(self):  # P0-4
        sans = encadrer(self.pente, obs(10, StatutPreuve.OBSERVE))[:2]
        self.assertEqual(sans, (S3, S2))
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.OBSERVE, incertitude=0))[:2], sans)
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.ESTIME, incertitude=0))[:2], (S3, S1))

    def test_mesure_avec_incertitude_elargit(self):
        self.assertEqual(encadrer(self.pente, obs(7, StatutPreuve.MESURE, incertitude=2))[:2], (S2, S1))
        self.assertEqual(encadrer(self.pente, obs(10, StatutPreuve.MESURE, incertitude=0))[:2], (S2, S2))

    def test_preuve_plus_faible_jamais_plus_etroite(self):
        ordre = [StatutPreuve.VERIFIE, StatutPreuve.MESURE, StatutPreuve.OBSERVE, StatutPreuve.ESTIME]
        for valeur in (2, 8, 10, 20, 50):
            for u in (None, 0, 1, 5):
                largeurs = []
                for st in ordre:
                    p, c = encadrer(self.pente, obs(valeur, st, incertitude=u))[:2]
                    largeurs.append((p, -c))
                for fort, faible in zip(largeurs, largeurs[1:]):
                    self.assertLessEqual(fort[0], faible[0], (valeur, u))
                    self.assertLessEqual(fort[1], faible[1], (valeur, u))

    def test_intervalle_borne_au_domaine_physique(self):  # P0-3
        self.assertEqual(encadrer(self.pente, obs(1, StatutPreuve.MESURE, incertitude=2))[:2], (S1, S1))
        sal = profil("amandier").criteres[SALINITE]
        self.assertEqual(encadrer(sal, obs(0.5, StatutPreuve.MESURE, incertitude=1))[:2], (S1, S1))
        ph = BLE.criteres[PH]
        self.assertEqual(encadrer(ph, obs(13.5, StatutPreuve.MESURE, incertitude=2))[:2], (N, N))

    def test_declare_avec_incertitude_reste_degrade(self):
        self.assertEqual(
            encadrer(self.pente, obs(3, StatutPreuve.DECLARE, incertitude=1))[:2], (S2, S1)
        )

    def test_categoriel(self):
        texture = BLE.criteres[TEXTURE]
        self.assertEqual(encadrer(texture, obs("sableux", StatutPreuve.MESURE))[:2], (S3, S3))
        self.assertEqual(encadrer(texture, obs(" Franc ", StatutPreuve.MESURE))[:2], (S1, S1))

    def test_saisie_invalide_rejetee_pas_classee_n(self):  # P0-5
        texture = BLE.criteres[TEXTURE]
        for valeur in ("argilo-limoneux", "Frnac"):
            with self.assertRaises(ValueError):
                encadrer(texture, obs(valeur, StatutPreuve.MESURE))
        with self.assertRaises(ValueError):
            encadrer(self.pente, obs(-3, StatutPreuve.MESURE))
        with self.assertRaises(ValueError):
            encadrer(BLE.criteres[PH], obs(20, StatutPreuve.MESURE))

    def test_type_incoherent(self):
        with self.assertRaises(TypeError):
            encadrer(self.pente, obs("raide", StatutPreuve.MESURE))
        with self.assertRaises(TypeError):
            encadrer(self.pente, obs(True, StatutPreuve.MESURE))

    def test_observation_incoherente_rejetee(self):
        with self.assertRaises(ValueError):
            Observation(valeur=None, statut=StatutPreuve.MESURE)
        with self.assertRaises(ValueError):
            Observation(valeur=5, statut=StatutPreuve.INCONNU)
        with self.assertRaises(ValueError):
            Observation(valeur="  ", statut=StatutPreuve.MESURE)
        with self.assertRaises(ValueError):
            Observation(valeur="franc", statut=StatutPreuve.MESURE, incertitude=1)
        with self.assertRaises(ValueError):
            Observation(valeur=3, statut=StatutPreuve.MESURE, incertitude=float("inf"))
        with self.assertRaises(TypeError):
            Observation(valeur=[3], statut=StatutPreuve.MESURE)

if __name__ == "__main__":
    unittest.main()
