"""
Tests de l'intégration Django d'AgriScore v2 (expérimental).

Les 41 tests du moteur pur vivent dans agriscore/v2/tests/ (sans Django).
"""

import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from agriscore.models import ConfigurationAgriScore
from agriscore.v2.profiles import PROFIL_VERSION, profil
from agriscore.v2.schemas import MOTEUR_VERSION
from agriscore_v2.empreinte import empreinte, instantane
from agriscore_v2.models import EvaluationAgriScoreV2
from annonces.models import Parcelle

BACKEND = Path(__file__).resolve().parent.parent

OBS_SAISS = {
    'profondeur_sol_cm': {'valeur': 120, 'statut': 'mesure', 'source': 'fosse pédologique'},
    'texture_sol': {'valeur': 'franc', 'statut': 'mesure'},
    'pente_pct': {'valeur': 3, 'statut': 'mesure', 'source': 'relevé GPS'},
    'salinite_ece_dsm': {'valeur': 1.0, 'statut': 'mesure', 'source': 'labo'},
    'pluviometrie_mm': {'valeur': 550, 'statut': 'estime', 'source': 'CHIRPS', 'incertitude': 40},
    'ph_eau': {'valeur': 7.2, 'statut': 'mesure', 'source': 'labo'},
}


def _url_evaluations(parcelle_id):
    return f'/api/agriscore-v2/parcelles/{parcelle_id}/evaluations/'


def _url_detail(pk):
    return f'/api/agriscore-v2/evaluations/{pk}/'


