"""
Management command : completer_annonces_demo

╔══════════════════════════════════════════════════════════════════════════╗
║  DÉMO UNIQUEMENT — INVENTE DES DONNÉES. Refuse de tourner sous           ║
║  akal.settings.prod, sans option pour forcer. À annuler (--annuler)      ║
║  avant le go-live.                                                       ║
╚══════════════════════════════════════════════════════════════════════════╝

Décision du 2026-12-08 (démo du 2026-12-09) : contrairement à
import_scraped_data (« n'invente jamais »), on complète le jeu scrapé nettoyé
pour que toutes ses annonces soient visibles en démo :

    - localisation : annonces scrapées non géolocalisées => point du fichier
      d'import, MÊME tiré au hasard (« aléatoire (aucun indice) »), rattaché
      à la commune officielle qui le contient (ou la plus proche) ;
    - annonces rejetées à l'import (absentes de la base) => créées, avec :
        * prix « corrigés » (÷10, ÷100) du fichier gardés tels quels ;
        * prix et/ou surface manquants inventés à partir de vraies annonces
          du fichier (même région, sinon même type de bien) — tirage
          déterministe par annonce, donc relançable avec le même résultat ;
        * pas de photo : à compléter avec completer_photos_scrapees.

Tout ce qui est inventé est tracé dans Parcelle.metadata['demo_invente']
(liste des champs) ; les annonces créées ici ont metadata['demo_cree']=True.

    python manage.py completer_annonces_demo --file /import/annonces_akal_import.json --dry-run
    python manage.py completer_annonces_demo --file /import/annonces_akal_import.json
    python manage.py completer_annonces_demo --annuler      # avant le go-live
"""

import hashlib
import json
import random
import statistics
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from annonces.models import Annonce, Parcelle
from annonces.serializers import (
    PRIX_M2_MAX, PRIX_M2_MIN, PRIX_MAD_MAX, SURFACE_HA_MAX, SURFACE_HA_MIN,
)
from geo.models import CommuneGeom

from .import_scraped_data import BOT_USERS

SOURCES = ['avito', 'mubawab']
# Repli si le fichier n'a aucune annonce de référence (prix ET surface).
PRIX_M2_DEFAUT, SURFACE_M2_DEFAUT = 30.0, 20000
SURFACE_M2_MIN, SURFACE_M2_MAX = float(SURFACE_HA_MIN) * 10000, float(SURFACE_HA_MAX) * 10000


def _rng(ref: str) -> random.Random:
    return random.Random(int(hashlib.sha256(ref.encode()).hexdigest()[:12], 16))


def _prix_m2_valide(prix, surface_m2) -> bool:
    return bool(prix and surface_m2) and float(PRIX_M2_MIN) <= prix / surface_m2 <= float(PRIX_M2_MAX)


