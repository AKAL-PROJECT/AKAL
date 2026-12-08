"""
Instantané et empreinte du référentiel utilisé pour une évaluation.

Pour qu'une évaluation reste reproductible après une modification ultérieure
des profils, on conserve, avec elle, TOUT ce qui détermine le calcul pour la
culture évaluée : seuils (bandes, domaines, statut de validation), paramètres
d'eau, marges de confiance par statut de preuve, versions du moteur et des
profils. L'empreinte SHA-256 de cet instantané permet de repérer en une
comparaison deux évaluations faites avec des règles différentes.

Python pur : lit le moteur sans le modifier.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from agriscore.v2.confidence import MARGES
from agriscore.v2.profiles import PROFIL_VERSION, CritereNumerique, ProfilCulture
from agriscore.v2.schemas import MOTEUR_VERSION


def _nombre(x: float) -> float | str:
    """JSON n'a pas d'infini : ±inf sérialisé en texte, de façon stable."""
    if math.isinf(x):
        return 'inf' if x > 0 else '-inf'
    return x


def _critere(critere) -> dict[str, Any]:
    if isinstance(critere, CritereNumerique):
        return {
            'type': 'numerique',
            'bandes': [[c.name, _nombre(lo), _nombre(hi)] for c, lo, hi in critere.bandes],
            'domaine': [_nombre(v) for v in critere.domaine],
            'valide': critere.valide,
        }
    return {
        'type': 'categoriel',
        'classes': {k: v.name for k, v in sorted(critere.classes.items())},
        'valide': critere.valide,
    }


def instantane(profil: ProfilCulture) -> dict[str, Any]:
    """Tout ce qui détermine le calcul pour cette culture, en JSON pur."""
    return {
        'moteur_version': MOTEUR_VERSION,
        'profil_version': PROFIL_VERSION,
        'culture': {
            'code': profil.code,
            'nom': profil.nom,
            'irrigation_attendue': profil.irrigation_attendue,
            'besoin_irrigation_m3_ha_an': _nombre(profil.besoin_irrigation_m3_ha_an),
            'ecw_max_dsm': profil.ecw_max_dsm,
            'sources': list(profil.sources),
            'criteres': {nom: _critere(c) for nom, c in sorted(profil.criteres.items())},
        },
        'marges_par_statut': {s.value: list(m) for s, m in sorted(MARGES.items(), key=lambda i: i[0].value)},
    }


def empreinte(donnees: dict[str, Any]) -> str:
    canonique = json.dumps(donnees, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(canonique.encode('utf-8')).hexdigest()
