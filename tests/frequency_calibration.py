"""Локальная сверка полных таблиц и предложений. Выводятся только агрегаты."""

import json
import os
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from hashlib import file_digest, sha256
from pathlib import Path
from statistics import correlation, mean, median
from time import perf_counter

from anki_toolkit.core.text import reading_key, term_key
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.lexical import facts
from anki_toolkit.modules.frequency import Analyzer, Request, Result, _pos_compatible
from anki_toolkit.modules.frequency.expressions import Token, token
from anki_toolkit.modules.frequency.model import PROFILE, Sample, calculate, points

type RowKey = tuple[str, str, str, str]

SNAPSHOTS = {
    "bccwj-suw": (
        "1.0",
        "abdc1e9b1a4618cd4662f4d1469e62cab082167afb526267da4c7919d8d69801",
    ),
    "cejc-suw": (
        "202209",
        "523f71c2ee5065cf5852dab4a0d97fefe2379fd2c9f4271ca6ba922094429e3e",
    ),
    "tatoeba-jpn": (
        "d5e0c21f581273e31b9f69e988e95942448b11e0bcfbdf144d61643ebb6031b6",
        "d5e0c21f581273e31b9f69e988e95942448b11e0bcfbdf144d61643ebb6031b6",
    ),
    "jmdict": (
        "2026-12-11",
        "1511028fa0ebd8572ee539195c8844f056859e9455381ef8fd817360e343a660",
    ),
}
BANDS = (
    (0, 0, "0"),
    (1, 9, "1–9"),
    (10, 24, "10–24"),
    (25, 39, "25–39"),
    (40, 54, "40–54"),
    (55, 69, "55–69"),
    (70, 84, "70–84"),
    (85, 94, "85–94"),
    (95, 100, "95–100"),
)
LIMITATIONS = (
    "жанровые пропорции BCCWJ и демографические/ситуативные срезы CEJC "
    "пересекаются и не дают независимых страт; временные периоды корпусов различаются; "
    "жанр и период Tatoeba неизвестны; агрегированные строки не различают значения "
    "внутри одной леммы; распределение по документам неизвестно"
)
PHRASES = [
    "雪が降る",
    "雨が降る",
    "気になる",
    "気を付ける",
    "目を通す",
    "食べた",
    "学校に行く",
    "水を飲む",
    "本を読む",
    "桜が咲く",
    "駅まで歩く",
    "電話をかける",
    "手に入れる",
    "顔を洗う",
    "お腹が空く",
    "役に立つ",
    "日本語を勉強する",
    "頭が痛い",
    "山に登る",
    "空を飛ぶ",
]
BASE = replace(PROFILE, beta=0.5)
PROFILES = [
    replace(PROFILE, beta=0.5),
    replace(PROFILE, beta=0),
    PROFILE,
    replace(PROFILE, beta=1),
    replace(BASE, k=5),
    replace(BASE, k=80),
    replace(BASE, written=0.5),
    replace(BASE, written=0.9),
    replace(BASE, lower=0.001),
    replace(BASE, upper=2000),
]


@dataclass(frozen=True, slots=True)
class LexicalGroup:
    id: str
    rows: tuple[RowKey, ...]
    anchors: frozenset[tuple[str, int]] = frozenset()


def sample(path: Path) -> tuple[dict[RowKey, int | None], int]:
    counts: dict[RowKey, int | None] = {}
    total = 0
    with path.open(encoding="utf-8") as stream:
        next(stream)
        for line in stream:
            fields = line.split("\t", 8)
            count = int(fields[6]) if fields[6] else None
            if count is not None:
                total += count
            if fields[2]:
                key = (fields[1], fields[2], fields[3], fields[4])
                previous = counts.get(key, 0)
                counts[key] = None if count is None or previous is None else previous + count
    return counts, total


def paired_counts(
    written: Mapping[RowKey, int | None], spoken: Mapping[RowKey, int | None]
) -> tuple[dict[RowKey, int], dict[RowKey, int], int]:
    left: dict[RowKey, int] = {}
    right: dict[RowKey, int] = {}
    excluded = 0
    for key in sorted(written.keys() & spoken.keys()):
        first, second = written[key], spoken[key]
        if first is None or second is None:
            excluded += 1
            continue
        left[key] = first
        right[key] = second
    return left, right, excluded


def digest(term: str):
    return sha256(term.encode()).digest()


