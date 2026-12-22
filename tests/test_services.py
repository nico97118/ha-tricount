"""Regression tests for expense category validation and translated selectors."""

import json
import logging
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import probatio
import pytest
import yaml
from tricount import Category, Credentials, Member, Tricount

from custom_components.tricount import api
from custom_components.tricount.services import ADD_EXPENSE_SCHEMA, UPDATE_SCHEMA

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "tricount"


@pytest.fixture
def expense():
    return {"device_id": "household-device", "description": "Groceries", "amount": 10}


@pytest.fixture
def service_definitions():
    return yaml.safe_load((INTEGRATION / "services.yaml").read_text())


@pytest.mark.parametrize("category", list(Category))
@pytest.mark.parametrize("uppercase", [False, True])
def test_standard_categories_accept_ui_and_legacy_values(expense, category, uppercase):
    value = category.value if uppercase else category.value.lower()
    result = ADD_EXPENSE_SCHEMA({**expense, "category": value})
    assert result["category"] == value


@pytest.mark.parametrize("value", ["Electricity ⚡", "EV charging", "  Mixed Case  "])
def test_custom_categories_accept_free_text(expense, value):
    result = ADD_EXPENSE_SCHEMA({**expense, "category": value})
    assert result["category"] == value.strip()


@pytest.mark.parametrize("value", ["", "  "])
def test_empty_category_is_rejected(expense, value):
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA({**expense, "category": value})


@pytest.mark.parametrize(
    ("value", "standard", "custom"),
    [
        ("groceries", Category.GROCERIES, None),
        ("GrOcErIeS", Category.GROCERIES, None),
        ("OTHER", Category.OTHER, None),
        ("Electricity ⚡", None, "Electricity ⚡"),
        ("EV charging", None, "EV charging"),
        (None, None, None),
    ],
)
def test_expense_routes_category_to_api(monkeypatch, value, standard, custom, caplog):
    caplog.set_level(logging.DEBUG, logger="custom_components.tricount.api")
    member = Member(1, "alice", "Alice")
    group = Tricount(
        id=1,
        uuid="group-1",
        title="Household",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[member],
    )
    client = MagicMock()
    client.join_tricount.return_value = group
    client.create_transaction_custom_split.return_value = 42
    authenticated_client = MagicMock()
    authenticated_client.return_value.__enter__.return_value = client
    monkeypatch.setattr(api, "authenticated_client", authenticated_client)

    api.add_expense(
        Credentials("app", "key", "device-token"),
        "tTest",
        api.ExpenseRequest(
            "Private expense description",
            Decimal("1.00"),
            "alice",
            None,
            datetime.now(UTC),
            value,
        ),
    )

    call = client.create_transaction_custom_split.call_args.kwargs
    assert call["category"] is standard
    assert call["category_custom"] == custom
    assert "Submitting Tricount expense (beneficiaries: 1" in caplog.text
    assert "Tricount API confirmed expense creation" in caplog.text
    assert "Private expense description" not in caplog.text
    assert "tTest" not in caplog.text
    assert "device-token" not in caplog.text
    assert "Alice" not in caplog.text
    if custom is not None:
        assert custom not in caplog.text


@pytest.mark.parametrize("language", ["en", "fr"])
def test_category_selector_matches_the_translations_and_api(
    service_definitions, language
):
    fields = service_definitions["add_expense"]["fields"]
    selector = fields["category"]["selector"]["select"]
    assert selector["custom_value"] is True
    assert "category_custom" not in fields
    options = selector["options"]
    assert set(options) == {category.value.lower() for category in Category}
    translations = json.loads(
        (INTEGRATION / "translations" / f"{language}.json").read_text()
    )
    assert set(translations["selector"]["expense_category"]["options"]) == set(options)


def test_action_errors_have_english_and_french_translations():
    english = json.loads((INTEGRATION / "translations" / "en.json").read_text())[
        "exceptions"
    ]
    french = json.loads((INTEGRATION / "translations" / "fr.json").read_text())[
        "exceptions"
    ]
    keys = {
        "single_expense_target",
        "invalid_device_target",
        "invalid_expense",
        "invalid_participant",
        "invalid_beneficiaries",
        "invalid_amount",
        "invalid_amount_precision",
        "exchange_rate_unavailable",
        "invalid_exchange_rate",
        "converted_amount_too_small",
        "archived_group",
        "entry_unloading",
        "expense_unconfirmed",
        "refresh_failed",
    }
    assert keys <= english.keys() == french.keys()
    for translations in (english, french):
        assert all(translations[key]["message"] for key in keys)
        assert "{currency}" in translations["invalid_amount_precision"]["message"]


def test_removed_category_custom_field_is_rejected(expense):
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA(
            {**expense, "category": "groceries", "category_custom": "Food"}
        )


def test_expense_requires_a_target():
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA({"description": "Groceries", "amount": 10})


@pytest.mark.parametrize("action", ["add_expense", "update"])
def test_actions_select_tricount_devices(service_definitions, action):
    definition = service_definitions[action]
    assert "target" not in definition
    field = definition["fields"]["device_id"]
    assert field["required"] is True
    selector = field["selector"]["device"]
    assert selector["integration"] == "tricount"
    assert selector.get("multiple", False) == (action == "update")


@pytest.mark.parametrize(
    "schema,data",
    [(ADD_EXPENSE_SCHEMA, {"description": "Test", "amount": 10}), (UPDATE_SCHEMA, {})],
)
@pytest.mark.parametrize(
    "target",
    [
        {},
        {"device_id": []},
        {"device_id": "device", "entity_id": "sensor.household"},
        {"area_id": "kitchen"},
    ],
)
def test_device_schemas_reject_missing_or_non_device_targets(schema, data, target):
    with pytest.raises(probatio.Invalid):
        schema({**data, **target})
