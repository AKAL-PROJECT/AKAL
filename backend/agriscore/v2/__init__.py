"""
AgriScore v2 — aptitude agronomique FAO (S1/S2/S3/N) par facteur limitant.

Python pur, indépendant de Django et de la v1 (``agriscore.scoring`` /
``agriscore.aggregation``, score pondéré /100), qui reste intacte.
Seuils de cultures = hypothèses de travail non validées (cf. profiles.py).
"""

from agriscore.v2.engine import agreger, evaluer
from agriscore.v2.profiles import PROFILS
from agriscore.v2.schemas import (
    MOTEUR_VERSION,
    Aptitude,
    EntreeParcelle,
    Observation,
    ResultatAgriScoreV2,
    ResultatFacteur,
    StatutPreuve,
)

__all__ = [
    "MOTEUR_VERSION", "PROFILS", "Aptitude", "EntreeParcelle", "Observation",
    "ResultatAgriScoreV2", "ResultatFacteur", "StatutPreuve", "agreger", "evaluer",
]
