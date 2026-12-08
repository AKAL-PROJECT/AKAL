"""
Annonces de DÉMONSTRATION AgriScore (preparer_demo_agriscore) — tests 1 à 13
du cahier du 2026-12-08 : création unique, reset sûr, visibilité, épinglage,
aucun appel réseau, aucune notification, statistiques, scores v1/v2,
rapports cohérents, données manquantes visibles, annonces réelles intactes.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from agriscore.agents.synthetiques import agents_synthetiques
from agriscore.orchestrateur import generer_passeport
from agriscore_v2.collecte import PRECISION_ABSENTE, precision_localisation
from agriscore_v2.demo.rapport import empreinte
from agriscore_v2.management.commands.preparer_demo_agriscore import charger_profils, observations_v2
from agriscore_v2.models import EvaluationAgriScoreV2, RapportAgriScore
from annonces.models import Annonce, Parcelle, RechercheSauvegardee, StatistiqueAnnonce
from geo.models import CommuneGeom, ProvinceGeom, RegionOfficielle
from messaging.models import Notification

User = get_user_model()


def _carre(lon, lat, d=0.05):
    return MultiPolygon(Polygon.from_bbox((lon - d, lat - d, lon + d, lat + d)), srid=4326)


def _geo():
    regions = {
        'fm': RegionOfficielle.objects.create(code=3, slug='fes-meknes', nom='Fès-Meknès'),
        'cs': RegionOfficielle.objects.create(code=6, slug='casablanca-settat', nom='Casablanca-Settat'),
        'tt': RegionOfficielle.objects.create(code=1, slug='tanger-tetouan-al-hoceima', nom='Tanger-Tétouan-Al Hoceïma'),
    }
    communes = {}
    for i, (nom, prov, reg, lon, lat) in enumerate([
        ('Ain Taoujdate', 'El Hajeb', 'fm', -5.21, 33.95),
        ('Sidi El Aidi', 'Settat', 'cs', -7.65, 33.09),
        ('Zoumi', 'Ouezzane', 'tt', -5.38, 34.80),
    ], start=1):
        p = ProvinceGeom.objects.create(iso=f'MA-T-{i}', nom=prov, region=regions[reg], geom=_carre(lon, lat, 0.3))
        communes[nom] = CommuneGeom.objects.create(
            source_fid=i, libelle=nom, nom_affichage=nom, province=p, geom=_carre(lon, lat),
        )
    return communes


def _reseau_interdit(*args, **kwargs):
    raise AssertionError("appel réseau interdit pendant la préparation de la démonstration")


@override_settings(AKAL_DATASET='simulated')
class DemoAgriScoreTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.communes = _geo()
        cls.vendeur_reel = User.objects.create_user(email='vendeur@exemple.ma', password='x', nom='R', prenom='V')
        cls.acheteur = User.objects.create_user(email='acheteur@exemple.ma', password='x', nom='A', prenom='B')
        cls.reelles = []
        commune = cls.communes['Ain Taoujdate']
        for i, prix in enumerate([500000, 300000, 900000, 700000]):
            parcelle = Parcelle.objects.create(
                surface_ha=Decimal('2'), commune_geom=commune, latitude=33.95, longitude=-5.21,
                geom=Point(-5.21, 33.95, srid=4326), acces_eau='bour',
            )
            cls.reelles.append(Annonce.objects.create(
                parcelle=parcelle, proprietaire=cls.vendeur_reel, titre=f'Réelle {i}', description='d',
                prix_mad=Decimal(prix), statut='en_ligne', source='interne',
                date_publication=timezone.now() - timedelta(days=i),
            ))

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def _preparer(self, *args):
        sortie = StringIO()
        with mock.patch('requests.sessions.Session.request', side_effect=_reseau_interdit), \
             mock.patch('urllib.request.urlopen', side_effect=_reseau_interdit), \
             self.captureOnCommitCallbacks(execute=True):
            call_command('preparer_demo_agriscore', *args, stdout=sortie)
        return sortie.getvalue()

    def _demos(self):
        return Annonce.objects.filter(source='synthetic_demo')

    def _slugs(self, url):
        return [a['slug'] for a in self.client.get(url).json()['results']]

    # 1 ─ exactement 3, une seule fois (idempotence)
    def test_cree_exactement_trois_annonces_une_seule_fois(self):
        self._preparer()
        self._preparer()
        self.assertEqual(self._demos().count(), 3)
        self.assertEqual(Parcelle.objects.filter(is_demo=True).count(), 3)
        self.assertEqual(RapportAgriScore.objects.count(), 3)
        self.assertEqual(EvaluationAgriScoreV2.objects.filter(parcelle__is_demo=True).count(), 18)
        for a in self._demos().select_related('parcelle'):
            self.assertEqual(a.parcelle.metadata['geoloc_precision'], 'synthetic_demo')
            self.assertTrue(a.proprietaire.email.endswith('.invalid'))
            self.assertEqual(a.photos.count(), 2)

    def test_refuse_une_quatrieme_annonce_de_demo(self):
        p = Parcelle.objects.create(surface_ha=Decimal('1'), is_demo=True)
        Annonce.objects.create(parcelle=p, proprietaire=self.vendeur_reel, titre='x', description='x',
                               prix_mad=Decimal(1), source='synthetic_demo', source_id='autre')
        with self.assertRaises(CommandError):
            self._preparer()

    def test_dry_run_n_ecrit_rien(self):
        self._preparer('--dry-run')
        self.assertFalse(self._demos().exists())

    # 2 ─ --reset ne touche jamais aux annonces réelles
    def test_reset_ne_touche_pas_aux_annonces_reelles(self):
        self._preparer()
        avant = sorted(Annonce.objects.exclude(source='synthetic_demo').values_list('id', 'titre', 'statut', 'prix_mad'))
        self._preparer('--reset')
        self.assertFalse(self._demos().exists())
        self.assertFalse(Parcelle.objects.filter(is_demo=True).exists())
        self.assertFalse(User.objects.filter(email__endswith='.invalid').exists())
        apres = sorted(Annonce.objects.exclude(source='synthetic_demo').values_list('id', 'titre', 'statut', 'prix_mad'))
        self.assertEqual(avant, apres)
        self.assertEqual(Parcelle.objects.filter(is_demo=False).count(), 4)

    # 3 ─ visibles seulement si AKAL_DEMO_ACTIVE
    def test_visibles_seulement_si_demo_active(self):
        self._preparer()
        slug = self._demos().first().slug
        with override_settings(AKAL_DEMO_ACTIVE=False):
            self.assertEqual(self.client.get('/api/annonces/').json()['count'], 4)
            self.assertEqual(self.client.get(f'/api/annonces/{slug}/').status_code, 404)
            self.assertEqual(self.client.get(f'/api/annonces/{slug}/rapport-agriscore/').status_code, 404)
            parcelle_id = self._demos().first().parcelle_id
            self.assertEqual(self.client.get(f'/api/parcelles/{parcelle_id}/passeport/').status_code, 404)
        with override_settings(AKAL_DEMO_ACTIVE=True):
            self.assertEqual(self.client.get('/api/annonces/').json()['count'], 7)
            self.assertEqual(self.client.get(f'/api/annonces/{slug}/').status_code, 200)

    # 4 + 5 ─ en tête, y compris avec ?ordering=, ordre relatif des réelles intact
    @override_settings(AKAL_DEMO_ACTIVE=True)
    def test_epinglees_en_tete_et_ordre_des_reelles_conserve(self):
        demos = None
        for ordering in ('', 'prix_mad', '-prix_mad', '-date_publication', '-surface_ha'):
            url = '/api/annonces/' + (f'?ordering={ordering}' if ordering else '')
            with override_settings(AKAL_DEMO_ACTIVE=False):
                reference = self._slugs(url)
            if demos is None:
                self._preparer()
                demos = list(self._demos().order_by('epingle_rang').values_list('slug', flat=True))
            slugs = self._slugs(url)
            self.assertEqual(slugs[:3], demos, ordering)
            self.assertEqual(slugs[3:], reference, ordering)

    @override_settings(AKAL_DEMO_ACTIVE=True)
    def test_epinglage_expire_rend_l_ordre_normal(self):
        self._preparer('--epingle-jours', '0')
        detail = self.client.get('/api/annonces/').json()['results']
        self.assertTrue(all(not a['epingle'] for a in detail))
        self.assertEqual(self._demos().filter(epingle_rang__isnull=False).count(), 0)

    # 6 ─ aucun appel réseau (patché pour lever) + aucune collecte sur coordonnées fictives
    def test_aucune_collecte_reelle_sur_coordonnees_fictives(self):
        self._preparer()
        parcelle = Parcelle.objects.filter(is_demo=True).first()
        self.assertEqual(precision_localisation(parcelle), PRECISION_ABSENTE)
        with override_settings(AKAL_DEMO_ACTIVE=True), \
             mock.patch('requests.sessions.Session.request', side_effect=_reseau_interdit):
            r = self.client.get(f'/api/parcelles/{parcelle.id}/passeport/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['demo'])
        self.assertTrue(all(d.get('mode') in ('simule', None) for d in r.json()['dimensions'].values()))

    # 7 ─ aucune alerte, aucun e-mail, aucune notification, aucun message
    @override_settings(AKAL_DEMO_ACTIVE=True)
    def test_aucune_alerte_notification_ni_message(self):
        RechercheSauvegardee.objects.create(utilisateur=self.acheteur, criteres={}, actif=True)
        self._preparer()
        demo = self._demos().first()
        # passage brouillon → en ligne : chemin normal des alertes
        with self.captureOnCommitCallbacks(execute=True):
            demo.statut = 'brouillon'
            demo.save()
            demo.statut = 'en_ligne'
            demo.save()
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)
        self.client.force_authenticate(self.acheteur)
        self.assertEqual(self.client.post(f'/api/annonces/{demo.id}/signalements/', {'raison': 'arnaque'}).status_code, 403)
        self.assertIsNone(self.client.get(f'/api/annonces/{demo.id}/whatsapp/').json()['whatsapp_lien'])
        r = self.client.post('/api/conversations/', {'annonce': str(demo.id), 'contenu': 'Bonjour'}, format='json')
        self.assertIn(r.status_code, (400, 404))
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    # 8 ─ statistiques et compteurs de vues excluent les annonces fictives
    @override_settings(AKAL_DEMO_ACTIVE=True)
    def test_statistiques_et_vues_excluent_la_demo(self):
        self._preparer()
        stats = self.client.get('/api/annonces/stats/regions/').json()
        self.assertEqual(sum(l['count'] for l in stats), 4)
        demo = self._demos().first()
        self.assertEqual(self.client.post(f'/api/annonces/{demo.id}/vue/').status_code, 204)
        self.assertFalse(StatistiqueAnnonce.objects.filter(annonce=demo).exists())
        self.assertEqual(Annonce.objects.reelles().count(), 4)

    # 9 ─ le score v1 est calculé par le pipeline v1 (mêmes fonctions)
    def test_score_v1_calcule_par_le_pipeline(self):
        self._preparer()
        donnees, _ = charger_profils()
        for profil in donnees['parcelles']:
            rapport = RapportAgriScore.objects.get(annonce__source_id=profil['source_id'])
            attendu = generer_passeport(34.0, -5.0, agents=agents_synthetiques(profil['v1']))
            self.assertEqual(rapport.contenu['sections']['B']['score'], attendu['score_global'])
        scores = {r.annonce.source_id: r.contenu['sections']['B']['score'] for r in RapportAgriScore.objects.all()}
        self.assertGreater(scores['demo-agriscore-A'], scores['demo-agriscore-B'])
        self.assertGreater(scores['demo-agriscore-B'], scores['demo-agriscore-C'])

    # 10 ─ 18 évaluations v2 (6 cultures × 3), un lot par parcelle, seuils « hypothèse »
    def test_dix_huit_evaluations_v2(self):
        self._preparer()
        evals = EvaluationAgriScoreV2.objects.filter(parcelle__is_demo=True)
        self.assertEqual(evals.count(), 18)
        for parcelle in Parcelle.objects.filter(is_demo=True):
            lots = set(evals.filter(parcelle=parcelle).values_list('lot', flat=True))
            self.assertEqual(len(lots), 1)
            self.assertEqual(evals.filter(parcelle=parcelle).values('culture').distinct().count(), 6)
        self.assertTrue(all(e.experimental for e in evals))

    # 11 ─ rapports : mêmes observations que les scores et évaluations
    def test_rapports_utilisent_les_memes_observations(self):
        self._preparer()
        donnees, _ = charger_profils()
        for profil in donnees['parcelles']:
            rapport = RapportAgriScore.objects.select_related('annonce__parcelle').get(annonce__source_id=profil['source_id'])
            parcelle = rapport.annonce.parcelle
            self.assertEqual(rapport.observations['v1'], parcelle.metadata['synthetic_demo']['v1'])
            evals = EvaluationAgriScoreV2.objects.filter(lot=rapport.lot_evaluations)
            self.assertEqual(evals.count(), 6)
            for e in evals:
                self.assertEqual(e.resultat['donnees_utilisees'], rapport.observations['v2'])
            self.assertEqual(rapport.empreinte_contenu, empreinte(rapport.contenu))
            self.assertEqual(
                rapport.empreinte_observations,
                empreinte({'v1': profil['v1'], 'v2': observations_v2(profil), 'complements': profil.get('complements')}),
            )
            ids = {c['evaluation_id'] for c in rapport.contenu['sections']['D']['cultures']}
            self.assertEqual(ids, {str(e.id) for e in evals})
            self.assertFalse(rapport.provenance['collecte_externe'])
            self.assertIn('Données entièrement fictives', rapport.contenu['sections']['A']['mention'])
            self.assertIn('garantie de rendement', rapport.contenu['sections']['E']['avertissement'])

    # 12 ─ les données manquantes restent visibles (jamais remplacées)
    def test_donnees_manquantes_visibles(self):
        self._preparer()
        rapport = RapportAgriScore.objects.get(annonce__source_id='demo-agriscore-C')
        self.assertEqual(rapport.observations['v2']['salinite_ece_dsm']['statut'], 'inconnu')
        self.assertIsNone(rapport.observations['v2']['salinite_ece_dsm']['valeur'])
        self.assertEqual(rapport.observations['v2']['texture_sol']['statut'], 'inconnu')
        inconnus = rapport.contenu['sections']['C']['inconnus']
        self.assertIn('Salinité du sol', inconnus)
        self.assertIn('Type de sol', inconnus)
        self.assertIn("Irrégularité de la pluie d'une année à l'autre", inconnus)
        for c in rapport.contenu['sections']['D']['cultures']:
            sal = next(f for f in c['facteurs'] if f['facteur'] == 'salinite_ece_dsm')
            self.assertEqual(sal['effet'], 'inconnu')
            self.assertNotEqual(c['verdict']['niveau'], 'etabli')

    # 13 ─ les annonces réelles fonctionnent normalement
    @override_settings(AKAL_DEMO_ACTIVE=True)
    def test_annonces_reelles_inchangees(self):
        self._preparer()
        reelle = self.reelles[0]
        d = self.client.get(f'/api/annonces/{reelle.slug}/').json()
        self.assertFalse(d['demonstration'])
        self.assertFalse(d['localisation_fictive'])
        self.assertFalse(d['rapport_agriscore_disponible'])
        self.assertEqual(self.client.get(f'/api/annonces/{reelle.slug}/rapport-agriscore/').status_code, 404)
        self.assertEqual(self.client.post(f'/api/annonces/{reelle.id}/vue/').status_code, 204)
        self.assertTrue(StatistiqueAnnonce.objects.filter(annonce=reelle).exists())
        self.assertFalse(RapportAgriScore.objects.filter(annonce__source='interne').exists())
        self.assertFalse(EvaluationAgriScoreV2.objects.filter(parcelle__is_demo=False).exists())
