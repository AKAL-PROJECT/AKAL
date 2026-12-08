"""
Moteur AgriScore v2 — aptitude FAO par facteur limitant.

La classe finale est celle du facteur le plus défavorable (``max`` sur
:class:`Aptitude`), calculée séparément pour le plancher (pire cas plausible)
et le plafond (meilleur cas plausible). Si les deux diffèrent, l'aptitude est
*conditionnelle* : pas de classe définitive, seulement une fourchette.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from agriscore.v2.factors import evaluer_facteurs
from agriscore.v2.profiles import PROFIL_VERSION, profil as charger_profil
from agriscore.v2.risks import identifier_risques
from agriscore.v2.schemas import (
    MOTEUR_VERSION,
    Aptitude,
    EntreeParcelle,
    ResultatAgriScoreV2,
    ResultatFacteur,
)


@dataclass(frozen=True)
class Agregat:
    plancher: Aptitude
    plafond: Aptitude
    facteurs_limitants: tuple[str, ...]   # plafond == plafond global (limite certaine)
    facteurs_incertains: tuple[str, ...]  # plancher > plafond global (peuvent dégrader)

    @property
    def conditionnel(self) -> bool:
        return self.plancher != self.plafond


def agreger(facteurs: Sequence[ResultatFacteur]) -> Agregat:
    """Agrégation FAO. Les facteurs doivent déjà être encadrés selon leur preuve."""
    if not facteurs:
        raise ValueError("au moins un facteur est requis")
    plancher = max(f.plancher for f in facteurs)
    plafond = max(f.plafond for f in facteurs)
    limitants = tuple(f.nom for f in facteurs if plafond > Aptitude.S1 and f.plafond == plafond)
    incertains = tuple(
        f.nom for f in sorted(facteurs, key=lambda f: -f.plancher) if f.plancher > plafond
    )
    return Agregat(plancher, plafond, limitants, incertains)


def evaluer(entree: EntreeParcelle, culture: str) -> ResultatAgriScoreV2:
    profil = charger_profil(culture)
    facteurs = evaluer_facteurs(entree, profil)
    agregat = agreger(facteurs)
    return ResultatAgriScoreV2(
        moteur_version=MOTEUR_VERSION,
        profil_version=PROFIL_VERSION,
        parcelle_id=entree.parcelle_id,
        culture=profil.code,
        plancher=agregat.plancher,
        plafond=agregat.plafond,
        facteurs_limitants=agregat.facteurs_limitants,
        facteurs_incertains=agregat.facteurs_incertains,
        facteurs=tuple(facteurs),
        risques=tuple(identifier_risques(entree, profil)),
        donnees_utilisees=dict(entree.observations),
        seuils_non_valides=tuple(f.nom for f in facteurs if not f.seuil_valide),
    )
