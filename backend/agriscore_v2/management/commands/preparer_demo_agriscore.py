"""
Prépare les 3 annonces de DÉMONSTRATION AgriScore (2026-12-08).

    python manage.py preparer_demo_agriscore [--dry-run] [--reset] [--epingle-jours N]

À partir du fichier versionné ``agriscore_v2/demo/profils_demo.json`` :

1. crée (ou met à jour) un vendeur fictif, 3 parcelles ``is_demo=True`` et
   3 annonces ``source='synthetic_demo'`` en ligne, avec photos générées
   (aucune personne, aucune image protégée) ;
2. calcule le Passeport v1 avec les agents SYNTHÉTIQUES (aucun appel réseau) ;
3. évalue les 6 cultures v2 sur les observations fournies, sans collecte ;
4. génère le rapport A–E, avec provenance et empreintes ;
5. épingle les 3 annonces en tête du catalogue pour ``--epingle-jours`` jours.

Idempotent : relancée, la commande ne crée aucun doublon et ne recalcule les
évaluations / le rapport que si les observations ont changé.

``--reset`` ne supprime QUE ses propres objets : annonces ``synthetic_demo``
dont le ``source_id`` figure dans le fichier, parcelles ``is_demo`` qu'elles
portent, vendeur fictif (domaine ``.invalid``) s'il n'a plus d'annonce.
Une annonce réelle n'est jamais lue pour être modifiée ni supprimée.

Visibles seulement si ``AKAL_DEMO_ACTIVE=1`` (cf. annonces/managers.py).
"""

from __future__ import annotations

import hashlib
import io
import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.db.models.functions import PointOnSurface
from django.contrib.gis.geos import Point
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from agriscore.models import ConfigurationAgriScore
from agriscore.orchestrateur import PIPELINE_VERSION
from agriscore.passeport import passeport_demo
from agriscore.v2 import PROFILS
from agriscore.v2.profiles import PROFIL_VERSION
from agriscore.v2.schemas import MOTEUR_VERSION
from agriscore_v2.demo.rapport import VERSION_RAPPORT, empreinte, generer_rapport
from agriscore_v2.models import RapportAgriScore
from agriscore_v2.services import evaluer_toutes_cultures
from annonces.models import Annonce, Parcelle, Photo
from geo.models import CommuneGeom

FICHIER_PROFILS = Path(__file__).resolve().parents[2] / 'demo' / 'profils_demo.json'
DOSSIER_PHOTOS = FICHIER_PROFILS.parent / 'photos'
SOURCE = Annonce.Source.SYNTHETIC_DEMO
SOURCE_OBSERVATION = 'synthetic_demo — donnée fictive de démonstration'
MAX_ANNONCES_DEMO = 3


def charger_profils(chemin: Path = FICHIER_PROFILS) -> tuple[dict, str]:
    brut = chemin.read_bytes()
    donnees = json.loads(brut)
    parcelles = donnees.get('parcelles') or []
    ids = [p['source_id'] for p in parcelles]
    if len(parcelles) != MAX_ANNONCES_DEMO or len(set(ids)) != len(ids):
        raise CommandError(f"{chemin.name} doit décrire exactement {MAX_ANNONCES_DEMO} parcelles distinctes.")
    if not donnees['vendeur']['email'].endswith('.invalid'):
        raise CommandError("Le vendeur fictif doit avoir une adresse en .invalid (jamais délivrable).")
    return donnees, hashlib.sha256(brut).hexdigest()


def observations_v2(profil: dict) -> dict:
    """Observations v2 du profil, toutes sourcées « synthetic_demo »."""
    obs = {}
    for cle, bloc in profil['v2'].items():
        obs[cle] = {**bloc, 'source': SOURCE_OBSERVATION}
        if bloc.get('statut') == 'inconnu':
            obs[cle] = {'valeur': None, 'statut': 'inconnu', 'source': ''}
    return obs


