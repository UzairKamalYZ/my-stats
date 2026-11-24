"""The contract every stat module follows.

``Stat.build()`` returns a JSON-able dict:

    {
      "tiles":  [{"label": str, "value": float|int|str, "format": Format,
                  "note": str | None}],
      "charts": [{"kind": "bar" | "hbar", "title": str, "format": Format,
                  "points": [{"label": str, "value": float}],
                  "empty": str | None}],          # text shown when there's no data
      "note":   str | None,                        # small footer text
    }

``Format`` is "eur", "int" or "text" and controls how the frontend prints values.
Raise ``StatUnavailable`` when the data source is missing; the page shows the
message in place of the section instead of failing.
"""

from abc import ABC, abstractmethod
from typing import Any


class StatUnavailable(Exception):
    """The stat's data source can't be read right now (message is shown to the user)."""


class Stat(ABC):
    id: str
    title: str
    description: str = ""

    @abstractmethod
    def build(self) -> dict[str, Any]:
        ...

    def meta(self) -> dict[str, str]:
        return {"id": self.id, "title": self.title, "description": self.description}
