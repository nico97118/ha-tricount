"""Describe confirmed Tricount expense events in the Activity panel."""

from collections.abc import Callable

from homeassistant.components.logbook import (
    LOGBOOK_ENTRY_ENTITY_ID,
    LOGBOOK_ENTRY_MESSAGE,
    LOGBOOK_ENTRY_NAME,
)
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT_EXPENSE_ADDED


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict]], None],
) -> None:
    """Register the description for confirmed expense events."""

    @callback
    def async_describe_expense(event: Event) -> dict:
        data = event.data
        return {
            LOGBOOK_ENTRY_NAME: data["group_name"],
            LOGBOOK_ENTRY_MESSAGE: (
                f"Expense added: {data['description']} "
                f"({data['amount']} {data['currency']})"
            ),
            LOGBOOK_ENTRY_ENTITY_ID: data.get("entity_id"),
        }

    async_describe_event(DOMAIN, EVENT_EXPENSE_ADDED, async_describe_expense)
