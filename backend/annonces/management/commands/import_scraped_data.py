"""
Management command : import_scraped_data

Importe les annonces scrapées Avito/Mubawab (JSON, cf. annonces/data/scraped/)
dans le modèle AKAL — jamais présentées comme des annonces déposées par un
utilisateur authentifié (propriétaire = compte bot dédié par source).
Toute annonce importée reste en brouillon et sa date_publication reste NULL ;
cette commande ne tente jamais de la publier.

Idempotent : chaque annonce importée est identifiée par (source, source_id)
— une seconde exécution ne recrée jamais une annonce déjà importée (cf.
contrainte unique annonce_unique_source_id, migration 0008).

N'invente jamais de donnée absente :
    - prix/surface manquants ou nuls => entrée rejetée (comptée, jamais
      remplacée par une valeur arbitraire) ;
    - prix_note indiquant une correction automatique par division par 10 ou
      100 => entrée rejetée ; un prix calculé normalement à partir d'un prix
      explicite au m² ou à l'hectare reste admissible, tout comme les formats
      bruts qui ne fournissent pas prix_note ;
    - qualité du terrain (statut foncier précis, accès eau, topographie,
      accès routier) : aucun signal fiable dans les sources scrapées =>
      laissé NULL (Parcelle, nullable depuis la migration 0008) ;
    - géolocalisation, selon ce qu'on peut réellement
      identifier dans les données de la source (jamais de géocodage réseau,
      jamais de coordonnée aléatoire) :
        * COMMUNE (précis) : nom de localité — extrait de l'URL Avito, ou
          trouvé tel quel dans le titre/la description (les deux sources) —
          correspondant exactement (normalisé, à limites de mots) à une
          commune du référentiel officiel (CommuneGeom). Centroïde de la
          commune et `Parcelle.commune_geom` renseigné ;
        * RÉGION (approximatif) : à défaut de commune reconnue, nom de
          région trouvé tel quel dans le titre/la description. Centroïde de
          la région — nettement moins précis qu'une vraie parcelle, jamais
          présenté comme tel. `Parcelle.commune_geom` volontairement laissé
          NULL. La position régionale peut être affichée sur la carte du
          catalogue, mais ne représente pas la position exacte de la parcelle ;
        * COORDONNÉES MARQUÉES « aléatoire » : jamais utilisées, ni pour
          déterminer une commune ni pour renseigner latitude, longitude ou
          geom. L'annonce est conservée ; une localisation fiable trouvée
          indépendamment dans le texte peut toutefois être utilisée ;
      Aucune commune ni région identifiable dans le texte => aucune
      coordonnée, comme avant (pas de pin sur la carte).

Téléchargement des photos : requests.get() en premier (rapide, marche pour
la plupart des CDN). Repli navigateur headless (Playwright/Chromium) quand
ça échoue — nécessaire pour content.avito.ma, derrière un challenge JS
Cloudflare qui renvoie une page HTML de challenge à tout client qui n'exécute
pas de JS (curl, requests...) ; un vrai navigateur passe ce challenge
normalement (audit du 2026-08-13). Nécessite `playwright install chromium`
une fois après `pip install -r requirements.txt` (pas fait automatiquement
par pip). Si Playwright/Chromium est absent, le repli est simplement
désactivé pour le run (les photos Avito échouent, tout le reste continue).

Usage:
    python manage.py import_scraped_data --source avito
    python manage.py import_scraped_data --source mubawab
    python manage.py import_scraped_data --source all
    python manage.py import_scraped_data --source avito --file /chemin/vers/export.json
    python manage.py import_scraped_data --source all --max-photos 5
    python manage.py import_scraped_data --source all --skip-images
    python manage.py import_scraped_data --source all --file annonces_akal_import.json
    python manage.py import_scraped_data --source all --file annonces_akal_import.json --dry-run

``--dry-run`` lit les mêmes entrées, vérifie les doublons, applique les mêmes
validations et résout les lieux sans créer ni modifier d'objet en base. Les
photos ne sont pas téléchargées pendant la simulation. Le bilan distingue les
annonces analysées, importables et rejetées ; aucune annonce simulée n'est
présentée comme importée.

Deux formats d'entrée acceptés, détectés automatiquement :
    - export brut du scraper : {"annonces": [{"id_annonce", "url", ...}]},
      un fichier par source (--file exige alors --source avito|mubawab) ;
    - jeu nettoyé/dédoublonné (2026-12-08) : liste [{"ref_externe":
      "avito-123", "source", "url_source", ...}], les deux sources mélangées
      dans un même fichier (--source all accepté avec --file). Chaque entrée
      est ramenée au format brut (cf. _depuis_format_nettoye) : source_id =
      id numérique de la source, identique à celui des imports d'août, donc
      les annonces déjà importées sont sautées (idempotence inchangée).
      Géolocalisation : un lieu reconnu dans le texte et le référentiel
      officiel est prioritaire. Les coordonnées du fichier ne sont utilisables
      qu'en dernier recours si elles ne sont pas marquées « aléatoire » ; un
      point aléatoire n'est jamais utilisé pour déterminer une commune ou une
      commune_geom. Les prix dont prix_note signale une correction automatique
      par ÷10 ou ÷100 sont rejetés ; les autres notes sont conservées dans
      metadata.prix_note_source.
"""

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

