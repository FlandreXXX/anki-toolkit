#!/bin/sh
# Установленное колесо и повторные вызовы в контейнере без сети.
set -eu

wheel=$1
wheelhouse=$2
requirements=$3
archive=$4
destination=$5
reports=$6
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
data="$scratch/dictionary"
if [ -e "$destination" ]; then
    echo "Каталог результата словарного импорта уже существует: $destination" >&2
    exit 1
fi

cd "$scratch"
python -m venv venv
venv/bin/python -m pip install --no-index --find-links "$wheelhouse" --require-hashes -r "$requirements"
venv/bin/python -m pip install --no-index --no-deps "$wheel"
cli="$scratch/venv/bin/anki-toolkit"
"$cli" --version
"$cli" dictionary import "$archive" --data-dir "$data" --json > "$reports/docker-dictionary-import.json"

check() {
    name=$1
    expected=$2
    value=$3
    code=0
    "$cli" pitch analyze "$value" --data-dir "$data" --json > "$reports/docker-cli-$name.json" || code=$?
    if [ "$code" -ne "$expected" ]; then
        cat "$reports/docker-cli-$name.json"
        echo "Неожиданный код завершения для $name: $code вместо $expected." >&2
        exit 1
    fi
}

check match 0 'おじょうさん{お嬢さん}'
check not-found 3 'こうおつへいてい{甲乙丙丁甲乙丙丁}'
check wrong-reading 3 'ぬ{お嬢さん}'
check invalid-input 5 'おじょうさん'
check repeated 0 'おじょうさん{お嬢さん}'
cmp "$reports/docker-cli-match.json" "$reports/docker-cli-repeated.json"
venv/bin/python -m anki_toolkit pitch analyze 'おじょうさん{お嬢さん}' --data-dir "$data" \
    > "$reports/docker-cli-human.txt"
"$cli" dictionary verify --id kanjium --data-dir "$data" --json > "$reports/docker-dictionary-verify.json"
cp -a "$data" "$destination"
venv/bin/python - "$reports" <<'PY'
import json
import sqlite3
import sys
from pathlib import Path

import anki_toolkit

reports = Path(sys.argv[1])
for stem, expected in {
    "match": "found", "not-found": "not_found",
    "wrong-reading": "reading_mismatch", "invalid-input": "invalid_input",
}.items():
    document = json.loads((reports / f"docker-cli-{stem}.json").read_text())
    assert document["schema_version"] == 1 and document["status"] == expected

print(json.dumps({
    "product": anki_toolkit.__version__, "site": anki_toolkit.__file__,
    "python": sys.version, "sqlite": sqlite3.sqlite_version,
}))
PY
