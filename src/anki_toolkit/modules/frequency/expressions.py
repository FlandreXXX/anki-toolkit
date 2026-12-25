"""Индекс позиций в пределах одной читающей транзакции."""

from array import array
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import blake2b

from sudachipy import Morpheme, Tokenizer

from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation

type Token = tuple[str, str, str, str, str, str]


def token(m: Morpheme, pos: tuple[str, ...] | None = None) -> Token:
    pos = m.part_of_speech() if pos is None else pos
    reading = m.dictionary_form_morpheme().reading_form()
    return m.dictionary_form(), pos[0], pos[1], pos[2], pos[3], reading


@dataclass(frozen=True, slots=True)
class Occurrences:
    count: int
    tokens: int
    sentences: int
    matching_sentences: int
    distinct_contexts: int
    halves: tuple[int, int]
    half_tokens: tuple[int, int]


class Positions:
    def __init__(self, sentences: Iterator[str], tokenizer: Tokenizer, operation: Operation):
        self.ids: dict[Token, int] = {}
        self.postings: list[array[int]] = [array("I")]
        self.sequence = array("I")
        self.starts = array("I")
        self.contexts = array("Q")
        self.totals = [0, 0]
        try:
            for i, sentence in enumerate(sentences):
                if i % 256 == 0:
                    operation.check()
                self.starts.append(len(self.sequence))
                self.contexts.append(
                    int.from_bytes(blake2b(sentence.encode(), digest_size=8).digest())
                )
                for item in tokenizer.tokenize(sentence):
                    pos = item.part_of_speech()
                    if pos[0] in {"空白", "補助記号", "記号"}:
                        self.sequence.append(0)
                        continue
                    key = token(item, pos)
                    code = self.ids.get(key)
                    if code is None:
                        code = len(self.ids) + 1
                        self.ids[key] = code
                        self.postings.append(array("I"))
                    self.postings[code].append(len(self.sequence))
                    self.sequence.append(code)
                    self.totals[i % 2] += 1
                self.sequence.append(0)
                if len(self.ids) > 300_000 or len(self.sequence) > 16_000_000:
                    raise DictionaryError(
                        ErrorKind.INVALID_INPUT, "Превышен лимит индекса выражений."
                    )
        finally:
            close = getattr(sentences, "close", None)
            if callable(close):
                close()

    def lookup(self, query: tuple[Token, ...], operation: Operation) -> Occurrences:
        codes = array("I", (self.ids.get(key, 0) for key in query))
        postings = self.postings
        anchor = min(
            range(len(codes)),
            key=lambda i: len(postings[codes[i]]) if codes[i] < len(postings) else 0,
        )
        contexts = set()
        counts = [0, 0]
        matched = 0
        previous = -1
        anchor_positions = postings[codes[anchor]] if codes[anchor] < len(postings) else ()
        for i, position in enumerate(anchor_positions):
            if i % 512 == 0:
                operation.check()
            start = position - anchor
            if start < 0 or self.sequence[start : start + len(codes)] != codes:
                continue
            row = bisect_right(self.starts, start) - 1
            counts[row % 2] += 1
            if row != previous:
                matched += 1
                contexts.add(self.contexts[row])
                previous = row
        return Occurrences(
            sum(counts),
            sum(self.totals),
            len(self.starts),
            matched,
            len(contexts),
            (counts[0], counts[1]),
            (self.totals[0], self.totals[1]),
        )
