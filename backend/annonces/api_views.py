"""
Vues API REST (DRF) de l'app annonces.

Endpoints conformes au contrat frontend/backend (§4, contrat v1.2) :
    - GET  /api/annonces/         → Liste paginée avec filtres
    - POST /api/annonces/         → Création (dépôt F03) — statut forcé BROUILLON
    - GET  /api/annonces/mes-annonces/ → Liste de toutes les annonces du
      propriétaire connecté, tous statuts confondus (dashboard propriétaire,
      hors contrat F03 initial — ajout du 2026-07-29)
    - GET  /api/annonces/mes-annonces/statistiques/ → Favoris reçus,
      conversations reçues, messages non lus du propriétaire connecté
      (dashboard propriétaire — ajout du 2026-08-03). Le décompte par statut
      d'annonce n'est PAS dupliqué ici : déjà dérivable côté front depuis
      GET /mes-annonces/ ci-dessus.
    - GET  /api/annonces/<slug>/  → Détail complet d'une annonce (public, en_ligne)
    - GET/PATCH /api/annonces/<uuid:pk>/ → Lecture/édition par son propriétaire
      (F03) — jamais scopé à en_ligne(), contrairement au détail public
      ci-dessus : ceci reste vrai quel que soit le statut de l'annonce.
      Règle officialisée le 2026-07-29 (dashboard propriétaire, P1 #4) :
        - édition de CONTENU (titre, description, prix, parcelle, photos) →
          autorisée sur une annonce à n'importe quel statut, via ce PATCH ;
        - changement de STATUT → gouverné exclusivement par le graphe de
          transitions de annonces/transitions.py (P2 — 2026-07-30), consulté
          par AnnonceEcritureSerializer.validate_statut(). Toute nouvelle
          transition future s'ajoute dans ce module, jamais en contournant ce
          PATCH par un endpoint /publish/ ou /archive/ dédié — conforme à la
          charte de nommage §4.1 ("jamais de verbe dans l'URL").
    - DELETE /api/annonces/<uuid:annonce_id>/photos/<uuid:photo_id>/ →
      Suppression d'une photo de brouillon par son propriétaire. Ajout du
      2026-07-28, hors contrat initial (4 endpoints validés à l'Étape 0/1) :
      demandé explicitement lors de la recette utilisateur ("suppression/
      remplacement de photo"), restreint aux annonces BROUILLON — l'édition
      d'annonces déjà en_ligne reste hors périmètre F03.
"""

import hashlib
from datetime import timedelta
from urllib.parse import quote

from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Case, Count, F, IntegerField, Q, Sum, When
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django_filters import rest_framework as dj_filters
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.fields import ImageField as DRFImageField
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, UserRateThrottle
from rest_framework.views import APIView

# Import cross-app annonces -> messaging (sens inverse de l'existant
# messaging -> annonces) : aucun cycle, les FK de messaging.models vers
# annonces.Annonce sont déjà en référence string ('annonces.Annonce').
from messaging.models import Conversation, Favori, Message

# Import cross-app annonces -> geo (même sens que l'existant annonces ->
# geo dans import_scraped_data.py/AnnonceAPIFilter, jamais l'inverse) —
# uniquement pour AnnonceStatsRegionAPIView ci-dessous (liste des régions à
# compter), aucune dépendance de geo vers annonces en retour.
from geo.models import RegionOfficielle

from accounts.models import User

from . import moderation_actions
from .models import (
    Annonce, DecisionModeration, Parcelle, Photo, RechercheSauvegardee, Signalement, StatistiqueAnnonce,
)
from .serializers import (
    AnnonceListSerializer,
    AnnonceDetailSerializer,
    AnnonceEcritureSerializer,
    MesAnnoncesSerializer,
    MesStatistiquesSerializer,
    DecisionModerationSerializer,
    ModerationAnnonceSerializer,
    ModerationRevueSerializer,
    RechercheSauvegardeeSerializer,
    SignalementCreationSerializer,
    WhatsAppLienSerializer,
    _message_whatsapp,
    _numero_whatsapp,
    resume_vendeur,
)


# ──────────────────────────────────────────────
# FilterSet DRF pour l'endpoint liste
# ──────────────────────────────────────────────