@override_settings(AGRISCORE_V2_ACTIF=True)
class AgriScoreV2APITests(APITestCase):
    def setUp(self):
        User = get_user_model()
        self.parcelle = Parcelle.objects.create(surface_ha=Decimal('2.50'), latitude=33.9, longitude=-5.5)
        self.habilite = User.objects.create_user(email='agro@akal.ma', password='x', nom='A', prenom='G')
        self.habilite.user_permissions.add(
            Permission.objects.get(codename='add_evaluationagriscorev2'),
            Permission.objects.get(codename='view_evaluationagriscorev2'),
        )
        self.lecteur = User.objects.create_user(email='lecteur@akal.ma', password='x', nom='L', prenom='E')
        self.lecteur.user_permissions.add(Permission.objects.get(codename='view_evaluationagriscorev2'))
        self.vendeur = User.objects.create_user(
            email='vendeur@akal.ma', password='x', nom='V', prenom='E', role='VENDEUR',
        )

    def _evaluer(self, culture='ble_dur', observations=None, parcelle=None, user=None):
        self.client.force_authenticate(user or self.habilite)
        corps = {'culture': culture}
        if observations is not None:
            corps['observations'] = observations
        return self.client.post(_url_evaluations((parcelle or self.parcelle).id), corps, format='json')

    # ── Création et persistance ───────────────────────────────────────

    def test_creation_et_persistance_du_resultat(self):
        rep = self._evaluer(observations=OBS_SAISS)
        self.assertEqual(rep.status_code, 201, rep.content)
        corps = rep.json()
        evaluation = EvaluationAgriScoreV2.objects.get(pk=corps['id'])
        self.assertEqual(evaluation.parcelle_id, self.parcelle.id)
        self.assertEqual(evaluation.culture, 'ble_dur')
        self.assertEqual(evaluation.evalue_par, self.habilite)
        self.assertTrue(evaluation.experimental)
        self.assertEqual(evaluation.resultat, corps['resultat'])
        self.assertEqual(evaluation.resultat['moteur_version'], MOTEUR_VERSION)
        self.assertEqual(evaluation.donnees_entree['pluviometrie_mm']['source'], 'CHIRPS')
        self.assertEqual(evaluation.donnees_entree['pluviometrie_mm']['statut'], 'estime')
        # Parcelle idéale, pluie estimée : fourchette S2…S1, pas une classe certaine.
        self.assertEqual((corps['resultat']['plancher'], corps['resultat']['plafond']), ('S2', 'S1'))
        self.assertIsNone(corps['resultat']['classe'])
        self.assertTrue(corps['experimental'])
        self.assertTrue(any('hypothèses' in a for a in corps['avertissements']))

    def test_conservation_version_et_empreinte_du_referentiel(self):
        rep = self._evaluer(observations=OBS_SAISS)
        evaluation = EvaluationAgriScoreV2.objects.get(pk=rep.json()['id'])
        attendu = instantane(profil('ble_dur'))
        self.assertEqual(evaluation.moteur_version, MOTEUR_VERSION)
        self.assertEqual(evaluation.profil_version, PROFIL_VERSION)
        self.assertEqual(evaluation.referentiel, attendu)
        self.assertEqual(evaluation.referentiel_empreinte, empreinte(attendu))
        self.assertEqual(
            evaluation.referentiel['culture']['criteres']['pente_pct']['bandes'][0], ['S1', 0.0, 8],
        )

    def test_evaluation_ancienne_inchangee_apres_modification_des_profils(self):
        ancienne = EvaluationAgriScoreV2.objects.get(pk=self._evaluer(observations=OBS_SAISS).json()['id'])
        modifie = instantane(profil('ble_dur'))
        modifie['culture']['criteres']['pente_pct']['bandes'][0] = ['S1', 0.0, 5]
        with patch('agriscore_v2.services.instantane', return_value=modifie):
            nouvelle = EvaluationAgriScoreV2.objects.get(pk=self._evaluer(observations=OBS_SAISS).json()['id'])
        ancienne.refresh_from_db()
        self.assertNotEqual(ancienne.referentiel_empreinte, nouvelle.referentiel_empreinte)
        self.assertEqual(ancienne.referentiel['culture']['criteres']['pente_pct']['bandes'][0], ['S1', 0.0, 8])

    def test_evaluation_jamais_modifiee(self):
        evaluation = EvaluationAgriScoreV2.objects.get(pk=self._evaluer().json()['id'])
        evaluation.culture = 'orge'
        with self.assertRaises(ValueError):
            evaluation.save()

    # ── Consultation ──────────────────────────────────────────────────

    def test_consultation_detail_et_historique(self):
        cree = self._evaluer(observations=OBS_SAISS).json()
        self._evaluer(culture='olivier', observations=OBS_SAISS)
        self.client.force_authenticate(self.lecteur)

        detail = self.client.get(_url_detail(cree['id']))
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json(), cree)

        historique = self.client.get(_url_evaluations(self.parcelle.id))
        self.assertEqual(historique.status_code, 200)
        cultures = [e['culture'] for e in historique.json()['evaluations']]
        self.assertEqual(sorted(cultures), ['ble_dur', 'olivier'])

    # ── Absence de données : rien n'est inventé ──────────────────────

    def test_aucune_donnee_tout_inconnu(self):
        nue = Parcelle.objects.create(surface_ha=Decimal('1.00'))
        rep = self._evaluer(parcelle=nue)
        self.assertEqual(rep.status_code, 201, rep.content)
        r = rep.json()['resultat']
        self.assertEqual((r['plancher'], r['plafond'], r['classe']), ('N', 'S1', None))
        self.assertTrue(all(f['statut'] == 'inconnu' for f in r['facteurs']))
        self.assertEqual(r['donnees_utilisees'], {})
        self.assertTrue(any('acces_eau non renseigné' in n for n in rep.json()['notes_entree']))

    def test_champs_parcelle_convertis_sans_interpretation(self):
        irriguee = Parcelle.objects.create(surface_ha=Decimal('1.00'), acces_eau='irriguee', topographie='pentu')
        d = self._evaluer(culture='agrumes', parcelle=irriguee).json()
        obs = d['resultat']['donnees_utilisees']
        self.assertEqual(obs['irrigation_disponible']['valeur'], True)
        self.assertEqual(obs['irrigation_disponible']['statut'], 'declare')
        self.assertEqual(obs['irrigation_disponible']['source'], 'annonces.Parcelle.acces_eau')
        self.assertNotIn('pente_pct', obs)  # « pentu » n'est pas une pente en %
        self.assertTrue(any('topographie' in n for n in d['notes_entree']))

        mixte = Parcelle.objects.create(surface_ha=Decimal('1.00'), acces_eau='mixte')
        d = self._evaluer(culture='agrumes', parcelle=mixte).json()
        self.assertNotIn('irrigation_disponible', d['resultat']['donnees_utilisees'])

    def test_valeur_fournie_remplace_celle_de_la_parcelle_et_est_notee(self):
        bour = Parcelle.objects.create(surface_ha=Decimal('1.00'), acces_eau='bour')
        d = self._evaluer(parcelle=bour, observations={
            'irrigation_disponible': {'valeur': True, 'statut': 'verifie', 'source': 'visite'},
        }).json()
        self.assertEqual(d['resultat']['donnees_utilisees']['irrigation_disponible']['statut'], 'verifie')
        self.assertTrue(any('remplace' in n for n in d['notes_entree']))

    def test_cultures_irriguees_signalees_non_validees(self):
        for culture in ('agrumes', 'tomate'):
            d = self._evaluer(culture=culture, observations=OBS_SAISS).json()
            self.assertTrue(any('irrigué' in a for a in d['avertissements']), culture)
        d = self._evaluer(culture='orge', observations=OBS_SAISS).json()
        self.assertFalse(any('irrigué' in a for a in d['avertissements']))

    # ── Erreurs de saisie ─────────────────────────────────────────────

    def test_erreurs_de_saisie_400_sans_persistance(self):
        cas = [
            ('cafe', {}, 'culture'),
            (None, {}, 'culture'),
            ('ble_dur', {'pente': {'valeur': 3, 'statut': 'mesure'}}, 'observations.pente'),
            ('ble_dur', {'pente_pct': {'valeur': 3, 'statut': 'certain'}}, 'observations.pente_pct.statut'),
            ('ble_dur', {'pente_pct': {'valeur': 5, 'statut': 'inconnu'}}, 'observations.pente_pct'),
            ('ble_dur', {'pente_pct': {'valeur': [3], 'statut': 'mesure'}}, 'observations.pente_pct'),
            ('ble_dur', {'pente_pct': 3}, 'observations.pente_pct'),
            ('ble_dur', {'pente_pct': {'valeur': -3, 'statut': 'mesure'}}, 'observations'),
            ('ble_dur', {'ph_eau': {'valeur': 20, 'statut': 'mesure'}}, 'observations'),
            ('ble_dur', {'texture_sol': {'valeur': 'Frnac', 'statut': 'mesure'}}, 'observations'),
            ('agrumes', {'irrigation_disponible': {'valeur': 'oui', 'statut': 'declare'}}, 'observations'),
        ]
        for culture, observations, champ in cas:
            with self.subTest(culture=culture, observations=observations):
                rep = self._evaluer(culture=culture, observations=observations)
                self.assertEqual(rep.status_code, 400, rep.content)
                self.assertEqual(rep.json()['code'], 'saisie_invalide')
                self.assertEqual(rep.json()['champ'], champ)
        self.assertEqual(EvaluationAgriScoreV2.objects.count(), 0)

    def test_observations_non_objet_400(self):
        self.client.force_authenticate(self.habilite)
        rep = self.client.post(
            _url_evaluations(self.parcelle.id), {'culture': 'orge', 'observations': [1]}, format='json',
        )
        self.assertEqual(rep.status_code, 400)

    # ── Parcelles et évaluations inexistantes ────────────────────────

    def test_parcelle_inexistante_404(self):
        inconnue = '00000000-0000-0000-0000-000000000000'
        self.client.force_authenticate(self.habilite)
        self.assertEqual(self.client.post(_url_evaluations(inconnue), {'culture': 'orge'}, format='json').status_code, 404)
        self.assertEqual(self.client.get(_url_evaluations(inconnue)).status_code, 404)
        self.assertEqual(self.client.get(_url_detail(inconnue)).status_code, 404)

    # ── Permissions ───────────────────────────────────────────────────

    def test_anonyme_401(self):
        self.assertEqual(self.client.post(_url_evaluations(self.parcelle.id), {'culture': 'orge'}, format='json').status_code, 401)
        self.assertEqual(self.client.get(_url_evaluations(self.parcelle.id)).status_code, 401)

    def test_compte_sans_permission_403_meme_proprietaire_d_annonce(self):
        self.client.force_authenticate(self.vendeur)
        self.assertEqual(self.client.post(_url_evaluations(self.parcelle.id), {'culture': 'orge'}, format='json').status_code, 403)
        self.assertEqual(self.client.get(_url_evaluations(self.parcelle.id)).status_code, 403)
        self.assertEqual(EvaluationAgriScoreV2.objects.count(), 0)

    def test_lecteur_peut_consulter_mais_pas_evaluer(self):
        rep = self._evaluer(user=self.lecteur)
        self.assertEqual(rep.status_code, 403)
        self.assertEqual(self.client.get(_url_evaluations(self.parcelle.id)).status_code, 200)

    @override_settings(AGRISCORE_V2_ACTIF=False)
    def test_desactive_par_defaut_404_meme_pour_superuser(self):
        admin = get_user_model().objects.create_superuser(email='root@akal.ma', password='x', nom='R', prenom='O')
        self.client.force_authenticate(admin)
        self.assertEqual(self.client.post(_url_evaluations(self.parcelle.id), {'culture': 'orge'}, format='json').status_code, 404)
        self.assertEqual(self.client.get(_url_evaluations(self.parcelle.id)).status_code, 404)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(_url_evaluations(self.parcelle.id)).status_code, 404)
        self.assertEqual(EvaluationAgriScoreV2.objects.count(), 0)


