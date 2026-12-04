"""
Endpoint EXPÉRIMENTAL AgriScore v2 — usage interne uniquement.

    POST /api/agriscore-v2/parcelles/<uuid>/evaluations/  → évaluer et enregistrer
    GET  /api/agriscore-v2/parcelles/<uuid>/evaluations/  → historique (résumés)
    GET  /api/agriscore-v2/evaluations/<uuid>/            → une évaluation complète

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

from django.conf import settings
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import permissions, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from agriscore_v2.models import EvaluationAgriScoreV2
from agriscore_v2.services import ErreurSaisie, evaluer_parcelle, representer
from annonces.models import Parcelle

#: Nombre maximal d'évaluations listées pour une parcelle (les plus récentes).
LIMITE_HISTORIQUE = 100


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


def _resume(e: EvaluationAgriScoreV2) -> dict:
    r = e.resultat
    return {
        'id': str(e.id),
        'culture': e.culture,
        'evalue_le': e.evalue_le.isoformat(),
        'classe': r.get('classe'),
        'plancher': r.get('plancher'),
        'plafond': r.get('plafond'),
        'conditionnel': r.get('conditionnel'),
        'referentiel_empreinte': e.referentiel_empreinte,
        'experimental': e.experimental,
    }


class EvaluationsParcelleAPIView(_BaseAgriScoreV2):
    @extend_schema(
        operation_id='agriscore_v2_evaluer',
        parameters=[OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH)],
        request=dict, responses={201: dict, 400: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — évalue une parcelle pour une culture (AgriScore v2) et "
                    "enregistre le résultat. Corps : {\"culture\": str, \"observations\": "
                    "{facteur: {valeur, statut, source?, unite?, incertitude?, date?}}}.",
    )
    def post(self, request, parcelle_id):
        parcelle = get_object_or_404(Parcelle, pk=parcelle_id)
        corps = request.data
        if not isinstance(corps, dict):
            return _erreur(ErreurSaisie("Le corps doit être un objet JSON."))
        observations = corps.get('observations') or {}
        if not isinstance(observations, dict):
            return _erreur(ErreurSaisie("observations doit être un objet JSON.", champ='observations'))
        try:
            evaluation = evaluer_parcelle(
                parcelle=parcelle, culture=corps.get('culture'),
                observations=observations, utilisateur=request.user,
            )
        except ErreurSaisie as exc:
            return _erreur(exc)
        return Response(representer(evaluation), status=status.HTTP_201_CREATED)

    @extend_schema(
        operation_id='agriscore_v2_historique',
        parameters=[OpenApiParameter('parcelle_id', str, OpenApiParameter.PATH)],
        responses={200: dict, 401: dict, 403: dict, 404: dict},
        description="EXPÉRIMENTAL — dernières évaluations AgriScore v2 d'une parcelle (résumés).",
    )
    def get(self, request, parcelle_id):
        parcelle = get_object_or_404(Parcelle.objects.only('id'), pk=parcelle_id)
        evaluations = parcelle.evaluations_agriscore_v2.all()[:LIMITE_HISTORIQUE]
        return Response({
            'parcelle_id': str(parcelle.id),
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
