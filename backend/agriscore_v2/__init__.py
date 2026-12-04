"""
Intégration Django EXPÉRIMENTALE d'AgriScore v2.

Le moteur reste du Python pur dans ``agriscore/v2/`` (aucun import Django).
Cette app n'ajoute que la persistance des évaluations, le service qui
construit l'entrée du moteur à partir des données réelles, et un endpoint
interne, désactivé par défaut (settings.AGRISCORE_V2_ACTIF).

La v1 (app ``agriscore``) n'est ni importée pour son calcul, ni modifiée.
"""
