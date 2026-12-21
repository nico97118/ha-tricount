"""Register the Tricount actions."""

from decimal import Decimal, InvalidOperation

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service
from homeassistant.util import dt as dt_util
from requests.exceptions import RequestException

from tricount import Category

from .api import InvalidExpense, add_expense
from .const import CONF_PAYER, DOMAIN, SERVICE_ADD_EXPENSE, SERVICE_UPDATE


def positive_amount(value) -> Decimal:
    """Validate a positive monetary amount with at most two decimal places."""
    try:
        amount = Decimal(str(value))
        if (
            amount.is_finite()
            and amount > 0
            and amount == amount.quantize(Decimal("0.01"))
        ):
            return amount
    except InvalidOperation:
        pass
    raise vol.Invalid("Amount must be positive with at most two decimal places")


ADD_EXPENSE_SCHEMA = vol.Schema(
    {
        vol.Required("config_entry_id"): cv.string,
        vol.Required("description"): vol.All(cv.string, str.strip, vol.Length(min=1)),
        vol.Required("amount"): positive_amount,
        vol.Optional("payer"): vol.All(cv.string, vol.Length(min=1)),
        vol.Optional("beneficiaries"): vol.All([cv.string], vol.Length(min=1)),
        vol.Exclusive("category", "expense_category"): vol.All(
            cv.string, str.upper, vol.Coerce(Category)
        ),
        vol.Exclusive("category_custom", "expense_category"): vol.All(
            cv.string, str.strip, vol.Length(min=1)
        ),
    }
)

UPDATE_SCHEMA = vol.Schema({vol.Required("config_entry_id"): cv.string})


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the actions independently of the configured groups."""

    async def async_add_expense(call: ServiceCall) -> dict:
        entry = service.async_get_config_entry(
            hass, DOMAIN, call.data["config_entry_id"]
        )
        coordinator = entry.runtime_data
        async with coordinator.lock:
            try:
                result = await hass.async_add_executor_job(
                    add_expense,
                    coordinator.credentials,
                    coordinator.token,
                    call.data["description"],
                    call.data["amount"],
                    call.data.get("payer", entry.data[CONF_PAYER]),
                    call.data.get("beneficiaries"),
                    dt_util.now(),
                    call.data.get("category"),
                    call.data.get("category_custom"),
                )
            except InvalidExpense as err:
                raise ServiceValidationError(str(err)) from None
            except RequestException, RuntimeError, ValueError, KeyError, TypeError:
                raise HomeAssistantError(
                    "Tricount did not confirm the expense. Check the group before retrying."
                ) from None
            finally:
                coordinator.async_persist_credentials()
        await coordinator.async_refresh()
        return result

    async def async_update(call: ServiceCall) -> None:
        entry = service.async_get_config_entry(
            hass, DOMAIN, call.data["config_entry_id"]
        )
        coordinator = entry.runtime_data
        await coordinator.async_refresh()
        if not coordinator.last_update_success:
            raise HomeAssistantError("Could not retrieve Tricount balances")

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
