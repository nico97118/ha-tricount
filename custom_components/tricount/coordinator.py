"""Share Tricount updates across all participant sensors."""

import asyncio
import logging
from collections.abc import Coroutine
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Context, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from requests.exceptions import RequestException

from tricount import Credentials, CredentialsNotReusableError

from .api import (
    ExpenseRequest,
    ExpenseResult,
    GroupBalances,
    InvalidExpense,
    InvalidLedger,
    add_expense,
    describe_api_error,
    fetch_balances,
)
from .const import (
    CONF_SENSOR_TYPES,
    CONF_SHARE_TOKEN,
    DOMAIN,
    EVENT_EXPENSE_ADDED,
    SENSOR_BALANCE,
    SENSOR_EXPENSES,
)
from .history import ExpenseHistory

_LOGGER = logging.getLogger(__name__)


class ExpenseWriteFailed(RuntimeError):
    """The API did not confirm creation of an expense."""


class TricountCoordinator(DataUpdateCoordinator[GroupBalances]):
    """Refresh all balances together and serialize access with expense writes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} [{entry.entry_id}]",
            update_interval=timedelta(hours=1),
            always_update=False,
        )
        self.entry = entry
        self.credentials = Credentials.from_dict(entry.data)
        self.token = entry.data[CONF_SHARE_TOKEN]
        self._lock = asyncio.Lock()
        self._operations: set[asyncio.Task[Any]] = set()
        self._closing = False
        self.expense_history = (
            ExpenseHistory(hass, entry)
            if SENSOR_EXPENSES in entry.options.get(CONF_SENSOR_TYPES, [SENSOR_BALANCE])
            else None
        )

    async def _async_update_data(self) -> GroupBalances:
        if self._closing:
            return self.data
        return await self._async_run_operation(
            self._async_fetch_balances(), "Refresh Tricount"
        )

    async def _async_run_operation[T](
        self, operation: Coroutine[Any, Any, T], name: str
    ) -> T:
        """Run API work under the entry's ownership even if its caller is cancelled."""
        task = self.entry.async_create_task(
            self.hass, operation, name, eager_start=False
        )
        self._operations.add(task)
        task.add_done_callback(self._operation_done)
        return await asyncio.shield(task)

    @callback
    def _operation_done(self, task: asyncio.Task[Any]) -> None:
        self._operations.discard(task)
        # A cancelled caller may no longer be present to retrieve the result.
        if not task.cancelled():
            task.exception()

    async def async_prepare_unload(self) -> None:
        """Reject new operations and wait for already-started API work to finish."""
        self._closing = True
        if self._operations:
            await asyncio.gather(
                *(asyncio.shield(task) for task in tuple(self._operations)),
                return_exceptions=True,
            )

    @callback
    def async_cancel_unload(self) -> None:
        """Allow operations again if unloading the entry failed."""
        self._closing = False

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        await self.async_prepare_unload()

    async def _async_fetch_balances(self) -> GroupBalances:
        async with self._lock:
            if self._closing:
                return self.data
            _LOGGER.debug(
                "Refreshing balances for Tricount entry %s", self.entry.entry_id
            )
            try:
                try:
                    balances = await self.hass.async_add_executor_job(
                        fetch_balances, self.credentials, self.token
                    )
                except CredentialsNotReusableError:
                    # Installations registered by earlier clients lack a device token.
                    # Register a new identity for the same shared Tricount once.
                    _LOGGER.warning(
                        "Credentials for Tricount entry %s are no longer reusable; registering a new installation",
                        self.entry.entry_id,
                    )
                    self.credentials = await self.hass.async_add_executor_job(
                        Credentials.generate
                    )
                    balances = await self.hass.async_add_executor_job(
                        fetch_balances, self.credentials, self.token
                    )
            except InvalidLedger as err:
                raise UpdateFailed(str(err)) from None
            except (
                RequestException,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                ArithmeticError,
            ) as err:
                # The coordinator logs the first failure and subsequent recovery.
                raise UpdateFailed(
                    f"Could not retrieve Tricount balances ({describe_api_error(err)})"
                ) from None
            finally:
                self.async_persist_credentials()
            if self.expense_history is not None:
                balances = await self.expense_history.async_update(balances)
            return balances

    async def async_add_expense(
        self, expense: ExpenseRequest, device_id: str, context: Context
    ) -> ExpenseResult:
        """Create an expense and refresh the shared data as a single owned operation."""
        if self._closing:
            raise InvalidExpense("The Tricount is unloading", "entry_unloading")
        return await self._async_run_operation(
            self._async_write_expense(expense, device_id, context),
            "Create Tricount expense",
        )

    async def async_refresh_for_action(self) -> None:
        """Refresh a configured entry when explicitly requested by an action."""
        if self._closing:
            raise InvalidExpense("The Tricount is unloading", "entry_unloading")
        await self.async_refresh()

    async def _async_write_expense(
        self, expense: ExpenseRequest, device_id: str, context: Context
    ) -> ExpenseResult:
        async with self._lock:
            if self._closing:
                raise InvalidExpense("The Tricount is unloading", "entry_unloading")
            _LOGGER.debug(
                "Requested expense creation for Tricount entry %s", self.entry.entry_id
            )
            try:
                result = await self.hass.async_add_executor_job(
                    add_expense, self.credentials, self.token, expense
                )
            except InvalidExpense:
                _LOGGER.warning(
                    "Expense rejected for Tricount entry %s due to invalid expense details",
                    self.entry.entry_id,
                )
                raise
            except (
                RequestException,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                ArithmeticError,
            ) as err:
                _LOGGER.error(
                    "Tricount entry %s did not confirm expense creation (%s). Check the group before retrying",
                    self.entry.entry_id,
                    describe_api_error(err),
                )
                raise ExpenseWriteFailed(
                    "Tricount did not confirm the expense. Check the group before retrying."
                ) from None
            finally:
                self.async_persist_credentials()
        _LOGGER.info("Expense created for Tricount entry %s", self.entry.entry_id)
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "sensor", DOMAIN, f"{self.entry.entry_id}_group"
        )
        self.hass.bus.async_fire(
            EVENT_EXPENSE_ADDED,
            {
                "device_id": device_id,
                "entity_id": entity_id,
                "group_name": self.entry.title,
                "transaction_id": result["transaction_id"],
                "description": expense.description,
                "amount": str(expense.amount),
                "currency": (expense.currency or result["currency"]).upper(),
                "category": expense.category,
            },
            context=context,
        )
        if not self._closing:
            await self.async_refresh()
        return result

    @callback
    def async_persist_credentials(self) -> None:
        """Store the device token returned by Tricount for later authentications."""
        data = {**self.entry.data, **self.credentials.to_dict()}
        if data != self.entry.data:
            self.hass.config_entries.async_update_entry(self.entry, data=data)
            _LOGGER.debug(
                "Persisted API credentials for Tricount entry %s", self.entry.entry_id
            )
