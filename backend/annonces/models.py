# pyrefly: ignore [missing-import]
import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.gis.db import models as gis_models
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from .managers import AnnonceManager
from .transitions import transition_autorisee


# ──────────────────────────────────────────────
# PARCELLE — Le terrain physique
# ──────────────────────────────────────────────

class Parcelle(models.Model):
    """Parcelle de terrain agricole."""

    class StatutFoncier(models.TextChoices):
        MELKIA = 'melkia', 'Melkia'
        SOULALIYA = 'soulaliya', 'Soulaliya'
        GUICH = 'guich', 'Guich'
        HABOUS = 'habous', 'Habous'
        IMMATRICULE = 'immatricule', 'Immatriculé'

    class AccesEau(models.TextChoices):
        IRRIGUEE = 'irriguee', 'Irriguée'
        BOUR = 'bour', 'Bour'
        MIXTE = 'mixte', 'Mixte'

    class Topographie(models.TextChoices):
        PLAT = 'plat', 'Plat'
        PENTU = 'pentu', 'Pentu'
        VALLONNE = 'vallonne', 'Vallonné'

    class AccesRoutier(models.TextChoices):
        GOUDRON = 'goudron', 'Goudron'
        PISTE = 'piste', 'Piste'
        DIFFICILE = 'difficile', 'Difficile'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Nullable depuis F03 (dépôt d'annonce) : un brouillon peut exister avant
    # que l'étape "Localisation" du formulaire ne soit renseignée. Le reste
    # des champs (qualité du terrain) reste requis dès la création — seule la
    # localisation est différée. cf. Annonce.can_publish() / is_geolocated()
    # ci-dessous pour la garde-fou avant passage en_ligne (contrat §6.1).
    commune = models.ForeignKey(
        'geo.Commune', on_delete=models.CASCADE, related_name='parcelles',
        null=True, blank=True,
    )
    # Référentiel géométrique officiel (2026-08-06, cf. docs/plans) — vient
    # en plus de `commune` ci-dessus, jamais à sa place : `commune` reste
    # géré tel quel pour les Parcelle déjà créées avant ce champ (aucune
    # migration/correspondance de nom rétroactive, décision explicite — un
    # nom de commune n'est pas unique au niveau national, deux communes
    # homonymes peuvent exister dans des provinces différentes). Les
    # nouveaux dépôts renseignent `commune_geom` ; `is_geolocated()`
    # ci-dessous se base dessus, pas sur l'ancien `commune`.
    commune_geom = models.ForeignKey(
        'geo.CommuneGeom', on_delete=models.SET_NULL, related_name='parcelles',
        null=True, blank=True,
    )
    surface_ha = models.DecimalField(
        max_digits=8, decimal_places=2, help_text='Surface en hectares',
        # Garde-fou serveur : jamais négatif ni nul. Borne haute « anti-saisie
        # absurde » côté serializer (SURFACE_HA_MAX, annonces/serializers.py) ;
        # ici c'est l'invariant strict > 0, doublé d'une CheckConstraint (Meta).
        validators=[MinValueValidator(
            Decimal('0.01'), message='La superficie doit être strictement positive.',
        )],
    )
    # Nullable depuis l'import de données scrapées (2026-08-11, cf.
    # annonces/management/commands/import_scraped_data.py) — même logique
    # que commune/commune_geom/latitude/longitude ci-dessus : une source
    # externe (Avito, Mubawab) ne documente jamais ces qualités physiques du
    # terrain (statut foncier précis, accès eau, topographie, type de
    # route), contrairement au dépôt F03 qui les rend obligatoires à l'écran
    # "Infos générales". Laisser NULL plutôt que d'inventer une valeur
    # plausible — même principe que is_geolocated()/can_publish() pour la
    # géolocalisation : une donnée absente reste absente.
    statut_foncier = models.CharField(max_length=20, choices=StatutFoncier.choices, null=True, blank=True)
    acces_eau = models.CharField(max_length=20, choices=AccesEau.choices, null=True, blank=True)
    topographie = models.CharField(max_length=20, choices=Topographie.choices, null=True, blank=True)
    acces_routier = models.CharField(max_length=20, choices=AccesRoutier.choices, null=True, blank=True)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    geom = gis_models.PointField(srid=4326, null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    # Parcelle ENTIÈREMENT FICTIVE (démonstration, 2026-12-08, cf.
    # preparer_demo_agriscore) : coordonnées inventées, jamais transmises à
    # une collecte réelle (Passeport v1, AgriScore v2), jamais comptée dans
    # les statistiques. Les observations fictives vivent dans
    # metadata['synthetic_demo'].
    is_demo = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'parcelle'
        verbose_name = 'Parcelle'
        verbose_name_plural = 'Parcelles'
        constraints = [
            # Invariant : une parcelle a toujours une surface strictement
            # positive. Défense en profondeur sous la validation serializer —
            # tout autre chemin d'écriture (shell, import, script) est aussi
            # couvert.
            models.CheckConstraint(
                condition=models.Q(surface_ha__gt=0),
                name='parcelle_surface_ha_positive',
            ),
        ]

    def is_geolocated(self):
        """
        Vrai si commune (référentiel officiel) + coordonnées + géométrie
        sont renseignées (§6.1).

        Basé sur `commune_geom` (référentiel officiel géométrique), pas sur
        l'ancien `commune` (décision du 2026-08-06) — cf. commentaire sur
        `commune_geom` ci-dessus.
        """
        return (
            self.commune_geom_id is not None
            and self.latitude is not None
            and self.longitude is not None
            and self.geom is not None
        )

    def __str__(self):
        return f"Parcelle {self.id} — {self.surface_ha} ha"


# ──────────────────────────────────────────────
# DONNEES GEO — Contour géographique (§3.2)
# ──────────────────────────────────────────────

class DonneesGeo(models.Model):
    """Données géographiques étendues d'une parcelle (contour polygonal)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    parcelle = models.OneToOneField(
        Parcelle, on_delete=models.CASCADE, related_name='donnees_geo'
    )
    contour = gis_models.PolygonField(
        srid=4326, help_text='Contour géographique de la parcelle'
    )

    class Meta:
        db_table = 'donnees_geo'
        verbose_name = 'Données Géo'
        verbose_name_plural = 'Données Géo'

    def __str__(self):
        return f"DonneesGeo — {self.parcelle}"


# ──────────────────────────────────────────────
# ANNONCE — La mise en vente
# ──────────────────────────────────────────────

class Annonce(models.Model):
    """Annonce de vente d'une parcelle."""

    class StatutAnnonce(models.TextChoices):
        BROUILLON = 'brouillon', 'Brouillon'
        EN_ATTENTE = 'en_attente', 'En attente'
        EN_LIGNE = 'en_ligne', 'En ligne'
        ARCHIVEE = 'archivee', 'Archivée'
        VENDUE = 'vendue', 'Vendue'

    class Source(models.TextChoices):
        """
        Provenance d'une annonce (2026-08-11, cf. import_scraped_data).

        INTERNE = créée via le dépôt d'annonce F03 (un vrai propriétaire,
        authentifié, dépose sa propre parcelle) — c'est la valeur par défaut
        et la seule utilisée avant cette migration, aucune donnée existante
        n'est réinterprétée.
        AVITO/MUBAWAB = importée depuis un export JSON scrapé d'une
        plateforme tierce, jamais présentée comme une annonce déposée par un
        utilisateur AKAL authentifié (cf. commande d'import : propriétaire
        = compte bot dédié par source, jamais un vrai compte). Sert aussi de
        clé de bascule entre jeux de données (settings.AKAL_DATASET, cf.
        annonces/managers.py::dataset_actif()).
        """
        INTERNE = 'interne', 'Interne'
        AVITO = 'avito', 'Avito'
        MUBAWAB = 'mubawab', 'Mubawab'
        # Annonce de démonstration entièrement fictive (2026-12-08) : visible
        # seulement si settings.AKAL_DEMO_ACTIVE, exclue de toute statistique,
        # alerte, notification et messagerie.
        SYNTHETIC_DEMO = 'synthetic_demo', 'Démonstration (fictive)'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    parcelle = models.ForeignKey(
        Parcelle, on_delete=models.CASCADE, related_name='annonces'
    )
    proprietaire = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='annonces'
    )
    slug = models.SlugField(max_length=255, unique=True, blank=True)
    titre = models.CharField(max_length=120)
    description = models.TextField()
    prix_mad = models.DecimalField(
        max_digits=12, decimal_places=2, help_text='Prix en MAD',
        # Garde-fou serveur : jamais négatif ni nul. Borne haute et contrôle
        # prix/m² côté serializer (PRIX_MAD_MAX / PRIX_M2_*, annonces/
        # serializers.py) ; ici l'invariant strict > 0, doublé d'une
        # CheckConstraint (Meta).
        validators=[MinValueValidator(
            Decimal('0.01'), message='Le prix doit être strictement positif.',
        )],
    )
    statut = models.CharField(
        max_length=20, choices=StatutAnnonce.choices, default=StatutAnnonce.BROUILLON
    )
    # Rempli uniquement quand la modération automatique (cf. moderation.py)
    # a détourné une publication brouillon → en_ligne vers en_attente — les
    # raisons du signal, pour que le groupe Modérateurs (AnnonceAdmin) sache
    # QUOI regarder sans deviner. Vide dans tous les autres cas (jamais
    # rempli à la main, jamais lu ailleurs que dans l'admin).
    motif_moderation = models.TextField(blank=True, default='')
    # Motif communiqué au PROPRIÉTAIRE quand un modérateur rejette ou suspend
    # l'annonce (dashboard /moderation, cf. annonces/moderation_actions.py) —
    # contrairement à motif_moderation (signal automatique, interne), ce
    # texte est affiché dans « Mes annonces » pour que le vendeur sache quoi
    # corriger. Vidé à la validation suivante.
    motif_rejet = models.TextField(blank=True, default='')
    loc_confidentielle = models.BooleanField(default=False)
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.INTERNE)
    # Identifiant de l'annonce chez la source externe (ex. id_annonce Avito) —
    # jamais rempli pour source=interne. Combiné à `source` ci-dessus : clé
    # d'idempotence de l'import (cf. contrainte unique en Meta), permet de
    # relancer la commande d'import sans jamais dupliquer une même annonce.
    source_id = models.CharField(max_length=64, null=True, blank=True)
    source_url = models.URLField(max_length=500, null=True, blank=True)
    date_publication = models.DateTimeField(blank=True, null=True)
    # Épinglage TEMPORAIRE en tête du catalogue (2026-12-08, annonces de
    # démonstration) : actif seulement tant que epingle_jusqu_a est dans le
    # futur ; rang croissant = plus haut. Ne change jamais l'ordre relatif des
    # autres annonces (cf. AnnonceListCreateAPIView.filter_queryset).
    epingle_rang = models.PositiveSmallIntegerField(null=True, blank=True)
    epingle_jusqu_a = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'annonce'
        verbose_name = 'Annonce'
        verbose_name_plural = 'Annonces'
        # Ordre par défaut réel (audit du 2026-07-30) : AnnonceListCreateAPIView
        # déclarait `ordering = ['-date_publication']`, mais filter_backends ne
        # contient que DjangoFilterBackend (pas rest_framework.filters.
        # OrderingFilter) — cet attribut de vue n'a donc jamais été appliqué.
        # Sans ?ordering= explicite, la pagination retombait sur l'ordre
        # naturel de PostgreSQL, non garanti stable (UnorderedObjectListWarning).
        # `id` en second critère : deux annonces publiées à la même seconde
        # auraient sinon un ordre relatif non déterministe entre elles.
        ordering = ['-date_publication', 'id']
        # Index composite (audit final du 20/08, P5) — `en_ligne()` (statut=
        # 'en_ligne') et `dataset_actif()` (source__in=[...]) sont TOUJOURS
        # combinés dans le code applicatif (jamais l'un sans l'autre — cf.
        # AnnonceListCreateAPIView/AnnonceDetailAPIView/AnnonceStatsRegionAPIView,
        # annonces/api_views.py) et s'appliquent sur la quasi-totalité des
        # requêtes publiques (catalogue, fiche, stats région) ; l'ordre par
        # défaut ci-dessus (-date_publication) est lui aussi quasi-systématique.
        # Un seul index composite plutôt que deux index simples sur `statut`
        # et `source` séparément : Postgres peut utiliser le préfixe gauche
        # d'un index composite (statut seul) sans jamais avoir besoin d'un
        # index dédié à `source` seul, qui n'est jamais filtré indépendamment
        # de `statut` dans le code actuel — deux index simples auraient
        # dupliqué une partie de cette couverture pour rien. Sans effet
        # mesurable au volume actuel (~200 annonces, cf. audit), mais évite
        # un scan séquentiel sur l'endpoint le plus sollicité du site une
        # fois le catalogue plus grand.
        indexes = [
            models.Index(fields=['statut', 'source', '-date_publication'], name='annonce_statut_source_pub_idx'),
        ]
        constraints = [
            # Unique seulement quand source_id est renseigné (condition) :
            # les annonces internes (source_id=NULL) ne doivent jamais
            # collisionner entre elles — sémantique NULL standard Postgres
            # (deux NULL ne sont jamais égaux), mais explicite ici plutôt que
            # de compter dessus implicitement.
            models.UniqueConstraint(
                fields=['source', 'source_id'],
                condition=models.Q(source_id__isnull=False),
                name='annonce_unique_source_id',
            ),
            # Invariant : le prix est toujours strictement positif. Défense en
            # profondeur sous la validation serializer (cf. commentaire sur
            # prix_mad ci-dessus) — couvre aussi shell/import/script.
            models.CheckConstraint(
                condition=models.Q(prix_mad__gt=0),
                name='annonce_prix_mad_positif',
            ),
        ]
        # Permissions custom (2026-09-21) du groupe "Moderateur" (cf.
        # init_groupes) — granularité plus fine que change_annonce : valider
        # une annonce (en_attente -> en_ligne, admin.py::publier_selection/
        # rejeter_selection) et la suspendre (en_ligne -> archivee, à
        # l'initiative d'un modérateur plutôt que du propriétaire,
        # admin.py::suspendre_selection) sont des droits distincts, sans
        # donner change_annonce au sens large (qui autoriserait aussi
        # n'importe quel autre champ). Remplace le groupe "Modérateurs" —
        # périmé depuis la migration 0016_retirer_groupe_moderateurs.
        permissions = [
            ('valider_annonce', 'Peut valider ou refuser une annonce'),
            ('suspendre_annonce', 'Peut suspendre une annonce'),
        ]

    objects = AnnonceManager()

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.titre)
            self.slug = f"{base_slug}-{str(self.id)[:8]}"
        super().save(*args, **kwargs)

    @property
    def is_demo(self) -> bool:
        return self.source == self.Source.SYNTHETIC_DEMO

    def can_publish(self):
        """
        Prérequis de publication brouillon → en_ligne (contrat §6.1) :
        parcelle géolocalisée, au moins une photo, prix strictement positif.

        Retourne (bool, list[str]) — la liste contient les raisons de blocage
        si le premier élément est False, vide sinon. N'écrit rien en base :
        appelée aussi bien en lecture seule (front) qu'avant la transition
        réelle (serializer d'écriture).
        """
        raisons = []
        if not self.parcelle.is_geolocated():
            raisons.append("La localisation de la parcelle doit être renseignée avant publication.")
        if not self.photos.exists():
            raisons.append("Au moins une photo est requise avant publication.")
        if not self.prix_mad or self.prix_mad <= 0:
            raisons.append("Le prix doit être strictement positif avant publication.")
        return (len(raisons) == 0, raisons)

    def valider(self):
        """Décision d'un modérateur (admin.py::publier_selection, ou
        api_views.py::ModerationDecisionAPIView — dashboard /moderation du
        front) : brouillon/en_attente -> en_ligne. Mêmes garde-fous que la
        publication par le propriétaire (can_publish() + transitions.
        transition_autorisee(), jamais une affectation directe du statut) —
        factorisée ici pour que l'admin et l'API REST n'aient jamais deux
        implémentations de la même règle. Retourne (bool, list[str]) :
        raisons de refus si False, [] sinon — même convention que
        can_publish(), N'ÉCRIT RIEN si False."""
        peut_publier, raisons = self.can_publish()
        if not peut_publier or not transition_autorisee(self.statut, self.StatutAnnonce.EN_LIGNE):
            return False, raisons
        self.statut = self.StatutAnnonce.EN_LIGNE
        self.date_publication = timezone.now()
        # Approbation humaine : le signal automatique est levé (sinon une
        # réactivation ultérieure la redétournerait, cf. serializers.update).
        self.motif_moderation = ''
        self.motif_rejet = ''
        self.save(update_fields=['statut', 'date_publication', 'motif_moderation', 'motif_rejet'])
        return True, []

    def rejeter(self):
        """Décision d'un modérateur : en_attente -> brouillon (jamais un
        rejet automatique — la décision reste humaine, cf. docstring de
        annonces/moderation.py). Retourne False sans rien écrire si la
        transition n'est pas autorisée depuis le statut courant."""
        if not transition_autorisee(self.statut, self.StatutAnnonce.BROUILLON):
            return False
        self.statut = self.StatutAnnonce.BROUILLON
        self.save(update_fields=['statut'])
        return True

    def __str__(self):
        return self.titre


