"""
Serializers DRF pour l'app annonces.

Conformes au contrat d'API frontend/backend (§4.4, contrat v1.2) :
    - AnnonceListSerializer  → liste allégée (catalogue)
    - AnnonceDetailSerializer → détail complet (fiche annonce)

Sous-serializers :
    - RegionNestedSerializer     → {code, nom}
    - LocalisationListSerializer → {latitude, longitude}
    - LocalisationDetailSerializer → {latitude, longitude, adresse_approximative}
    - ParcelleListSerializer     → sous-objet parcelle (liste)
    - ParcelleDetailSerializer   → sous-objet parcelle (détail)
    - ProprietaireSerializer     → {id} (UUID uniquement, RGPD loi 09-08)
"""

from decimal import Decimal

# pyrefly: ignore [missing-import]
from django.conf import settings
from django.contrib.gis.geos import Point, Polygon
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from . import transitions
from .models import (
    Annonce, DecisionModeration, DonneesGeo, Parcelle, Photo, RechercheSauvegardee, Signalement,
)
from .moderation import evaluer_signal_moderation
from .moderation_ia import evaluer_signal_ia

# Sentinelle distincte de `None` : `_appliquer_parcelle` doit pouvoir
# distinguer "le client n'a pas touché au champ `contour`" (ne rien changer)
# de "le client a explicitement envoyé `contour: []`" (repasser en mode
# Point, retirer le contour existant) — cf. décision du 2026-08-05.
_CONTOUR_INCHANGE = object()

# ──────────────────────────────────────────────
# Garde-fous de plausibilité (dépôt / édition d'annonce, F03)
# ──────────────────────────────────────────────
#
# Jamais un simple contrôle côté frontend : ces bornes sont imposées ici, au
# serializer d'écriture, seul chemin par lequel un utilisateur crée/modifie
# une annonce. `prix_mad > 0` et `surface_ha > 0` sont EN PLUS garantis au
# niveau base (CheckConstraint, cf. annonces/models.py) — invariant, pas
# seulement une règle applicative.
#
# Les bornes hautes et le ratio prix/m² sont des garde-fous « anti-absurde »
# (faute de frappe, zéro oublié) volontairement larges — ils laissent passer
# n'importe quelle vraie annonce agricole marocaine, même un très grand
# domaine premium, et ne coupent que ce qui n'a manifestement pas de sens.
PRIX_MAD_MAX = 300_000_000          # 300 M MAD — un domaine à ~30 M€, déjà exceptionnel
SURFACE_HA_MIN = Decimal('0.01')   # 100 m²
SURFACE_HA_MAX = Decimal('10000')  # 100 km² — au-delà, erreur de saisie certaine
PRIX_M2_MIN = Decimal('0.5')       # en deçà : prix incohérent avec la surface (trop bas)
PRIX_M2_MAX = Decimal('5000')      # au-delà : ce n'est plus du foncier agricole

# Emprise du Maroc (provinces du Sud incluses), en degrés WGS84 — une
# parcelle hors de ce rectangle est une erreur de saisie certaine (audit S5).
MAROC_LAT_MIN, MAROC_LAT_MAX = 20.5, 36.2
MAROC_LNG_MIN, MAROC_LNG_MAX = -17.5, -0.9
# Tolérance point ↔ commune (~2 km) : un clic près d'une limite communale,
# ou des limites officielles simplifiées, ne doivent pas bloquer un dépôt.
TOLERANCE_COMMUNE_DEG = 0.02


def _hors_maroc(latitude, longitude):
    return not (
        MAROC_LAT_MIN <= latitude <= MAROC_LAT_MAX
        and MAROC_LNG_MIN <= longitude <= MAROC_LNG_MAX
    )


# ──────────────────────────────────────────────
# Sous-serializers (nested objects)
# ──────────────────────────────────────────────

class PhotoSerializer(serializers.ModelSerializer):
    """Photo avec URL absolue (champ `url`, cf. contrat §4.4)."""

    url = serializers.SerializerMethodField()

    class Meta:
        model = Photo
        fields = ['id', 'url', 'ordre']

    def get_url(self, obj):
        """Retourne l'URL absolue de l'image."""
        request = self.context.get('request')
        if obj.image and request:
            return request.build_absolute_uri(obj.image.url)
        elif obj.image:
            return obj.image.url
        return None


# AgriScore — absent de l'API publique des annonces, volontairement.
#
# `score_courant` / `indice_confiance` / `version_ponderation` ont été retirés
# d'AnnonceListSerializer / AnnonceDetailSerializer le 2026-08-30 : les seules
# valeurs jamais produites étaient des random.uniform() de seed, pas un
# résultat calculé. Le modèle legacy annonces.AgriScore a ensuite été supprimé
# (2026-09-09, migration 0013). Le vrai potentiel agronomique vit désormais
# dans l'app `agriscore/` — GET /api/parcelles/<id>/passeport/, calculé à la
# volée depuis des sources ouvertes, jamais stocké sur l'annonce. Le composant
# front ScoreBar (catalogue) reste en place, masqué par AGRISCORE_ACTIF=false.


class RegionNestedSerializer(serializers.Serializer):
    """Région sous forme {code, nom} — conforme au contrat §4.4."""

    code = serializers.CharField(read_only=True)
    nom = serializers.CharField(read_only=True)


class LocalisationListSerializer(serializers.Serializer):
    """Localisation allégée pour la vue liste — latitude/longitude uniquement."""

    latitude = serializers.FloatField(read_only=True)
    longitude = serializers.FloatField(read_only=True)


class LocalisationDetailSerializer(serializers.Serializer):
    """Localisation complète pour la vue détail — avec adresse_approximative."""

    latitude = serializers.FloatField(read_only=True)
    longitude = serializers.FloatField(read_only=True)
    adresse_approximative = serializers.CharField(read_only=True, allow_null=True)


class ParcelleListSerializer(serializers.ModelSerializer):
    """
    Sous-objet parcelle pour la vue liste (§4.4).

    Champs : id, surface_ha, statut_foncier, acces_eau, topographie, region,
    localisation. `topographie` ajouté pour le comparateur, qui compare des
    parcelles ajoutées depuis le catalogue (audit U1).
    """

    region = serializers.SerializerMethodField()
    localisation = serializers.SerializerMethodField()

    class Meta:
        model = Parcelle
        fields = ['id', 'surface_ha', 'statut_foncier', 'acces_eau', 'topographie', 'region', 'localisation']

    def get_region(self, obj):
        """
        Retourne la région sous forme {code, nom} — priorité au référentiel
        géométrique officiel (`commune_geom`, 2026-08-06) si renseigné,
        repli sur l'ancien référentiel (`commune`) sinon, pour ne pas casser
        l'affichage des annonces déjà publiées avant son introduction. `code`
        reste toujours le slug (jamais le code HCP numérique interne) — le
        contrat public ne change pas selon la chaîne d'origine.
        """
        if obj.commune_geom_id:
            region = obj.commune_geom.province.region
            return RegionNestedSerializer({'code': region.slug, 'nom': region.nom}).data
        try:
            return RegionNestedSerializer(obj.commune.province.region).data
        except AttributeError:
            return None

    def get_localisation(self, obj):
        """Retourne la localisation allégée (latitude, longitude)."""
        return LocalisationListSerializer({
            'latitude': obj.latitude,
            'longitude': obj.longitude,
        }).data