import requests
from django.conf import settings
from django.contrib.gis.db.models import Union as UnionGeom
from django.contrib.gis.geos import Point
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from annonces.api_views import MAX_PHOTO_OCTETS
from annonces.models import Annonce, Parcelle, Photo
from annonces.serializers import (
    PRIX_M2_MAX, PRIX_M2_MIN, PRIX_MAD_MAX, SURFACE_HA_MAX, SURFACE_HA_MIN,
)
from geo.models import CommuneGeom, ProvinceGeom, RegionOfficielle

DATA_DIR = Path(__file__).resolve().parent.parent.parent / 'data' / 'scraped'

DEFAULT_FILES = {
    'avito': DATA_DIR / 'annonces_avito_20260810_085604.json',
    'mubawab': DATA_DIR / 'annonces_mubawab_20260810_092104.json',
}

BOT_USERS = {
    'avito': {
        'email': 'scraper.avito@akal.ma',
        'nom': 'Import',
        'prenom': 'Avito',
    },
    'mubawab': {
        'email': 'scraper.mubawab@akal.ma',
        'nom': 'Import',
        'prenom': 'Mubawab',
    },
}

# Segment d'URL Avito juste après "/fr/" — souvent une localité, parfois un
# nom de route ("route_de_fes") ou un fourre-tout ("autre_secteur") qui ne
# matchera simplement aucune commune, ce qui est le comportement voulu
# (jamais de faux positif forcé).
def _ville_brute_depuis_url_avito(url: str) -> str | None:
    try:
        segment = url.split('/fr/', 1)[1].split('/', 1)[0]
    except IndexError:
        return None
    return segment.replace('_', ' ').replace('-', ' ').strip() or None


def _normaliser(texte: str) -> str:
    """Minuscule, sans accents, espaces normalisés — pour comparaison exacte
    insensible à la casse/accentuation, jamais de correspondance approchée."""
    sans_accents = unicodedata.normalize('NFKD', texte).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(sans_accents.lower().split())


def _normaliser_pour_recherche(texte: str) -> str:
    """Comme _normaliser, en remplaçant en plus toute ponctuation par des
    espaces — pour chercher un nom de lieu à l'intérieur d'un texte libre
    (titre/description), jamais pour la comparaison d'égalité stricte
    ci-dessus (URL Avito vs nom de commune)."""
    return re.sub(r'[^a-z0-9]+', ' ', _normaliser(texte)).strip()


def _contient_lieu(texte_normalise: str, nom_lieu_normalise: str) -> bool:
    """Vrai si `nom_lieu_normalise` apparaît dans `texte_normalise` à limites
    de mots (jamais une correspondance partielle à l'intérieur d'un autre
    mot, ex. la commune "Ain" ne doit pas matcher dans "certain") — les deux
    arguments déjà passés par _normaliser_pour_recherche."""
    return re.search(rf'(?:^| ){re.escape(nom_lieu_normalise)}(?:$| )', texte_normalise) is not None


def _chercher_lieu_dans_texte(texte_normalise, lieux_tries_par_longueur):
    """Premier lieu de `lieux_tries_par_longueur` (liste de (nom_normalisé,
    objet), triée par longueur de nom décroissante) trouvé dans le texte.
    Le tri privilégie une correspondance plus longue donc plus spécifique
    (ex. "sidi bennour" avant un éventuel nom plus court qui y serait inclus)
    plutôt qu'un ordre arbitraire de dict."""
    for nom_normalise, obj in lieux_tries_par_longueur:
        if _contient_lieu(texte_normalise, nom_normalise):
            return obj
    return None


