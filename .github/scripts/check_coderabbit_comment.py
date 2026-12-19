#!/usr/bin/env python3
"""Проверка опубликованного описания PR и накопительного отчёта CodeRabbit.

Локальный режим `--comment-file` проверяет точное содержимое отчёта в UTF-8 без
токена; `--previous-file` сверяет сохранность ранее опубликованных строк. Режим
без `--comment-file` читает актуальное описание PR и комментарии обсуждения
через GitHub API. Отсутствие отчёта допустимо; API проверяет текущий формат. Историю
сравнивает локальный режим с явно переданным предыдущим снимком.

Коды возврата: 0 — документ валиден, 1 — нарушение контракта,
2 — проверка не выполнена.

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
"""

import argparse
import html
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

from check_pr_body import is_automation_pr, validate
from markdown_subset import (
    DELIMITER_CELL,
    TABLE_DELIMITER,
    TABLE_HEADER,
    TABLE_ROW,
    Line,
    normalize,
    parse,
    table_cells,
    unterminated_lines,
    visible_lines,
)

MARKER = "<!-- coderabbit-disposition -->"
TABLE_COLUMNS = (
    "Итерация / reviewed HEAD",
    "Уровень",
    "Файл",
    "Влияние",
    "Решение",
    "Исправление",
)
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
ITERATION = re.compile(r"^([1-9]\d*)\s*·\s*`([0-9a-f]{8})`$")
# HTML-разметка в ячейке не является её отображаемым содержимым.
MARKUP = re.compile(r"<[^>]*>")
SENTINEL = "CODERABBIT_MARKER_LOCATION_SENTINEL"
API = "https://api.github.com"
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
LINK = re.compile(r'\s*<([^<>]+)>\s*;\s*rel="([a-z]+)"\s*')
SNAPSHOT_ATTEMPTS = 4
SNAPSHOT_RETRY_DELAY = 1.0


class CheckError(Exception):
    """Невозможно достоверно проверить опубликованное состояние."""


