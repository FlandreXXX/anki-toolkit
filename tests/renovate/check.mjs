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
import { getEnabledManagersList } from "/usr/local/renovate/dist/modules/manager/index.js";
import { get as getVersioning } from "/usr/local/renovate/dist/modules/versioning/index.js";
import { applyPackageRules } from "/usr/local/renovate/dist/util/package-rules/index.js";
import { regexEngineStatus } from "/usr/local/renovate/dist/util/regex.js";
import { getRegexPredicate } from "/usr/local/renovate/dist/util/string-match.js";
import { checkMinimumReleaseAge } from "/usr/local/renovate/dist/util/minimum-release-age.js";
import { getMatchingFiles } from "/usr/local/renovate/dist/workers/repository/extract/file-match.js";
import { getManagerPackageFiles } from "/usr/local/renovate/dist/workers/repository/extract/manager-files.js";
import { groupReleasesIntoBuckets } from "/usr/local/renovate/dist/workers/repository/process/lookup/bucket.js";
import { resolveCurrentVersion } from "/usr/local/renovate/dist/workers/repository/process/lookup/current.js";
import { resolveUpdateTypeConfig } from "/usr/local/renovate/dist/workers/repository/process/lookup/filter-checks.js";
import { filterVersions } from "/usr/local/renovate/dist/workers/repository/process/lookup/filter.js";
import { generateUpdate } from "/usr/local/renovate/dist/workers/repository/process/lookup/generate.js";
import { lookupUpdates } from "/usr/local/renovate/dist/workers/repository/process/lookup/index.js";
import { resolveRangeStrategy } from "/usr/local/renovate/dist/workers/repository/process/lookup/range-strategy.js";
import { flattenUpdates } from "/usr/local/renovate/dist/workers/repository/updates/flatten.js";