def _index_pour_recherche_texte(objets, nom_attribut):
    """Liste de (nom_normalisé, objet) triée par longueur de nom décroissante,
    prête pour _chercher_lieu_dans_texte — `nom_attribut` normalisé via
    _normaliser_pour_recherche (PAS _normaliser : les clés doivent subir la
    même normalisation que le texte scanné, notamment le retrait de la
    ponctuation — un nom de région comme "Fès-Meknès" doit pouvoir matcher
    "région de Fès-Meknès" une fois le tiret réduit à un espace des deux
    côtés). Distinct des dicts *_normalisees (comparaison d'égalité stricte,
    ex. segment d'URL Avito), qui gardent _normaliser tel quel."""
    return sorted(
        ((_normaliser_pour_recherche(getattr(o, nom_attribut)), o) for o in objets),
        key=lambda kv: -len(kv[0]),
    )


PRECISION_SANS_ANCRAGE = 'aléatoire'


def _precision_aleatoire(precision) -> bool:
    """Reconnaît une précision de localisation explicitement aléatoire."""
    precision_normalisee = _normaliser(str(precision or ''))
    return _normaliser(PRECISION_SANS_ANCRAGE) in precision_normalisee


def _prix_note_correction_automatique(note) -> bool:
    """Vrai si la note identifie une correction automatique par ÷10 ou ÷100.

    Une simple mention de calcul à partir d'un prix explicite au m² ou à
    l'hectare ne suffit pas à rejeter l'annonce.
    """
    if not isinstance(note, str) or not note.strip():
        return False
    note_normalisee = _normaliser(note)
    correction = re.search(
        r'\b(?:corrig\w*|correction|ajust\w*|automatiqu\w*)\b', note_normalisee,
    )
    division = (
        re.search(r'(?:÷|/)\s*(?:10|100)\b', note)
        or re.search(r'\bdivis(?:e|ion)\s+par\s+(?:10|100)\b', note_normalisee)
    )
    return correction is not None and division is not None


def _est_format_nettoye(data) -> bool:
    return isinstance(data, list)


def _depuis_format_nettoye(entree: dict) -> dict:
    """Ramène une entrée du jeu nettoyé (liste, cf. docstring du module) au
    format brut attendu par _importer_entree. Ne reprend jamais latitude/
    longitude du fichier qu'en dernier recours (cf. docstring)."""
    source_id = (entree.get('ref_externe') or '').split('-', 1)[-1]
    prix_dh = entree.get('prix_dh')
    precision_aleatoire = _precision_aleatoire(entree.get('localisation_precision'))
    # `lieu_detecte` est un nom de lieu lu dans l'annonce, sauf quand le
    # pipeline n'a rien trouvé et a tiré un point au hasard.
    lieu = None if precision_aleatoire else entree.get('lieu_detecte')
    return {
        'id_annonce': source_id,
        'url': entree.get('url_source'),
        'titre': entree.get('titre'),
        'description': entree.get('description'),
        'prix_dh': prix_dh,
        'surface_m2': entree.get('surface_m2'),
        'categorie': entree.get('type_bien'),
        'titre_foncier': entree.get('titre_foncier'),
        'images': entree.get('images') or [],
        'date_scraping': entree.get('date_scraping'),
        '_lieu_detecte': lieu,
        '_prix_note': entree.get('prix_note'),
        '_date_publication_source': entree.get('date_publication'),
        '_latitude': entree.get('latitude'),
        '_longitude': entree.get('longitude'),
        '_point_aleatoire': precision_aleatoire,
    }


