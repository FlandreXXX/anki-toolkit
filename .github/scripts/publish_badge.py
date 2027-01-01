"""Публикация одного файла без переключения рабочего дерева на ветку badges."""

import json
import os
import re
import subprocess


def git(*args: str, data: str | None = None) -> str:
    payload = data.encode() if data is not None else None
    return subprocess.check_output(["git", *args], input=payload).decode().rstrip("\r\n")


def publish(count: str) -> None:
    if not re.fullmatch(r"0|[1-9][0-9]{0,9}", count) or int(count) >= 2**32:
        raise ValueError("Некорректное число скачиваний.")
    badge = {"schemaVersion": 1, "label": "AnkiWeb downloads", "message": count, "color": "blue"}
    blob = git("hash-object", "-w", "--stdin", data=json.dumps(badge) + "\n")
    tree = git("mktree", data=f"100644 blob {blob}\tankiweb-downloads.json\n")
    ref = "refs/heads/badges"
    parent = []
    if git("ls-remote", "--refs", "origin", ref):
        git("fetch", "--no-tags", "--depth=1", "origin", ref)
        entry = git("ls-tree", "-z", "--format=%(objectmode) %(path)", "FETCH_HEAD")
        if entry != "100644 ankiweb-downloads.json\0":
            raise ValueError("Неожиданное содержимое ветки badges.")
        if git("rev-parse", "FETCH_HEAD^{tree}") == tree:
            return
        parent = ["-p", "FETCH_HEAD"]
    commit = git(
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit-tree",
        tree,
        *parent,
        "-m",
        f"chore(badges): {count} скачиваний AnkiWeb",
    )
    git("push", "origin", f"{commit}:{ref}")


def check_attempt() -> None:
    attempt = os.environ.get("READ_ATTEMPT")
    if not attempt or attempt != os.environ.get("GITHUB_RUN_ATTEMPT"):
        raise SystemExit(
            "Число прочитано в предыдущей попытке. Повторите весь запуск (Re-run all jobs)."
        )


if __name__ == "__main__":
    check_attempt()
    publish(os.environ["DOWNLOADS"])
