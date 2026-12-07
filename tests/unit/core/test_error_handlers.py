"""core/error_handlers.py: the status map and the three handlers.

Catálogo: U-15 a U-18.

The handlers are taken from `app.exception_handlers` and called directly with
a Request built by hand: no server, no routing, no database.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from fastapi_base.core.error_handlers import ERROR_STATUS, register_exception_handlers
from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode
from tests.support.asgi import build_request

BODY_KEYS = {"status", "message", "error_code", "method", "url"}
PATH = "/api/v1/todo/7"
SECRET = "s3cret-connection-string"


@pytest.fixture(scope="module")
def handlers() -> dict[Any, Any]:
    app = FastAPI()
    register_exception_handlers(app)
    return dict(app.exception_handlers)


def _body(response: JSONResponse) -> dict[str, Any]:
    decoded: dict[str, Any] = json.loads(bytes(response.body))
    return decoded


# --------------------------------------------------------------------------- #
# U-15
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("code", list(ErrorCode), ids=lambda code: code.value)
def test_every_error_code_has_a_status(code: ErrorCode) -> None:
    """U-15: an unmapped code would silently answer 400."""
    assert code in ERROR_STATUS


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (ErrorCode.INVALID_CREDENTIALS, 401),
        (ErrorCode.UNAUTHORIZED, 401),
        (ErrorCode.INVALID_TOKEN, 401),
        (ErrorCode.FORBIDDEN, 403),
        (ErrorCode.EMAIL_NOT_VERIFIED, 403),
        (ErrorCode.NOT_FOUND, 404),
        (ErrorCode.DB_ERROR, 409),
        (ErrorCode.USER_LOCKED, 423),
        (ErrorCode.RATE_LIMITED, 429),
        (ErrorCode.COLUMN_NOT_FOUND, 400),
        (ErrorCode.PASSWORD_NOT_MATCH, 400),
        (ErrorCode.PASSWORD_POLICY_VIOLATION, 400),
        (ErrorCode.WEAK_PASSWORD, 422),
        (ErrorCode.VALIDATION_ERROR, 422),
    ],
    ids=lambda value: value.value if isinstance(value, ErrorCode) else str(value),
)
def test_each_error_code_maps_to_its_status(code: ErrorCode, status: int) -> None:
    """U-15."""
    assert ERROR_STATUS[code] == status


# --------------------------------------------------------------------------- #
# U-16
# --------------------------------------------------------------------------- #
async def test_a_business_error_is_rendered_in_the_shared_shape(
    handlers: dict[Any, Any],
) -> None:
    """U-16."""
    request = build_request(method="GET", path=PATH)
    error = BusinessLogicError(message="Todo not found", error_code=ErrorCode.NOT_FOUND)

    response = await handlers[BusinessLogicError](request, error)

    body = _body(response)
    assert response.status_code == 404
    assert set(body) == BODY_KEYS
    assert body["status"] == 404
    assert body["message"] == "Todo not found"
    assert body["error_code"] == ErrorCode.NOT_FOUND.value
    assert body["method"] == "GET"
    assert body["url"] == PATH


async def test_an_unmapped_error_code_falls_back_to_400(
    handlers: dict[Any, Any],
) -> None:
    """U-16: documents the fallback U-15 exists to keep unreachable."""

    class UnmappedCode(str):
        pass

    error = BusinessLogicError(message="odd", error_code=ErrorCode.NOT_FOUND)
    error.error_code = UnmappedCode("SOMETHING_NEW")  # type: ignore[assignment]

    response = await handlers[BusinessLogicError](build_request(), error)

    assert response.status_code == 400


# --------------------------------------------------------------------------- #
# U-17
# --------------------------------------------------------------------------- #
async def test_a_validation_error_keeps_the_shape_and_adds_the_details(
    handlers: dict[Any, Any],
) -> None:
    """U-17."""
    request = build_request(method="POST", path="/api/v1/auth/register")
    error = RequestValidationError(
        [
            {"loc": ("body", "email"), "msg": "field required", "type": "missing"},
            {"loc": ("body", "password"), "msg": "too short", "type": "string_short"},
        ]
    )

    response = await handlers[RequestValidationError](request, error)

    body = _body(response)
    assert response.status_code == 422
    assert set(body) == BODY_KEYS | {"errors"}
    assert body["error_code"] == ErrorCode.VALIDATION_ERROR.value
    assert body["message"] == "Validation error"
    assert body["errors"] == [
        {"loc": ["body", "email"], "msg": "field required", "type": "missing"},
        {"loc": ["body", "password"], "msg": "too short", "type": "string_short"},
    ]


# --------------------------------------------------------------------------- #
# U-18
# --------------------------------------------------------------------------- #
async def test_an_unhandled_error_is_rendered_without_leaking_its_message(
    handlers: dict[Any, Any],
) -> None:
    """U-18."""
    request = build_request(method="POST", path=PATH)

    response = await handlers[Exception](request, RuntimeError(SECRET))

    body = _body(response)
    assert response.status_code == 500
    assert set(body) == BODY_KEYS
    assert body["error_code"] == "INTERNAL_SERVER_ERROR"
    assert body["message"] == "Internal server error"
    assert SECRET not in json.dumps(body)
