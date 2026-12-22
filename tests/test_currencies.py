"""Validate the expense currency and exact dual-currency allocations."""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import probatio
import pytest
from tricount import Credentials, Member, Tricount

from custom_components.tricount import api
from custom_components.tricount.services import ADD_EXPENSE_SCHEMA


@pytest.fixture
def expense():
    return {"device_id": "test-device", "description": "Test", "amount": 10}


@pytest.mark.parametrize("currency", ["usd", " USD ", "USD"])
def test_currency_action_field_is_normalized(expense, currency):
    assert ADD_EXPENSE_SCHEMA({**expense, "currency": currency})["currency"] == "USD"
    assert "currency" not in ADD_EXPENSE_SCHEMA(expense)


@pytest.mark.parametrize("currency", ["", "XYZ", "US", "USD1"])
def test_invalid_currency_code_is_rejected(expense, currency):
    with pytest.raises(probatio.Invalid):
        ADD_EXPENSE_SCHEMA({**expense, "currency": currency})


@pytest.fixture
def client(monkeypatch):
    group = Tricount(
        id=1,
        uuid="group",
        title="Test",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[Member(1, "alice", "Alice"), Member(2, "bob", "Bob")],
    )
    client = MagicMock()
    client.join_tricount.return_value = group
    client.create_transaction_custom_split.return_value = 42
    client.session.post.return_value.json.return_value = {
        "Response": [{"Id": {"id": 42}}]
    }
    authenticated = MagicMock()
    authenticated.return_value.__enter__.return_value = client
    monkeypatch.setattr(api, "authenticated_client", authenticated)
    return client


def submit(amount, currency=None, category=None):
    return api.add_expense(
        Credentials("app", "key", "token"),
        "tTest",
        api.ExpenseRequest(
            "Test expense",
            Decimal(amount),
            "alice",
            None,
            datetime.now(UTC),
            category,
            currency,
        ),
    )


@pytest.mark.parametrize("currency", [None, "JPY"])
def test_reference_currency_uses_original_creation_path(client, currency):
    client.join_tricount.return_value.currency = "JPY"
    assert submit("1001", currency) == {"transaction_id": 42, "currency": "JPY"}
    client.get_exchange_rate.assert_not_called()
    client.session.post.assert_not_called()
    allocations = client.create_transaction_custom_split.call_args.kwargs["allocations"]
    assert [amount for _, amount in allocations] == [501, 500]


@pytest.mark.parametrize(
    ("category", "expected"), [("groceries", "GROCERIES"), (None, None)]
)
def test_foreign_expense_preserves_standard_and_omitted_categories(
    client, category, expected
):
    client.get_exchange_rate.return_value = 0.8
    submit("10", "USD", category)
    payload = client.session.post.call_args.kwargs["json"]
    assert payload.get("category") == expected
    assert "category_custom" not in payload


@pytest.mark.parametrize(
    ("currency", "amount", "rate", "converted", "local_shares", "converted_shares"),
    [
        ("USD", "10.01", 0.8, "8.01", ["5.01", "5.00"], ["4.01", "4.00"]),
        ("JPY", "1001", 0.0061, "6.11", ["501", "500"], ["3.06", "3.05"]),
        ("KWD", "1.001", 3, "3.00", ["0.501", "0.500"], ["1.50", "1.50"]),
    ],
)
def test_foreign_expense_preserves_local_and_converted_amounts(
    client, currency, amount, rate, converted, local_shares, converted_shares
):
    client.get_exchange_rate.return_value = rate
    assert submit(amount, currency, "Coffee ☕") == {
        "transaction_id": 42,
        "currency": "EUR",
    }
    client.get_exchange_rate.assert_called_once_with(currency, "EUR")
    client.create_transaction_custom_split.assert_not_called()
    client.session.post.assert_called_once()
    payload = client.session.post.call_args.kwargs["json"]
    assert payload["amount"] == {"value": f"-{converted}", "currency": "EUR"}
    assert payload["amount_local"] == {"value": f"-{amount}", "currency": currency}
    assert Decimal(payload["exchange_rate"]) == Decimal(str(rate))
    assert payload["category"] == "OTHER"
    assert payload["category_custom"] == "Coffee ☕"
    assert [allocation["membership_uuid"] for allocation in payload["allocations"]] == [
        "alice",
        "bob",
    ]
    assert [allocation["amount_local"] for allocation in payload["allocations"]] == [
        {"value": f"-{share}", "currency": currency} for share in local_shares
    ]
    assert [allocation["amount"] for allocation in payload["allocations"]] == [
        {"value": f"-{share}", "currency": "EUR"} for share in converted_shares
    ]


@pytest.mark.parametrize(("currency", "amount"), [("EUR", "1.001"), ("JPY", "1.5")])
def test_invalid_currency_precision_is_rejected_before_write(client, currency, amount):
    with pytest.raises(api.InvalidExpense, match="decimal places"):
        submit(amount, currency)
    client.get_exchange_rate.assert_not_called()
    client.session.post.assert_not_called()
    client.create_transaction_custom_split.assert_not_called()


@pytest.mark.parametrize("rate", [0, -1, float("nan"), float("inf"), 0.00001])
def test_invalid_rate_or_zero_converted_amount_is_rejected_before_write(client, rate):
    client.get_exchange_rate.return_value = rate
    with pytest.raises(api.InvalidExpense):
        submit("1", "USD")
    client.session.post.assert_not_called()


def test_missing_exchange_rate_is_rejected_before_write(client):
    client.get_exchange_rate.side_effect = ValueError("Rate unavailable")
    with pytest.raises(api.InvalidExpense, match="No exchange rate"):
        submit("1", "USD")
    client.session.post.assert_not_called()