# ──────────────────────────────────────────────
# STATISTIQUE ANNONCE — Compteurs de vues (§3.4)
# ──────────────────────────────────────────────

class StatistiqueAnnonce(models.Model):
    """Statistiques journalières d'une annonce (vues par jour)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    annonce = models.ForeignKey(
        Annonce, on_delete=models.CASCADE, related_name='statistiques'
    )
    date = models.DateField()
    vues = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = 'statistique_annonce'
        verbose_name = 'Statistique Annonce'
        verbose_name_plural = 'Statistiques Annonces'
        unique_together = ('annonce', 'date')

    def __str__(self):
        return f"{self.annonce} — {self.date} — {self.vues} vues"


# Le modèle AgriScore legacy (score /100 stocké sur la parcelle) a été retiré
# le 2026-09-09 : il était dormant depuis le 2026-08-30 (sorti de l'API
# publique) et le pipeline actuel — app `agriscore/`, endpoint
# /api/parcelles/<id>/passeport/ — calcule le Passeport à la volée sans rien
# persister. Migration 0013_delete_agriscore.


# ──────────────────────────────────────────────
# PHOTO — Images de l'annonce (§3.6)
# ──────────────────────────────────────────────

class Photo(models.Model):
    """
    Photo associée à une annonce.

    La photo principale est celle avec ordre=0.
    L'ordre est unique par annonce et commence à 0.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    annonce = models.ForeignKey(
        Annonce, on_delete=models.CASCADE, related_name='photos'
    )
    image = models.ImageField(upload_to='photos/')
    ordre = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'photo'
        verbose_name = 'Photo'
        verbose_name_plural = 'Photos'
        ordering = ['ordre']
        unique_together = ('annonce', 'ordre')

    def __str__(self):
        return f"Photo {self.ordre} — {self.annonce}"


