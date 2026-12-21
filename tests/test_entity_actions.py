"""Exercise native Home Assistant action targeting with multiple Tricount groups."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from homeassistant import loader
from homeassistant.bootstrap import async_load_base_functionality
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from tricount import Credentials, Member, Tricount

from custom_components.tricount import api, config_flow, coordinator, services


class EntityActionTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        Path(directory.name, "custom_components").symlink_to(
            Path(__file__).resolve().parents[1] / "custom_components"
        )
        self.hass = HomeAssistant(directory.name)
        loader.async_setup(self.hass)
        self.hass.config.skip_pip = True
        self.hass.config_entries = ConfigEntries(self.hass, {})
        self.assertTrue(await async_load_base_functionality(self.hass))
        self.assertTrue(await async_setup_component(self.hass, "tricount", {}))
        self.addAsyncCleanup(self.hass.async_stop, force=True)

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

        fetch_group_patch = patch.object(
            config_flow, "fetch_group", side_effect=fetch_group
        )
        fetch_group_patch.start()
        self.addCleanup(fetch_group_patch.stop)
        self.balance_patch = patch.object(
            coordinator,
            "fetch_balances",
            side_effect=lambda credentials, token: api.calculate_balances(
                self.groups[token]
            ),
        )
        self.fetch_balances = self.balance_patch.start()
        self.addCleanup(self.balance_patch.stop)
        self.expense_patch = patch.object(
            services,
            "add_expense",
            return_value={"transaction_id": 42, "currency": "EUR"},
        )
        self.add_expense = self.expense_patch.start()
        self.addCleanup(self.expense_patch.stop)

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
        self.assertIsNotNone(entity_id)
        return entity_id

    async def test_actions_target_the_selected_group_only(self):
        first = self.entity_id(1)
        second = self.entity_id(2)
        self.assertNotEqual(first, second)
        self.assertEqual(self.hass.states.get(first).state, "active")
        self.assertEqual(self.hass.states.get(second).state, "active")

        response = await self.hass.services.async_call(
            "tricount",
            "add_expense",
            {"description": "Groceries", "amount": 10},
            target={"entity_id": second},
            blocking=True,
            return_response=True,
        )
        self.assertEqual(response, {second: {"transaction_id": 42, "currency": "EUR"}})
        self.add_expense.assert_called_once()
        self.assertEqual(self.add_expense.call_args.args[1], "tGroup2")
        self.assertEqual(self.add_expense.call_args.args[4], "member-2")

        with self.assertRaises(HomeAssistantError):
            await self.hass.services.async_call(
                "tricount",
                "add_expense",
                {"description": "Wrong target", "amount": 10},
                target={"entity_id": self.entity_id(1, "member-1_balance")},
                blocking=True,
            )
        self.add_expense.assert_called_once()

    async def test_group_target_can_refresh_after_a_failed_update(self):
        group_entity = self.entity_id(1)
        participant = self.entity_id(1, "member-1_balance")
        self.fetch_balances.side_effect = RuntimeError("Offline")
        with self.assertRaises(HomeAssistantError):
            await self.hass.services.async_call(
                "tricount", "update", target={"entity_id": group_entity}, blocking=True
            )
        self.assertEqual(self.hass.states.get(group_entity).state, "offline")
        self.assertEqual(self.hass.states.get(participant).state, "unavailable")

        self.fetch_balances.side_effect = (
            lambda credentials, token: api.calculate_balances(self.groups[token])
        )
        await self.hass.services.async_call(
            "tricount", "update", target={"entity_id": group_entity}, blocking=True
        )
        self.assertEqual(self.hass.states.get(group_entity).state, "active")
        self.assertEqual(self.hass.states.get(participant).state, "0")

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
        self.assertEqual(self.entity_id(1), group_entity)
        self.assertIsNone(self.hass.states.get(participant))
        self.assertEqual(self.hass.states.get(group_entity).state, "active")