class AnnonceAPIFilter(dj_filters.FilterSet):
    """
    FilterSet pour l'API REST /api/annonces/.

    Paramètres query string :
        ?q=                → Recherche texte sur le titre et la description
        ?region=           → Code slug de la région (ex: casablanca-settat)
        ?province=         → Id ProvinceGeom (référentiel officiel, cascade P0-04)
        ?commune=          → Id CommuneGeom (référentiel officiel, cascade P0-04)
        ?statut_foncier=   → Statut foncier exact
        ?acces_eau=        → Accès eau exact
        ?prix_min=         → Prix minimum (>=)
        ?prix_max=         → Prix maximum (<=)
        ?surface_min=      → Surface minimum en ha (>=)
        ?surface_max=      → Surface maximum en ha (<=)
        ?lat_min=/?lat_max=/?lng_min=/?lng_max= → Bbox carte ("Rechercher cette zone")
        ?ordering=         → Tri : date_publication, prix_mad, surface_ha (préfixe - pour desc)
    """

    q = dj_filters.CharFilter(
        method='filter_search',
        label='Recherche',
    )
    region = dj_filters.CharFilter(
        method='filter_region',
        label='Région (code slug)',
    )
    # Ajout P0-04 (cascade région/province/commune du catalogue) — même
    # remarque de périmètre que filter_region ci-dessous : ce référentiel
    # appartient normalement à Ibrahim, ajouté ici par nécessité (la
    # cascade frontend consomme déjà /api/geo/limites/provinces/ et
    # /communes/ via lib/geo-api.ts pour le dépôt d'annonce, il ne manquait
    # que le filtre côté recherche). À signaler pour relecture.
    #
    # Filtre uniquement sur `commune_geom` (référentiel officiel), jamais en
    # OR avec le `commune` legacy comme le fait filter_region pour `region` :
    # Province/Commune (legacy) et ProvinceGeom/CommuneGeom (officiel) sont
    # deux tables distinctes dont les id ne coïncident pas (même id = deux
    # lieux différents) — un OR sur `commune__province_id=value` matcherait
    # une province arbitraire du petit jeu de démo legacy à chaque fois que
    # son id coïncide avec celui, sans rapport, d'une ProvinceGeom. Le
    # référentiel legacy n'est de toute façon quasiment plus alimenté par de
    # nouvelles annonces (cf. commentaire Parcelle.commune_geom, geo/models.py).
    province = dj_filters.NumberFilter(
        field_name='parcelle__commune_geom__province_id',
        label='Province (id ProvinceGeom, référentiel officiel)',
    )
    commune = dj_filters.NumberFilter(
        field_name='parcelle__commune_geom_id',
        label='Commune (id CommuneGeom, référentiel officiel)',
    )
    statut_foncier = dj_filters.ChoiceFilter(
        field_name='parcelle__statut_foncier',
        choices=Parcelle.StatutFoncier.choices,
        label='Statut foncier',
    )
    acces_eau = dj_filters.ChoiceFilter(
        field_name='parcelle__acces_eau',
        choices=Parcelle.AccesEau.choices,
        label='Accès eau',
    )
    prix_min = dj_filters.NumberFilter(
        field_name='prix_mad',
        lookup_expr='gte',
        label='Prix minimum (MAD)',
    )
    prix_max = dj_filters.NumberFilter(
        field_name='prix_mad',
        lookup_expr='lte',
        label='Prix maximum (MAD)',
    )
    surface_min = dj_filters.NumberFilter(
        field_name='parcelle__surface_ha',
        lookup_expr='gte',
        label='Surface minimum (ha)',
    )
    surface_max = dj_filters.NumberFilter(
        field_name='parcelle__surface_ha',
        lookup_expr='lte',
        label='Surface maximum (ha)',
    )

    # ── Bbox carte ("Rechercher cette zone", 2026-08-17) — filtre sur les
    # latitude/longitude déjà exposées en FloatField (pas de lookup GIS sur
    # `geom` : mêmes gte/lte simples que prix_min/max ci-dessus, cohérent
    # avec le reste de ce FilterSet plutôt qu'une syntaxe à part pour cette
    # seule feature). Les 4 bornes sont indépendantes : un appelant peut n'en
    # passer qu'une partie, mais le frontend les envoie toujours ensemble
    # (cf. CarteLeaflet.tsx, moveend → bounds du MapContainer).
    lat_min = dj_filters.NumberFilter(field_name='parcelle__latitude', lookup_expr='gte', label='Latitude minimum')
    lat_max = dj_filters.NumberFilter(field_name='parcelle__latitude', lookup_expr='lte', label='Latitude maximum')
    lng_min = dj_filters.NumberFilter(field_name='parcelle__longitude', lookup_expr='gte', label='Longitude minimum')
    lng_max = dj_filters.NumberFilter(field_name='parcelle__longitude', lookup_expr='lte', label='Longitude maximum')

    # ── T4 : Ordering conforme au contrat §4.2 ──
    ordering = dj_filters.OrderingFilter(
        fields=(
            ('date_publication', 'date_publication'),
            ('prix_mad', 'prix_mad'),
            ('parcelle__surface_ha', 'surface_ha'),
        ),
    )

    class Meta:
        model = Annonce
        fields = []

    def filter_search(self, queryset, name, value):
        """Recherche texte insensible à la casse sur titre + description."""
        return queryset.search(value)

    def filter_region(self, queryset, name, value):
        """
        Filtre par slug de région, sur l'une ou l'autre chaîne géo
        (référentiel legacy `commune` ou officiel `commune_geom`,
        2026-08-06) — une annonce n'a jamais les deux à la fois, mais le
        catalogue mélange des annonces publiées avant et après l'introduction
        du référentiel officiel. Sans ce OR, le filtre région casserait pour
        toute nouvelle annonce utilisant commune_geom.
        """
        return queryset.filter(
            Q(parcelle__commune__province__region__code=value)
            | Q(parcelle__commune_geom__province__region__slug=value)
        )


# ──────────────────────────────────────────────
# Pagination custom
# ──────────────────────────────────────────────

from rest_framework.pagination import PageNumberPagination


class AnnoncePagination(PageNumberPagination):
    """Pagination conforme au contrat : page_size=12, max=50."""
    page_size = 12
    page_size_query_param = 'page_size'
    max_page_size = 50


# ──────────────────────────────────────────────
# Vues API
# ──────────────────────────────────────────────

# Quota d'annonces actives par propriétaire (audit go-live du 2026-08-10,
# complément du throttling 'annonce_create' ci-dessous — deux protections
# indépendantes : le throttle borne le débit de création, le quota borne le
# stock accumulé). Compte brouillon + en_attente + en_ligne uniquement,
# jamais archivee/vendue (décision produit du 2026-08-10) : une annonce
# vendue ou archivée n'est plus un risque d'abus actif, un vendeur qui a
# conclu des ventes ne doit pas être bloqué pour en déposer de nouvelles.
MAX_ANNONCES_ACTIVES = 20
STATUTS_ANNONCES_ACTIVES = (
    Annonce.StatutAnnonce.BROUILLON,
    Annonce.StatutAnnonce.EN_ATTENTE,
    Annonce.StatutAnnonce.EN_LIGNE,
)


