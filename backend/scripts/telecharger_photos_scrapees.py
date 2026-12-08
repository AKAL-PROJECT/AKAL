#!/usr/bin/env python3
"""
Télécharge les photos des annonces scrapées listées par
`manage.py completer_photos_scrapees --exporter`, avec un vrai navigateur.

À lancer sur un poste AVEC écran (pas dans Docker) : content.avito.ma est
derrière un challenge Cloudflare qui bloque les clients HTTP simples et
Chromium en mode headless (cf. import_scraped_data, audit du 2026-08-13) —
seul un Chromium visible passe. Indépendant de Django : seul Playwright est
requis.

    pip install playwright==1.63.0 && playwright install chromium
    python3 backend/scripts/telecharger_photos_scrapees.py manquantes.json photos/

Résultat : photos/<source>/<source_id>/01.jpg, 02.webp… à rattacher ensuite
avec `manage.py completer_photos_scrapees --dossier`. Relançable : une photo
déjà présente sur disque n'est pas retéléchargée.
"""
import argparse
import json
import sys
import time
from pathlib import Path

TAILLE_MIN = 2000  # octets — en dessous : placeholder ou page d'erreur
EXTENSIONS = {
    'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'image/avif': '.avif',
}
REFERERS = {'avito': 'https://www.avito.ma/', 'mubawab': 'https://www.mubawab.ma/'}


def deja_present(base: Path) -> bool:
    return base.parent.is_dir() and any(base.parent.glob(base.name + '.*'))


def telecharger(page, url, referer):
    """(octets, extension) ou (None, None). Un second essai après une pause
    laisse le temps au challenge Cloudflare de se résoudre."""
    for essai in range(2):
        try:
            reponse = page.goto(url, referer=referer, timeout=20000)
            if reponse is not None and reponse.ok:
                ctype = (reponse.headers.get('content-type') or '').split(';')[0].strip()
                corps = reponse.body()
                if ctype in EXTENSIONS and len(corps) >= TAILLE_MIN:
                    return corps, EXTENSIONS[ctype]
        except Exception as exc:  # timeout, navigation interrompue...
            if essai == 1:
                print(f"  échec {url} : {exc}", file=sys.stderr)
        time.sleep(3)
    return None, None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('liste', help="JSON produit par completer_photos_scrapees --exporter")
    ap.add_argument('dossier', help="Dossier de destination")
    ap.add_argument('--pause', type=float, default=0.5, help="Pause entre deux photos (s)")
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit("Playwright absent : pip install playwright==1.63.0 && playwright install chromium")

    annonces = json.loads(Path(args.liste).read_text(encoding='utf-8'))
    dest = Path(args.dossier)
    total = sum(len(a['images']) for a in annonces)
    print(f"{total} photos pour {len(annonces)} annonces -> {dest}/")

    ok = echecs = deja = n = 0
    with sync_playwright() as p:
        navigateur = p.chromium.launch(headless=False)  # headless => 403 Cloudflare
        page = navigateur.new_page()
        for a in annonces:
            for i, url in enumerate(a['images'], 1):
                n += 1
                base = dest / a['source'] / str(a['source_id']) / f"{i:02d}"
                if deja_present(base):
                    deja += 1
                    continue
                octets, ext = telecharger(page, url, REFERERS.get(a['source']))
                if octets is None:
                    echecs += 1
                else:
                    base.parent.mkdir(parents=True, exist_ok=True)
                    base.with_suffix(ext).write_bytes(octets)
                    ok += 1
                if n % 50 == 0:
                    print(f"  {n}/{total} (ok {ok}, échecs {echecs})")
                time.sleep(args.pause)
        navigateur.close()

    print(f"Terminé : {ok} téléchargées, {deja} déjà présentes, {echecs} échecs.")


if __name__ == '__main__':
    main()
