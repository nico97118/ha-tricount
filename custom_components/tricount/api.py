"""Synchronous adapter for the unofficial Tricount API."""

import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from hashlib import sha256
from typing import TypedDict
from urllib.parse import urlsplit
from uuid import uuid4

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
from tricount.client import BASE_URL

_LOGGER = logging.getLogger(__name__)
# ISO 4217 minor units for currencies whose precision differs from two decimals.
_CURRENCY_DECIMALS = {
    **dict.fromkeys(
        (
            "BIF",
            "CLP",
            "DJF",
            "GNF",
            "ISK",
            "JPY",
            "KMF",
            "KRW",
            "PYG",
            "RWF",
            "UGX",
            "UYI",
            "VND",
            "VUV",
            "XAF",
            "XOF",
            "XPF",
        ),
        0,
    ),
    **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3),
    "CLF": 4,
    "UYW": 4,
}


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

    def __init__(
        self,
        message: str,
        translation_key: str = "invalid_expense",
        translation_placeholders: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.translation_key = translation_key
        self.translation_placeholders = translation_placeholders


class InvalidLedger(ValueError):
    """Tricount returned inconsistent financial data."""


@dataclass(frozen=True)
class ExpenseRequest:
    """Validated inputs for creating one expense in a Tricount."""

    description: str
    amount: Decimal
    payer: str
    beneficiaries: tuple[str, ...] | None
    date: datetime
    category: str | None = None
    currency: str | None = None


class ExpenseResult(TypedDict):
    transaction_id: int
    currency: str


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
    members = {member.uuid: member for member in group.members}
    if not all(members) or len(members) != len(group.members):
        raise InvalidLedger(
            "Tricount returned missing or duplicate participant identifiers"
        )
    balances = dict.fromkeys(members, Decimal(0))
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
        if owner not in members:
            raise InvalidLedger(
                "Transaction owner is missing from the Tricount participants"
            )
        balances[owner] += direction * amount
        allocated = Decimal(0)
        for allocation in transaction.allocations:
            if allocation.membership_uuid not in members:
                raise InvalidLedger(
                    "Allocation refers to an unknown Tricount participant"
                )
            share = balance_amount(allocation.amount, group.currency)
            allocated += share
            balances[allocation.membership_uuid] -= direction * share
        if allocated != amount:
            raise InvalidLedger("Transaction allocations do not match its total")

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
        raise InvalidLedger("Invalid transaction amount or currency")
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
        raise InvalidExpense(
            "Participant is unknown, inactive or ambiguous", "invalid_participant"
        )
    return matches[0]


def currency_quantum(currency: str) -> Decimal:
    """Return the smallest monetary unit of the currency."""
    return Decimal(1).scaleb(-_CURRENCY_DECIMALS.get(currency, 2))


def split_amount(amount: Decimal, currency: str, count: int) -> list[Decimal]:
    """Split exactly in minor units, distributing the remainder in order."""
    quantum = currency_quantum(currency)
    share, remainder = divmod(int(amount / quantum), count)
    return [Decimal(share + (index < remainder)) * quantum for index in range(count)]


def create_foreign_expense(
    client: TricountAPI,
    group: Tricount,
    expense: ExpenseRequest,
    currency: str,
    payer: Member,
    beneficiaries: list[Member],
) -> int:
    """Create a foreign expense with exact allocations in both currencies."""
    amount = expense.amount
    try:
        _LOGGER.debug("Retrieving the Tricount exchange rate for a foreign expense")
        rate = Decimal(str(client.get_exchange_rate(currency, group.currency)))
    except ValueError, InvalidOperation:
        raise InvalidExpense(
            "No exchange rate is available for the selected currency",
            "exchange_rate_unavailable",
        ) from None
    if not rate.is_finite() or rate <= 0:
        raise InvalidExpense(
            "Tricount returned an invalid exchange rate", "invalid_exchange_rate"
        )

    try:
        converted = (amount * rate).quantize(
            currency_quantum(group.currency), rounding=ROUND_HALF_UP
        )
    except ArithmeticError:
        raise InvalidExpense(
            "Tricount returned an unusable exchange rate", "invalid_exchange_rate"
        ) from None
    if converted <= 0:
        raise InvalidExpense(
            "Amount is too small in the Tricount currency", "converted_amount_too_small"
        )

    local_shares = split_amount(amount, currency, len(beneficiaries))
    converted_shares = split_amount(converted, group.currency, len(beneficiaries))

    # tricount-api's foreign-currency creation method rounds each share
    # independently, and its custom split method only supports the group currency.
    # Use the same authenticated transaction endpoint with exact dual-currency shares.
    # TODO: Propose foreign-currency custom splits with minor-unit rounding to
    # tricount-api, then replace this direct request once that support is released.
    payload = {
        "uuid": str(uuid4()),
        "description": expense.description,
        "amount": {"value": format(-converted, "f"), "currency": group.currency},
        "amount_local": {"value": format(-amount, "f"), "currency": currency},
        "exchange_rate": format(rate, "f"),
        "membership_uuid_owner": payer.uuid,
        "allocations": [
            {
                "membership_uuid": member.uuid,
                "amount": {
                    "value": format(-converted_share, "f"),
                    "currency": group.currency,
                },
                "amount_local": {
                    "value": format(-local_share, "f"),
                    "currency": currency,
                },
                "type": "AMOUNT",
            }
            for member, local_share, converted_share in zip(
                beneficiaries, local_shares, converted_shares, strict=True
            )
        ],
        "type_transaction": TransactionType.NORMAL.value,
        "status": TransactionStatus.ACTIVE.value,
        "date": expense.date.strftime("%Y-%m-%d %H:%M:%S.%f"),
    }
    standard_category, custom_category = parse_category(expense.category)
    if custom_category:
        payload["category"] = Category.OTHER.value
        payload["category_custom"] = custom_category
    elif standard_category:
        payload["category"] = standard_category.value

    response = client.session.post(
        f"{BASE_URL}/v1/user/{client.user_id}/registry/{group.id}/registry-entry",
        json=payload,
    )
    response.raise_for_status()
    try:
        transaction_id = int(response.json()["Response"][0]["Id"]["id"])
    except KeyError, IndexError, TypeError, ValueError:
        raise RuntimeError("Tricount did not return a transaction ID") from None
    if transaction_id <= 0:
        raise RuntimeError("Tricount returned an invalid transaction ID")
    return transaction_id


def parse_category(category: str | None) -> tuple[Category | None, str | None]:
    """Separate standard Tricount identifiers from custom category labels."""
    if category is None:
        return None, None
    try:
        return Category(category.upper()), None
    except ValueError:
        return None, category


def add_expense(
    credentials: Credentials, token: str, expense: ExpenseRequest
) -> ExpenseResult:
    """Join the configured group, resolve current members, and create one expense."""
    amount = expense.amount
    standard_category, custom_category = parse_category(expense.category)

    with authenticated_client(credentials) as client:
        _LOGGER.debug("Joining shared Tricount group to create an expense")
        group = client.join_tricount(token)
        if group.is_archived:
            raise InvalidExpense("The Tricount is archived", "archived_group")
        members = active_members(group)
        paid_by = resolve_member(members, expense.payer)
        split = (
            members
            if expense.beneficiaries is None
            else [
                resolve_member(members, identifier)
                for identifier in expense.beneficiaries
            ]
        )
        if not split or len({member.uuid for member in split}) != len(split):
            raise InvalidExpense(
                "Select at least one beneficiary without duplicates",
                "invalid_beneficiaries",
            )

        expense_currency = (
            expense.currency.upper() if expense.currency is not None else group.currency
        )
        if not amount.is_finite() or amount <= 0:
            raise InvalidExpense("Expense amount must be positive", "invalid_amount")
        if amount != amount.quantize(currency_quantum(expense_currency)):
            raise InvalidExpense(
                f"Amount has too many decimal places for {expense_currency}",
                "invalid_amount_precision",
                {"currency": expense_currency},
            )
        _LOGGER.debug(
            "Submitting Tricount expense (beneficiaries: %d, categorized: %s, custom category: %s)",
            len(split),
            expense.category is not None,
            custom_category is not None,
        )
        if expense_currency == group.currency:
            shares = split_amount(amount, expense_currency, len(split))
            transaction_id = client.create_transaction_custom_split(
                tricount=group,
                description=expense.description,
                amount=float(amount),
                payer=paid_by,
                allocations=[
                    (member, float(share))
                    for member, share in zip(split, shares, strict=True)
                ],
                date=expense.date,
                category=standard_category,
                category_custom=custom_category,
            )
        else:
            transaction_id = create_foreign_expense(
                client,
                group,
                expense,
                expense_currency,
                paid_by,
                split,
            )
        _LOGGER.debug("Tricount API confirmed expense creation")
        return {"transaction_id": transaction_id, "currency": group.currency}
