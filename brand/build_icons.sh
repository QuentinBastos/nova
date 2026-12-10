#!/usr/bin/env bash
# Régénère toutes les icônes de Nova depuis les SVG de brand/ (rendu par Chrome sans interface).
#   ./brand/build_icons.sh
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"
CH="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

render() { # svg sortie taille
  printf '<html><body style="margin:0;background:transparent"><img src="file://%s/%s" width="%s" height="%s"></body></html>' \
    "$PWD" "$1" "$3" "$3" > "$TMP/r.html"
  "$CH" --headless=new --disable-gpu --hide-scrollbars --default-background-color=00000000 \
    --window-size="$3,$3" --screenshot="$2" "file://$TMP/r.html" >/dev/null 2>&1
}

# macOS : AppIcon.icns
SET="$TMP/AppIcon.iconset"; mkdir -p "$SET"
for s in 16 32 128 256 512; do
  render nova-icon.svg "$SET/icon_${s}x${s}.png" "$s"
  render nova-icon.svg "$SET/icon_${s}x${s}@2x.png" "$((s * 2))"
done
iconutil -c icns "$SET" -o "$REPO/macos_app/AppIcon.icns"

# Barre des menus (images « template » : macOS les teinte en clair/sombre)
render nova-menubar.svg "$REPO/macos_app/MenubarTemplate.png" 18
render nova-menubar.svg "$REPO/macos_app/MenubarTemplate@2x.png" 36
render nova-menubar-studio.svg "$REPO/macos_app/MenubarStudioTemplate.png" 18
render nova-menubar-studio.svg "$REPO/macos_app/MenubarStudioTemplate@2x.png" 36

# Studio (appli web : ordinateurs et téléphones)
ICONS="$REPO/livekit_app/public/icons"
render nova-icon.svg "$ICONS/jarvis-192.png" 192
render nova-icon.svg "$ICONS/jarvis-512.png" 512
render nova-maskable.svg "$ICONS/jarvis-maskable-512.png" 512
render nova-maskable.svg "$ICONS/apple-touch-icon.png" 180
render nova-favicon.svg "$REPO/livekit_app/app/icon.png" 192
cp nova-mark.svg "$ICONS/jarvis-mark.svg"
echo "icônes régénérées"
