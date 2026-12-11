#!/usr/bin/env python3
# Адаптировано из anki-deck-toolkit, AGPL-3.0: 0ffbb13db03301a615e4187d0d2745146d547f7e.
"""Проверка накопительного комментария CodeRabbit и опубликованного PR."""

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from check_pr_body import is_automation_pr, normalize, validate, visible_lines

MARKER = "<!-- coderabbit-disposition -->"
HEADER = ("Итерация / reviewed HEAD", "Уровень", "Файл", "Влияние", "Решение", "Исправление")
DELIMITER = re.compile(r":?-+:?")
ITERATION = re.compile(r"([1-9][0-9]*)[ \t]*·[ \t]*`([0-9a-f]{8})`")
LEVELS = {"critical", "major", "minor", "trivial", "info", "none"}
DECISIONS = {
    "confirmed",
    "partially confirmed",
    "false positive",
    "stale",
    "duplicate",
    "out of scope",
    "unconfirmed",
    "clean",
}
API = "https://api.github.com"
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
LINK = re.compile(r'\s*<([^<>]+)>\s*;\s*rel="([a-z]+)"\s*')


class CheckError(Exception):
    """Невозможно достоверно проверить опубликованное состояние."""


def table_row(line):
    """Разделители определяются до обработки встроенной разметки GFM."""
    if (
        not line.strip()
        or len(line) - len(line.lstrip(" ")) > 3
        or not re.search(r"(?<!\\)\|", line)
    ):
        return None
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if re.search(r"(?<!\\)\|$", line):
        line = line[:-1]
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line)]


def delimiter(row):
    return bool(row and all(DELIMITER.fullmatch(cell) for cell in row))


def cell_text(cell):
    return re.sub(r"<!--.*?-->", "", cell).strip()


def report_rows(body):
    """Возвращает точные строки истории либо диагностический отказ."""
    body = normalize(body)
    raw = body.split("\n")
    visible = visible_lines(body, MARKER)
    if body.count(MARKER) != 1 or MARKER not in visible:
        raise CheckError("Нужен один видимый служебный маркер на отдельной строке")
    headers = [
        i
        for i, line in enumerate(visible)
        if table_row(line) == list(HEADER) and table_row(raw[i]) == list(HEADER)
    ]
    if len(headers) != 1:
        raise CheckError("Нужен один видимый заголовок таблицы CodeRabbit")
    start = headers[0]
    if (
        start
        and visible[start - 1].strip()
        and visible[start - 1] != MARKER
        and not re.match(r"^ {0,3}#{1,6} ", visible[start - 1])
    ):
        raise CheckError("Таблица должна начинаться на границе блока")
    if (
        start + 1 >= len(raw)
        or not delimiter(table_row(visible[start + 1]))
        or len(table_row(raw[start + 1]) or []) != 6
        or not delimiter(table_row(raw[start + 1]))
    ):
        raise CheckError("Нет корректной строки-разделителя из шести ячеек")
    history = []
    iteration = 0
    sha = ""
    clean = False
    stop = len(raw)
    for i in range(start + 2, len(raw)):
        line = visible[i]
        if not line.strip() or re.match(r"^ {0,3}(?:#{1,6} |>|[-*+] |[0-9]+[.)] )", line):
            stop = i
            break
        row = table_row(raw[i])
        if not row or len(row) != 6:
            raise CheckError(f"Строка {i + 1}: требуется шесть ячеек")
        if any(
            not re.sub(r"<[^<>]+>", "", cell_text(cell)).strip("`*_~ ") or "<!--" in cell_text(cell)
            for cell in row
        ):
            raise CheckError(f"Строка {i + 1}: пустая или неоднозначная ячейка")
        match = ITERATION.fullmatch(row[0])
        if not match or len(match[1]) > 12:
            raise CheckError(f"Строка {i + 1}: неверный номер итерации или SHA")
        number = int(match[1])
        if number == iteration + 1:
            iteration, sha, clean = number, match[2], False
        elif number != iteration or match[2] != sha or clean:
            raise CheckError(f"Строка {i + 1}: нарушена последовательность итераций или SHA")
        if row[4] not in DECISIONS:
            raise CheckError(f"Строка {i + 1}: неизвестное решение")
        if row[4] == "clean":
            if (history and history[-1][0] == number) or row[1:] != [
                "—",
                "—",
                "0 замечаний",
                "clean",
                "—",
            ]:
                raise CheckError(f"Строка {i + 1}: неверная строка clean")
            clean = True
        else:
            filename = row[2].strip("`")
            if (
                row[1] not in LEVELS
                or not filename
                or filename == "—"
                or "/" in filename
                or "\\" in filename
                or re.search(r":\d+$", filename)
            ):
                raise CheckError(f"Строка {i + 1}: неверный уровень или имя файла")
        history.append((number, raw[i]))
    if not history:
        raise CheckError("Нет строк завершённых итераций")
    for i, line in enumerate(visible):
        if start <= i < stop:
            continue
        row = table_row(line)
        if row and (
            line.lstrip().startswith("|") or len(row) == 6 or re.match(r"^[1-9][0-9]*\s*·", row[0])
        ):
            raise CheckError(f"Строка {i + 1}: вторая таблица или оторванная строка")
        if row and i + 1 < len(visible) and delimiter(table_row(visible[i + 1])):
            raise CheckError("Вторая видимая таблица")
    return history