def _photo(titre: str, couleur: tuple[int, int, int], ordre: int) -> bytes:
    """Image générée : dégradé « champ » + mention fictive. Aucune personne."""
    from PIL import Image, ImageDraw, ImageFont

    largeur, hauteur = 1200, 800
    img = Image.new('RGB', (largeur, hauteur))
    draw = ImageDraw.Draw(img)
    ciel = (196, 214, 226)
    horizon = int(hauteur * (0.38 + 0.06 * ordre))
    for y in range(hauteur):
        if y < horizon:
            t = y / horizon
            c = tuple(int(ciel[i] * (1 - 0.15 * t)) for i in range(3))
        else:
            t = (y - horizon) / (hauteur - horizon)
            c = tuple(min(255, int(couleur[i] * (0.8 + 0.4 * t))) for i in range(3))
        draw.line([(0, y), (largeur, y)], fill=c)
    for k in range(8):  # sillons
        y0 = horizon + (k + 1) * (hauteur - horizon) // 9
        draw.line([(0, y0), (largeur, y0 - 30 + 10 * ordre)], fill=tuple(max(0, v - 25) for v in couleur), width=3)
    try:
        police = ImageFont.truetype('DejaVuSans-Bold.ttf', 34)
        petite = ImageFont.truetype('DejaVuSans.ttf', 24)
    except OSError:
        police = petite = ImageFont.load_default()
    draw.rectangle([0, hauteur - 110, largeur, hauteur], fill=(20, 20, 20))
    draw.text((30, hauteur - 100), 'PARCELLE DE DÉMONSTRATION — IMAGE FICTIVE', font=police, fill=(255, 255, 255))
    draw.text((30, hauteur - 52), titre[:80], font=petite, fill=(230, 230, 230))
    tampon = io.BytesIO()
    img.save(tampon, format='JPEG', quality=85)
    return tampon.getvalue()


