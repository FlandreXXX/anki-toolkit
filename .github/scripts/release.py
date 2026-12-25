"""Выпуск проверенного комплекта без перемещения тегов и замены файлов."""

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from markdown_subset import HEADING, HTML, parse
from package_addon import checksum, files, verify, version

REPO = "FlandreXXX/anki-toolkit"
ROOT = f"repos/{REPO}"
DIST = Path("candidate")
TAG = "v" + version()
EMPTY_DIGEST = "sha256:" + hashlib.sha256(b"").hexdigest()


def api(path, **body):
    method = body.pop("method", "POST" if body else "GET")
    cmd = ["gh", "api", f"{ROOT}/{path}"]
    if method != "GET":
        cmd.extend(["--method", method])
    payload = None
    if body:
        cmd.extend(["--input", "-"])
        payload = json.dumps(body).encode()
    output = subprocess.check_output(cmd, input=payload)
    return json.loads(output) if output else None


def pages(path):
    for number in range(1, 101):
        batch = api(f"{path}?per_page=100&page={number}")
        yield from batch
        if len(batch) < 100:
            return
    raise ValueError("Не удалось получить полный список")


def semver(tag):
    if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag):
        raise ValueError(f"Некорректный тег {tag!r}")
    return tuple(map(int, tag[1:].split(".")))


def changelog_sections(text):
    sections = []
    for line in parse(text):
        if line.kind == HEADING and line.level == 2 and not line.context:
            match = re.fullmatch(r"## \[([^\]]+)\](?: - \d{4}-\d{2}-\d{2})?[ \t]*", line.source)
            if match:
                sections.append((match[1], []))
                continue
        if sections:
            sections[-1][1].append(line)
    return sections


def grouped_notes(sections):
    groups = {"": [], "Добавлено": [], "Исправлено": []}
    for lines in sections:
        block = []
        groups[""].append(block)
        for line in lines:
            if line.kind == HEADING and line.level == 3 and not line.context and line.name:
                block = []
                groups.setdefault(line.name, []).append(block)
            else:
                block.append(line.source)
    result = []
    for category, blocks in groups.items():
        if category and blocks:
            result.append(f"### {category}")
        for block in blocks:
            content = "\n".join(block).strip("\n")
            if content:
                result.append(content)
    return "\n\n".join(result)


_CURATED_START = re.compile(
    r"<!-- release-notes:start from=(v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}) -->"
)
_CURATED_END = "<!-- release-notes:end -->"


def curated_notes(lines, previous):
    found = None
    started = None
    body = []
    for line in lines:
        if line.kind != HTML or line.context or not line.html_start:
            if started is not None:
                body.append(line.source)
            continue
        source = line.source.strip()
        match = _CURATED_START.fullmatch(source)
        if match:
            if started is not None or found is not None:
                raise ValueError("Повторный блок release notes")
            started = match.group(1)
            continue
        if source == _CURATED_END:
            if started is None:
                raise ValueError("Завершение без начала release notes")
            while body and not body[0].strip():
                body.pop(0)
            while body and not body[-1].strip():
                body.pop()
            content = "\n".join(body)
            if not content:
                raise ValueError("Пустой блок release notes")
            found = (started, content)
            started = None
            body = []
            continue
        if started is not None:
            body.append(line.source)
    if started is not None:
        raise ValueError("Незавершённый блок release notes")
    if found is None:
        return None
    version, content = found
    if previous is None:
        return None
    if semver(version) != previous:
        raise ValueError("Блок release notes не соответствует предыдущему выпуску")
    return content


def notes(text, tag, previous):
    sections = changelog_sections(text)
    if [key for key, _ in sections[:2]] != ["Unreleased", tag[1:]]:
        raise ValueError("Нет актуального раздела CHANGELOG")
    numbers = [semver("v" + key) for key, _ in sections[1:]]
    if numbers != sorted(set(numbers), reverse=True) or (previous and previous not in numbers):
        raise ValueError("Дубликат, пропуск или нарушение порядка версий")
    selected = []
    for number, (_, lines) in zip(numbers, sections[1:], strict=True):
        if previous and number <= previous:
            break
        if not any(line.visible and re.match(r"- \S", line.source) for line in lines):
            raise ValueError("Пустой раздел CHANGELOG")
        selected.append(lines)
    curated = curated_notes(sections[0][1], previous)
    if curated is not None:
        return curated
    return grouped_notes(selected)


def main_push():
    env = os.environ
    if (
        env["GITHUB_REPOSITORY"] != REPO
        or env["GITHUB_EVENT_NAME"] != "push"
        or env["GITHUB_REF"] != "refs/heads/main"
    ):
        raise ValueError("Выпуск разрешён только из main")
    return env["GITHUB_SHA"]


def current():
    sha = main_push()
    if api("git/ref/heads/main")["object"]["sha"] != sha:
        raise ValueError("Ревизия main уже сменилась")
    return sha


