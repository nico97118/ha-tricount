"""Regression tests for the Tricount device token lifecycle."""

from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant
from tricount import Credentials, CredentialsNotReusableError

from custom_components.tricount import coordinator as coordinator_module
from custom_components.tricount.api import GroupBalances
from custom_components.tricount.coordinator import TricountCoordinator


@pytest.fixture
async def coordinator(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = Mock()
    entry = Mock(
        options={},
        data={
            "app_id": "old-app",
            "public_key_pem": "old-key",
            "share_token": "tTest",
            "payer": "alice",
        },
    )
    entry.async_create_task.side_effect = (
        lambda hass, operation, name, **kwargs: hass.async_create_task(
            operation, name, **kwargs
        )
    )
    return TricountCoordinator(hass, entry)


async def test_device_token_is_persisted_after_authentication(coordinator, monkeypatch):
    def fetch(credentials, token):
        credentials.device_token = "device-token"
        return GroupBalances("EUR", {})

    monkeypatch.setattr(coordinator_module, "fetch_balances", fetch)
    await coordinator._async_update_data()

    entry = coordinator.entry
    coordinator.hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data={**entry.data, "device_token": "device-token"}
    )


async def test_legacy_credentials_are_replaced_on_read(
    coordinator, monkeypatch, caplog
):
    new_credentials = Credentials("new-app", "new-key", "new-token")
    balances = GroupBalances("EUR", {})
    monkeypatch.setattr(Credentials, "generate", Mock(return_value=new_credentials))
    monkeypatch.setattr(
        coordinator_module,
        "fetch_balances",
        Mock(side_effect=[CredentialsNotReusableError("Old credentials"), balances]),
    )

    assert await coordinator._async_update_data() == balances
    assert "are no longer reusable" in caplog.text
    assert "Old credentials" not in caplog.text
    assert "new-token" not in caplog.text
    entry = coordinator.entry
    coordinator.hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data={**entry.data, **new_credentials.to_dict()}
    )
