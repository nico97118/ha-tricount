"""Register the Tricount actions."""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal, InvalidOperation

import probatio
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
    UnknownUser,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.util import dt as dt_util

from .api import ExpenseRequest, ExpenseResult, InvalidExpense
from .const import CONF_PAYER, DOMAIN, SERVICE_ADD_EXPENSE, SERVICE_UPDATE
from .coordinator import ExpenseWriteFailed, TricountCoordinator

_LOGGER = logging.getLogger(__name__)


def expense_validation_error(error: InvalidExpense) -> ServiceValidationError:
    """Translate domain validation errors for Home Assistant actions."""
    return ServiceValidationError(
        str(error),
        translation_domain=DOMAIN,
        translation_key=error.translation_key,
        translation_placeholders=error.translation_placeholders,
    )


def positive_amount(value: object) -> Decimal:
    """Validate a positive amount before resolving the configured currency."""
    try:
        amount = Decimal(str(value))
        if (
            amount.is_finite()
            and amount > 0
            and amount == amount.quantize(Decimal("0.0001"))
        ):
            return amount
    except InvalidOperation:
        pass
    raise probatio.Invalid("Amount must be positive with at most four decimal places")


DEVICE_IDS = probatio.All(
    cv.ensure_list, [probatio.All(str, probatio.Length(min=1))], probatio.Length(min=1)
)

ADD_EXPENSE_SCHEMA = probatio.Schema(
    {
        probatio.Required("device_id"): DEVICE_IDS,
        probatio.Required("description"): probatio.All(
            cv.string, str.strip, probatio.Length(min=1)
        ),
        probatio.Required("amount"): positive_amount,
        probatio.Optional("currency"): probatio.All(
            cv.string, str.strip, str.upper, cv.currency
        ),
        probatio.Optional("payer"): probatio.All(cv.string, probatio.Length(min=1)),
        probatio.Optional("beneficiaries"): probatio.All(
            [cv.string], probatio.Length(min=1)
        ),
        probatio.Optional("category"): probatio.All(
            cv.string, str.strip, probatio.Length(min=1)
        ),
    }
)


UPDATE_SCHEMA = probatio.Schema({probatio.Required("device_id"): DEVICE_IDS})


async def async_resolve_devices(
    hass: HomeAssistant, call: ServiceCall
) -> dict[str, TricountCoordinator]:
    """Resolve selected devices to their loaded Tricount coordinators."""
    registry = dr.async_get(hass)
    user = None
    if call.context.user_id:
        user = await hass.auth.async_get_user(call.context.user_id)
        if user is None:
            raise UnknownUser(context=call.context)

    coordinators: dict[str, TricountCoordinator] = {}
    for device_id in call.data["device_id"]:
        device = registry.async_get(device_id)
        if (
            device is None
            or device.disabled_by is not None
            or (DOMAIN, device.config_entry_id) not in device.identifiers
        ):
            raise ServiceValidationError(
                "Select a configured Tricount device",
                translation_domain=DOMAIN,
                translation_key="invalid_device_target",
            )
        entry_id = device.config_entry_id
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.state is ConfigEntryState.UNLOAD_IN_PROGRESS:
            raise expense_validation_error(
                InvalidExpense("The Tricount is unloading", "entry_unloading")
            )
        entry = service.async_get_config_entry(hass, DOMAIN, entry_id)
        if (
            user is not None
            and not user.is_admin
            and not user.permissions.access_all_entities(POLICY_CONTROL)
        ):
            # Preserve the group control permission for users with restricted access.
            entity_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{entry_id}_group"
            )
            if entity_id is None or not user.permissions.check_entity(
                entity_id, POLICY_CONTROL
            ):
                raise Unauthorized(
                    context=call.context, entity_id=entity_id, permission=POLICY_CONTROL
                )
        coordinators[device_id] = entry.runtime_data
    return coordinators


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions independently of the configured groups."""

    async def async_add_expense(call: ServiceCall) -> dict[str, ExpenseResult]:
        # A multi-group write can succeed only partially and cannot be rolled
        # back atomically. Reject the complete selection before any API call.
        if len(call.data["device_id"]) != 1:
            raise ServiceValidationError(
                "Select exactly one Tricount device to add an expense",
                translation_domain=DOMAIN,
                translation_key="single_expense_target",
            )
        ((device_id, coordinator),) = (await async_resolve_devices(hass, call)).items()
        beneficiaries = call.data.get("beneficiaries")
        expense = ExpenseRequest(
            description=call.data["description"],
            amount=call.data["amount"],
            payer=call.data.get("payer", coordinator.entry.data[CONF_PAYER]),
            beneficiaries=tuple(beneficiaries) if beneficiaries is not None else None,
            date=dt_util.now(),
            category=call.data.get("category"),
            currency=call.data.get("currency"),
        )
        try:
            result = await coordinator.async_add_expense(
                expense, device_id, call.context
            )
        except InvalidExpense as err:
            raise expense_validation_error(err) from None
        except ExpenseWriteFailed as err:
            raise HomeAssistantError(
                str(err),
                translation_domain=DOMAIN,
                translation_key="expense_unconfirmed",
            ) from None
        return {device_id: result}

    async def refresh(coordinator: TricountCoordinator) -> None:
        _LOGGER.debug(
            "Requested manual refresh for Tricount entry %s", coordinator.entry.entry_id
        )
        try:
            await coordinator.async_refresh_for_action()
        except InvalidExpense as err:
            raise expense_validation_error(err) from None
        if not coordinator.last_update_success:
            raise HomeAssistantError(
                "Could not retrieve Tricount balances",
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
            )

    async def async_update(call: ServiceCall) -> None:
        coordinators = await async_resolve_devices(hass, call)
        results = await asyncio.gather(
            *(refresh(coordinator) for coordinator in coordinators.values()),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_EXPENSE,
        async_add_expense,
        schema=ADD_EXPENSE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE,
        async_update,
        schema=UPDATE_SCHEMA,
    )
