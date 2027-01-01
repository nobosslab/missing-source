#!/bin/sh
# Builds the page into ../dist. Needs node 22. Another esbuild: ESBUILD=path/to/esbuild sh web/build.sh
set -e
cd "$(dirname "$0")"
rm -rf ../dist && mkdir ../dist
node prepare.mjs
for entry in app pilot cases evidence; do
  ${ESBUILD:-npx --yes esbuild@0.25} "$entry.js" --bundle --minify --format=esm --target=es2022 --outfile="../dist/$entry.js" --log-level=warning
done
cp -R style.css fonts faces paper found lookup.json pilot.html pilot.css ../dist/
# The film, when it is there: missing-source.mp4, poster.jpg and missing-source.vtt. Without them the page has no such section.
FILM=${FILM:-../film/cut/out}
if [ -f "$FILM/missing-source.mp4" ] && [ -f "$FILM/poster.jpg" ] && [ -f "$FILM/missing-source.vtt" ]; then
  mkdir ../dist/film && cp "$FILM/missing-source.mp4" "$FILM/poster.jpg" "$FILM/missing-source.vtt" ../dist/film/
fi