const raw = JSON.parse(readFileSync("renovate.json", "utf8"));
const files = [
    ".github/requirements.txt", ".python-version", "pyproject.toml", "frontend/package.json",
    "frontend/pnpm-workspace.yaml", ".github/workflows/ci.yml",
    ".github/workflows/live-dictionary-network.yml",
    "tests/e2e/Dockerfile", "tests/renovate/Dockerfile",
    "tests/e2e/desktop/pyproject.toml", "tests/e2e/desktop/uv.lock",
    "tests/e2e/desktop/.python-version",
    "tests/e2e/desktop/minimum/pyproject.toml", "tests/e2e/desktop/minimum/uv.lock",
    "tests/e2e/desktop/minimum/.python-version",
];
// Независимое ожидание теста: без любого из этих менеджеров политика проекта не работает.
const requiredManagers = ["dockerfile", "github-actions", "npm", "pep621", "pip_requirements", "pyenv"];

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

    // Включённые менеджеры определяет Renovate по enabledManagers; список выше — независимое
    // ожидание теста, поэтому сужение enabledManagers обязано ронять проверку.
    function enabledManagers(candidate) {
        const enabled = getEnabledManagersList(candidate.enabledManagers);
        for (const manager of requiredManagers) {
            assert.ok(enabled.includes(manager), "Менеджер не включён: " + manager);
        }
        return enabled.filter(manager => requiredManagers.includes(manager));
    }
    const packageFiles = {};
    for (const manager of enabledManagers(config)) {
        const mc = getManagerConfig(config, manager);
        const fileList = getMatchingFiles(mc, files);
        packageFiles[manager] = await getManagerPackageFiles({ ...mc, fileList });
    }
    assert.throws(
        () => enabledManagers({ ...config, enabledManagers: ["npm"] }),
        /Менеджер не включён/,
        "Сужение enabledManagers должно обнаруживаться",
    );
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
    // allowedVersions ограничивает предложения Renovate, но не запрещает уже внесённую декларацию.
    function assertAllowedDeclaredVersion(spec, rule) {
        const api = getVersioning(rule.versioning ?? getDefaultVersioning(rule.datasource));
        const allowed = rule.allowedVersions;
        assert.ok(allowed, "Отсутствует ограничение версий: " + spec.depName);
        const predicate = getRegexPredicate(allowed);
        assert.ok(
            api.isVersion(spec.currentValue) &&
                (predicate ? predicate(spec.currentValue) : api.matches(spec.currentValue, allowed)),
            `Недопустимая версия ${spec.depName}: ${spec.currentValue} (${allowed})`,
        );
    }
    function noMerge(rule) {
        assert.equal(rule.automerge, false);
        assert.equal(rule.platformAutomerge, false);
    }
    // Штатный отрезок поиска Renovate после закрепления: текущую версию, newValue и тип
    // обновления вычисляют функции Renovate, тест задаёт только контролируемый набор релизов.
    // Само закрепление проверяется штатным поиском в lookupOnControlledReleases.
    async function formUpdates(spec, releases, rulePatch) {
        const rule = rulePatch
            ? mergeChildConfig(await effective(spec), rulePatch)
            : await effective(spec);
        const api = getVersioning(rule.versioning ?? getDefaultVersioning(rule.datasource));
        const allReleases = releases.map(version => ({ version }));
        const versions = allReleases.map(release => release.version);
        let rangeStrategy = resolveRangeStrategy(rule);
        const currentVersion = resolveCurrentVersion(
            spec.currentValue, rule.lockedVersion, api, rangeStrategy, versions.at(-1), allReleases,
        );
        assert.ok(currentVersion, "Renovate не определил текущую версию: " + spec.packageFile);
        const updates = [];
        if (rangeStrategy === "pin") {
            rangeStrategy = "replace";
        }
        const accepted = filterVersions(rule, currentVersion, versions.at(-1), allReleases, api);
        for (const [bucket, bucketReleases] of Object.entries(groupReleasesIntoBuckets(rule, currentVersion, accepted, api))) {
            const release = bucketReleases.sort((left, right) => api.sortVersions(left.version, right.version)).at(-1);
            updates.push(await generateUpdate(
                rule, spec.currentValue, api, rangeStrategy, currentVersion, bucket, release, versions,
            ));
        }
        return { currentVersion, updates };
    }
    // Штатный поиск Renovate на управляемом наборе релизов: источник данных — локальный файл,
    // сети нет. Так проверяется настоящее поведение Renovate, а не его повтор в тесте.
    async function lookupOnControlledReleases(spec, currentValue, releases, rulePatch) {
        const releaseDir = mkdtempSync(join(tmpdir(), "renovate-releases-"));
        const localDir = GlobalConfig.get("localDir");
        try {
            writeFileSync(join(releaseDir, "releases.json"), JSON.stringify({
                releases: releases.map(version => ({
                    version,
                    releaseTimestamp: new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString(),
                })),
            }));
            GlobalConfig.set({ localDir: releaseDir });
            // Правила пакета перекрываются напрямую: mergeChildConfig объединяет массивы,
            // поэтому очистить набор правил им нельзя.
            const rule = {
                ...await effective(spec),
                ...rulePatch,
                currentValue,
                datasource: "custom.controlled-releases",
                customDatasources: {
                    "controlled-releases": { defaultRegistryUrlTemplate: "file://releases.json" },
                },
            };
            const { val: dependency } = (await lookupUpdates(rule)).unwrap();
            assert.ok(dependency, "Штатный поиск Renovate не вернул результат");
            assert.deepEqual(dependency.warnings, [],
                "Штатный поиск Renovate вернул предупреждения: " + JSON.stringify(dependency.warnings));
            return dependency.updates ?? [];
        } finally {
            GlobalConfig.set({ localDir });
            rmSync(releaseDir, { recursive: true, force: true });
        }
    }
    const python = dep("pyenv", ".python-version", d => d.depName === "python");
    const minimum = dep("pep621", "pyproject.toml", d => d.depType === "requires-python");
    const uv = dep("pip_requirements", ".github/requirements.txt", d => d.depName === "uv");
    const uvRule = await effective(uv, "patch");
    assert.equal(uvRule.datasource, "pypi");
    assert.equal(uvRule.minimumReleaseAge, "3 days");
    assert.notEqual(uvRule.enabled, false);
    noMerge(uvRule);
    const nodePin = file => dep("github-actions", file, d =>
        d.packageName === "actions/node-versions" && d.depType === "uses-with");
    const node = nodePin(".github/workflows/ci.yml");
    const liveNode = nodePin(".github/workflows/live-dictionary-network.yml");
    assert.equal(liveNode.currentValue, node.currentValue);
    const image = dep("dockerfile", "tests/e2e/Dockerfile", d => d.depName === "python");
    const validator = dep("dockerfile", "tests/renovate/Dockerfile", d =>
        d.depName === "ghcr.io/renovatebot/renovate");
    for (const spec of [image, validator]) assert.match(spec.currentDigest, /^sha256:[a-f0-9]{64}$/);
    assert.equal((await effective(validator)).enabled, false,
        "Проверочный образ Renovate обновляется только вручную");
    const pnpm = dep("npm", "frontend/package.json", d => d.depName === "pnpm");
    const isAqt = d => d.depName === "aqt" || d.packageName === "aqt";
    const desktop = dep("pep621", "tests/e2e/desktop/pyproject.toml", isAqt);
    const desktopMinimum = dep("pep621", "tests/e2e/desktop/minimum/pyproject.toml", isAqt);
    assert.equal((await effective(minimum)).enabled, false);
    assert.equal((await effective(python)).datasource, "python-version");
    assert.equal((await effective(node)).versioning, "npm");
    assert.equal((await effective(liveNode)).versioning, "npm");

    // Оба aqt объявлены независимо: основной допускает обновления по общей
    // выдержке и ручному слиянию, минимальный закреплён за приёмкой.
    assert.equal((await effective(desktopMinimum)).enabled, false,
        "Минимальный aqt не должен обновляться автоматически");
    assert.notEqual((await effective(desktop)).enabled, false,
        "Основной aqt должен быть доступен для обновления");
    for (const type of ["patch", "minor"]) {
        const rule = await effective(desktop, type);
        assert.equal(rule.minimumReleaseAge, "3 days");
        assert.equal(rule.dependencyDashboardApproval, false);
        assert.equal(rule.groupName, null);
        noMerge(rule);
    }
    const desktopMajor = await effective(desktop, "major");
    assert.equal(desktopMajor.dependencyDashboardApproval, true);
    noMerge(desktopMajor);
    const syntheticDesktop = { ...desktop, currentValue: "20.01" };
    const desktopUpdates = await lookupOnControlledReleases(
        syntheticDesktop, "20.01", ["20.01", "21.01", "21.02"],
    );
    assert.ok(desktopUpdates.some(update => update.newValue === "21.02"),
        "Основной aqt должен предлагать стабильное обновление после выдержки");
    assert.equal((await effective(desktopMinimum)).enabled, false,
        "Обновление основного aqt не должно снимать защиту минимума");
    for (const path of [
        "tests/e2e/desktop/.python-version", "tests/e2e/desktop/minimum/.python-version",
    ]) {
        assert.equal((await effective(dep("pyenv", path, d => d.depName === "python"))).enabled, false,
            "Строка Python desktop-стенда меняется только вместе с его декларацией: " + path);
    }

    // Декларации aqt и anki обязаны совпадать с lock-файлами своих стендов.
    const normalized = value => {
        const parts = value.split(".").map(part => Number(part));
        while (parts.length < 3) parts.push(0);
        return parts;
    };
    function lockedVersion(path, name) {
        const text = readFileSync(path, "utf8");
        const match = new RegExp(`\\[\\[package\\]\\]\\nname = "${name}"\\nversion = "([^"]+)"`)
            .exec(text);
        assert.ok(match, "В lock-файле не найден пакет " + name + ": " + path);
        return match[1];
    }
    for (const [project, lock] of [
        ["tests/e2e/desktop/pyproject.toml", "tests/e2e/desktop/uv.lock"],
        ["tests/e2e/desktop/minimum/pyproject.toml", "tests/e2e/desktop/minimum/uv.lock"],
    ]) {
        const pin = /aqt\[qt\]==([^"\s]+)/.exec(readFileSync(project, "utf8"));
        assert.ok(pin, "В декларации не найден aqt: " + project);
        for (const name of ["anki", "aqt"]) {
            assert.deepEqual(normalized(lockedVersion(lock, name)), normalized(pin[1]),
                "Lock-файл не совпадает с декларацией: " + lock + " (" + name + ")");
        }
    }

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
        ["pep621", "pyproject.toml", "editables", "Python build"],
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
    assertAllowedDeclaredVersion(image, imageRule);
    assert.doesNotThrow(() => assertAllowedDeclaredVersion(
        { ...image, currentValue: "3.13.2-slim-trixie" }, imageRule,
    ));
    assert.throws(() => assertAllowedDeclaredVersion(
        { ...image, currentValue: "3.15-slim-trixie" }, imageRule,
    ), /Недопустимая версия/);
    const imageApi = getVersioning(imageRule.versioning ?? getDefaultVersioning(imageRule.datasource));
    // Контейнер и Anki используют общий vendor: смена линии CPython ломает нативные колёса.
    const tags = [
        "3.13.1-slim-trixie", "3.13.2-slim-trixie", "3.14.1-slim-trixie",
        "3.15.3-slim-trixie", "4.0.1-slim-trixie", "3.13.2-alpine", "3.13.2-slim-bookworm",
    ];
    assert.deepEqual(
        filterVersions(imageRule, tags[0], tags[1], tags.map(version => ({ version })), imageApi)
            .map(r => r.version), [tags[1]],
        "Образ E2E должен получать только исправления Python 3.13 slim-trixie",
    );
    const imageMinor = await formUpdates({ ...image, currentValue: "3.13-slim-trixie" }, [
        "3.13-slim-trixie", "3.14-slim-trixie", "3.15-slim-trixie", "4.0-slim-trixie",
    ]);
    assert.deepEqual(imageMinor.updates, [], "Обновление линии Python образа E2E запрещено");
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

    // Выдержка задана на двух уровнях: Renovate удерживает предлагаемые обновления, uv и pnpm
    // разрешают зависимости с тем же окном. Расхождение уровней обязано ронять проверку.
    function ageMinutes(rule) {
        const found = /^(\d+) days?$/.exec(String(rule.minimumReleaseAge));
        assert.ok(found, "Ожидается выдержка в сутках: " + rule.minimumReleaseAge);
        return Number(found[1]) * 24 * 60;
    }
    // Проверка относится именно к корневой таблице [tool.uv]: параметр следующей таблицы
    // (например [tool.uv.pip]) задаёт другой уровень и на разрешение uv lock не влияет.
    function uvSection(path) {
        const text = readFileSync(path, "utf8");
        const start = text.indexOf("[tool.uv]");
        assert.notEqual(start, -1, "В " + path + " не найден раздел [tool.uv]");
        const table = text.slice(start);
        const end = table.slice(1).search(/^\[/m);
        return end === -1 ? table : table.slice(0, end + 1);
    }
    for (const path of [
        "pyproject.toml", "tests/e2e/desktop/pyproject.toml",
        "tests/e2e/desktop/minimum/pyproject.toml",
    ]) {
        const uvExcludeNewer = /^exclude-newer\s*=\s*"(\d+) days?"$/m.exec(uvSection(path));
        assert.ok(uvExcludeNewer, "В [tool.uv] не найден exclude-newer в сутках: " + path);
        assert.equal(Number(uvExcludeNewer[1]) * 24 * 60, ageMinutes(await effective(pypi, "minor")),
            "Окно uv должно совпадать с правилом PyPI: " + path);
    }
    const pnpmWorkspace = readFileSync("frontend/pnpm-workspace.yaml", "utf8");
    const pnpmAge = /^minimumReleaseAge:\s*(\d+)\s*(?:#.*)?$/m.exec(pnpmWorkspace);
    assert.ok(pnpmAge, "В frontend/pnpm-workspace.yaml не найден minimumReleaseAge");
    assert.equal(Number(pnpmAge[1]), ageMinutes(await effective(npm, "minor")),
        "Окно pnpm должно совпадать с правилом npm");
    assert.match(pnpmWorkspace, /^minimumReleaseAgeExcludePrune:\s*true$/m,
        "Точечные исключения не удаляются по возрасту");
    // Список необязателен: minimumReleaseAgeExcludePrune удаляет записи, когда закреплённые
    // версии уходят из файла блокировки. Проверяется точность имеющихся исключений.
    const excludeEntry = /^minimumReleaseAgeExclude:(.*)$/m.exec(pnpmWorkspace);
    if (excludeEntry) {
        const inline = excludeEntry[1].trim();
        let entries;
        if (inline) {
            // Потоковая форма разбирается только одной строкой: иначе запись осталась бы
            // без проверки точной версии, поэтому непонятая форма отвергается явно.
            assert.match(inline, /^\[[^[\]]*\]$/, "Не разобран потоковый список исключений: " + inline);
            entries = inline.slice(1, -1).split(",");
        } else {
            entries = [];
            for (const line of pnpmWorkspace.slice(excludeEntry.index + excludeEntry[0].length).split("\n")) {
                // Пустая строка и комментарий внутри списка не завершают разбор: иначе следующие
                // записи остались бы вне проверки точной версии.
                if (!line.trim() || line.trimStart().startsWith("#")) continue;
                // Отступ записи допустим любой, включая нулевой: YAML разрешает запись списка
                // на одном уровне с ключом.
                const body = line.trimStart();
                if (!body.startsWith("-")) {
                    assert.ok(body === line,
                        "Неожиданная запись в minimumReleaseAgeExclude: " + line.trim());
                    break;
                }
                entries.push(body.slice(1).trimStart());
            }
        }
        for (const entry of entries) {
            const value = entry.trim().replace(/^["']|["']$/g, "");
            if (!value) continue;
            assert.match(value, /^@?[\w./-]+@\d+\.\d+\.\d+$/, "Исключение должно быть точной версией: " + value);
        }
    }

    // Формирование обновлений из сокращённой и точной деклараций среды исполнения.
    // Сценарии с сокращённой декларацией подставляют её фикстурой: закрепление, принятое
    // в реальном файле, не должно менять ожидания этих проверок.
    const pythonShort = { ...python, currentValue: "3.13" };
    const pythonRuntime = await formUpdates(pythonShort, ["3.13.9", "3.13.10", "3.14.0", "3.15.0", "4.0.0", "5.0.0"]);
    assert.equal(pythonRuntime.currentVersion, "3.13.10", "Текущая версия из декларации 3.13");
    assert.deepEqual(pythonRuntime.updates.map(update => update.newValue), ["3.14", "3.15", "4.0", "5.0"],
        "Каждая линия интерпретатора предлагается отдельно");
    const pythonUpdates = new Map(pythonRuntime.updates.map(update => [update.newVersion, update]));
    assert.equal(pythonUpdates.get("3.14.0").updateType, "minor");
    assert.equal(pythonUpdates.get("3.14.0").newValue, "3.14", "Сокращённая декларация сохраняет точность");
    assert.equal(pythonUpdates.get("4.0.0").updateType, "major");
    assert.equal(pythonUpdates.get("4.0.0").newValue, "4.0");

    // Сокращённая декларация Node.js выражается закреплением версии: закрепление строит
    // штатный поиск Renovate, а не тест.
    const nodeReleases = ["24.9.0", "24.10.0", "25.0.0", "26.1.0"];
    function assertNodePin(updates) {
        const pinUpdate = updates.find(update => update.updateType === "pin");
        assert.ok(pinUpdate, "Renovate должен формировать закрепление сокращённой декларации Node.js");
        assert.equal(pinUpdate.newValue, pinUpdate.newVersion, "Закрепление даёт точную версию");
        assert.equal(pinUpdate.newVersion, "24.10.0", "Закрепление даёт последнюю версию линии");
    }
    assertNodePin(await lookupOnControlledReleases(node, "24", nodeReleases));
    assertNodePin(await lookupOnControlledReleases(liveNode, "24", nodeReleases));
    // Снятие закрепления из правила Node.js: набор правил очищен, иначе штатный поиск
    // применил бы правило конфигурации повторно и вернул бы закрепление.
    await assert.rejects(
        async () => assertNodePin(await lookupOnControlledReleases(node, "24", nodeReleases, {
            rangeStrategy: "replace",
            packageRules: [],
        })),
        /закрепление/,
        "Без закрепления в правиле Node.js стенд обязан отказать",
    );
    assert.equal(
        (await lookupOnControlledReleases(node, "24.9.0", ["24.9.0", "24.10.0", "25.0.0"]))
            .some(update => update.updateType === "pin"),
        false,
        "Точная декларация не порождает закрепление",
    );

    // Линии сокращённой и точной деклараций: newValue и тип обновления даёт тот же отрезок поиска.
    const nodeShort = { ...node, currentValue: "24" };
    const nodeRuntime = await formUpdates(nodeShort, nodeReleases);
    assert.deepEqual(nodeRuntime.updates.map(update => update.newValue), ["25", "26"],
        "Отдельные линии Node.js предлагаются отдельно");
    const pinnedNode = await formUpdates({ ...node, currentValue: "24.9.0" }, ["24.9.0", "24.10.0", "25.0.0"]);
    const pinnedUpdates = new Map(pinnedNode.updates.map(update => [update.newVersion, update]));
    assert.equal(pinnedUpdates.get("24.10.0").updateType, "minor");
    assert.equal(pinnedUpdates.get("24.10.0").newValue, "24.10.0", "Точная декларация получает точное значение");
    assert.equal(pinnedUpdates.get("25.0.0").updateType, "major");
    assert.equal(pinnedUpdates.get("25.0.0").newValue, "25.0.0");

    const typescript = dep("npm", "frontend/package.json", d => d.depName === "typescript");
    const tsRule = await effective(typescript);
    assertAllowedDeclaredVersion(typescript, tsRule);
    assert.doesNotThrow(() => assertAllowedDeclaredVersion(
        { ...typescript, currentValue: "6.0.3" }, tsRule,
    ));
    assert.throws(() => assertAllowedDeclaredVersion(
        { ...typescript, currentValue: "7.0.2" }, tsRule,
    ), /Недопустимая версия/);
    const tsReleases = ["5.9.3", "6.0.2", "6.0.3", "7.0.0", "7.0.2"];
    const tsMajor = await formUpdates({ ...typescript, currentValue: "5.9.3" }, tsReleases);
    assert.deepEqual(tsMajor.updates.map(update => update.newValue), ["6.0.3"],
        "TypeScript 5 должен обновляться до последнего допустимого релиза 6.x");
    assert.equal(tsMajor.updates[0].updateType, "major");
    const tsPatch = await formUpdates({ ...typescript, currentValue: "6.0.2" }, tsReleases);
    assert.deepEqual(tsPatch.updates.map(update => update.newValue), ["6.0.3"],
        "Патчи TypeScript 6 должны оставаться доступными");
    assert.equal(tsPatch.updates[0].updateType, "patch");
    const tsCurrent = await formUpdates({ ...typescript, currentValue: "6.0.3" }, tsReleases);
    assert.deepEqual(tsCurrent.updates, [], "TypeScript 7 не должен предлагаться");
    for (const type of ["major", "patch"]) {
        const rule = await effective(typescript, type);
        assert.equal(rule.minimumReleaseAge, "7 days");
        assert.equal(rule.dependencyDashboardApproval, type === "major");
        assert.equal(rule.groupName, null);
        noMerge(rule);
    }

    // Кандидаты веток собираются из сформированных обновлений, имена веток даёт Renovate.
    const imageRuntime = await formUpdates({ ...image, currentValue: tags[0] }, tags);
    assert.deepEqual(imageRuntime.updates.map(update => update.newValue), [tags[1]],
        "Renovate должен формировать отдельное обновление патча образа E2E");
    assert.equal(imageRuntime.updates[0].updateType, "patch");
    const pnpmRuntime = await formUpdates(pnpm, ["12.26.0", "12.27.0", "13.0.0"]);
    const runtimes = [[python, pythonRuntime], [node, nodeRuntime], [image, imageRuntime], [pnpm, pnpmRuntime]];
    for (const packages of Object.values(packageFiles)) {
        for (const file of packages) {
            for (const dependency of file.deps) dependency.updates = [];
        }
    }
    for (const [spec, runtime] of runtimes) {
        const dependency = packageFiles[spec.manager]
            .find(f => f.packageFile === spec.packageFile).deps
            .find(d => d.depName === spec.depName && d.depType === spec.depType);
        dependency.currentVersion = runtime.currentVersion;
        dependency.updates.push(...runtime.updates);
    }
    const flattened = await flattenUpdates({ ...config, semanticCommits: "enabled" }, packageFiles);
    const runtimeBranches = flattened.filter(update => runtimes.some(([spec]) =>
        update.manager === spec.manager && update.packageFile === spec.packageFile && update.depName === spec.depName));
    const formed = runtimes.flatMap(([, runtime]) => runtime.updates);
    assert.equal(runtimeBranches.length, formed.length, "Каждый сформированный кандидат должен попасть в ветку");
    assert.equal(new Set(runtimeBranches.map(update => update.branchName)).size, formed.length,
        "Независимые обновления не должны попадать в одну ветку");
    for (const update of runtimeBranches) {
        noMerge(update);
        if (update.manager === "pyenv" || update.depType === "uses-with") {
            assert.equal(update.dependencyDashboardApproval, false);
        }
        if (update.depName === "pnpm" && update.updateType === "major") {
            assert.equal(update.dependencyDashboardApproval, true, "Обычный major pnpm требует одобрения");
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
    await assert.rejects(
        () => verifyPolicy({
            ...raw,
            packageRules: raw.packageRules.filter(rule => !(
                rule.matchFileNames?.includes("tests/e2e/desktop/minimum/pyproject.toml") &&
                rule.matchPackageNames?.includes("aqt")
            )),
        }),
        /Минимальный aqt не должен обновляться автоматически/,
        "Удаление защиты минимального aqt должно обнаруживаться",
    );
    await assert.rejects(
        () => verifyPolicy({
            ...raw,
            packageRules: raw.packageRules.filter(rule => !(
                rule.matchFileNames?.includes("tests/e2e/desktop/.python-version") ||
                rule.matchFileNames?.includes("tests/e2e/desktop/minimum/.python-version")
            )),
        }),
        /Строка Python desktop-стенда меняется только/,
        "Удаление защиты строки Python desktop-стенда должно обнаруживаться",
    );
} finally {
    rmSync(cache, { recursive: true, force: true });
}
console.log("Штатная валидация, отрицательные сценарии и проверка политики Renovate пройдены.");
