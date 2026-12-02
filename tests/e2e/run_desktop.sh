#!/bin/sh
# Запускать внутри одноразового контейнера без сети.
set -eu

archive=$1
wheel=$2
wheelhouse=$3
requirements=$4
config=$5
reports=$6
harness=$(dirname "$0")
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

mkdir "$scratch/anki" "$scratch/profile"
tar --zstd -xf "$archive" --strip-components=1 -C "$scratch/anki"
python -m pip install --no-index --find-links "$wheelhouse" --require-hashes \
    --target "$scratch/site" -r "$requirements"
python -m pip install --no-index --no-deps --target "$scratch/site" "$wheel"
mkdir -p "$scratch/profile/addons21/pitch_acceptance"
addon="$scratch/profile/addons21/pitch_acceptance"
cp "$harness/desktop_addon.py" "$addon/acceptance.py"
cp "$harness/deck_reference.py" "$addon/deck_reference.py"
cat > "$addon/__init__.py" <<'PY'
import os
import sys

sys.path.insert(0, os.environ["ANKI_PITCH_E2E_SITE"])
from . import acceptance
PY
python - "$config" "$scratch" "$reports" "$wheel" <<'PY'
import importlib.metadata
import json
import sys
from hashlib import file_digest
from pathlib import Path
from shutil import copytree

config, scratch, reports, wheel = map(Path, sys.argv[1:])
site = scratch / "site"
settings = json.loads(config.read_text(encoding="utf-8"))
dictionary = scratch / "dictionary"
copytree(settings["data_dir"], dictionary)
settings.update(
    site_packages=str(site), reports=str(reports), data_dir=str(dictionary),
    version=next(importlib.metadata.distributions(path=[str(site)], name="anki-toolkit")).version,
)
with wheel.open("rb") as stream:
    settings["wheel_sha256"] = file_digest(stream, "sha256").hexdigest()
(scratch / "config.json").write_text(json.dumps(settings), encoding="utf-8")
PY
export ANKI_PITCH_E2E_CONFIG="$scratch/config.json"
export ANKI_PITCH_E2E_SITE="$scratch/site"
export XDG_RUNTIME_DIR="$scratch/runtime"
mkdir -m 700 "$XDG_RUNTIME_DIR"

profile="Pitch Accent E2E"
bundled_python=$(find "$scratch/anki/python/bin" -maxdepth 1 -type f -name 'python3.*' ! -name '*-config')
LD_LIBRARY_PATH="$scratch/anki/python/lib" PYTHONPATH="$scratch/anki/app_packages" \
    "$bundled_python" - "$scratch/profile" "$profile" <<'PY'
import sys
from pathlib import Path

from aqt.profiles import ProfileManager

manager = ProfileManager(Path(sys.argv[1]))
manager.setupMeta()
manager.set_update_check(False)
manager.set_check_for_addon_updates(False)
manager.setLang("en")
manager.create(sys.argv[2])
manager.db.close()
PY

for phase in import restart prepare; do
    export ANKI_PITCH_E2E_PHASE="$phase"
    output="$reports/desktop-$phase.json"
    if [ -e "$output" ]; then
        echo "Отчёт запуска уже существует: $output" >&2
        exit 1
    fi
    timeout 240 xvfb-run -a "$scratch/anki/anki" -b "$scratch/profile" -p "$profile" -l en \
        > "$reports/desktop-$phase.log" 2>&1
    python -c 'import json,sys; from pathlib import Path; d=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); assert d["ok"], d.get("error")' "$output"
    if [ "$phase" = restart ]; then
        tar --zstd -cf "$reports/desktop-original-profile.tar.zst" -C "$scratch/profile" .
    fi
done