class AnnonceListCreateAPIView(generics.ListCreateAPIView):
    """
    GET  /api/annonces/  → Liste paginée des annonces en ligne avec filtres et tri.
    POST /api/annonces/  → Dépôt d'une nouvelle annonce (F03), authentifié.

    GET — Pagination : PageNumberPagination (page_size=12, max=50)
    Réponse : { count, next, previous, results: [...] }

    Filtres query params :
        q, region, province, commune, statut_foncier, acces_eau,
        prix_min, prix_max, surface_min, surface_max,
        lat_min, lat_max, lng_min, lng_max

    Ordering (tri) — paramètre ?ordering= :
        date_publication, prix_mad, surface_ha
        (préfixer par - pour décroissant)

    POST — statut toujours forcé BROUILLON côté serveur (jamais choisi par le
    client, cf. AnnonceEcritureSerializer). Attribue le rôle VENDEUR à
    l'utilisateur s'il ne l'a pas déjà — décision du 2026-07-28 : déposer une
    annonce définit l'utilisateur comme vendeur, pas l'inverse.
    """

    pagination_class = AnnoncePagination
    filterset_class = AnnonceAPIFilter
    filter_backends = [
        dj_filters.DjangoFilterBackend,
    ]
    ordering = ['-date_publication']  # Tri par défaut (liste)
    # Lu uniquement par ScopedRateThrottle sur POST (cf. get_throttles) — sans
    # effet sur GET, qui reste sur le plancher global anon/user par défaut.
    throttle_scope = 'annonce_create'

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return AnnonceEcritureSerializer
        return AnnonceListSerializer

    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAuthenticated()]
        return [permissions.AllowAny()]

    def get_throttles(self):
        # Audit go-live du 2026-08-10 : un dépôt d'annonce illimité permet de
        # spammer le catalogue (brouillons jamais publiés, mais visibles du
        # propriétaire, stockés indéfiniment) — scope dédié en plus du
        # plancher générique 'user'. GET reste public, jamais concerné.
        if self.request.method == 'POST':
            return [UserRateThrottle(), ScopedRateThrottle()]
        return super().get_throttles()

    def filter_queryset(self, queryset):
        """Filtres et tri habituels, puis épinglage temporaire en tête.

        L'épinglage (annonces de démonstration, 2026-12-08) est appliqué APRÈS
        le tri demandé (``?ordering=`` compris) : les annonces épinglées et
        encore valides passent devant, par rang croissant ; toutes les autres
        gardent exactement leur ordre relatif (même clés de tri, ajoutées
        derrière la clé d'épinglage).
        """
        queryset = super().filter_queryset(queryset)
        if self.request.method != 'GET':
            return queryset
        ordre = list(queryset.query.order_by) or list(Annonce._meta.ordering)
        # Départage stable par `id` (comme Meta.ordering) : sans lui, deux
        # annonces à égalité sur ?ordering= (même surface, même prix)
        # n'avaient aucun ordre relatif garanti d'une requête à l'autre.
        if not any(str(c).lstrip('-') in ('id', 'pk') for c in ordre):
            ordre.append('id')
        return queryset.annotate(
            _rang_epingle=Case(
                When(epingle_jusqu_a__gt=timezone.now(), epingle_rang__isnull=False, then=F('epingle_rang')),
                default=None,
                output_field=IntegerField(),
            ),
        ).order_by(F('_rang_epingle').asc(nulls_last=True), *ordre)

    def get_queryset(self):
        if self.request.method == 'POST':
            return Annonce.objects.none()  # non utilisé en écriture, requis par le mixin
        return (
            Annonce.objects
            .en_ligne()
            .dataset_actif()
            .with_relations()
        )

    def perform_create(self, serializer):
        # Quota vérifié AVANT toute écriture (cf. MAX_ANNONCES_ACTIVES
        # ci-dessus) — jamais de création partielle suivie d'un rejet.
        annonces_actives = Annonce.objects.filter(
            proprietaire=self.request.user, statut__in=STATUTS_ANNONCES_ACTIVES,
        ).count()
        if annonces_actives >= MAX_ANNONCES_ACTIVES:
            raise serializers.ValidationError({
                'detail': (
                    f"Vous avez atteint la limite de {MAX_ANNONCES_ACTIVES} annonces actives ou en "
                    "brouillon. Depuis « Mes annonces », supprimez un brouillon ou archivez "
                    "une annonce en ligne avant d'en déposer une nouvelle."
                ),
            })

        annonce = serializer.save(proprietaire=self.request.user)
        if self.request.user.role != self.request.user.Role.VENDEUR:
            self.request.user.role = self.request.user.Role.VENDEUR
            self.request.user.save(update_fields=['role'])
        return annonce


def stats_annonces_par_region():
    """
    Nombre d'annonces publiques (en_ligne, dataset_actif()) par région
    officielle, sur l'ENSEMBLE du catalogue — jamais un échantillon paginé.

    Une entrée par région (y compris à 0, jamais un résultat manquant),
    ordonnées par code région. Même définition d'appartenance
    qu'AnnonceAPIFilter.filter_region (OR entre le référentiel legacy
    `commune` et l'officiel `commune_geom`, cf. ce filtre pour le pourquoi
    des deux chaînes) — appliquée ici région par région plutôt qu'à un seul
    `?region=` demandé par l'appelant.

    Extrait de AnnonceStatsRegionAPIView (2026-09-11) pour être réutilisé
    par akal.pilotage (tableau de bord de pilotage — répartition
    géographique), qui a besoin de l'objet RegionOfficielle complet (nom
    affichable), pas seulement du slug renvoyé par l'API publique
    ci-dessous — d'où `region` = l'objet, chaque appelant projette ce dont
    il a besoin.

    Returns:
        ``[{"region": RegionOfficielle, "count": int}, ...]``
    """
    # .reelles() : les annonces de démonstration fictives ne comptent jamais.
    queryset = Annonce.objects.en_ligne().dataset_actif().reelles()
    return [
        {
            'region': region,
            'count': queryset.filter(
                Q(parcelle__commune__province__region__code=region.slug)
                | Q(parcelle__commune_geom__province__region_id=region.pk)
            ).count(),
        }
        for region in RegionOfficielle.objects.all().order_by('code')
    ]


class AnnonceStatsRegionAPIView(APIView):
    """
    GET /api/annonces/stats/regions/

    Réponse : [{"region": "<slug RegionOfficielle>", "count": <int>}, ...] —
    ordonnées comme RegionOfficielleListAPIView (/api/geo/limites/regions/),
    pour un appariement direct côté front par index si besoin (le slug
    suffit de toute façon à apparier explicitement).

    Ajouté le 2026-08-18 : la section "Couverture nationale" de la Home
    (CouvertureSection.tsx) calculait jusque-là ses compteurs par région à
    partir du même échantillon de 50 annonces que la vue carte/vedettes — la
    somme des régions ne pouvait donc jamais correspondre au vrai total dès
    que le catalogue dépassait 50 annonces (constaté à 147, puis 203).
    """
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        resultats = [
            {'region': ligne['region'].slug, 'count': ligne['count']}
            for ligne in stats_annonces_par_region()
        ]
        return Response(resultats)


class AnnonceDetailAPIView(generics.RetrieveAPIView):
    """
    GET /api/annonces/<slug>/

    Détail complet d'une annonce (lookup par slug).
    """

    serializer_class = AnnonceDetailSerializer
    lookup_field = 'slug'

    def get_queryset(self):
        """Annonces en ligne avec toutes les relations."""
        return (
            Annonce.objects
            .en_ligne()
            .dataset_actif()
            .with_relations()
        )


class RapportAgriScoreDemoAPIView(generics.GenericAPIView):
    """
    GET /api/annonces/<slug>/rapport-agriscore/

    Rapport AgriScore (sections A–E) d'une annonce de DÉMONSTRATION. Public,
    en lecture seule. 404 pour toute annonce réelle (aucun rapport n'est
    produit pour elles), pour une démo invisible (AKAL_DEMO_ACTIVE=0) ou
    sans rapport généré (cf. preparer_demo_agriscore).
    """

    permission_classes = [permissions.AllowAny]

    def get(self, request, slug):
        from agriscore_v2.models import RapportAgriScore

        rapport = (
            RapportAgriScore.objects
            .filter(
                annonce__slug=slug,
                annonce__source=Annonce.Source.SYNTHETIC_DEMO,
                annonce__parcelle__is_demo=True,
                annonce__in=Annonce.objects.en_ligne().dataset_actif(),
            )
            .first()
        )
        if rapport is None:
            raise NotFound("Aucun rapport AgriScore pour cette annonce.")
        return Response({
            'annonce_slug': slug,
            'genere_le': rapport.genere_le.isoformat(),
            'version_rapport': rapport.version_rapport,
            'empreinte_contenu': rapport.empreinte_contenu,
            'empreinte_observations': rapport.empreinte_observations,
            **rapport.contenu,
        })


