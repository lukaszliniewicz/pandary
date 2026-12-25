#!/usr/bin/env bash
set -euo pipefail

script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
repo_root=$(CDPATH='' cd -- "$script_dir/.." && pwd)
master="$repo_root/assets/brand/pandary-logo.png"
web_static="$repo_root/apps/web/static"
android_res="$repo_root/apps/android/app/src/main/res"
brand_color="#7858A6"

if ! command -v magick >/dev/null 2>&1; then
  echo "generate-brand-assets: ImageMagick 7 (magick) is required" >&2
  exit 1
fi

if [[ ! -f "$master" ]]; then
  echo "generate-brand-assets: missing canonical master: $master" >&2
  exit 1
fi

mkdir -p "$web_static/brand"

# Canonical web assets. The square app icon is also the high-quality source for the
# small favicon and opaque Apple touch icon derivatives.
magick "$master" \
  -filter Lanczos -resize 512x512 -strip \
  -define png:compression-level=9 \
  "$web_static/brand/pandary-logo-512.png"
magick "$master" \
  -filter Lanczos -resize 96x96 -strip \
  -define png:compression-level=9 \
  "$web_static/brand/pandary-logo-96.png"
magick -size 512x512 "xc:$brand_color" \
  \( "$master" -filter Lanczos -resize 420x420 \) \
  -gravity center -composite -strip \
  -define png:compression-level=9 \
  "$web_static/brand/pandary-app-icon-512.png"
magick "$web_static/brand/pandary-app-icon-512.png" \
  -filter Lanczos -resize 192x192 -strip \
  -define png:compression-level=9 \
  "$web_static/brand/pandary-app-icon-192.png"

for size in 16 32 48; do
  magick "$web_static/brand/pandary-app-icon-512.png" \
    -filter Lanczos -resize "${size}x${size}" -strip \
    -define png:compression-level=9 \
    "$web_static/favicon-${size}.png"
done
magick \
  "$web_static/favicon-16.png" \
  "$web_static/favicon-32.png" \
  "$web_static/favicon-48.png" \
  "$web_static/favicon.ico"
magick "$web_static/brand/pandary-app-icon-512.png" \
  -filter Lanczos -resize 180x180 -strip \
  -define png:compression-level=9 \
  "$web_static/apple-touch-icon.png"

# Android themed icons use only the black artwork as their opacity mask. Multiplying
# by the master alpha prevents the removed corner background from becoming visible.
magick "$master" \
  -channel A -fx 'a*(1-(r+g+b)/3)' +channel \
  -fill white -colorize 100 -strip \
  -define png:compression-level=9 \
  "$repo_root/assets/brand/pandary-logo-monochrome.png"
magick "$repo_root/assets/brand/pandary-logo-monochrome.png" \
  \( -size 1254x1254 xc:none -fill white -draw 'circle 627,627 627,17' \) \
  -compose DstIn -composite -strip \
  -define png:compression-level=9 \
  "$repo_root/assets/brand/pandary-logo-monochrome.png"

generate_android_density() {
  local density=$1
  local canvas=$2
  local art=$3
  local out_dir="$android_res/mipmap-$density"

  mkdir -p "$out_dir"
  magick -size "${canvas}x${canvas}" xc:none \
    \( "$master" -filter Lanczos -resize "${art}x${art}" \) \
    -gravity center -composite -strip \
    -define png:compression-level=9 \
    "$out_dir/ic_launcher_foreground.png"
  magick -size "${canvas}x${canvas}" xc:none \
    \( "$repo_root/assets/brand/pandary-logo-monochrome.png" \
      -filter Lanczos -resize "${art}x${art}" \) \
    -gravity center -composite -strip \
    -define png:compression-level=9 \
    "$out_dir/ic_launcher_monochrome.png"
}

# 108dp adaptive-icon canvas; 82dp badge. Essential panda/box artwork remains inside
# Android's centered 66dp safe zone while the white badge may extend beyond it.
generate_android_density mdpi 108 82
generate_android_density hdpi 162 123
generate_android_density xhdpi 216 164
generate_android_density xxhdpi 324 246
generate_android_density xxxhdpi 432 328

echo "Generated Pandary web and Android brand assets."
