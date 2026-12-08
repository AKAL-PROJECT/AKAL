"""
Management command : importer_routes_osm

Charge les routes carrossables d'un extrait OpenStreetMap du Maroc dans la
table ``agriscore_routeosm`` (agent accès de l'AgriScore v1).

Source par défaut : https://download.geofabrik.de/africa/morocco-latest.osm.pbf
(gratuit, données OSM sous licence ODbL : attribution « © contributeurs
OpenStreetMap » obligatoire, usage commercial permis). Le fichier est
téléchargé une fois dans ``--dossier`` puis lu avec ``ogr2ogr`` (GDAL, pilote
OSM) vers une table temporaire, filtrée puis recopiée : la table de référence
est remplacée en une transaction (jamais vide pour les lecteurs).

    python manage.py importer_routes_osm
    python manage.py importer_routes_osm --fichier /data/osm/morocco-latest.osm.pbf
"""

import subprocess
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from agriscore.models import ImportRoutesOSM

URL_DEFAUT = "https://download.geofabrik.de/africa/morocco-latest.osm.pbf"
#: Routes carrossables, mêmes classes qu'un profil « voiture » d'OSRM
#: (pistes ``track`` et chemins exclus).
CLASSES = (
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street", "service",
)
TABLE_TEMP = "agriscore_routeosm_import"


class Command(BaseCommand):
    help = "Importe les routes carrossables d'un extrait OSM (Geofabrik) pour l'agent accès."

    def add_arguments(self, parser):
        parser.add_argument('--fichier', help="Extrait .osm.pbf déjà téléchargé.")
        parser.add_argument('--dossier', default='/tmp/osm', help="Dossier de téléchargement.")
        parser.add_argument('--url', default=URL_DEFAUT)

    def handle(self, *args, **options):
        fichier = Path(options['fichier']) if options['fichier'] else self._telecharger(options)
        if not fichier.exists():
            raise CommandError(f"Fichier introuvable : {fichier}")

        db = settings.DATABASES['default']
        pg = (f"PG:host={db.get('HOST') or 'localhost'} port={db.get('PORT') or 5432} "
              f"dbname={db['NAME']} user={db['USER']} password={db.get('PASSWORD', '')}")
        filtre = "highway IN (" + ",".join(f"'{c}'" for c in CLASSES) + ")"
        self.stdout.write(f"Lecture de {fichier.name} avec ogr2ogr…")
        cmd = [
            "ogr2ogr", "-f", "PostgreSQL", pg, str(fichier), "lines",
            "-nln", TABLE_TEMP, "-overwrite", "-nlt", "LINESTRING", "-t_srs", "EPSG:4326",
            "-where", filtre, "-select", "osm_id,highway",
            "-lco", "GEOMETRY_NAME=geom", "-lco", "SPATIAL_INDEX=NONE", "-gt", "65536",
            "--config", "OSM_USE_CUSTOM_INDEXING", "NO", "--config", "PG_USE_COPY", "YES",
        ]
        resultat = subprocess.run(cmd, capture_output=True, text=True)
        if resultat.returncode != 0:
            raise CommandError(f"ogr2ogr a échoué : {resultat.stderr[-2000:]}")

        with transaction.atomic(), connection.cursor() as cur:
            cur.execute("DELETE FROM agriscore_routeosm")
            cur.execute(
                f"INSERT INTO agriscore_routeosm (osm_id, highway, geom) "
                f"SELECT osm_id::bigint, highway, geom FROM {TABLE_TEMP} "
                f"WHERE osm_id ~ '^[0-9]+$' AND geom IS NOT NULL"
            )
            n = cur.rowcount
            cur.execute(f"DROP TABLE IF EXISTS {TABLE_TEMP}")
            if n == 0:
                raise CommandError("Aucun tronçon importé : la table de référence est conservée.")
            ImportRoutesOSM.objects.create(
                fichier=fichier.name, date_donnees=self._date(fichier), nb_troncons=n,
            )
        with connection.cursor() as cur:
            cur.execute("ANALYZE agriscore_routeosm")
        self.stdout.write(self.style.SUCCESS(f"{n} tronçons de route importés."))

    def _telecharger(self, options) -> Path:
        dossier = Path(options['dossier'])
        dossier.mkdir(parents=True, exist_ok=True)
        cible = dossier / options['url'].rsplit('/', 1)[-1]
        if not cible.exists():
            self.stdout.write(f"Téléchargement de {options['url']}…")
            requete = urllib.request.Request(options['url'], headers={'User-Agent': 'akal-agriscore/1.0'})
            with urllib.request.urlopen(requete, timeout=600) as r, open(cible, 'wb') as f:
                while bloc := r.read(1 << 20):
                    f.write(bloc)
        return cible

    @staticmethod
    def _date(fichier: Path) -> str:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(fichier.stat().st_mtime, tz=timezone.utc).date().isoformat()