def validate_comment(body, previous=None):
    try:
        rows = report_rows(body)
        if previous is not None:
            old = report_rows(previous)
            if rows[: len(old)] != old or (
                len(rows) > len(old) and rows[len(old)][0] <= old[-1][0]
            ):
                raise CheckError("История опубликованных итераций изменена")
    except CheckError as exc:
        return [str(exc)]
    return []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Токен не отправляется по адресу перенаправления.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def positive_id(value):
    return type(value) is int and value > 0


def get_json(path, token):
    request = urllib.request.Request(
        API + path,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": "Bearer " + token,
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "pr-disposition-validator",
        },
    )
    opener = urllib.request.build_opener(NoRedirect)
    for attempt in range(3):
        try:
            with opener.open(request, timeout=30) as response:
                if 500 <= response.status <= 599:
                    retry = True
                elif response.status != 200:
                    raise CheckError("GitHub API вернул неожиданный HTTP-статус")
                else:
                    return json.load(response), response.headers.get("Link")
        except urllib.error.HTTPError as exc:
            retry = 500 <= exc.code <= 599
            exc.close()
            if not retry:
                raise CheckError("GitHub API вернул неожиданный HTTP-статус") from None
        except (OSError, http.client.HTTPException):
            retry = True
        except (ValueError, UnicodeError):
            raise CheckError("Некорректный JSON GitHub API") from None
        if retry and attempt < 2:
            time.sleep(0.1 * (attempt + 1))
            continue
        raise CheckError("Не удалось получить ответ GitHub API после повторов") from None
    raise CheckError("Не удалось получить ответ GitHub API")


def next_page(link, path, current):
    if link is None:
        return None
    relations = {}
    for item in link.split(","):
        match = LINK.fullmatch(item)
        if not match or match[2] in relations:
            raise CheckError("Некорректный заголовок пагинации GitHub API")
        relations[match[2]] = match[1]
    if "next" not in relations:
        return None
    try:
        url = urllib.parse.urlsplit(relations["next"])
        params = urllib.parse.parse_qs(url.query, strict_parsing=True)
    except ValueError:
        raise CheckError("Некорректная ссылка следующей страницы") from None
    resource = re.fullmatch(r"/repos/[^/]+/[^/]+(/issues/[1-9][0-9]*/comments)", path)
    canonical = resource and re.fullmatch(
        r"/repositories/[1-9][0-9]*" + re.escape(resource[1]), url.path
    )
    if (
        url.scheme != "https"
        or url.netloc != "api.github.com"
        or (url.path != path and not canonical)
        or url.fragment
        or params != {"page": [str(current + 1)], "per_page": ["100"]}
    ):
        raise CheckError("Недопустимая ссылка следующей страницы")
    return current + 1


def list_comments(repository, number, token):
    path = f"/repos/{repository}/issues/{number}/comments"
    page = 1
    comments = []
    ids = set()
    while True:
        if page > 10000:
            raise CheckError("Превышен предел страниц комментариев")
        data, link = get_json(f"{path}?per_page=100&page={page}", token)
        if not isinstance(data, list) or len(data) > 100:
            raise CheckError("Некорректная страница комментариев GitHub API")
        for comment in data:
            if (
                not isinstance(comment, dict)
                or not positive_id(comment.get("id"))
                or comment.get("issue_url") != API + f"/repos/{repository}/issues/{number}"
            ):
                raise CheckError("Некорректный ID комментария GitHub API")
            if comment["id"] in ids or not isinstance(comment.get("body"), str):
                raise CheckError("Повторный ID или некорректное тело комментария")
            ids.add(comment["id"])
            comments.append(comment)
        following = next_page(link, path, page)
        if following is None:
            if len(data) < 100:
                return comments
            following = page + 1
        if not data:
            raise CheckError("Пустая страница содержит ссылку продолжения")
        page = following


