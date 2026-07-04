#!/usr/bin/env bash
# Render the app icon (web/static/icons/icon.svg) to the PNG sizes the PWA needs:
# the 192/512 manifest icons and the 180px Apple touch icon. Reuses the same
# headless-Chrome approach as design/render-mockups.sh — no extra dependency.
# Re-run after editing icon.svg:
#
#     bash design/render-icons.sh
#
# Unlike the gitignored mockup previews, these PNGs are committed assets — the
# live app links them from the manifest and the <head>.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SVG="$ROOT/web/static/icons/icon.svg"
OUT="$ROOT/web/static/icons"

CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ ! -x "$CHROME" ]; then
  echo "Chrome not found at: $CHROME" >&2
  exit 1
fi

# Headless Chrome enforces a ~500px minimum window width, so sizes below 500
# can't be screenshotted directly any more (the layout viewport stays 500 wide
# and the small screenshot crops it). Render once at 512, then downscale with
# sips (ships with macOS).
render_512() { # render_512 <outfile>
  local out="$1"
  local dir
  dir="$(mktemp -d)"
  # Wrap the SVG so it fills a square viewport exactly, then screenshot it.
  {
    printf '<!doctype html><meta charset="utf-8">'
    printf '<style>html,body{margin:0;padding:0}svg{display:block;width:100vw;height:100vh}</style>'
    cat "$SVG"
  } >"$dir/icon.html"
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars \
    --force-device-scale-factor=1 --window-size=512,512 \
    --screenshot="$out" "file://$dir/icon.html" >/dev/null 2>&1
  rm -rf "$dir"
  echo "→ ${out#"$ROOT"/}  (512x512)"
}

downscale() { # downscale <size> <outfile>
  local size="$1" out="$2"
  cp "$OUT/icon-512.png" "$out"
  sips -z "$size" "$size" "$out" >/dev/null
  echo "→ ${out#"$ROOT"/}  (${size}x${size})"
}

render_512 "$OUT/icon-512.png"
downscale 192 "$OUT/icon-192.png"
downscale 180 "$OUT/apple-touch-icon.png"

echo "Done."