def stable(tag):
    if not re.match(r"v[0-9]", tag):
        return False
    if re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}-[0-9A-Za-z.-]+", tag):
        return False
    semver(tag)
    return True


def release_snapshot():
    def signature(items):
        return [
            (
                item.get("tag_name"),
                item.get("draft"),
                item.get("prerelease"),
                item.get("target_commitish"),
                item.get("immutable"),
                tuple((asset.get("name"), asset.get("digest")) for asset in item.get("assets", ())),
            )
            for item in items
        ]

    for _ in range(3):
        first = list(pages("releases"))
        second = list(pages("releases"))
        if signature(first) == signature(second):
            return second
    raise ValueError("Список выпусков менялся во время чтения")


def stable_releases():
    for item in release_snapshot():
        if stable(item["tag_name"]):
            if item.get("prerelease"):
                raise ValueError("Стабильный тег занят предварительным выпуском")
            yield item


def state():
    tags = {t["name"]: t["commit"]["sha"] for t in pages("tags") if stable(t["name"])}
    releases = list(stable_releases())
    published = {semver(r["tag_name"]) for r in releases if not r["draft"]}
    if any(semver(t) > semver(TAG) for t in [*tags, *(r["tag_name"] for r in releases)]):
        raise ValueError("Нельзя понизить версию")
    match = [r for r in releases if r["tag_name"] == TAG]
    if len(match) > 1:
        raise ValueError("Неоднозначный релиз")
    return tags.get(TAG), next(iter(match), None), max(published, default=None)


def assets():
    verify(DIST)
    return {name: "sha256:" + checksum(DIST / name) for name in [*files(), "SHA256SUMS"]}


def is_empty_starter(asset):
    return (
        asset.get("state") == "starter"
        and asset.get("size") == 0
        and asset.get("digest") in (None, "", EMPTY_DIGEST)
    )


def automatic_draft(item):
    return (
        item.get("draft") is True
        and item.get("tag_name") == TAG
        and item.get("name") == TAG
        and isinstance(item.get("target_commitish"), str)
        and bool(re.fullmatch("[0-9a-f]{40}", item["target_commitish"]))
        and (item.get("author") or {}).get("login") == "github-actions[bot]"
    )


def draft_identity(item):
    return (
        item.get("id"),
        item.get("draft"),
        item.get("tag_name"),
        item.get("name"),
        item.get("target_commitish"),
        (item.get("author") or {}).get("login"),
        (item.get("body") or "").replace("\r\n", "\n"),
    )


def validate(release, expected, partial=False):
    found = {}
    for asset in release["assets"]:
        if asset["name"] not in expected:
            raise ValueError("Несовпадение файлов релиза")
        if asset.get("digest") == expected[asset["name"]]:
            found[asset["name"]] = asset["digest"]
        elif not (partial and is_empty_starter(asset)):
            raise ValueError("Несовпадение файлов релиза")
    if not partial and found != expected:
        raise ValueError("Несовпадение файлов релиза")
    return found


def publish():
    sha = main_push()
    target, release, previous = state()
    expected = assets()
    if release and not release["draft"]:
        if target != release["target_commitish"]:
            raise ValueError("Конфликт тега и релиза")
        if target == sha:
            validate(release, expected)
        return
    current()
    body = notes(Path("CHANGELOG.md").read_text("utf8"), TAG, previous)
    if target and (target != sha or not release):
        raise ValueError("Тег без подтверждённого кандидата")
    if release and (
        release["target_commitish"] != sha or release["body"].replace("\r\n", "\n") != body
    ):
        if release["target_commitish"] == sha or target is not None or not automatic_draft(release):
            raise ValueError("Конфликт черновика")
        current()
        target_now, draft, _ = state()
        fresh = api(f"releases/{release['id']}")
        if (
            target_now is not None
            or not draft
            or not automatic_draft(draft)
            or not fresh
            or not automatic_draft(fresh)
            or draft_identity(draft) != draft_identity(release)
            or draft_identity(fresh) != draft_identity(release)
        ):
            raise ValueError("Конфликт черновика")
        current()
        api(f"releases/{release['id']}", method="DELETE")
        release = None
    if not release:
        current()
        release = api(
            "releases", tag_name=TAG, target_commitish=sha, name=TAG, draft=True, body=body
        )
    path = f"releases/{release['id']}"
    found = validate(release, expected, True)
    for asset in release["assets"]:
        if is_empty_starter(asset) and asset["name"] in expected:
            api(f"releases/assets/{asset['id']}", method="DELETE")
    for name in expected.keys() - found.keys():
        current()
        subprocess.run(
            [
                "gh",
                "api",
                "--method",
                "POST",
                f"https://uploads.github.com/{ROOT}/{path}/assets?name={name}",
                "-H",
                "Content-Type: application/octet-stream",
                "--input",
                str(DIST / name),
                "--silent",
            ],
            check=True,
        )
    validate(api(path), expected)
    current()
    target, draft, _ = state()
    if target not in (None, sha) or not draft or draft["id"] != release["id"] or not draft["draft"]:
        raise ValueError("Кандидат изменился")
    api(path, method="PATCH", draft=False)
    confirmed()