class ParcelleDetailSerializer(serializers.ModelSerializer):
    """
    Sous-objet parcelle pour la vue détail.

    `region`/`province`/`commune` : SerializerMethodField (pas de `source=`
    direct) pour pouvoir arbitrer entre `commune_geom` (référentiel officiel)
    et `commune` (legacy) — cf. get_region() ci-dessous.
    """

    region = serializers.SerializerMethodField()
    province = serializers.SerializerMethodField()
    commune = serializers.SerializerMethodField()
    localisation = serializers.SerializerMethodField()

    class Meta:
        model = Parcelle
        fields = [
            'id', 'surface_ha', 'statut_foncier', 'acces_eau',
            'topographie', 'acces_routier',
            'metadata', 'region', 'province', 'commune', 'localisation',
        ]

    def get_region(self, obj):
        """Retourne la région sous forme {code, nom} — cf. ParcelleListSerializer.get_region()."""
        if obj.commune_geom_id:
            region = obj.commune_geom.province.region
            return RegionNestedSerializer({'code': region.slug, 'nom': region.nom}).data
        try:
            return RegionNestedSerializer(obj.commune.province.region).data
        except AttributeError:
            return None

    def get_province(self, obj):
        if obj.commune_geom_id:
            return obj.commune_geom.province.nom
        if obj.commune_id:
            return obj.commune.province.nom
        return None

    def get_commune(self, obj):
        if obj.commune_geom_id:
            return obj.commune_geom.nom_affichage
        if obj.commune_id:
            return obj.commune.nom
        return None

    def get_localisation(self, obj):
        """Retourne la localisation complète avec adresse_approximative."""
        nom_commune = self.get_commune(obj)
        adresse = f"{nom_commune}, Maroc" if nom_commune else None
        return LocalisationDetailSerializer({
            'latitude': obj.latitude,
            'longitude': obj.longitude,
            'adresse_approximative': adresse,
        }).data


# ──────────────────────────────────────────────
# Contact WhatsApp (MVP) — le LIEN wa.me n'est plus dans le DTO public.
#
# Hardening pré-soutenance (2026-08-30) : `whatsapp_lien` a été retiré
# d'AnnonceDetailSerializer. Le lien wa.me contient le numéro du vendeur en
# clair dans l'URL — le laisser sur la fiche publique anonyme permettait de
# collecter en masse tous les numéros de vendeurs via GET /api/annonces/.
# Le lien est désormais servi par une action authentifiée et throttlée :
# GET /api/annonces/<uuid>/whatsapp/ (WhatsAppLienAPIView, annonces/api_views.py),
# qui réutilise _numero_whatsapp() / _message_whatsapp() ci-dessous.
#
# Le DTO public ne porte plus qu'un booléen `whatsapp_disponible`
# (get_whatsapp_disponible sur AnnonceDetailSerializer) — « ce vendeur a un
# numéro exploitable », jamais le numéro ni un lien construit dessus. Même
# contrainte RGPD que ProprietaireSerializer.telephone_masque, inchangé.
# ──────────────────────────────────────────────

def _numero_whatsapp(telephone):
    """Normalise un numéro stocké vers le format exigé par wa.me : indicatif
    pays + numéro, chiffres seuls, sans '+' ni espaces. Mêmes deux formats
    déjà supposés partout ailleurs dans ce fichier (get_telephone_masque
    ci-dessous) — Maroc uniquement pour l'instant : '+212...' déjà
    international, ou '0...' national à préfixer. None si le numéro est
    absent ou ne correspond à aucun des deux (jamais un lien construit sur
    une donnée dont la forme n'est pas reconnue)."""
    if not telephone:
        return None
    tel = telephone.replace(" ", "")
    if tel.startswith("+212"):
        chiffres = tel[1:]
    elif tel.startswith("0"):
        chiffres = "212" + tel[1:]
    else:
        return None
    return chiffres if chiffres.isdigit() else None


def _message_whatsapp(annonce):
    """Message prérempli (référence, localisation, surface, prix) — chaque
    ligne omise si la donnée correspondante est indisponible plutôt
    qu'affichée vide/"None" (contrat MVP explicite : "si disponible")."""
    reference = f"AKAL-{str(annonce.id)[:8].upper()}"
    parcelle = annonce.parcelle
    # Réutilise get_commune()/get_province() de ParcelleDetailSerializer
    # (arbitrage commune_geom vs commune legacy déjà résolu là-bas) plutôt
    # que de dupliquer cette logique ici.
    parcelle_serializer = ParcelleDetailSerializer()
    commune = parcelle_serializer.get_commune(parcelle)
    province = parcelle_serializer.get_province(parcelle)
    localisation = ", ".join(p for p in (commune, province) if p) or None

    lignes = [
        "Bonjour,",
        "",
        "Je suis intéressé(e) par votre annonce sur AKAL.",
        "",
        f"Référence : {reference}",
    ]
    if localisation:
        lignes.append(f"Localisation : {localisation}")
    if parcelle.surface_ha:
        lignes.append(f"Surface : {parcelle.surface_ha} ha")
    if annonce.prix_mad:
        prix_affiche = f"{int(annonce.prix_mad):,}".replace(",", " ")
        lignes.append(f"Prix : {prix_affiche} MAD")
    lignes += [
        "",
        "Je souhaiterais avoir plus d'informations concernant cette parcelle.",
        "",
        "Merci.",
    ]
    return "\n".join(lignes)


class ProprietaireSerializer(serializers.Serializer):
    """
    Informations du propriétaire pour la vue détail.

    RGPD (loi 09-08) : expose l'UUID et le téléphone masqué (jamais en clair).
    """

    id = serializers.UUIDField(read_only=True)
    telephone_masque = serializers.SerializerMethodField()

    def get_telephone_masque(self, obj):
        if not getattr(obj, 'telephone', None):
            return None
            
        tel = obj.telephone.replace(" ", "")
        if tel.startswith("+212") and len(tel) >= 5:
            return f"+212 {tel[4]} ** ** ** **"
        elif tel.startswith("0") and len(tel) >= 2:
            return f"{tel[:2]} ** ** ** **"
        return "***"


