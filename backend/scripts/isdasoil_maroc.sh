#!/usr/bin/env bash
# Extrait iSDAsoil sur le Maroc pour l'agent sol d'AgriScore
# (agriscore/agents/sol_isda.py) : pH, classe de texture, profondeur
# jusqu'à la roche. Données CC BY 4.0, bucket public, sans compte.
#
# Usage (GDAL >= 3.1 requis ; l'image Docker du backend l'a) :
#   bash scripts/isdasoil_maroc.sh /chemin/vers/isdasoil
#   ISDASOIL_BBOX="-7.5 34.5 -4.5 33.0" bash scripts/isdasoil_maroc.sh /tmp/isda-test
#
# Puis : AGRISCORE_ISDASOIL_RACINE=/chemin/vers/isdasoil
#
# Emprise par défaut (ouest nord est sud, degrés WGS84) : le Maroc
# agricole, du Rif au Souss et à l'Oriental. Les fichiers d'origine
# couvrent toute l'Afrique : seul le morceau demandé est téléchargé, mais
# il peut peser plusieurs Go. Tester d'abord avec une petite emprise.
set -euo pipefail

DEST="${1:?Indiquer le dossier de destination}"
BBOX="${ISDASOIL_BBOX:--13.2 35.95 -1.0 27.6}"
SOURCE="https://isdasoil.s3.amazonaws.com/soil_data"

# Évite à GDAL de lister le bucket à chaque ouverture.
export GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR
export CPL_VSIL_CURL_ALLOWED_EXTENSIONS=.tif

for COUCHE in ph texture_class bedrock_depth; do
  mkdir -p "$DEST/$COUCHE"
  echo "== $COUCHE"
  # shellcheck disable=SC2086  # BBOX doit être découpé en 4 nombres
  gdal_translate -of COG -co COMPRESS=DEFLATE -co BIGTIFF=IF_SAFER \
    -projwin $BBOX -projwin_srs EPSG:4326 \
    "/vsicurl/$SOURCE/$COUCHE/$COUCHE.tif" "$DEST/$COUCHE/$COUCHE.tif"
  # À contrôler : système de coordonnées, nombre et ordre des bandes, valeur
  # sans donnée. L'agent attend pour ph : bande 1 = moyenne 0-20 cm,
  # bande 3 = écart-type 0-20 cm ; pour bedrock_depth : 1 = moyenne,
  # 2 = écart-type ; pour texture_class : 1 = classe 0-20 cm.
  gdalinfo "$DEST/$COUCHE/$COUCHE.tif" \
    | grep -E "^(Size is|Band [0-9])|Description|NoData|ID\[\"EPSG\"" || true
done

echo "Terminé. Renseigner AGRISCORE_ISDASOIL_RACINE=$DEST"
