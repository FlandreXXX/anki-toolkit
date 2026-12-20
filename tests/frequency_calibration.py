"""Локальная сверка полных таблиц и предложений. Выводятся только агрегаты."""

import json
import os
import sys
from collections import Counter
from dataclasses import replace
from hashlib import file_digest, sha256
from pathlib import Path
from statistics import correlation, mean, median
from time import perf_counter

from anki_toolkit.core.text import reading_key, term_key
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.frequency import Analyzer, Request
from anki_toolkit.modules.frequency.model import PROFILE, Sample, calculate, points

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


def sample(path: Path):
    counts = {}
    total = 0
    with path.open(encoding="utf-8") as stream:
        next(stream)
        for line in stream:
            fields = line.split("\t", 8)
            count = int(fields[6] or 0)
            total += count
            if fields[2]:
                counts[tuple(fields[1:5])] = count
    return counts, total


def digest(term: str):
    return sha256(term.encode()).digest()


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
            row = [
                (m.dictionary_form(), *m.part_of_speech()[:2]) for m in a.tokenizer.tokenize(text)
            ]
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
        print(json.dumps(a.revisions))
        for name, path in zip(
            ("bccwj-suw", "cejc-suw", "tatoeba-jpn"), (written, spoken, japanese), strict=True
        ):
            with path.open("rb") as stream:
                assert file_digest(stream, "sha256").hexdigest() == a.revisions[name][1]
        phrases(a, japanese)
        b, nb = sample(written)
        c, nc = sample(spoken)
        keys = sorted(b.keys() & c.keys(), key=lambda k: (digest(k[1]), k))[:4096]
        queries = [Request(k[1], "word", k[0], k[2]) for k in keys]
        results = benchmark(a, queries)
        print("Разные написания", len({q.text for q in queries}))
        assert a.positions
        for split in (0, 1):
            rows = []
            for key, x in zip(keys, results, strict=True):
                if digest(key[1])[-1] % 2 != split or not x.calculation or not x.identity:
                    continue
                if (x.identity.lemma, x.identity.reading, x.identity.sublemma or "") != (
                    key[1],
                    reading_key(key[0]),
                    key[3],
                ):
                    continue
                assert [(e.count, e.tokens) for e in x.evidence] == [(b[key], nb), (c[key], nc)]
                ref = a.positions.lookup(x.sequence, a.operation).count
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
                pairs = [(s, r) for s, (_, _, r) in zip(scores, rows, strict=True) if r]
                print(
                    len(pairs),
                    round(
                        correlation([s for s, _ in pairs], [r for _, r in pairs], method="ranked"),
                        4,
                    ),
                    round(mean(abs(s - t) for s, t in zip(scores, baseline, strict=True)), 3),
                )


if __name__ == "__main__":
    main(*(Path(value) for value in sys.argv[1:]))
