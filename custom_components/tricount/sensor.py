"""Tricount group status and participant balance sensors."""

import logging
from decimal import Decimal

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SENSOR_TYPES, DOMAIN, SENSOR_BALANCE, SENSOR_EXPENSES
from .coordinator import TricountCoordinator
from .history import statistic_id

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create selected sensors and discover new participants and categories."""
    coordinator = entry.runtime_data
    async_add_entities([TricountSensor(coordinator, entry)])
    known_members: set[str] = set()
    known_categories: set[str] = set()
    enabled_types = entry.options.get(CONF_SENSOR_TYPES, [SENSOR_BALANCE])
    registry = er.async_get(hass)
    for sensor_type in (SENSOR_BALANCE, SENSOR_EXPENSES):
        if sensor_type in enabled_types:
            continue
        # Remove only this entry's optional sensors of the deselected type.
        removed = 0
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
            if (
                entity.domain == "sensor"
                and entity.platform == DOMAIN
                and entity.unique_id.startswith(f"{entry.entry_id}_")
                and entity.unique_id.endswith(f"_{sensor_type}")
            ):
                registry.async_remove(entity.entity_id)
                removed += 1
        _LOGGER.debug(
            "%s sensors disabled for Tricount entry %s (%d removed)",
            sensor_type,
            entry.entry_id,
            removed,
        )

    @callback
    def discover_sensors() -> None:
        if not coordinator.last_update_success:
            return
        new_members = (
            coordinator.data.participants.keys() - known_members
            if SENSOR_BALANCE in enabled_types
            else set()
        )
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
        new_categories = (
            coordinator.data.expenses.keys() - known_categories
            if SENSOR_EXPENSES in enabled_types
            else set()
        )
        if new_categories:
            _LOGGER.debug(
                "Creating %d expense sensors for Tricount entry %s",
                len(new_categories),
                entry.entry_id,
            )
            known_categories.update(new_categories)
            async_add_entities(
                [
                    ExpenseCategorySensor(coordinator, entry, category)
                    for category in sorted(new_categories)
                ]
            )

    discover_sensors()
    if enabled_types:
        entry.async_on_unload(coordinator.async_add_listener(discover_sensors))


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

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"currency": self.coordinator.data.currency}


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


class ExpenseCategorySensor(CoordinatorEntity[TricountCoordinator], SensorEntity):
    """Cumulative expenses in one Tricount category."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: TricountCoordinator, entry: ConfigEntry, category_id: str
    ) -> None:
        super().__init__(coordinator)
        self._category_id = category_id
        self._attr_unique_id = f"{entry.entry_id}_{category_id}_{SENSOR_EXPENSES}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
        if category_id.startswith("custom_"):
            self._attr_translation_key = "expense_custom"
            self._attr_translation_placeholders = {
                "category": coordinator.data.expenses[category_id].label
            }
        else:
            self._attr_translation_key = f"expense_{category_id}"
        self._attr_extra_state_attributes = {
            "history_statistic_id": statistic_id(entry, category_id)
        }

    @property
    def native_unit_of_measurement(self) -> str:
        return self.coordinator.data.currency

    @property
    def native_value(self) -> Decimal:
        category = self.coordinator.data.expenses.get(self._category_id)
        return category.total if category is not None else Decimal(0)
