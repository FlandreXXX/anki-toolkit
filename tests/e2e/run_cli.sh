#!/bin/sh
# Анализ нативно импортированных входов через установленное колесо вне дерева исходников.
set -eu

wheel=$1
wheelhouse=$2
requirements=$3
kanjium=$4
jmdict=$5
inputs=$6
reports=$7
harness=$(CDPATH= cd -- "$(dirname "$0")" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

cd "$scratch"
python -m venv venv
venv/bin/python -m pip install --no-index --find-links "$wheelhouse" --require-hashes -r "$requirements"
venv/bin/python -m pip install --no-index --no-deps "$wheel"
cli="$scratch/venv/bin/anki-toolkit"
"$cli" --version
"$cli" dictionary import "$kanjium" --data-dir "$scratch/dictionary" --json > "$reports/cli-kanjium.json"
"$cli" dictionary import "$jmdict" --data-dir "$scratch/dictionary" --json > "$reports/cli-jmdict.json"
"$cli" dictionary verify --id kanjium --data-dir "$scratch/dictionary" --json > "$reports/cli-verify-kanjium.json"
"$cli" dictionary verify --id jmdict --data-dir "$scratch/dictionary" --json > "$reports/cli-verify-jmdict.json"
if [ -n "${ANKI_PITCH_E2E_USER_ENTRIES:-}" ]; then
    venv/bin/python "$harness/user_reference.py" "$ANKI_PITCH_E2E_USER_ENTRIES" "$scratch/dictionary"
fi

cat > analyze-deck.py <<'PY'
import contextlib
import io
import json
import sys
from hashlib import file_digest
from pathlib import Path

from anki_toolkit import __version__
from anki_toolkit.cli.main import main

inputs, output, data, wheel = map(Path, sys.argv[1:])
deck = json.loads(inputs.read_text(encoding="utf-8"))
def snapshot():
    return {path: file_digest_path(path) for path in data.rglob("*") if path.is_file()}

def file_digest_path(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()

def analyze(value):
    with contextlib.redirect_stdout(io.StringIO()) as stream:
        code = main(["pitch", "analyze", "--data-dir", str(data), "--json", "--", value])
    return {"code": code, "analysis": json.loads(stream.getvalue())}

before = snapshot()
results = {
    "product": __version__,
    "apkg_sha256": deck["apkg_sha256"],
    "wheel_sha256": file_digest_path(wheel),
    "results": [item | (analyze(item["field_value"]) if item["reason"] == "invalid_input"
                       else analyze(item["input"]) if item["input"] is not None
                       else {"analysis": None, "code": None}) for item in deck["entries"]],
    "edge": [analyze(value) for value in deck["edge_inputs"]],
}
assert snapshot() == before, "Анализ CLI изменил словарные файлы."
output.write_text(
    json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
)
PY
venv/bin/python analyze-deck.py "$inputs" "$reports/cli-results.json" "$scratch/dictionary" "$wheel"
venv/bin/python analyze-deck.py "$inputs" "$reports/cli-restart.json" "$scratch/dictionary" "$wheel"
