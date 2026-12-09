"""Stat modules.

Each module in this package describes one section of the dashboard. To add one:

1. Create ``app/stats/<name>.py`` with a subclass of ``Stat``.
2. Add an instance of it to ``REGISTRY`` below.

The frontend renders whatever ``Stat.build()`` returns, so a new stat normally
needs no HTML/JS changes. See ``base.py`` for the payload shape.
"""

from .base import Stat
from .colruyt import ColruytCrawlerStat
from .crawler import CrawlerStat
from .expenses import ExpensesStat
from .properties import PropertiesStat

REGISTRY: list[Stat] = [
    ExpensesStat(),
    PropertiesStat(),
    CrawlerStat(),
    ColruytCrawlerStat(),
]

__all__ = ["REGISTRY", "Stat"]
