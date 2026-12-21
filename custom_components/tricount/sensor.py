"""Tricount group status and participant balance sensors."""

import logging
from decimal import Decimal

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SENSOR_TYPES, DOMAIN, SENSOR_BALANCE
from .coordinator import TricountCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create balance sensors and discover participants added later."""
    coordinator = entry.runtime_data
    async_add_entities([TricountSensor(coordinator, entry)])
    known_members: set[str] = set()
    balance_enabled = SENSOR_BALANCE in entry.options.get(
        CONF_SENSOR_TYPES, [SENSOR_BALANCE]
    )

    if not balance_enabled:
        # Remove only this instance's balance sensors when deselected.
        registry = er.async_get(hass)
        prefix = f"{entry.entry_id}_"
        suffix = f"_{SENSOR_BALANCE}"
        removed = 0
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                entity.domain == "sensor"
                and entity.platform == DOMAIN
                and entity.unique_id.startswith(prefix)
                and entity.unique_id.endswith(suffix)
            ):
                registry.async_remove(entity.entity_id)
                removed += 1
        _LOGGER.debug(
            "Balance sensors disabled for Tricount entry %s (%d removed)",
            entry.entry_id,
            removed,
        )
        return

    @callback
    def discover_participants() -> None:
        if not coordinator.last_update_success:
            return
        new_members = coordinator.data.participants.keys() - known_members
        if new_members:
            _LOGGER.debug(
                "Creating %d balance sensors for Tricount entry %s",
                len(new_members),
                entry.entry_id,
            )
            known_members.update(new_members)
            async_add_entities(
                [
                    BalanceSensor(coordinator, entry, member_id)
                    for member_id in sorted(new_members)
                ]
            )

    discover_participants()
    entry.async_on_unload(coordinator.async_add_listener(discover_participants))


class TricountSensor(CoordinatorEntity[TricountCoordinator], SensorEntity):
    """Represent the configured Tricount and provide an action target."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_has_entity_name = True
    _attr_name = None
    _attr_translation_key = "tricount_status"
    _attr_options = ["active", "archived", "offline"]
    _attr_icon = "mdi:account-group-outline"

    def __init__(self, coordinator: TricountCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_group"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        """Keep the group available as an action target during a failed update."""
        return True

    @property
    def native_value(self) -> str:
        if not self.coordinator.last_update_success:
            return "offline"
        return "archived" if self.coordinator.data.is_archived else "active"


class BalanceSensor(CoordinatorEntity[TricountCoordinator], SensorEntity):
    """Net balance of one member, positive when the member is owed money."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_has_entity_name = True
    _attr_translation_key = "participant_balance"

    def __init__(
        self, coordinator: TricountCoordinator, entry: ConfigEntry, member_id: str
    ) -> None:
        super().__init__(coordinator)
        self._member_id = member_id
        self._attr_translation_placeholders = {
            "participant": coordinator.data.participants[member_id].name
        }
        self._attr_unique_id = f"{entry.entry_id}_{member_id}_balance"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def available(self) -> bool:
        return (
            super().available and self._member_id in self.coordinator.data.participants
        )

    @property
    def native_unit_of_measurement(self) -> str:
        return self.coordinator.data.currency

    @property
    def native_value(self) -> Decimal | None:
        participant = self.coordinator.data.participants.get(self._member_id)
        return participant.amount if participant else None
