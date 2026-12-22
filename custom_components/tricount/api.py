"""Synchronous adapter for the unofficial Tricount API."""

import logging
import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from urllib.parse import urlsplit

from requests.adapters import HTTPAdapter
from requests.exceptions import RequestException

from tricount import (
    Amount,
    Category,
    Credentials,
    Member,
    MemberStatus,
    Transaction,
    TransactionStatus,
    TransactionType,
    Tricount,
    TricountAPI,
)

_LOGGER = logging.getLogger(__name__)


def describe_api_error(error: Exception) -> str:
    """Return diagnostic details without exception messages or request data."""
    name = type(error).__name__
    if isinstance(error, RequestException) and error.response is not None:
        status = error.response.status_code
        if isinstance(status, int):
            return f"{name} (HTTP {status})"
    return name


class InvalidExpense(ValueError):
    """The group or expense cannot be used with the supplied parameters."""


@dataclass(frozen=True)
class ParticipantBalance:
    """Current monetary balance for one participant."""

    name: str
    amount: Decimal


@dataclass
class CategoryExpenses:
    """Expenses in one category, grouped by the Tricount transaction date."""

    label: str
    daily: dict[date, Decimal] = field(default_factory=dict)
    undated: Decimal = Decimal(0)

    @property
    def total(self) -> Decimal:
        return sum(self.daily.values(), self.undated)


@dataclass(frozen=True)
class GroupBalances:
    """A snapshot of balances from a single Tricount."""

    currency: str
    participants: dict[str, ParticipantBalance]
    is_archived: bool = False
    expenses: dict[str, CategoryExpenses] = field(default_factory=dict)


