#!/bin/sh
# Create amap_captcha/.venv with ruyijs + deps and install the macOS zstd patch.
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(dirname "$HERE")
cd "$ROOT"

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q ruyijs
SITE=$(.venv/bin/python -c "import sysconfig; print(sysconfig.get_path('purelib'))")
cp "$HERE/patches/sitecustomize.py" "$SITE/sitecustomize.py"
echo "OK: .venv ready; sitecustomize installed at $SITE/sitecustomize.py"