class _CommentsChanged(Exception):
    """Список комментариев изменился между чтениями; нужен новый стабильный снимок."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Токен никогда не отправляется на иной адрес после перенаправления.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def positive_id(value):
    return type(value) is int and value > 0


def displayed(text):
    """Отображаемый текст ячейки: без HTML-разметки."""
    return html.unescape(MARKUP.sub("", text)).strip()


def iteration_number(digits):
    """Номер итерации без неконтролируемого преобразования длинной строки."""
    try:
        return int(digits)
    except ValueError:
        return None


def report_table(lines):
    """Строки единственной видимой таблицы отчёта или список ошибок.

    Границы ячеек берутся из исходной строки: по GFM они находятся до обработки
    встроенной разметки, поэтому HTML-комментарий не меняет их количество и не
    создаёт канонический заголовок.
    """
    headers = [
        number
        for number, line in enumerate(lines)
        if line.kind == TABLE_HEADER and line.cells == TABLE_COLUMNS and not line.context
    ]
    if not headers:
        return None, ["отсутствует заголовок накопительной таблицы"]
    if len(headers) > 1:
        return None, ["заголовок накопительной таблицы повторяется: нужна одна таблица"]
    start = headers[0]
    delimiter = lines[start + 1] if start + 1 < len(lines) else None
    if (
        delimiter is None
        or delimiter.kind != TABLE_DELIMITER
        or delimiter.context
        or len(delimiter.cells) != len(TABLE_COLUMNS)
        or not all(DELIMITER_CELL.match(cell) for cell in delimiter.cells)
    ):
        return None, [
            "за заголовком таблицы нет строки-разделителя "
            f"из {len(TABLE_COLUMNS)} столбцов: GitHub не соберёт таблицу"
        ]
    rows = []
    end = len(lines)
    for offset in range(start + 2, len(lines)):
        line = lines[offset]
        if line.kind != TABLE_ROW or line.context:
            end = offset
            break
        rows.append(line)
    if not rows:
        return None, ["в таблице отсутствует строка завершённой итерации"]
    # После разрыва отклоняем вероятные продолжения таблицы, включая строки
    # без внешних «|» и повреждённый reviewed HEAD.
    errors = []
    for line in lines[end:]:
        if line.context or not line.visible:
            continue
        cells = table_cells(line.source) or ()
        if cells and (
            line.source.lstrip().startswith("|")
            or len(cells) == len(TABLE_COLUMNS)
            or re.match(r"^[1-9]\d*\s*·", cells[0])
        ):
            errors.append(f"строка оторвана от накопительной таблицы: {line.text}")
    return rows, errors


def row_errors(rows):
    """Формат и последовательность непрерывных итераций."""
    errors = []
    clean_rows = {}
    group_sizes: dict[int, int] = {}
    last_number = 0
    last_sha = ""
    for index, row in enumerate(rows, 1):
        cells, visible = row.cells, row.masked_cells
        if len(cells) != len(TABLE_COLUMNS):
            errors.append(f"строка {index}: {len(cells)} столбцов вместо {len(TABLE_COLUMNS)}")
            continue
        if not all(displayed(cell) for cell in visible):
            errors.append(f"строка {index}: есть пустые ячейки")
            continue
        match = ITERATION.match(cells[0])
        if not match:
            errors.append(f"строка {index}: первая ячейка должна быть «N · `8-значный SHA`»")
            continue
        number = iteration_number(match.group(1))
        if number is None:
            errors.append(f"строка {index}: номер итерации слишком велик для последовательности")
            continue
        sha = match.group(2)
        if number != last_number:
            if number != last_number + 1:
                errors.append(
                    f"строка {index}: итерации должны идти непрерывно; "
                    f"после {last_number} ожидалась {last_number + 1}, получена {number}"
                )
            last_number, last_sha = number, sha
        elif sha != last_sha:
            errors.append(f"строка {index}: строки одной итерации ссылаются на разные SHA")
        group_sizes[number] = group_sizes.get(number, 0) + 1
        level, filename, effect, decision, fix = visible[1:]
        if decision == "clean":
            if (level, filename, fix) != ("—", "—", "—") or effect != "0 замечаний":
                errors.append(
                    f"строка {index}: строка clean требует «—» в «Уровень», «Файл», "
                    "«Исправление» и «0 замечаний» в «Влияние»"
                )
            clean_rows[number] = index
            continue
        if decision not in DECISIONS:
            errors.append(f"строка {index}: недопустимое решение «{decision}»")
        if level not in LEVELS:
            errors.append(f"строка {index}: недопустимый уровень «{level}»")
        name = filename.strip("`").strip()
        if not name or name == "—":
            errors.append(f"строка {index}: в «Файл» нужно имя файла")
        elif re.search(r":\d+$", name):
            errors.append(f"строка {index}: в «Файл» указывается имя файла без номера строки")
        elif "/" in name or re.search(r"\\(?!\|)", name):
            errors.append(f"строка {index}: в «Файл» указывается имя без каталогов")
    for number, index in clean_rows.items():
        if group_sizes.get(number, 0) > 1:
            errors.append(
                f"строка {index}: clean занимает всю итерацию и не сочетается с другими строками"
            )
    return errors


def marker_errors(text):
    """Маркер: ровно один, отдельной строкой и видимый."""
    if text.count(MARKER) != 1:
        return ["маркер должен встречаться ровно один раз"]
    if MARKER not in text.split("\n"):
        return ["маркер должен занимать отдельную строку"]
    lines = text.split("\n")
    marker_line = lines.index(MARKER)
    visible = visible_lines(text.replace(MARKER, SENTINEL))
    if visible[marker_line].strip() != SENTINEL:
        return ["маркер скрыт внутри комментария, кода, цитаты или HTML-блока"]
    return []


def validate_comment(text):
    """Проверить один документ отчёта без сравнения с историей."""
    text = normalize(text)
    lines = parse(text)
    errors = [
        f"строка {line.number}: «--!>» не завершает HTML-комментарий в GFM; "
        "структура неоднозначна, используйте «-->»"
        for line in lines
        if line.ambiguous
    ]
    errors.extend(
        f"строка {number}: HTML-комментарий не закрыт до конца контейнера; "
        "GitHub может скрыть остаток документа, закройте его «-->»"
        for number in unterminated_lines(lines)
    )
    marker = marker_errors(text)
    if marker:
        return errors + marker
    rows, problems = report_table(lines)
    if rows is None:
        return errors + problems
    return errors + problems + row_errors(rows)


def _row_key(line: Line) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return line.cells, line.masked_cells


def validate_history(previous, current):
    """Сохранить ранее опубликованные строки при обновлении отчёта."""
    previous = normalize(previous)
    if marker_errors(previous):
        return ["предыдущий отчёт не содержит видимого маркера отдельной строкой"]
    old_rows, problems = report_table(parse(previous))
    if old_rows is None or problems:
        return ["предыдущий отчёт не содержит корректной таблицы: " + problems[0]]
    new_rows, problems = report_table(parse(normalize(current)))
    if new_rows is None or problems:
        return ["новый отчёт не содержит корректной таблицы: " + problems[0]]
    if len(new_rows) < len(old_rows):
        return ["предыдущие строки отчёта удалены"]
    for index, row in enumerate(old_rows, 1):
        if _row_key(new_rows[index - 1]) != _row_key(row):
            return [f"строка {index} ранее опубликованного отчёта изменена"]
    if len(new_rows) > len(old_rows):
        last_old = _iteration_number(old_rows[-1])
        first_new = _iteration_number(new_rows[len(old_rows)])
        if first_new <= last_old:
            return [
                "новая строка дописана в завершённую итерацию: "
                "допустимо только добавление полных новых итераций"
            ]
    return []


def _iteration_number(row: Line) -> int:
    match = ITERATION.match(row.cells[0])
    if not match:
        return 0
    return iteration_number(match.group(1)) or 0


def validate_comment_file(comment_path, previous_path):
    """Прочитать локальные файлы и вернуть нарушения или исключение ввода."""
    if not comment_path.is_file():
        raise CheckError(f"Файл комментария не найден: {comment_path}")
    comment = comment_path.read_text(encoding="utf-8")
    previous = None
    if previous_path is not None:
        if not previous_path.is_file():
            raise CheckError(f"Файл предыдущего снимка не найден: {previous_path}")
        previous = previous_path.read_text(encoding="utf-8")
    problems = validate_comment(comment)
    if previous is not None:
        problems = problems + validate_history(previous, comment)
    return problems


def rate_limit_delay(headers):
    """Не ждать дольше минуты за попытку и не повторять запрос до снятия лимита."""
    seconds = headers.get("Retry-After")
    if seconds is not None and re.fullmatch(r"[0-9]{1,3}", seconds):
        delay = int(seconds)
    elif headers.get("X-RateLimit-Remaining") == "0" and re.fullmatch(
        r"[0-9]{1,12}", headers.get("X-RateLimit-Reset", "")
    ):
        delay = max(0, int(headers["X-RateLimit-Reset"]) - int(time.time()))
    else:
        return None
    return delay if delay <= 60 else None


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
        delay = 0.1 * (attempt + 1)
        try:
            with opener.open(request, timeout=30) as response:
                if 500 <= response.status <= 599:
                    retry = True
                elif response.status != 200:
                    raise CheckError("GitHub API вернул неожиданный HTTP-статус")
                else:
                    return json.load(response), response.headers.get("Link")
        except urllib.error.HTTPError as exc:
            exc.close()
            retry = 500 <= exc.code <= 599
            if exc.code in (403, 429):
                wait = rate_limit_delay(exc.headers)
                if wait is not None:
                    delay = wait
                    retry = True
            if not retry:
                raise CheckError("GitHub API вернул неожиданный HTTP-статус") from None
        except (OSError, urllib.error.URLError, http.client.HTTPException):
            retry = True
        except (ValueError, UnicodeError):
            raise CheckError("Некорректный JSON GitHub API") from None
        if retry and attempt < 2:
            time.sleep(delay)
            continue
        # Исключения могут содержать URL, тело ответа или токен.
        raise CheckError("Не удалось получить ответ GitHub API после повторов") from None


def next_page(link, path, current):
    """Проверить Link, не переходя по недоверенному URL с токеном."""
    if link is None:
        return None
    relations = {}
    for item in link.split(","):
        match = LINK.fullmatch(item)
        if not match or match.group(2) in relations:
            raise CheckError("Некорректный заголовок пагинации GitHub API")
        relations[match.group(2)] = match.group(1)
    if "next" not in relations:
        return None
    try:
        url = urllib.parse.urlsplit(relations["next"])
        params = urllib.parse.parse_qs(url.query, strict_parsing=True)
    except ValueError as exc:
        raise CheckError("Некорректная ссылка следующей страницы") from exc
    resource = re.fullmatch(r"/repos/[^/]+/[^/]+(/issues/[1-9][0-9]*/comments)", path)
    canonical = resource and re.fullmatch(
        r"/repositories/[1-9][0-9]*" + re.escape(resource.group(1)), url.path
    )
    if (
        url.scheme != "https"
        or url.netloc != "api.github.com"
        or (url.path != path and not canonical)
        or url.fragment
        or set(params) != {"page", "per_page"}
        or params["page"] != [str(current + 1)]
        or params["per_page"] != ["100"]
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
            if not isinstance(comment, dict) or not positive_id(comment.get("id")):
                raise CheckError("Некорректный ID комментария GitHub API")
            if comment["id"] in ids:
                raise CheckError("Повторный ID комментария при пагинации")
            ids.add(comment["id"])
            if not isinstance(comment.get("body"), str):
                raise CheckError("Некорректное тело комментария GitHub API")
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
    """Отчёт: отсутствие допустимо; найденный — единственный, авторский и валидный."""
    marked = []
    for comment in comments:
        body = comment["body"]
        if MARKER in body or (
            TABLE_COLUMNS[0] in body
            and any(
                line.kind == TABLE_HEADER and line.cells == TABLE_COLUMNS and not line.context
                for line in parse(normalize(body))
            )
        ):
            marked.append(comment)
    if len(marked) > 1:
        return ["Найдено несколько служебных комментариев CodeRabbit"]
    if not marked:
        return []
    comment = marked[0]
    user = comment.get("user")
    if not isinstance(user, dict) or not positive_id(user.get("id")) or user["id"] != author_id:
        return ["Автор служебного комментария CodeRabbit не является автором PR"]
    return validate_comment(comment["body"])


def run(env):
    for attempt in range(SNAPSHOT_ATTEMPTS):
        try:
            return _run_once(env)
        except _CommentsChanged:
            if attempt + 1 >= SNAPSHOT_ATTEMPTS:
                break
            # Боты публикуют сводки в первые секунды после создания PR; повторяем
            # чтение целиком, пока снимок описания и комментариев не стабилизируется.
            time.sleep(SNAPSHOT_RETRY_DELAY * 2**attempt)
    raise CheckError("Комментарии изменились во время проверки: запустите её повторно")


def _run_once(env):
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
        event_number = event_pr["number"]
        event_sha = event_pr["head"]["sha"]
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        raise CheckError("Некорректный файл события pull_request") from exc
    number = int(number_text)
    if (
        event_repo != repository
        or not positive_id(event_number)
        or event_number != number
        or not isinstance(event_sha, str)
        or not SHA.fullmatch(event_sha)
    ):
        raise CheckError("Номер, репозиторий или HEAD события некорректны")
    pr, _ = get_json(f"/repos/{repository}/pulls/{number}", token)
    try:
        author = pr["user"]
        author_id = author["id"]
        login = author["login"]
        head = pr["head"]
        branch = head["ref"]
        sha = head["sha"]
        body = pr["body"]
        pr_number = pr["number"]
    except (KeyError, TypeError) as exc:
        raise CheckError("Некорректный объект PR из GitHub API") from exc
    if (
        not positive_id(pr_number)
        or pr_number != number
        or not positive_id(author_id)
        or not isinstance(login, str)
        or not login
        or not isinstance(branch, str)
        or not branch
        or not isinstance(sha, str)
        or not SHA.fullmatch(sha)
        or (body is not None and not isinstance(body, str))
    ):
        raise CheckError("Некорректные поля PR из GitHub API")
    if sha != event_sha:
        raise CheckError("HEAD PR изменился после события: требуется новая проверка")
    # API возвращает актуальное опубликованное описание, а не устаревшее из события.
    problems = [] if is_automation_pr({"pull_request": pr}) else validate(body or "")
    comments = list_comments(repository, number, token)
    problems.extend(validate_comments(comments, author_id))
    # PR мог измениться во время постраничного чтения комментариев; не выдавать
    # результат на основе смешанных версий опубликованных метаданных и описания.
    current, _ = get_json(f"/repos/{repository}/pulls/{number}", token)
    try:
        before = (
            pr["number"],
            pr["user"]["id"],
            pr["user"]["login"],
            pr["head"]["sha"],
            pr["head"]["ref"],
            pr["body"],
        )
        after = (
            current["number"],
            current["user"]["id"],
            current["user"]["login"],
            current["head"]["sha"],
            current["head"]["ref"],
            current["body"],
        )
    except (KeyError, TypeError) as exc:
        raise CheckError("Некорректный PR при повторном чтении") from exc
    if not positive_id(after[0]) or not positive_id(after[1]) or after != before:
        raise CheckError("PR изменился во время проверки: запустите её повторно")
    if comments != list_comments(repository, number, token):
        raise _CommentsChanged
    return problems


def safe_message(message):
    # Не позволять данным из PR сформировать команду рабочего процесса или управляющие строки.
    return "".join(c if ord(c) >= 32 and ord(c) != 127 else " " for c in str(message))


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comment-file", type=Path, help="точное содержимое отчёта")
    parser.add_argument(
        "--previous-file",
        type=Path,
        help="снимок опубликованного комментария до обновления",
    )
    args = parser.parse_args(argv)
    if args.previous_file is not None and args.comment_file is None:
        print(
            "Не удалось проверить комментарий: --previous-file требует --comment-file",
            file=sys.stderr,
        )
        return 2
    try:
        if args.comment_file is not None:
            problems = validate_comment_file(args.comment_file, args.previous_file)
        else:
            problems = run(os.environ)
    except CheckError as exc:
        print("Не удалось проверить публикацию: " + safe_message(exc), file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as exc:
        print("Не удалось прочитать файл: " + safe_message(exc), file=sys.stderr)
        return 2
    if problems:
        for problem in problems:
            print("Ошибка: " + safe_message(problem), file=sys.stderr)
        return 1
    print("Описание PR и отчёт CodeRabbit соответствуют контракту")
    return 0


if __name__ == "__main__":
    sys.exit(main())
