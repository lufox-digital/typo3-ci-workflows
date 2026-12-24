# SPDX-License-Identifier: MIT
"""Load a workflow and evaluate its expressions, for the check-*.py scripts here."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

TOKEN = re.compile(r"\s*('(?:[^']|'')*'|&&|\|\||==|!=|[!()]|[A-Za-z_][\w-]*(?:\.[\w-]+)*)")


def load_workflow(path: Path) -> dict:
    """Read the YAML with its aliases resolved."""
    with path.resolve(strict=True).open("rb") as source:
        return json.loads(subprocess.check_output(["yq", "-o=json", "explode(.)", "--", "-"], stdin=source))


class Expression:
    """The part of GitHub's expression grammar our conditions use; other syntax raises."""

    def __init__(self, source, context: dict, cancelled: bool = False):
        text = str(source).strip()
        if text.startswith("${{"):
            text = text[3:].removesuffix("}}").strip()
        self.tokens, position = [], 0
        while position < len(text):
            match = TOKEN.match(text, position)
            if not match:
                raise ValueError(f"unsupported expression syntax: {text[position:]!r}")
            self.tokens.append(match[1])
            position = match.end()
        self.context, self.cancelled = context, cancelled

    def value(self):
        result = self.either()
        if self.tokens:
            raise ValueError(f"unexpected {self.tokens[0]!r}")
        return result

    def take(self, *expected: str) -> str | None:
        return self.tokens.pop(0) if self.tokens and self.tokens[0] in expected else None

    def either(self):
        """|| returns the first truthy operand, else the last one."""
        left = self.both()
        while self.take("||"):
            right = self.both()
            left = left or right
        return left

    def both(self):
        """&& returns the first falsy operand, else the last one."""
        left = self.comparison()
        while self.take("&&"):
            right = self.comparison()
            left = left and right
        return left

    def comparison(self):
        left = self.operand()
        operator = self.take("==", "!=")
        if not operator:
            return left
        return (left == self.operand()) == (operator == "==")

    def operand(self):
        if self.take("!"):
            return not self.operand()
        token = self.tokens.pop(0)
        if token == "(":
            return self.closing(self.either())
        if token.startswith("'"):
            return token[1:-1].replace("''", "'")
        if self.take("("):
            if token in ("always", "cancelled"):
                return self.closing(token == "always" or self.cancelled)
            if token == "fromJSON":
                return self.closing(json.loads(self.either()))
        if not re.match(r"[A-Za-z_]", token) or "." not in token:
            raise ValueError(f"unsupported expression token: {token!r}")
        value = self.context
        for key in token.split("."):
            value = value.get(key, "") if isinstance(value, dict) else ""
        return value

    def closing(self, result):
        if not self.take(")"):
            raise ValueError("missing )")
        return result


def evaluate(source, context: dict, cancelled: bool = False):
    """Evaluate one if: or ${{ }} value; an unknown context property is empty."""
    return Expression(source, context, cancelled).value()
