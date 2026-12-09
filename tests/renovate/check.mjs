import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { getConfig } from "/usr/local/renovate/dist/config/defaults.js";
import { GlobalConfig } from "/usr/local/renovate/dist/config/global.js";
import { applyDatasourceDefaultConfig, getManagerConfig, mergeChildConfig } from "/usr/local/renovate/dist/config/index.js";
import { resolveConfigPresets } from "/usr/local/renovate/dist/config/presets/index.js";
import { getDefaultVersioning } from "/usr/local/renovate/dist/modules/datasource/common.js";
import { get as getVersioning } from "/usr/local/renovate/dist/modules/versioning/index.js";
import { applyPackageRules } from "/usr/local/renovate/dist/util/package-rules/index.js";
import { regexEngineStatus } from "/usr/local/renovate/dist/util/regex.js";
import { checkMinimumReleaseAge } from "/usr/local/renovate/dist/util/minimum-release-age.js";
import { getMatchingFiles } from "/usr/local/renovate/dist/workers/repository/extract/file-match.js";
import { getManagerPackageFiles } from "/usr/local/renovate/dist/workers/repository/extract/manager-files.js";
import { filterVersions } from "/usr/local/renovate/dist/workers/repository/process/lookup/filter.js";
import { groupReleasesIntoBuckets } from "/usr/local/renovate/dist/workers/repository/process/lookup/bucket.js";
import { resolveUpdateTypeConfig } from "/usr/local/renovate/dist/workers/repository/process/lookup/filter-checks.js";
import { flattenUpdates } from "/usr/local/renovate/dist/workers/repository/updates/flatten.js";

const raw = JSON.parse(readFileSync("renovate.json", "utf8"));
const files = [
    ".python-version", "pyproject.toml", "frontend/package.json",
    "frontend/pnpm-workspace.yaml", ".github/workflows/ci.yml",
    "tests/e2e/Dockerfile", "tests/renovate/Dockerfile",
];

function validate(path) {
    const run = spawnSync(process.execPath, [
        "/usr/local/renovate/dist/config-validator.js", "--strict", "--no-global", path,
    ], { stdio: "inherit" });
    if (run.error) throw run.error;
    assert.notEqual(run.status, null, "Валидатор завершился сигналом");
    return run.status;
}

assert.equal(regexEngineStatus.type, "available", "Требуется нативный RE2");
assert.equal(validate("renovate.json"), 0, "Штатный валидатор отклонил конфигурацию");
const temp = mkdtempSync(join(tmpdir(), "renovate-invalid-"));
try {
    const invalid = join(temp, "renovate.json");
    writeFileSync(invalid, JSON.stringify({ ...raw, automerge: "не булево значение" }));
    assert.notEqual(validate(invalid), 0, "Валидатор принял ошибочную конфигурацию");
} finally {
    rmSync(temp, { recursive: true, force: true });
}

// Кэш проверки — закрытый каталог процесса: общий /tmp открыт на запись всем пользователям.
const cache = mkdtempSync(join(tmpdir(), "renovate-cache-"));
GlobalConfig.set({ localDir: process.cwd(), platform: "local", cacheDir: cache });