class Command(BaseCommand):
    help = "DÉMO UNIQUEMENT : complète (en les inventant) localisations, prix et surfaces des annonces scrapées."

    def add_arguments(self, parser):
        parser.add_argument('--file', help="Jeu nettoyé (liste JSON, cf. import_scraped_data).")
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--annuler', action='store_true',
                            help="Retire tout ce que cette commande a créé ou inventé.")

    def handle(self, *args, **options):
        if settings.SETTINGS_MODULE == 'akal.settings.prod':
            raise CommandError("Données inventées pour la démo : jamais en production.")
        if options['annuler']:
            return self._annuler(options['dry_run'])
        if not options['file']:
            raise CommandError("--file requis.")
        chemin = Path(options['file'])
        if not chemin.exists():
            raise CommandError(f"Fichier introuvable : {chemin}")
        data = json.loads(chemin.read_text(encoding='utf-8'))
        if not isinstance(data, list):
            raise CommandError("Attendu : le jeu nettoyé (liste JSON).")

        self._preparer_references(data)
        par_cle = {(e['source'], e['ref_externe'].split('-', 1)[-1]): e for e in data if e.get('source') in SOURCES}

        bilan = {'localisees': 0, 'creees': 0, 'prix_inventes': 0, 'surfaces_inventees': 0,
                 'prix_corriges_gardes': 0, 'ignorees': 0}
        with transaction.atomic():
            existantes = set()
            for annonce in Annonce.objects.filter(source__in=SOURCES).select_related('parcelle'):
                existantes.add((annonce.source, annonce.source_id))
                entree = par_cle.get((annonce.source, annonce.source_id))
                if entree and not annonce.parcelle.is_geolocated():
                    if self._localiser(annonce.parcelle, entree):
                        annonce.parcelle.save()
                        bilan['localisees'] += 1

            bots = {s: self._bot(s) for s in SOURCES}
            for cle, entree in par_cle.items():
                if cle not in existantes:
                    self._creer(entree, bots[entree['source']], bilan)

            if options['dry_run']:
                transaction.set_rollback(True)

        self.stdout.write(self.style.SUCCESS(
            f"{'[simulation] ' if options['dry_run'] else ''}"
            f"{bilan['localisees']} annonces existantes localisées, {bilan['creees']} créées "
            f"({bilan['prix_inventes']} prix et {bilan['surfaces_inventees']} surfaces inventés, "
            f"{bilan['prix_corriges_gardes']} prix corrigés gardés), {bilan['ignorees']} ignorées."
        ))
        self.stdout.write("Ensuite : completer_photos_scrapees --exporter … puis --dossier … (publie à la fin).")

    # ── Valeurs de référence (vraies annonces du fichier) ──────────────

    def _preparer_references(self, data):
        self._surfaces = {}  # type_bien -> [surface_m2]
        self._prix_m2 = {}   # région / type_bien / '*' -> [prix/m²]
        for e in data:
            s, p = e.get('surface_m2'), e.get('prix_dh')
            if s and SURFACE_M2_MIN <= s <= SURFACE_M2_MAX:
                self._surfaces.setdefault(e.get('type_bien'), []).append(s)
                self._surfaces.setdefault('*', []).append(s)
            if _prix_m2_valide(p, s):
                for k in (('region', e.get('region')), ('type', e.get('type_bien')), '*'):
                    self._prix_m2.setdefault(k, []).append(p / s)

    def _tirer_prix_m2(self, entree, rng):
        for k in (('region', entree.get('region')), ('type', entree.get('type_bien')), '*'):
            valeurs = self._prix_m2.get(k)
            if valeurs and len(valeurs) >= 3:
                return rng.choice(valeurs)
        tous = self._prix_m2.get('*')
        return statistics.median(tous) if tous else PRIX_M2_DEFAUT

    def _tirer_surface(self, entree, rng):
        return rng.choice(self._surfaces.get(entree.get('type_bien')) or self._surfaces.get('*') or [SURFACE_M2_DEFAUT])

    # ── Création / localisation ────────────────────────────────────────

    def _bot(self, source):
        bot, _ = User.objects.get_or_create(
            email=BOT_USERS[source]['email'],
            defaults={'nom': BOT_USERS[source]['nom'], 'prenom': BOT_USERS[source]['prenom'],
                      'role': 'VENDEUR', 'is_verified': True},
        )
        return bot

    def _localiser(self, parcelle, entree) -> bool:
        lat, lng = entree.get('latitude'), entree.get('longitude')
        if lat is None or lng is None:
            return False
        point = Point(float(lng), float(lat), srid=4326)
        commune = (CommuneGeom.objects.filter(geom__contains=point).first()
                   or CommuneGeom.objects.annotate(d=Distance('geom', point)).order_by('d').first())
        if commune is None:
            return False
        meta = parcelle.metadata or {}
        meta.setdefault('demo_localisation_avant', {
            'lat': parcelle.latitude, 'lng': parcelle.longitude,
            'precision': meta.get('geoloc_precision'),
        })
        parcelle.latitude, parcelle.longitude, parcelle.geom = point.y, point.x, point
        parcelle.commune_geom = commune
        meta['demo_invente'] = sorted(set(meta.get('demo_invente', [])) | {'localisation'})
        meta['geoloc_precision'] = f"demo:{entree.get('localisation_precision')}"
        parcelle.metadata = meta
        return True

    def _creer(self, entree, bot, bilan):
        titre = (entree.get('titre') or '').strip()[:120]
        if not titre:
            bilan['ignorees'] += 1
            return
        rng = _rng(entree['ref_externe'])
        inventes = []
        prix, surface = entree.get('prix_dh'), entree.get('surface_m2')
        if (entree.get('prix_note') or '').startswith('corrigé') and prix:
            bilan['prix_corriges_gardes'] += 1

        if not surface or not (SURFACE_M2_MIN <= surface <= SURFACE_M2_MAX):
            surface = prix / self._tirer_prix_m2(entree, rng) if prix else self._tirer_surface(entree, rng)
            surface = min(max(surface, SURFACE_M2_MIN), SURFACE_M2_MAX)
            inventes.append('surface')
            bilan['surfaces_inventees'] += 1
        if not _prix_m2_valide(prix, surface) or prix > PRIX_MAD_MAX:
            prix = min(surface * self._tirer_prix_m2(entree, rng), PRIX_MAD_MAX)
            prix = round(prix, -3) or 1000
            inventes.append('prix')
            bilan['prix_inventes'] += 1

        parcelle = Parcelle(
            surface_ha=(Decimal(str(surface)) / Decimal('10000')).quantize(Decimal('0.01')),
            metadata={
                'source': entree['source'],
                'categorie_source': entree.get('type_bien'),
                'titre_foncier_source': entree.get('titre_foncier'),
                'date_scraping_source': entree.get('date_scraping'),
                'date_publication_source': entree.get('date_publication'),
                'prix_note_source': entree.get('prix_note'),
                'demo_cree': True,
                'demo_invente': inventes,
            },
        )
        self._localiser(parcelle, entree)
        parcelle.save()
        Annonce.objects.create(
            parcelle=parcelle, proprietaire=bot, titre=titre,
            description=(entree.get('description') or '').strip(),
            prix_mad=Decimal(str(prix)).quantize(Decimal('0.01')),
            statut=Annonce.StatutAnnonce.BROUILLON,
            source=entree['source'], source_id=entree['ref_externe'].split('-', 1)[-1],
            source_url=(entree.get('url_source') or '')[:500] or None,
        )
        bilan['creees'] += 1

    # ── Annulation ────────────────────────────────────────────────────

    def _annuler(self, dry_run):
        with transaction.atomic():
            creees = Annonce.objects.filter(source__in=SOURCES, parcelle__metadata__demo_cree=True)
            n_creees = creees.count()
            parcelles_creees = list(creees.values_list('parcelle_id', flat=True))
            creees.delete()  # photos supprimées en cascade
            Parcelle.objects.filter(pk__in=parcelles_creees).delete()

            n_relocalisees = 0
            for p in Parcelle.objects.filter(metadata__demo_invente__contains=['localisation']):
                meta = p.metadata
                avant = meta.pop('demo_localisation_avant', None) or {}
                p.commune_geom = None  # jamais renseignée avant : sinon pas de localisation inventée
                p.latitude, p.longitude = avant.get('lat'), avant.get('lng')
                p.geom = Point(p.longitude, p.latitude, srid=4326) if p.latitude is not None else None
                meta['geoloc_precision'] = avant.get('precision')
                meta.pop('demo_invente', None)
                p.metadata = meta
                p.save()
                n_relocalisees += 1
                # Sans localisation, l'annonce n'est plus publiable : retour en brouillon.
                p.annonces.filter(statut=Annonce.StatutAnnonce.EN_LIGNE).update(
                    statut=Annonce.StatutAnnonce.BROUILLON, date_publication=None,
                )
            if dry_run:
                transaction.set_rollback(True)
        self.stdout.write(self.style.SUCCESS(
            f"{'[simulation] ' if dry_run else ''}{n_creees} annonces inventées supprimées, "
            f"{n_relocalisees} localisations inventées retirées."
        ))
