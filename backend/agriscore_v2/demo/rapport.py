"""
Rapport AgriScore (sections A–E) d'une parcelle de DÉMONSTRATION.

Python pur : aucune I/O, aucun réseau, aucune dépendance Django. Le rapport
ne CALCULE rien : il met en mots ce qu'ont renvoyé

* le Passeport v1 (score, fiabilité, fourchette, sous-scores par dimension) ;
* les évaluations v2 (plancher / plafond par culture et par facteur, risques).

Le vocabulaire réutilise À L'IDENTIQUE les règles de présentation déjà en
production côté front, pour qu'écran et rapport disent la même chose :

* bande du score v1 « élevé ≥ 70 / moyen ≥ 45 / limité »
  (frontend/src/lib/passeport-presentation.ts::bandeScore) ;
* potentiel S1–N en langage courant, verdict, effet d'un facteur,
  vérifications recommandées
  (frontend/src/lib/agriscore-v2-presentation.ts).

Aucun nouveau seuil, aucun nouveau poids, aucune promesse de rendement ou
de rentabilité. Une donnée inconnue reste affichée comme inconnue.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

VERSION_RAPPORT = "rapport-demo-2026-12-08.1"

MENTION_FICTIVE = "Données entièrement fictives — démonstration"
MENTION_LOCALISATION = "Localisation fictive — parcelle de démonstration"
AVERTISSEMENT_FINAL = (
    "Ce rapport est une démonstration produite à partir de données inventées. Il ne constitue "
    "ni une expertise agronomique, ni une étude de sol, ni une garantie de rendement ou de "
    "rentabilité. Les seuils de compatibilité des cultures sont des hypothèses de travail "
    "qui n'ont pas encore été validées par un agronome. Avant toute décision sur un terrain "
    "réel : analyses de sol, vérification de l'eau et avis d'un professionnel."
)
AVERTISSEMENT_SEUILS = (
    "Seuils expérimentaux : les limites utilisées pour chaque culture sont des hypothèses de "
    "travail, non validées par un agronome."
)

# ── Vocabulaire (copie des règles front, cf. docstring) ───────────────────

ORDRE = {"S1": 0, "S2": 1, "S3": 2, "N": 3}

POTENTIEL = {
    "S1": "Très favorable",
    "S2": "Favorable avec contraintes",
    "S3": "Peu favorable",
    "N": "Défavorable",
}
EXPLICATION_POTENTIEL = {
    "S1": "Les conditions du terrain conviennent bien à cette culture.",
    "S2": "La culture est possible, mais certaines conditions réduisent son potentiel.",
    "S3": "La culture n'est possible qu'avec de fortes contraintes.",
    "N": "Les conditions du terrain ne conviennent pas à cette culture.",
}

LIBELLE_DIMENSION = {
    "sol": "Sol",
    "climat": "Climat",
    "ndvi": "Végétation",
    "topo": "Relief",
    "acces": "Accès",
}
GROUPE_DIMENSION = {
    "sol": "potentiel_agronomique",
    "climat": "potentiel_agronomique",
    "topo": "potentiel_agronomique",
    "ndvi": "etat_vegetation",
    "acces": "accessibilite",
}
LIBELLE_GROUPE = {
    "potentiel_agronomique": "Potentiel agronomique (sol, climat, relief)",
    "etat_vegetation": "État actuel de la végétation",
    "accessibilite": "Accessibilité",
}

FACTEURS = {
    "texture_sol": ("Type de sol", ""),
    "pente_pct": ("Pente du terrain", "%"),
    "pluviometrie_mm": ("Pluie annuelle moyenne", "mm"),
    "irrigation_disponible": ("Accès à l'eau d'irrigation", ""),
    "profondeur_sol_cm": ("Profondeur de terre cultivable", "cm"),
    "ph_eau": ("Acidité du sol (pH)", ""),
    "salinite_ece_dsm": ("Salinité du sol", "dS/m"),
}
LIBELLE_TEXTURE = {
    "franc": "Franc (équilibré)",
    "limoneux": "Limoneux",
    "argileux": "Argileux",
    "sableux": "Sableux",
}
LIBELLE_STATUT = {
    "verifie": "vérifié",
    "mesure": "mesuré",
    "observe": "observé",
    "estime": "estimé",
    "declare": "déclaré",
    "inconnu": "inconnu",
}
LIBELLE_EFFET = {
    "favorable": "Joue en faveur",
    "defavorable": "Pèse sur le résultat",
    "incertain": "Trop incertain pour conclure",
    "inconnu": "Inconnu",
}

VERIFICATIONS = {
    "analyse_sol": ("Faire réaliser une analyse de sol",
                    "Un laboratoire mesure le type de sol, l'acidité (pH) et la salinité à partir d'un échantillon de terre."),
    "profondeur": ("Mesurer la profondeur de terre",
                   "Une fosse ou un sondage à la tarière montre jusqu'où les racines peuvent descendre."),
    "pente": ("Mesurer la pente", "Relevé GPS, carte topographique ou géomètre."),
    "pluie": ("Vérifier la pluie de la zone",
              "Relevés d'une station météo proche ou des exploitants voisins : les cartes climatiques couvrent plusieurs kilomètres."),
    "eau": ("Vérifier l'accès réel à l'eau", "Droits d'eau, débit du forage et volume disponible chaque année."),
    "analyse_eau": ("Faire analyser l'eau d'irrigation", "Une eau trop salée abîme le sol avec le temps."),
    "erosion": ("Prévoir les aménagements contre l'érosion",
                "Terrasses, haies ou cultures en courbes de niveau selon la pente."),
    "gel": ("Se renseigner sur les gelées de printemps",
            "Historique météo local et expérience des exploitants voisins."),
    "declarations": ("Faire vérifier les informations déclarées",
                     "Plusieurs données reposent sur une simple déclaration."),
}
VERIFICATION_PAR_FACTEUR = {
    "texture_sol": "analyse_sol", "ph_eau": "analyse_sol", "salinite_ece_dsm": "analyse_sol",
    "profondeur_sol_cm": "profondeur", "pente_pct": "pente", "pluviometrie_mm": "pluie",
}
VERIFICATION_PAR_RISQUE = {
    "droit_eau_non_verifie": "eau", "salinisation_eau": "analyse_eau", "ecw_non_convertie": "analyse_sol",
    "erosion": "erosion", "gel_printanier": "gel", "donnees_declaratives": "declarations",
}

#: Clé de la valeur principale de chaque dimension v1 (celle que score_* lit).
VALEUR_PRINCIPALE = {
    "sol": ("ph_eau", "pH", ""),
    "climat": ("pluviometrie_mm", "Pluie annuelle moyenne", "mm"),
    "ndvi": ("ndvi_moyen", "Indice de végétation (NDVI)", ""),
    "topo": ("pente_pct", "Pente", "%"),
    "acces": ("distance_route_m", "Distance à la route", "m"),
}


def bande_score(score: float | None) -> str:
    """frontend passeport-presentation.ts::bandeScore."""
    if score is None:
        return "indisponible"
    if score >= 70:
        return "élevé"
    if score >= 45:
        return "moyen"
    return "limité"


def effet_facteur(f: Mapping[str, Any]) -> str:
    """frontend agriscore-v2-presentation.ts::effetFacteur."""
    if f["statut"] == "inconnu":
        return "inconnu"
    if f["plafond"] != "S1":
        return "defavorable"
    if ORDRE[f["plancher"]] <= ORDRE["S2"]:
        return "favorable"
    return "incertain"


def verdict_culture(r: Mapping[str, Any]) -> dict[str, str]:
    """frontend agriscore-v2-presentation.ts::verdict."""
    if r.get("classe"):
        c = r["classe"]
        return {"niveau": "etabli", "titre": POTENTIEL[c], "explication": EXPLICATION_POTENTIEL[c]}
    if r["plafond"] == "S1" and r["plancher"] == "N":
        return {
            "niveau": "indetermine",
            "titre": "Indéterminé — données insuffisantes",
            "explication": (
                "Les données disponibles ne permettent pas encore de conclure : selon ce qui reste "
                "inconnu, le terrain peut aller de très favorable à défavorable pour cette culture."
            ),
        }
    haut, bas = POTENTIEL[r["plafond"]], POTENTIEL[r["plancher"]]
    return {
        "niveau": "fourchette",
        "titre": f"Entre « {haut} » et « {bas} »",
        "explication": (
            f"Au mieux {haut.lower()}, au pire {bas.lower()} : tout dépend des informations "
            "encore manquantes ou non vérifiées."
        ),
    }


def verifications(incertains: Sequence[str], risques: Sequence[Mapping[str, Any]]) -> list[dict]:
    """frontend agriscore-v2-presentation.ts::verificationsRecommandees."""
    resultat: dict[str, dict] = {}

    def ajouter(cle: str | None, facteur: str | None) -> None:
        if not cle:
            return
        titre, detail = VERIFICATIONS[cle]
        v = resultat.setdefault(cle, {"cle": cle, "titre": titre, "detail": detail, "facteurs": []})
        if facteur and facteur not in v["facteurs"]:
            v["facteurs"].append(facteur)

    for nom in incertains:
        ajouter(VERIFICATION_PAR_FACTEUR.get(nom), nom)
    for r in risques:
        ajouter(VERIFICATION_PAR_RISQUE.get(r.get("code")), None)
    return list(resultat.values())


def formater_valeur(cle: str, valeur: Any) -> str:
    if valeur is None:
        return "Inconnu"
    if isinstance(valeur, bool):
        return "Oui" if valeur else "Non"
    if cle == "texture_sol" and isinstance(valeur, str):
        return LIBELLE_TEXTURE.get(valeur, valeur)
    unite = FACTEURS.get(cle, ("", ""))[1]
    texte = f"{valeur:g}" if isinstance(valeur, (int, float)) else str(valeur)
    return f"{texte} {unite}".strip()


def empreinte(objet: Any) -> str:
    """SHA-256 d'un JSON canonique (clés triées, séparateurs fixes)."""
    texte = json.dumps(objet, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


# ── Sections ──────────────────────────────────────────────────────────────

def _section_a(annonce: Mapping[str, Any], profil: Mapping[str, Any]) -> dict:
    complements = profil.get("complements") or {}
    return {
        "titre": "Présentation de la parcelle",
        "mention": MENTION_FICTIVE,
        "localisation": MENTION_LOCALISATION,
        "annonce": annonce.get("titre"),
        "scenario": profil.get("scenario"),
        "surface_ha": profil.get("surface_ha"),
        "prix_mad": profil.get("prix_mad"),
        "region": annonce.get("region"),
        "commune": annonce.get("commune"),
        "eau": complements.get("eau"),
    }


def _section_b(passeport: Mapping[str, Any]) -> dict:
    dimensions = []
    for code in ("sol", "climat", "topo", "ndvi", "acces"):
        bloc = (passeport.get("dimensions") or {}).get(code) or {}
        cle, libelle, unite = VALEUR_PRINCIPALE[code]
        valeurs = bloc.get("valeurs") or {}
        sous_score = bloc.get("sous_score")
        dimensions.append({
            "code": code,
            "libelle": LIBELLE_DIMENSION[code],
            "groupe": GROUPE_DIMENSION[code],
            "statut": bloc.get("statut", "indisponible"),
            "sous_score": sous_score,
            "appreciation": bande_score(sous_score),
            "confiance": bloc.get("confiance"),
            "valeur": {"libelle": libelle, "valeur": valeurs.get(cle), "unite": unite},
            "source": bloc.get("source"),
            "nature": bloc.get("nature"),
        })
    disponibles = [d for d in dimensions if d["sous_score"] is not None]
    favorables = [d["libelle"] for d in disponibles if bande_score(d["sous_score"]) == "élevé"]
    limitants = [d["libelle"] for d in disponibles if bande_score(d["sous_score"]) == "limité"]
    manquantes = [LIBELLE_DIMENSION.get(c, c) for c in passeport.get("dimensions_indisponibles") or []]
    score = passeport.get("score_global")
    return {
        "titre": "Résultat AgriScore",
        "score": score,
        "appreciation": bande_score(score),
        "fiabilite": passeport.get("fiabilite_globale"),
        "score_plancher": passeport.get("score_plancher"),
        "score_plafond": passeport.get("score_plafond"),
        "score_provisoire": passeport.get("score_provisoire"),
        "potentiel_agronomique": passeport.get("potentiel_agronomique"),
        "groupes": LIBELLE_GROUPE,
        "dimensions": dimensions,
        "facteurs_favorables": favorables,
        "facteurs_limitants": limitants,
        "donnees_manquantes": manquantes,
        "lecture": (
            "Le score résume cinq dimensions pondérées. La végétation (NDVI) décrit l'état actuel "
            "du couvert, pas une propriété du sol ; l'accès décrit la desserte, pas la terre. "
            "Le potentiel agronomique ne retient que le sol, le climat et le relief."
        ),
    }


def _observations_v2(evaluations: Sequence[Mapping[str, Any]]) -> dict:
    """Les données utilisées sont identiques pour toutes les cultures d'un lot."""
    return dict((evaluations[0]["resultat"].get("donnees_utilisees") or {})) if evaluations else {}


def _section_c(profil: Mapping[str, Any], passeport: Mapping[str, Any], donnees: Mapping[str, Any]) -> dict:
    complements = profil.get("complements") or {}
    constats = []
    for cle in ("profondeur_sol_cm", "texture_sol", "ph_eau", "salinite_ece_dsm",
                "pluviometrie_mm", "irrigation_disponible", "pente_pct"):
        obs = donnees.get(cle) or {"valeur": None, "statut": "inconnu"}
        constats.append({
            "facteur": cle,
            "libelle": FACTEURS[cle][0],
            "valeur": formater_valeur(cle, obs.get("valeur")),
            "statut": obs.get("statut"),
            "statut_libelle": LIBELLE_STATUT.get(obs.get("statut"), obs.get("statut")),
            "inconnu": obs.get("statut") == "inconnu",
        })
    cv = complements.get("variabilite_pluie_cv_pct")
    constats.append({
        "facteur": "variabilite_pluie_cv_pct",
        "libelle": "Irrégularité de la pluie d'une année à l'autre",
        "valeur": formater_valeur("", cv) + (" %" if cv is not None else ""),
        "statut": "estime" if cv is not None else "inconnu",
        "statut_libelle": "estimé" if cv is not None else "inconnu",
        "inconnu": cv is None,
        "note": "Information de contexte : elle n'entre ni dans le score ni dans les seuils des cultures.",
    })
    ndvi = ((passeport.get("dimensions") or {}).get("ndvi") or {}).get("valeurs") or {}
    constats.append({
        "facteur": "ndvi_moyen",
        "libelle": "Végétation actuelle (NDVI)",
        "valeur": formater_valeur("", ndvi.get("ndvi_moyen")),
        "statut": "estime" if ndvi.get("ndvi_moyen") is not None else "inconnu",
        "statut_libelle": "estimé" if ndvi.get("ndvi_moyen") is not None else "inconnu",
        "inconnu": ndvi.get("ndvi_moyen") is None,
        "note": "Décrit l'état du couvert végétal au moment de l'observation, pas la qualité du sol.",
    })
    remarques = [t for t in (complements.get("eau"), complements.get("texture")) if t]
    return {
        "titre": "Diagnostic de la parcelle",
        "constats": constats,
        "remarques": remarques,
        "inconnus": [c["libelle"] for c in constats if c["inconnu"]],
    }


def _section_d(evaluations: Sequence[Mapping[str, Any]], noms: Mapping[str, str]) -> dict:
    cultures = []
    for ev in evaluations:
        r = ev["resultat"]
        facteurs = []
        for f in r.get("facteurs") or []:
            effet = effet_facteur(f)
            facteurs.append({
                "facteur": f["nom"],
                "libelle": FACTEURS.get(f["nom"], (f["nom"], ""))[0],
                "valeur": formater_valeur(f["nom"], f.get("valeur")),
                "statut": f["statut"],
                "effet": effet,
                "effet_libelle": LIBELLE_EFFET[effet],
                "au_mieux": POTENTIEL[f["plafond"]],
                "au_pire": POTENTIEL[f["plancher"]],
                "seuil_experimental": not f.get("seuil_valide", False),
            })
        libelle = lambda noms_f: [FACTEURS.get(n, (n, ""))[0] for n in noms_f]  # noqa: E731
        cultures.append({
            "culture": ev["culture"],
            "nom": noms.get(ev["culture"], ev["culture"]),
            "verdict": verdict_culture(r),
            "au_mieux": POTENTIEL[r["plafond"]],
            "au_pire": POTENTIEL[r["plancher"]],
            "facteurs": facteurs,
            "facteurs_limitants": libelle(r.get("facteurs_limitants") or []),
            "facteurs_incertains": libelle(r.get("facteurs_incertains") or []),
            "risques": [{"niveau": x.get("niveau"), "message": x.get("message")} for x in r.get("risques") or []],
            "verifications": verifications(r.get("facteurs_incertains") or [], r.get("risques") or []),
            "seuils_experimentaux": bool(r.get("seuils_non_valides")),
            "evaluation_id": ev.get("id"),
        })
    return {"titre": "Compatibilité des cultures", "avertissement": AVERTISSEMENT_SEUILS, "cultures": cultures}


def _section_e(b: Mapping[str, Any], c: Mapping[str, Any], d: Mapping[str, Any]) -> dict:
    plutot = [cu["nom"] for cu in d["cultures"] if ORDRE_POTENTIEL[cu["au_pire"]] <= ORDRE["S2"]]
    difficiles = [cu["nom"] for cu in d["cultures"] if ORDRE_POTENTIEL[cu["au_mieux"]] >= ORDRE["S3"]]
    incertaines = [cu["nom"] for cu in d["cultures"] if cu["nom"] not in plutot and cu["nom"] not in difficiles]
    phrases = [
        f"Score AgriScore {b['score']:g}/100 ({b['appreciation']}), fiabilité {b['fiabilite']:g} %."
        if b.get("score") is not None else "Score AgriScore indisponible.",
    ]
    if plutot:
        phrases.append("Cultures dont les conditions restent au moins « favorables avec contraintes », même au pire : "
                       + ", ".join(plutot) + ".")
    if difficiles:
        phrases.append("Cultures pour lesquelles le terrain reste peu favorable ou défavorable, même au mieux : "
                       + ", ".join(difficiles) + ".")
    if incertaines:
        phrases.append("Cultures pour lesquelles les données ne permettent pas de trancher : "
                       + ", ".join(incertaines) + ".")
    etapes: dict[str, dict] = {}
    for cu in d["cultures"]:
        for v in cu["verifications"]:
            etapes.setdefault(v["cle"], {"titre": v["titre"], "detail": v["detail"]})
    return {
        "titre": "Conclusion",
        "synthese": phrases,
        "points_forts": list(b.get("facteurs_favorables") or []),
        "points_attention": list(b.get("facteurs_limitants") or []),
        "donnees_a_completer": list(c.get("inconnus") or []) + list(b.get("donnees_manquantes") or []),
        "prochaines_etapes": list(etapes.values()),
        "avertissement": AVERTISSEMENT_FINAL,
    }


ORDRE_POTENTIEL = {POTENTIEL[k]: v for k, v in ORDRE.items()}


def generer_rapport(
    *,
    annonce: Mapping[str, Any],
    profil: Mapping[str, Any],
    passeport: Mapping[str, Any],
    evaluations: Sequence[Mapping[str, Any]],
    noms_cultures: Mapping[str, str],
    provenance: Mapping[str, Any],
) -> dict:
    """Assemble le rapport. ``evaluations`` : ``[{"id", "culture", "resultat"}]``
    (un seul lot, même données). Lève ``ValueError`` si les évaluations ne
    reposent pas toutes sur les mêmes données d'entrée."""
    donnees = _observations_v2(evaluations)
    for ev in evaluations:
        if (ev["resultat"].get("donnees_utilisees") or {}) != donnees:
            raise ValueError("évaluations sur des données différentes : rapport refusé")
    a = _section_a(annonce, profil)
    b = _section_b(passeport)
    c = _section_c(profil, passeport, donnees)
    d = _section_d(evaluations, noms_cultures)
    e = _section_e(b, c, d)
    contenu = {
        "version": VERSION_RAPPORT,
        "demonstration": True,
        "mention": MENTION_FICTIVE,
        "sections": {"A": a, "B": b, "C": c, "D": d, "E": e},
        "provenance": dict(provenance),
    }
    return contenu
