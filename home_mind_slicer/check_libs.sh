#!/bin/sh
# Fails the build when the slicer's program needs a shared library that is neither in the image nor in the AppImage.
set -e
ls /opt/orca
BIN=$(find /opt/orca -type f \( -name orca-slicer -o -name OrcaSlicer \) -perm -u+x | head -n 1)
echo "slicer program: ${BIN}"
[ -n "${BIN}" ] || { echo "no orca-slicer program in the AppImage"; exit 1; }
LIBS=$(find /opt/orca -type d \( -name lib -o -name lib64 -o -name 'x86_64-linux-gnu' \) | tr '\n' ':')
MISSING=$(LD_LIBRARY_PATH="${LIBS}" ldd "${BIN}" | grep "not found" || true)
if [ -n "${MISSING}" ]; then echo "missing libraries:"; echo "${MISSING}"; exit 1; fi
echo "${BIN}" > /opt/orca/BIN
echo "${LIBS}" > /opt/orca/LIBS