class Command(BaseCommand):
    help = "Crée les 3 annonces de démonstration AgriScore (fictives), leurs scores et rapports."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="N'écrit rien, affiche ce qui serait fait.")
        parser.add_argument('--reset', action='store_true',
                            help="Supprime uniquement les objets de démonstration créés par cette commande.")
        parser.add_argument('--epingle-jours', type=int, default=7,
                            help="Durée de l'épinglage en tête du catalogue (0 = pas d'épinglage).")

    # ── Entrée ────────────────────────────────────────────────────────────

    def handle(self, *args, **options):
        donnees, empreinte_fichier = charger_profils()
        self.donnees, self.empreinte_fichier = donnees, empreinte_fichier
        source_ids = [p['source_id'] for p in donnees['parcelles']]

        etrangeres = Annonce.objects.filter(source=SOURCE).exclude(source_id__in=source_ids)
        if etrangeres.exists():
            raise CommandError(
                f"{etrangeres.count()} annonce(s) synthetic_demo inconnue(s) du fichier : "
                "arrêt (maximum 3 annonces de démonstration)."
            )

        if options['reset']:
            self._reset(source_ids, options['dry_run'])
            return
        if options['dry_run']:
            self._dry_run(donnees)
            return

        vendeur = self._vendeur(donnees['vendeur'])
        fin = timezone.now() + timedelta(days=options['epingle_jours']) if options['epingle_jours'] > 0 else None
        for rang, profil in enumerate(donnees['parcelles'], start=1):
            with transaction.atomic():
                annonce, cree = self._annonce(profil, vendeur, rang, fin)
                rapport, recalcule = self._scores_et_rapport(annonce, profil)
            etat = 'créée' if cree else 'à jour'
            calc = 'recalculés' if recalcule else 'inchangés'
            self.stdout.write(
                f"  {profil['cle']} — {annonce.titre}\n"
                f"      annonce {annonce.id} ({etat}), parcelle {annonce.parcelle_id}\n"
                f"      score v1 {rapport.contenu['sections']['B']['score']} — rapport {rapport.id} ({calc})"
            )
        if not settings.AKAL_DEMO_ACTIVE:
            self.stdout.write(self.style.WARNING(
                "AKAL_DEMO_ACTIVE est désactivé : les annonces existent mais restent invisibles."
            ))
        self.stdout.write(self.style.SUCCESS(f"{len(source_ids)} annonces de démonstration prêtes."))

    # ── Dry-run / reset ───────────────────────────────────────────────────

    def _dry_run(self, donnees):
        for p in donnees['parcelles']:
            existe = Annonce.objects.filter(source=SOURCE, source_id=p['source_id']).exists()
            self.stdout.write(f"  [dry-run] {p['cle']} {p['titre']} — {'mise à jour' if existe else 'création'}")
        self.stdout.write("  [dry-run] aucune écriture.")

    def _reset(self, source_ids, dry_run):
        annonces = list(
            Annonce.objects.filter(source=SOURCE, source_id__in=source_ids, parcelle__is_demo=True)
            .select_related('parcelle')
        )
        for a in annonces:
            self.stdout.write(f"  {'[dry-run] ' if dry_run else ''}suppression {a.id} — {a.titre}")
        if dry_run:
            return
        with transaction.atomic():
            for a in annonces:
                for photo in a.photos.all():
                    photo.image.delete(save=False)
                parcelle = a.parcelle
                a.delete()
                if parcelle.is_demo and not parcelle.annonces.exists():
                    parcelle.delete()
            User = get_user_model()
            vendeur = User.objects.filter(email=self.donnees['vendeur']['email']).first()
            if vendeur and vendeur.email.endswith('.invalid') and not Annonce.objects.filter(proprietaire=vendeur).exists():
                vendeur.delete()
        self.stdout.write(self.style.SUCCESS(f"{len(annonces)} annonce(s) de démonstration supprimée(s)."))

    # ── Création ──────────────────────────────────────────────────────────

    def _vendeur(self, v):
        User = get_user_model()
        vendeur, cree = User.objects.get_or_create(
            email=v['email'],
            defaults={'prenom': v['prenom'], 'nom': v['nom'], 'role': 'VENDEUR', 'is_verified': False},
        )
        if cree:
            vendeur.set_unusable_password()
            vendeur.save(update_fields=['password'])
        return vendeur

    def _commune(self, ref):
        commune = (
            CommuneGeom.objects.filter(nom_affichage__iexact=ref['nom'], province__nom__iexact=ref['province'])
            .annotate(pt=PointOnSurface('geom')).first()
        )
        if commune is None:
            raise CommandError(f"Commune introuvable dans le référentiel : {ref['nom']} ({ref['province']}).")
        return commune

    def _annonce(self, profil, vendeur, rang, fin):
        commune = self._commune(profil['commune'])
        lat, lon = round(commune.pt.y, 5), round(commune.pt.x, 5)
        meta_demo = {
            'version': self.donnees['version'],
            'cle': profil['cle'],
            'scenario': profil['scenario'],
            'v1': profil['v1'],
            'v2': profil['v2'],
            'complements': profil.get('complements') or {},
            'photos': profil.get('photos') or [],
        }
        champs_parcelle = {
            'surface_ha': Decimal(str(profil['surface_ha'])),
            'statut_foncier': profil['statut_foncier'],
            'acces_eau': profil['acces_eau'],
            'topographie': profil['topographie'],
            'acces_routier': profil['acces_routier'],
            'commune_geom': commune,
            'latitude': lat, 'longitude': lon, 'geom': Point(lon, lat, srid=4326),
            'is_demo': True,
            'metadata': {'geoloc_precision': 'synthetic_demo', 'synthetic_demo': meta_demo},
        }
        annonce = Annonce.objects.filter(source=SOURCE, source_id=profil['source_id']).select_related('parcelle').first()
        cree = annonce is None
        photos_precedentes = None if cree else (annonce.parcelle.metadata or {}).get('synthetic_demo', {}).get('photos')
        if cree:
            parcelle = Parcelle.objects.create(**champs_parcelle)
            annonce = Annonce(parcelle=parcelle, source=SOURCE, source_id=profil['source_id'], slug=profil['slug'])
        else:
            parcelle = annonce.parcelle
            if not parcelle.is_demo:
                raise CommandError(f"Parcelle {parcelle.id} non marquée is_demo : arrêt, rien n'est modifié.")
            for k, v in champs_parcelle.items():
                setattr(parcelle, k, v)
            parcelle.save()
        annonce.proprietaire = vendeur
        annonce.titre = profil['titre']
        annonce.description = profil['description']
        annonce.prix_mad = Decimal(str(profil['prix_mad']))
        annonce.statut = Annonce.StatutAnnonce.EN_LIGNE
        annonce.loc_confidentielle = False
        annonce.date_publication = annonce.date_publication or timezone.now()
        annonce.epingle_rang = rang if fin else None
        annonce.epingle_jusqu_a = fin
        annonce.save()
        self._photos(annonce, profil, photos_precedentes)
        return annonce, cree

    def _photos(self, annonce, profil, precedentes):
        """Photos d'illustration (libres de droits, cf. demo/photos/CREDITS.md).

        Remplace les photos de l'annonce de démonstration si la liste du profil
        a changé ; à défaut de liste, images générées.
        """
        fichiers = profil.get('photos') or []
        if annonce.photos.exists() and precedentes == fichiers:
            return
        for photo in annonce.photos.all():  # annonce synthetic_demo uniquement
            photo.image.delete(save=False)
            photo.delete()
        if fichiers:
            for ordre, nom in enumerate(fichiers):
                contenu = (DOSSIER_PHOTOS / nom).read_bytes()
                Photo(annonce=annonce, ordre=ordre).image.save(
                    f"demo_{profil['source_id']}_{nom}", ContentFile(contenu), save=True)
        else:
            for ordre in range(2):
                Photo(annonce=annonce, ordre=ordre).image.save(
                    f"demo_{profil['source_id']}_{ordre}.jpg",
                    ContentFile(_photo(profil['titre'], tuple(profil['couleur_photo']), ordre)), save=True)

    def _scores_et_rapport(self, annonce, profil):
        parcelle = annonce.parcelle
        obs_v2 = observations_v2(profil)
        signature = empreinte({'v1': profil['v1'], 'v2': obs_v2, 'complements': profil.get('complements')})
        existant = RapportAgriScore.objects.filter(annonce=annonce).first()
        if existant and existant.empreinte_observations == signature and existant.version_rapport == VERSION_RAPPORT:
            return existant, False

        passeport = passeport_demo(parcelle)
        evaluations = evaluer_toutes_cultures(parcelle=parcelle, observations=obs_v2, collecte_automatique=False)
        evals = [{'id': str(e.id), 'culture': e.culture, 'resultat': e.resultat} for e in evaluations]
        provenance = {
            'fichier_profils': FICHIER_PROFILS.name,
            'version_profils_demo': self.donnees['version'],
            'empreinte_fichier_profils': self.empreinte_fichier,
            'pipeline_v1': PIPELINE_VERSION,
            'poids_v1': ConfigurationAgriScore.poids_nominaux(),
            'moteur_v2': MOTEUR_VERSION,
            'profils_cultures': PROFIL_VERSION,
            'referentiels_cultures': {e.culture: e.referentiel_empreinte for e in evaluations},
            'lot_evaluations': str(evaluations[0].lot),
            'collecte_externe': False,
            'version_rapport': VERSION_RAPPORT,
        }
        region = parcelle.commune_geom.province.region.nom if parcelle.commune_geom_id else None
        commune = parcelle.commune_geom.nom_affichage if parcelle.commune_geom_id else None
        contenu = generer_rapport(
            annonce={'titre': annonce.titre, 'region': region, 'commune': commune},
            profil=profil, passeport=passeport, evaluations=evals,
            noms_cultures={code: p.nom for code, p in PROFILS.items()},
            provenance=provenance,
        )
        observations = {'v1': profil['v1'], 'v2': evals[0]['resultat']['donnees_utilisees'],
                        'complements': profil.get('complements') or {}}
        rapport, _ = RapportAgriScore.objects.update_or_create(
            annonce=annonce,
            defaults={
                'genere_le': timezone.now(),
                'version_rapport': VERSION_RAPPORT,
                'lot_evaluations': evaluations[0].lot,
                'observations': observations,
                'empreinte_observations': signature,
                'provenance': provenance,
                'contenu': contenu,
                'empreinte_contenu': empreinte(contenu),
            },
        )
        return rapport, True