class Command(BaseCommand):
    help = (
        "Importe les annonces scrapées Avito/Mubawab (JSON) — idempotent, "
        "n'invente jamais de donnée absente et laisse toutes les annonces en brouillon."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--source', choices=['avito', 'mubawab', 'all'], default='all',
            help="Source à importer (défaut: all).",
        )
        parser.add_argument(
            '--file', default=None,
            help="Chemin JSON explicite (export brut par source ou liste nettoyée pour --source all).",
        )
        parser.add_argument(
            '--max-photos', type=int, default=3,
            help="Nombre maximum de photos téléchargées par annonce (défaut: 3).",
        )
        parser.add_argument(
            '--skip-images', action='store_true',
            help="N'essaie jamais de télécharger d'image (import plus rapide, annonces sans photo).",
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help="Simule validations et géolocalisation sans aucune écriture en base ni téléchargement de photos.",
        )
        parser.add_argument(
            '--force', action='store_true',
            help="Requis pour un import réel sous akal.settings.prod ; inutile avec --dry-run.",
        )

    def handle(self, *args, **options):
        # Garde-fou production (audit go-live du 2026-08-11) : rien n'empêche
        # techniquement de lancer cette commande contre la base de prod si on
        # y a accès, mais ce n'est jamais son usage prévu (données de test
        # local uniquement). Un import accidentel en prod ne serait de toute
        # façon jamais visible publiquement tant que AKAL_DATASET reste
        # 'simulated' (défaut, cf. dataset_actif()) — cette vérification est
        # une seconde ligne de défense explicite, pas la seule.
        if (
            settings.SETTINGS_MODULE == 'akal.settings.prod'
            and not options['force']
            and not options['dry_run']
        ):
            raise CommandError(
                "Cette commande importe des données de test (Avito/Mubawab) — jamais destinée à la "
                "production. Relancez avec --force si c'est réellement intentionnel."
            )

        source_arg = options['source']
        self._donnees_fichier = None
        if options['file']:
            chemin = Path(options['file'])
            if not chemin.exists():
                raise CommandError(f"Fichier introuvable : {chemin}")
            with open(chemin, encoding='utf-8') as f:
                self._donnees_fichier = json.load(f)
            if source_arg == 'all' and not _est_format_nettoye(self._donnees_fichier):
                raise CommandError(
                    "--file avec un export brut requiert --source avito ou --source mubawab (pas 'all')."
                )

        sources = ['avito', 'mubawab'] if source_arg == 'all' else [source_arg]

        communes = list(CommuneGeom.objects.all())
        self._communes_normalisees = {_normaliser(c.nom_affichage): c for c in communes}
        # Index séparé pour la recherche dans un texte libre (titre/
        # description) : cf. _index_pour_recherche_texte — normalisation
        # différente de self._communes_normalisees ci-dessus (égalité stricte
        # sur le segment d'URL Avito, inchangée).
        self._communes_tries = _index_pour_recherche_texte(communes, 'nom_affichage')

        # Repli RÉGION (approximatif, décision produit du 2026-08-18 — cf.
        # docstring du module) : uniquement quand aucune commune n'a pu être
        # identifiée. self._region_centroides calculé une seule fois ici (12
        # régions, coût négligeable) plutôt qu'à chaque annonce.
        regions = list(RegionOfficielle.objects.all())
        self._regions_tries = _index_pour_recherche_texte(regions, 'nom')
        self._region_centroides = {}
        for region in regions:
            union = ProvinceGeom.objects.filter(region=region).aggregate(u=UnionGeom('geom'))['u']
            if union is not None:
                self._region_centroides[region.pk] = union.centroid

        # État du repli navigateur headless (cf. _telecharger_via_navigateur) :
        # None = jamais tenté, False = tenté et indisponible (désactivé pour
        # le run), sinon l'instance Browser réutilisée pour toutes les photos.
        self._browser = None
        self._playwright_ctx = None

        try:
            bilan_global = []
            for source in sources:
                fichier = Path(options['file']) if options['file'] else DEFAULT_FILES[source]
                bilan_global.append(self._importer_source(source, fichier, options))
        finally:
            if self._browser:
                self._browser.close()
            if self._playwright_ctx:
                self._playwright_ctx.stop()

        if options['dry_run']:
            total = {
                cle: sum(b[cle] for b in bilan_global)
                for cle in (
                    'lues', 'importables', 'rejetees', 'prix_corriges_rejetes',
                    'coordonnees_aleatoires_ignorees', 'resteraient_brouillon',
                    'deja_importees',
                )
            }
            self.stdout.write('\n== SIMULATION À BLANC — aucune écriture en base ==')
            for b in bilan_global:
                self.stdout.write(
                    f"{b['source']}: {b['lues']} analysées, {b['importables']} importables, "
                    f"{b['rejetees']} rejetées, {b['prix_corriges_rejetes']} prix corrigés rejetés, "
                    f"{b['coordonnees_aleatoires_ignorees']} annonces avec coordonnées aléatoires ignorées, "
                    f"{b['resteraient_brouillon']} resteraient en brouillon, "
                    f"{b['deja_importees']} déjà présentes."
                )
            self.stdout.write(
                f"TOTAL : {total['lues']} annonces analysées ; {total['importables']} importables ; "
                f"{total['rejetees']} rejetées ; {total['prix_corriges_rejetes']} prix corrigés rejetés ; "
                f"{total['coordonnees_aleatoires_ignorees']} annonces avec coordonnées aléatoires ignorées ; "
                f"{total['resteraient_brouillon']} resteraient en brouillon ; "
                f"{total['deja_importees']} déjà présentes."
            )
            self.stdout.write('Aucune annonce n’a été importée ; aucun fichier photo téléchargé.')
            for b in bilan_global:
                for raison, n in b['raisons_rejet'].items():
                    self.stdout.write(f"Rejet {b['source']} [{raison}] : {n}")
        else:
            self.stdout.write(self.style.MIGRATE_HEADING('\n== Bilan global ==\n'))
            for b in bilan_global:
                self.stdout.write(
                    f"{b['source']:>8} | lues: {b['lues']:>4} | importees: {b['importees']:>4} | "
                    f"deja_importees: {b['deja_importees']:>4} | rejetees: {b['rejetees']:>4} | "
                    f"publiees: {b['publiees']:>4} | geolocalisees: {b['geolocalisees']:>4} | "
                    f"geolocalisees_approx: {b['geolocalisees_approx']:>4} | "
                    f"photos_ok: {b['photos_ok']:>4} | photos_echec: {b['photos_echec']:>4}"
                )
                if b['raisons_rejet']:
                    for raison, n in b['raisons_rejet'].items():
                        self.stdout.write(f"           rejet [{raison}]: {n}")

    # ──────────────────────────────────────────────

    def _importer_source(self, source, fichier, options):
        libelle = 'Simulation' if options['dry_run'] else 'Import'
        self.stdout.write(self.style.MIGRATE_HEADING(f'\n== {libelle} {source} ({fichier.name}) ==\n'))

        if not fichier.exists():
            raise CommandError(f"Fichier introuvable : {fichier}")

        if self._donnees_fichier is not None:
            data = self._donnees_fichier
        else:
            with open(fichier, encoding='utf-8') as f:
                data = json.load(f)
        if _est_format_nettoye(data):
            entrees = [_depuis_format_nettoye(e) for e in data if e.get('source') == source]
        else:
            entrees = data.get('annonces', [])

        bot = None
        if not options['dry_run']:
            bot, _ = User.objects.get_or_create(
                email=BOT_USERS[source]['email'],
                defaults={
                    'nom': BOT_USERS[source]['nom'],
                    'prenom': BOT_USERS[source]['prenom'],
                    'role': 'VENDEUR',
                    'is_verified': True,
                },
            )

        bilan = {
            'source': source, 'lues': len(entrees), 'importees': 0,
            'deja_importees': 0, 'rejetees': 0, 'publiees': 0,
            'importables': 0, 'prix_corriges_rejetes': 0,
            'coordonnees_aleatoires_ignorees': 0, 'resteraient_brouillon': 0,
            'geolocalisees': 0, 'geolocalisees_approx': 0,
            'photos_ok': 0, 'photos_echec': 0,
            'raisons_rejet': {},
        }

        for entree in entrees:
            self._importer_entree(source, entree, bot, options, bilan)

        return bilan

    def _rejeter(self, bilan, raison):
        bilan['rejetees'] += 1
        bilan['raisons_rejet'][raison] = bilan['raisons_rejet'].get(raison, 0) + 1
        if raison == 'prix corrigé automatiquement (÷10 ou ÷100)':
            bilan['prix_corriges_rejetes'] += 1

    @transaction.atomic
    def _importer_entree(self, source, entree, bot, options, bilan):
        point_aleatoire = bool(entree.get('_point_aleatoire')) or _precision_aleatoire(
            entree.get('localisation_precision')
        )
        lat_f = entree.get('_latitude', entree.get('latitude'))
        lng_f = entree.get('_longitude', entree.get('longitude'))
        if options['dry_run'] and point_aleatoire and (lat_f is not None or lng_f is not None):
            bilan['coordonnees_aleatoires_ignorees'] += 1

        source_id = str(entree.get('id_annonce') or '').strip()
        if not source_id:
            self._rejeter(bilan, 'id_annonce absent')
            return

        if Annonce.objects.filter(source=source, source_id=source_id).exists():
            bilan['deja_importees'] += 1
            return

        prix_note = entree.get('_prix_note', entree.get('prix_note'))
        if _prix_note_correction_automatique(prix_note):
            self._rejeter(bilan, 'prix corrigé automatiquement (÷10 ou ÷100)')
            return

        titre = (entree.get('titre') or '').strip()
        if not titre:
            self._rejeter(bilan, 'titre absent')
            return
        titre = titre[:120]  # Annonce.titre = CharField(max_length=120)

        prix_dh = entree.get('prix_dh')
        if not prix_dh or prix_dh <= 0:
            self._rejeter(bilan, 'prix absent ou nul')
            return
        try:
            prix_mad = Decimal(str(prix_dh)).quantize(Decimal('0.01'))
        except InvalidOperation:
            self._rejeter(bilan, 'prix illisible')
            return
        # Annonce.prix_mad = DecimalField(max_digits=12, decimal_places=2) —
        # borne à 9 999 999 999.99. Une source scrapée peut porter un prix
        # aberrant (faute de saisie, doublon de chiffre côté annonceur) ; sans
        # ce garde-fou, la valeur passe la validation ci-dessus (elle est bien
        # > 0) puis fait planter tout le run sur un DataError Postgres au save
        # (constaté en local lors de l'import du 13/08 avec un id Mubawab à
        # 16 366 000 000 DH). Rejeté
        # proprement plutôt que tronqué — même principe que le reste : jamais
        # de valeur inventée/corrigée à la place de la source.
        if prix_mad >= Decimal('10000000000'):
            self._rejeter(bilan, 'prix hors limites (dépasse la capacité du champ)')
            return

        surface_m2 = entree.get('surface_m2')
        if not surface_m2 or surface_m2 <= 0:
            self._rejeter(bilan, 'surface absente ou nulle')
            return
        surface_ha = (Decimal(str(surface_m2)) / Decimal('10000')).quantize(Decimal('0.01'))
        if surface_ha <= 0:
            # Arrondi à 0.00 ha (surface_m2 très petite, ex. < 50 m²) —
            # inexploitable pour Parcelle.surface_ha (DecimalField, pas de
            # zéro métier valide), rejeté plutôt que stocké à 0.
            self._rejeter(bilan, 'surface trop petite après conversion en ha')
            return

        # Mêmes garde-fous de plausibilité qu'un dépôt via l'API (audit M1,
        # annonces/serializers.py) : les exports bruts contiennent des prix de
        # 20 DH comme de 16 milliards de DH. Rejeté, jamais corrigé.
        if prix_mad > PRIX_MAD_MAX:
            self._rejeter(bilan, 'prix hors bornes métier')
            return
        if not (SURFACE_HA_MIN <= surface_ha <= SURFACE_HA_MAX):
            self._rejeter(bilan, 'surface hors bornes métier')
            return
        prix_m2 = prix_mad / (surface_ha * 10000)
        if not (PRIX_M2_MIN <= prix_m2 <= PRIX_M2_MAX):
            self._rejeter(bilan, 'prix au m² incohérent')
            return

        description = (entree.get('description') or '').strip()

        # ── Géolocalisation : COMMUNE (précis) puis, à défaut, RÉGION
        # (approximatif) — cf. docstring du module pour la distinction.
        ville_brute = _ville_brute_depuis_url_avito(entree.get('url', '')) if source == 'avito' else None
        commune_geom = self._communes_normalisees.get(_normaliser(ville_brute)) if ville_brute else None

        # Texte libre passé au crible si l'URL n'a rien donné (Avito) ou pour
        # toute la donnée disponible (Mubawab, qui n'a pas de segment d'URL
        # exploitable) — titre + description + segment d'URL brut le cas
        # échéant (un intitulé d'URL Avito non reconnu comme commune, ex.
        # "region-de-fes", peut tout de même matcher une région).
        lieu_detecte = None if point_aleatoire else entree.get('_lieu_detecte')
        texte_recherche = _normaliser_pour_recherche(
            f"{titre} {description} {ville_brute or ''} {lieu_detecte or ''}"
        )
        if commune_geom is None:
            commune_geom = _chercher_lieu_dans_texte(texte_recherche, self._communes_tries)

        region_approx = None
        if commune_geom is None:
            region_approx = _chercher_lieu_dans_texte(texte_recherche, self._regions_tries)

        # Dernier recours (jeu nettoyé uniquement) : point fourni par le
        # fichier, rattaché à la commune officielle qui le contient.
        precision_fichier = None
        if (
            not point_aleatoire
            and commune_geom is None
            and lat_f is not None
            and lng_f is not None
        ):
            point_fichier = Point(float(lng_f), float(lat_f), srid=4326)
            commune_fichier = CommuneGeom.objects.filter(geom__contains=point_fichier).first()
            if commune_fichier is not None:
                commune_geom = commune_fichier
                region_approx = None
                precision_fichier = 'fichier'

        latitude = longitude = geom = None
        if precision_fichier is not None:
            latitude, longitude = float(lat_f), float(lng_f)
            geom = Point(longitude, latitude, srid=4326)
            bilan['geolocalisees_fichier'] = bilan.get('geolocalisees_fichier', 0) + 1
        elif commune_geom is not None:
            centroide = commune_geom.geom.centroid
            latitude, longitude = centroide.y, centroide.x
            geom = Point(longitude, latitude, srid=4326)
            bilan['geolocalisees'] += 1
        elif region_approx is not None:
            centroide = self._region_centroides.get(region_approx.pk)
            if centroide is not None:
                latitude, longitude = centroide.y, centroide.x
                geom = Point(longitude, latitude, srid=4326)
                bilan['geolocalisees_approx'] += 1

        if options['dry_run']:
            bilan['importables'] += 1
            bilan['resteraient_brouillon'] += 1
            return

        parcelle = Parcelle.objects.create(
            # `commune_geom` jamais renseigné pour un repli RÉGION (seul le
            # cas COMMUNE identifié par le texte ou un point de fichier fiable
            # ci-dessus le fait) : is_geolocated() (annonces/models.py) exige
            # commune_geom_id + lat/lng, donc ces annonces approximatives ne
            # sont pas "géolocalisées" au sens strict — seule la carte du
            # catalogue affiche leur pin (lat/lng suffisent à
            # CarteParcelles.tsx, cf. AnnonceAPIFilter.lat_min/max/lng_min/max
            # côté API qui filtrent déjà directement sur ces deux champs).
            commune_geom=commune_geom,
            surface_ha=surface_ha,
            latitude=latitude,
            longitude=longitude,
            geom=geom,
            # statut_foncier/acces_eau/topographie/acces_routier : laissés
            # NULL, aucune source scrapée ne les documente (cf. docstring).
            metadata={
                'source': source,
                'categorie_source': entree.get('categorie'),
                'titre_foncier_source': entree.get('titre_foncier'),
                'date_scraping_source': entree.get('date_scraping'),
                'date_publication_source': entree.get('_date_publication_source'),
                'prix_note_source': entree.get('_prix_note'),
                # Traçabilité de la précision — jamais consommé par le
                # frontend (le champ n'existe nulle part côté DTO/API), utile
                # seulement pour un audit ultérieur en base ou en admin.
                'geoloc_precision': precision_fichier or ('commune' if commune_geom is not None else ('region' if region_approx is not None else None)),
            },
        )

        annonce = Annonce.objects.create(
            parcelle=parcelle,
            proprietaire=bot,
            titre=titre,
            description=description,
            prix_mad=prix_mad,
            statut=Annonce.StatutAnnonce.BROUILLON,
            date_publication=None,
            source=source,
            source_id=source_id,
            source_url=(entree.get('url') or '')[:500] or None,
        )

        if not options['skip_images']:
            self._importer_photos(entree.get('images') or [], annonce, options['max_photos'], bilan)

        bilan['importees'] += 1

    def _importer_photos(self, urls, annonce, max_photos, bilan):
        ordre = 0
        for url in urls[:max_photos]:
            contenu, extension = self._recuperer_octets_image(url)
            if contenu is None:
                bilan['photos_echec'] += 1
                continue

            photo = Photo(annonce=annonce, ordre=ordre)
            photo.image.save(
                f"scraped_{annonce.source}_{annonce.source_id}_{ordre}.{extension}",
                ContentFile(contenu),
                save=True,
            )
            ordre += 1
            bilan['photos_ok'] += 1

    def _recuperer_octets_image(self, url):
        """
        (octets, extension) de l'image à l'URL donnée, ou (None, None) si
        indisponible.

        Chemin rapide : requests.get() direct (marche pour la plupart des
        CDN, ex. Mubawab/CloudFront). Repli : navigateur headless (cf.
        _telecharger_via_navigateur) pour les CDN derrière un challenge JS
        (constaté sur content.avito.ma — Cloudflare répond avec une page de
        challenge HTML plutôt que l'image tant que le JS n'est pas exécuté ;
        un navigateur réel passe ce challenge normalement, cf. audit du
        2026-08-13 : image identique accessible via Playwright/Chromium).

        Toujours validé en vrai contenu image (PIL, même garde-fou que
        l'upload utilisateur) avant d'être retourné — jamais de confiance
        aveugle dans un status 200. L'extension vient du format réel détecté
        par PIL, jamais de l'URL : les URLs Avito n'ont pas d'extension de
        fichier (juste un id numérique), et url.rsplit('.', 1) tombait sur
        le point de "avito.ma" — fichiers stockés avec une "extension"
        invalide (ex. "ma/cl") et donc un Content-Type application/octet-stream
        au lieu de image/jpeg côté stockage (constaté et corrigé le 2026-08-13).
        """
        for tentative in (self._telecharger_direct, self._telecharger_via_navigateur):
            candidat = tentative(url)
            if candidat is None or len(candidat) > MAX_PHOTO_OCTETS:
                continue
            try:
                from PIL import Image
                img = Image.open(BytesIO(candidat))
                format_detecte = (img.format or 'JPEG').lower()
                img.verify()
            except Exception:
                continue
            extension = {'jpeg': 'jpg'}.get(format_detecte, format_detecte)[:5]
            return candidat, extension
        return None, None

    def _telecharger_direct(self, url):
        try:
            reponse = requests.get(url, timeout=8)
            reponse.raise_for_status()
            return reponse.content
        except Exception:
            return None

    def _telecharger_via_navigateur(self, url):
        """
        Repli navigateur (Playwright/Chromium), lancé une seule fois par
        exécution de la commande (self._browser, cf. handle()) et réutilisé
        pour toutes les photos — instancier un navigateur par photo serait
        beaucoup trop coûteux. Si Playwright n'est pas installé ou que le
        lancement échoue, désactivé silencieusement pour le reste du run
        (self._browser passe à False) : ce repli est un complément, jamais
        une dépendance dure de la commande.

        headless=False, volontairement : Cloudflare détecte spécifiquement
        Chromium en mode headless et sert le challenge JS au lieu de
        l'image (403) même quand le JS s'exécute correctement — testé et
        confirmé le 2026-08-13 (headless=True -> 403, headless=False -> 200
        sur la même URL). Ça exige un vrai display ; marche sur un poste de
        dev avec interface graphique (cas d'usage prévu, cf. garde-fou prod
        plus haut), pas sur un serveur headless sans Xvfb.
        """
        if self._browser is False:
            return None
        if self._browser is None:
            try:
                # Playwright sync API instancie une boucle asyncio dans ce
                # thread ; Django détecte alors (à tort, pour notre usage)
                # un contexte async et bloque les appels ORM synchrones
                # (SynchronousOnlyOperation) — y compris ceux qui suivent,
                # hors de Playwright, dans le reste de _importer_entree().
                # Échappatoire officielle Django pour ce cas exact.
                import os
                os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')
                from playwright.sync_api import sync_playwright
                self._playwright_ctx = sync_playwright().start()
                self._browser = self._playwright_ctx.chromium.launch(headless=False)
            except Exception as exc:
                self.stderr.write(self.style.WARNING(
                    f"Playwright indisponible ({exc}) — repli navigateur désactivé pour ce run."
                ))
                self._browser = False
                return None

        page = None
        try:
            page = self._browser.new_page()
            reponse = page.goto(url, timeout=15000)
            if reponse is None or not reponse.ok:
                return None
            return reponse.body()
        except Exception:
            return None
        finally:
            if page is not None:
                page.close()
