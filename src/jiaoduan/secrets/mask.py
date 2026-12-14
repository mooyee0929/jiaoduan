"""Keep secret values out of everything the agent can read."""

from __future__ import annotations


class Masker:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    def add(self, value: str, label: str) -> None:
        if value:
            self._values[value] = label

    def mask(self, text: str) -> str:
        for value in sorted(self._values, key=len, reverse=True):
            if value in text:
                text = text.replace(value, self._values[value])
        return text

    def __len__(self) -> int:
        return len(self._values)