# Fenêtre de déduplication du comptage de vues : une fiche vue plusieurs fois
# par le même lecteur dans la journée ne compte qu'une fois. 24 h plutôt
# qu'« expire à minuit » : plus simple, et un TTL fixe évite qu'un pic à
# 23 h 59 ne compte deux fois à une minute d'intervalle.
_TTL_DEDUP_VUE = 60 * 60 * 24


def _empreinte_lecteur(request):
    """
    Identifiant de déduplication non réversible d'un lecteur pour une journée
    donnée : sha256(IP + User-Agent + date), tronqué. Jamais stocké tel quel
    (ni l'IP, ni l'UA) — seulement utilisé comme fragment de clé de cache.
    REMOTE_ADDR uniquement (pas X-Forwarded-For) : le beacon vient du
    navigateur, l'IP vue par Django est déjà celle du visiteur (ou de son
    proxy), et se fier à un en-tête client-modifiable rendrait la dédup
    contournable par un simple script.
    """
    ip = request.META.get('REMOTE_ADDR', '')
    ua = request.META.get('HTTP_USER_AGENT', '')[:200]
    jour = timezone.localdate().isoformat()
    brut = f"{ip}|{ua}|{jour}".encode()
    return hashlib.sha256(brut).hexdigest()[:16]


class EnregistrerVueAPIView(APIView):
    """
    POST /api/annonces/<uuid:pk>/vue/

    Enregistre une vue de fiche. Beacon envoyé par le front au montage de
    /parcelles/<slug> (FicheParcelle) — la fiche est en SSG, un comptage
    côté GET /api/annonces/<slug>/ ne verrait que les fetch de build, pas
    les vrais visiteurs.

    - `authentication_classes = []` : endpoint volontairement anonyme. La
      quasi-totalité des vues de fiche le sont ; et sans authenticator, aucun
      contrôle CSRF ne s'applique à ce POST (le beacon n'a pas accès au
      cookie csrftoken httpOnly). L'exclusion du propriétaire de son propre
      comptage se fait donc côté front (prop `estProprietaire` de la fiche),
      pas ici.
    - 404 si l'annonce n'est pas publique (en_ligne + dataset_actif) : on ne
      compte que ce qui est réellement visible au catalogue.
    - Déduplication 24 h par (annonce, empreinte lecteur) via le cache : un
      rafraîchissement de page ne regonfle pas le compteur. Cache HS
      (IGNORE_EXCEPTIONS, cf. docs/plans/2026-08-31-redis-fail-open.md) → la
      vue est comptée sans dédup, jamais un 500.
    - Incrémente la ligne StatistiqueAnnonce du jour (une par annonce et par
      date, cf. unique_together) via F() — pas de course read-modify-write.

    Réponse : 204 systématiquement (comptée ou dédupliquée) — le client n'a
    rien à en faire, et ça ne révèle pas si cette IP a déjà vu la fiche.
    """

    permission_classes = [permissions.AllowAny]
    authentication_classes = []
    throttle_scope = 'vue'
    throttle_classes = [ScopedRateThrottle]

    def post(self, request, pk):
        annonce = get_object_or_404(
            Annonce.objects.en_ligne().dataset_actif().only('id', 'source'),
            pk=pk,
        )
        if annonce.is_demo:
            # Annonce de démonstration fictive : jamais comptée dans les vues.
            return Response(status=status.HTTP_204_NO_CONTENT)

        cle_dedup = f"vue:{annonce.id}:{_empreinte_lecteur(request)}"
        deja_vu = False
        try:
            deja_vu = cache.get(cle_dedup) is not None
        except Exception:  # noqa: BLE001 — cache HS : on compte sans dédup
            pass

        if not deja_vu:
            aujourd_hui = timezone.localdate()
            stat, _cree = StatistiqueAnnonce.objects.get_or_create(
                annonce=annonce, date=aujourd_hui,
            )
            StatistiqueAnnonce.objects.filter(pk=stat.pk).update(vues=F('vues') + 1)
            try:
                cache.set(cle_dedup, True, _TTL_DEDUP_VUE)
            except Exception:  # noqa: BLE001
                pass

        return Response(status=status.HTTP_204_NO_CONTENT)


class MesAnnoncesListAPIView(generics.ListAPIView):
    """
    GET /api/annonces/mes-annonces/

    Liste de TOUTES les annonces du propriétaire connecté, quel que soit leur
    statut (brouillon, en_attente, en_ligne, archivee, vendue) — contrairement
    à AnnonceListCreateAPIView (GET), qui ne retourne que les annonces
    en_ligne. Alimente le dashboard propriétaire (« Mes annonces »).

    Pas de pagination : le volume attendu par vendeur reste faible pour le MVP.

    Chaque annonce porte `nb_vues` (total cumulé des vues de fiche) via une
    annotation — cf. MesAnnoncesSerializer. Coalesce(..., 0) : une annonce
    sans aucune ligne StatistiqueAnnonce (jamais consultée, ou brouillon)
    renvoie 0, pas null.
    """

    serializer_class = MesAnnoncesSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return (
            Annonce.objects
            .filter(proprietaire=self.request.user)
            .with_relations()
            .annotate(nb_vues=Coalesce(Sum('statistiques__vues'), 0))
        )


class PeutModererAnnonces(permissions.BasePermission):
    """
    Réservé au groupe "Moderateur" (permission custom `valider_annonce`,
    cf. backend/annonces/models.py::Annonce.Meta.permissions et
    accounts/management/commands/init_groupes.py) — jamais `change_annonce`,
    qui autoriserait la modification de n'importe quel autre champ.

    Permission de VUE (pas d'objet) : le queryset des deux endpoints
    ci-dessous est déjà scopé à `en_attente`, donc has_object_permission
    n'ajouterait aucune garantie supplémentaire — même raisonnement que
    AnnonceAdmin.has_valider_annonce_permission (admin.py).
    """

    def has_permission(self, request, view):
        return request.user.has_perm('annonces.valider_annonce')


class PeutSuspendreComptes(permissions.BasePermission):
    """Suspension / réactivation de compte — permission distincte de la
    revue d'annonces (accounts.suspendre_utilisateur, groupe Moderateur)."""

    def has_permission(self, request, view):
        return request.user.has_perm('accounts.suspendre_utilisateur')


def _file_de_moderation():
    """Annonces à revoir : en attente (signal automatique, republication
    après décision) OU en ligne avec au moins un signalement ouvert."""
    return (
        Annonce.objects
        .annotate(nb_signalements=Count(
            'signalements', filter=Q(signalements__statut=Signalement.Statut.OUVERT), distinct=True,
        ))
        .filter(
            Q(statut=Annonce.StatutAnnonce.EN_ATTENTE)
            | Q(statut=Annonce.StatutAnnonce.EN_LIGNE, nb_signalements__gt=0)
        )
        .with_relations()
    )


