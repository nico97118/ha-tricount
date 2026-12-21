"""Exercise native Home Assistant action targeting with multiple Tricount groups."""

import logging
from pathlib import Path
from unittest.mock import Mock

import pytest
from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from requests import Response
from requests.exceptions import HTTPError
from tricount import Credentials, Member, Tricount

from custom_components.tricount import api, config_flow, coordinator, services


@pytest.fixture
async def hass(tmp_path):
    Path(tmp_path, "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components"
    )
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {})
    try:
        assert await async_load_base_functionality(hass)
        assert await async_setup_component(hass, "tricount", {})
        yield hass
    finally:
        await hass.async_stop(force=True)


class TestEntityActions:
    @pytest.fixture(autouse=True)
    async def setup(self, hass, monkeypatch):
        self.hass = hass

        self.groups = {
            f"tGroup{number}": Tricount(
                id=number,
                uuid=f"group-{number}",
                title=title,
                description="",
                currency="EUR",
                public_identifier_token=f"tGroup{number}",
                members=[Member(number, f"member-{number}", "Alice")],
            )
            for number, title in ((1, "Household"), (2, "Holiday"))
        }

        def fetch_group(token):
            return (
                Credentials(f"app-{token}", "key", "device-token"),
                self.groups[token],
            )

        monkeypatch.setattr(config_flow, "fetch_group", fetch_group)
        self.fetch_balances = Mock(
            side_effect=lambda credentials, token: api.calculate_balances(
                self.groups[token]
            )
        )
        monkeypatch.setattr(coordinator, "fetch_balances", self.fetch_balances)
        self.add_expense = Mock(return_value={"transaction_id": 42, "currency": "EUR"})
        monkeypatch.setattr(services, "add_expense", self.add_expense)

        self.entries = {}
        for number in (1, 2):
            flow = await self.hass.config_entries.flow.async_init(
                "tricount", context={"source": "user"}
            )
            flow = await self.hass.config_entries.flow.async_configure(
                flow["flow_id"], {"share_token": f"https://tricount.com/tGroup{number}"}
            )
            flow = await self.hass.config_entries.flow.async_configure(
                flow["flow_id"], {"payer": f"member-{number}"}
            )
            self.entries[number] = flow["result"]
        await self.hass.async_block_till_done()
        self.registry = er.async_get(self.hass)

    def entity_id(self, number, suffix="group"):
        entry = self.entries[number]
        entity_id = self.registry.async_get_entity_id(
            "sensor", "tricount", f"{entry.entry_id}_{suffix}"
        )
        assert entity_id is not None
        return entity_id

    async def test_actions_target_the_selected_group_only(self, caplog):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        first = self.entity_id(1)
        second = self.entity_id(2)
        assert first != second
        assert self.hass.states.get(first).state == "active"
        assert self.hass.states.get(second).state == "active"

        response = await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {"description": "Groceries", "amount": 10, "category": "Food 🥐"},
            target={"entity_id": second},
            blocking=True,
            return_response=True,
        )
        assert response == {second: {"transaction_id": 42, "currency": "EUR"}}
        self.add_expense.assert_called_once()
        assert self.add_expense.call_args.args[1] == "tGroup2"
        assert self.add_expense.call_args.args[4] == "member-2"
        assert self.add_expense.call_args.args[7] == "Food 🥐"
        assert (
            f"Expense created for Tricount entry {self.entries[2].entry_id}"
            in caplog.text
        )
        assert "Groceries" not in caplog.text
        assert "Food 🥐" not in caplog.text

        with pytest.raises(HomeAssistantError):
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Wrong target", "amount": 10},
                target={"entity_id": self.entity_id(1, "member-1_balance")},
                blocking=True,
            )
        self.add_expense.assert_called_once()

    async def test_group_target_can_refresh_after_a_failed_update(self, caplog):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        group_entity = self.entity_id(1)
        participant = self.entity_id(1, "member-1_balance")
        response = Response()
        response.status_code = 503
        self.fetch_balances.side_effect = HTTPError(
            "Offline: confidential-share-token", response=response
        )
        for _ in range(2):
            with pytest.raises(HomeAssistantError):
                await self.hass.services.async_call(
                    "tricount",
                    "update",
                    target={"entity_id": group_entity},
                    blocking=True,
                )
        assert self.hass.states.get(group_entity).state == "offline"
        assert self.hass.states.get(participant).state == "unavailable"

        self.fetch_balances.side_effect = (
            lambda credentials, token: api.calculate_balances(self.groups[token])
        )
        await self.hass.services.async_call(
            "tricount", "update", target={"entity_id": group_entity}, blocking=True
        )
        assert self.hass.states.get(group_entity).state == "active"
        assert self.hass.states.get(participant).state == "0"
        records = [
            record
            for record in caplog.records
            if record.name == "custom_components.tricount.coordinator"
        ]
        errors = [record for record in records if record.levelno == logging.ERROR]
        assert len(errors) == 1
        assert "HTTPError (HTTP 503)" in errors[0].getMessage()
        assert self.entries[1].entry_id in errors[0].getMessage()
        recovered = [
            record
            for record in records
            if record.levelno == logging.INFO and "recovered" in record.getMessage()
        ]
        assert len(recovered) == 1
        assert "confidential-share-token" not in caplog.text

    async def test_failed_expense_logs_safe_diagnostics_without_retry(self, caplog):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        response = Response()
        response.status_code = 403
        self.add_expense.side_effect = HTTPError(
            "https://tricount.com/confidential-share-token", response=response
        )
        with pytest.raises(HomeAssistantError, match="Check the group before retrying"):
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Private expense description", "amount": 10},
                target={"entity_id": self.entity_id(1)},
                blocking=True,
            )
        self.add_expense.assert_called_once()
        errors = [
            record
            for record in caplog.records
            if record.name == "custom_components.tricount.services"
            and record.levelno == logging.ERROR
        ]
        assert len(errors) == 1
        assert "HTTPError (HTTP 403)" in errors[0].getMessage()
        assert "Check the group before retrying" in errors[0].getMessage()
        assert self.entries[1].entry_id in errors[0].getMessage()
        assert "confidential-share-token" not in caplog.text
        assert "Private expense description" not in caplog.text

    async def test_configuration_failure_logs_safe_diagnostics(
        self, monkeypatch, caplog
    ):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        response = Response()
        response.status_code = 404
        monkeypatch.setattr(
            config_flow,
            "fetch_group",
            Mock(
                side_effect=HTTPError(
                    "https://tricount.com/tConfidentialToken", response=response
                )
            ),
        )
        flow = await self.hass.config_entries.flow.async_init(
            "tricount", context={"source": "user"}
        )
        flow = await self.hass.config_entries.flow.async_configure(
            flow["flow_id"], {"share_token": "https://tricount.com/tConfidentialToken"}
        )
        assert flow["errors"] == {"base": "cannot_connect"}
        assert "Tricount group discovery failed (HTTPError (HTTP 404))" in caplog.text
        assert "tConfidentialToken" not in caplog.text

    async def test_group_entity_remains_when_balance_sensors_are_disabled(self):
        group_entity = self.entity_id(1)
        participant = self.entity_id(1, "member-1_balance")
        flow = await self.hass.config_entries.options.async_init(
            self.entries[1].entry_id
        )
        await self.hass.config_entries.options.async_configure(
            flow["flow_id"], {"sensor_types": []}
        )
        await self.hass.async_block_till_done()
        assert self.entity_id(1) == group_entity
        assert self.hass.states.get(participant) is None
        assert self.hass.states.get(group_entity).state == "active"
