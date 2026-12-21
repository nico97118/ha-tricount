"""Regression tests for expense category validation and translated selectors."""

import json
from pathlib import Path

import probatio
import pytest
import yaml
from tricount import Category

from custom_components.tricount.services import ADD_EXPENSE_SCHEMA

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "tricount"


@pytest.fixture
def expense():
    return {"entity_id": "sensor.household", "description": "Groceries", "amount": 10}


@pytest.fixture
def service_definitions():
    return yaml.safe_load((INTEGRATION / "services.yaml").read_text())


@pytest.mark.parametrize("category", list(Category))
@pytest.mark.parametrize("uppercase", [False, True])
def test_standard_categories_accept_ui_and_legacy_values(expense, category, uppercase):
    value = category.value if uppercase else category.value.lower()
    result = ADD_EXPENSE_SCHEMA({**expense, "category": value})
    assert result["category"] is category


@pytest.mark.parametrize("language", ["en", "fr"])
def test_category_selector_matches_the_translations_and_api(
    service_definitions, language
):
    options = service_definitions["add_expense"]["fields"]["category"]["selector"][
        "select"
    ]["options"]
    assert set(options) == {category.value.lower() for category in Category}
    translations = json.loads(
        (INTEGRATION / "translations" / f"{language}.json").read_text()
    )
    assert set(translations["selector"]["expense_category"]["options"]) == set(options)


def test_standard_and_custom_categories_are_mutually_exclusive(expense):
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA(
            {**expense, "category": "groceries", "category_custom": "Food"}
        )


def test_expense_requires_a_target():
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA({"description": "Groceries", "amount": 10})


@pytest.mark.parametrize("action", ["add_expense", "update"])
def test_actions_target_group_status_sensors(service_definitions, action):
    assert service_definitions[action]["target"]["entity"] == {
        "integration": "tricount",
        "domain": "sensor",
        "device_class": "enum",
    }