class ModerationQueueListAPIView(generics.ListAPIView):
    """
    GET /api/annonces/moderation/

    File de modération (dashboard /moderation) : annonces en attente et
    annonces en ligne signalées par des utilisateurs, avec le nombre de
    signalements ouverts. Les plus signalées d'abord, puis les plus
    anciennes. Pas de pagination : volume attendu faible pour le MVP.
    """

    serializer_class = ModerationAnnonceSerializer
    permission_classes = [IsAuthenticated, PeutModererAnnonces]
    pagination_class = None

    def get_queryset(self):
        return _file_de_moderation().order_by('-nb_signalements', 'created_at')


class ModerationCompteurAPIView(APIView):
    """
    GET /api/annonces/moderation/compteur/ → {"a_revoir": <int>}

    Taille de la file de modération, pour le badge de la barre de navigation
    (comme les messages non lus) — même périmètre que
    ModerationQueueListAPIView, sans sérialiser les annonces.
    """

    permission_classes = [IsAuthenticated, PeutModererAnnonces]

    def get(self, request):
        return Response({'a_revoir': _file_de_moderation().count()})


# Ancien format du PATCH ({"statut": ...}) conservé pour compatibilité.
_DECISION_PAR_STATUT = {
    Annonce.StatutAnnonce.EN_LIGNE: 'valider',
    Annonce.StatutAnnonce.BROUILLON: 'rejeter',
}
# Statut requis pour chaque décision : une annonce dans un autre état n'est
# pas dans la file pour cette décision -> 404, pas 400.
_STATUT_REQUIS = {
    'valider': Annonce.StatutAnnonce.EN_ATTENTE,
    'rejeter': Annonce.StatutAnnonce.EN_ATTENTE,
    'suspendre': Annonce.StatutAnnonce.EN_LIGNE,
    'classer': Annonce.StatutAnnonce.EN_LIGNE,
}


class ModerationDecisionAPIView(APIView):
    """
    GET   /api/annonces/moderation/<uuid:pk>/ → fiche de revue complète
          (position exacte, photos, vendeur, signalements, historique).
    PATCH /api/annonces/moderation/<uuid:pk>/ → décision :
          {"decision": "valider" | "rejeter" | "suspendre" | "classer",
           "motif": "<code>", "commentaire": "..."}
          — motif obligatoire pour rejeter / suspendre (cf.
          annonces/moderation_actions.py::MOTIFS). L'ancien format
          {"statut": "en_ligne" | "brouillon"} reste accepté.
    Toute la logique vit dans annonces/moderation_actions.py (journal,
    notification du vendeur, clôture des signalements).
    """

    permission_classes = [IsAuthenticated, PeutModererAnnonces]
    serializer_class = ModerationRevueSerializer

    def get(self, request, pk):
        annonce = get_object_or_404(Annonce.objects.with_relations(), pk=pk)
        return Response(ModerationRevueSerializer(annonce, context={'request': request}).data)

    def patch(self, request, pk):
        decision = request.data.get('decision')
        motif = request.data.get('motif') or ''
        commentaire = request.data.get('commentaire') or ''
        if decision is None and 'statut' in request.data:
            decision = _DECISION_PAR_STATUT.get(request.data.get('statut'))
            if decision is None:
                raise serializers.ValidationError({
                    'statut': "Doit être 'en_ligne' (valider) ou 'brouillon' (rejeter).",
                })
            motif = motif or 'autre'
            commentaire = commentaire or "Rejet sans motif détaillé."
        if decision not in _STATUT_REQUIS:
            raise serializers.ValidationError({
                'decision': "Décision inconnue (valider, rejeter, suspendre ou classer).",
            })

        annonce = get_object_or_404(
            Annonce.objects.with_relations(), pk=pk, statut=_STATUT_REQUIS[decision],
        )
        try:
            if decision == 'valider':
                moderation_actions.valider(annonce, request.user, commentaire)
            elif decision == 'rejeter':
                moderation_actions.rejeter(annonce, request.user, motif, commentaire)
            elif decision == 'suspendre':
                if not request.user.has_perm('annonces.suspendre_annonce'):
                    raise PermissionDenied("Vous n'avez pas le droit de suspendre une annonce.")
                moderation_actions.suspendre(annonce, request.user, motif, commentaire)
            else:
                moderation_actions.classer_signalements(annonce, request.user, commentaire)
        except moderation_actions.DecisionImpossible as exc:
            raise serializers.ValidationError({'decision': [str(exc)]})

        annonce.refresh_from_db()
        return Response(ModerationRevueSerializer(annonce, context={'request': request}).data)


class ModerationJournalAPIView(generics.ListAPIView):
    """GET /api/annonces/moderation/journal/ — 100 dernières décisions."""

    serializer_class = DecisionModerationSerializer
    permission_classes = [IsAuthenticated, PeutModererAnnonces]
    pagination_class = None

    def get_queryset(self):
        return DecisionModeration.objects.select_related('moderateur').all()[:100]


class ModerationVendeurAPIView(APIView):
    """
    GET   /api/annonces/moderation/vendeurs/<uuid:pk>/ → résumé du vendeur,
          ses annonces et l'historique des décisions le concernant.
    PATCH /api/annonces/moderation/vendeurs/<uuid:pk>/ → {"actif": false,
          "motif": "<code>", "commentaire": "..."} suspend le compte (ses
          annonces disparaissent du catalogue, il ne peut plus se connecter),
          {"actif": true} le réactive. Permission accounts.suspendre_utilisateur.
    """

    permission_classes = [IsAuthenticated, PeutModererAnnonces]

    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsAuthenticated(), PeutSuspendreComptes()]
        return super().get_permissions()

    def _reponse(self, request, utilisateur):
        annonces = (
            Annonce.objects.filter(proprietaire=utilisateur)
            .with_relations().annotate(nb_signalements=Count(
                'signalements', filter=Q(signalements__statut=Signalement.Statut.OUVERT), distinct=True,
            ))
            .order_by('-created_at')
        )
        return Response({
            'vendeur': resume_vendeur(utilisateur),
            'annonces': ModerationAnnonceSerializer(annonces, many=True, context={'request': request}).data,
            'historique': DecisionModerationSerializer(
                DecisionModeration.objects.filter(utilisateur_cible=utilisateur).select_related('moderateur'),
                many=True,
            ).data,
        })

    def get(self, request, pk):
        utilisateur = get_object_or_404(User, pk=pk)
        return self._reponse(request, utilisateur)

    def patch(self, request, pk):
        utilisateur = get_object_or_404(User, pk=pk)
        actif = request.data.get('actif')
        if not isinstance(actif, bool):
            raise serializers.ValidationError({'actif': "Doit être true (réactiver) ou false (suspendre)."})
        try:
            if actif:
                moderation_actions.reactiver_compte(utilisateur, request.user, request.data.get('commentaire') or '')
            else:
                moderation_actions.suspendre_compte(
                    utilisateur, request.user,
                    request.data.get('motif') or '', request.data.get('commentaire') or '',
                )
        except moderation_actions.DecisionImpossible as exc:
            raise serializers.ValidationError({'actif': [str(exc)]})
        utilisateur.refresh_from_db()
        return self._reponse(request, utilisateur)


