"""Configure a shared Tricount using its sharing link."""

import logging

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from requests.exceptions import RequestException

from .api import (
    InvalidExpense,
    active_members,
    describe_api_error,
    fetch_group,
    share_token,
)
from .const import (
    CONF_PAYER,
    CONF_SENSOR_TYPES,
    CONF_SHARE_TOKEN,
    DOMAIN,
    SENSOR_BALANCE,
    SENSOR_EXPENSES,
)

_LOGGER = logging.getLogger(__name__)
_SENSOR_TYPES_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=[SENSOR_BALANCE, SENSOR_EXPENSES],
        multiple=True,
        mode=selector.SelectSelectorMode.LIST,
        translation_key="sensor_types",
    )
)


class TricountConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Discover the group and select its default payer and optional sensors."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return TricountOptionsFlow()

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                token = share_token(user_input[CONF_SHARE_TOKEN])
            except ValueError:
                _LOGGER.debug("Rejected an invalid Tricount sharing link")
                errors[CONF_SHARE_TOKEN] = "invalid_link"
            else:
                try:
                    _LOGGER.debug("Discovering Tricount group during configuration")
                    credentials, group = await self.hass.async_add_executor_job(
                        fetch_group, token
                    )
                except InvalidExpense:
                    _LOGGER.warning(
                        "Cannot configure an archived or empty Tricount group"
                    )
                    errors["base"] = "unavailable_group"
                except (
                    RequestException,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    TypeError,
                ) as err:
                    _LOGGER.warning(
                        "Tricount group discovery failed (%s)", describe_api_error(err)
                    )
                    errors["base"] = "cannot_connect"
                else:
                    await self.async_set_unique_id(str(group.id))
                    self._abort_if_unique_id_configured()
                    self._credentials = credentials
                    self._token = token
                    self._group = group
                    _LOGGER.debug(
                        "Tricount group discovered, awaiting payer and sensor selection"
                    )
                    return await self.async_step_payer()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SHARE_TOKEN): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "example_link": "https://tricount.com/tABC123xyz"
            },
        )

    async def async_step_payer(self, user_input=None):
        members = active_members(self._group)
        if user_input is not None:
            _LOGGER.debug("Tricount configuration completed")
            return self.async_create_entry(
                title=self._group.title,
                data={
                    **self._credentials.to_dict(),
                    CONF_SHARE_TOKEN: self._token,
                    CONF_PAYER: user_input[CONF_PAYER],
                },
                options={CONF_SENSOR_TYPES: user_input[CONF_SENSOR_TYPES]},
            )
        return self.async_show_form(
            step_id="payer",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PAYER): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                {"value": member.uuid, "label": member.display_name}
                                for member in members
                            ]
                        )
                    ),
                    vol.Required(
                        CONF_SENSOR_TYPES, default=[SENSOR_BALANCE]
                    ): _SENSOR_TYPES_SELECTOR,
                }
            ),
            description_placeholders={
                "title": self._group.title,
                "currency": self._group.currency,
                "participants": str(len(self._group.members)),
            },
        )


class TricountOptionsFlow(config_entries.OptionsFlowWithReload):
    """Select the sensor types exposed by a Tricount."""

    async def async_step_init(self, user_input=None):
        options = self.config_entry.options
        if user_input is not None:
            _LOGGER.debug(
                "Updating sensor options for Tricount entry %s",
                self.config_entry.entry_id,
            )
            return self.async_create_entry(title="", data={**options, **user_input})

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SENSOR_TYPES,
                        default=options.get(CONF_SENSOR_TYPES, [SENSOR_BALANCE]),
                    ): _SENSOR_TYPES_SELECTOR,
                }
            ),
            description_placeholders={"title": self.config_entry.title},
        )
