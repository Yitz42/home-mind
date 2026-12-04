#!/bin/sh
# Rebuilds home_mind/rootfs/app/homemind/web/vendor/three.bundle.js: three.js and the add-ons the plate page uses,
# minified into one file (the page loads it as ./vendor/three.bundle.js). Needs Node. Usage: tools/build_three.sh [version]
set -e
V="${1:-0.187.0}"
T=$(mktemp -d)
cd "$T"
npm pack "three@$V" --silent >/dev/null
mkdir -p node_modules/three && tar -xzf "three-$V.tgz" -C node_modules/three --strip-components=1
cat > entry.js <<'JS'
export * from 'three';
export { OrbitControls } from 'three/addons/controls/OrbitControls.js';
export { TransformControls } from 'three/addons/controls/TransformControls.js';
export { STLLoader } from 'three/addons/loaders/STLLoader.js';
export { OBJLoader } from 'three/addons/loaders/OBJLoader.js';
export { ThreeMFLoader } from 'three/addons/loaders/3MFLoader.js';
export { mergeVertices, mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
export { zipSync, strToU8 } from 'three/addons/libs/fflate.module.js';
JS
npx -y esbuild@0.24.0 entry.js --bundle --format=esm --minify --legal-comments=eof --outfile=three.bundle.js
cd - >/dev/null
OUT="$(dirname "$0")/../home_mind/rootfs/app/homemind/web/vendor"
cp "$T/three.bundle.js" "$OUT/three.bundle.js"
cp "$T/node_modules/three/LICENSE" "$OUT/three.LICENSE.txt"
echo "three.js $V -> $OUT/three.bundle.js"