def verify_snapshots(revisions: dict[str, tuple[str, str]]) -> None:
    for name in ("jmdict", "bccwj-suw", "cejc-suw", "tatoeba-jpn"):
        revision, checksum = SNAPSHOTS[name]
        actual = revisions.get(name)
        if actual is None:
            raise SystemExit(f"Калибровка остановлена: обязательный снимок {name} не установлен.")
        if actual != (revision, checksum):
            raise SystemExit(
                f"Калибровка остановлена: снимок {name} имеет ревизию {actual[0]!r} "
                f"и SHA-256 {actual[1]}, ожидались {revision!r} и {checksum}."
            )


def verify_inputs(
    revisions: dict[str, tuple[str, str]],
    written: Path,
    spoken: Path,
    japanese: Path,
) -> None:
    verify_snapshots(revisions)
    for name, path in zip(
        ("bccwj-suw", "cejc-suw", "tatoeba-jpn"), (written, spoken, japanese), strict=True
    ):
        if not path.is_file():
            raise SystemExit(f"Калибровка остановлена: отсутствует файл {name}: {path}.")
        with path.open("rb") as stream:
            actual = file_digest(stream, "sha256").hexdigest()
        expected = SNAPSHOTS[name][1]
        if actual != expected:
            raise SystemExit(
                f"Калибровка остановлена: SHA-256 файла {name} ({path}) равен {actual}, "
                f"ожидался {expected}."
            )


def _row_anchors(keys: Iterable[RowKey], view) -> dict[RowKey, set[tuple[str, int]]]:
    anchors_by_key: dict[RowKey, set[tuple[str, int]]] = {}
    lexical_cache: dict[str, list] = {}
    for key in sorted(set(keys)):
        reading, lemma, _, _ = key
        spelling = term_key(lemma)
        if spelling not in lexical_cache:
            lexical_cache[spelling] = list(view.lexical(spelling))
        wanted = reading_key(reading)
        anchors = set()
        for entry in lexical_cache[spelling]:
            for fact in facts(lemma, entry, "", ""):
                if reading_key(fact.reading) == wanted:
                    anchors.update((entry["id"], index) for index, _ in fact.senses)
        anchors_by_key[key] = anchors
    return anchors_by_key


def _grouped(
    keys: Iterable[RowKey],
    anchors_by_key: dict[RowKey, set[tuple[str, int]]],
    bucket: Callable[[RowKey], object],
) -> list[tuple[set[tuple[str, int]], list[RowKey]]]:
    groups: list[tuple[object, set[tuple[str, int]], list[RowKey]]] = []
    for key in sorted(set(keys)):
        anchors = anchors_by_key[key]
        category = bucket(key)
        for group_category, common, rows in groups:
            if group_category == category and anchors and common == anchors:
                rows.append(key)
                break
        else:
            groups.append((category, set(anchors), [key]))
    return [(common, rows) for _, common, rows in groups]


def lexical_groups(keys, view) -> tuple[LexicalGroup, ...]:
    anchors_by_key = _row_anchors(keys, view)
    result = []
    for common, rows in _grouped(keys, anchors_by_key, lambda _: None):
        identifiers = sorted(f"jmdict:{entry}:{index}" for entry, index in common)
        identifier = (
            "|".join(identifiers)
            if identifiers
            else "row:" + json.dumps(list(rows[0]), ensure_ascii=False)
        )
        anchors = frozenset(anchor for row in rows for anchor in anchors_by_key[row])
        result.append(LexicalGroup(identifier, tuple(sorted(rows)), anchors))
    return tuple(sorted(result, key=lambda group: group.id))


def _row_positions(key: RowKey, analyzer: Analyzer) -> tuple[str, ...]:
    reading, lemma, pos, _ = key
    wanted = reading_key(reading)
    positions = tuple(
        form_pos
        for form_reading, form_pos in analyzer.lexicon(term_key(lemma))
        if form_reading == wanted and _pos_compatible(pos, form_pos)
    )
    return positions or (pos,)


def aggregated_keys(keys: Iterable[RowKey], view, analyzer: Analyzer) -> set[RowKey]:
    keys = set(keys)
    anchors_by_key = _row_anchors(keys, view)
    buckets: dict[tuple[str, str, str], list[RowKey]] = defaultdict(list)
    for key in sorted(set(keys)):
        for pos in _row_positions(key, analyzer):
            buckets[(reading_key(key[0]), pos, key[3])].append(key)
    aggregated: set[RowKey] = set()
    for rows in buckets.values():
        if len(rows) < 2:
            continue
        for _, group in _grouped(rows, anchors_by_key, lambda _: None):
            if len(group) > 1:
                aggregated.update(group)
    return aggregated