# ──────────────────────────────────────────────
# RECHERCHE SAUVEGARDÉE — Alertes (2026-08-19)
# ──────────────────────────────────────────────

class RechercheSauvegardee(models.Model):
    """
    Recherche enregistrée par un utilisateur (ex. « Terrain titré > 2 ha
    dans le Souss-Massa < 800 000 MAD ») — dès qu'une annonce EN LIGNE
    correspond, son propriétaire reçoit une alerte (in-app + email, cf.
    alertes.py — jamais SMS/WhatsApp, qui nécessiterait un fournisseur
    payant, hors périmètre pour l'instant, décision produit du 19/08).

    `criteres` stocke exactement le même dict de paramètres que le frontend
    envoie déjà à GET /api/annonces/ (region, province, commune,
    statut_foncier, acces_eau, prix_min, prix_max, surface_min,
    surface_max) — le matching (alertes.py) applique littéralement
    AnnonceAPIFilter dessus, jamais une réimplémentation séparée des
    règles de filtrage : les deux restent garantis identiques par
    construction plutôt que par discipline à maintenir deux logiques en
    parallèle.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='recherches_sauvegardees'
    )
    # Libellé facultatif choisi par l'utilisateur (ex. "Souss-Massa >2ha") —
    # à défaut, l'alerte utilise un texte générique (cf. alertes.py).
    nom = models.CharField(max_length=120, blank=True, default='')
    criteres = models.JSONField(default=dict, blank=True)
    actif = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'recherche_sauvegardee'
        verbose_name = 'Recherche sauvegardée'
        verbose_name_plural = 'Recherches sauvegardées'
        ordering = ['-created_at']

    def __str__(self):
        return self.nom or f"Recherche {str(self.id)[:8]} ({self.utilisateur})"


# ──────────────────────────────────────────────
# MODÉRATION — signalements et journal des décisions
# ──────────────────────────────────────────────

class Signalement(models.Model):
    """Signalement d'une annonce publiée par un utilisateur connecté (bouton
    « Signaler cette annonce » de la fiche). Les signalements ouverts font
    entrer l'annonce dans la file de modération (/moderation), à côté des
    annonces détournées en_attente par le signal automatique."""

    class Raison(models.TextChoices):
        ARNAQUE = 'arnaque', 'Arnaque ou fraude suspectée'
        HORS_SUJET = 'hors_sujet', "Ce n'est pas un terrain agricole"
        INFORMATIONS_FAUSSES = 'informations_fausses', 'Informations fausses ou trompeuses'
        DEJA_VENDUE = 'deja_vendue', 'Parcelle déjà vendue'
        DOUBLON = 'doublon', 'Annonce en double'
        CONTENU_INAPPROPRIE = 'contenu_inapproprie', 'Contenu inapproprié'
        AUTRE = 'autre', 'Autre'

    class Statut(models.TextChoices):
        OUVERT = 'ouvert', 'Ouvert'
        TRAITE = 'traite', 'Traité (annonce rejetée ou suspendue)'
        CLASSE = 'classe', 'Classé sans suite'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    annonce = models.ForeignKey(Annonce, on_delete=models.CASCADE, related_name='signalements')
    auteur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='signalements_emis',
    )
    raison = models.CharField(max_length=30, choices=Raison.choices)
    commentaire = models.TextField(blank=True, default='', max_length=1000)
    statut = models.CharField(max_length=10, choices=Statut.choices, default=Statut.OUVERT)
    created_at = models.DateTimeField(auto_now_add=True)
    traite_le = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'signalement'
        verbose_name = 'Signalement'
        verbose_name_plural = 'Signalements'
        ordering = ['-created_at']
        constraints = [
            # Un utilisateur ne compte qu'une fois par annonce tant que son
            # signalement est ouvert (anti-gonflement du compteur).
            models.UniqueConstraint(
                fields=['annonce', 'auteur'],
                condition=models.Q(statut='ouvert'),
                name='signalement_ouvert_unique_par_auteur',
            ),
        ]

    def __str__(self):
        return f"{self.get_raison_display()} — {self.annonce}"


class DecisionModeration(models.Model):
    """Journal des décisions humaines de modération (qui, quand, quoi,
    pourquoi). Jamais modifié après coup : une erreur se corrige par une
    nouvelle décision, l'historique reste complet."""

    class Action(models.TextChoices):
        VALIDATION = 'validation', 'Annonce validée'
        REJET = 'rejet', 'Annonce rejetée'
        SUSPENSION = 'suspension', 'Annonce suspendue'
        CLASSEMENT = 'classement', 'Signalements classés sans suite'
        SUSPENSION_COMPTE = 'suspension_compte', 'Compte suspendu'
        REACTIVATION_COMPTE = 'reactivation_compte', 'Compte réactivé'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    action = models.CharField(max_length=30, choices=Action.choices)
    moderateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='decisions_moderation',
    )
    annonce = models.ForeignKey(
        Annonce, on_delete=models.SET_NULL, null=True, blank=True, related_name='decisions_moderation',
    )
    utilisateur_cible = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='decisions_moderation_subies',
    )
    # Copie du titre : le journal reste lisible même si l'annonce est supprimée.
    titre_annonce = models.CharField(max_length=120, blank=True, default='')
    motif = models.CharField(max_length=40, blank=True, default='')
    commentaire = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'decision_moderation'
        verbose_name = 'Décision de modération'
        verbose_name_plural = 'Décisions de modération'
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_action_display()} — {self.titre_annonce or self.utilisateur_cible}"
