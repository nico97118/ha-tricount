"""Regression tests for the Tricount device token lifecycle."""

from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from homeassistant.core import HomeAssistant
from tricount import Credentials, CredentialsNotReusableError

from custom_components.tricount.api import GroupBalances
from custom_components.tricount.coordinator import TricountCoordinator


class CredentialTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.hass = HomeAssistant(self.directory.name)
        self.hass.config_entries = Mock()
        self.entry = Mock(
            data={
                "app_id": "old-app",
                "public_key_pem": "old-key",
                "share_token": "tTest",
                "payer": "alice",
            }
        )
        self.coordinator = TricountCoordinator(self.hass, self.entry)

    async def test_device_token_is_persisted_after_authentication(self):
        def fetch(credentials, token):
            credentials.device_token = "device-token"
            return GroupBalances("EUR", {})

        with patch(
            "custom_components.tricount.coordinator.fetch_balances", side_effect=fetch
        ):
            await self.coordinator._async_update_data()

        self.hass.config_entries.async_update_entry.assert_called_once_with(
            self.entry, data={**self.entry.data, "device_token": "device-token"}
        )

    async def test_legacy_credentials_are_replaced_on_read(self):
        new_credentials = Credentials("new-app", "new-key", "new-token")
        balances = GroupBalances("EUR", {})
        with (
            patch(
                "custom_components.tricount.coordinator.Credentials.generate",
                return_value=new_credentials,
            ),
            patch(
                "custom_components.tricount.coordinator.fetch_balances",
                side_effect=[
                    CredentialsNotReusableError("Old credentials"),
                    balances,
                ],
            ),
        ):
            self.assertEqual(await self.coordinator._async_update_data(), balances)

        self.hass.config_entries.async_update_entry.assert_called_once_with(
            self.entry, data={**self.entry.data, **new_credentials.to_dict()}
        )