class SignalementCreateAPIView(APIView):
    """
    POST /api/annonces/<uuid:pk>/signalements/  {"raison": "...", "commentaire": "..."}

    Signaler une annonce publique (utilisateur connecté, jamais le
    propriétaire). Un seul signalement ouvert par utilisateur et par
    annonce : un second envoi répond 200 sans rien créer. Throttle dédié
    'signalement' contre le harcèlement d'une annonce. Au-delà du seuil de
    signalements, l'annonce est masquée en attendant la revue
    (moderation_actions.masquer_si_trop_signalee).
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [UserRateThrottle, ScopedRateThrottle]
    throttle_scope = 'signalement'

    def post(self, request, pk):
        annonce = get_object_or_404(Annonce.objects.en_ligne().dataset_actif(), pk=pk)
        if annonce.is_demo:
            raise PermissionDenied("Annonce de démonstration fictive : elle ne peut pas être signalée.")
        if annonce.proprietaire_id == request.user.id:
            raise PermissionDenied("Vous ne pouvez pas signaler votre propre annonce.")
        serializer = SignalementCreationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if annonce.signalements.filter(auteur=request.user, statut=Signalement.Statut.OUVERT).exists():
            return Response({'detail': "Vous avez déjà signalé cette annonce, merci."})
        serializer.save(annonce=annonce, auteur=request.user)
        moderation_actions.masquer_si_trop_signalee(annonce)
        return Response(
            {'detail': "Merci, votre signalement a été transmis à l'équipe de modération."},
            status=status.HTTP_201_CREATED,
        )


class MesStatistiquesAPIView(APIView):
    """
    GET /api/annonces/mes-annonces/statistiques/

    Statistiques du dashboard propriétaire — favoris reçus, conversations
    reçues, messages non lus. Volontairement PAS de décompte par statut
    d'annonce ici (brouillon/en_ligne/archivee/vendue) : cette donnée est
    déjà entièrement dérivable côté front depuis la réponse de
    GET /mes-annonces/ (liste déjà chargée par le dashboard, cf.
    compte/annonces/page.tsx::calculerKpis() côté front) — la dupliquer
    serait un aller-retour réseau pour rien.

    3 requêtes simples, toutes indexées sur une FK (annonce/proprietaire,
    conversation) — pas de N+1, pas de préchargement nécessaire :
        - favoris_recus : Favori posés par d'autres sur les annonces de
          l'utilisateur (sens inverse de GET /api/favoris/).
        - conversations_recues : Conversation où l'utilisateur est le
          propriétaire de l'annonce (exclut celles qu'il a lui-même
          initiées en tant qu'acheteur — contrairement à
          messaging.api_views._conversations_de(), qui mélange les deux rôles).
        - messages_non_lus : Message non lus dans ces conversations, jamais
          les messages de l'utilisateur lui-même (même filtre que
          ConversationListSerializer.get_messages_non_lus(), en agrégat).

    vues_totales / vues_30j : somme des vues de fiche sur toutes les annonces
    du propriétaire (StatistiqueAnnonce, alimenté par EnregistrerVueAPIView
    depuis le 2026-08-31). `vues_30j` = 30 derniers jours glissants. Une 4ᵉ
    requête agrégée, indexée sur la FK annonce — même profil que les 3 autres.
    Ces deux champs avaient été retirés le 2026-08-30 tant que rien
    n'alimentait le modèle ; rétablis avec la collecte réelle.
    """

    permission_classes = [IsAuthenticated]
    # Jamais instancié par le framework (get() ci-dessous construit et
    # remplit le serializer lui-même) — sert uniquement d'indice statique
    # pour drf-spectacular, qui ne sait pas deviner le corps de réponse
    # d'une APIView nue. Sans ça, l'endpoint apparaît dans Swagger sans
    # schéma de réponse documenté.
    serializer_class = MesStatistiquesSerializer

    def get(self, request):
        favoris_recus = Favori.objects.filter(
            annonce__proprietaire=request.user
        ).count()
        conversations_recues = Conversation.objects.filter(
            annonce__proprietaire=request.user
        ).count()
        messages_non_lus = Message.objects.filter(
            conversation__annonce__proprietaire=request.user,
            is_lu=False,
        ).exclude(auteur=request.user).count()

        stats_vues = StatistiqueAnnonce.objects.filter(
            annonce__proprietaire=request.user
        )
        vues_totales = stats_vues.aggregate(total=Sum('vues'))['total'] or 0
        depuis_30j = timezone.localdate() - timedelta(days=29)
        vues_30j = (
            stats_vues.filter(date__gte=depuis_30j).aggregate(total=Sum('vues'))['total'] or 0
        )

        serializer = MesStatistiquesSerializer({
            'favoris_recus': favoris_recus,
            'conversations_recues': conversations_recues,
            'messages_non_lus': messages_non_lus,
            'vues_totales': vues_totales,
            'vues_30j': vues_30j,
        })
        return Response(serializer.data)


# ──────────────────────────────────────────────
# RECHERCHE SAUVEGARDÉE — Alertes (2026-08-19)
# ──────────────────────────────────────────────

class RechercheSauvegardeeListCreateAPIView(generics.ListCreateAPIView):
    """
    GET  /api/annonces/recherches-sauvegardees/  → recherches de l'utilisateur connecté
    POST /api/annonces/recherches-sauvegardees/  → en créer une nouvelle

    `criteres` (payload POST) : mêmes clés que les query params envoyés à
    GET /api/annonces/ (region, province, commune, statut_foncier,
    acces_eau, prix_min, prix_max, surface_min, surface_max) — le frontend
    envoie directement l'état courant de ses filtres, cf.
    data/parcelles.ts::filtresVersParams(). Pas de pagination : le volume
    par utilisateur reste faible pour le MVP (même choix que
    MesAnnoncesListAPIView/Favori).
    """

    serializer_class = RechercheSauvegardeeSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return RechercheSauvegardee.objects.filter(utilisateur=self.request.user)

    def perform_create(self, serializer):
        serializer.save(utilisateur=self.request.user)


class RechercheSauvegardeeDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    GET/PATCH/DELETE /api/annonces/recherches-sauvegardees/<uuid:pk>/

    PATCH sert surtout à `{"actif": false}` (mettre en pause sans supprimer,
    ex. le temps de conclure un achat) — mais rien n'empêche de modifier
    `nom`/`criteres` aussi via le même endpoint générique.
    """

    serializer_class = RechercheSauvegardeeSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        # Scope à l'utilisateur connecté directement dans la queryset (pas
        # une vérification a posteriori) : une recherche d'un autre
        # utilisateur renvoie 404, jamais 403 — n'en révèle pas même
        # l'existence, même principe que EstProprietaire plus bas pour les
        # annonces.
        return RechercheSauvegardee.objects.filter(utilisateur=self.request.user)


