"""
Gestion des preuves et des inconnues : observation → fourchette (plancher, plafond).

Politique (hypothèse de travail, à valider avec le métier) :

* ``inconnu`` → (N, S1) : tout est possible, rien n'est affirmé.
* Chaque statut impose une marge forfaitaire en *crans de classe* (MARGES).
  C'est une largeur MINIMALE : aucune donnée ne peut être plus certaine que
  ce que son statut autorise.
* ``incertitude`` ±u fournie sur une valeur numérique → classes atteintes sur
  [v − u, v + u] (ramené au domaine physique). La fourchette retenue est la
  plus LARGE des deux : une marge d'erreur faible ne transforme jamais une
  estimation ou une déclaration en mesure.
* Valeur hors domaine physique ou catégorie inconnue → ValueError (saisie
  invalide), jamais une classe N.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from agriscore.v2.profiles import Critere, CritereNumerique
from agriscore.v2.schemas import Aptitude, Observation, StatutPreuve

#: statut → (crans de dégradation du plancher, crans d'amélioration du plafond)
MARGES: Mapping[StatutPreuve, tuple[int, int]] = MappingProxyType({
    StatutPreuve.VERIFIE: (0, 0),
    StatutPreuve.MESURE: (0, 0),
    StatutPreuve.OBSERVE: (1, 0),
    StatutPreuve.ESTIME: (1, 1),
    StatutPreuve.DECLARE: (1, 0),
})


def encadrer(critere: Critere, obs: Observation) -> tuple[Aptitude, Aptitude, str]:
    """Renvoie ``(plancher, plafond, raison)`` pour une observation."""
    if not obs.est_connue:
        return Aptitude.N, Aptitude.S1, "donnée inconnue : aptitude non bornée"

    if isinstance(critere, CritereNumerique):
        v = _nombre(obs.valeur)
        centre = critere.classer(v)  # valide aussi le domaine physique
        libelle = f"{v:g} → {centre.name}"
    else:
        if not isinstance(obs.valeur, str):
            raise TypeError(f"valeur catégorielle attendue, reçu {type(obs.valeur).__name__}")
        centre = critere.classer(obs.valeur)
        libelle = f"{critere.normaliser(obs.valeur)} → {centre.name}"

    bas, haut = MARGES[obs.statut]
    plancher, plafond = centre.degrader(bas), centre.ameliorer(haut)

    if obs.incertitude is not None:
        p_int, c_int = critere.classer_intervalle(v - obs.incertitude, v + obs.incertitude)
        plancher, plafond = max(plancher, p_int), min(plafond, c_int)
        libelle += f" (± {obs.incertitude:g})"

    if (plancher, plafond) != (centre, centre):
        libelle += f" ; {obs.statut.value} : fourchette {plafond.name}…{plancher.name}"
    return plancher, plafond, libelle


def _nombre(valeur: object) -> float:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        raise TypeError(f"valeur numérique attendue, reçu {type(valeur).__name__}")
    return float(valeur)
