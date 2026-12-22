"""Register the Tricount actions."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

import voluptuous as vol
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service
from homeassistant.util import dt as dt_util

from .api import ExpenseRequest, ExpenseResult, InvalidExpense
from .const import CONF_PAYER, DOMAIN, SERVICE_ADD_EXPENSE, SERVICE_UPDATE
from .coordinator import ExpenseWriteFailed
from .sensor import TricountSensor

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
    raise vol.Invalid("Amount must be positive with at most four decimal places")


ADD_EXPENSE_SCHEMA = cv.make_entity_service_schema(
    {
        vol.Required("description"): vol.All(cv.string, str.strip, vol.Length(min=1)),
        vol.Required("amount"): positive_amount,
        vol.Optional("currency"): vol.All(cv.string, str.strip, str.upper, cv.currency),
        vol.Optional("payer"): vol.All(cv.string, vol.Length(min=1)),
        vol.Optional("beneficiaries"): vol.All([cv.string], vol.Length(min=1)),
        vol.Optional("category"): vol.All(cv.string, str.strip, vol.Length(min=1)),
    }
)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions independently of the configured groups."""

    async def async_add_expense(
        entity: TricountSensor, call: ServiceCall
    ) -> ExpenseResult:
        coordinator = entity.coordinator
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
            result = await coordinator.async_add_expense(expense)
        except InvalidExpense as err:
            raise expense_validation_error(err) from None
        except ExpenseWriteFailed as err:
            raise HomeAssistantError(
                str(err),
                translation_domain=DOMAIN,
                translation_key="expense_unconfirmed",
            ) from None
        return result

    async def async_update(entity: TricountSensor, call: ServiceCall) -> None:
        coordinator = entity.coordinator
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

    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_ADD_EXPENSE,
        entity_domain=SENSOR_DOMAIN,
        entity_device_classes=[SensorDeviceClass.ENUM],
        func=async_add_expense,
        schema=ADD_EXPENSE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_UPDATE,
        entity_domain=SENSOR_DOMAIN,
        entity_device_classes=[SensorDeviceClass.ENUM],
        func=async_update,
        schema=None,
    )