# ──────────────────────────────────────────────
# Permission propriétaire (F03)
# ──────────────────────────────────────────────

class EstProprietaire(permissions.BasePermission):
    """
    Autorise uniquement le propriétaire de l'annonce à la lire/modifier.

    Utilisée par AnnonceUpdateAPIView, dont le queryset n'est jamais scopé à
    en_ligne() (contrairement à AnnonceDetailAPIView) : cette permission est
    donc la seule barrière empêchant un utilisateur d'accéder au brouillon
    d'un autre.
    """

    def has_object_permission(self, request, view, obj):
        return obj.proprietaire_id == request.user.id


# Validation serveur systématique même si le client compresse déjà les
# images (browser-image-compression) : on ne fait jamais confiance au
# client (contrat §4.7 — cf. mission F03).
MAX_PHOTO_OCTETS = 2 * 1024 * 1024  # 2 Mo
MAX_PHOTOS_PAR_ANNONCE = 10


class PhotoUploadRateThrottle(ScopedRateThrottle):
    """
    Scope 'photo_upload' (audit go-live du 2026-08-10) — une photo coûte du
    stockage S3/MinIO réel (jusqu'à 2 Mo × 10 par annonce) même déposée par
    un compte authentifié et légitime : c'est le vecteur d'abus le plus
    cher de toute l'API, pas seulement un problème de volume de requêtes.
    D'où un scope dédié, plus strict que le plancher générique 'user'.

    Ne s'applique QU'aux requêtes qui déposent effectivement des photos —
    AnnonceUpdateAPIView.patch() sert aussi les éditions de contenu pur
    (titre, prix, statut...) sur ce même endpoint, qui ne doivent jamais
    être comptées ici ni consommer ce quota (cf. allow_request ci-dessous,
    retour anticipé avant tout accès au cache de throttling).

    Le scope réel est lu sur `view.throttle_scope` par ScopedRateThrottle
    (jamais sur un attribut `scope` posé ici) — cf. AnnonceUpdateAPIView
    ci-dessous, qui doit donc déclarer `throttle_scope = 'photo_upload'`.
    """

    def allow_request(self, request, view):
        if not request.FILES.getlist('photos[]'):
            return True
        return super().allow_request(request, view)


