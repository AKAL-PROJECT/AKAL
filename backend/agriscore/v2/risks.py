"""
Risques identifiés séparément de l'aptitude.

Un risque n'influence JAMAIS la classe S1/S2/S3/N : il est affiché à côté.
Seuils = hypothèses de travail, comme les profils.
"""

from __future__ import annotations

from agriscore.v2.factors import ECW, IRRIGATION
from agriscore.v2.profiles import PENTE, SALINITE, ProfilCulture
from agriscore.v2.schemas import EntreeParcelle, Risque, StatutPreuve

#: Nombre moyen de jours de gel en période de floraison.
GEL_PRINTANIER = "jours_gel_printemps"

_SENSIBLES_GEL = frozenset({"amandier", "agrumes", "tomate"})


def identifier_risques(entree: EntreeParcelle, profil: ProfilCulture) -> list[Risque]:
    risques: list[Risque] = []

    pente = entree.get(PENTE)
    if pente.est_connue and isinstance(pente.valeur, (int, float)) and pente.valeur >= 12:
        risques.append(Risque(
            code="erosion", facteur=PENTE,
            niveau="eleve" if pente.valeur >= 25 else "attention",
            message=f"Pente de {pente.valeur:g} % : risque d'érosion, aménagements anti-érosifs à prévoir.",
        ))

    ecw = entree.get(ECW)
    if ecw.est_connue:
        if not entree.get(SALINITE).est_connue:
            risques.append(Risque(
                code="ecw_non_convertie", facteur=SALINITE, niveau="info",
                message="ECw de l'eau fournie mais aucune ECe du sol : la salinité du sol reste "
                        "inconnue (aucune conversion ECw → ECe n'est faite).",
            ))
        if isinstance(ecw.valeur, (int, float)) and ecw.valeur > 3:
            risques.append(Risque(
                code="salinisation_eau", facteur=ECW, niveau="attention",
                message=f"Eau d'irrigation à {ecw.valeur:g} dS/m : risque de salinisation du sol.",
            ))

    irrigation = entree.get(IRRIGATION)
    if irrigation.est_connue and irrigation.valeur is True:
        risques.append(Risque(
            code="droit_eau_non_verifie", facteur=IRRIGATION, niveau="attention",
            message="Irrigation prise en compte sans vérification des droits d'eau ni du volume disponible.",
        ))

    gel = entree.get(GEL_PRINTANIER)
    if (profil.code in _SENSIBLES_GEL and gel.est_connue
            and isinstance(gel.valeur, (int, float)) and gel.valeur > 0):
        risques.append(Risque(
            code="gel_printanier", facteur=GEL_PRINTANIER, niveau="attention",
            message=f"{gel.valeur:g} jour(s) de gel printanier en moyenne : risque sur la floraison.",
        ))

    declares = [n for n in profil.criteres if entree.get(n).statut is StatutPreuve.DECLARE]
    if len(declares) * 2 >= len(profil.criteres):
        risques.append(Risque(
            code="donnees_declaratives", niveau="info",
            message=f"{len(declares)} facteur(s) sur {len(profil.criteres)} reposent sur une "
                    "simple déclaration : à faire vérifier.",
        ))

    return risques
