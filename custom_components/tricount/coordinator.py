"""Share Tricount updates across all participant sensors."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from requests.exceptions import RequestException

from tricount import Credentials, CredentialsNotReusableError

from .api import GroupBalances, InvalidLedger, describe_api_error, fetch_balances
from .const import (
    CONF_SENSOR_TYPES,
    CONF_SHARE_TOKEN,
    DOMAIN,
    SENSOR_BALANCE,
    SENSOR_EXPENSES,
)
from .history import ExpenseHistory

_LOGGER = logging.getLogger(__name__)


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
        self.lock = asyncio.Lock()
        self.expense_history = (
            ExpenseHistory(hass, entry)
            if SENSOR_EXPENSES in entry.options.get(CONF_SENSOR_TYPES, [SENSOR_BALANCE])
            else None
        )

    async def _async_update_data(self) -> GroupBalances:
        async with self.lock:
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

    @callback
    def async_persist_credentials(self) -> None:
        """Store the device token returned by Tricount for later authentications."""
        data = {**self.entry.data, **self.credentials.to_dict()}
        if data != self.entry.data:
            self.hass.config_entries.async_update_entry(self.entry, data=data)
            _LOGGER.debug(
                "Persisted API credentials for Tricount entry %s", self.entry.entry_id
            )
