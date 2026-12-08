"""
Point d'entrée applicatif du pipeline AgriScore.

Choisit le jeu d'agents selon le flag admin ``ConfigurationAgriScore.actif``
et les poids selon ``ConfigurationAgriScore.poids_nominaux()``, puis délègue
à l'orchestrateur. C'est le seul module du pipeline qui touche à l'ORM (via
la config) — le reste (agents, scoring, agrégation, interprétation,
orchestrateur) est du Python pur.
"""

from __future__ import annotations

from agriscore.agents import AGENTS_DEFAUT, AGENTS_SIMULES, agents_synthetiques
from agriscore.models import ConfigurationAgriScore
from agriscore.orchestrateur import generer_passeport


def passeport_parcelle(lat: float, lon: float) -> dict:
    """Passeport JSON pour un couple ``(lat, lon)``.

    ``ConfigurationAgriScore.actif`` décoché ⇒ agents simulés : aucune API
    externe n'est appelée (interrupteur de secours façon modération). Les
    poids des 5 dimensions sont ceux de la configuration admin (2026-09-11,
    pondérations configurables sans redéploiement) — repli sur les poids
    nominaux d'origine si la config est illisible, cf.
    ConfigurationAgriScore.poids_nominaux().
    """
    actif = ConfigurationAgriScore.pipeline_actif()
    agents = AGENTS_DEFAUT if actif else AGENTS_SIMULES
    poids_nominaux = ConfigurationAgriScore.poids_nominaux()
    return generer_passeport(lat, lon, agents=agents, poids_nominaux=poids_nominaux)


AVERTISSEMENT_DEMO = (
    "Parcelle de démonstration : toutes les données sont fictives (aucune mesure, "
    "aucune donnée iSDAsoil ni satellitaire). Score calculé par les fonctions "
    "habituelles de l'AgriScore sur ces valeurs inventées."
)


def passeport_demo(parcelle) -> dict:
    """Passeport d'une parcelle de démonstration : agents SYNTHÉTIQUES uniquement.

    Mêmes fonctions de score et d'agrégation, mêmes poids (configuration
    admin) que pour toute parcelle ; les valeurs viennent de
    ``parcelle.metadata['synthetic_demo']['v1']`` (profil versionné). Aucun
    appel réseau : la vérification ``is_demo`` est faite ici aussi, pour que
    cette fonction ne puisse jamais servir à une parcelle réelle.
    """
    if not getattr(parcelle, "is_demo", False):
        raise ValueError("passeport_demo réservé aux parcelles de démonstration")
    observations = ((parcelle.metadata or {}).get("synthetic_demo") or {}).get("v1") or {}
    lat = parcelle.latitude if parcelle.latitude is not None else 0.0
    lon = parcelle.longitude if parcelle.longitude is not None else 0.0
    passeport = generer_passeport(
        lat, lon,
        agents=agents_synthetiques(observations),
        poids_nominaux=ConfigurationAgriScore.poids_nominaux(),
    )
    passeport["parcelle_id"] = str(parcelle.id)
    passeport["demo"] = True
    passeport["avertissement"] = " ".join(filter(None, [AVERTISSEMENT_DEMO, passeport.get("avertissement")]))
    return passeport
