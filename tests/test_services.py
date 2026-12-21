"""Regression tests for expense category validation and translated selectors."""

import json
from pathlib import Path
from unittest import TestCase

import probatio
import yaml
from tricount import Category

from custom_components.tricount.services import ADD_EXPENSE_SCHEMA

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "tricount"


class ExpenseCategoryTests(TestCase):
    def setUp(self):
        self.expense = {
            "entity_id": "sensor.household",
            "description": "Groceries",
            "amount": 10,
        }

    def test_standard_categories_accept_ui_and_legacy_values(self):
        for category in Category:
            for value in (category.value.lower(), category.value):
                with self.subTest(category=value):
                    result = ADD_EXPENSE_SCHEMA({**self.expense, "category": value})
                    self.assertIs(result["category"], category)

    def test_category_selector_matches_the_translations_and_api(self):
        services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
        options = services["add_expense"]["fields"]["category"]["selector"]["select"][
            "options"
        ]
        self.assertEqual(
            set(options), {category.value.lower() for category in Category}
        )
        for language in ("en", "fr"):
            translations = json.loads(
                (INTEGRATION / "translations" / f"{language}.json").read_text()
            )
            labels = translations["selector"]["expense_category"]["options"]
            self.assertEqual(set(labels), set(options))

    def test_standard_and_custom_categories_are_mutually_exclusive(self):
        with self.assertRaises(probatio.Invalid):
            ADD_EXPENSE_SCHEMA(
                {**self.expense, "category": "groceries", "category_custom": "Food"}
            )

    def test_expense_requires_a_target(self):
        with self.assertRaises(probatio.Invalid):
            ADD_EXPENSE_SCHEMA({"description": "Groceries", "amount": 10})

    def test_actions_target_group_status_sensors(self):
        services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
        for action in ("add_expense", "update"):
            with self.subTest(action=action):
                self.assertEqual(
                    services[action]["target"]["entity"],
                    {
                        "integration": "tricount",
                        "domain": "sensor",
                        "device_class": "enum",
                    },
                )
