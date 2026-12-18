"""Input DTOs: what the schema layer rejects before a service ever runs.
Catálogo: U-32 a U-35.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from fastapi_base.modules.auth.schemas import (
    ActionTokenDTO,
    ChangePasswordDTO,
    GoogleLoginDTO,
    LoginDTO,
    RefreshDTO,
    RegisterDTO,
    ResetPasswordDTO,
)
from fastapi_base.modules.todo.schemas import TodoReadDTO, TodoState
from fastapi_base.shared.schemas import BaseFilterDTO, PageDTO

PASSWORD = "Str0ng-Passw0rd!"
TOKEN = "t" * 32
ID_TOKEN = "g" * 200
PAGE_NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)

VALID_PAYLOADS: dict[type[BaseModel], dict[str, Any]] = {
    RegisterDTO: {
        "username": "beatriz",
        "email": "beatriz@example.org",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
    },
    LoginDTO: {"email": "beatriz@example.org", "password": PASSWORD},
    ActionTokenDTO: {"token": TOKEN},
    RefreshDTO: {"refresh_token": TOKEN},
    ResetPasswordDTO: {
        "token": TOKEN,
        "new_password": PASSWORD,
        "confirm_password": PASSWORD,
    },
    ChangePasswordDTO: {
        "old_password": PASSWORD,
        "new_password": PASSWORD,
        "confirm_password": PASSWORD,
    },
    GoogleLoginDTO: {"id_token": ID_TOKEN},
}

ALL_INPUT_DTOS = list(VALID_PAYLOADS)


@pytest.mark.parametrize("dto", ALL_INPUT_DTOS, ids=lambda dto: dto.__name__)
def test_every_input_dto_accepts_its_valid_payload(dto: type[BaseModel]) -> None:
    assert dto(**VALID_PAYLOADS[dto])


@pytest.mark.parametrize("dto", ALL_INPUT_DTOS, ids=lambda dto: dto.__name__)
def test_every_input_dto_forbids_unknown_fields(dto: type[BaseModel]) -> None:
    """extra="forbid" stops a client from smuggling in a field such as is_admin."""
    payload = {**VALID_PAYLOADS[dto], "is_admin": True}

    with pytest.raises(ValidationError) as error:
        dto(**payload)

    assert "extra_forbidden" in str(error.value)


def test_the_filter_dto_also_forbids_unknown_query_parameters() -> None:
    with pytest.raises(ValidationError):
        BaseFilterDTO(limit=10, offset=0, sort="-created_at", role="admin")  # type: ignore[call-arg]


# --------------------------------------------------------------------------- #
# Lengths
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("dto", "field"),
    [
        (RegisterDTO, "password"),
        (RegisterDTO, "confirm_password"),
        (ResetPasswordDTO, "new_password"),
        (ResetPasswordDTO, "confirm_password"),
        (ChangePasswordDTO, "old_password"),
        (ChangePasswordDTO, "new_password"),
        (ChangePasswordDTO, "confirm_password"),
    ],
    ids=lambda value: value if isinstance(value, str) else value.__name__,
)
def test_a_password_under_eight_characters_is_rejected(
    dto: type[BaseModel], field: str
) -> None:
    payload = {**VALID_PAYLOADS[dto], field: "Sh0rt!"}

    with pytest.raises(ValidationError) as error:
        dto(**payload)

    assert field in str(error.value)


@pytest.mark.parametrize(
    ("dto", "field", "value"),
    [
        (RegisterDTO, "username", "u" * 51),
        (RegisterDTO, "password", "p" * 256),
        (ActionTokenDTO, "token", "t" * 19),
        (ActionTokenDTO, "token", "t" * 256),
        (RefreshDTO, "refresh_token", "r" * 19),
        (ResetPasswordDTO, "token", "t" * 19),
        (GoogleLoginDTO, "id_token", "g" * 99),
        (GoogleLoginDTO, "id_token", "g" * 4097),
    ],
    ids=lambda value: (
        value if isinstance(value, str) else getattr(value, "__name__", "")
    ),
)
def test_a_field_outside_its_length_bounds_is_rejected(
    dto: type[BaseModel], field: str, value: str
) -> None:
    payload = {**VALID_PAYLOADS[dto], field: value}

    with pytest.raises(ValidationError) as error:
        dto(**payload)

    assert field in str(error.value)


# --------------------------------------------------------------------------- #
# Field semantics
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("email", ["not-an-email", "missing@tld", "@example.org", ""])
def test_register_rejects_a_malformed_email(email: str) -> None:
    with pytest.raises(ValidationError):
        RegisterDTO(**{**VALID_PAYLOADS[RegisterDTO], "email": email})


def test_string_fields_are_stripped() -> None:
    dto = RegisterDTO(**{**VALID_PAYLOADS[RegisterDTO], "username": "  beatriz  "})

    assert dto.username == "beatriz"


@pytest.mark.parametrize("client_type", ["web", "mobile"])
def test_login_accepts_both_client_types(client_type: str) -> None:
    dto = LoginDTO(**{**VALID_PAYLOADS[LoginDTO], "client_type": client_type})

    assert dto.client_type == client_type


def test_login_defaults_to_the_web_client() -> None:
    assert LoginDTO(**VALID_PAYLOADS[LoginDTO]).client_type == "web"


@pytest.mark.parametrize("client_type", ["desktop", "WEB", ""])
def test_login_rejects_an_unknown_client_type(client_type: str) -> None:
    with pytest.raises(ValidationError):
        LoginDTO(**{**VALID_PAYLOADS[LoginDTO], "client_type": client_type})


def test_passwords_are_kept_out_of_the_repr() -> None:
    dto = RegisterDTO(**VALID_PAYLOADS[RegisterDTO])

    assert PASSWORD not in repr(dto)


@pytest.mark.parametrize(
    ("dto", "field"),
    [
        (RegisterDTO, "confirm_password"),
        (ResetPasswordDTO, "confirm_password"),
        (ChangePasswordDTO, "confirm_password"),
    ],
    ids=lambda value: value if isinstance(value, str) else value.__name__,
)
def test_a_mismatched_confirmation_passes_the_schema(
    dto: type[BaseModel], field: str
) -> None:
    """The schema only checks shape.

    Comparing the two values is the service's job, and the 400
    PASSWORD_NOT_MATCH it answers with is covered by the integration tests. If
    a validator is ever added here, this test should be replaced by one
    asserting the rejection.
    """
    payload = {**VALID_PAYLOADS[dto], field: "A-Different-Passw0rd!"}

    assert dto(**payload)


# --------------------------------------------------------------------------- #
# U-35: PageDTO
# --------------------------------------------------------------------------- #
def test_a_page_serialises_its_items_and_its_counters() -> None:
    """U-35."""
    items = [
        TodoReadDTO(
            id=1,
            title="first",
            state=TodoState.PENDING,
            owner_id=7,
            created_at=PAGE_NOW,
            updated_at=PAGE_NOW,
            created_user="7",
            updated_user=None,
            deleted=False,
        ),
        TodoReadDTO(
            id=2,
            title="second",
            state=TodoState.COMPLETED,
            owner_id=7,
            created_at=PAGE_NOW,
            updated_at=PAGE_NOW,
            created_user="7",
            updated_user="7",
            deleted=False,
        ),
    ]

    page = PageDTO[TodoReadDTO](items=items, total=7, limit=2, offset=4)
    dumped = page.model_dump()

    assert dumped["total"] == 7
    assert dumped["limit"] == 2
    assert dumped["offset"] == 4
    assert [item["title"] for item in dumped["items"]] == ["first", "second"]


def test_a_page_may_be_empty_while_the_total_is_not() -> None:
    """U-35: asking past the last page is not an error."""
    page = PageDTO[TodoReadDTO](items=[], total=7, limit=10, offset=99)

    assert page.items == []
    assert page.total == 7
