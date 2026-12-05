#!/bin/sh
# Refreshes the file viewers' libraries in home_mind/rootfs/app/homemind/web/vendor: PDF.js (PDFs, legacy build so
# older phones and the wall screen's Chromium work) and epub.js with JSZip (ebooks). Needs npm.
# Usage: tools/build_viewers.sh [pdfjs-version] [epubjs-version] [jszip-version]
set -e
P="${1:-6.5.438}"; E="${2:-0.3.93}"; Z="${3:-3.10.2}"
T=$(mktemp -d)
cd "$T"
npm pack "pdfjs-dist@$P" "epubjs@$E" "jszip@$Z" --silent >/dev/null
for f in *.tgz; do mkdir -p "x/${f%.tgz}"; tar -xzf "$f" -C "x/${f%.tgz}" --strip-components=1; done
cd - >/dev/null
OUT="$(dirname "$0")/../home_mind/rootfs/app/homemind/web/vendor"
# the vendor route serves *.js only, as JavaScript; PDF.js's two ES modules load fine under that name
cp "$T/x/pdfjs-dist-$P/legacy/build/pdf.min.mjs" "$OUT/pdf.min.js"
cp "$T/x/pdfjs-dist-$P/legacy/build/pdf.worker.min.mjs" "$OUT/pdf.worker.min.js"
cp "$T/x/pdfjs-dist-$P/LICENSE" "$OUT/pdfjs.LICENSE.txt"
cp "$T/x/epubjs-$E/dist/epub.min.js" "$OUT/epub.min.js"
cp "$T/x/epubjs-$E/license" "$OUT/epubjs.LICENSE.txt"
cp "$T/x/jszip-$Z/dist/jszip.min.js" "$OUT/jszip.min.js"
cp "$T/x/jszip-$Z/LICENSE.markdown" "$OUT/jszip.LICENSE.txt"
echo "PDF.js $P, epub.js $E, JSZip $Z -> $OUT"