async function verifyPolicy(input) {
    const { config: resolved } = await resolveConfigPresets(input);
    const config = mergeChildConfig(getConfig(), resolved);
    assert.equal(config.automerge, false, "Автоматическое слияние запрещено");
    assert.equal(config.platformAutomerge, false);
    assert.equal(config.dependencyDashboard.enabled, true);
    assert.equal(config.prConcurrentLimit, 5);
    assert.equal(config.prHourlyLimit, 2);
    assert.equal(config.internalChecksFilter, "strict");
    assert.equal(config.toolSettings.pnpmMinimumReleaseAgeExcludeSecurityUpdates, true);
    assert.equal(config.osvVulnerabilityAlerts, true);

    const packageFiles = {};
    for (const manager of ["pyenv", "pep621", "npm", "github-actions", "dockerfile"]) {
        const mc = getManagerConfig(config, manager);
        const fileList = getMatchingFiles(mc, files);
        packageFiles[manager] = await getManagerPackageFiles({ ...mc, fileList });
    }
    function dep(manager, path, predicate) {
        const file = packageFiles[manager].find(item => item.packageFile === path);
        assert.ok(file, "Не обнаружен файл: " + path);
        const result = file.deps.find(predicate);
        assert.ok(result, "Не обнаружена зависимость: " + path + " (" + manager + ")");
        return { ...result, manager, packageFile: path };
    }
    async function effective(spec, updateType) {
        const mc = getManagerConfig(config, spec.manager);
        const base = await applyPackageRules(
            await applyDatasourceDefaultConfig(mergeChildConfig(mc, spec)), "datasource-merge",
        );
        return updateType ? resolveUpdateTypeConfig(base, updateType) : base;
    }
    function noMerge(rule) {
        assert.equal(rule.automerge, false);
        assert.equal(rule.platformAutomerge, false);
    }
    const python = dep("pyenv", ".python-version", d => d.depName === "python");
    const minimum = dep("pep621", "pyproject.toml", d => d.depType === "requires-python");
    const node = dep("github-actions", ".github/workflows/ci.yml", d =>
        d.packageName === "actions/node-versions" && d.depType === "uses-with");
    const image = dep("dockerfile", "tests/e2e/Dockerfile", d => d.depName === "python");
    const validator = dep("dockerfile", "tests/renovate/Dockerfile", d =>
        d.depName === "ghcr.io/renovatebot/renovate");
    const pnpm = dep("npm", "frontend/package.json", d => d.depName === "pnpm");
    assert.equal((await effective(minimum)).enabled, false);
    assert.equal((await effective(python)).datasource, "python-version");
    assert.equal((await effective(node)).versioning, "npm");

    const scenarios = [
        [python, "3.10.0", ["3.10.1", "3.11.0", "3.12.0", "4.0.0"], "4.1.0rc1"],
        [node, "20.1.0", ["20.1.1", "20.2.0", "20.3.0", "21.0.0"], "21.1.0-beta.1"],
    ];
    for (const [spec, current, expected, unstable] of scenarios) {
        const rule = await effective(spec);
        const api = getVersioning(rule.versioning);
        const releases = [current, ...expected, unstable].map(version => ({ version }));
        const accepted = filterVersions(rule, current, expected.at(-1), releases, api);
        assert.deepEqual(accepted.map(r => r.version), expected);
        const buckets = groupReleasesIntoBuckets(rule, current, accepted, api);
        assert.equal(Object.keys(buckets).length, expected.length, "Линии не должны вытеснять друг друга");
        for (const type of ["patch", "minor", "major"]) {
            const update = await effective(spec, type);
            assert.equal(update.dependencyDashboardApproval, false, "Среда требует предварительного одобрения");
            assert.equal(update.groupName, null);
            noMerge(update);
        }
    }

    const groups = [
        ["pep621", "pyproject.toml", "hatchling", "Python build"],
        ["pep621", "pyproject.toml", "ruff", "Python dev"],
        ["pep621", "pyproject.toml", "pillow", "Python visual"],
        ["npm", "frontend/package.json", "svelte", "Svelte and Vite toolchain"],
        ["npm", "frontend/package.json", "bits-ui", "Frontend UI"],
        ["npm", "frontend/package.json", "tailwindcss", "Tailwind CSS"],
        ["github-actions", ".github/workflows/ci.yml", "actions/checkout", "GitHub Actions"],
    ];
    for (const [manager, path, name, group] of groups) {
        const spec = dep(manager, path, d => d.depName === name || d.packageName === name);
        for (const type of ["patch", "minor"]) {
            const rule = await effective(spec, type);
            assert.equal(rule.groupName, group, name + ": " + type);
            assert.notEqual(rule.isVulnerabilityAlert, true, "Обычное обновление ошибочно признано уязвимостью");
            noMerge(rule);
        }
        const major = await effective(spec, "major");
        assert.equal(major.groupName, null);
        assert.equal(major.dependencyDashboardApproval, true);
        assert.notEqual(major.isVulnerabilityAlert, true);
        noMerge(major);
        const security = await effective({ ...spec, isVulnerabilityAlert: true }, "major");
        assert.equal(security.dependencyDashboardApproval, false);
        assert.equal(security.minimumReleaseAge, null);
        assert.equal(security.groupName, null);
        noMerge(security);
    }

    for (const spec of [image, validator, pnpm]) {
        for (const type of ["patch", "minor", "major", "pin", "pinDigest", "digest"]) {
            const rule = await effective(spec, type);
            assert.equal(rule.groupName, null);
            noMerge(rule);
        }
    }
    const imageRule = await effective(image);
    const imageApi = getVersioning(imageRule.versioning ?? getDefaultVersioning(imageRule.datasource));
    const tags = ["3.10-slim-trixie", "3.11-slim-trixie", "3.11-alpine", "3.11-slim-bookworm"];
    assert.deepEqual(
        filterVersions(imageRule, tags[0], tags[1], tags.map(version => ({ version })), imageApi)
            .map(r => r.version), [tags[1]],
    );
    assert.equal((await effective(image, "digest")).minimumReleaseAge, null);
    assert.equal((await effective(validator)).pinDigests, true);

    const npm = dep("npm", "frontend/package.json", d => d.depName === "svelte");
    const pypi = dep("pep621", "pyproject.toml", d => d.packageName === "jsonschema" || d.depName === "jsonschema");
    const recent = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const old = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString();
    for (const [spec, age] of [[npm, "7 days"], [pypi, "3 days"], [node, "3 days"]]) {
        const rule = await effective(spec, "minor");
        assert.equal(rule.minimumReleaseAge, age);
        assert.notEqual(rule.isVulnerabilityAlert, true);
        assert.equal(rule.minimumReleaseAgeBehaviour, "timestamp-required");
        assert.equal(checkMinimumReleaseAge(rule, recent).isPending, true);
        assert.equal(checkMinimumReleaseAge(rule, old).isPending, false);
        assert.equal(checkMinimumReleaseAge(rule, undefined).isPending, true);
    }
    const pythonRule = await effective(python, "minor");
    assert.equal(checkMinimumReleaseAge(pythonRule, undefined).isPending, false);
    assert.equal(checkMinimumReleaseAge(pythonRule, recent).isPending, true);

    // Формируем кандидатов веток штатным кодом, не обращаясь к платформе.
    for (const packages of Object.values(packageFiles)) {
        for (const file of packages) {
            for (const dependency of file.deps) dependency.updates = [];
        }
    }
    // Кандидаты версий контролируются тестом, а имена веток формирует Renovate.
    const expectedRuntime = [
        [python, "3.10.0", "3.10.1", "patch"],
        [python, "3.10.0", "3.11.0", "minor"],
        [python, "3.10.0", "3.12.0", "minor"],
        [python, "3.10.0", "4.0.0", "major"],
        [node, "20.1.0", "20.1.1", "patch"],
        [node, "20.1.0", "20.2.0", "minor"],
        [node, "20.1.0", "21.0.0", "major"],
        [image, "3.10-slim-trixie", "3.11-slim-trixie", "minor"],
        [pnpm, "10.1.0", "10.2.0", "minor"],
    ];
    for (const [spec, current, version, type] of expectedRuntime) {
        const dependency = packageFiles[spec.manager]
            .find(f => f.packageFile === spec.packageFile).deps
            .find(d => d.depName === spec.depName && d.depType === spec.depType);
        const api = getVersioning((await effective(spec)).versioning ?? getDefaultVersioning(spec.datasource));
        dependency.currentVersion = current;
        dependency.updates.push({
            updateType: type, newVersion: version, newValue: version,
            newMajor: api.getMajor(version), newMinor: api.getMinor(version), newPatch: api.getPatch(version),
        });
    }
    const flattened = await flattenUpdates({ ...config, semanticCommits: "enabled" }, packageFiles);
    const runtimeBranches = flattened.filter(u => expectedRuntime.some(([d]) =>
        u.manager === d.manager && u.packageFile === d.packageFile && u.depName === d.depName));
    assert.equal(runtimeBranches.length, expectedRuntime.length);
    assert.equal(new Set(runtimeBranches.map(u => u.branchName)).size, expectedRuntime.length,
        "Независимые обновления не должны попадать в одну ветку");
    for (const update of runtimeBranches) {
        noMerge(update);
        if (update.manager === "pyenv" || update.depType === "uses-with") {
            assert.equal(update.dependencyDashboardApproval, false);
        }
    }
    const maintenance = flattened.filter(u => u.updateType === "lockFileMaintenance");
    const branches = [...new Set(maintenance.map(u => u.branchName))].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    assert.deepEqual(branches, [
        "renovate/lock-file-maintenance-pnpm", "renovate/lock-file-maintenance-uv",
    ]);
    for (const rule of maintenance) {
        noMerge(rule);
        assert.deepEqual(rule.schedule, ["before 4am on monday"]);
    }
}

try {
    await verifyPolicy(raw);
    await assert.rejects(
        () => verifyPolicy({ ...raw, automerge: true }), /Автоматическое слияние запрещено/,
    );
} finally {
    rmSync(cache, { recursive: true, force: true });
}
console.log("Штатная валидация, отрицательные сценарии и проверка политики Renovate пройдены.");