def word_requests(keys: Iterable[RowKey]) -> list[Request]:
    return [
        Request(key[1], "word", key[0], key[2], key[3] or None, exact_sublemma=True) for key in keys
    ]


def sequence_confirms(result: Result) -> bool:
    if result.identity is None or len(result.sequence) != 1:
        return False
    lemma, pos0, pos1, pos2, pos3, reading = result.sequence[0]
    pos = "-".join(part for part in (pos0, pos1, pos2, pos3) if part != "*")
    return (
        term_key(lemma) == term_key(result.identity.lemma)
        and reading_key(reading) == result.identity.reading
        and pos == result.identity.pos
    )


def select_groups(groups: tuple[LexicalGroup, ...], limit: int = 4096) -> tuple[LexicalGroup, ...]:
    if limit <= 0:
        return ()
    ordered = sorted(groups, key=lambda group: (digest(group.id), group.id))
    selected: list[LexicalGroup] = []
    size = 0
    for group in ordered:
        if size + len(group.rows) > limit:
            continue
        selected.append(group)
        size += len(group.rows)
        if size == limit:
            break
    return tuple(selected)


def _homonyms(groups: tuple[LexicalGroup, ...]) -> dict[str, bool]:
    spellings: dict[str, set[str]] = defaultdict(set)
    for group in groups:
        for _, lemma, _, _ in group.rows:
            spellings[term_key(lemma)].add(group.id)
    return {
        group.id: any(len(spellings[term_key(lemma)]) > 1 for _, lemma, _, _ in group.rows)
        for group in groups
    }


def _variant_kind(rows: tuple[RowKey, ...]) -> str:
    spellings = {term_key(lemma) for _, lemma, _, _ in rows}
    readings = {reading_key(reading) for reading, _, _, _ in rows}
    if len(spellings) > 1 and len(readings) > 1:
        return "написание и чтение"
    if len(spellings) > 1:
        return "написание"
    if len(readings) > 1:
        return "чтение"
    return "без вариантов"


def _stratum(
    group: LexicalGroup,
    homonyms: dict[str, bool],
    written_counts: Mapping[RowKey, int],
    spoken_counts: Mapping[RowKey, int],
    written_total: int,
    spoken_total: int,
) -> tuple[str, tuple[str, ...], bool, str]:
    calc = calculate(
        (
            Sample(
                sum(written_counts.get(row, 0) for row in group.rows),
                written_total,
                PROFILE.written,
            ),
            Sample(
                sum(spoken_counts.get(row, 0) for row in group.rows),
                spoken_total,
                1 - PROFILE.written,
            ),
        )
    )
    score = calc.points
    band = next(label for low, high, label in BANDS if low <= score <= high)
    pos = tuple(sorted({pos.split("-")[0] for _, _, pos, _ in group.rows if pos}))
    return band, pos, homonyms[group.id], _variant_kind(group.rows)


