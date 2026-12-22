"""Regression tests for participant balance calculations."""

from decimal import Decimal

import pytest
from tricount import (
    Allocation,
    Amount,
    Member,
    Transaction,
    TransactionStatus,
    TransactionType,
    Tricount,
)

from custom_components.tricount.api import InvalidLedger, calculate_balances


def transaction(
    owner, amount, shares, kind=TransactionType.NORMAL, status=TransactionStatus.ACTIVE
):
    return Transaction(
        id=None,
        uuid="transaction",
        description="Test",
        amount=Amount(amount, "EUR"),
        membership_uuid_owner=owner,
        allocations=[
            Allocation(member, Amount(value, "EUR")) for member, value in shares
        ],
        date="2026-12-21",
        status=status,
        transaction_type=kind,
    )


def test_expenses_income_and_reimbursements_keep_homonyms_distinct():
    group = Tricount(
        id=1,
        uuid="group",
        title="Test",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[Member(1, "alice", "Alice"), Member(2, "bob", "Alice")],
        transactions=[
            transaction("alice", "-12.31", [("alice", "-6.16"), ("bob", "-6.15")]),
            transaction(
                "alice",
                "2.02",
                [("alice", "1.01"), ("bob", "1.01")],
                TransactionType.INCOME,
            ),
            transaction(
                "bob",
                "3.04",
                [("alice", "3.04"), ("bob", "0")],
                TransactionType.BALANCE,
            ),
            transaction(
                "bob",
                "-100",
                [("alice", "-100")],
                status=TransactionStatus.INACTIVE,
            ),
        ],
    )

    balances = calculate_balances(group)

    assert balances.currency == "EUR"
    assert balances.participants["alice"].amount == Decimal("2.10")
    assert balances.participants["bob"].amount == Decimal("-2.10")


@pytest.mark.parametrize(
    ("invalid_transaction", "message"),
    [
        (transaction("missing", "-10", [("alice", "-10")]), "owner is missing"),
        (
            transaction("alice", "-10", [("missing", "-10")]),
            "unknown Tricount participant",
        ),
        (
            transaction("alice", "-10", [("alice", "-5"), ("bob", "-4")]),
            "allocations do not match",
        ),
        (transaction("alice", "-10", [("alice", "-11")]), "allocations do not match"),
        (transaction("alice", "-10", []), "allocations do not match"),
    ],
)
def test_inconsistent_transactions_cannot_produce_a_balance(
    invalid_transaction, message
):
    group = Tricount(
        id=1,
        uuid="group",
        title="Test",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[Member(1, "alice", "Alice"), Member(2, "bob", "Bob")],
        transactions=[invalid_transaction],
    )
    with pytest.raises(InvalidLedger, match=message):
        calculate_balances(group)


def test_duplicate_member_identifiers_are_rejected():
    group = Tricount(
        id=1,
        uuid="group",
        title="Test",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[Member(1, "same", "Alice"), Member(2, "same", "Bob")],
    )
    with pytest.raises(InvalidLedger, match="duplicate participant"):
        calculate_balances(group)
