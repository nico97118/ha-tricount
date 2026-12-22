"""Add expenses to Tricount from Home Assistant."""

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import TricountCoordinator
from .history import history_cleanup
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions."""
    async_setup_services(hass)
    _LOGGER.debug("Registered Tricount actions")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up the shared coordinator and participant sensors."""
    _LOGGER.debug("Setting up Tricount entry %s", entry.entry_id)
    await history_cleanup(hass).async_retry_pending()
    coordinator = TricountCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _LOGGER.info("Tricount entry %s is ready", entry.entry_id)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a configured Tricount."""
    coordinator = entry.runtime_data
    unloaded = False
    try:
        await coordinator.async_prepare_unload()
        unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    finally:
        if not unloaded:
            coordinator.async_cancel_unload()
    if unloaded:
        _LOGGER.info("Unloaded Tricount entry %s", entry.entry_id)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the historical data generated for a deleted Tricount entry."""
    if coordinator := getattr(entry, "runtime_data", None):
        await coordinator.async_prepare_unload()
    await history_cleanup(hass).async_remove_entry(entry.entry_id)
