"""Register the Tricount actions."""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service
from homeassistant.util import dt as dt_util
from requests.exceptions import RequestException

from .api import (
    ExpenseRequest,
    ExpenseResult,
    InvalidExpense,
    add_expense,
    describe_api_error,
)
from .const import CONF_PAYER, DOMAIN, SERVICE_ADD_EXPENSE, SERVICE_UPDATE

if TYPE_CHECKING:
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
        entry = coordinator.entry
        _LOGGER.debug(
            "Requested expense creation for Tricount entry %s", entry.entry_id
        )
        beneficiaries = call.data.get("beneficiaries")
        expense = ExpenseRequest(
            description=call.data["description"],
            amount=call.data["amount"],
            payer=call.data.get("payer", entry.data[CONF_PAYER]),
            beneficiaries=tuple(beneficiaries) if beneficiaries is not None else None,
            date=dt_util.now(),
            category=call.data.get("category"),
            currency=call.data.get("currency"),
        )
        async with coordinator.lock:
            try:
                result = await hass.async_add_executor_job(
                    add_expense, coordinator.credentials, coordinator.token, expense
                )
            except InvalidExpense as err:
                _LOGGER.warning(
                    "Expense rejected for Tricount entry %s due to invalid expense details",
                    entry.entry_id,
                )
                raise expense_validation_error(err) from None
            except (
                RequestException,
                RuntimeError,
                ValueError,
                KeyError,
                TypeError,
            ) as err:
                _LOGGER.error(
                    "Tricount entry %s did not confirm expense creation (%s). Check the group before retrying",
                    entry.entry_id,
                    describe_api_error(err),
                )
                raise HomeAssistantError(
                    "Tricount did not confirm the expense. Check the group before retrying.",
                    translation_domain=DOMAIN,
                    translation_key="expense_unconfirmed",
                ) from None
            finally:
                coordinator.async_persist_credentials()
        _LOGGER.info("Expense created for Tricount entry %s", entry.entry_id)
        await coordinator.async_refresh()
        return result

    async def async_update(entity: TricountSensor, call: ServiceCall) -> None:
        coordinator = entity.coordinator
        _LOGGER.debug(
            "Requested manual refresh for Tricount entry %s", coordinator.entry.entry_id
        )
        await coordinator.async_refresh()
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
