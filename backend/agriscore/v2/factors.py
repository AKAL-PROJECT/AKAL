"""
Évaluation des facteurs d'une parcelle pour un profil de culture.

Chaque facteur produit un :class:`ResultatFacteur` déjà encadré selon son
statut de preuve (cf. :mod:`agriscore.v2.confidence`) : l'agrégation n'a plus
à connaître la provenance des données.
"""

from __future__ import annotations

from agriscore.v2.confidence import encadrer
from agriscore.v2.profiles import PLUVIO, CritereNumerique, ProfilCulture
from agriscore.v2.schemas import (
    Aptitude,
    EntreeParcelle,
    Observation,
    ResultatFacteur,
    StatutPreuve,
)

#: Booléen : de l'eau d'irrigation est-elle physiquement disponible ?
IRRIGATION = "irrigation_disponible"
#: Volume d'irrigation mobilisable (m³/ha/an).
VOLUME_EAU = "eau_volume_m3_ha_an"
#: ECw de l'eau d'irrigation (dS/m). Jamais convertie en ECe par le moteur.
ECW = "ecw_irrigation_dsm"

_PREUVE_FORTE = (StatutPreuve.VERIFIE, StatutPreuve.MESURE)


def evaluer_facteurs(entree: EntreeParcelle, profil: ProfilCulture) -> list[ResultatFacteur]:
    resultats = []
    for nom, critere in profil.criteres.items():
        obs = entree.get(nom)
        plancher, plafond, raison = encadrer(critere, obs)
        if nom == PLUVIO:
            plancher, plafond, raison = _appliquer_irrigation(
                critere, obs, plancher, plafond, raison, entree, profil
            )
        resultats.append(ResultatFacteur(
            nom=nom, plancher=plancher, plafond=plafond, statut=obs.statut,
            valeur=obs.valeur, raison=raison, seuil_valide=critere.valide,
        ))
    return resultats


def _appliquer_irrigation(
    critere: CritereNumerique, pluie: Observation,
    plancher: Aptitude, plafond: Aptitude, raison: str,
    entree: EntreeParcelle, profil: ProfilCulture,
) -> tuple[Aptitude, Aptitude, str]:
    """L'irrigation ne compense qu'un DÉFICIT de pluie, jamais un excès.

    * Plafond → S1 si de l'eau est disponible (même déclarée) et que la pluie
      n'est pas en excès : c'est le meilleur cas plausible.
    * Plancher relevé (à S1) UNIQUEMENT si le volume couvre la dotation brute
      de la culture ET que la qualité de l'eau est compatible, l'un et l'autre
      mesurés ou vérifiés, et qu'aucun excès de pluie n'est plausible. Sinon
      le plancher reste celui de la culture sans irrigation.
    * Les droits d'eau ne sont pas évalués ici (cf. risks.py).
    """
    irrigation = entree.get(IRRIGATION)
    if irrigation.est_connue and not isinstance(irrigation.valeur, bool):
        raise TypeError(f"{IRRIGATION} doit être un booléen, reçu {irrigation.valeur!r}")

    if not irrigation.est_connue:
        if profil.irrigation_attendue:
            return plancher, Aptitude.S1, raison + " ; culture irriguée, irrigation inconnue"
        return plancher, plafond, raison
    if irrigation.valeur is False:
        return plancher, plafond, raison + " ; pas d'irrigation"

    s1_min, s1_max = critere.plage(Aptitude.S1)
    if not pluie.est_connue:
        # Excès de pluie impossible à exclure : seul le plafond bouge.
        return plancher, Aptitude.S1, raison + " ; irrigation disponible, pluie inconnue"
    v = float(pluie.valeur)
    marge = pluie.incertitude or 0.0
    if v > s1_max:
        return plancher, plafond, raison + " ; excès de pluie : l'irrigation ne compense pas"
    if v >= s1_min and marge == 0:
        return plancher, plafond, raison  # pluie déjà optimale, l'eau ne change rien

    plafond = Aptitude.S1
    raison += f" ; irrigation {irrigation.statut.value}"

    manque = _preuve_eau_manquante(entree, profil)
    if manque:
        return plancher, plafond, raison + f" — plancher inchangé ({manque})"
    if v + marge > s1_max:
        return plancher, plafond, raison + " — plancher inchangé (excès de pluie plausible)"
    return min(plancher, Aptitude.S1), plafond, raison + " — volume et qualité prouvés"


def _preuve_eau_manquante(entree: EntreeParcelle, profil: ProfilCulture) -> str:
    """Motif pour lequel l'eau ne peut pas relever le plancher, ou ``""``."""
    irrigation, volume, ecw = entree.get(IRRIGATION), entree.get(VOLUME_EAU), entree.get(ECW)
    if irrigation.statut not in _PREUVE_FORTE:
        return "disponibilité non mesurée"
    if volume.statut not in _PREUVE_FORTE:
        return "volume non mesuré"
    if _nombre_eau(volume, VOLUME_EAU) - (volume.incertitude or 0) < profil.besoin_irrigation_m3_ha_an:
        return f"volume < {profil.besoin_irrigation_m3_ha_an:g} m³/ha/an"
    if ecw.statut not in _PREUVE_FORTE:
        return "qualité de l'eau non mesurée"
    if _nombre_eau(ecw, ECW) + (ecw.incertitude or 0) > profil.ecw_max_dsm:
        return f"ECw > {profil.ecw_max_dsm:g} dS/m"
    return ""


def _nombre_eau(obs: Observation, nom: str) -> float:
    v = obs.valeur
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
        raise ValueError(f"{nom} doit être un nombre >= 0, reçu {v!r}")
    return float(v)
