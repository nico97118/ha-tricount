"""Share Tricount updates across all participant sensors."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from requests.exceptions import RequestException

from tricount import Credentials, CredentialsNotReusableError

from .api import GroupBalances, fetch_balances
from .const import CONF_SHARE_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)


class TricountCoordinator(DataUpdateCoordinator[GroupBalances]):
    """Refresh all balances together and serialize access with expense writes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(hours=1),
            always_update=False,
        )
        self.entry = entry
        self.credentials = Credentials.from_dict(entry.data)
        self.token = entry.data[CONF_SHARE_TOKEN]
        self.lock = asyncio.Lock()

    async def _async_update_data(self) -> GroupBalances:
        async with self.lock:
            try:
                try:
                    return await self.hass.async_add_executor_job(
                        fetch_balances, self.credentials, self.token
                    )
                except CredentialsNotReusableError:
                    # Installations registered by earlier clients lack a device token.
                    # Register a new identity for the same shared Tricount once.
                    self.credentials = await self.hass.async_add_executor_job(
                        Credentials.generate
                    )
                    return await self.hass.async_add_executor_job(
                        fetch_balances, self.credentials, self.token
                    )
            except (
                RequestException,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
                ArithmeticError,
            ):
                raise UpdateFailed("Could not retrieve Tricount balances") from None
            finally:
                self.async_persist_credentials()

    @callback
    def async_persist_credentials(self) -> None:
        """Store the device token returned by Tricount for later authentications."""
        data = {**self.entry.data, **self.credentials.to_dict()}
        if data != self.entry.data:
            self.hass.config_entries.async_update_entry(self.entry, data=data)
