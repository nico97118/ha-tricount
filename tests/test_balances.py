"""Regression tests for participant balance calculations."""

from decimal import Decimal
from unittest import TestCase

from tricount import (
    Allocation,
    Amount,
    Member,
    Transaction,
    TransactionStatus,
    TransactionType,
    Tricount,
)

from custom_components.tricount.api import calculate_balances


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


class BalanceTests(TestCase):
    def test_expenses_income_and_reimbursements_keep_homonyms_distinct(self):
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

        self.assertEqual(balances.currency, "EUR")
        self.assertEqual(balances.participants["alice"].amount, Decimal("2.10"))
        self.assertEqual(balances.participants["bob"].amount, Decimal("-2.10"))