def _split_units(selected: tuple[LexicalGroup, ...]) -> list[tuple[LexicalGroup, ...]]:
    groups = sorted(selected, key=lambda group: group.id)
    parent = list(range(len(groups)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    by_anchor: dict[tuple[str, int], list[int]] = defaultdict(list)
    for index, group in enumerate(groups):
        for anchor in group.anchors:
            by_anchor[anchor].append(index)
    for indices in by_anchor.values():
        root = find(indices[0])
        for index in indices[1:]:
            other = find(index)
            if other != root:
                parent[other] = root
    units: dict[int, list[LexicalGroup]] = defaultdict(list)
    for index, group in enumerate(groups):
        units[find(index)].append(group)
    return [tuple(unit) for unit in units.values()]


def _assign_unit(unit, side, assignment, strata, composition) -> None:
    for group in unit:
        for row in group.rows:
            assignment[row] = side
        band, pos, homonym, variant = strata[group.id]
        summary = composition[side]
        summary["групп"] += 1
        summary["строк"] += len(group.rows)
        summary["частотный диапазон"][band] += 1
        summary["POS"]["+".join(pos) or "—"] += 1
        summary["омонимия"]["да" if homonym else "нет"] += 1
        summary["варианты"][variant] += 1


def _unit_side(counts: Mapping[tuple, int], sizes: Mapping[tuple, list[int]]) -> int:
    def score(side: int) -> tuple[int, int]:
        imbalance = 0
        total = 0
        for stratum, count in counts.items():
            one, other = sizes[stratum]
            if side == 0:
                one += count
            else:
                other += count
            imbalance += abs(one - other)
            total += one if side == 0 else other
        return imbalance, total

    return 0 if score(0) <= score(1) else 1


def assign_splits(
    all_groups: tuple[LexicalGroup, ...],
    selected: tuple[LexicalGroup, ...],
    written_counts: Mapping[RowKey, int],
    spoken_counts: Mapping[RowKey, int],
    written_total: int,
    spoken_total: int,
):
    homonyms = _homonyms(all_groups)
    strata = {
        group.id: _stratum(
            group, homonyms, written_counts, spoken_counts, written_total, spoken_total
        )
        for group in selected
    }
    ordered = sorted(
        _split_units(selected),
        key=lambda unit: (digest(unit[0].id), unit[0].id),
    )
    sizes: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    assignment: dict[RowKey, int] = {}
    composition = (
        {
            "групп": 0,
            "строк": 0,
            "частотный диапазон": Counter(),
            "POS": Counter(),
            "омонимия": Counter(),
            "варианты": Counter(),
        },
        {
            "групп": 0,
            "строк": 0,
            "частотный диапазон": Counter(),
            "POS": Counter(),
            "омонимия": Counter(),
            "варианты": Counter(),
        },
    )
    for unit in ordered:
        counts: Counter[tuple] = Counter()
        for group in unit:
            counts[strata[group.id]] += len(group.rows)
        side = _unit_side(counts, sizes)
        for stratum, count in counts.items():
            sizes[stratum][side] += count
        _assign_unit(unit, side, assignment, strata, composition)
    return assignment, composition


def direct_counts(tokenizer, path: Path, queries: set[tuple[Token, ...]]):
    lengths = sorted({len(query) for query in queries if query})
    counts: Counter[tuple[Token, ...]] = Counter()
    total = 0
    with path.open(encoding="utf8") as stream:
        for line in stream:
            text = term_key(line.rstrip("\r\n").split("\t")[2])
            row = [token(morpheme) for morpheme in tokenizer.tokenize(text)]
            total += sum(item[1] not in {"空白", "補助記号", "記号"} for item in row)
            for size in lengths:
                for index in range(len(row) - size + 1):
                    sequence = tuple(row[index : index + size])
                    if sequence in queries:
                        counts[sequence] += 1
    return counts, total


def series_digest(a: Analyzer, requests: Iterable[Request]) -> str:
    """Сверка публичных результатов без публикации запросов и наблюдений."""
    from dataclasses import asdict

    checksum = sha256()
    for request in requests:
        data = asdict(a.analyze(request))
        for candidate in [data["identity"], *data["candidates"]]:
            if candidate and candidate.get("origin", "lexical") == "lexical":
                assert candidate.pop("unit", "word") == "word"
                candidate.pop("origin", None)
        checksum.update(json.dumps(data, sort_keys=True, allow_nan=False).encode())
    return checksum.hexdigest()


def benchmark(a: Analyzer, requests: list[Request]):
    rounds = []
    start = perf_counter()
    first = [a.analyze(q) for q in requests]
    rounds.append(perf_counter() - start)
    for _ in range(2):
        start = perf_counter()
        assert all(a.analyze(q) == x for q, x in zip(requests, first, strict=True))
        rounds.append(perf_counter() - start)
    print("Серия", len(first), rounds, Counter(x.status for x in first))
    return first


def phrases(a: Analyzer, path: Path):
    results = benchmark(a, [Request(q, "expression") for q in PHRASES])
    queries = {x.sequence for x in results}
    sizes = {len(q) for q in queries}
    seen = Counter()
    prefixes: dict[str, None] = {}
    total = 0
    with path.open(encoding="utf8") as stream:
        for line in stream:
            text = term_key(line.rstrip("\r\n").split("\t")[2])
            if len(prefixes) < 2048:
                parts = list(a.tokenizer.tokenize(text))
                length = 2 + len(prefixes) % 3
                if len(parts) >= length:
                    prefixes["".join(m.surface() for m in parts[:length])] = None
            row = [token(m) for m in a.tokenizer.tokenize(text)]
            total += sum(t[1] not in {"空白", "補助記号", "記号"} for t in row)
            for size in sizes:
                for i in range(len(row) - size + 1):
                    seq = tuple(row[i : i + size])
                    if seq in queries:
                        seen[seq] += 1
    benchmark(a, [Request(q, "expression") for q in prefixes])
    gaps = []
    for x in results:
        h = x.occurrences
        assert h
        assert (h.count, h.tokens) == (seen[x.sequence], total)
        if min(h.halves):
            left, right = (
                points(c / n * 1e6) for c, n in zip(h.halves, h.half_tokens, strict=True)
            )
            gaps.append(abs(left - right))
    print("Конструкции", total, sum(seen.values()), len(gaps), median(gaps), max(gaps))


def main(data: Path, written: Path, spoken: Path, japanese: Path):
    print("Процесс", os.getpid())
    with DictionaryService(data).frequency_snapshot() as view:
        a = Analyzer(view)
        print(json.dumps(a.revisions, ensure_ascii=False, sort_keys=True))
        verify_inputs(a.revisions, written, spoken, japanese)
        phrases(a, japanese)
        written_counts, nb = sample(written)
        spoken_counts, nc = sample(spoken)
        b, c, unknown = paired_counts(written_counts, spoken_counts)
        print("Исключены строки с неизвестным счётчиком", unknown)
        keys = b.keys() & c.keys()
        all_groups = lexical_groups(keys, view)
        selected = select_groups(all_groups)
        assignment, composition = assign_splits(all_groups, selected, b, c, nb, nc)
        pairs = [(key, group) for group in selected for key in group.rows]
        aggregated = aggregated_keys((key for key, _ in pairs), view, a)
        queries = word_requests(key for key, _ in pairs)
        results = benchmark(a, queries)
        print("Разные написания", len({q.text for q in queries}))
        aggregated.update(
            key for (key, _), result in zip(pairs, results, strict=True) if result.aggregated
        )
        print("Исключены агрегированные строки", len(aggregated))
        for side in (0, 1):
            print(
                f"Состав {'подбор' if side == 0 else 'проверка'}",
                json.dumps(composition[side], ensure_ascii=False, sort_keys=True),
            )
        print("Недоступно для стратификации:", LIMITATIONS)
        assert a.positions
        direct, direct_tokens = direct_counts(
            a.tokenizer, japanese, {result.sequence for result in results if result.sequence}
        )
        unconfirmed = 0
        for split in (0, 1):
            rows = []
            for (key, _), x in zip(pairs, results, strict=True):
                if assignment[key] != split or not x.calculation or not x.identity:
                    continue
                if (x.identity.lemma, x.identity.reading, x.identity.sublemma or "") != (
                    key[1],
                    reading_key(key[0]),
                    key[3],
                ):
                    continue
                if key in aggregated:
                    continue
                if not sequence_confirms(x):
                    unconfirmed += 1
                    continue
                assert [(e.count, e.tokens) for e in x.evidence] == [(b[key], nb), (c[key], nc)], (
                    "Сводные счётчики не совпадают с агрегированными данными"
                )
                ref = direct.get(x.sequence, 0)
                rows.append((b[key], c[key], ref))
            print("Раздел", split, len(rows), nb, nc)
            baseline = []
            for p in PROFILES:
                scores = [
                    calculate((Sample(u, nb, p.written), Sample(v, nc, 1 - p.written)), p).points
                    for u, v, _ in rows
                ]
                if p == PROFILE:
                    print("Крайние", scores.count(0), scores.count(100))
                if not baseline:
                    baseline = scores
                if p in (BASE, PROFILE):
                    print(
                        "Диапазоны",
                        Counter(
                            next(low for low in (100, 95, 85, 70, 55, 40, 25, 10, 1, 0) if s >= low)
                            for s in scores
                        ),
                    )
                pairs_for_correlation = [
                    (s, r) for s, (_, _, r) in zip(scores, rows, strict=True) if r
                ]
                print(
                    len(pairs_for_correlation),
                    round(
                        correlation(
                            [s for s, _ in pairs_for_correlation],
                            [r for _, r in pairs_for_correlation],
                            method="ranked",
                        ),
                        4,
                    ),
                    round(mean(abs(s - t) for s, t in zip(scores, baseline, strict=True)), 3),
                )
        print("Не подтверждено токеном", unconfirmed)
        print("Прямой проход Tatoeba", direct_tokens)


if __name__ == "__main__":
    main(*(Path(value) for value in sys.argv[1:]))
