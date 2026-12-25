from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from fastapi_base.core.exceptions import BusinessLogicError, ErrorCode

ERROR_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_CREDENTIALS: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.COLUMN_NOT_FOUND: status.HTTP_400_BAD_REQUEST,
    ErrorCode.DB_ERROR: status.HTTP_409_CONFLICT,
    ErrorCode.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.PASSWORD_POLICY_VIOLATION: status.HTTP_400_BAD_REQUEST,
    ErrorCode.UNAUTHORIZED: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.EMAIL_NOT_VERIFIED: status.HTTP_403_FORBIDDEN,
    ErrorCode.INVALID_TOKEN: status.HTTP_401_UNAUTHORIZED,
    ErrorCode.WEAK_PASSWORD: status.HTTP_422_UNPROCESSABLE_ENTITY,
    ErrorCode.PASSWORD_NOT_MATCH: status.HTTP_400_BAD_REQUEST,
    ErrorCode.USER_LOCKED: status.HTTP_423_LOCKED,
    ErrorCode.FORBIDDEN: status.HTTP_403_FORBIDDEN,
    ErrorCode.RATE_LIMITED: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.VALIDATION_ERROR: status.HTTP_422_UNPROCESSABLE_ENTITY,
    ErrorCode.EMAIL_ALREADY_EXISTS: status.HTTP_409_CONFLICT,
    ErrorCode.USERNAME_ALREADY_EXISTS: status.HTTP_409_CONFLICT,
    ErrorCode.EMAIL_ALREADY_VERIFIED: status.HTTP_409_CONFLICT,
    ErrorCode.INVALID_CURRENT_PASSWORD: status.HTTP_400_BAD_REQUEST,
}


def _body(
    request: Request, status_code: int, message: str, code: str
) -> dict[str, object]:
    return {
        "status": status_code,
        "message": message,
        "error_code": code,
        "method": request.method,
        "url": str(request.url.path),
    }


def register_exception_handlers(app: FastAPI) -> None:
    """Register custom exceptions handlers for the FastAPI Application."""

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errros = [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]}
            for e in exc.errors()
        ]
        content = _body(
            request=request,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            message="Validation error",
            code=str(ErrorCode.VALIDATION_ERROR),
        )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={**content, "errors": errros},
        )

    @app.exception_handler(BusinessLogicError)
    async def business_exception_handler(
        request: Request, exc: BusinessLogicError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=ERROR_STATUS.get(exc.error_code, status.HTTP_400_BAD_REQUEST),
            content=_body(
                request=request,
                status_code=ERROR_STATUS.get(
                    exc.error_code, status.HTTP_400_BAD_REQUEST
                ),
                message=exc.message,
                code=str(exc.error_code),
            ),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=_body(
                request=request,
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                message="Internal server error",
                code="INTERNAL_SERVER_ERROR",
            ),
        )
