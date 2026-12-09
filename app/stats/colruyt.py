"""Crawl history of the colruyt-intel price crawler, with "Run crawler now", like the property crawler.

colruyt-intel (https://github.com/UzairKamalYZ/my-colryut) records its nightly passes in the same
crawl_runs / crawl_run_sites tables as uk-agents and starts a pass when a ``run-now`` file appears next
to its database (15-minute cooldown). Read-only, except for that request file.

Per pass: found = prices Colruyt returned, new = price or promo changes.
"""

import os
from pathlib import Path

from .crawler import CrawlerStat

DEFAULT_DB = Path("~/.local/share/colruyt-intel/colruyt.db")


class ColruytCrawlerStat(CrawlerStat):
    id = "colruyt-crawler"
    title = "Colruyt prices"
    description = "When the Colruyt price crawler ran, how many prices it fetched and what changed"
    crawler_name = "Colruyt crawler"
    request_env = "COLRUYT_REQUEST_FILE"
    cooldown_env = "COLRUYT_REQUEST_COOLDOWN_MINUTES"
    found_label = "Prices last pass"
    new_label = "Price changes"
    new_word = "changed"
    chart_title = "Prices found per pass"
    note = ("Times in your local time zone. Found = prices Colruyt returned for your products; "
            "new = price or promo changes. When Colruyt refuses requests the pass stops and waits.")

    def _default_db(self) -> Path:
        return Path(os.environ.get("COLRUYT_DB", DEFAULT_DB)).expanduser()