class DrapeauParDefautTests(APITestCase):
    def test_drapeau_faux_par_defaut_dans_les_settings(self):
        from django.conf import settings
        self.assertFalse(settings.AGRISCORE_V2_ACTIF)


class MoteurIndependantDeDjangoTests(APITestCase):
    def test_le_moteur_pur_n_importe_pas_django(self):
        code = (
            "import sys, agriscore.v2, agriscore_v2.empreinte; "
            "assert not [m for m in sys.modules if m == 'django' or m.startswith('django.')], 'django importé'"
        )
        sortie = subprocess.run([sys.executable, '-c', code], cwd=BACKEND, capture_output=True, text=True)
        self.assertEqual(sortie.returncode, 0, sortie.stderr)


@override_settings(
    AGRISCORE_V2_ACTIF=True,
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
)
class NonRegressionV1Tests(APITestCase):
    def test_passeport_v1_inchange_et_v2_n_ecrit_rien(self):
        cache.clear()
        self.addCleanup(cache.clear)
        ConfigurationAgriScore.objects.update_or_create(pk=1, defaults={'actif': False})
        parcelle = Parcelle.objects.create(surface_ha=Decimal('2.50'), latitude=31.63, longitude=-7.99)
        rep = self.client.get(f'/api/parcelles/{parcelle.id}/passeport/')
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.json()['mode'], 'simule')
        self.assertEqual(set(rep.json()['dimensions']), {'sol', 'climat', 'ndvi', 'topo', 'acces'})
        self.assertEqual(EvaluationAgriScoreV2.objects.count(), 0)
