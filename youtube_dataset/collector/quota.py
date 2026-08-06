"""Quota accounting.

The YouTube Data API bills in "units" against a per-Cloud-project daily
allowance (10,000 by default) that resets at midnight US/Pacific. Two facts
shape this module:

* ``search.list`` costs 100 units and returns at most 50 videos; every other
  endpoint used here costs 1 unit for the same 50. Collection strategy follows
  directly from that ratio.
* This repo's daily YouTube upload job spends ~1,600 units per ``videos.insert``.
  If the collector shares that Cloud project it can silently eat the day's
  publishing budget, so the tracker enforces a configured budget well below the
  project ceiling and refuses to start a call it cannot pay for.

The ledger is persisted per quota-day, so an interrupted run resumes with the
correct remaining budget rather than a fresh one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from youtube_dataset.config.settings import DatasetSettings
from youtube_dataset.database.repository import DatasetRepository

LOGGER = logging.getLogger(__name__)


class QuotaExceeded(RuntimeError):
    """Raised when the configured daily budget cannot cover the next call."""


@dataclass
class QuotaTracker:
    """Budget guard + persistent ledger for one collection run."""

    settings: DatasetSettings
    repository: DatasetRepository
    budget: int
    spent_this_run: int = 0
    calls_this_run: int = 0
    by_endpoint: dict[str, int] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        settings: DatasetSettings,
        repository: DatasetRepository,
        *,
        budget: int | None = None,
    ) -> "QuotaTracker":
        """Build a tracker whose budget already accounts for today's spend."""
        allowance = budget if budget is not None else settings.daily_quota
        return cls(settings=settings, repository=repository, budget=allowance)

    # -- day handling ---------------------------------------------------------

    def quota_day(self) -> str:
        """Current quota day (``YYYY-MM-DD``) in the reset timezone."""
        return datetime.now(ZoneInfo(self.settings.quota_reset_timezone)).strftime("%Y-%m-%d")

    def spent_today(self) -> int:
        """Units already recorded against the current quota day."""
        return int(self.repository.quota_for_day(self.quota_day()).units or 0)

    def remaining(self) -> int:
        """Units still available under the configured budget."""
        return max(0, self.budget - self.spent_today())

    # -- spending -------------------------------------------------------------

    def can_afford(self, endpoint: str, calls: int = 1) -> bool:
        return self.remaining() >= self.settings.quota_cost(endpoint) * calls

    def check(self, endpoint: str) -> None:
        """Raise :class:`QuotaExceeded` if ``endpoint`` cannot be paid for."""
        cost = self.settings.quota_cost(endpoint)
        if self.remaining() < cost:
            raise QuotaExceeded(
                f"daily budget exhausted: {self.spent_today()}/{self.budget} units spent "
                f"on quota day {self.quota_day()}; '{endpoint}' needs {cost}. "
                "Re-run after the Pacific-midnight reset -- progress is saved."
            )

    def charge(self, endpoint: str) -> int:
        """Record one call to ``endpoint`` and commit; return the day total.

        Committed immediately, and deliberately so. YouTube has already counted
        the call by this point, so if the ledger were left in the same
        transaction as the rows being written, any later failure would roll the
        charge back and the tracker would believe it had budget it no longer
        has. That drift is dangerous here specifically: this project's budget
        sits just under the daily cap to protect the uploader, so an
        under-count can turn into a real ``quotaExceeded`` on a publish run.
        """
        cost = self.settings.quota_cost(endpoint)
        total = self.repository.record_quota(self.quota_day(), endpoint, cost)
        try:
            self.repository.commit()
        except Exception:  # noqa: BLE001 - accounting must not break collection
            LOGGER.exception("could not persist the quota ledger")
        self.spent_this_run += cost
        self.calls_this_run += 1
        self.by_endpoint[endpoint] = self.by_endpoint.get(endpoint, 0) + cost
        return total

    def summary(self) -> str:
        parts = ", ".join(f"{name}={units}" for name, units in sorted(self.by_endpoint.items()))
        return (
            f"{self.spent_this_run} units over {self.calls_this_run} calls "
            f"({parts or 'none'}); {self.remaining()} of {self.budget} left today"
        )
