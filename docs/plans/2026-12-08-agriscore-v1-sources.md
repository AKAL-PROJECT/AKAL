# AgriScore v1 — sources de données (2026-12-08)

Contrainte : budget 0 MAD. Aucun abonnement, aucune API payante, aucun achat de
données, aucune licence interdisant l'usage commercial, pas de Google Earth Engine
en production. Toute valeur collectée est une **estimation** (modèle ou raster) et
non une mesure sur la parcelle.

## Sources retenues (`AGENTS_DEFAUT`)

| Dimension | Agent | Source | Résolution | Licence | Confiance nominale |
|---|---|---|---|---|---|
| Sol | `AgentSolPrioritaire` | iSDAsoil v1, puis SoilGrids 2.0 en secours | 30 m / 250 m | CC BY 4.0 (les deux) | 0.6 / 0.7 (source effective notée dans le résultat) |
| Climat | `AgentClimatChirps` | CHIRPS v3, normale 1991–2020 (moyenne + coefficient de variation) | 0,05° ≈ 5 km | Domaine public / CC BY 4.0, doi:10.15780/G2JQ0P | 0.85 × couverture des années |
| Végétation | `AgentNdviReel` (inchangé) | Sentinel-2 via Copernicus Data Space | 10 m | Données Copernicus libres ; compte CDSE gratuit | jusqu'à 0.9 |
| Relief | `AgentTopoCopernicus` | Copernicus DEM GLO-30, fichiers COG AWS Open Data | 30 m | Licence Copernicus DEM, usage commercial autorisé avec attribution | 0.9 |
| Accès | `AgentAccesOSM` | Routes OSM (extrait Geofabrik Maroc) importées dans PostGIS | vecteur | ODbL (attribution « © contributeurs OpenStreetMap ») | 0.75 |

Attributions à afficher :

- CHIRPS : Funk et al., Climate Hazards Center, UCSB.
- Copernicus DEM : « © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA ».
- iSDAsoil : iSDA.
- SoilGrids : ISRIC.
- OSM : « © contributeurs OpenStreetMap ».

Mise à jour des routes : `python manage.py importer_routes_osm`. La commande télécharge l'extrait, lance `ogr2ogr` dans une table temporaire, puis remplace la table de référence en une seule transaction. Chaque import est tracé dans `ImportRoutesOSM`.

Les poids (25/20/20/20/15) et les fonctions de score v1 ne changent pas. Les agents v1 précédents (Open-Meteo, OSRM, OpenTopography) restent dans le code mais ne sont plus utilisés par défaut.

## Sources écartées

| Source | Raison |
|---|---|
| Open-Meteo (ERA5, GLO-90) | Offre gratuite réservée à un usage non commercial ; l'usage commercial exige un abonnement. |
| Serveur de démonstration OSRM | Usage non commercial, sans garantie. |
| overpass-api.de | Demande aux utilisateurs commerciaux d'héberger leur propre instance ; saturé (502) lors du test. |
| Instance Overpass Private.coffee | Usage commercial permis, mais en panne lors du test. |
| Overpass maps.mail.ru | Conditions d'usage introuvables. |
| NASA POWER | Fonctionne, mais aucune licence explicite trouvée : non retenu par prudence. |
| API REST SoilGrids | Suspendue côté ISRIC ; le service WCS n'est pas implémenté. L'agent existant reste en second rang mais échoue tant que l'API est suspendue : en pratique, iSDAsoil est la seule source de sol. |
| GSASmap, GAEZ (FAO) | Licences non commerciales. |
| Google Earth Engine | L'usage commercial exige une licence payante. |

## Données manquantes

- Une dimension indisponible ne fait plus monter le score en silence.
  - `score_global` reste identique : même formule, mêmes poids, historique non modifié.
  - Le passeport ajoute `score_provisoire`, `score_plancher` et `score_plafond`. La dimension manquante y reprend son poids nominal avec une note de 0, puis de 100.
- `potentiel_agronomique` donne un sous-score sur le sol, le climat et le relief seulement.
  - Il reprend les mêmes poids, renormalisés.
  - Le NDVI (état actuel de la végétation) et l'accès sont présentés à part dans `lecture_dimensions`.

## Limites connues

- NDVI : `CDSE_CLIENT_ID` et `CDSE_CLIENT_SECRET` ne sont pas renseignés. La dimension est donc indisponible partout, et les passeports réels sont provisoires (fourchette affichée) tant qu'un compte CDSE gratuit n'est pas configuré.
- CHIRPS : une trentaine de lectures distantes (≈ 4 s chacune, 10 en parallèle) à froid. Le résultat est ensuite mis en cache longtemps.
- iSDAsoil est entraîné surtout sur des échantillons subsahariens ; sa qualité au Maroc n'est pas documentée.