def validate_comments(comments, author_id):
    marked = [comment for comment in comments if MARKER in comment["body"]]
    if len(marked) > 1:
        return ["Найдено несколько служебных комментариев CodeRabbit"]
    if not marked:
        return []
    comment = marked[0]
    user = comment.get("user")
    if not isinstance(user, dict) or not positive_id(user.get("id")) or user["id"] != author_id:
        return ["Автор служебного комментария CodeRabbit не является автором PR"]
    return validate_comment(comment["body"])


def snapshot(pr, repository, number):
    try:
        author = pr["user"]
        head, base = pr["head"], pr["base"]
        body = pr["body"]
        result = (
            pr["number"],
            author["id"],
            author["login"],
            author["type"],
            head["sha"],
            head["ref"],
            head["repo"]["full_name"],
            base["sha"],
            base["ref"],
            base["repo"]["full_name"],
            body,
            pr["state"],
            pr["draft"],
        )
    except (KeyError, TypeError):
        raise CheckError("Некорректный объект PR из GitHub API") from None
    if (
        not positive_id(result[0])
        or result[0] != number
        or not positive_id(result[1])
        or not all(isinstance(result[i], str) and result[i] for i in range(2, 10))
        or not SHA.fullmatch(result[4])
        or not SHA.fullmatch(result[7])
        or result[9] != repository
        or (body is not None and not isinstance(body, str))
        or result[11] != "open"
        or type(result[12]) is not bool
    ):
        raise CheckError("Некорректные поля PR из GitHub API")
    return result


def run(env):
    repository = env.get("GITHUB_REPOSITORY", "")
    number_text = env.get("PR_NUMBER", "")
    token = env.get("GITHUB_TOKEN", "")
    event_path = env.get("GITHUB_EVENT_PATH", "")
    if (
        not REPOSITORY.fullmatch(repository)
        or any(part in {".", ".."} for part in repository.split("/"))
        or not re.fullmatch(r"[1-9][0-9]{0,14}", number_text)
    ):
        raise CheckError("Некорректные GITHUB_REPOSITORY или PR_NUMBER")
    if not token or not event_path or any(not 33 <= ord(c) <= 126 for c in token):
        raise CheckError("Отсутствуют или некорректны GITHUB_TOKEN или GITHUB_EVENT_PATH")
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        event_pr = event["pull_request"]
        event_repo = event["repository"]["full_name"]
    except (OSError, ValueError, KeyError, TypeError):
        raise CheckError("Некорректный файл события pull_request") from None
    number = int(number_text)
    if event_repo != repository:
        raise CheckError("Репозиторий события не совпадает")
    expected = snapshot(event_pr, repository, number)
    path = f"/repos/{repository}/pulls/{number}"
    pr, _ = get_json(path, token)
    if snapshot(pr, repository, number) != expected:
        raise CheckError("PR изменился после события: требуется новая проверка")
    problems = [] if is_automation_pr({"pull_request": pr}) else validate(pr["body"] or "")
    comments = list_comments(repository, number, token)
    if type(pr.get("comments")) is not int or pr["comments"] != len(comments):
        raise CheckError("Число комментариев не совпадает с метаданными PR")
    problems.extend(validate_comments(comments, expected[1]))
    if list_comments(repository, number, token) != comments:
        raise CheckError("Комментарии изменились во время проверки")
    current, _ = get_json(path, token)
    if snapshot(current, repository, number) != expected or current.get("comments") != len(
        comments
    ):
        raise CheckError("PR изменился во время проверки")
    return problems


def safe_message(message):
    return "".join(c if ord(c) >= 32 and ord(c) != 127 else " " for c in str(message))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comment-file", type=Path)
    parser.add_argument("--previous-file", type=Path)
    args = parser.parse_args()
    if args.previous_file and not args.comment_file:
        parser.error("--previous-file требует --comment-file")
    try:
        if args.comment_file:
            previous = (
                args.previous_file.read_text(encoding="utf-8") if args.previous_file else None
            )
            problems = validate_comment(args.comment_file.read_text(encoding="utf-8"), previous)
        else:
            problems = run(os.environ)
    except (CheckError, OSError, UnicodeError) as exc:
        message = safe_message(exc) if isinstance(exc, CheckError) else "Не удалось прочитать файл"
        print("Не удалось выполнить проверку: " + message, file=sys.stderr)
        return 2
    for problem in problems:
        print("Ошибка: " + safe_message(problem), file=sys.stderr)
    if not problems:
        print("Структура соответствует контракту")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
