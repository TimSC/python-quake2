#!/bin/sh
# Build q2data's wheel, install it in a new virtualenv, and run its tests
# (tests/q2data) there, away from the source tree, so they test the installed
# copy. Needs the network for pip (numpy, Pillow and pytest).
set -e
cd "$(dirname "$0")/.."
if [ -z "$PY" ]; then
	if [ -x env/bin/python ]; then PY=env/bin/python; else PY=venv/bin/python; fi
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# build from a copy, so the build leaves nothing in the source tree
mkdir "$work/src"
cp -r pyproject.toml gnu.txt q2data "$work/src"
rm -rf "$work/src/q2data/__pycache__"
$PY -m pip wheel -q --no-deps --wheel-dir "$work/dist" "$work/src"
base=$($PY -c 'import sys; print(sys._base_executable)')
"$base" -m venv "$work/venv"
"$work/venv/bin/pip" install -q "$work"/dist/q2data-*.whl pytest
# the tests' own package layout (tests.q2data), without the engine or q2data
mkdir -p "$work/run/tests"
: > "$work/run/tests/__init__.py"
cp -r tests/q2data "$work/run/tests/q2data"
rm -rf "$work/run/tests/q2data/__pycache__"
cd "$work/run"
"$work/venv/bin/python" -c 'import q2data; print("q2data", q2data.__version__, "from", q2data.__file__)'
"$work/venv/bin/python" -m pytest -q -p no:cacheprovider tests/q2data
