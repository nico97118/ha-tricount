"""Exercise native Home Assistant action targeting with multiple Tricount groups."""

import asyncio
import logging
import threading
from datetime import timedelta
from pathlib import Path
from unittest.mock import ANY, AsyncMock, Mock

import probatio
import pytest
from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.components import logbook
from homeassistant.components.logbook.processor import EventProcessor
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import async_initialize_recorder
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from requests import Response
from requests.exceptions import HTTPError
from tricount import Allocation, Amount, Credentials, Member, Transaction, Tricount

from custom_components.tricount import api, config_flow, coordinator, history


@pytest.fixture
async def hass(tmp_path, request):
    Path(tmp_path, "custom_components").symlink_to(
        Path(__file__).resolve().parents[1] / "custom_components"
    )
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = ConfigEntries(hass, {})
    try:
        assert await async_load_base_functionality(hass)
        if getattr(request, "param", False):
            async_initialize_recorder(hass)
            assert await async_setup_component(
                hass,
                "recorder",
                {"recorder": {"auto_purge": False, "commit_interval": 1}},
            )
            await hass.async_start()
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
        monkeypatch.setattr(coordinator, "add_expense", self.add_expense)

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

    def device_id(self, number):
        devices = dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.entries[number].entry_id
        )
        assert len(devices) == 1
        return devices[0].id

    async def _enable_expense_history(self, number):
        group = self.groups[f"tGroup{number}"]
        group.transactions = [
            Transaction(
                id=1,
                uuid=f"expense-{number}",
                description="Test",
                amount=Amount("-4.25", "EUR"),
                membership_uuid_owner=f"member-{number}",
                allocations=[Allocation(f"member-{number}", Amount("-4.25", "EUR"))],
                date=dt_util.now().date().isoformat(),
                category="GROCERIES",
            )
        ]
        flow = await self.hass.config_entries.options.async_init(
            self.entries[number].entry_id
        )
        await self.hass.config_entries.options.async_configure(
            flow["flow_id"], {"sensor_types": ["balance", "expenses"]}
        )
        await self.hass.async_block_till_done()
        return self.entity_id(number, "groceries_expenses")

    @pytest.mark.parametrize("hass", [True], indirect=True)
    async def test_confirmed_expense_activity(self, monkeypatch):
        # Exercise Recorder and Logbook without binding an HTTP server.
        monkeypatch.setattr(logbook.frontend, "async_register_built_in_panel", Mock())
        monkeypatch.setattr(logbook.websocket_api, "async_setup", Mock())
        monkeypatch.setattr(logbook.rest_api, "async_setup", Mock())
        assert await logbook.async_setup(self.hass, {})
        await self.hass.async_block_till_done()
        events = []
        self.hass.bus.async_listen("tricount_expense_added", events.append)
        context = Context()
        start = dt_util.utcnow() - timedelta(seconds=1)
        await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {"description": "Restaurant", "amount": "48.50", "currency": "USD"},
            target={"device_id": self.device_id(2)},
            blocking=True,
            context=context,
        )
        await self.hass.async_block_till_done()
        recorder = get_instance(self.hass)
        await recorder.async_block_till_done()
        assert len(events) == 1
        assert events[0].context.id == context.id
        assert events[0].data == {
            "device_id": self.device_id(2),
            "entity_id": self.entity_id(2),
            "group_name": "Holiday",
            "transaction_id": 42,
            "description": "Restaurant",
            "amount": "48.50",
            "currency": "USD",
            "category": None,
        }
        processor = EventProcessor(
            self.hass,
            ("tricount_expense_added",),
            entity_ids=[self.entity_id(2)],
            device_ids=[self.device_id(2)],
        )
        entries = await recorder.async_add_executor_job(
            processor.get_events, start, dt_util.utcnow()
        )
        assert any(
            entry.get("name") == "Holiday"
            and entry.get("message") == "Expense added: Restaurant (48.50 USD)"
            and entry.get("entity_id") == self.entity_id(2)
            for entry in entries
        )

    async def test_actions_target_the_selected_group_only(self, caplog):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        first = self.entity_id(1)
        second = self.entity_id(2)
        assert first != second
        assert self.hass.states.get(first).state == "active"
        assert self.hass.states.get(second).state == "active"
        assert self.hass.states.get(second).attributes["currency"] == "EUR"

        response = await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {
                "description": "Groceries",
                "amount": 10,
                "category": "Food 🥐",
                "currency": "usd",
            },
            target={"device_id": self.device_id(2)},
            blocking=True,
            return_response=True,
        )
        assert response == {
            self.device_id(2): {"transaction_id": 42, "currency": "EUR"}
        }
        self.add_expense.assert_called_once()
        assert self.add_expense.call_args.args[1] == "tGroup2"
        expense = self.add_expense.call_args.args[2]
        assert expense.payer == "member-2"
        assert expense.category == "Food 🥐"
        assert expense.currency == "USD"
        assert (
            f"Expense created for Tricount entry {self.entries[2].entry_id}"
            in caplog.text
        )
        assert "Groceries" not in caplog.text
        assert "Food 🥐" not in caplog.text

    @pytest.mark.parametrize("action", ["add_expense", "update"])
    @pytest.mark.parametrize("suffix", ["group", "member-1_balance"])
    async def test_entity_targets_are_rejected(self, action, suffix):
        self.fetch_balances.reset_mock()
        data = {"description": "Test", "amount": 10} if action == "add_expense" else {}
        with pytest.raises(probatio.Invalid):
            await self.hass.services.async_call(
                "tricount",
                action,
                data,
                target={"entity_id": self.entity_id(1, suffix)},
                blocking=True,
            )
        self.add_expense.assert_not_called()
        self.fetch_balances.assert_not_called()

    async def test_expense_requires_one_device_before_any_write(self):
        with pytest.raises(ServiceValidationError) as error:
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Test", "amount": 10},
                target={"device_id": [self.device_id(1), self.device_id(2)]},
                blocking=True,
                return_response=True,
            )
        assert error.value.translation_domain == "tricount"
        assert error.value.translation_key == "single_expense_target"
        self.add_expense.assert_not_called()

    async def test_device_targets_with_optional_sensors(self):
        category = await self._enable_expense_history(1)
        device = self.device_id(1)
        assert device != self.device_id(2)
        for entity in (
            self.entity_id(1),
            self.entity_id(1, "member-1_balance"),
            category,
        ):
            assert self.registry.async_get(entity).device_id == device
        await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {"device_id": device, "description": "Test", "amount": 10},
            blocking=True,
        )
        self.add_expense.assert_called_once()
        assert self.add_expense.call_args.args[1] == "tGroup1"
        self.fetch_balances.reset_mock()
        await self.hass.services.async_call(
            "tricount",
            "update",
            {"device_id": [device, self.device_id(2), device]},
            blocking=True,
        )
        assert sorted(call.args[1] for call in self.fetch_balances.call_args_list) == [
            "tGroup1",
            "tGroup2",
        ]

    async def test_device_actions_when_status_sensor_disabled(self):
        device = self.device_id(1)
        status = self.entity_id(1)
        flow = await self.hass.config_entries.options.async_init(
            self.entries[1].entry_id
        )
        await self.hass.config_entries.options.async_configure(
            flow["flow_id"], {"sensor_types": []}
        )
        await self.hass.async_block_till_done()
        self.registry.async_update_entity(
            status, disabled_by=er.RegistryEntryDisabler.USER
        )
        assert await self.hass.config_entries.async_reload(self.entries[1].entry_id)
        await self.hass.async_block_till_done()
        assert self.hass.states.get(status) is None
        assert self.device_id(1) == device
        self.fetch_balances.reset_mock()
        await self.hass.services.async_call(
            "tricount", "update", {"device_id": device}, blocking=True
        )
        self.fetch_balances.assert_called_once()
        await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {"device_id": device, "description": "Test", "amount": 10},
            blocking=True,
        )
        self.add_expense.assert_called_once()

    @pytest.mark.parametrize("action", ["add_expense", "update"])
    async def test_unknown_device_rejected(self, action):
        self.fetch_balances.reset_mock()
        data = {"description": "Test", "amount": 10} if action == "add_expense" else {}
        with pytest.raises(ServiceValidationError) as error:
            await self.hass.services.async_call(
                "tricount",
                action,
                data,
                target={"device_id": "unknown-device"},
                blocking=True,
            )
        assert error.value.translation_key == "invalid_device_target"
        self.add_expense.assert_not_called()
        self.fetch_balances.assert_not_called()

    async def test_invalid_device_in_update_prevents_all_refreshes(self):
        self.fetch_balances.reset_mock()
        unrelated = dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.entries[2].entry_id,
            identifiers={("other", "device")},
            name="Other device",
        )
        with pytest.raises(ServiceValidationError) as error:
            await self.hass.services.async_call(
                "tricount",
                "update",
                {"device_id": [self.device_id(1), unrelated.id]},
                blocking=True,
            )
        assert error.value.translation_key == "invalid_device_target"
        self.fetch_balances.assert_not_called()

    @pytest.mark.parametrize("action", ["add_expense", "update"])
    async def test_device_action_rejects_unloaded_entry(self, action):
        device = self.device_id(1)
        assert await self.hass.config_entries.async_unload(self.entries[1].entry_id)
        self.fetch_balances.reset_mock()
        data = {"description": "Test", "amount": 10} if action == "add_expense" else {}
        with pytest.raises(ServiceValidationError) as error:
            await self.hass.services.async_call(
                "tricount",
                action,
                {**data, "device_id": device},
                blocking=True,
            )
        assert error.value.translation_key == "service_config_entry_not_loaded"
        self.add_expense.assert_not_called()
        self.fetch_balances.assert_not_called()

    @pytest.mark.parametrize("action", ["add_expense", "update"])
    async def test_device_action_preserves_control_permissions(
        self, action, monkeypatch
    ):
        user = Mock(is_admin=False)
        user.permissions.access_all_entities.return_value = False
        user.permissions.check_entity.return_value = False
        monkeypatch.setattr(
            self.hass,
            "auth",
            Mock(async_get_user=AsyncMock(return_value=user)),
            raising=False,
        )
        self.fetch_balances.reset_mock()
        data = {"description": "Test", "amount": 10} if action == "add_expense" else {}
        with pytest.raises(Unauthorized):
            await self.hass.services.async_call(
                "tricount",
                action,
                {**data, "device_id": self.device_id(1)},
                blocking=True,
                context=Context(user_id="restricted-user"),
            )
        user.permissions.check_entity.assert_called_once_with(
            self.entity_id(1), "control"
        )
        self.add_expense.assert_not_called()
        self.fetch_balances.assert_not_called()

    def _block_expense_write(self):
        """Hold an executor write open until the test releases it."""
        started = threading.Event()
        release = threading.Event()
        completed = threading.Event()

        def write(credentials, token, expense):
            started.set()
            assert release.wait(5)
            credentials.device_token = "renewed-device-token"
            completed.set()
            return {"transaction_id": 42, "currency": "EUR"}

        self.add_expense.side_effect = write
        fetch_balances = self.fetch_balances.side_effect

        def guarded_fetch(credentials, token):
            if token == "tGroup1" and started.is_set():
                assert (
                    completed.is_set()
                ), "Refresh overlapped an unfinished expense write"
            return fetch_balances(credentials, token)

        self.fetch_balances.side_effect = guarded_fetch
        return started, release, completed

    async def test_cancelled_expense_keeps_write_owned_until_completion(self):
        events = []
        self.hass.bus.async_listen("tricount_expense_added", events.append)
        started, release, completed = self._block_expense_write()
        action = asyncio.create_task(
            self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Test", "amount": 10},
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
        )
        refresh = None
        try:
            assert await asyncio.to_thread(started.wait, 2)
            action.cancel()
            with pytest.raises(asyncio.CancelledError):
                await action
            assert not completed.is_set()
            refresh = asyncio.create_task(
                self.hass.services.async_call(
                    "tricount",
                    "update",
                    target={"device_id": self.device_id(1)},
                    blocking=True,
                )
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(refresh), 0.1)
        finally:
            release.set()
        await asyncio.wait_for(refresh, 2)
        await self.hass.async_block_till_done()
        assert completed.is_set()
        assert len(events) == 1
        assert self.entries[1].data["device_token"] == "renewed-device-token"
        self.add_expense.assert_called_once()

    async def test_reload_waits_for_expense_and_rejects_new_writes(self):
        started, release, completed = self._block_expense_write()
        entry = self.entries[1]
        old_coordinator = entry.runtime_data
        action = asyncio.create_task(
            self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Test", "amount": 10},
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
        )
        reload = None
        try:
            assert await asyncio.to_thread(started.wait, 2)
            reload = asyncio.create_task(
                self.hass.config_entries.async_reload(entry.entry_id)
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(reload), 0.1)
            assert entry.runtime_data is old_coordinator
            with pytest.raises(ServiceValidationError) as error:
                await self.hass.services.async_call(
                    "tricount",
                    "add_expense",
                    {"description": "Another", "amount": 10},
                    target={"device_id": self.device_id(1)},
                    blocking=True,
                )
            assert error.value.translation_key == "entry_unloading"
        finally:
            release.set()
        await asyncio.wait_for(action, 2)
        assert await asyncio.wait_for(reload, 2)
        assert completed.is_set()
        assert entry.runtime_data is not old_coordinator
        assert entry.runtime_data.credentials.device_token == "renewed-device-token"
        self.add_expense.assert_called_once()

    async def test_cancelled_refresh_cannot_overlap_an_expense(self):
        started = threading.Event()
        release = threading.Event()
        completed = threading.Event()
        fetch_balances = self.fetch_balances.side_effect

        def fetch(credentials, token):
            if not started.is_set():
                started.set()
                assert release.wait(5)
                completed.set()
            return fetch_balances(credentials, token)

        self.fetch_balances.side_effect = fetch
        refresh = asyncio.create_task(
            self.hass.services.async_call(
                "tricount",
                "update",
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
        )
        expense = None
        try:
            assert await asyncio.to_thread(started.wait, 2)
            refresh.cancel()
            with pytest.raises(asyncio.CancelledError):
                await refresh
            assert not completed.is_set()
            expense = asyncio.create_task(
                self.hass.services.async_call(
                    "tricount",
                    "add_expense",
                    {"description": "Test", "amount": 10},
                    target={"device_id": self.device_id(1)},
                    blocking=True,
                )
            )
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(expense), 0.1)
            self.add_expense.assert_not_called()
        finally:
            release.set()
        await asyncio.wait_for(expense, 2)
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
                    target={"device_id": self.device_id(1)},
                    blocking=True,
                )
        assert self.hass.states.get(group_entity).state == "offline"
        assert self.hass.states.get(participant).state == "unavailable"

        self.fetch_balances.side_effect = (
            lambda credentials, token: api.calculate_balances(self.groups[token])
        )
        await self.hass.services.async_call(
            "tricount", "update", target={"device_id": self.device_id(1)}, blocking=True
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

    async def test_invalid_ledger_preserves_previous_data_and_marks_sensors_unavailable(
        self,
    ):
        entry = self.entries[1]
        previous = entry.runtime_data.data
        group = self.groups["tGroup1"]
        group.transactions = [
            Transaction(
                id=1,
                uuid="expense",
                description="Test",
                amount=Amount("-10", "EUR"),
                membership_uuid_owner="member-1",
                allocations=[Allocation("missing", Amount("-10", "EUR"))],
                date=dt_util.now().date().isoformat(),
                category="GROCERIES",
            )
        ]
        target = {"device_id": self.device_id(1)}
        with pytest.raises(HomeAssistantError) as error:
            await self.hass.services.async_call(
                "tricount", "update", target=target, blocking=True
            )
        assert error.value.translation_key == "refresh_failed"
        assert entry.runtime_data.data is previous
        assert self.hass.states.get(self.entity_id(1)).state == "offline"
        assert (
            self.hass.states.get(self.entity_id(1, "member-1_balance")).state
            == "unavailable"
        )

        group.transactions[0].allocations = [
            Allocation("member-1", Amount("-10", "EUR"))
        ]
        await self.hass.services.async_call(
            "tricount", "update", target=target, blocking=True
        )
        assert self.hass.states.get(self.entity_id(1)).state == "active"
        assert self.hass.states.get(self.entity_id(1, "member-1_balance")).state == "0"

    async def test_reference_currency_is_discovered_for_each_group(self):
        self.groups["tGroup2"].currency = "GBP"
        await self.hass.services.async_call(
            "tricount", "update", target={"device_id": self.device_id(2)}, blocking=True
        )
        assert self.hass.states.get(self.entity_id(1)).attributes["currency"] == "EUR"
        assert self.hass.states.get(self.entity_id(2)).attributes["currency"] == "GBP"
        assert (
            self.hass.states.get(self.entity_id(2, "member-2_balance")).attributes[
                "unit_of_measurement"
            ]
            == "GBP"
        )

    async def test_failed_expense_logs_safe_diagnostics_without_retry(self, caplog):
        events = []
        self.hass.bus.async_listen("tricount_expense_added", events.append)
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount")
        response = Response()
        response.status_code = 403
        self.add_expense.side_effect = HTTPError(
            "https://tricount.com/confidential-share-token", response=response
        )
        with pytest.raises(
            HomeAssistantError, match="Check the group before retrying"
        ) as error:
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Private expense description", "amount": 10},
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
        self.add_expense.assert_called_once()
        assert error.value.translation_domain == "tricount"
        assert error.value.translation_key == "expense_unconfirmed"
        assert not events
        errors = [
            record
            for record in caplog.records
            if record.name == "custom_components.tricount.coordinator"
            and record.levelno == logging.ERROR
        ]
        assert len(errors) == 1
        assert "HTTPError (HTTP 403)" in errors[0].getMessage()
        assert "Check the group before retrying" in errors[0].getMessage()
        assert self.entries[1].entry_id in errors[0].getMessage()
        assert "confidential-share-token" not in caplog.text
        assert "Private expense description" not in caplog.text

    async def test_invalid_expense_exposes_localized_error(self):
        self.add_expense.side_effect = api.InvalidExpense(
            "Amount has too many decimal places for JPY",
            "invalid_amount_precision",
            {"currency": "JPY"},
        )
        with pytest.raises(ServiceValidationError) as error:
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Test", "amount": 1.5, "currency": "JPY"},
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
        assert error.value.translation_domain == "tricount"
        assert error.value.translation_key == "invalid_amount_precision"
        assert error.value.translation_placeholders == {"currency": "JPY"}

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

    @pytest.mark.parametrize("hass", [True], indirect=True)
    async def test_category_sensors_import_and_reconcile_recorder_history(self):
        recorder = get_instance(self.hass)
        group_entity = self.entity_id(1)
        group = self.groups["tGroup1"]
        today = dt_util.now().date()

        def expense(amount, day, category="GROCERIES", custom=None):
            return Transaction(
                id=None,
                uuid=f"{day}-{category}",
                description="Test",
                amount=Amount(amount, "EUR"),
                membership_uuid_owner="member-1",
                allocations=[Allocation("member-1", Amount(amount, "EUR"))],
                date=day.isoformat(),
                category=category,
                category_custom=custom,
            )

        first = today - timedelta(days=3)
        group.transactions = [expense("-12.00", first), expense("-5.00", today)]

        async def options(sensor_types):
            flow = await self.hass.config_entries.options.async_init(
                self.entries[1].entry_id
            )
            await self.hass.config_entries.options.async_configure(
                flow["flow_id"], {"sensor_types": sensor_types}
            )
            await self.hass.async_block_till_done()

        async def refresh():
            await self.hass.services.async_call(
                "tricount",
                "update",
                target={"device_id": self.device_id(1)},
                blocking=True,
            )
            await self.hass.async_block_till_done()
            await recorder.async_block_till_done()

        await refresh()
        assert self.entries[1].runtime_data.expense_history is None
        assert (
            self.registry.async_get_entity_id(
                "sensor", "tricount", f"{self.entries[1].entry_id}_groceries_expenses"
            )
            is None
        )

        await options(["balance", "expenses"])
        await recorder.async_block_till_done()
        grocery_sensor = self.entity_id(1, "groceries_expenses")
        assert float(self.hass.states.get(grocery_sensor).state) == 17
        assert self.hass.states.get(grocery_sensor).attributes["state_class"] == "total"
        statistic = self.hass.states.get(grocery_sensor).attributes[
            "history_statistic_id"
        ]
        assert (
            self.registry.async_get_entity_id(
                "sensor", "tricount", f"{self.entries[2].entry_id}_groceries_expenses"
            )
            is None
        )

        async def sums():
            result = await recorder.async_add_executor_job(
                statistics_during_period,
                self.hass,
                dt_util.start_of_local_day(first - timedelta(days=1)),
                dt_util.start_of_local_day(today + timedelta(days=1)),
                {statistic},
                "day",
                None,
                {"sum", "change"},
            )
            return result[statistic]

        initial = await sums()
        assert [row["sum"] for row in initial] == [0, 12, 12, 12, 17]
        assert [row["change"] for row in initial][1:] == [12, 0, 0, 5]
        # External statistics are also retrievable through the public HA action
        # used to inspect historical data, independently of the sensor state.
        response = await self.hass.services.async_call(
            "recorder",
            "get_statistics",
            {
                "statistic_ids": [statistic, grocery_sensor],
                "start_time": dt_util.start_of_local_day(first - timedelta(days=1)),
                "end_time": dt_util.start_of_local_day(today),
                "period": "day",
                "types": ["sum", "change"],
            },
            blocking=True,
            return_response=True,
        )
        imported = response["statistics"][statistic]
        assert [row["sum"] for row in imported][:4] == [0, 12, 12, 12]
        assert [row["change"] for row in imported][1:4] == [12, 0, 0]
        assert all(
            dt_util.parse_datetime(row["start"]) >= dt_util.start_of_local_day(today)
            for row in response["statistics"].get(grocery_sensor, [])
        )
        # A backdated correction and a new category must both be reflected.
        group.transactions = [
            expense("-7.00", first + timedelta(days=1)),
            expense("-5.00", today),
            expense("-3.00", first, "OTHER", "Electricity ⚡"),
        ]
        await refresh()
        assert float(self.hass.states.get(grocery_sensor).state) == 12
        assert [row["sum"] for row in await sums()] == [0, 0, 7, 7, 12]
        custom = api.expense_category(group.transactions[-1])[0]
        custom_sensor = self.entity_id(1, f"{custom}_expenses")
        assert float(self.hass.states.get(custom_sensor).state) == 3

        # Removing the last expense and reloading the configuration still
        # keeps the category at zero and replaces its previous history.
        group.transactions = []
        await self.hass.config_entries.async_reload(self.entries[1].entry_id)
        await self.hass.async_block_till_done()
        await recorder.async_block_till_done()
        assert float(self.hass.states.get(grocery_sensor).state) == 0
        assert float(self.hass.states.get(custom_sensor).state) == 0
        assert [row["sum"] for row in await sums()] == [0, 0, 0, 0, 0]
        await options(["balance"])
        assert self.hass.states.get(grocery_sensor) is None
        assert self.hass.states.get(custom_sensor) is None
        assert self.hass.states.get(group_entity).state == "active"
        # A subsequently backdated entry extends the previously imported range.
        group.transactions = [expense("-9.00", first - timedelta(days=2))]
        await options(["expenses"])
        await recorder.async_block_till_done()
        assert float(self.hass.states.get(grocery_sensor).state) == 9
        assert [row["sum"] for row in await sums()] == [9, 9, 9, 9, 9]
        assert self.hass.states.get(group_entity).state == "active"

    @pytest.mark.parametrize("hass", [True], indirect=True)
    @pytest.mark.parametrize("failure_mode", ["raise", "drop"])
    async def test_failed_or_uncommitted_recorder_import_can_recover(
        self, monkeypatch, caplog, failure_mode
    ):
        caplog.set_level(logging.DEBUG, logger="custom_components.tricount.history")
        original_import = history.async_add_external_statistics

        def fail_import(*args):
            if failure_mode == "raise":
                raise HomeAssistantError("Recorder rejected the import")

        monkeypatch.setattr(history, "async_add_external_statistics", fail_import)
        expense_sensor = await self._enable_expense_history(1)
        entry = self.entries[1]
        expense_history = entry.runtime_data.expense_history
        assert expense_history.failed
        assert not expense_history.imported
        assert float(self.hass.states.get(expense_sensor).state) == 4.25
        target = {"device_id": self.device_id(1)}
        await self.hass.services.async_call(
            "tricount", "update", target=target, blocking=True
        )
        errors = [
            record
            for record in caplog.records
            if record.name == "custom_components.tricount.history"
            and record.levelno == logging.ERROR
        ]
        assert len(errors) == 1
        assert expense_history.failed

        monkeypatch.setattr(history, "async_add_external_statistics", original_import)
        await self.hass.services.async_call(
            "tricount", "update", target=target, blocking=True
        )
        assert not expense_history.failed
        assert "groceries" in expense_history.imported
        assert "Expense history import recovered" in caplog.text
        statistic = self.hass.states.get(expense_sensor).attributes[
            "history_statistic_id"
        ]
        recorder = get_instance(self.hass)
        metadata = await recorder.async_add_executor_job(
            lambda: get_metadata(self.hass, statistic_ids={statistic})
        )
        assert statistic in metadata

    @pytest.mark.parametrize("hass", [True], indirect=True)
    async def test_removing_entry_deletes_only_its_history_and_catalog(self):
        first_sensor = await self._enable_expense_history(1)
        second_sensor = await self._enable_expense_history(2)
        first_statistic = self.hass.states.get(first_sensor).attributes[
            "history_statistic_id"
        ]
        second_statistic = self.hass.states.get(second_sensor).attributes[
            "history_statistic_id"
        ]
        first_store = Path(self.entries[1].runtime_data.expense_history.store.path)
        second_store = Path(self.entries[2].runtime_data.expense_history.store.path)
        recorder = get_instance(self.hass)
        assert await asyncio.to_thread(first_store.is_file)
        assert await asyncio.to_thread(second_store.is_file)

        await self.hass.config_entries.async_remove(self.entries[1].entry_id)
        await self.hass.async_block_till_done()
        metadata = await recorder.async_add_executor_job(
            lambda: get_metadata(
                self.hass, statistic_ids={first_statistic, second_statistic}
            )
        )
        assert first_statistic not in metadata
        assert second_statistic in metadata
        assert not await asyncio.to_thread(first_store.exists)
        assert await asyncio.to_thread(second_store.is_file)
        assert self.hass.states.get(first_sensor) is None
        assert float(self.hass.states.get(second_sensor).state) == 4.25

    async def test_removing_entry_defers_recorder_cleanup_if_unavailable(
        self, monkeypatch
    ):
        expense_sensor = await self._enable_expense_history(1)
        entry = self.entries[1]
        statistic = self.hass.states.get(expense_sensor).attributes[
            "history_statistic_id"
        ]
        other_statistic = history.statistic_id(self.entries[2], "groceries")
        catalog = Path(entry.runtime_data.expense_history.store.path)
        await self.hass.config_entries.async_remove(entry.entry_id)
        assert not await asyncio.to_thread(catalog.exists)
        manager = history.history_cleanup(self.hass)
        assert await manager._store.async_load() == {"entries": [entry.entry_id]}

        # Simulate a catalog left behind after a failed storage removal.
        await history.history_store(self.hass, entry.entry_id).async_save({})
        recorder = Mock()
        recorder.async_block_till_done = AsyncMock()
        recorder.async_clear_statistics.side_effect = lambda ids, *, on_done: on_done()
        recorder.async_add_executor_job = AsyncMock(
            side_effect=[{statistic: {}, other_statistic: {}}, {}]
        )
        with monkeypatch.context() as patch:
            patch.setitem(self.hass.data, history.DATA_INSTANCE, recorder)
            patch.setattr(history, "get_instance", Mock(return_value=recorder))
            await manager.async_retry_pending()
        recorder.async_clear_statistics.assert_called_once_with(
            [statistic], on_done=ANY
        )
        assert not await asyncio.to_thread(catalog.exists)
        assert await manager._store.async_load() is None

    async def test_expense_sensor_works_without_recorder(self):
        self.groups["tGroup1"].transactions = [
            Transaction(
                id=None,
                uuid="expense",
                description="Test",
                amount=Amount("-4.25", "EUR"),
                membership_uuid_owner="member-1",
                allocations=[Allocation("member-1", Amount("-4.25", "EUR"))],
                date=dt_util.now().date().isoformat(),
                category="TRANSPORT",
            )
        ]
        flow = await self.hass.config_entries.options.async_init(
            self.entries[1].entry_id
        )
        await self.hass.config_entries.options.async_configure(
            flow["flow_id"], {"sensor_types": ["expenses"]}
        )
        await self.hass.async_block_till_done()
        entity = self.entity_id(1, "transport_expenses")
        assert float(self.hass.states.get(entity).state) == 4.25
        assert self.hass.states.get(self.entity_id(1)).state == "active"

    @pytest.mark.parametrize(
        "sensor_types", [[], ["expenses"], ["balance", "expenses"]]
    )
    async def test_initial_setup_configures_optional_sensors(self, sensor_types):
        assert self.entries[1].options == {"sensor_types": ["balance"]}
        self.groups["tGroup3"] = Tricount(
            id=3,
            uuid="group-3",
            title="Travel",
            description="",
            currency="EUR",
            public_identifier_token="tGroup3",
            members=[Member(3, "member-3", "Alice")],
            transactions=[
                Transaction(
                    id=None,
                    uuid="expense",
                    description="Test",
                    amount=Amount("-4.25", "EUR"),
                    membership_uuid_owner="member-3",
                    allocations=[Allocation("member-3", Amount("-4.25", "EUR"))],
                    date=dt_util.now().date().isoformat(),
                    category="TRANSPORT",
                )
            ],
        )
        flow = await self.hass.config_entries.flow.async_init(
            "tricount", context={"source": "user"}
        )
        flow = await self.hass.config_entries.flow.async_configure(
            flow["flow_id"], {"share_token": "https://tricount.com/tGroup3"}
        )
        flow = await self.hass.config_entries.flow.async_configure(
            flow["flow_id"], {"payer": "member-3", "sensor_types": sensor_types}
        )
        self.entries[3] = entry = flow["result"]
        await self.hass.async_block_till_done()

        assert entry.options == {"sensor_types": sensor_types}
        assert self.hass.states.get(self.entity_id(3)).state == "active"
        balance = self.registry.async_get_entity_id(
            "sensor", "tricount", f"{entry.entry_id}_member-3_balance"
        )
        expense = self.registry.async_get_entity_id(
            "sensor", "tricount", f"{entry.entry_id}_transport_expenses"
        )
        assert (balance is not None) == ("balance" in sensor_types)
        assert (expense is not None) == ("expenses" in sensor_types)
        if expense is not None:
            assert float(self.hass.states.get(expense).state) == 4.25
