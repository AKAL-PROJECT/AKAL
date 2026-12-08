"""
Service d'intégration AgriScore v2 : parcelle Django → moteur pur → persistance.

Règle centrale : AUCUNE donnée n'est inventée. Une donnée absente de la base
et non fournie par l'appelant reste ``inconnu`` ; le moteur en tire une
fourchette (plancher/plafond), jamais une valeur plausible.

Sources de l'entrée, par ordre de priorité :
  1. observations fournies explicitement par l'appelant (avec leur statut
     de preuve et leur source) ;
  2. champs de ``annonces.Parcelle`` qui se traduisent SANS interprétation
     en une observation du moteur (aujourd'hui : ``acces_eau`` irriguée/bour,
     déclaratif) ;
  3. sur demande explicite (``collecte_automatique=True``), les sources
     automatiques déjà intégrées à AKAL (cf. agriscore_v2/collecte.py),
     qualifiées ``estime`` et écartées si la localisation est trop imprécise ;
  4. rien d'autre — en particulier ``topographie`` (catégorie) n'est pas
     convertie en pente (%).

Une observation fournie par l'appelant prime sur une valeur collectée, qui
prime elle-même sur un champ de la parcelle ; chaque remplacement est noté.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from django.db import transaction
from django.utils import timezone

from agriscore.v2 import PROFILS, EntreeParcelle, Observation, StatutPreuve, evaluer
from agriscore.v2.factors import ECW, IRRIGATION, VOLUME_EAU
from agriscore.v2.profiles import FACTEURS, profil as charger_profil
from agriscore.v2.risks import GEL_PRINTANIER
from agriscore_v2.empreinte import empreinte, instantane
from agriscore_v2.models import EvaluationAgriScoreV2

#: Clés d'observation acceptées : les facteurs des profils + les données
#: annexes que le moteur lit (eau, gel). Toute autre clé est refusée : une
#: faute de frappe ne doit pas devenir silencieusement une donnée inconnue.
CLES_OBSERVATION: frozenset[str] = frozenset(FACTEURS) | {IRRIGATION, VOLUME_EAU, ECW, GEL_PRINTANIER}

#: Cultures dont l'évaluation de l'eau repose encore sur la pluie annuelle
#: (cf. audit P1-4) : à ne jamais présenter comme validées.
CULTURES_IRRIGUEES_NON_VALIDEES: frozenset[str] = frozenset(
    code for code, p in PROFILS.items() if p.irrigation_attendue
)

AVERTISSEMENT = (
    "Évaluation expérimentale AgriScore v2 : les seuils agronomiques sont des "
    "hypothèses de travail non validées par un agronome. Usage interne uniquement."
)
AVERTISSEMENT_IRRIGUEE = (
    "Culture conduite en irrigué : le besoin en eau est encore évalué à partir "
    "de la pluie annuelle et de seuils d'eau hypothétiques. Non validé agronomiquement."
)

_SOURCE_ACCES_EAU = 'annonces.Parcelle.acces_eau'


class ErreurSaisie(Exception):
    """Entrée invalide (culture inconnue, observation incohérente, valeur hors domaine…)."""

    def __init__(self, detail: str, champ: str | None = None):
        super().__init__(detail)
        self.detail = detail
        self.champ = champ


def valider_culture(culture: Any) -> str:
    if not isinstance(culture, str) or culture not in PROFILS:
        raise ErreurSaisie(
            f"Culture inconnue : {culture!r} (attendu : {', '.join(sorted(PROFILS))}).",
            champ='culture',
        )
    return culture


def observation_depuis_dict(cle: str, donnees: Mapping[str, Any]) -> Observation:
    """Construit une Observation du moteur à partir d'un dict JSON validé en surface."""
    if cle not in CLES_OBSERVATION:
        raise ErreurSaisie(
            f"Observation inconnue : {cle!r} (attendu : {', '.join(sorted(CLES_OBSERVATION))}).",
            champ=f'observations.{cle}',
        )
    try:
        statut = StatutPreuve(donnees.get('statut'))
    except ValueError:
        raise ErreurSaisie(
            f"Statut de preuve invalide : {donnees.get('statut')!r} "
            f"(attendu : {', '.join(s.value for s in StatutPreuve)}).",
            champ=f'observations.{cle}.statut',
        ) from None
    try:
        return Observation(
            valeur=donnees.get('valeur'),
            statut=statut,
            source=donnees.get('source') or '',
            unite=donnees.get('unite') or '',
            incertitude=donnees.get('incertitude'),
            date=donnees.get('date'),
        )
    except (TypeError, ValueError) as exc:
        raise ErreurSaisie(str(exc), champ=f'observations.{cle}') from None


def observations_parcelle(parcelle) -> tuple[dict[str, Observation], list[str]]:
    """Observations tirées SANS interprétation des champs de la parcelle."""
    observations: dict[str, Observation] = {}
    notes: list[str] = []

    acces = parcelle.acces_eau
    if acces == 'irriguee':
        observations[IRRIGATION] = Observation(
            valeur=True, statut=StatutPreuve.DECLARE, source=_SOURCE_ACCES_EAU,
        )
    elif acces == 'bour':
        observations[IRRIGATION] = Observation(
            valeur=False, statut=StatutPreuve.DECLARE, source=_SOURCE_ACCES_EAU,
        )
    elif acces == 'mixte':
        notes.append(
            "acces_eau = « mixte » non converti : on ne sait pas si la zone évaluée "
            "est irriguée. Irrigation laissée inconnue."
        )
    else:
        notes.append("acces_eau non renseigné : irrigation laissée inconnue.")

    if parcelle.topographie:
        notes.append(
            f"topographie = « {parcelle.topographie} » non convertie en pente (%) : "
            "pente laissée inconnue sans mesure."
        )
    return observations, notes


