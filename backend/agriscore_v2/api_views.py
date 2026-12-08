"""
Endpoint EXPÉRIMENTAL AgriScore v2 — usage interne uniquement.

    GET  /api/agriscore-v2/referentiel/                   → cultures, seuils, statuts
    GET  /api/agriscore-v2/parcelles/?q=…                 → parcelles à évaluer
    POST /api/agriscore-v2/parcelles/<uuid>/evaluations/  → évaluer et enregistrer
         (``collecte_automatique: true`` : AKAL collecte d'abord les données
         disponibles, cf. agriscore_v2/collecte.py ; limité par le scope
         ``agriscore_v2_collecte``)
    GET  /api/agriscore-v2/parcelles/<uuid>/evaluations/  → parcelle + historique (résumés)
    GET  /api/agriscore-v2/evaluations/<uuid>/            → une évaluation complète
    POST /api/agriscore-v2/parcelles/<uuid>/suggestions/  → UNE collecte, toutes les
         cultures évaluées sur les mêmes données (un « lot »)
    GET  /api/agriscore-v2/parcelles/<uuid>/suggestions/?lot=<uuid>
         → les évaluations d'un lot (le plus récent si ``lot`` est omis)

Trois barrières, dans cet ordre :
  1. ``settings.AGRISCORE_V2_ACTIF`` (False par défaut) : sinon 404, comme si
     la route n'existait pas — rien n'est exposé publiquement par défaut ;
  2. authentification (401 sinon) ;
  3. permission Django du modèle : ``agriscore_v2.add_evaluationagriscorev2``
     pour évaluer, ``agriscore_v2.view_evaluationagriscorev2`` pour consulter
     (403 sinon). Attribuable à un groupe interne ; jamais accordée par
     défaut à un vendeur ou un acheteur.

Une personne habilitée peut évaluer n'importe quelle parcelle : c'est un outil
interne, pas une fonctionnalité du propriétaire.
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db.models import Count, F, Max, Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from agriscore.v2 import PROFILS, StatutPreuve
from agriscore.v2.factors import ECW, IRRIGATION, VOLUME_EAU
from agriscore.v2.profiles import FACTEURS
from agriscore.v2.risks import GEL_PRINTANIER
from agriscore_v2.collecte import FACTEURS_SANS_SOURCE, SOURCES, precision_localisation
from agriscore_v2.empreinte import instantane
from agriscore_v2.models import EvaluationAgriScoreV2
from agriscore_v2.services import ErreurSaisie, evaluer_parcelle, evaluer_toutes_cultures, representer
from annonces.models import Parcelle

#: Nombre maximal d'évaluations listées pour une parcelle (les plus récentes).
LIMITE_HISTORIQUE = 100
#: Nombre maximal de parcelles renvoyées par la recherche.
LIMITE_PARCELLES = 50


class PeutUtiliserAgriScoreV2(permissions.BasePermission):
    message = "Accès réservé aux comptes habilités à AgriScore v2 (expérimental)."

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return request.user.has_perm('agriscore_v2.view_evaluationagriscorev2')
        return request.user.has_perm('agriscore_v2.add_evaluationagriscorev2')


class _BaseAgriScoreV2(APIView):
    permission_classes = [permissions.IsAuthenticated, PeutUtiliserAgriScoreV2]

    def initial(self, request, *args, **kwargs):
        # Avant authentification et permissions : désactivé = introuvable.
        if not getattr(settings, 'AGRISCORE_V2_ACTIF', False):
            raise NotFound()
        super().initial(request, *args, **kwargs)


def _erreur(exc: ErreurSaisie) -> Response:
    return Response(
        {'detail': exc.detail, 'code': 'saisie_invalide', 'champ': exc.champ},
        status=status.HTTP_400_BAD_REQUEST,
    )


def _lire_corps(corps) -> tuple[dict, bool]:
    """Observations et drapeau de collecte d'un corps de POST (ErreurSaisie sinon)."""
    if not isinstance(corps, dict):
        raise ErreurSaisie("Le corps doit être un objet JSON.")
    observations = corps.get('observations') or {}
    if not isinstance(observations, dict):
        raise ErreurSaisie("observations doit être un objet JSON.", champ='observations')
    collecte = corps.get('collecte_automatique', False)
    if not isinstance(collecte, bool):
        raise ErreurSaisie("collecte_automatique doit être un booléen.", champ='collecte_automatique')
    return observations, collecte


_TROP_DE_COLLECTES = {
    'detail': "Trop d'analyses automatiques pour le moment, réessayez plus tard.",
    'code': 'limite_atteinte',
}


class _CollecteLimitee:
    throttle_scope = 'agriscore_v2_collecte'

    def _collecte_autorisee(self, request) -> bool:
        # Throttle appliqué à la main, seulement quand des API externes peuvent
        # être appelées : consulter l'historique ou évaluer avec ses seules
        # données n'est pas limité par ce scope.
        return ScopedRateThrottle().allow_request(request, self)


