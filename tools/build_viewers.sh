#!/bin/sh
# Refreshes the file viewers' libraries in home_mind/rootfs/app/homemind/web/vendor: PDF.js (PDFs, legacy build so
# older phones and the wall screen's Chromium work), epub.js with JSZip (ebooks, and comics), occt-import-js (STEP
# models; LGPL-2.1, shipped unmodified with its licence), dxf-parser (DXF drawings), Leaflet (GPX and KML routes on a
# map) perfect-freehand (pressure ink for sketches) and
# pdf-lib (sketches and notes on PDFs saved as PDFs). Needs npm. Usage: tools/build_viewers.sh
set -e
P=6.5.438; E=0.3.93; Z=3.10.2; O=0.0.23; D=1.1.2; L=1.9.4; F=1.2.2; PL=1.17.1
T=$(mktemp -d)
cd "$T"
npm pack "pdfjs-dist@$P" "epubjs@$E" "jszip@$Z" "occt-import-js@$O" "dxf-parser@$D" "leaflet@$L" "perfect-freehand@$F" "pdf-lib@$PL" --silent >/dev/null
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
cp "$T/x/occt-import-js-$O/dist/occt-import-js.js" "$T/x/occt-import-js-$O/dist/occt-import-js.wasm" "$OUT/"
cat "$T/x/occt-import-js-$O/dist/license.occt-import-js.txt" "$T/x/occt-import-js-$O/dist/license.occt.txt" > "$OUT/occt-import-js.LICENSE.txt"
cp "$T/x/dxf-parser-$D/dist/dxf-parser.js" "$OUT/dxf-parser.js"
cp "$T/x/dxf-parser-$D/LICENSE" "$OUT/dxf-parser.LICENSE.txt" 2>/dev/null || cp "$T/x/dxf-parser-$D/LICENSE.txt" "$OUT/dxf-parser.LICENSE.txt"
cp "$T/x/leaflet-$L/dist/leaflet.js" "$T/x/leaflet-$L/dist/leaflet.css" "$OUT/"
cp "$T/x/leaflet-$L/LICENSE" "$OUT/leaflet.LICENSE.txt"
cp "$T/x/perfect-freehand-$F/dist/esm/index.mjs" "$OUT/perfect-freehand.js"
cp "$T/x/perfect-freehand-$F/LICENSE" "$OUT/perfect-freehand.LICENSE.txt"
cp "$T/x/pdf-lib-$PL/dist/pdf-lib.min.js" "$OUT/pdf-lib.min.js"
cp "$T/x/pdf-lib-$PL/LICENSE.md" "$OUT/pdf-lib.LICENSE.txt"
echo "PDF.js $P, epub.js $E, JSZip $Z, occt-import-js $O, dxf-parser $D, Leaflet $L, perfect-freehand $F, pdf-lib $PL -> $OUT"
