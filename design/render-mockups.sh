#!/usr/bin/env bash
# Render every mockup HTML page to a PNG preview for quick eyeballing on screen.
#
# Output goes to design/previews/<page>.png at a phone-width (480px) viewport.
# Run it after editing any mockup to refresh the whole set:
#
#     bash design/render-mockups.sh
#
# Requires Google Chrome (headless). Previews are generated artifacts, not source
# (see .gitignore) — regenerate any time.

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/web/static/mockups"
OUT="$ROOT/design/previews"
mkdir -p "$OUT"

CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ ! -x "$CHROME" ]; then
  echo "Chrome not found at: $CHROME" >&2
  exit 1
fi

for html in "$SRC"/*.html; do
  name="$(basename "$html" .html)"
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars \
    --window-size=480,1150 --screenshot="$OUT/$name.png" \
    "file://$html" >/dev/null 2>&1
  echo "→ design/previews/$name.png"
done

# Extra state: the grid's leave-type sheet, opened via the #menu anchor.
"$CHROME" --headless=new --disable-gpu --hide-scrollbars \
  --window-size=480,1150 --screenshot="$OUT/generate-off-grid-menu.png" \
  "file://$SRC/generate-off-grid.html#menu" >/dev/null 2>&1
echo "→ design/previews/generate-off-grid-menu.png"

echo "Done. Open the design/previews/ folder to view them."