def _resume(e: EvaluationAgriScoreV2) -> dict:
    r = e.resultat
    return {
        'id': str(e.id),
        'culture': e.culture,
        'evalue_le': e.evalue_le.isoformat(),
        'lot': str(e.lot) if e.lot else None,
        'classe': r.get('classe'),
        'plancher': r.get('plancher'),
        'plafond': r.get('plafond'),
        'conditionnel': r.get('conditionnel'),
        'referentiel_empreinte': e.referentiel_empreinte,
        'experimental': e.experimental,
    }


def _resume_parcelle(p: Parcelle) -> dict:
    """Ce qui permet de reconnaître une parcelle dans l'outil interne."""
    annonce = next(iter(p.annonces.all()), None)  # préchargées (prefetch_related)
    # Référentiel officiel d'abord (nom_affichage), ancien `commune` sinon.
    if p.commune_geom:
        commune = p.commune_geom.nom_affichage
    else:
        commune = p.commune.nom if p.commune else None
    return {
        'id': str(p.id),
        'titre': annonce.titre if annonce else None,
        'annonce_slug': annonce.slug if annonce else None,
        'commune': commune,
        'surface_ha': str(p.surface_ha),
        'acces_eau': p.acces_eau,
        'topographie': p.topographie,
        'latitude': p.latitude,
        'longitude': p.longitude,
        'precision_localisation': precision_localisation(p),
        # Cultures citées par l'annonce importée : contexte, jamais une donnée du moteur.
        'cultures_annonce': [c for c in ((p.metadata or {}).get('culture') or []) if isinstance(c, str)],
    }