# ──────────────────────────────────────────────
# Confidentialité de la localisation (loc_confidentielle)
# ──────────────────────────────────────────────
#
# Hardening pré-soutenance (2026-08-30) : `Annonce.loc_confidentielle` était
# stocké et exposé mais AUCUN code ne l'appliquait — ParcelleDetail/List
# Serializer renvoyaient toujours la latitude/longitude exactes, et la fiche
# affichait « Localisation approximative » par-dessus une position exacte
# (un simple curl donnait le vrai point).
#
# Politique retenue :
#   - loc_confidentielle = True  → l'API publique (visiteur anonyme ou tout
#     utilisateur qui n'est PAS le propriétaire) reçoit une position FLOUTÉE
#     de façon déterministe (décalage fixe + arrondi, rayon ~1 km) ; jamais
#     `geom` ni `contour` (déjà absents des serializers publics — inchangé).
#   - loc_confidentielle = False → coordonnées exactes (le vendeur a
#     explicitement choisi d'afficher l'emplacement).
#   - propriétaire connecté regardant SA propre annonce → toujours exact.
#
# Déterministe (graine = parcelle_id) : la même parcelle garde la même
# position approximative d'une requête à l'autre — impossible de moyenner
# plusieurs réponses pour retrouver le vrai point.
#
# Limite connue (documentée, non corrigée ici) : AnnonceAPIFilter filtre la
# bbox carte sur `parcelle__latitude`/`longitude` EXACTES en SQL — une
# recherche dichotomique par bbox resserrée reste théoriquement possible sur
# une annonce confidentielle. Correctif futur : colonnes lat/lng arrondies
# dédiées, ou exclusion des annonces confidentielles du filtre bbox précis.

import hashlib  # noqa: E402

# ~0.009° ≈ 1 km en latitude ; à la latitude du Maroc (~31°N) ~0.010° en
# longitude. On prend 0.008° comme rayon de décalage : le vrai point reste
# à moins de ~1,1 km du point flouté, jamais récupérable par arrondi inverse.
_RAYON_FLOU_DEG = 0.008


def _flouter_position(latitude, longitude, graine):
    """
    Décale (latitude, longitude) d'un vecteur déterministe dérivé de `graine`
    (parcelle_id) puis arrondit à 3 décimales (~100 m). Retourne le couple
    inchangé si l'une des deux valeurs est None (brouillon non localisé).
    """
    if latitude is None or longitude is None:
        return latitude, longitude
    digest = hashlib.sha256(str(graine).encode()).digest()
    # Deux fractions déterministes dans [-1, 1[
    dx = (int.from_bytes(digest[0:4], 'big') / 2 ** 32) * 2 - 1
    dy = (int.from_bytes(digest[4:8], 'big') / 2 ** 32) * 2 - 1
    return (
        round(latitude + dy * _RAYON_FLOU_DEG, 3),
        round(longitude + dx * _RAYON_FLOU_DEG, 3),
    )


def _est_le_proprietaire(annonce, request):
    """Vrai si `request` porte une session authentifiée qui est le propriétaire
    de `annonce` — seul cas où l'API publique renvoie la position exacte d'une
    annonce confidentielle."""
    user = getattr(request, 'user', None)
    return bool(user and user.is_authenticated and annonce.proprietaire_id == user.id)


def _appliquer_confidentialite_localisation(data, annonce, request):
    """
    Mute `data['parcelle']['localisation']` en place : si l'annonce est
    confidentielle et que le lecteur n'est pas son propriétaire, remplace
    latitude/longitude par leur version floutée déterministe. `data` est le
    dict déjà produit par le serializer (list ou détail).
    """
    if not annonce.loc_confidentielle or _est_le_proprietaire(annonce, request):
        return
    loc = (data.get('parcelle') or {}).get('localisation')
    if not loc or loc.get('latitude') is None:
        return
    lat, lng = _flouter_position(loc['latitude'], loc['longitude'], annonce.parcelle_id)
    loc['latitude'] = lat
    loc['longitude'] = lng


# ──────────────────────────────────────────────
# Serializers principaux
# ──────────────────────────────────────────────

def _marquer_demonstration(data, instance):
    """
    Signale au front une annonce de démonstration (``source='synthetic_demo'``) :
    badge « Démonstration », bandeau « Données fictives » et mention
    « Localisation fictive » sur la carte. Les coordonnées d'une annonce de
    démonstration sont inventées : elles ne désignent aucun terrain réel.
    ``epingle`` reflète un épinglage encore actif (rang posé et échéance future).
    """
    demo = instance.source == Annonce.Source.SYNTHETIC_DEMO
    data['demonstration'] = demo
    data['localisation_fictive'] = demo
    rang, fin = instance.epingle_rang, instance.epingle_jusqu_a
    data['epingle'] = bool(rang is not None and fin is not None and fin > timezone.now())
    if demo and 'whatsapp_disponible' in data:
        data['whatsapp_disponible'] = False
    return data


