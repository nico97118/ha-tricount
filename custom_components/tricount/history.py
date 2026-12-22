"""Import dated Tricount expenses as Home Assistant external statistics."""

import logging
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.recorder import DATA_INSTANCE
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import CategoryExpenses, GroupBalances
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_DAY = timedelta(days=1)


def statistic_id(entry: ConfigEntry, category_id: str) -> str:
    """Return a stable external statistic ID for this entry and category."""
    return f"{DOMAIN}:{entry.entry_id.lower()}_expenses_{category_id}"


def daily_statistics(
    category: CategoryExpenses, first: date, last: date, zone: tzinfo
) -> list[StatisticData]:
    """Build daily cumulative totals, including days with no expenses."""
    total = sum(
        (amount for day, amount in category.daily.items() if day < first), Decimal(0)
    )
    statistics: list[StatisticData] = []
    day = first
    while day <= last:
        total += category.daily.get(day, Decimal(0))
        start = datetime.combine(day, time.min, tzinfo=zone).astimezone(UTC)
        # Recorder accepts whole UTC hours. Round up to keep the local date in
        # time zones with offsets that are not whole hours.
        if start.minute or start.second:
            start = start.replace(minute=0, second=0, microsecond=0) + timedelta(
                hours=1
            )
        statistics.append(
            StatisticData(start=start, state=float(total), sum=float(total))
        )
        day += _DAY
    return statistics


class ExpenseHistory:
    """Remember discovered categories and reconcile their historical statistics."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store = Store[dict](
            hass,
            1,
            f"{DOMAIN}.{entry.entry_id}.expense_history",
            private=True,
            atomic_writes=True,
        )
        self.catalog: dict[str, str] | None = None
        self.first_day: date | None = None
        self.time_zone = hass.config.time_zone
        self.imported: dict[str, tuple[date, date, str, CategoryExpenses]] = {}
        self.failed = False

    async def async_update(self, balances: GroupBalances) -> GroupBalances:
        """Keep the current sensors available even if importing history fails."""
        try:
            balances = await self._async_expand_categories(balances)
            if DATA_INSTANCE in self.hass.data:
                await self._async_import(balances)
        except (
            HomeAssistantError,
            OSError,
            RuntimeError,
            ValueError,
            TypeError,
            ArithmeticError,
        ) as err:
            if not self.failed:
                _LOGGER.error(
                    "Could not import expense history for Tricount entry %s (%s)",
                    self.entry.entry_id,
                    type(err).__name__,
                )
            self.failed = True
        else:
            if self.failed:
                _LOGGER.info(
                    "Expense history import recovered for Tricount entry %s",
                    self.entry.entry_id,
                )
            self.failed = False
        return balances

    async def _async_expand_categories(self, balances: GroupBalances) -> GroupBalances:
        if self.catalog is None:
            stored = await self.store.async_load() or {}
            self.catalog = stored.get("categories", {})
            if "first_day" in stored:
                self.first_day = date.fromisoformat(stored["first_day"])
            self.time_zone = stored.get("time_zone", self.time_zone)

        catalog = {
            **self.catalog,
            **{key: category.label for key, category in balances.expenses.items()},
        }
        if not catalog:
            return balances

        zone = dt_util.get_time_zone(self.time_zone) or UTC
        today = dt_util.now(zone).date()
        earliest = min(
            (day for category in balances.expenses.values() for day in category.daily),
            default=today,
        )
        # Keep a zero baseline and the earliest previously imported date. If an
        # old expense is removed, its original day must still be overwritten.
        first_day = min(self.first_day or today, min(earliest, today) - _DAY)
        if catalog != self.catalog or first_day != self.first_day:
            await self.store.async_save(
                {
                    "categories": catalog,
                    "first_day": first_day.isoformat(),
                    "time_zone": self.time_zone,
                }
            )
            self.catalog = catalog
            self.first_day = first_day

        expenses = {
            key: balances.expenses.get(key, CategoryExpenses(label))
            for key, label in catalog.items()
        }
        return replace(balances, expenses=expenses)

    async def _async_import(self, balances: GroupBalances) -> None:
        if self.first_day is None:
            return
        zone = dt_util.get_time_zone(self.time_zone) or UTC
        today = dt_util.now(zone).date()
        for key, category in balances.expenses.items():
            snapshot = (self.first_day, today, balances.currency, category)
            previous = self.imported.get(key)
            if previous == snapshot:
                continue

            if category.undated:
                _LOGGER.warning(
                    "Tricount entry %s has expenses without a valid date. They are excluded from historical statistics",
                    self.entry.entry_id,
                )
            # Reconcile the complete range at startup and once a day. During
            # the day, only rewrite the rows from the oldest changed expense.
            first = self.first_day
            if (
                previous is not None
                and previous[:3] == snapshot[:3]
                and previous[3].label == category.label
            ):
                previous_daily = previous[3].daily
                changed_days = {
                    day
                    for day in previous_daily.keys() | category.daily.keys()
                    if day <= today
                    and previous_daily.get(day) != category.daily.get(day)
                }
                if not changed_days:
                    self.imported[key] = snapshot
                    continue
                first = min(changed_days)
            rows = await self.hass.async_add_executor_job(
                daily_statistics, category, first, today, zone
            )
            metadata = StatisticMetaData(
                statistic_id=statistic_id(self.entry, key),
                source=DOMAIN,
                name=f"{self.entry.title} - {category.label}",
                unit_of_measurement=balances.currency,
                unit_class=None,
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
            )
            async_add_external_statistics(self.hass, metadata, rows)
            self.imported[key] = snapshot
            _LOGGER.debug(
                "Imported %d daily expense statistics for Tricount entry %s",
                len(rows),
                self.entry.entry_id,
            )
