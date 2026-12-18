#!/bin/bash
# Construit CompanyStatusBot.app (macOS, arm64) — à relancer depuis ce dossier
# après toute modification de app.py / bot.py / templates / desktop_launcher.py.
#
# Prérequis : Python 3.14 (homebrew) disponible en /opt/homebrew/bin/python3.14.
# Le binaire Chromium de Playwright (~376 Mo) est téléchargé une seule fois dans
# ./pw-browsers et réutilisé aux builds suivants (il n'est jamais recommis dans git).
set -euo pipefail
cd "$(dirname "$0")"

VENV=.build_venv
APP_NAME="CompanyStatusBot"

if [ ! -d "$VENV" ]; then
    echo "→ Création de l'environnement de build ($VENV)..."
    /opt/homebrew/bin/python3.14 -m venv "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip --quiet
    "$VENV/bin/python" -m pip install --quiet flask playwright pywebview pyinstaller
fi

if [ ! -d pw-browsers/chromium-1254 ]; then
    echo "→ Téléchargement de Chromium (une seule fois, ~376 Mo)..."
    PLAYWRIGHT_BROWSERS_PATH="$(pwd)/pw-browsers" "$VENV/bin/python" -m playwright install chromium
    # On ne garde que le Chromium "headed" : le bot ne tourne jamais en headless.
    rm -rf pw-browsers/chromium_headless_shell-* pw-browsers/ffmpeg-*
fi

echo "→ Build PyInstaller..."
rm -rf build dist "${APP_NAME}.spec"
"$VENV/bin/pyinstaller" --noconfirm --windowed --name "$APP_NAME" \
    --add-data "templates:templates" \
    desktop_launcher.py

echo "→ Intégration de Chromium dans le bundle..."
cp -R pw-browsers "dist/${APP_NAME}.app/Contents/Resources/pw-browsers"
ln -s "../Resources/pw-browsers" "dist/${APP_NAME}.app/Contents/Frameworks/pw-browsers"

echo "→ Signature ad-hoc du bundle complet (nécessaire à cause de Chromium imbriqué)..."
codesign --force --deep -s - "dist/${APP_NAME}.app"
codesign --verify --deep --strict "dist/${APP_NAME}.app"

echo ""
echo "✓ Build terminé → dist/${APP_NAME}.app"
echo "  Taille : $(du -sh "dist/${APP_NAME}.app" | cut -f1)"
echo ""
echo "  Pour distribuer : (cd dist && zip -r -y ../${APP_NAME}.zip ${APP_NAME}.app)"
echo "  (au premier lancement sur une autre machine : clic droit → Ouvrir, à cause de Gatekeeper)"