def construire_entree(
    parcelle, fournies: Mapping[str, Mapping[str, Any]] | None,
    collecte_automatique: bool = False,
) -> tuple[EntreeParcelle, list[str]]:
    observations, notes = observations_parcelle(parcelle)
    # Validées AVANT toute collecte : une saisie invalide n'appelle aucune API.
    validees = {}
    for cle, donnees in (fournies or {}).items():
        if not isinstance(donnees, Mapping):
            raise ErreurSaisie("Chaque observation doit être un objet JSON.", champ=f'observations.{cle}')
        validees[cle] = observation_depuis_dict(cle, donnees)

    if collecte_automatique:
        from agriscore_v2.collecte import collecter

        collecte = collecter(parcelle)
        notes.extend(collecte.notes)
        for cle, obs in collecte.observations.items():
            if cle in observations:
                notes.append(f"{cle} : la valeur collectée remplace celle de la parcelle ({observations[cle].source}).")
            observations[cle] = obs

    for cle, obs in validees.items():
        if cle in observations:
            notes.append(f"{cle} : la valeur fournie remplace celle de la parcelle ou de la collecte ({observations[cle].source}).")
        observations[cle] = obs
    return EntreeParcelle(parcelle_id=str(parcelle.pk), observations=observations), notes


def _resultat(entree: EntreeParcelle, culture: str):
    try:
        return evaluer(entree, culture)
    except (TypeError, ValueError) as exc:
        # Valeur hors domaine physique, catégorie inconnue, type incohérent :
        # le moteur refuse plutôt que de classer N — on renvoie l'erreur.
        raise ErreurSaisie(str(exc), champ='observations') from None


def _enregistrer(*, parcelle, culture, resultat, notes, utilisateur, lot=None, evalue_le=None):
    referentiel = instantane(charger_profil(culture))
    extra = {'evalue_le': evalue_le} if evalue_le else {}
    return EvaluationAgriScoreV2.objects.create(
        parcelle=parcelle,
        culture=culture,
        evalue_par=utilisateur if getattr(utilisateur, 'is_authenticated', False) else None,
        moteur_version=resultat.moteur_version,
        profil_version=resultat.profil_version,
        referentiel=referentiel,
        referentiel_empreinte=empreinte(referentiel),
        resultat=resultat.to_dict(),
        notes_entree=notes,
        experimental=True,
        lot=lot,
        **extra,
    )


def evaluer_parcelle(
    *, parcelle, culture: Any, observations=None, utilisateur=None,
    collecte_automatique: bool = False,
) -> EvaluationAgriScoreV2:
    """Valide, évalue, enregistre. Lève ErreurSaisie sur toute entrée invalide."""
    culture = valider_culture(culture)
    entree, notes = construire_entree(parcelle, observations, collecte_automatique)
    resultat = _resultat(entree, culture)
    with transaction.atomic():
        return _enregistrer(parcelle=parcelle, culture=culture, resultat=resultat,
                            notes=notes, utilisateur=utilisateur)


def evaluer_toutes_cultures(
    *, parcelle, observations=None, utilisateur=None, collecte_automatique: bool = False,
) -> list[EvaluationAgriScoreV2]:
    """Une seule collecte pour le terrain, puis TOUTES les cultures évaluées
    sur la même entrée et enregistrées ensemble (même ``lot``, même date).

    Les données appartiennent au terrain, pas à la culture : collecter une
    fois garantit que deux cultures ne sont jamais comparées sur des données
    obtenues à des moments différents. Rien n'est enregistré si une seule
    évaluation échoue.
    """
    entree, notes = construire_entree(parcelle, observations, collecte_automatique)
    resultats = [(code, _resultat(entree, code)) for code in PROFILS]
    lot, maintenant = uuid.uuid4(), timezone.now()
    with transaction.atomic():
        return [
            _enregistrer(parcelle=parcelle, culture=code, resultat=r, notes=notes,
                         utilisateur=utilisateur, lot=lot, evalue_le=maintenant)
            for code, r in resultats
        ]


def representer(evaluation: EvaluationAgriScoreV2) -> dict[str, Any]:
    """Réponse structurée d'une évaluation enregistrée."""
    avertissements = [AVERTISSEMENT]
    if evaluation.culture in CULTURES_IRRIGUEES_NON_VALIDEES:
        avertissements.append(AVERTISSEMENT_IRRIGUEE)
    return {
        'id': str(evaluation.id),
        'parcelle_id': str(evaluation.parcelle_id),
        'lot': str(evaluation.lot) if evaluation.lot else None,
        'culture': evaluation.culture,
        'evalue_le': evaluation.evalue_le.isoformat(),
        'experimental': evaluation.experimental,
        'avertissements': avertissements,
        'moteur_version': evaluation.moteur_version,
        'profil_version': evaluation.profil_version,
        'referentiel_empreinte': evaluation.referentiel_empreinte,
        'notes_entree': evaluation.notes_entree,
        'resultat': evaluation.resultat,
    }
