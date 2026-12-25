from typing import Annotated

import structlog
from fastapi import APIRouter, Body, Depends, Header, Request, Response, status

from fastapi_base.core.rate_limit import rate_limit_by_ip
from fastapi_base.modules.auth.cookies import (
    clear_refresh_cookie,
    deliver_tokens,
    read_refresh_token,
)
from fastapi_base.modules.auth.dependencies import (
    ContextDep,
    LoginServiceDep,
    PasswordServiceDep,
    RegistrationServiceDep,
)
from fastapi_base.modules.auth.schemas import (
    ActionTokenDTO,
    ChangePasswordDTO,
    GoogleLoginDTO,
    LoginDTO,
    MessageDTO,
    RefreshDTO,
    RegisterDTO,
    ResetPasswordDTO,
    TokenResponseDTO,
)
from fastapi_base.shared.security import CurrentPrincipal

logger = structlog.get_logger(__name__)


router = APIRouter(prefix="/auth", tags=["auth"])

OptionalRefresh = Annotated[RefreshDTO | None, Body()]

CsrfHeader = Annotated[
    str | None,
    Header(
        alias="X-Requested-With",
        description="CSRF header for web clients, value 'fetch'",
    ),
]


# Authentication endpoints
@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_by_ip("register", limit=20, window_s=3600))],
)
async def register(
    dataDTO: RegisterDTO, service: RegistrationServiceDep, request_context: ContextDep
) -> MessageDTO:
    logger.info("Register endpoint called")
    await service.register_user(dataDTO=dataDTO)
    return MessageDTO(message="User registered successfully")


@router.post("/verify-email", status_code=status.HTTP_204_NO_CONTENT)
async def verify_email(
    dataDTO: ActionTokenDTO, service: RegistrationServiceDep
) -> None:
    logger.info("Verify email endpoint called", data=dataDTO)
    await service.verify_email(dataDTO=dataDTO)


@router.post(
    "/verify-email/resend",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(rate_limit_by_ip("resend_verification", limit=20, window_s=3600))
    ],
)
async def resend_verification_email(
    email: str, service: RegistrationServiceDep
) -> MessageDTO:
    logger.info("Resend verification email endpoint called", email=email)
    await service.resend_verification_email(email=email)
    return MessageDTO(message="Verification email resent successfully")


@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit_by_ip("login", limit=10, window_s=60))],
)
async def login(
    dataDTO: LoginDTO,
    response: Response,
    service: LoginServiceDep,
    request_context: ContextDep,
) -> TokenResponseDTO:
    logger.info("Login endpoint called")
    return deliver_tokens(
        pair=await service.login(dataDTO, request_context), response=response
    )


@router.post(
    "/google-login",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit_by_ip("google-login", limit=10, window_s=60))],
)
async def google_login(
    dataDTO: GoogleLoginDTO,
    response: Response,
    service: LoginServiceDep,
    request_context: ContextDep,
) -> TokenResponseDTO:
    logger.info("Google login endpoint called")
    return deliver_tokens(
        pair=await service.login_with_google(dataDTO, request_context),
        response=response,
    )


@router.post("/refresh", status_code=status.HTTP_200_OK)
async def refresh(
    request: Request,
    response: Response,
    service: LoginServiceDep,
    request_context: ContextDep,
    x_requested_with: CsrfHeader = None,
    body: OptionalRefresh = None,
) -> TokenResponseDTO:
    logger.info("Refresh endpoint called")
    pair = await service.refresh_token(
        read_refresh_token(request, body, x_requested_with), request_context
    )
    return deliver_tokens(pair=pair, response=response)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    service: LoginServiceDep,
    x_requested_with: CsrfHeader = None,
    body: OptionalRefresh = None,
) -> None:
    logger.info("Logout endpoint called")
    await service.logout(read_refresh_token(request, body, x_requested_with))
    clear_refresh_cookie(response)


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(
    response: Response,
    principal: CurrentPrincipal,
    service: LoginServiceDep,
) -> None:
    logger.info("Logout all endpoint called")
    await service.logout_all(principal)
    clear_refresh_cookie(response)


# Password management endpoints
@router.post(
    "/password/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[
        Depends(rate_limit_by_ip("forgot-password", limit=20, window_s=3600))
    ],
)
async def forgot_password(email: str, service: PasswordServiceDep) -> MessageDTO:
    logger.info("Forgot password endpoint called", email=email)
    await service.forgot_password(email=email)
    return MessageDTO(message="Password reset email sent successfully")


@router.post("/password/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    dataDTO: ResetPasswordDTO, response: Response, service: PasswordServiceDep
) -> None:
    logger.info("Reset password endpoint called")
    await service.reset_password(dataDTO)
    clear_refresh_cookie(response)


@router.post("/password/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    dataDTO: ChangePasswordDTO,
    principal: CurrentPrincipal,
    service: PasswordServiceDep,
    response: Response,
) -> None:
    logger.info("Change password endpoint called")
    await service.change_password(dataDTO, principal)
    clear_refresh_cookie(response)
