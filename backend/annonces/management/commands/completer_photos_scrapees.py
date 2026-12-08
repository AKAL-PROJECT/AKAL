"""
Management command : completer_photos_scrapees

Rattrapage des photos des annonces scrapées importées SANS photo — cas
typique : les photos Avito (content.avito.ma, derrière un challenge
Cloudflare) échouent quand import_scraped_data tourne dans Docker, sans
Playwright ni écran pour le repli navigateur (constaté à l'import du
2026-12-08 : 0 photo Avito sur 287). Une annonce sans photo reste en
brouillon (Annonce.can_publish()), et relancer l'import ne la reprend
jamais (déjà importée => sautée).

Trois étapes, le téléchargement se faisant HORS Docker, sur un poste avec
écran (cf. scripts/telecharger_photos_scrapees.py) :

    # 1. Docker : liste des annonces scrapées sans photo + leurs URLs d'images
    python manage.py completer_photos_scrapees --exporter /import/manquantes.json \\
        --file /import/annonces_akal_import.json

    # 2. Mac : téléchargement avec un vrai navigateur (Playwright, headless=False)
    python3 backend/scripts/telecharger_photos_scrapees.py manquantes.json photos/

    # 3. Docker : rattachement des fichiers puis publication des annonces éligibles
    python manage.py completer_photos_scrapees --dossier /import/photos

Les URLs d'images ne sont pas en base (seule la photo téléchargée l'est) :
elles sont relues depuis le fichier d'import, quel que soit son format (jeu
nettoyé ou export brut, cf. import_scraped_data). Rattachement : fichiers
<dossier>/<source>/<source_id>/NN.<ext>, validés comme à l'import (vraie
image PIL, <= MAX_PHOTO_OCTETS). Une annonce qui a déjà au moins une photo
n'est jamais touchée — commande relançable sans doublon.
"""

import json
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from annonces.api_views import MAX_PHOTO_OCTETS
from annonces.models import Annonce, Photo

from .import_scraped_data import _depuis_format_nettoye, _est_format_nettoye

SOURCES = ['avito', 'mubawab']


def _urls_par_annonce(chemin: Path) -> dict:
    """{(source, source_id): [urls]} depuis un fichier d'import, jeu nettoyé
    (liste, sources mélangées) ou export brut (une source par fichier,
    déduite de l'URL de l'annonce comme dans le pipeline de scraping)."""
    with open(chemin, encoding='utf-8') as f:
        data = json.load(f)
    resultat = {}
    if _est_format_nettoye(data):
        for e in data:
            brut = _depuis_format_nettoye(e)
            resultat[(e.get('source'), brut['id_annonce'])] = brut['images']
    else:
        for e in data.get('annonces', []):
            source = 'mubawab' if 'mubawab' in (e.get('url') or '') else 'avito'
            resultat[(source, str(e.get('id_annonce') or ''))] = e.get('images') or []
    return resultat


def _image_valide(octets: bytes) -> bool:
    if len(octets) > MAX_PHOTO_OCTETS:
        return False
    try:
        from PIL import Image
        Image.open(BytesIO(octets)).verify()
        return True
    except Exception:
        return False


class Command(BaseCommand):
    help = (
        "Complète les photos des annonces scrapées importées sans photo "
        "(export des URLs à télécharger, puis rattachement des fichiers)."
    )

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument('--exporter', help="Écrit la liste JSON des annonces sans photo et de leurs URLs.")
        action.add_argument('--dossier', help="Rattache les photos téléchargées (<dossier>/<source>/<id>/NN.ext).")
        parser.add_argument('--file', help="Fichier d'import d'origine (requis avec --exporter).")
        parser.add_argument('--max-photos', type=int, default=3)
        parser.add_argument('--sans-publier', action='store_true',
                            help="Ne lance pas publier_scrapees_eligibles après le rattachement.")
        parser.add_argument('--force', action='store_true',
                            help="Requis sous akal.settings.prod (même garde-fou qu'import_scraped_data).")

    def handle(self, *args, **options):
        if settings.SETTINGS_MODULE == 'akal.settings.prod' and not options['force']:
            raise CommandError(
                "Cette commande ne concerne que les annonces scrapées de test — jamais destinée à la "
                "production. Relancez avec --force si c'est réellement intentionnel."
            )
        if options['exporter']:
            self._exporter(options)
        else:
            self._rattacher(options)

    def _annonces_sans_photo(self):
        return (
            Annonce.objects
            .filter(source__in=SOURCES, source_id__isnull=False, photos__isnull=True)
            .order_by('source', 'source_id')
        )

    def _exporter(self, options):
        if not options['file']:
            raise CommandError("--exporter requiert --file (fichier d'import d'origine, pour les URLs).")
        chemin = Path(options['file'])
        if not chemin.exists():
            raise CommandError(f"Fichier introuvable : {chemin}")
        urls = _urls_par_annonce(chemin)

        a_faire, sans_url = [], 0
        for annonce in self._annonces_sans_photo():
            images = urls.get((annonce.source, annonce.source_id)) or []
            if not images:
                sans_url += 1
                continue
            a_faire.append({
                'source': annonce.source,
                'source_id': annonce.source_id,
                'images': images[:options['max_photos']],
            })

        with open(options['exporter'], 'w', encoding='utf-8') as f:
            json.dump(a_faire, f, ensure_ascii=False, indent=1)
        self.stdout.write(self.style.SUCCESS(
            f"{len(a_faire)} annonces à compléter ({sum(len(a['images']) for a in a_faire)} photos) "
            f"-> {options['exporter']} ; {sans_url} sans photo dans le fichier d'import."
        ))

    def _rattacher(self, options):
        dossier = Path(options['dossier'])
        if not dossier.is_dir():
            raise CommandError(f"Dossier introuvable : {dossier}")

        completees = photos_ok = photos_rejetees = 0
        for annonce in self._annonces_sans_photo():
            rep = dossier / annonce.source / annonce.source_id
            if not rep.is_dir():
                continue
            fichiers = sorted(p for p in rep.iterdir() if p.is_file())[:options['max_photos']]
            ordre = 0
            with transaction.atomic():
                for chemin in fichiers:
                    octets = chemin.read_bytes()
                    if not _image_valide(octets):
                        photos_rejetees += 1
                        continue
                    Photo(annonce=annonce, ordre=ordre).image.save(
                        f"scraped_{annonce.source}_{annonce.source_id}_{ordre}{chemin.suffix.lower()}",
                        ContentFile(octets), save=True,
                    )
                    ordre += 1
            if ordre:
                completees += 1
                photos_ok += ordre

        self.stdout.write(self.style.SUCCESS(
            f"{completees} annonces complétées, {photos_ok} photos rattachées, "
            f"{photos_rejetees} fichiers rejetés (pas une image valide ou > {MAX_PHOTO_OCTETS // 1024} Ko)."
        ))
        if not options['sans_publier']:
            call_command('publier_scrapees_eligibles', stdout=self.stdout, stderr=self.stderr)
