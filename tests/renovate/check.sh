#!/usr/bin/env bash
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$root"

# Передаём только необходимые входы, без .git, локальных настроек и секретов.
for file in renovate.json .github/requirements.txt .python-version pyproject.toml uv.lock \
    frontend/package.json frontend/pnpm-lock.yaml frontend/pnpm-workspace.yaml \
    .github/workflows/ci.yml .github/workflows/live-dictionary-network.yml tests/e2e/Dockerfile \
    tests/e2e/desktop/pyproject.toml tests/e2e/desktop/uv.lock tests/e2e/desktop/.python-version \
    tests/e2e/desktop/minimum/pyproject.toml tests/e2e/desktop/minimum/uv.lock \
    tests/e2e/desktop/minimum/.python-version \
    tests/renovate/Dockerfile tests/renovate/check.mjs; do
    mkdir -p "$work/$(dirname -- "$file")"
    cp -- "$file" "$work/$file"
done
chmod -R a+rX "$work"

image=$(docker build --quiet --pull --file tests/renovate/Dockerfile tests/renovate)
docker run --rm --network none --read-only --tmpfs /tmp \
    --cap-drop ALL --security-opt no-new-privileges \
    --env HOME=/tmp --env LOG_LEVEL=warn \
    --mount "type=bind,source=$work,target=/workspace,readonly" \
    --workdir /workspace --entrypoint /usr/local/renovate/node \
    "$image" /workspace/tests/renovate/check.mjs