class AnnonceListSerializer(serializers.ModelSerializer):
    """
    Serializer liste allégée pour le catalogue (§4.4).

    Champs exposés (racine) :
        - Identité : id, slug, titre
        - Prix : prix_mad
        - Statut : statut
        - Média : photo_principale (URL de la photo ordre=0 ou null)
        - Date : created_at

    Sous-objet parcelle :
        - id, surface_ha, statut_foncier, acces_eau, region, localisation

    Jamais DonneesGeo dans la liste. Plus d'AgriScore (`score_courant` retiré
    le 2026-08-30, cf. bloc de commentaire en haut du fichier).
    """

    parcelle = ParcelleListSerializer(read_only=True)
    photo_principale = serializers.SerializerMethodField()

    class Meta:
        model = Annonce
        fields = [
            'id', 'slug', 'titre', 'prix_mad', 'statut', 'source',
            'photo_principale', 'created_at',
            'parcelle',
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Floute la localisation d'une annonce confidentielle pour tout
        # lecteur qui n'en est pas le propriétaire (cf. bloc « Confidentialité
        # de la localisation » plus haut). Le catalogue/carte affiche alors
        # un point approximatif stable, jamais la position exacte.
        _appliquer_confidentialite_localisation(data, instance, self.context.get('request'))
        return _marquer_demonstration(data, instance)

    def get_photo_principale(self, obj):
        """
        Retourne l'URL absolue de la photo avec ordre=0, ou null.

        Les photos sont déjà prefetch_related, on filtre en Python
        pour éviter une requête SQL supplémentaire.
        """
        request = self.context.get('request')
        photos = obj.photos.all()  # Utilise le prefetch_related
        for photo in photos:
            if photo.ordre == 0:
                if request and photo.image:
                    return request.build_absolute_uri(photo.image.url)
                elif photo.image:
                    return photo.image.url
        return None


class ModerationAnnonceSerializer(AnnonceListSerializer):
    """
    `AnnonceListSerializer` + `motif_moderation` — réservé au dashboard
    modérateur (GET /api/annonces/moderation/, cf. api_views.py), jamais au
    catalogue public ni au dashboard propriétaire. `motif_moderation` existe
    en base depuis le signal automatique (annonces/moderation.py) mais
    n'était jusqu'ici lisible que dans le Django admin (champ readonly,
    AnnonceAdmin) — c'est précisément ce que le modérateur doit voir pour
    décider, donc le seul champ ajouté ici.
    """

    # Annotation posée par ModerationQueueListAPIView (0 si absente).
    nb_signalements = serializers.IntegerField(read_only=True, default=0)

    class Meta(AnnonceListSerializer.Meta):
        fields = AnnonceListSerializer.Meta.fields + ['motif_moderation', 'nb_signalements']


class AnnonceDetailSerializer(serializers.ModelSerializer):
    """
    Serializer détail complet pour la fiche annonce.

    Inclut tout ce qui est dans la liste plus :
        - description complète
        - sous-objet parcelle (données physiques + géo + localisation complète)
        - photos triées par ordre
        - informations du propriétaire (UUID uniquement, RGPD)
        - whatsapp_disponible : booléen « ce vendeur a un numéro exploitable ».
          Le LIEN wa.me lui-même n'est plus ici (contenait le numéro en
          clair) — il s'obtient via GET /api/annonces/<uuid>/whatsapp/,
          authentifié + throttlé (WhatsAppLienAPIView).

    Plus d'AgriScore : `score_courant` retiré le 2026-08-30 (cf. bloc de
    commentaire en haut du fichier).

    `loc_confidentielle=True` : la localisation renvoyée est floutée pour tout
    lecteur non-propriétaire (cf. to_representation + bloc « Confidentialité »).
    """

    parcelle = ParcelleDetailSerializer(read_only=True)
    photos = PhotoSerializer(many=True, read_only=True)
    proprietaire = ProprietaireSerializer(read_only=True)
    photo_principale = serializers.SerializerMethodField()
    whatsapp_disponible = serializers.SerializerMethodField()

    class Meta:
        model = Annonce
        fields = [
            'id', 'slug', 'titre', 'description', 'prix_mad',
            'statut', 'loc_confidentielle', 'source', 'source_url',
            'date_publication', 'created_at', 'updated_at',
            'parcelle', 'photos', 'proprietaire',
            'photo_principale', 'whatsapp_disponible',
        ]
        # source_url : null pour source=interne, lien vers l'annonce d'origine
        # pour une source externe (attribution + le front y renvoie l'acheteur
        # plutôt que d'ouvrir une conversation AKAL sans destinataire).

    def get_whatsapp_disponible(self, obj):
        """True si le propriétaire a un numéro normalisable en lien wa.me —
        jamais le numéro, jamais le lien (cf. WhatsAppLienAPIView)."""
        return _numero_whatsapp(getattr(obj.proprietaire, 'telephone', None)) is not None

    def get_photo_principale(self, obj):
        """Retourne l'URL absolue de la photo avec ordre=0, ou null."""
        request = self.context.get('request')
        photos = obj.photos.all()
        for photo in photos:
            if photo.ordre == 0:
                if request and photo.image:
                    return request.build_absolute_uri(photo.image.url)
                elif photo.image:
                    return photo.image.url
        return None

    def to_representation(self, instance):
        data = super().to_representation(instance)
        _appliquer_confidentialite_localisation(data, instance, self.context.get('request'))
        _marquer_demonstration(data, instance)
        # Lien vers le rapport A–E : annonces de démonstration seulement.
        data['rapport_agriscore_disponible'] = (
            data['demonstration'] and getattr(instance, 'rapport_agriscore', None) is not None
        )
        return data


class MesAnnoncesSerializer(AnnonceListSerializer):
    """
    `AnnonceListSerializer` + `nb_vues` — réservé au dashboard propriétaire
    (GET /api/annonces/mes-annonces/), jamais au catalogue public.

    `nb_vues` : total cumulé des vues de la fiche (somme de StatistiqueAnnonce
    sur toutes les dates). Vient d'une annotation posée par la vue
    (MesAnnoncesListAPIView.get_queryset, Coalesce(Sum(...), 0)) — 0 pour une
    annonce jamais consultée ou encore en brouillon (le beacon de comptage ne
    se déclenche que sur une fiche publique, cf. EnregistrerVueAPIView).
    """

    nb_vues = serializers.IntegerField(read_only=True)

    class Meta(AnnonceListSerializer.Meta):
        # motif_rejet : motif d'un rejet / d'une suspension par la modération,
        # affiché au vendeur dans « Mes annonces » (vide sinon).
        fields = AnnonceListSerializer.Meta.fields + ['nb_vues', 'motif_rejet']


# ──────────────────────────────────────────────
# Écriture — dépôt d'annonce (F03)
# ──────────────────────────────────────────────
#
# Distincts des serializers de lecture ci-dessus (jamais réutilisés pour
# l'écriture : les DTO publics sont volontairement allégés/anonymisés,
# l'écriture a des besoins différents — cf. décisions du 2026-07-28).

class PointContourSerializer(serializers.Serializer):
    """
    Un sommet du contour polygonal, en {latitude, longitude} — jamais de
    GeoJSON brut côté client (même convention que latitude/longitude du
    point unique, cf. AnnonceEcritureSerializer._appliquer_parcelle).
    """

    latitude = serializers.FloatField()
    longitude = serializers.FloatField()


def _contour_en_points(parcelle):
    """
    Convertit DonneesGeo.contour (GEOS Polygon, anneau fermé) en liste de
    sommets {latitude, longitude} tels que saisis par l'utilisateur — sans
    le sommet de fermeture dupliqué (contrainte interne PostGIS/GEOS, pas
    une donnée métier). Retourne None si la parcelle n'a pas de contour.
    """
    donnees_geo = getattr(parcelle, 'donnees_geo', None)
    if donnees_geo is None or donnees_geo.contour is None:
        return None
    anneau = donnees_geo.contour.coords[0]  # [(lng, lat), ..., (lng0, lat0)]
    return [{'latitude': lat, 'longitude': lng} for lng, lat in anneau[:-1]]


class ParcelleEcritureSerializer(serializers.ModelSerializer):
    """
    Champs Parcelle modifiables via le dépôt d'annonce.

    `commune`/`latitude`/`longitude` restent optionnels ici : un brouillon
    peut exister sans localisation (étape 1 du formulaire précède l'étape
    2 "Localisation"). `geom` n'est jamais un champ d'entrée — reconstruit
    serveur depuis latitude/longitude dans AnnonceEcritureSerializer, pour
    ne jamais demander au client de manipuler du GeoJSON/WKT directement.

    `contour` (dessin de parcelle, 2026-08-05) : optionnel, liste de sommets
    {latitude, longitude} — même convention anti-GeoJSON. N'est pas un champ
    du modèle Parcelle (porté par DonneesGeo, OneToOne) : construit/validé
    par AnnonceEcritureSerializer._finaliser_contour(), jamais par le
    ModelSerializer standard. `to_representation` le recalcule depuis
    `donnees_geo.contour` pour que l'étape Localisation puisse se
    re-préremplir sur un brouillon déjà dessiné.

    `commune_geom` (référentiel géométrique officiel, 2026-08-06) : c'est ce
    champ, pas l'ancien `commune`, qui alimente désormais `is_geolocated()`/
    `can_publish()`. Les deux coexistent sur Parcelle — `commune` n'est
    jamais rétro-rempli ni retiré (cf. docs/plans/2026-08-06-communes-geo-design.md).
    `commune_geom` n'a aucune interaction avec `contour` : on peut dessiner
    un polygone dans n'importe quelle commune officielle choisie, les deux
    fonctionnalités sont indépendantes.
    """

    contour = PointContourSerializer(many=True, required=False, allow_null=True)

    class Meta:
        model = Parcelle
        fields = [
            'surface_ha', 'statut_foncier', 'acces_eau', 'topographie', 'acces_routier',
            'commune', 'commune_geom', 'latitude', 'longitude', 'contour',
        ]
        extra_kwargs = {
            'commune': {'required': False, 'allow_null': True},
            'commune_geom': {'required': False, 'allow_null': True},
            'latitude': {'required': False, 'allow_null': True},
            'longitude': {'required': False, 'allow_null': True},
        }

    def validate_surface_ha(self, valeur):
        """Surface strictement positive et physiquement plausible — garde-fou
        serveur (cf. bloc « Garde-fous de plausibilité »), jamais délégué au
        seul frontend."""
        if valeur is None:
            return valeur
        if valeur <= 0:
            raise serializers.ValidationError("La superficie doit être strictement positive.")
        if valeur < SURFACE_HA_MIN:
            raise serializers.ValidationError(
                f"La superficie renseignée ({valeur} ha) est trop faible pour une parcelle agricole."
            )
        if valeur > SURFACE_HA_MAX:
            raise serializers.ValidationError(
                f"La superficie renseignée ({valeur} ha) dépasse la limite admise "
                f"({SURFACE_HA_MAX} ha). Vérifiez la valeur (erreur de saisie ?)."
            )
        return valeur

    def validate(self, attrs):
        """Cohérence géographique (audit S5) : coordonnées au Maroc, et point
        situé dans la commune choisie. Appliqué au dépôt comme à l'édition —
        les valeurs absentes du payload sont relues sur la parcelle existante."""
        attrs = super().validate(attrs)

        latitude, longitude = attrs.get('latitude'), attrs.get('longitude')
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Latitude et longitude doivent être renseignées ensemble.")
        if latitude is not None and _hors_maroc(latitude, longitude):
            raise serializers.ValidationError(
                "La position indiquée est hors du Maroc. Replacez le repère sur votre parcelle."
            )
        for sommet in attrs.get('contour') or []:
            if _hors_maroc(sommet['latitude'], sommet['longitude']):
                raise serializers.ValidationError(
                    {'contour': ["Le contour dessiné sort du territoire marocain."]}
                )

        existante = getattr(getattr(self.parent, 'instance', None), 'parcelle', None)
        if 'commune_geom' in attrs or latitude is not None:
            commune = attrs['commune_geom'] if 'commune_geom' in attrs else getattr(existante, 'commune_geom', None)
            if latitude is None and existante is not None:
                latitude, longitude = existante.latitude, existante.longitude
            if commune is not None and commune.geom is not None and latitude is not None:
                point = Point(longitude, latitude, srid=4326)
                if commune.geom.distance(point) > TOLERANCE_COMMUNE_DEG:
                    raise serializers.ValidationError(
                        f"La position indiquée n'est pas dans la commune « {commune.nom_affichage} ». "
                        "Vérifiez la commune ou le repère sur la carte."
                    )
        return attrs

    def to_representation(self, instance):
        # `contour` n'est pas un attribut de Parcelle : le ModelSerializer
        # standard le saute silencieusement (SkipField, champ required=False
        # sans valeur résolvable) — on le recalcule nous-mêmes ici plutôt que
        # de laisser une valeur par défaut ambiguë.
        data = super().to_representation(instance)
        data['contour'] = _contour_en_points(instance)
        return data


def _raisons_signal_automatique(annonce):
    """Raisons du signal de modération automatique (liste vide = sain) :
    palier 1 (règles, moderation.py) + palier 2 (IA locale,
    moderation_ia.py). Le palier 2 est désactivé par défaut
    (MODERATION_IA_ACTIVE, cf. settings/base.py) — le modèle local (Ollama)
    n'est pas censé tourner sur une machine/configuration qui ne l'a pas
    explicitement activé."""
    raisons = []
    signal = evaluer_signal_moderation(annonce.titre, annonce.description)
    if signal.suspect:
        raisons += [f"Palier 1 : {r}" for r in signal.raisons]
    if settings.MODERATION_IA_ACTIVE:
        signal_ia = evaluer_signal_ia(annonce.titre, annonce.description, annonce.photos.all())
        if signal_ia.suspect:
            raisons += [f"Palier 2 (IA) : {r}" for r in signal_ia.raisons]
    return raisons


class AnnonceEcritureSerializer(serializers.ModelSerializer):
    """
    Création + édition partielle d'une annonce (dépôt F03).

    - Le statut n'est jamais choisi par le client à la création : forcé
      BROUILLON côté vue (AnnonceListCreateAPIView.perform_create).
    - En PATCH, les transitions de statut autorisées sont gouvernées par le
      graphe unique de annonces/transitions.py (P2 — 2026-07-30) — jamais
      vérifiées ici. Toute transition entrante vers en_ligne (quelle que
      soit son origine dans le graphe) reste en plus soumise à
      Annonce.can_publish() (contrat §6.1, géoloc/photo/prix), cf. update()
      ci-dessous.
    - `parcelle` est un sous-objet imbriqué (même forme que les serializers
      de lecture) ; latitude/longitude sont converties en géométrie
      PostGIS ici, jamais exposées en écriture brute côté Parcelle.
    - `photos` est exposé en lecture seule (jamais en écriture ici — l'ajout
      de photos passe par AnnonceUpdateAPIView.patch(), pas par ce champ) :
      le formulaire 3 étapes du front doit pouvoir réafficher les photos déjà
      déposées quand l'utilisateur revient sur un brouillon.
    """

    parcelle = ParcelleEcritureSerializer(required=False)
    photos = PhotoSerializer(many=True, read_only=True)

    class Meta:
        model = Annonce
        fields = [
            'id', 'slug', 'titre', 'description', 'prix_mad', 'statut',
            'loc_confidentielle', 'parcelle', 'photos',
        ]
        read_only_fields = ['id', 'slug']

    # Seule barrière sur le champ `statut` — volontairement séparée de
    # l'édition du reste du contenu (titre, prix, parcelle, photos), qui
    # n'est soumise à aucune restriction de statut ici (cf. docstring
    # AnnonceUpdateAPIView). Ne pas étendre cette méthode pour valider
    # autre chose que des transitions de statut — le graphe lui-même vit
    # dans annonces/transitions.py, pas ici.
    def validate_statut(self, value):
        if self.instance is None:
            return value  # ignoré à la création (forcé BROUILLON par la vue)
        if value == self.instance.statut:
            return value
        if (
            self.instance.statut == Annonce.StatutAnnonce.EN_ATTENTE
            and value == Annonce.StatutAnnonce.EN_LIGNE
        ):
            # Approbation réservée à la modération (audit S3).
            raise serializers.ValidationError(
                "Votre annonce est en cours de vérification par un modérateur : "
                "elle sera publiée dès son approbation."
            )
        if not transitions.transition_autorisee_proprietaire(self.instance.statut, value):
            raise serializers.ValidationError(
                f"Transition « {self.instance.statut} → {value} » non autorisée."
            )
        return value

    def validate_prix_mad(self, valeur):
        """Prix strictement positif et plausible — garde-fou serveur, jamais
        délégué au seul frontend (`prix_mad > 0` est aussi une CheckConstraint
        base, cf. annonces/models.py). La borne haute est volontairement large
        (cf. bloc « Garde-fous de plausibilité ») : elle ne coupe qu'une
        saisie manifestement erronée (zéro de trop)."""
        if valeur is None:
            return valeur
        if valeur <= 0:
            raise serializers.ValidationError("Le prix doit être strictement positif.")
        if valeur > PRIX_MAD_MAX:
            raise serializers.ValidationError(
                f"Le prix renseigné ({int(valeur):,} MAD) dépasse la limite admise. "
                "Vérifiez la valeur (erreur de saisie ?)."
            )
        return valeur

    def validate(self, attrs):
        """Contrôle croisé prix / surface : le prix rapporté au m² doit rester
        dans une fourchette plausible pour du foncier agricole. Appliqué dès
        qu'on peut résoudre les DEUX valeurs (payload ou instance existante) —
        y compris quand un PATCH ne touche qu'un seul des deux champs."""
        attrs = super().validate(attrs)

        prix = attrs.get('prix_mad')
        if prix is None and self.instance is not None:
            prix = self.instance.prix_mad

        surface = (attrs.get('parcelle') or {}).get('surface_ha')
        if surface is None and self.instance is not None:
            surface = self.instance.parcelle.surface_ha

        if prix and surface and surface > 0:
            prix_m2 = Decimal(prix) / (Decimal(surface) * 10000)
            if not (PRIX_M2_MIN <= prix_m2 <= PRIX_M2_MAX):
                raise serializers.ValidationError({
                    'prix_mad': (
                        f"Le prix rapporté à la surface ({prix_m2:.1f} MAD/m²) semble incohérent. "
                        "Vérifiez le prix et la superficie."
                    ),
                })
        return attrs

    @staticmethod
    def _appliquer_parcelle(parcelle, parcelle_data):
        """
        Applique les champs Parcelle, reconstruit `geom` si lat/lng fournis.

        Retourne le `contour` transmis par le client (liste de sommets
        validés par PointContourSerializer), ou la sentinelle
        `_CONTOUR_INCHANGE` si le champ était absent du payload — la pose
        effective du contour est différée à `_finaliser_contour()`, appelée
        après `parcelle.save()` (le lien OneToOne DonneesGeo → Parcelle exige
        une PK).
        """
        lat = parcelle_data.pop('latitude', None)
        lng = parcelle_data.pop('longitude', None)
        contour = parcelle_data.pop('contour', _CONTOUR_INCHANGE)
        for champ, valeur in parcelle_data.items():
            setattr(parcelle, champ, valeur)
        if lat is not None and lng is not None:
            parcelle.latitude = lat
            parcelle.longitude = lng
            parcelle.geom = Point(lng, lat, srid=4326)
        return contour

    @staticmethod
    def _finaliser_contour(parcelle, contour):
        """
        Pose/retire le contour polygonal (DonneesGeo) puis, si aucun point
        manuel n'est déjà posé sur la parcelle, dérive son repère
        (latitude/longitude/geom) du centroïde géométrique du contour — un
        point déjà renseigné (manuel ou issu d'un centroïde précédent) n'est
        jamais écrasé (décision du 2026-08-05, cf. EtapeLocalisation).

        `contour` :
            - `_CONTOUR_INCHANGE` (champ absent du payload) → ne touche à rien ;
            - `[]` (0 sommet, explicite) → repasse en mode Point, retire le
              contour existant s'il y en avait un ;
            - liste de ≥3 sommets distincts formant un polygone valide → pose
              le contour. Rejet strict (400) sinon — jamais de réparation
              automatique (make_valid/buffer(0)) d'un tracé manuel invalide :
              on redemande explicitement à l'utilisateur de redessiner.
        """
        if contour is _CONTOUR_INCHANGE:
            return
        if not contour:
            DonneesGeo.objects.filter(parcelle=parcelle).delete()
            return

        # Dédoublonne en conservant l'ordre — deux sommets consécutifs
        # identiques (double-clic accidentel) ne comptent que pour un seul
        # point réel du tracé.
        sommets = [(p['longitude'], p['latitude']) for p in contour]
        sommets_distincts = list(dict.fromkeys(sommets))
        if len(sommets_distincts) < 3:
            raise serializers.ValidationError({
                'parcelle': {'contour': ["Un polygone nécessite au moins 3 sommets distincts."]}
            })

        anneau = sommets_distincts + [sommets_distincts[0]]  # ferme l'anneau, exigé par GEOS
        polygon = Polygon(anneau, srid=4326)
        if not polygon.valid:
            raise serializers.ValidationError({
                'parcelle': {'contour': [
                    "Le contour dessiné est invalide (segments qui se croisent). Veuillez le redessiner."
                ]}
            })

        DonneesGeo.objects.update_or_create(parcelle=parcelle, defaults={'contour': polygon})

        if parcelle.latitude is None or parcelle.longitude is None:
            centroide = polygon.centroid
            parcelle.latitude = centroide.y
            parcelle.longitude = centroide.x
            parcelle.geom = Point(centroide.x, centroide.y, srid=4326)
            parcelle.save(update_fields=['latitude', 'longitude', 'geom'])

    def create(self, validated_data):
        parcelle_data = validated_data.pop('parcelle', {})
        validated_data.pop('statut', None)  # forcé BROUILLON par la vue, jamais par le client

        # Transaction explicite (absente avant l'ajout du contour) : un
        # contour invalide lève une ValidationError depuis
        # _finaliser_contour(), *après* parcelle.save() — sans elle, la
        # Parcelle resterait committée en base sans Annonce pour la
        # référencer.
        with transaction.atomic():
            parcelle = Parcelle()
            contour = self._appliquer_parcelle(parcelle, parcelle_data)
            parcelle.save()
            self._finaliser_contour(parcelle, contour)

            return Annonce.objects.create(
                parcelle=parcelle, statut=Annonce.StatutAnnonce.BROUILLON, **validated_data
            )

    def update(self, instance, validated_data):
        parcelle_data = validated_data.pop('parcelle', None)
        nouveau_statut = validated_data.get('statut')
        statut_avant = instance.statut  # capturé avant toute mutation ci-dessous
        texte_modifie = any(
            champ in validated_data and validated_data[champ] != getattr(instance, champ)
            for champ in ('titre', 'description')
        )

        with transaction.atomic():
            if parcelle_data:
                contour = self._appliquer_parcelle(instance.parcelle, parcelle_data)
                instance.parcelle.save()
                self._finaliser_contour(instance.parcelle, contour)

            for champ, valeur in validated_data.items():
                setattr(instance, champ, valeur)

            # Modération des MODIFICATIONS (audit S6) : une annonce déjà
            # passée par la modération (tout statut sauf brouillon) dont le
            # texte change est réévaluée. Le verdict est mémorisé dans
            # motif_moderation (vide = texte jugé sain) — sinon, modifier le
            # texte d'une annonce archivée puis la réactiver contournait la
            # modération. Une approbation admin vide ce champ (admin.py).
            # Les deux paliers, comme au premier dépôt : sans le palier 2, un
            # texte sain à la publication puis modifié contournait l'IA.
            if texte_modifie and statut_avant != Annonce.StatutAnnonce.BROUILLON:
                instance.motif_moderation = "; ".join(_raisons_signal_automatique(instance))

            publie_maintenant = (
                nouveau_statut == Annonce.StatutAnnonce.EN_LIGNE
                and statut_avant != Annonce.StatutAnnonce.EN_LIGNE
            )
            if publie_maintenant:
                # Vérifie can_publish() sur l'état déjà appliqué en mémoire
                # (parcelle + champs ci-dessus), avant tout .save() — la
                # transaction ne persiste rien si ça échoue.
                ok, raisons = instance.can_publish()
                if not ok:
                    raise serializers.ValidationError({'statut': raisons})

                # Modération automatique — palier 1 (cf. moderation.py) +
                # palier 2 optionnel (cf. moderation_ia.py) : jamais un rejet,
                # seulement un aiguillage vers `en_attente` (file de
                # /moderation, groupe Moderateur) au lieu de `en_ligne`.
                # Premier passage en ligne (brouillon → en_ligne) : les deux
                # signaux sont évalués. Réactivation (archivee/vendue →
                # en_ligne) : détournée seulement si un texte modifié depuis
                # a été jugé suspect (audit S6, palier 1).
                if instance.motif_rejet:
                    # Rejetée ou suspendue par un modérateur : la remise en
                    # ligne repasse TOUJOURS par un humain, même si le signal
                    # automatique juge le texte sain (sinon il suffirait de
                    # republier sans rien corriger). motif_rejet n'est vidé
                    # que par une validation (Annonce.valider()).
                    instance.statut = Annonce.StatutAnnonce.EN_ATTENTE
                    if not instance.motif_moderation:
                        instance.motif_moderation = (
                            f"Republication après décision de modération : {instance.motif_rejet}"
                        )
                elif statut_avant == Annonce.StatutAnnonce.BROUILLON:
                    raisons = _raisons_signal_automatique(instance)
                    if raisons:
                        instance.statut = Annonce.StatutAnnonce.EN_ATTENTE
                        instance.motif_moderation = "; ".join(raisons)
                    else:
                        instance.date_publication = timezone.now()
                elif instance.motif_moderation:
                    instance.statut = Annonce.StatutAnnonce.EN_ATTENTE
                else:
                    instance.date_publication = timezone.now()
            elif (
                statut_avant == Annonce.StatutAnnonce.EN_LIGNE
                and instance.statut == Annonce.StatutAnnonce.EN_LIGNE
                and texte_modifie
                and instance.motif_moderation
            ):
                # Annonce en ligne dont le nouveau texte est suspect : retirée
                # du catalogue jusqu'à revue humaine (audit S6).
                instance.statut = Annonce.StatutAnnonce.EN_ATTENTE

            instance.save()

        return instance


# ──────────────────────────────────────────────
# STATISTIQUES — Dashboard propriétaire
# ──────────────────────────────────────────────

class MesStatistiquesSerializer(serializers.Serializer):
    """
    Statistiques du propriétaire connecté, hors décompte par statut
    d'annonce (déjà dérivable côté front depuis GET /mes-annonces/, cf.
    MesStatistiquesAPIView dans api_views.py — pas de duplication ici).

    favoris_recus         → favoris posés par d'autres utilisateurs sur les
                             annonces du propriétaire (sens inverse de
                             GET /api/favoris/, qui liste SES propres favoris).
    conversations_recues  → fils ouverts par des acheteurs sur ses annonces
                             (exclut les conversations qu'il a lui-même
                             initiées en tant qu'acheteur ailleurs).
    messages_non_lus      → messages non lus reçus dans ces conversations,
                             jamais ses propres messages (même logique que
                             ConversationListSerializer.get_messages_non_lus()
                             dans messaging/serializers.py, mais en agrégat
                             global plutôt que par conversation).

    vues_totales / vues_30j → somme des vues de fiche sur TOUTES les annonces
    du propriétaire (StatistiqueAnnonce, alimenté par EnregistrerVueAPIView
    depuis le 2026-08-31 — un beacon anonyme au montage de la fiche publique,
    dédupliqué 24 h par annonce/lecteur/jour, propriétaire exclu de son
    propre comptage). `vues_30j` = 30 derniers jours glissants.

    Historique : ces deux champs avaient été RETIRÉS le 2026-08-30 (hardening
    pré-soutenance) tant que rien n'incrémentait StatistiqueAnnonce — un
    compteur toujours nul est trompeur. Rétablis avec la collecte réelle.
    """

    favoris_recus = serializers.IntegerField(read_only=True)
    conversations_recues = serializers.IntegerField(read_only=True)
    messages_non_lus = serializers.IntegerField(read_only=True)
    vues_totales = serializers.IntegerField(read_only=True)
    vues_30j = serializers.IntegerField(read_only=True)


class WhatsAppLienSerializer(serializers.Serializer):
    """Réponse de GET /api/annonces/<uuid>/whatsapp/ (WhatsAppLienAPIView).
    Jamais instancié par le framework — sert d'indice de schéma pour
    drf-spectacular, même motif que MesStatistiquesSerializer ci-dessus."""

    whatsapp_lien = serializers.CharField(read_only=True, allow_null=True)


# ──────────────────────────────────────────────
# RECHERCHE SAUVEGARDÉE — Alertes (2026-08-19)
# ──────────────────────────────────────────────

class RechercheSauvegardeeSerializer(serializers.ModelSerializer):
    """
    `utilisateur` est délibérément absent des champs — jamais fourni par le
    client, toujours déduit de request.user côté vue
    (RechercheSauvegardeeListCreateAPIView.perform_create), même principe
    que Favori/Conversation ailleurs dans le projet : un utilisateur ne
    peut créer une ressource que pour lui-même, pas au nom d'un autre id
    qu'il aurait pu glisser dans le payload.
    """

    class Meta:
        model = RechercheSauvegardee
        fields = ['id', 'nom', 'criteres', 'actif', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_criteres(self, valeur):
        # AnnonceAPIFilter(data=...) (cf. alertes.py) attend un mapping de
        # query params — un JSONField accepterait n'importe quelle valeur
        # JSON (liste, nombre...) sans cette garde explicite, et casserait
        # silencieusement le matching à la première annonce publiée plutôt
        # qu'à la création de la recherche.
        if not isinstance(valeur, dict):
            raise serializers.ValidationError("Les critères doivent être un objet (mêmes clés que les filtres du catalogue).")
        return valeur


# ──────────────────────────────────────────────
# MODÉRATION — fiche de revue, signalements, journal (dashboard /moderation)
# ──────────────────────────────────────────────

class SignalementCreationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Signalement
        fields = ['raison', 'commentaire']

    def validate(self, attrs):
        if attrs.get('raison') == Signalement.Raison.AUTRE and not (attrs.get('commentaire') or '').strip():
            raise serializers.ValidationError({'commentaire': ["Précisez la raison du signalement."]})
        return attrs


class SignalementSerializer(serializers.ModelSerializer):
    raison_libelle = serializers.CharField(source='get_raison_display', read_only=True)
    auteur = serializers.SerializerMethodField()

    class Meta:
        model = Signalement
        fields = ['id', 'raison', 'raison_libelle', 'commentaire', 'statut', 'created_at', 'auteur']

    def get_auteur(self, obj):
        return {'id': str(obj.auteur_id), 'prenom': obj.auteur.prenom, 'email': obj.auteur.email}


class DecisionModerationSerializer(serializers.ModelSerializer):
    action_libelle = serializers.CharField(source='get_action_display', read_only=True)
    moderateur = serializers.SerializerMethodField()
    annonce_id = serializers.UUIDField(read_only=True, allow_null=True)
    utilisateur_cible_id = serializers.UUIDField(read_only=True, allow_null=True)

    class Meta:
        model = DecisionModeration
        fields = [
            'id', 'action', 'action_libelle', 'moderateur', 'annonce_id', 'titre_annonce',
            'utilisateur_cible_id', 'motif', 'commentaire', 'created_at',
        ]

    def get_moderateur(self, obj):
        if obj.moderateur is None:
            return None
        return f"{obj.moderateur.prenom} {obj.moderateur.nom}".strip() or obj.moderateur.email


def resume_vendeur(utilisateur):
    """Ce qu'un modérateur doit savoir du vendeur pour décider — réservé au
    dashboard /moderation (jamais exposé au public : email et téléphone en
    clair)."""
    annonces = Annonce.objects.filter(proprietaire=utilisateur)
    return {
        'id': str(utilisateur.id),
        'prenom': utilisateur.prenom,
        'nom': utilisateur.nom,
        'email': utilisateur.email,
        'telephone': utilisateur.telephone,
        'telephone_verifie': utilisateur.telephone_verifie,
        'date_inscription': utilisateur.date_inscription,
        'is_active': utilisateur.is_active,
        'est_equipe': utilisateur.is_staff or utilisateur.is_superuser,
        'nb_annonces': annonces.count(),
        'nb_annonces_en_ligne': annonces.filter(statut=Annonce.StatutAnnonce.EN_LIGNE).count(),
        'nb_rejets': DecisionModeration.objects.filter(
            utilisateur_cible=utilisateur,
            action__in=[DecisionModeration.Action.REJET, DecisionModeration.Action.SUSPENSION],
        ).count(),
    }


class ModerationRevueSerializer(AnnonceDetailSerializer):
    """Fiche de revue complète : tout le détail public + position EXACTE
    (jamais floutée pour un modérateur), signaux, signalements, historique
    des décisions et résumé du vendeur."""

    vendeur = serializers.SerializerMethodField()
    signalements = serializers.SerializerMethodField()
    historique = serializers.SerializerMethodField()

    class Meta(AnnonceDetailSerializer.Meta):
        fields = AnnonceDetailSerializer.Meta.fields + [
            'motif_moderation', 'motif_rejet', 'vendeur', 'signalements', 'historique',
        ]

    def to_representation(self, instance):
        # Saute le floutage de AnnonceDetailSerializer.to_representation.
        return serializers.ModelSerializer.to_representation(self, instance)

    def get_vendeur(self, obj):
        return resume_vendeur(obj.proprietaire)

    def get_signalements(self, obj):
        return SignalementSerializer(
            obj.signalements.select_related('auteur').all(), many=True,
        ).data

    def get_historique(self, obj):
        return DecisionModerationSerializer(
            obj.decisions_moderation.select_related('moderateur').all(), many=True,
        ).data
