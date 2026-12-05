"""Decoder for React Server Components ("Flight") responses.

Newer app versions get some ``/pages/*`` endpoints as ``text/x-component``
instead of PML JSON. The body is a sequence of rows ``<hex id>:<payload>``;
row ``0`` is the root model and other rows are referenced from it as
``"$<hex id>"``. :func:`decode` resolves those references into one plain
Python tree, so the PML traversal helpers in :mod:`.pml` can walk it.

React elements stay as ``["$", type, key, props]`` lists; module (``I``),
hint (``H``), error (``E``) and other tagged rows are not part of the data
tree and are skipped.
"""

import json
import re

CONTENT_TYPE = "text/x-component"

# Row tags whose payload is ``<hex length>,<bytes>`` instead of a line.
_LENGTH_PREFIXED_TAGS = frozenset(b"TAOoUSsLlGgMmV")
_REFERENCE = re.compile(r"\$(?:[L@])?([0-9a-f]+)((?::[^:]+)*)")
_ELEMENT_FIELDS = {"type": 1, "key": 2, "props": 3}


def _rows(body: bytes) -> dict[str, object]:
    """Split a Flight body into ``{row id: payload}`` for data rows."""
    rows: dict[str, object] = {}
    pos, end = 0, len(body)
    while pos < end:
        colon = body.index(b":", pos)
        row_id = body[pos:colon].decode("ascii")
        tag = body[colon + 1]
        if tag in _LENGTH_PREFIXED_TAGS:
            comma = body.index(b",", colon + 2)
            length = int(body[colon + 2:comma], 16)
            payload = body[comma + 1:comma + 1 + length]
            pos = comma + 1 + length
            if tag == ord("T"):
                rows[row_id] = payload.decode("utf-8")
            continue
        newline = body.find(b"\n", colon + 1)
        if newline == -1:
            newline = end
        if not (65 <= tag <= 90 or tag in b"#rx"):
            rows[row_id] = json.loads(body[colon + 1:newline])
        pos = newline + 1
    return rows


class _Resolver:
    def __init__(self, rows: dict[str, object]):
        self._rows = rows
        self._resolved: dict[str, object] = {}
        self._in_progress: set[str] = set()

    def row(self, row_id: str):
        if row_id in self._resolved:
            return self._resolved[row_id]
        if row_id not in self._rows or row_id in self._in_progress:
            return None
        self._in_progress.add(row_id)
        value = self.value(self._rows[row_id])
        self._in_progress.discard(row_id)
        self._resolved[row_id] = value
        return value

    def value(self, node):
        if isinstance(node, str):
            return self._string(node)
        if isinstance(node, list):
            return [self.value(item) for item in node]
        if isinstance(node, dict):
            return {key: self.value(item) for key, item in node.items()}
        return node

    def _string(self, text: str):
        if not text.startswith("$") or text == "$":
            return text
        if text.startswith("$$"):
            return text[1:]
        if text == "$undefined":
            return None
        match = _REFERENCE.fullmatch(text)
        if match is None:
            return text
        target = self.row(match.group(1))
        for segment in filter(None, match.group(2).split(":")):
            target = _step(target, segment)
        return target


def _step(node, segment: str):
    if isinstance(node, dict):
        return node.get(segment)
    if isinstance(node, list):
        if node and node[0] == "$" and segment in _ELEMENT_FIELDS:
            return node[_ELEMENT_FIELDS[segment]]
        if segment.isdigit() and int(segment) < len(node):
            return node[int(segment)]
    return None


def decode(body: bytes):
    """Decode a Flight response body into its resolved root model (row ``0``)."""
    return _Resolver(_rows(body)).row("0")


def suffix_text(suffixes, kind: str) -> str | None:
    """Return the text of the first view-model suffix of ``kind``.

    RSC product view models list size and unit price as typed suffixes, e.g.
    ``[{"type": "TEXT", "text": "500 gram"}, {"type": "UNIT_PRICE", ...}]``.
    """
    return next(
        (suffix.get("text") for suffix in suffixes or []
         if suffix.get("type") == kind),
        None,
    )


__all__ = ["CONTENT_TYPE", "decode", "suffix_text"]