def confirmed():
    # Повтор CD допустим после следующего push без выпуска. state исключает откат.
    sha = main_push()
    target, release, _ = state()
    if not release or release["draft"] or target != sha or release["target_commitish"] != sha:
        raise ValueError("Не подтверждён опубликованный выпуск")
    validate(release, assets())
    return sha


def delivery_state(sha, context):
    for status in pages(f"commits/{sha}/statuses"):
        if status["context"] == context:
            return status["state"]
    return None


def unresolved_delivery(identifier):
    for item in stable_releases():
        if item["draft"] or semver(item["tag_name"]) >= semver(TAG):
            continue
        tag = item["tag_name"]
        sha = item["target_commitish"]
        if not re.fullmatch("[0-9a-f]{40}", sha):
            raise ValueError("Неверная ревизия выпуска")
        prefix = f"ankiweb/{tag}/{identifier}/"
        seen = set()
        for status in pages(f"commits/{sha}/statuses"):
            context = status["context"]
            if not context.startswith(prefix) or context in seen:
                continue
            seen.add(context)
            if status["state"] not in {"success", "failure"}:
                return True
    return False


def predecessor_releases(goal):
    if goal not in {"acceptance", "delivery"}:
        raise ValueError("Неизвестная цель выбора предшественников")
    limit = semver(TAG)
    published = sorted(
        (
            r
            for r in stable_releases()
            if not r["draft"]
            and (
                semver(r["tag_name"]) <= limit
                if goal == "acceptance"
                else semver(r["tag_name"]) < limit
            )
        ),
        key=lambda r: semver(r["tag_name"]),
        reverse=True,
    )
    identifier = os.environ.get("ADDON_ID")
    selected = []
    delivered = False
    below_added = False
    for index, release in enumerate(published):
        tag = release["tag_name"]
        name = f"anki-toolkit-{tag[1:]}.ankiaddon"
        (asset,) = (a for a in release["assets"] if a["name"] == name)
        digest = asset["digest"]
        confirmed = False
        if identifier:
            sha = release["target_commitish"]
            if not re.fullmatch("[0-9a-f]{40}", sha):
                raise ValueError("Неверная ревизия выпуска")
            context = f"ankiweb/{tag}/{identifier}/{digest.removeprefix('sha256:')}"
            confirmed = delivery_state(sha, context) == "success"
            if confirmed and release.get("immutable") is not True:
                raise ValueError("Не подтверждена неизменяемость выпуска AnkiWeb")
        below = identifier and semver(tag) < limit
        if not index or confirmed or (below and not below_added):
            selected.append((release, name, digest))
        if below:
            below_added = True
        delivered = delivered or confirmed
        if not identifier:
            break
        if delivered and (goal == "delivery" or below_added):
            break
    if goal == "delivery" and identifier and not delivered:
        raise ValueError("Нет подтверждённой доставки предшественника AnkiWeb")
    return selected


def previous_packages():
    for release, name, digest in predecessor_releases("acceptance"):
        download_previous(release, name, digest)


def verify_previous(folder=Path("previous")):
    expected = {name: digest for _, name, digest in predecessor_releases("delivery")}
    actual = {path.name: "sha256:" + checksum(path) for path in folder.glob("*.ankiaddon")}
    if any(actual.get(name) != digest for name, digest in expected.items()):
        raise ValueError("Проверенный предшественник не совпадает с последней доставкой")


def download_previous(release, name, digest):
    tag = release["tag_name"]
    ref = api(f"git/ref/tags/{tag}")["object"]
    while ref["type"] == "tag":
        ref = api(f"git/tags/{ref['sha']}")["object"]
    if ref["type"] != "commit" or ref["sha"] != release["target_commitish"]:
        raise ValueError("Неверная ревизия предшественника")
    subprocess.run(
        ["gh", "release", "download", tag, "-R", REPO, "-p", name, "-D", "previous"], check=True
    )
    if "sha256:" + checksum(Path("previous") / name) != digest:
        raise ValueError("Повреждён архив предшественника")


def check():
    verify(DIST)
    _, release, previous = state()
    if not release or release["draft"]:
        notes(Path("CHANGELOG.md").read_text("utf8"), TAG, previous)


def main(args):
    commands = {"check": check, "previous": previous_packages, "publish": publish}
    if len(args) != 1 or args[0] not in commands:
        raise SystemExit("Ожидалась команда check, previous или publish")
    commands[args[0]]()


if __name__ == "__main__":
    main(sys.argv[1:])
