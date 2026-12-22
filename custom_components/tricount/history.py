"""Import dated Tricount expenses as Home Assistant external statistics."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from functools import partial

from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey
from sqlalchemy.exc import SQLAlchemyError

from .api import CategoryExpenses, GroupBalances
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_DAY = timedelta(days=1)
_RECORDER_TIMEOUT = 10
type CategorySnapshot = tuple[date, date, str, CategoryExpenses]


def statistic_id(entry: ConfigEntry, category_id: str) -> str:
    """Return a stable external statistic ID for this entry and category."""
    return f"{statistic_prefix(entry.entry_id)}{category_id}"


def statistic_prefix(entry_id: str) -> str:
    return f"{DOMAIN}:{entry_id.lower()}_expenses_"


def history_store(hass: HomeAssistant, entry_id: str) -> Store[dict]:
    return Store[dict](
        hass,
        1,
        f"{DOMAIN}.{entry_id}.expense_history",
        private=True,
        atomic_writes=True,
    )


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
        self.store = history_store(hass, entry.entry_id)
        self.catalog: dict[str, str] | None = None
        self.first_day: date | None = None
        self.time_zone = hass.config.time_zone
        self.imported: dict[str, CategorySnapshot] = {}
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
            KeyError,
            ArithmeticError,
            SQLAlchemyError,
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
        pending: dict[str, tuple[CategorySnapshot, list[StatisticData]]] = {}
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
            if not rows:
                continue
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
            pending[key] = (snapshot, rows)

        if not pending:
            return

        # A queued import is not a successful write. Verify the committed rows
        # so a dropped or failed Recorder task is retried on the next refresh.
        recorder = get_instance(self.hass)
        start = min(rows[0]["start"] for _, rows in pending.values())
        end = max(rows[-1]["start"] for _, rows in pending.values()) + timedelta(
            hours=1
        )
        ids = {statistic_id(self.entry, key) for key in pending}
        async with asyncio.timeout(_RECORDER_TIMEOUT):
            await recorder.async_block_till_done()
            actual = await recorder.async_add_executor_job(
                statistics_during_period,
                self.hass,
                start,
                end,
                ids,
                "hour",
                None,
                {"state", "sum"},
            )
        if not isinstance(actual, dict):
            raise RuntimeError("Recorder did not return the imported statistics")
        for key, (snapshot, rows) in pending.items():
            expected = {
                row["start"].timestamp(): (row["state"], row["sum"]) for row in rows
            }
            recorded = {
                row["start"]: (row.get("state"), row.get("sum"))
                for row in actual.get(statistic_id(self.entry, key), [])
            }
            if all(
                recorded.get(timestamp) == values
                for timestamp, values in expected.items()
            ):
                self.imported[key] = snapshot
                _LOGGER.debug(
                    "Imported %d daily expense statistics for Tricount entry %s",
                    len(rows),
                    self.entry.entry_id,
                )
        if any(
            self.imported.get(key) != snapshot for key, (snapshot, _) in pending.items()
        ):
            raise RuntimeError("Recorder did not confirm imported Tricount statistics")


class HistoryCleanup:
    """Remove statistics and catalog data belonging only to deleted entries."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._lock = asyncio.Lock()
        self._store = Store[dict](
            hass,
            1,
            f"{DOMAIN}.pending_history_cleanup",
            private=True,
            atomic_writes=True,
        )

    async def async_remove_entry(self, entry_id: str) -> None:
        async with self._lock:
            stored = await self._store.async_load() or {}
            pending = set(stored.get("entries", [])) | {entry_id}
            # Keep only the entry identifiers for retry if Recorder is offline.
            await self._store.async_save({"entries": sorted(pending)})
            await self._async_clear(pending)

    async def async_retry_pending(self) -> None:
        async with self._lock:
            try:
                stored = await self._store.async_load() or {}
                await self._async_clear(set(stored.get("entries", [])))
            except (
                HomeAssistantError,
                OSError,
                RuntimeError,
                TypeError,
                ValueError,
            ) as err:
                _LOGGER.warning(
                    "Could not load pending Tricount history cleanup (%s)",
                    type(err).__name__,
                )

    async def _async_clear(self, pending: set[str]) -> None:
        if not pending:
            return
        try:
            for entry_id in pending:
                await history_store(self.hass, entry_id).async_remove()
            if DATA_INSTANCE not in self.hass.data:
                _LOGGER.debug(
                    "Deferring deleted Tricount statistics cleanup until Recorder is available"
                )
                return
            recorder = get_instance(self.hass)
            async with asyncio.timeout(_RECORDER_TIMEOUT):
                await recorder.async_block_till_done()
                metadata = await recorder.async_add_executor_job(
                    partial(get_metadata, self.hass, statistic_source=DOMAIN)
                )
                if not isinstance(metadata, dict):
                    raise RuntimeError("Recorder did not return statistics metadata")
                prefixes = tuple(statistic_prefix(entry_id) for entry_id in pending)
                ids = [key for key in metadata if key.startswith(prefixes)]
                if ids:
                    # The queue can be empty while Recorder is still clearing rows.
                    cleared = asyncio.Event()
                    recorder.async_clear_statistics(
                        ids,
                        on_done=partial(
                            self.hass.loop.call_soon_threadsafe, cleared.set
                        ),
                    )
                    await cleared.wait()
                    remaining = await recorder.async_add_executor_job(
                        partial(get_metadata, self.hass, statistic_ids=set(ids))
                    )
                    if not isinstance(remaining, dict) or remaining:
                        raise RuntimeError(
                            "Recorder did not remove the requested statistics"
                        )
            await self._store.async_remove()
        except (
            HomeAssistantError,
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            SQLAlchemyError,
        ) as err:
            _LOGGER.warning(
                "Tricount history cleanup deferred (%s)", type(err).__name__
            )


_HISTORY_CLEANUP: HassKey[HistoryCleanup] = HassKey(f"{DOMAIN}_history_cleanup")


def history_cleanup(hass: HomeAssistant) -> HistoryCleanup:
    """Get the shared cleanup manager for all Tricount entries."""
    if _HISTORY_CLEANUP not in hass.data:
        hass.data[_HISTORY_CLEANUP] = HistoryCleanup(hass)
    return hass.data[_HISTORY_CLEANUP]
