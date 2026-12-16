#!/bin/bash
# Recompile plugin/VDrop.json à partir de plugin/VDrop/*.qml
# Prérequis : rcc, lupdate, lrelease (Qt6 ou PySide6) et gui-v2-plugin-compiler.py (gui-v2 v1.3.22)
#   COMPILER=/chemin/gui-v2/tools/gui-v2-plugin-compiler.py bash tools/build-plugin.sh
set -eu
PLUGIN_VERSION=1.0
HERE=$(cd "$(dirname "$0")/.." && pwd)
COMPILER=${COMPILER:-$HERE/../gui-v2/tools/gui-v2-plugin-compiler.py}
[ -f "$COMPILER" ] || { echo "compilateur absent : $COMPILER"; exit 1; }
if ! command -v rcc >/dev/null 2>&1; then
    PS=$(python3 -c "import PySide6,os;print(os.path.dirname(PySide6.__file__))" 2>/dev/null || true)
    [ -n "$PS" ] && export PATH=$PS:$PS/Qt/libexec:$PATH
fi
export LC_ALL=C.UTF-8
cd "$HERE/plugin/VDrop"
rm -f VDrop.json VDrop.qrc VDrop.rcc VDrop_en.ts VDrop_en.qm
python3 "$COMPILER" --name VDrop --version "$PLUGIN_VERSION" \
    --min-required-version v1.3.22 --max-required-version v1.3.99 \
    --settings VDropPage.qml
mv VDrop.json ../VDrop.json
rm -f VDrop.qrc VDrop.rcc VDrop_en.ts VDrop_en.qm
echo "OK : plugin/VDrop.json"
