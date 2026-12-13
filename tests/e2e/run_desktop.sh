#!/bin/sh
# Запускать в изолированном контейнере без сети.
set -eu

archive=$1
wheel=$2
wheelhouse=$3
requirements=$4
config=$5
reports=$6
kanjium=$7
jmdict=$8
harness=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
config=$(realpath -- "$config")
package=$(python - "$config" <<'PY'
import json
import sys
from pathlib import Path
from zipfile import is_zipfile

settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
package = Path(settings["package"]).resolve()
if not package.is_file() or not is_zipfile(package):
    raise SystemExit(f"APKG отсутствует или имеет неверный формат: {package}")
print(package)
PY
)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

cd "$scratch"
mkdir anki profile
tar --zstd -xf "$archive" --strip-components=1 -C anki

product="$scratch/profile/addons21/anki_toolkit_config"
site="$product/vendor"
mkdir -p "$product"
python -m pip install --no-index --find-links "$wheelhouse" --require-hashes \
    --target "$site" -r "$requirements"
python -m pip install --no-index --no-deps --target "$site" "$wheel"
cp "$site/anki_toolkit/anki/launcher.py" "$product/__init__.py"
export PYTHONPATH="$site"
data=$(python -c 'from pathlib import Path; import sys; from anki_toolkit.anki import dictionary_directory; print(dictionary_directory(Path(sys.argv[1])))' "$product")
python -m anki_toolkit dictionary import "$kanjium" --data-dir "$data" --json \
    > "$reports/desktop-kanjium.json"
python -m anki_toolkit dictionary import "$jmdict" --data-dir "$data" --json \
    > "$reports/desktop-jmdict.json"
if [ -n "${ANKI_PITCH_E2E_USER_ENTRIES:-}" ]; then
    python "$harness/user_reference.py" "$ANKI_PITCH_E2E_USER_ENTRIES" "$data"
fi

test_addon="$scratch/profile/addons21/pitch_acceptance"
mkdir -p "$test_addon"
cp "$harness/desktop_addon.py" "$test_addon/acceptance.py"
cp "$harness/deck_reference.py" "$test_addon/deck_reference.py"
cp "$harness/visual_native.py" "$harness/visual_scenarios.py" "$harness/visual_inspection.py" "$test_addon/"
cp "$harness/historical-storage.zip" "$test_addon/historical-storage.zip"
cat > "$test_addon/__init__.py" <<'PY'
from . import acceptance
PY
python - "$config" "$scratch" "$reports" "$wheel" "$site" "$data" "$package" <<'PY'
import importlib.metadata
import json
import sys
from hashlib import file_digest
from pathlib import Path

config, scratch, reports, wheel, site, data, package = map(Path, sys.argv[1:])
settings = json.loads(config.read_text(encoding="utf-8"))
settings.update(
    site_packages=str(site), reports=str(reports), data_dir=str(data), package=str(package),
    version=next(importlib.metadata.distributions(path=[str(site)], name="anki-toolkit")).version,
)
with wheel.open("rb") as stream:
    settings["wheel_sha256"] = file_digest(stream, "sha256").hexdigest()
(scratch / "config.json").write_text(json.dumps(settings), encoding="utf-8")
PY
export ANKI_PITCH_E2E_CONFIG="$scratch/config.json"
export XDG_RUNTIME_DIR="$scratch/runtime"
mkdir -m 700 "$XDG_RUNTIME_DIR"

profile="Pitch Accent E2E"
bundled_python=$(find "$scratch/anki/python/bin" -maxdepth 1 -type f -name 'python3.*' ! -name '*-config')
LD_LIBRARY_PATH="$scratch/anki/python/lib" PYTHONPATH="$scratch/anki/app_packages" \
    "$bundled_python" - "$scratch/profile" "$profile" <<'PY'
import sys
from pathlib import Path

from aqt.profiles import ProfileManager
from aqt.theme import Theme
import json
import os

manager = ProfileManager(Path(sys.argv[1]))
manager.setupMeta()
manager.set_update_check(False)
manager.set_check_for_addon_updates(False)
with open(os.environ["ANKI_PITCH_E2E_CONFIG"], encoding="utf-8") as file:
    visual = json.load(file).get("visual", {})
manager.setLang(visual.get("language", "ru_RU"))
manager.create(sys.argv[2])
if visual.get("anki_dark"):
    manager.load(sys.argv[2])
    manager.set_theme(Theme.DARK)
    manager.save()
manager.db.close()
PY

phases="import restart"
if [ "${ANKI_PITCH_E2E_CONFIGURATION:-}" = 1 ]; then
    phases="$phases configuration"
fi
screen="1280x900x24"
if [ "${ANKI_PITCH_E2E_VISUAL_ONLY:-}" = 1 ]; then
    phases="visual"
    screen=$(python - "$config" <<'PY'
import json
import sys
from pathlib import Path

visual = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["visual"]
width, height = visual["viewport"]
scale = visual["dpi"] / 96
print(f"{int(width * scale) + 360}x{int(height * scale) + 240}x24")
PY
)
    QT_SCALE_FACTOR=$(python - "$config" <<'PY'
import json
import sys
from pathlib import Path

print(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["visual"]["dpi"] / 96)
PY
)
    export QT_SCALE_FACTOR
fi
for phase in $phases; do
    export ANKI_PITCH_E2E_PHASE="$phase"
    output="$reports/desktop-$phase.json"
    if [ -e "$output" ]; then
        echo "Отчёт запуска уже существует: $output" >&2
        exit 1
    fi
    timeout 480 xvfb-run -a -s "-screen 0 $screen" "$scratch/anki/anki" -b "$scratch/profile" -p "$profile" \
        > "$reports/desktop-$phase.log" 2>&1
    python -c 'import json,sys; from pathlib import Path; d=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")); assert d["ok"], d.get("error")' "$output"
done