class AnnonceUpdateAPIView(generics.RetrieveUpdateAPIView):
    """
    GET/PATCH /api/annonces/<uuid:pk>/

    Lecture/édition par son propriétaire (F03) — jamais scopé à en_ligne(),
    contrairement à AnnonceDetailAPIView (accès public par slug) : le
    propriétaire retrouve/édite ses annonces quel que soit leur statut.
    Enregistrée AVANT la route <slug:slug>/ dans api_urls.py : un UUID est
    syntaxiquement aussi un slug valide, Django résout dans l'ordre de
    déclaration.

    Édition de CONTENU vs. changement de STATUT (officialisé 2026-07-29,
    dashboard propriétaire P1 #4) — deux choses distinctes gérées par ce même
    PATCH mais gouvernées par des règles différentes : le contenu (titre,
    description, prix, parcelle, photos) est éditable sans restriction de
    statut ; le champ `statut` lui-même reste seul soumis au graphe de
    annonces/transitions.py, consulté par
    AnnonceEcritureSerializer.validate_statut().

    PATCH accepte deux natures de contenu, combinables dans une même requête
    multipart :
      - champs Annonce/Parcelle classiques (titre, prix_mad, parcelle.*,
        statut, ...) → délégués à AnnonceEcritureSerializer.update() ;
      - photos, sous la clé `photos[]` (multipart uniquement) → validées ici
        (taille ≤ 2 Mo, contenu image réel via PIL) puis créées dans la même
        transaction atomique que le reste du PATCH.

    Les photos sont créées AVANT l'appel à partial_update() : si la même
    requête PATCH publie l'annonce (statut=en_ligne) ET dépose la première
    photo, Annonce.can_publish() doit voir cette photo au moment de son
    contrôle — sinon la publication échouerait à tort sur une annonce qui,
    de fait, aura bien une photo une fois la requête terminée.
    """

    serializer_class = AnnonceEcritureSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    permission_classes = [IsAuthenticated, EstProprietaire]
    # PUT (remplacement complet) n'est pas dans le contrat F03 — seul PATCH
    # (édition partielle) est spécifié. On le retire explicitement plutôt
    # que de laisser RetrieveUpdateAPIView l'exposer par défaut. DELETE :
    # annonces jamais publiées uniquement (cf. delete() ci-dessous).
    http_method_names = ['get', 'patch', 'delete', 'head', 'options']
    # UserRateThrottle : plancher générique (toute édition, avec ou sans
    # photo). PhotoUploadRateThrottle : scope 'photo_upload' strict, mais
    # seulement si la requête contient réellement des photos (cf. sa propre
    # docstring) — GET ne déclenche jamais ni l'un ni l'autre de façon
    # gênante, IsAuthenticated exclut déjà l'anonyme. throttle_scope doit
    # être posé ICI (sur la vue) : ScopedRateThrottle.allow_request() lit
    # `view.throttle_scope`, jamais un attribut `scope` sur la classe de
    # throttle elle-même — piège vérifié en pratique (le throttle laissait
    # tout passer silencieusement sans cette ligne).
    throttle_classes = [UserRateThrottle, PhotoUploadRateThrottle]
    throttle_scope = 'photo_upload'

    def get_queryset(self):
        # PAS de select_related('parcelle__donnees_geo') : ParcelleEcritureSerializer
        # peut créer/remplacer ce DonneesGeo pendant l'update() de la même
        # requête (cf. _appliquer_contour) — un select_related le mettrait en
        # cache AVANT cette mutation, et to_representation() renverrait alors
        # l'ancien contour au lieu du nouveau. Requête supplémentaire
        # négligeable ici (vue mono-objet, pas une liste).
        return (
            Annonce.objects
            .filter(proprietaire=self.request.user)
            .select_related('parcelle')
            .prefetch_related('photos')
        )

    @staticmethod
    def _valider_photo(fichier):
        """Lève ValidationError si la photo dépasse 2 Mo ou n'est pas une image décodable."""
        if fichier.size > MAX_PHOTO_OCTETS:
            raise serializers.ValidationError({
                'photos': f"« {fichier.name} » dépasse la taille maximale de 2 Mo."
            })
        try:
            DRFImageField().run_validation(fichier)
        except (serializers.ValidationError, DjangoValidationError):
            # ImageField.to_internal_value() délègue à Django (forms.ImageField.clean())
            # sans passer par le run_validators() de DRF : l'exception réelle levée
            # sur un fichier non-image est django.core.exceptions.ValidationError,
            # pas rest_framework.exceptions.ValidationError — les deux sont donc
            # capturées ici plutôt que de laisser passer un 500 non voulu.
            raise serializers.ValidationError({
                'photos': f"« {fichier.name} » n'est pas une image valide."
            })

    def patch(self, request, *args, **kwargs):
        instance = self.get_object()
        fichiers = request.FILES.getlist('photos[]')

        if fichiers and instance.photos.count() + len(fichiers) > MAX_PHOTOS_PAR_ANNONCE:
            return Response(
                {'photos': f"Maximum {MAX_PHOTOS_PAR_ANNONCE} photos par annonce."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        for fichier in fichiers:
            try:
                self._valider_photo(fichier)
            except serializers.ValidationError as exc:
                return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            if fichiers:
                # bulk_create() n'appelle pas Photo.save() par instance — sans
                # incidence tant que Photo reste un modèle passif (pas de
                # signal, pas de save() custom, vérifié au 2026-07-28). Si
                # Photo.save() gagne un jour une logique (miniature, EXIF,
                # dédup...), repasser ici à des .save() unitaires dans la
                # transaction pour ne pas la contourner silencieusement.
                prochain_ordre = instance.photos.count()
                Photo.objects.bulk_create([
                    Photo(annonce=instance, image=fichier, ordre=prochain_ordre + i)
                    for i, fichier in enumerate(fichiers)
                ])
            return self.partial_update(request, *args, **kwargs)


    def delete(self, request, *args, **kwargs):
        """Supprime une annonce JAMAIS publiée (brouillon, en attente) — audit
        B1 : sans ce endpoint, un vendeur arrivé au quota de brouillons était
        bloqué définitivement (un brouillon ne peut pas être archivé). Une
        annonce déjà publiée garde son historique (vues, favoris,
        conversations) : on l'archive, on ne la supprime pas."""
        instance = self.get_object()
        if instance.statut not in STATUTS_SUPPRIMABLES:
            return Response(
                {'detail': "Seule une annonce non publiée (brouillon ou en attente) peut être "
                           "supprimée. Archivez plutôt une annonce déjà publiée."},
                status=status.HTTP_409_CONFLICT,
            )

        fichiers = [photo.image.name for photo in instance.photos.all() if photo.image]
        stockage = Photo._meta.get_field('image').storage
        with transaction.atomic():
            parcelle = instance.parcelle
            # La Parcelle n'a pas d'existence propre hors de son annonce de
            # dépôt : on la supprime avec (cascade : annonce, photos, contour).
            if parcelle.annonces.count() == 1:
                parcelle.delete()
            else:
                instance.delete()

            def _supprimer_fichiers():
                for nom in fichiers:
                    try:
                        stockage.delete(nom)
                    except Exception:  # noqa: BLE001 — un objet orphelin ne doit pas faire échouer la suppression
                        pass

            transaction.on_commit(_supprimer_fichiers)
        return Response(status=status.HTTP_204_NO_CONTENT)


STATUTS_SUPPRIMABLES = (
    Annonce.StatutAnnonce.BROUILLON,
    Annonce.StatutAnnonce.EN_ATTENTE,
)


class PhotoDeleteAPIView(generics.DestroyAPIView):
    """
    DELETE /api/annonces/<uuid:annonce_id>/photos/<uuid:photo_id>/

    Supprime une photo d'un brouillon appartenant à l'utilisateur connecté.
    Restreint aux annonces BROUILLON — supprimer une photo d'une annonce déjà
    en_ligne est hors périmètre F03 (édition de listing publié).

    Réordonne les photos restantes pour que `ordre` reste contigu à partir de
    0 : sans ça, supprimer la photo ordre=0 laisserait l'annonce sans photo
    principale identifiable alors que d'autres photos existent toujours
    (contrat §3.6 — ordre 0 = photo principale, source de vérité unique).
    """

    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = 'photo_id'

    def get_queryset(self):
        return Photo.objects.filter(
            annonce_id=self.kwargs['annonce_id'],
            annonce__proprietaire=self.request.user,
        )

    def perform_destroy(self, instance):
        if instance.annonce.statut != Annonce.StatutAnnonce.BROUILLON:
            raise PermissionDenied(
                "Impossible de supprimer une photo d'une annonce déjà en ligne."
            )
        with transaction.atomic():
            annonce_id = instance.annonce_id
            ordre_supprime = instance.ordre
            instance.delete()
            Photo.objects.filter(
                annonce_id=annonce_id, ordre__gt=ordre_supprime,
            ).update(ordre=F('ordre') - 1)


# ──────────────────────────────────────────────
# Lien WhatsApp — action authentifiée (hardening pré-soutenance, 2026-08-30)
# ──────────────────────────────────────────────

class WhatsAppLienAPIView(APIView):
    """
    GET /api/annonces/<uuid:pk>/whatsapp/

    Retourne { "whatsapp_lien": "https://wa.me/<num>?text=..." } ou
    { "whatsapp_lien": null } si le vendeur n'a pas de numéro exploitable.

    Le lien contient le numéro du vendeur en clair (dans l'URL wa.me, seul
    usage sanctionné du numéro — cf. _numero_whatsapp, serializers.py). Il
    n'est donc plus dans le DTO public anonyme (AnnonceDetailSerializer, qui
    n'expose plus qu'un booléen `whatsapp_disponible`) : le laisser sur la
    fiche publique permettait de collecter tous les numéros de vendeurs via
    GET /api/annonces/. Ici : authentification requise + scope de throttle
    dédié 'whatsapp', pour qu'obtenir un numéro reste un geste ponctuel et
    traçable, jamais un scraping de masse.

    404 (pas 403) si l'annonce n'est pas publiquement visible (brouillon,
    hors dataset actif) — même portée que la fiche publique AnnonceDetailAPIView.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [UserRateThrottle, ScopedRateThrottle]
    throttle_scope = 'whatsapp'
    # Indice de schéma pour drf-spectacular (jamais instancié) — même motif
    # que MesStatistiquesAPIView.
    serializer_class = WhatsAppLienSerializer

    def get(self, request, pk):
        annonce = get_object_or_404(
            Annonce.objects.en_ligne().dataset_actif().select_related('parcelle', 'proprietaire'),
            pk=pk,
        )
        if annonce.is_demo:
            # Vendeur fictif : aucun lien ne doit pouvoir joindre un vrai numéro.
            return Response({'whatsapp_lien': None})
        numero = _numero_whatsapp(getattr(annonce.proprietaire, 'telephone', None))
        if not numero:
            return Response({'whatsapp_lien': None})
        lien = f"https://wa.me/{numero}?text={quote(_message_whatsapp(annonce))}"
        return Response({'whatsapp_lien': lien})
