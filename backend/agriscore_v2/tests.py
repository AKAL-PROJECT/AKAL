"""
Tests de l'intégration Django d'AgriScore v2 (expérimental).

Les 41 tests du moteur pur vivent dans agriscore/v2/tests/ (sans Django).
"""

import json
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
from agriscore.v2 import PROFILS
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


@override_settings(AGRISCORE_V2_ACTIF=True)
class AgriScoreV2OutilInterneTests(APITestCase):
    """Endpoints servant l'écran interne /agriscore-v2 du front."""

    def setUp(self):
        User = get_user_model()
        self.parcelle = Parcelle.objects.create(surface_ha=Decimal('2.50'), acces_eau='bour')
        self.autre = Parcelle.objects.create(surface_ha=Decimal('1.00'))
        self.habilite = User.objects.create_user(email='agro@akal.ma', password='x', nom='A', prenom='G')
        self.habilite.user_permissions.add(
            Permission.objects.get(codename='add_evaluationagriscorev2'),
            Permission.objects.get(codename='view_evaluationagriscorev2'),
        )
        self.vendeur = User.objects.create_user(email='v@akal.ma', password='x', nom='V', prenom='E')

    def test_referentiel_expose_toutes_les_cultures_et_leurs_seuils(self):
        self.client.force_authenticate(self.habilite)
        rep = self.client.get('/api/agriscore-v2/referentiel/')
        self.assertEqual(rep.status_code, 200)
        corps = rep.json()
        self.assertEqual({c['code'] for c in corps['cultures']}, {'ble_dur', 'orge', 'olivier', 'amandier', 'agrumes', 'tomate'})
        olivier = next(c for c in corps['cultures'] if c['code'] == 'olivier')
        self.assertEqual(olivier, instantane(profil('olivier'))['culture'])
        self.assertIn('inconnu', corps['statuts'])
        self.assertIn('irrigation_disponible', corps['annexes'])

    def test_liste_des_parcelles_avec_compteur_et_recherche(self):
        self.client.force_authenticate(self.habilite)
        self.client.post(f'/api/agriscore-v2/parcelles/{self.parcelle.id}/evaluations/', {'culture': 'orge'}, format='json')
        rep = self.client.get('/api/agriscore-v2/parcelles/')
        self.assertEqual(rep.status_code, 200)
        parcelles = rep.json()['parcelles']
        # La parcelle déjà évaluée remonte en tête.
        self.assertEqual(parcelles[0]['id'], str(self.parcelle.id))
        self.assertEqual(parcelles[0]['nb_evaluations'], 1)
        self.assertEqual(parcelles[0]['acces_eau'], 'bour')
        self.assertEqual(parcelles[1]['nb_evaluations'], 0)
        self.assertIsNone(parcelles[1]['derniere_evaluation'])
        self.assertEqual(self.client.get('/api/agriscore-v2/parcelles/?q=introuvable').json()['parcelles'], [])

    def test_parcelle_geolocalisee_affiche_et_recherche_sa_commune_officielle(self):
        from django.contrib.gis.geos import MultiPolygon, Polygon
        from geo.models import CommuneGeom, ProvinceGeom, RegionOfficielle

        carre = MultiPolygon(Polygon.from_bbox((-5.6, 33.4, -5.4, 33.6)), srid=4326)
        region = RegionOfficielle.objects.create(code=3, slug='fes-meknes', nom='Fès-Meknès')
        province = ProvinceGeom.objects.create(iso='MA-03-131', nom='Meknès', region=region, geom=carre)
        commune = CommuneGeom.objects.create(
            source_fid=1, libelle='CR AIN TAOUJDATE', nom_affichage='Aïn Taoujdate',
            province=province, geom=carre,
        )
        self.parcelle.commune_geom = commune
        self.parcelle.save(update_fields=['commune_geom'])
        self.client.force_authenticate(self.habilite)
        corps = self.client.get(f'/api/agriscore-v2/parcelles/{self.parcelle.id}/evaluations/').json()
        self.assertEqual(corps['parcelle']['commune'], commune.nom_affichage)
        trouvees = self.client.get('/api/agriscore-v2/parcelles/', {'q': commune.nom_affichage}).json()['parcelles']
        self.assertIn(str(self.parcelle.id), [p['id'] for p in trouvees])

    def test_historique_inclut_le_resume_de_la_parcelle(self):
        self.client.force_authenticate(self.habilite)
        corps = self.client.get(f'/api/agriscore-v2/parcelles/{self.parcelle.id}/evaluations/').json()
        self.assertEqual(corps['parcelle']['id'], str(self.parcelle.id))
        self.assertEqual(corps['parcelle']['surface_ha'], '2.50')

    def test_nouveaux_endpoints_refuses_sans_permission(self):
        self.client.force_authenticate(self.vendeur)
        self.assertEqual(self.client.get('/api/agriscore-v2/referentiel/').status_code, 403)
        self.assertEqual(self.client.get('/api/agriscore-v2/parcelles/').status_code, 403)

    @override_settings(AGRISCORE_V2_ACTIF=False)
    def test_nouveaux_endpoints_introuvables_si_desactive(self):
        self.client.force_authenticate(self.habilite)
        self.assertEqual(self.client.get('/api/agriscore-v2/referentiel/').status_code, 404)
        self.assertEqual(self.client.get('/api/agriscore-v2/parcelles/').status_code, 404)

    def test_me_expose_peut_agriscore_v2(self):
        self.client.force_authenticate(self.habilite)
        self.assertTrue(self.client.get('/api/auth/me/').json()['peut_agriscore_v2'])
        self.client.force_authenticate(self.vendeur)
        self.assertFalse(self.client.get('/api/auth/me/').json()['peut_agriscore_v2'])

    @override_settings(AGRISCORE_V2_ACTIF=False)
    def test_me_peut_agriscore_v2_faux_si_desactive(self):
        self.client.force_authenticate(self.habilite)
        self.assertFalse(self.client.get('/api/auth/me/').json()['peut_agriscore_v2'])


