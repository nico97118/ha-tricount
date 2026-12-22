"""Verify category totals and the daily cumulative statistics calculation."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from tricount import (
    Allocation,
    Amount,
    Member,
    Transaction,
    TransactionStatus,
    TransactionType,
    Tricount,
)

from custom_components.tricount.api import CategoryExpenses, calculate_balances
from custom_components.tricount.history import daily_statistics


def expense(
    amount,
    day,
    category=None,
    custom=None,
    kind=TransactionType.NORMAL,
    status=TransactionStatus.ACTIVE,
):
    return Transaction(
        id=None,
        uuid="expense",
        description="Test",
        amount=Amount(amount, "EUR"),
        membership_uuid_owner="alice",
        allocations=[Allocation("alice", Amount(amount, "EUR"))],
        date=day,
        category=category,
        category_custom=custom,
        transaction_type=kind,
        status=status,
    )


def test_category_totals_include_only_active_expenses_and_preserve_custom_labels():
    group = Tricount(
        id=1,
        uuid="group",
        title="Test",
        description="",
        currency="EUR",
        public_identifier_token="tTest",
        members=[Member(1, "alice", "Alice")],
        transactions=[
            expense("-10.12", "2026-01-02", "GROCERIES"),
            expense("-5.01", "2026-01-02 12:34:56", "GROCERIES"),
            expense("-2.00", "2026-01-03", "GROCERIES"),
            expense("-3.00", "2026-01-03", "OTHER", "Groceries"),
            expense("-4.00", "2026-01-03", "OTHER", "Café"),
            expense("-5.00", "2026-01-03", "OTHER", "Cafe"),
            expense("-6.00", "2026-01-03"),
            expense("-7.00", "2026-01-03", "OTHER"),
            expense(
                "-100", "2026-01-04", "GROCERIES", status=TransactionStatus.INACTIVE
            ),
            expense("20", "2026-01-04", "GROCERIES", kind=TransactionType.INCOME),
            expense("30", "2026-01-04", kind=TransactionType.BALANCE),
        ],
    )
    categories = calculate_balances(group).expenses
    groceries = categories["groceries"]
    assert groceries.daily == {
        date(2026, 1, 2): Decimal("15.13"),
        date(2026, 1, 3): Decimal("2.00"),
    }
    assert groceries.total == Decimal("17.13")
    assert categories["uncategorized"].total == Decimal("6.00")
    assert categories["other"].total == Decimal("7.00")
    assert {
        category.label: category.total
        for key, category in categories.items()
        if key.startswith("custom_")
    } == {
        "Groceries": Decimal("3.00"),
        "Café": Decimal("4.00"),
        "Cafe": Decimal("5.00"),
    }


def test_daily_history_includes_zero_baseline_and_days_without_expenses():
    first = date(2026, 1, 1)
    category = CategoryExpenses(
        "Groceries",
        {
            first + timedelta(days=1): Decimal("12.35"),
            first + timedelta(days=3): Decimal("4.50"),
            first + timedelta(days=6): Decimal("100"),
        },
        undated=Decimal("3.00"),
    )
    rows = daily_statistics(category, first, first + timedelta(days=4), UTC)
    assert [row["sum"] for row in rows] == [0, 12.35, 12.35, 16.85, 16.85]
    assert [row["state"] for row in rows] == [0, 12.35, 12.35, 16.85, 16.85]
    assert rows[0]["start"] == datetime(2026, 1, 1, tzinfo=UTC)
    assert category.total == Decimal("119.85")


def test_daily_history_preserves_dates_in_a_fractional_offset_timezone():
    day = date(2026, 1, 1)
    zone = ZoneInfo("Asia/Kolkata")
    rows = daily_statistics(
        CategoryExpenses("Test", {day: Decimal("2")}), day, day, zone
    )
    start = rows[0]["start"]
    assert start.minute == 0
    assert start.astimezone(zone).date() == day
