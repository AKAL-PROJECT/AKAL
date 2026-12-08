"""
Routes API EXPÉRIMENTALES d'AgriScore v2 (désactivées par défaut,
cf. settings.AGRISCORE_V2_ACTIF et agriscore_v2/api_views.py).
"""

from django.urls import path

from .api_views import (
    EvaluationDetailAPIView, EvaluationsParcelleAPIView, ParcellesAPIView, ReferentielAPIView,
    SuggestionsParcelleAPIView,
)

app_name = 'agriscore-v2-api'

urlpatterns = [
    path('referentiel/', ReferentielAPIView.as_view(), name='referentiel'),
    path('parcelles/', ParcellesAPIView.as_view(), name='parcelles'),
    path('parcelles/<uuid:parcelle_id>/evaluations/', EvaluationsParcelleAPIView.as_view(), name='evaluations'),
    path('parcelles/<uuid:parcelle_id>/suggestions/', SuggestionsParcelleAPIView.as_view(), name='suggestions'),
    path('evaluations/<uuid:pk>/', EvaluationDetailAPIView.as_view(), name='evaluation'),
]
