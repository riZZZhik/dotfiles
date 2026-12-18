"""Project JSONC entries without reformatting the retained source text."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import json5

_TOKENS = re.compile(
    r""""(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|(?P<comment>//[^\r\n]*|/\*[\s\S]*?\*/)"""
)
_TRIVIA = re.compile(r"(?:[\s\ufeff]+|//[^\r\n]*|/\*[\s\S]*?\*/)*")
_KEY = re.compile(r""""(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|[^\s:/]+""")
_REGION = re.compile(r"//\s*#(end)?region\b[^\r\n]*")
_REGION_LINE = re.compile(r"^[ \t]*//[ \t]*#(?:end)?region\b[^\r\n]*(?:\r?\n|$)", re.MULTILINE)


def _skip(text: str, position: int) -> int:
    match = _TRIVIA.match(text, position)
    assert match is not None
    return match.end()


def _inline_end(text: str, position: int) -> int:
    """Comments on the comma's line belong to the preceding entry."""
    while position < len(text):
        if text[position] in " \t":
            position += 1
        elif text.startswith("//", position):
            match = re.search(r"\r|\n|$", text[position:])
            assert match is not None
            return match.start() + position
        elif text.startswith("/*", position):
            position = text.index("*/", position + 2) + 2
        else:
            break
    return position


@dataclass(eq=False)
class _Region:
    opening: str
    closing: str = "// #endregion"


def _regions(source: str, stack: list[_Region]) -> None:
    for token in _TOKENS.finditer(source):
        directive = _REGION.fullmatch(token.group("comment") or "")
        if directive is None:
            continue
        if directive.group(1):
            if stack:
                stack.pop().closing = directive.group()
        else:
            stack.append(_Region(directive.group()))


@dataclass
class _Entry:
    key: str | int
    value: Any
    leading: str
    head: str
    source: str
    tail: str
    comma: int | None
    regions: tuple[_Region, ...]


class Document:
    """Use JSON5 for values and keep source spans for top-level entries."""

    def __init__(self, text: str):
        self.text = text
        try:
            self.value = json5.loads(text, allow_duplicate_keys=False)
            if not isinstance(self.value, (dict, list)):
                raise TypeError
            self.start = _skip(text, 0)
            newline = re.search(r"\r\n|\r|\n", text)
            self.newline = newline.group() if newline else "\n"
            self.opening = text[self.start]
            self.closing = "}" if isinstance(self.value, dict) else "]"
            self.entries: list[_Entry] = []
            regions: list[_Region] = []
            cursor = self.start + 1
            while True:
                position = _skip(text, cursor)
                if text[position] == self.closing:
                    self.footer = text[cursor:position]
                    _regions(self.footer, regions)
                    self.end = position + 1
                    break
                head_start = position
                _regions(text[cursor:head_start], regions)
                if isinstance(self.value, dict):
                    match = _KEY.match(text, position)
                    if match is None:
                        raise ValueError
                    key_text = match.group()
                    key = next(iter(json5.loads("{" + key_text + ":null}")))
                    colon = _skip(text, match.end())
                    if text[colon] != ":":
                        raise ValueError
                    position = _skip(text, colon + 1)
                else:
                    key = len(self.entries)
                value, error, end = json5.parse(text, start=position, consume_trailing=False)
                if error:
                    raise ValueError
                separator = _skip(text, end)
                comma = separator - end if text[separator] == "," else None
                tail_end = _inline_end(text, separator + 1 if comma is not None else end)
                self.entries.append(
                    _Entry(
                        key,
                        value,
                        text[cursor:head_start],
                        text[head_start:position],
                        text[position:end],
                        text[end:tail_end],
                        comma,
                        tuple(regions),
                    )
                )
                _regions(text[end:tail_end], regions)
                cursor = tail_end
            self.trailing_comma = bool(self.entries and self.entries[-1].comma is not None)
        except (ValueError, TypeError, IndexError, StopIteration):
            raise ValueError(
                "Invalid JSONC document; existing exports were not replaced."
            ) from None

    def render(self, values: dict | list) -> str:
        """Reuse only comments and formatting from this document."""
        if type(values) is not type(self.value):
            raise ValueError("JSONC output must retain the container type.")
        if same(values, self.value):
            return self.text

        # Object keys keep preset order. Keybindings must follow the app's
        # order because later bindings can override earlier ones.
        entries = []
        if isinstance(values, dict):
            for entry in self.entries:
                if entry.key in values:
                    entries.append((entry, entry.key, values[entry.key]))
            entries.extend((None, k, v) for k, v in values.items() if k not in self.value)
        else:
            remaining = list(self.entries)
            for value in values:
                match = next((e for e in remaining if same(e.value, value)), None)
                if match is not None:
                    remaining.remove(match)
                entries.append((match, None, value))

        parts = [self.text[: self.start], self.opening]
        active = ()
        indent = "  "
        for index, (entry, key, value) in enumerate(entries):
            scopes = entry.regions if entry else ()
            shared = 0
            while shared < min(len(active), len(scopes)) and active[shared] is scopes[shared]:
                shared += 1
            for region in reversed(active[shared:]):
                parts.append(self.newline + indent + region.closing)
            leading = _REGION_LINE.sub("", entry.leading) if entry else self.newline + "  "
            indent = re.search(r"[ \t]*$", leading).group()
            gap = re.match(r"\s*", leading).end()
            if active != scopes and not gap:
                parts.append(self.newline)
            parts.append(leading[:gap])
            for region in scopes[shared:]:
                parts.append(region.opening + self.newline + indent)
            parts.append(leading[gap:])
            active = scopes
            if entry:
                parts.append(entry.head)
            elif key is not None:
                parts.append(json.dumps(key, ensure_ascii=False) + ": ")
            if entry and same(entry.value, value):
                body = entry.source
            elif entry and isinstance(value, (dict, list)) and type(value) is type(entry.value):
                body = Document(entry.source).render(value)
            else:
                body = json.dumps(value, ensure_ascii=False)
            parts.append(body)
            tail = entry.tail if entry else ""
            comma = entry.comma if entry else None
            if index < len(entries) - 1 or self.trailing_comma:
                if comma is None:
                    tail = "," + tail
            elif comma is not None:
                tail = tail[:comma] + tail[comma + 1 :]
            parts.append(_REGION_LINE.sub("", tail))
        for region in reversed(active):
            parts.append(self.newline + indent + region.closing)
        footer = _REGION_LINE.sub("", self.footer)
        if not re.search(r"\r|\n", footer) and (active or self.newline in "".join(parts)):
            footer = self.newline + footer
        parts.extend((footer, self.closing, self.text[self.end :]))
        result = "".join(parts)
        try:
            valid = same(json5.loads(result, allow_duplicate_keys=False), values)
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("JSONC rendering changed values; existing exports were not replaced.")
        return result


def same(left, right):
    # JSON booleans and numbers compare equal in Python.
    return left == right and json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)