# ── Collecte automatique (agriscore_v2/collecte.py) ──────────────────────

from agriscore.agent_result import AgentResult  # noqa: E402
from agriscore.v2 import EntreeParcelle, Observation, StatutPreuve, evaluer  # noqa: E402
from agriscore_v2 import collecte as module_collecte  # noqa: E402

DATE_COLLECTE = '2026-12-01T10:00:00+00:00'


def _faux_agent(dimension, valeurs, statut='ok', appels=None):
    """Fabrique d'agent sans réseau : renvoie un AgentResult figé."""

    class _Agent:
        def collecter(self, lat, lon):
            if appels is not None:
                appels.append((dimension, lat, lon))
            return AgentResult(
                dimension=dimension, statut=statut, mode='reel',
                valeurs=valeurs if statut == 'ok' else {}, source='test',
                date_collecte=DATE_COLLECTE, confiance=0.7 if statut == 'ok' else 0.0,
                resolution_m=250, zone_tampon_m=0,
            )

    return _Agent


VALEURS_ISDA = {
    'ph_eau': 7.4, 'ph_eau_ecart_type': 0.5, 'texture_usda': 'argile', 'type_sol': 'argileux',
    'profondeur_sol_cm': 120, 'profondeur_plafonnee': False, 'profondeur_sol_ecart_type': 40,
}


def _agents(appels=None, valeurs_isda=None, **pannes):
    return {
        'isdasoil': _faux_agent(
            'sol', VALEURS_ISDA if valeurs_isda is None else valeurs_isda, pannes.get('isdasoil', 'ok'), appels,
        ),
        'soilgrids': _faux_agent('sol', {'ph_eau': 7.2, 'type_sol': 'franc'}, pannes.get('soilgrids', 'ok'), appels),
        'chirps': _faux_agent('climat', {'pluviometrie_mm': 475.1}, pannes.get('chirps', 'ok'), appels),
        'copdem30': _faux_agent('topo', {'pente_pct': 2.0, 'altitude_m': 99.0}, pannes.get('copdem30', 'ok'), appels),
    }


