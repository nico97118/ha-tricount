"""Daily read, write and cleanup smoke test against the dedicated Tricount."""

import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest
from tricount import Category, TransactionStatus, TransactionType, Tricount
from tricount.client import BASE_URL

from custom_components.tricount import api

GROUP_TITLE = "ha-tricount CI test"
EXPENSE_PREFIX = "ha-tricount-ci:"


def assert_test_group(group):
    """Only permit mutations on the dedicated synthetic test group."""
    assert group.title == GROUP_TITLE
    assert group.currency == "EUR"
    assert not group.is_archived
    assert len(api.active_members(group)) >= 2


@contextmanager
def api_step(label):
    """Report API failures without including access tokens or response bodies."""
    try:
        yield
    except Exception as error:
        response = getattr(error, "response", None)
        status = f", HTTP {response.status_code}" if response is not None else ""
        pytest.fail(f"{label}: {type(error).__name__}{status}", pytrace=False)


def active_test_expenses(group, description=None):
    return [
        transaction
        for transaction in group.transactions
        if transaction.status == TransactionStatus.ACTIVE
        and re.fullmatch(r"ha-tricount-ci:[0-9a-f]{32}", transaction.description)
        and (description is None or transaction.description == description)
    ]


def remove_test_expenses(credentials, token, description=None, transaction_id=None):
    """Remove only generated CI expenses, including leftovers from interrupted runs."""
    with api.authenticated_client(credentials) as client:
        group = client.join_tricount(token)
        assert_test_group(group)
        ids = {
            transaction.id for transaction in active_test_expenses(group, description)
        }
        if transaction_id is not None:
            assert all(
                transaction.description == description
                for transaction in group.transactions
                if transaction.id == transaction_id
            )
            ids.add(transaction_id)
        assert None not in ids
        for expense_id in ids:
            client.delete_transaction(group, expense_id)
        assert not active_test_expenses(client.get_tricount(token), description)


@pytest.mark.live
@pytest.mark.parametrize(
    ("category", "expected_category", "expected_custom", "currency", "amount"),
    [
        ("groceries", Category.GROCERIES.value, None, None, Decimal("1.00")),
        (
            "CI electricity ⚡",
            Category.OTHER.value,
            "CI electricity ⚡",
            None,
            Decimal("1.00"),
        ),
        (
            "CI custom label",
            Category.OTHER.value,
            "CI custom label",
            "JPY",
            Decimal("1001"),
        ),
    ],
)
def test_live_expense_cycle(
    category, expected_category, expected_custom, currency, amount
):
    link = os.getenv("TRICOUNT_TEST_SHARE_LINK")
    if not link:
        pytest.fail("TRICOUNT_TEST_SHARE_LINK is not configured", pytrace=False)

    with api_step("authenticate and read the test group"):
        token = api.share_token(link)
        credentials, group = api.fetch_group(token)
        assert_test_group(group)
        payer, beneficiary = api.active_members(group)[:2]

    with api_step("clean up interrupted CI runs and read initial balances"):
        if active_test_expenses(group):
            remove_test_expenses(credentials, token)
        before = api.fetch_balances(credentials, token)

    description = f"{EXPENSE_PREFIX}{uuid4().hex}"
    expense_date = datetime.now(UTC) - timedelta(days=2)
    transaction_id = None
    try:
        with api_step("create a categorized expense"):
            result = api.add_expense(
                credentials,
                token,
                api.ExpenseRequest(
                    description,
                    amount,
                    payer.uuid,
                    (payer.uuid, beneficiary.uuid),
                    expense_date,
                    category,
                    currency,
                ),
            )
            returned_id = result["transaction_id"]
            assert type(returned_id) is int and returned_id > 0
            transaction_id = returned_id
            assert result["currency"] == "EUR"

        with api_step("read back the expense and verify balances"):
            with api.authenticated_client(credentials) as client:
                if currency is None:
                    group = client.get_tricount(token)
                    converted = amount
                else:
                    # The library models only the converted amount. Check the original
                    # currency and allocations using the full registry response.
                    response = client.session.get(
                        f"{BASE_URL}/v1/user/{client.user_id}/registry",
                        params={"public_identifier_token": token},
                    )
                    response.raise_for_status()
                    registry = next(
                        item["Registry"]
                        for item in response.json()["Response"]
                        if "Registry" in item
                    )
                    group = Tricount.from_dict(registry)
                    raw = next(
                        item["RegistryEntry"]
                        for item in registry["all_registry_entry"]
                        if item.get("RegistryEntry", {}).get("id") == transaction_id
                    )
                    assert raw["amount_local"]["currency"] == currency
                    assert Decimal(raw["amount_local"]["value"]) == -amount
                    rate = Decimal(raw["exchange_rate"])
                    assert rate > 0
                    converted = (amount * rate).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                    local_allocations = [
                        allocation["amount_local"] for allocation in raw["allocations"]
                    ]
                    assert all(
                        allocation["currency"] == currency
                        for allocation in local_allocations
                    )
                    assert (
                        sum(
                            Decimal(allocation["value"])
                            for allocation in local_allocations
                        )
                        == -amount
                    )
                    assert sorted(
                        abs(Decimal(allocation["value"]))
                        for allocation in local_allocations
                    ) == [Decimal(500), Decimal(501)]
            transactions = active_test_expenses(group, description)
            assert len(transactions) == 1
            transaction = transactions[0]
            assert transaction.id == transaction_id
            assert transaction.transaction_type == TransactionType.NORMAL
            assert transaction.membership_uuid_owner == payer.uuid
            assert transaction.amount.currency == "EUR"
            assert Decimal(transaction.amount.value) == -converted
            assert transaction.category == expected_category
            assert transaction.category_custom == expected_custom
            assert (
                datetime.fromisoformat(transaction.date).date() == expense_date.date()
            )

            assert all(
                allocation.amount.currency == "EUR"
                for allocation in transaction.allocations
            )
            shares = {
                allocation.membership_uuid: abs(Decimal(allocation.amount.value))
                for allocation in transaction.allocations
            }
            assert sum(shares.values()) == converted
            assert abs(shares[payer.uuid] - shares[beneficiary.uuid]) <= Decimal("0.01")
            after = api.calculate_balances(group)
            category_id, label = api.expense_category(transaction)
            initial_category = before.expenses.get(
                category_id, api.CategoryExpenses(label)
            )
            updated_category = after.expenses[category_id]
            assert updated_category.total == initial_category.total + converted
            assert updated_category.daily[expense_date.date()] == (
                initial_category.daily.get(expense_date.date(), Decimal(0)) + converted
            )
            assert after.participants[payer.uuid].amount == (
                before.participants[payer.uuid].amount + converted - shares[payer.uuid]
            )
            assert after.participants[beneficiary.uuid].amount == (
                before.participants[beneficiary.uuid].amount - shares[beneficiary.uuid]
            )
    finally:
        with api_step("delete the generated test expense and restore initial balances"):
            remove_test_expenses(credentials, token, description, transaction_id)
            assert api.fetch_balances(credentials, token) == before
