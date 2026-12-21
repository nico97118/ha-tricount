"""Synchronous adapter for the unofficial Tricount API."""

import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlsplit

from requests.adapters import HTTPAdapter

from tricount import (
    Amount,
    Category,
    Credentials,
    Member,
    MemberStatus,
    TransactionStatus,
    TransactionType,
    Tricount,
    TricountAPI,
)


class InvalidExpense(ValueError):
    """The group or expense cannot be used with the supplied parameters."""


@dataclass(frozen=True)
class ParticipantBalance:
    """Current monetary balance for one participant."""

    name: str
    amount: Decimal


@dataclass(frozen=True)
class GroupBalances:
    """A snapshot of balances from a single Tricount."""

    currency: str
    participants: dict[str, ParticipantBalance]
    is_archived: bool = False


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
        client.authenticate()
        yield client


def active_members(group: Tricount) -> list[Member]:
    return [member for member in group.members if member.status == MemberStatus.ACTIVE]


def fetch_group(token: str) -> tuple[Credentials, Tricount]:
    """Discover a group without joining it or writing any expense."""
    credentials = Credentials.generate()
    with authenticated_client(credentials) as client:
        group = client.get_tricount(token)
    if group.is_archived or not active_members(group):
        raise InvalidExpense("The Tricount is archived or has no active participants")
    return credentials, group


def calculate_balances(group: Tricount) -> GroupBalances:
    """Compute each participant's balance using exact, group-currency amounts."""
    balances: defaultdict[str, Decimal] = defaultdict(Decimal)
    for transaction in group.transactions:
        if transaction.status != TransactionStatus.ACTIVE:
            continue

        # A reimbursement credits the person paying it, while income debits
        # the person receiving it. Normal expenses credit the person paying.
        direction = -1 if transaction.transaction_type == TransactionType.INCOME else 1
        owner = transaction.membership_uuid_owner
        if not owner:
            raise ValueError("Transaction has no owner")
        balances[owner] += direction * balance_amount(
            transaction.amount, group.currency
        )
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
    )


def balance_amount(amount: Amount, currency: str) -> Decimal:
    """Read an amount in the group currency without losing precision."""
    value = Decimal(amount.value)
    if not value.is_finite() or amount.currency != currency:
        raise ValueError("Invalid transaction amount or currency")
    return abs(value)


def fetch_balances(credentials: Credentials, token: str) -> GroupBalances:
    """Read the current group balances without writing to Tricount."""
    with authenticated_client(credentials) as client:
        return calculate_balances(client.get_tricount(token))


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
        return {"transaction_id": transaction_id, "currency": group.currency}