@override_settings(AGRISCORE_V2_ACTIF=True)
class CollecteAutomatiqueTests(APITestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user = User.objects.create_user(email='collecte@akal.ma', password='x', nom='C', prenom='O')
        self.user.user_permissions.add(
            Permission.objects.get(codename='add_evaluationagriscorev2'),
            Permission.objects.get(codename='view_evaluationagriscorev2'),
        )
        self.client.force_authenticate(self.user)
        self.exacte = Parcelle.objects.create(
            surface_ha=Decimal('3'), latitude=33.95, longitude=-6.6, acces_eau='bour',
        )
        self.commune = Parcelle.objects.create(
            surface_ha=Decimal('3'), latitude=31.6, longitude=-8.0,
            metadata={'geoloc_precision': 'commune', 'culture': ['Olivier']},
        )
        self.sans_position = Parcelle.objects.create(surface_ha=Decimal('3'))
        self.appels = []

    def _poster(self, parcelle, corps):
        with patch.dict(module_collecte.AGENTS, _agents(self.appels)):
            return self.client.post(_url_evaluations(parcelle.id), corps, format='json')

    def test_parcelle_localisee_facteurs_collectes_en_estime_avec_source_et_date(self):
        rep = self._poster(self.exacte, {'culture': 'olivier', 'collecte_automatique': True})
        self.assertEqual(rep.status_code, 201, rep.content)
        donnees = rep.json()['resultat']['donnees_utilisees']
        self.assertEqual(
            {k: (v['valeur'], v['statut']) for k, v in donnees.items()},
            {
                # iSDAsoil est prioritaire sur SoilGrids pour le sol, et fournit la profondeur.
                'ph_eau': (7.4, 'estime'), 'texture_sol': ('argileux', 'estime'),
                'profondeur_sol_cm': (120, 'estime'),
                'pluviometrie_mm': (475.1, 'estime'), 'pente_pct': (2.0, 'estime'),
                'irrigation_disponible': (False, 'declare'),  # de l'annonce, inchangé
            },
        )
        self.assertEqual(donnees['ph_eau']['source'], 'iSDAsoil v1 (iSDA)')
        self.assertEqual(donnees['pente_pct']['source'], 'Copernicus DEM GLO-30')
        self.assertEqual(donnees['pluviometrie_mm']['date'], DATE_COLLECTE)
        # Écart-type publié par iSDAsoil → incertitude ; confiance d'agent ≠ marge inventée.
        self.assertEqual(donnees['ph_eau']['incertitude'], 0.5)
        self.assertEqual(donnees['profondeur_sol_cm']['incertitude'], 40)
        self.assertIsNone(donnees['texture_sol']['incertitude'])
        self.assertIsNone(donnees['pente_pct']['incertitude'])
        self.assertEqual(len(self.appels), 4)  # iSDAsoil, SoilGrids, ERA5, GLO-90

    def test_resultat_strictement_celui_du_moteur_sur_les_donnees_collectees(self):
        rep = self._poster(self.exacte, {'culture': 'olivier', 'collecte_automatique': True})
        resultat = rep.json()['resultat']
        entree = EntreeParcelle(parcelle_id=str(self.exacte.pk), observations={
            k: Observation(
                valeur=v['valeur'], statut=StatutPreuve(v['statut']), source=v['source'],
                unite=v['unite'], incertitude=v['incertitude'], date=v['date'],
            ) for k, v in resultat['donnees_utilisees'].items()
        })
        self.assertEqual(evaluer(entree, 'olivier').to_dict(), resultat)
        # Salinité toujours sans source : le moteur ne peut pas exclure N.
        self.assertEqual(resultat['plancher'], 'N')
        self.assertIn('salinite_ece_dsm', resultat['facteurs_incertains'])

    def test_localisation_commune_seule_la_pluie_est_utilisee(self):
        rep = self._poster(self.commune, {'culture': 'orge', 'collecte_automatique': True})
        corps = rep.json()
        donnees = corps['resultat']['donnees_utilisees']
        self.assertEqual(set(donnees), {'pluviometrie_mm'})
        self.assertEqual(donnees['pluviometrie_mm']['source'], 'CHIRPS v3 (Climate Hazards Center, UCSB) — centre de la commune')
        self.assertEqual([a[0] for a in self.appels], ['climat'])
        self.assertTrue(any('SoilGrids' in n and 'trop imprécise' in n for n in corps['notes_entree']))
        self.assertTrue(any('centre de la commune' in n for n in corps['notes_entree']))

    def test_localisation_region_aucune_source(self):
        self.commune.metadata = {'geoloc_precision': 'region'}
        self.commune.save()
        rep = self._poster(self.commune, {'culture': 'orge', 'collecte_automatique': True})
        self.assertEqual(rep.json()['resultat']['donnees_utilisees'], {})
        self.assertEqual(self.appels, [])

    def test_sans_position_aucun_appel_et_resultat_indetermine(self):
        rep = self._poster(self.sans_position, {'culture': 'ble_dur', 'collecte_automatique': True})
        self.assertEqual(rep.status_code, 201)
        r = rep.json()['resultat']
        self.assertEqual((r['plafond'], r['plancher']), ('S1', 'N'))
        self.assertEqual(self.appels, [])
        self.assertTrue(any('pas de position' in n for n in rep.json()['notes_entree']))

    def test_interrupteur_admin_coupe_la_collecte_sans_valeurs_simulees(self):
        config = ConfigurationAgriScore.charger()
        config.actif = False
        config.save()
        rep = self._poster(self.exacte, {'culture': 'olivier', 'collecte_automatique': True})
        donnees = rep.json()['resultat']['donnees_utilisees']
        self.assertEqual(set(donnees), {'irrigation_disponible'})
        self.assertEqual(self.appels, [])
        self.assertTrue(any('désactivée' in n for n in rep.json()['notes_entree']))

    def test_source_en_panne_facteur_laisse_inconnu(self):
        with patch.dict(module_collecte.AGENTS, _agents(isdasoil='indisponible', soilgrids='indisponible')):
            rep = self.client.post(
                _url_evaluations(self.exacte.id), {'culture': 'olivier', 'collecte_automatique': True}, format='json',
            )
        corps = rep.json()
        self.assertNotIn('ph_eau', corps['resultat']['donnees_utilisees'])
        self.assertNotIn('profondeur_sol_cm', corps['resultat']['donnees_utilisees'])
        self.assertIn('pente_pct', corps['resultat']['donnees_utilisees'])
        self.assertTrue(any('indisponible' in n for n in corps['notes_entree']))
        self.assertTrue(any('laissé(s) inconnu(s)' in n and 'ph_eau' in n for n in corps['notes_entree']))

    def test_soilgrids_en_secours_si_isdasoil_indisponible(self):
        with patch.dict(module_collecte.AGENTS, _agents(isdasoil='indisponible')):
            rep = self.client.post(
                _url_evaluations(self.exacte.id), {'culture': 'olivier', 'collecte_automatique': True}, format='json',
            )
        corps = rep.json()
        donnees = corps['resultat']['donnees_utilisees']
        self.assertEqual((donnees['ph_eau']['valeur'], donnees['ph_eau']['source']), (7.2, 'SoilGrids 2.0 (ISRIC)'))
        self.assertIsNone(donnees['ph_eau']['incertitude'])  # SoilGrids : pas d'écart-type lu
        self.assertNotIn('profondeur_sol_cm', donnees)  # SoilGrids ne la fournit pas
        self.assertTrue(any('ph_eau' in n and 'secours' in n for n in corps['notes_entree']))
        self.assertTrue(any('laissé(s) inconnu(s)' in n and 'profondeur_sol_cm' in n for n in corps['notes_entree']))

    def test_isdasoil_sans_profondeur_signale_affleurement_sans_inventer(self):
        sans_profondeur = {
            'ph_eau': 8.1, 'type_sol': 'franc',
            'remarques': ['profondeur sans donnée : iSDAsoil masque les affleurements rocheux'],
        }
        with patch.dict(module_collecte.AGENTS, _agents(valeurs_isda=sans_profondeur)):
            rep = self.client.post(
                _url_evaluations(self.exacte.id), {'culture': 'olivier', 'collecte_automatique': True}, format='json',
            )
        corps = rep.json()
        self.assertNotIn('profondeur_sol_cm', corps['resultat']['donnees_utilisees'])
        self.assertEqual(corps['resultat']['donnees_utilisees']['ph_eau']['valeur'], 8.1)
        self.assertTrue(any('affleurements rocheux' in n for n in corps['notes_entree']))

    def test_valeur_fournie_prime_sur_la_collecte(self):
        rep = self._poster(self.exacte, {
            'culture': 'olivier', 'collecte_automatique': True,
            'observations': {'ph_eau': {'valeur': 8.1, 'statut': 'mesure', 'source': 'labo'}},
        })
        obs = rep.json()['resultat']['donnees_utilisees']['ph_eau']
        self.assertEqual((obs['valeur'], obs['statut'], obs['source']), (8.1, 'mesure', 'labo'))
        self.assertTrue(any('remplace' in n and 'iSDAsoil' in n for n in rep.json()['notes_entree']))

    def test_saisie_invalide_rejetee_avant_tout_appel_externe(self):
        rep = self._poster(self.exacte, {
            'culture': 'olivier', 'collecte_automatique': True,
            'observations': {'ph_eau': {'valeur': 7, 'statut': 'nimporte'}},
        })
        self.assertEqual(rep.status_code, 400)
        self.assertEqual(self.appels, [])

    def test_sans_option_aucune_collecte_comportement_inchange(self):
        rep = self._poster(self.exacte, {'culture': 'olivier'})
        self.assertEqual(set(rep.json()['resultat']['donnees_utilisees']), {'irrigation_disponible'})
        self.assertEqual(self.appels, [])

    def test_option_non_booleenne_refusee(self):
        rep = self._poster(self.exacte, {'culture': 'olivier', 'collecte_automatique': 'oui'})
        self.assertEqual(rep.status_code, 400)
        self.assertEqual(rep.json()['champ'], 'collecte_automatique')

    def test_limite_de_debit_sur_la_collecte_seulement(self):
        taux = {'agriscore_v2_collecte': '2/hour'}
        with patch('rest_framework.throttling.ScopedRateThrottle.THROTTLE_RATES', taux):
            codes = [self._poster(self.exacte, {'culture': 'orge', 'collecte_automatique': True}).status_code
                     for _ in range(3)]
            sans_collecte = self._poster(self.exacte, {'culture': 'orge'}).status_code
        self.assertEqual(codes, [201, 201, 429])
        self.assertEqual(sans_collecte, 201)

    def test_referentiel_decrit_les_sources_et_les_facteurs_sans_source(self):
        corps = self.client.get('/api/agriscore-v2/referentiel/').json()
        codes = {s['code']: s for s in corps['sources_automatiques']}
        self.assertEqual(set(codes), {'isdasoil', 'soilgrids', 'chirps', 'copdem30'})
        self.assertEqual(codes['isdasoil']['facteurs'], ['ph_eau', 'profondeur_sol_cm', 'texture_sol'])
        self.assertEqual(codes['soilgrids']['facteurs'], ['ph_eau', 'texture_sol'])
        self.assertTrue(all(s['statut_attribue'] == 'estime' for s in codes.values()))
        self.assertTrue(all('non commercial' not in s['conditions'] for s in codes.values()))
        self.assertNotIn('profondeur_sol_cm', corps['facteurs_sans_source'])
        self.assertIn('salinite_ece_dsm', corps['facteurs_sans_source'])

    def test_resume_parcelle_precision_et_cultures_annonce(self):
        corps = self.client.get(_url_evaluations(self.commune.id)).json()
        self.assertEqual(corps['parcelle']['precision_localisation'], 'commune')
        self.assertEqual(corps['parcelle']['cultures_annonce'], ['Olivier'])
        exacte = self.client.get(_url_evaluations(self.exacte.id)).json()['parcelle']
        self.assertEqual(exacte['precision_localisation'], 'parcelle')


def _url_suggestions(parcelle_id, lot=None):
    url = f'/api/agriscore-v2/parcelles/{parcelle_id}/suggestions/'
    return f'{url}?lot={lot}' if lot else url


@override_settings(AGRISCORE_V2_ACTIF=True)
class SuggestionsTests(APITestCase):
    """Une collecte par terrain, toutes les cultures sur les mêmes données."""

    setUp = CollecteAutomatiqueTests.setUp

    def _suggerer(self, parcelle, corps):
        with patch.dict(module_collecte.AGENTS, _agents(self.appels)):
            return self.client.post(_url_suggestions(parcelle.id), corps, format='json')

    def test_une_seule_collecte_pour_toutes_les_cultures(self):
        rep = self._suggerer(self.exacte, {'collecte_automatique': True})
        self.assertEqual(rep.status_code, 201, rep.content)
        corps = rep.json()
        self.assertEqual({e['culture'] for e in corps['evaluations']}, set(PROFILS))
        # Chaque agent n'est appelé qu'une fois, pas une fois par culture.
        self.assertEqual(len(self.appels), 4)
        # Mêmes données, même lot, même date pour toutes les cultures.
        donnees = {json.dumps(e['resultat']['donnees_utilisees'], sort_keys=True) for e in corps['evaluations']}
        self.assertEqual(len(donnees), 1)
        self.assertEqual({e['lot'] for e in corps['evaluations']}, {corps['lot']})
        self.assertEqual({e['evalue_le'] for e in corps['evaluations']}, {corps['evalue_le']})
        self.assertEqual(EvaluationAgriScoreV2.objects.filter(lot=corps['lot']).count(), len(PROFILS))

    def test_get_renvoie_le_dernier_lot_ou_celui_demande(self):
        vide = self.client.get(_url_suggestions(self.exacte.id)).json()
        self.assertEqual(vide, {'lot': None, 'evalue_le': None, 'evaluations': []})
        premier = self._suggerer(self.exacte, {'collecte_automatique': True}).json()['lot']
        second = self._suggerer(self.exacte, {}).json()['lot']
        # Une évaluation isolée (sans lot) ne remplace pas le dernier lot.
        self.client.post(_url_evaluations(self.exacte.id), {'culture': 'orge'}, format='json')
        self.assertEqual(self.client.get(_url_suggestions(self.exacte.id)).json()['lot'], second)
        demande = self.client.get(_url_suggestions(self.exacte.id, premier)).json()
        self.assertEqual(demande['lot'], premier)
        self.assertEqual(len(demande['evaluations']), len(PROFILS))
        self.assertEqual(self.client.get(_url_suggestions(self.exacte.id, 'pas-un-uuid')).status_code, 400)
        self.assertEqual(self.client.get(_url_suggestions(self.commune.id, premier)).status_code, 404)

    def test_historique_expose_le_lot(self):
        lot = self._suggerer(self.exacte, {}).json()['lot']
        resumes = self.client.get(_url_evaluations(self.exacte.id)).json()['evaluations']
        self.assertEqual({r['lot'] for r in resumes}, {lot})

    def test_saisie_invalide_n_enregistre_rien(self):
        rep = self._suggerer(self.exacte, {'observations': {'ph_eau': {'valeur': 15, 'statut': 'mesure'}}})
        self.assertEqual(rep.status_code, 400)
        self.assertFalse(EvaluationAgriScoreV2.objects.filter(parcelle=self.exacte).exists())

    def test_limite_de_debit_comptee_une_fois_par_lot(self):
        taux = {'agriscore_v2_collecte': '1/hour'}
        with patch('rest_framework.throttling.ScopedRateThrottle.THROTTLE_RATES', taux):
            codes = [self._suggerer(self.exacte, {'collecte_automatique': True}).status_code for _ in range(2)]
        self.assertEqual(codes, [201, 429])

    def test_permission_ajout_requise(self):
        self.user.user_permissions.remove(Permission.objects.get(codename='add_evaluationagriscorev2'))
        self.user = get_user_model().objects.get(pk=self.user.pk)
        self.client.force_authenticate(self.user)
        self.assertEqual(self._suggerer(self.exacte, {}).status_code, 403)
        self.assertEqual(self.client.get(_url_suggestions(self.exacte.id)).status_code, 200)