class ReferentielAPIView(_BaseAgriScoreV2):
    """Le référentiel du moteur tel qu'il est appliqué (seuils non validés compris) :
    le front l'affiche au lieu d'en recopier une version qui divergerait."""

    @extend_schema(
        operation_id='agriscore_v2_referentiel',
        responses={200: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — cultures, critères (bandes S1/S2/S3), statuts de preuve "
                    "et observations annexes acceptées par le moteur AgriScore v2.",
    )
    def get(self, request):
        return Response({
            'cultures': [instantane(p)['culture'] for p in PROFILS.values()],
            'marges_par_statut': instantane(next(iter(PROFILS.values())))['marges_par_statut'],
            'statuts': [s.value for s in StatutPreuve],
            'facteurs': list(FACTEURS),
            'annexes': [IRRIGATION, VOLUME_EAU, ECW, GEL_PRINTANIER],
            'sources_automatiques': [s.to_dict() for s in SOURCES],
            'facteurs_sans_source': FACTEURS_SANS_SOURCE,
        })


class ParcellesAPIView(_BaseAgriScoreV2):
    @extend_schema(
        operation_id='agriscore_v2_parcelles',
        parameters=[OpenApiParameter('q', str, OpenApiParameter.QUERY, required=False)],
        responses={200: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — parcelles à évaluer (recherche sur le titre d'annonce ou la "
                    "commune), avec leur nombre d'évaluations v2.",
    )
    def get(self, request):
        q = (request.query_params.get('q') or '').strip()[:100]
        parcelles = Parcelle.objects.select_related('commune', 'commune_geom').prefetch_related('annonces')
        if q:
            parcelles = parcelles.filter(
                Q(annonces__titre__icontains=q) | Q(commune__nom__icontains=q)
                | Q(commune_geom__nom_affichage__icontains=q)
            )
        parcelles = parcelles.annotate(
            nb_evaluations=Count('evaluations_agriscore_v2', distinct=True),
            derniere_evaluation=Max('evaluations_agriscore_v2__evalue_le'),
        ).order_by(F('derniere_evaluation').desc(nulls_last=True), '-created_at')[:LIMITE_PARCELLES]
        return Response({'parcelles': [
            {
                **_resume_parcelle(p),
                'nb_evaluations': p.nb_evaluations,
                'derniere_evaluation': p.derniere_evaluation.isoformat() if p.derniere_evaluation else None,
            }
            for p in parcelles
        ]})


class EvaluationsParcelleAPIView(_CollecteLimitee, _BaseAgriScoreV2):
    @extend_schema(
        operation_id='agriscore_v2_evaluer',
        parameters=[OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH)],
        request=dict, responses={201: dict, 400: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — évalue une parcelle pour une culture (AgriScore v2) et "
                    "enregistre le résultat. Corps : {\"culture\": str, \"observations\": "
                    "{facteur: {valeur, statut, source?, unite?, incertitude?, date?}}, "
                    "\"collecte_automatique\"?: bool (défaut false)}.",
    )
    def post(self, request, parcelle_id):
        parcelle = get_object_or_404(Parcelle, pk=parcelle_id)
        try:
            observations, collecte = _lire_corps(request.data)
        except ErreurSaisie as exc:
            return _erreur(exc)
        if collecte and not self._collecte_autorisee(request):
            return Response(_TROP_DE_COLLECTES, status=status.HTTP_429_TOO_MANY_REQUESTS)
        try:
            evaluation = evaluer_parcelle(
                parcelle=parcelle, culture=request.data.get('culture'),
                observations=observations, utilisateur=request.user,
                collecte_automatique=collecte,
            )
        except ErreurSaisie as exc:
            return _erreur(exc)
        return Response(representer(evaluation), status=status.HTTP_201_CREATED)

    @extend_schema(
        operation_id='agriscore_v2_historique',
        parameters=[OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH)],
        responses={200: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — la parcelle et ses dernières évaluations AgriScore v2 (résumés).",
    )
    def get(self, request, parcelle_id):
        parcelle = get_object_or_404(
            Parcelle.objects.select_related('commune', 'commune_geom').prefetch_related('annonces'),
            pk=parcelle_id,
        )
        evaluations = parcelle.evaluations_agriscore_v2.all()[:LIMITE_HISTORIQUE]
        return Response({
            'parcelle_id': str(parcelle.id),
            'parcelle': _resume_parcelle(parcelle),
            'evaluations': [_resume(e) for e in evaluations],
        })


class EvaluationDetailAPIView(_BaseAgriScoreV2):
    @extend_schema(
        operation_id='agriscore_v2_evaluation',
        parameters=[OpenApiParameter('pk', str, OpenApiParameter.PATH)],
        responses={200: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — une évaluation AgriScore v2 enregistrée, complète.",
    )
    def get(self, request, pk):
        evaluation = get_object_or_404(EvaluationAgriScoreV2, pk=pk)
        return Response(representer(evaluation))


def _lot(evaluations: list[EvaluationAgriScoreV2]) -> dict:
    premiere = evaluations[0] if evaluations else None
    return {
        'lot': str(premiere.lot) if premiere and premiere.lot else None,
        'evalue_le': premiere.evalue_le.isoformat() if premiere else None,
        'evaluations': [representer(e) for e in evaluations],
    }


class SuggestionsParcelleAPIView(_CollecteLimitee, _BaseAgriScoreV2):
    """« Que puis-je cultiver ici ? » : une collecte, toutes les cultures."""

    @extend_schema(
        operation_id='agriscore_v2_suggerer',
        parameters=[OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH)],
        request=dict, responses={201: dict, 400: dict, 401: dict, 403: dict, 404: dict, 429: dict},
        description="EXPÉRIMENTAL — collecte UNE fois les données du terrain puis évalue toutes "
                    "les cultures sur ces mêmes données. Corps : {\"observations\"?: {…}, "
                    "\"collecte_automatique\"?: bool}. Réponse : {lot, evalue_le, evaluations}.",
    )
    def post(self, request, parcelle_id):
        parcelle = get_object_or_404(Parcelle, pk=parcelle_id)
        try:
            observations, collecte = _lire_corps(request.data)
        except ErreurSaisie as exc:
            return _erreur(exc)
        if collecte and not self._collecte_autorisee(request):
            return Response(_TROP_DE_COLLECTES, status=status.HTTP_429_TOO_MANY_REQUESTS)
        try:
            evaluations = evaluer_toutes_cultures(
                parcelle=parcelle, observations=observations,
                utilisateur=request.user, collecte_automatique=collecte,
            )
        except ErreurSaisie as exc:
            return _erreur(exc)
        return Response(_lot(evaluations), status=status.HTTP_201_CREATED)

    @extend_schema(
        operation_id='agriscore_v2_suggestions',
        parameters=[
            OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH),
            OpenApiParameter('lot', str, OpenApiParameter.QUERY, required=False),
        ],
        responses={200: dict, 400: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — les évaluations d'un lot (le plus récent par défaut). "
                    "{lot: null, evaluations: []} si le terrain n'a jamais été analysé en lot.",
    )
    def get(self, request, parcelle_id):
        parcelle = get_object_or_404(Parcelle, pk=parcelle_id)
        lot = request.query_params.get('lot')
        if lot:
            try:
                lot = uuid.UUID(lot)
            except ValueError:
                return _erreur(ErreurSaisie("lot doit être un identifiant valide.", champ='lot'))
        else:
            lot = (parcelle.evaluations_agriscore_v2.filter(lot__isnull=False)
                   .order_by('-evalue_le').values_list('lot', flat=True).first())
        if not lot:
            return Response({'lot': None, 'evalue_le': None, 'evaluations': []})
        evaluations = list(parcelle.evaluations_agriscore_v2.filter(lot=lot).order_by('culture'))
        if not evaluations:
            raise NotFound()
        return Response(_lot(evaluations))
