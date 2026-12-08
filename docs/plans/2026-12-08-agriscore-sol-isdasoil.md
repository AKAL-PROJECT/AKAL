# AgriScore v2 — sol iSDAsoil (2026-12-08)

## Pourquoi

Sur la plupart des annonces, l'évaluation v2 affichait « Ce qui empêche de
conclure : profondeur de terre cultivable, type de sol, salinité du sol, pH
(inconnus) ». Deux causes :

- la profondeur et la salinité n'avaient aucune source ;
- le type de sol et le pH venaient seulement de l'API REST de SoilGrids, que
  l'ISRIC a suspendue.

## Ce qui change

Nouvel agent `agriscore/agents/sol_isda.py` (`AgentSolIsda`). Il lit trois
couches iSDAsoil (Hengl et al., 2021, maille 30 m, CC BY 4.0), sans API :

| Facteur v2 | Couche iSDAsoil | Traitement |
|---|---|---|
| `ph_eau` | `ph`, bande 1 (0–20 cm), écart-type bande 3 | valeur ÷ 10 |
| `texture_sol` | `texture_class`, bande 1 (0–20 cm) | 12 classes USDA → 4 catégories du moteur (HYPOTHÈSE à valider) |
| `profondeur_sol_cm` | `bedrock_depth`, bande 1, écart-type bande 2 | cm ; 200 = « au moins 200 » |

Dans la collecte v2 (`agriscore_v2/collecte.py`), iSDAsoil passe en premier
et SoilGrids reste en secours pour le pH et la texture. L'écart-type publié
par iSDAsoil devient l'incertitude de l'observation (± 1 écart-type) ; le
moteur garde la plus large de cette marge et de la marge du statut
« estimé ». Les valeurs restent au statut « estimé ».

Ce qui ne change pas : la salinité n'a toujours aucune source. Elle reste
inconnue et continue d'empêcher de conclure tant qu'aucune analyse n'est
fournie, ou tant que son rôle dans les profils n'est pas revu avec un
agronome (risque seulement en culture pluviale).

## Mise en route

Le réglage `AGRISCORE_ISDASOIL_RACINE` (`.env`, transmis par
`docker-compose.yml`) accepte deux valeurs.

1. **Démarrage rapide, sans téléchargement** :
   `AGRISCORE_ISDASOIL_RACINE=https://isdasoil.s3.amazonaws.com/soil_data`.
   GDAL lit à distance seulement les morceaux utiles des fichiers
   (`/vsicurl/`). Le serveur doit avoir accès à Internet.
2. **Recommandé en production** : extraire le Maroc une fois, puis pointer
   vers ce dossier.

   ```bash
   # dans le conteneur backend (GDAL y est installé), sur un volume persistant
   bash scripts/isdasoil_maroc.sh /data/isdasoil
   # tester d'abord sur une petite emprise :
   ISDASOIL_BBOX="-7.5 34.5 -4.5 33.0" bash scripts/isdasoil_maroc.sh /tmp/isda-test
   ```

   Le script affiche, pour chaque fichier, le système de coordonnées, les
   bandes et la valeur sans donnée : vérifier que l'ordre des bandes
   correspond à celui attendu par l'agent.

Réglage vide : l'agent est « non configuré », rien n'est appelé, et
SoilGrids reste la seule source de sol (comportement d'avant).

## Vérifier sur une vraie parcelle

```bash
python manage.py shell -c "from agriscore.agents.sol_isda import AgentSolIsda; print(AgentSolIsda().collecter(33.95, -6.6))"
```

Comparer ensuite trois points avec la carte iSDAsoil d'Earth Engine
(`ISDASOIL/Africa/v1/ph`, `texture_class`, `bedrock_depth`).

## Limites

- Prédictions d'un modèle, pas des analyses ; qualité au Maroc non
  documentée (échantillons d'entraînement surtout subsahariens).
- `bedrock_depth` est la profondeur jusqu'à la roche, pas exactement la
  profondeur cultivable. Les affleurements rocheux sont masqués : un pixel
  sans donnée reste inconnu et une note le signale.
- La division par 10 de l'écart-type du pH est une inférence, à confirmer
  dans `ph.json`.
- La correspondance des textures USDA vers les 4 catégories est une
  hypothèse (décision d'agronome n° 3 de la spécification v2).
- Pas de cache Redis pour cet agent : la clé de cache de la classe de base
  ne dépend que de la dimension « sol » et entrerait en collision avec
  SoilGrids.

## Tests

- `agriscore/test_sol_isda.py` : 21 tests, dont la lecture GDAL réelle de
  petits GeoTIFF en EPSG:3857 (sautés si GDAL est absent).
- `agriscore_v2/tests.py` : collecte avec iSDAsoil prioritaire, SoilGrids en
  secours, affleurement signalé sans valeur inventée, référentiel à jour.
