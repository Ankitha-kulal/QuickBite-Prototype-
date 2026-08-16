"""A small BM25 encoder for the sparse index.

The dot product of a document vector and a query vector is the BM25 score. Term statistics come
from the policy corpus, which lives in the repository, so ingestion and search always agree.
"""

import hashlib
import math
import re
from collections import Counter

_K1, _B = 1.2, 0.75
_STOP = frozenset(
    "a an and any are as at be but by can for from in is it its no not of on or that the this "
    "to was were which with".split()
)

SparseVector = dict[str, list]


def tokenize(text: str) -> list[str]:
    return [
        word.rstrip("s") for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in _STOP
    ]


def _index(token: str) -> int:
    return int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big")


class BM25:
    def __init__(self, corpus: list[str]) -> None:
        documents = [tokenize(text) for text in corpus]
        self._count = len(documents)
        self._average = sum(map(len, documents)) / max(self._count, 1)
        self._df = Counter(token for document in documents for token in set(document))

    def _idf(self, token: str) -> float:
        return math.log(1 + (self._count - self._df[token] + 0.5) / (self._df[token] + 0.5))

    def encode_document(self, text: str) -> SparseVector:
        tokens = tokenize(text)
        length = 1 - _B + _B * len(tokens) / self._average
        weights = {
            _index(token): tf * (_K1 + 1) / (tf + _K1 * length)
            for token, tf in Counter(tokens).items()
        }
        return {"indices": list(weights), "values": list(weights.values())}

    def encode_query(self, text: str) -> SparseVector:
        """Only terms known to the corpus: others cannot match anything."""
        weights = {
            _index(token): math.log(
                1 + (self._count - self._df[token] + 0.5) / (self._df[token] + 0.5)
            )
            for token in set(tokenize(text))
            if token in self._df
        }
        return {"indices": list(weights), "values": list(weights.values())}
