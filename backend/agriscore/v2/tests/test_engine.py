"""Agrégation FAO par facteur limitant."""

import unittest

from agriscore.v2.engine import agreger
from agriscore.v2.schemas import Aptitude, ResultatFacteur, StatutPreuve

S1, S2, S3, N = Aptitude.S1, Aptitude.S2, Aptitude.S3, Aptitude.N


def f(nom, plancher, plafond=None, statut=StatutPreuve.MESURE):
    return ResultatFacteur(nom=nom, plancher=plancher, plafond=plancher if plafond is None else plafond, statut=statut)


class AgregerTests(unittest.TestCase):
    def test_vide_refuse(self):
        with self.assertRaises(ValueError):
            agreger([])

    def test_facteur_limitant_le_plus_defavorable(self):
        a = agreger([f("profondeur", S1), f("pente", S3), f("ph", S2)])
        self.assertEqual((a.plancher, a.plafond), (S3, S3))
        self.assertFalse(a.conditionnel)
        self.assertEqual(a.facteurs_limitants, ("pente",))

    def test_tout_s1_aucun_limitant(self):
        a = agreger([f("profondeur", S1), f("pente", S1)])
        self.assertEqual(a.plafond, S1)
        self.assertEqual(a.facteurs_limitants, ())

    def test_exemple_inconnue(self):
        # profondeur S1, pente S2, salinité inconnue → plancher N, plafond S2
        a = agreger([
            f("profondeur", S1), f("pente", S2),
            f("salinite", N, S1, StatutPreuve.INCONNU),
        ])
        self.assertEqual((a.plancher, a.plafond), (N, S2))
        self.assertTrue(a.conditionnel)
        self.assertEqual(a.facteurs_limitants, ("pente",))
        self.assertEqual(a.facteurs_incertains, ("salinite",))

    def test_plafond_plus_defavorable_que_plancher_refuse(self):
        with self.assertRaises(ValueError):
            ResultatFacteur(nom="x", plancher=S1, plafond=S3, statut=StatutPreuve.MESURE)


if __name__ == "__main__":
    unittest.main()