class TimeoutAdapter(HTTPAdapter):
    """Bound the HTTP calls made by the underlying synchronous client."""

    def send(self, request, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = (10, 30)
        return super().send(request, **kwargs)


def share_token(value: str) -> str:
    """Extract a token from a Tricount sharing URL or a bare token."""
    value = value.strip()
    if "://" in value:
        url = urlsplit(value)
        if url.scheme != "https" or url.netloc.lower() not in {
            "tricount.com",
            "www.tricount.com",
        }:
            raise ValueError("Invalid Tricount URL")
        value = url.path.rstrip("/").rsplit("/", 1)[-1]
    if not re.fullmatch(r"t[A-Za-z0-9]+", value):
        raise ValueError("Invalid Tricount token")
    return value


@contextmanager
def authenticated_client(credentials: Credentials):
    """Open a bounded API session using the saved installation identity."""
    client = TricountAPI(credentials)
    client.session.mount("https://", TimeoutAdapter())
    with client.session:
        _LOGGER.debug("Authenticating Tricount API installation")
        client.authenticate()
        _LOGGER.debug("Tricount API authentication succeeded")
        yield client


def active_members(group: Tricount) -> list[Member]:
    return [member for member in group.members if member.status == MemberStatus.ACTIVE]


def fetch_group(token: str) -> tuple[Credentials, Tricount]:
    """Discover a group without joining it or writing any expense."""
    _LOGGER.debug("Generating Tricount API installation identity for group discovery")
    credentials = Credentials.generate()
    with authenticated_client(credentials) as client:
        _LOGGER.debug("Retrieving shared Tricount group")
        group = client.get_tricount(token)
    if group.is_archived or not active_members(group):
        raise InvalidExpense("The Tricount is archived or has no active participants")
    _LOGGER.debug("Discovered Tricount group with %d participants", len(group.members))
    return credentials, group


def calculate_balances(group: Tricount) -> GroupBalances:
    """Compute each participant's balance using exact, group-currency amounts."""
    balances: defaultdict[str, Decimal] = defaultdict(Decimal)
    expenses: dict[str, CategoryExpenses] = {}
    for transaction in group.transactions:
        if transaction.status != TransactionStatus.ACTIVE:
            continue

        amount = balance_amount(transaction.amount, group.currency)
        if transaction.transaction_type == TransactionType.NORMAL:
            key, label = expense_category(transaction)
            category = expenses.setdefault(key, CategoryExpenses(label))
            try:
                day = datetime.fromisoformat(transaction.date).date()
            except TypeError, ValueError:
                category.undated += amount
            else:
                category.daily[day] = category.daily.get(day, Decimal(0)) + amount

        # A reimbursement credits the person paying it, while income debits
        # the person receiving it. Normal expenses credit the person paying.
        direction = -1 if transaction.transaction_type == TransactionType.INCOME else 1
        owner = transaction.membership_uuid_owner
        if not owner:
            raise ValueError("Transaction has no owner")
        balances[owner] += direction * amount
        for allocation in transaction.allocations:
            if not allocation.membership_uuid:
                raise ValueError("Allocation has no participant")
            balances[allocation.membership_uuid] -= direction * balance_amount(
                allocation.amount, group.currency
            )

    return GroupBalances(
        currency=group.currency,
        participants={
            member.uuid: ParticipantBalance(member.display_name, balances[member.uuid])
            for member in group.members
        },
        is_archived=group.is_archived,
        expenses=expenses,
    )


def expense_category(transaction: Transaction) -> tuple[str, str]:
    """Identify standard, custom and uncategorized expenses without slug collisions."""
    if not transaction.category_custom:
        if not transaction.category:
            return "uncategorized", "Uncategorized"
        try:
            standard = Category(transaction.category.upper())
        except ValueError:
            pass
        else:
            key = standard.value.lower()
            label = (
                "Accommodation"
                if standard == Category.TRAVEL
                else key.replace("_", " ").title()
            )
            return key, label

    label = transaction.category_custom or transaction.category
    return f"custom_{sha256(label.encode()).hexdigest()[:20]}", label


def balance_amount(amount: Amount, currency: str) -> Decimal:
    """Read an amount in the group currency without losing precision."""
    value = Decimal(amount.value)
    if not value.is_finite() or amount.currency != currency:
        raise ValueError("Invalid transaction amount or currency")
    return abs(value)


def fetch_balances(credentials: Credentials, token: str) -> GroupBalances:
    """Read the current group balances without writing to Tricount."""
    with authenticated_client(credentials) as client:
        _LOGGER.debug("Retrieving Tricount transactions for balance calculation")
        group = client.get_tricount(token)
        balances = calculate_balances(group)
        _LOGGER.debug(
            "Calculated balances for %d participants from %d transactions",
            len(balances.participants),
            len(group.transactions),
        )
        return balances


def resolve_member(members: list[Member], identifier: str) -> Member:
    """Resolve a member by UUID or an unambiguous exact display name."""
    matches = [member for member in members if member.uuid == identifier]
    if not matches:
        matches = [member for member in members if member.display_name == identifier]
    if len(matches) != 1:
        raise InvalidExpense("Participant is unknown, inactive or ambiguous")
    return matches[0]


def add_expense(
    credentials: Credentials,
    token: str,
    description: str,
    amount: Decimal,
    payer: str,
    beneficiaries: list[str] | None,
    date: datetime,
    category: str | None = None,
) -> dict:
    """Join the configured group, resolve current members, and create one expense."""
    standard_category = None
    custom_category = None
    if category is not None:
        try:
            standard_category = Category(category.upper())
        except ValueError:
            custom_category = category

    with authenticated_client(credentials) as client:
        _LOGGER.debug("Joining shared Tricount group to create an expense")
        group = client.join_tricount(token)
        if group.is_archived:
            raise InvalidExpense("The Tricount is archived")
        members = active_members(group)
        paid_by = resolve_member(members, payer)
        split = (
            members
            if beneficiaries is None
            else [resolve_member(members, identifier) for identifier in beneficiaries]
        )
        if not split or len({member.uuid for member in split}) != len(split):
            raise InvalidExpense("Select at least one beneficiary without duplicates")

        # The library's equal split rounds each share independently. Distribute
        # the remaining cents so that the allocations sum to the exact total.
        cents = int(amount * 100)
        share, remainder = divmod(cents, len(split))
        allocations = [
            (member, (share + (index < remainder)) / 100)
            for index, member in enumerate(split)
        ]
        _LOGGER.debug(
            "Submitting Tricount expense (beneficiaries: %d, categorized: %s, custom category: %s)",
            len(allocations),
            category is not None,
            custom_category is not None,
        )
        transaction_id = client.create_transaction_custom_split(
            tricount=group,
            description=description,
            amount=float(amount),
            payer=paid_by,
            allocations=allocations,
            date=date,
            category=standard_category,
            category_custom=custom_category,
        )
        _LOGGER.debug("Tricount API confirmed expense creation")
        return {"transaction_id": transaction_id, "currency": group.currency}
