
from datetime import timezone
from typing import Any

from src.web.auth.exceptions import (
    TokenError,
    TokenExpiredError,
    TokenNotFoundError,
    UserNotValidError,
)
from src.web.auth.models import (
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
)
from src.web.auth.services.auth_service import AuthServiceAbstract
from src.old.auth.storage import TokenStorage
from src.web.auth.tokens import AccessToken, TokenPair, SubjectType
from src.web.config import Settings


class TokenService:
    """
    Service responsible for token issuing, verification,
    refresh and revocation.

    Model:
        - AccessToken is JWT.
        - RefreshToken is opaque token.
        - AccessToken.sub contains subject_id as string.
        - AccessToken.subject_type contains "admin" or "user".
    """

    def __init__(
        self,
        *,
        token_storage: TokenStorage,
        settings: Settings,
    ):
        self.token_storage = token_storage
        self.settings = settings

    def create_token_pair(
        self,
        *,
        username: str,
        subject_id: int,
        subject_type: SubjectType,
        scope: list[str] | None = None,
    ) -> dict[str, Any]:
        """
        Create new access + refresh token pair.
        """
        token_pair = TokenPair.create(
            settings=self.settings,
            subject_id=subject_id,
            subject_type=subject_type,
            username=username,
            scope=scope or [],
        )

        response = token_pair.encode(settings=self.settings)
        self.token_storage.cleanup_expired_tokens()
        self.token_storage.put(token_pair.refresh_token)
        return response

    def renew_tokens(
        self,
        old_refresh_token_id: str,
    ) -> dict[str, Any]:
        """
        Create a new token pair using an existing refresh token.

        Refresh-token rotation:
            - validate old refresh token;
            - build and encode a new token pair;
            - atomically replace the old refresh token.
        """
        old_refresh_token = self.token_storage.get(
            old_refresh_token_id
        )

        if not old_refresh_token.is_valid():
            raise TokenError("Invalid refresh token")

        token_pair = TokenPair.create(
            settings=self.settings,
            username=old_refresh_token.username,
            subject_id=old_refresh_token.subject_id,
            subject_type=old_refresh_token.subject_type,
            client_id=old_refresh_token.client_id,
            scope=old_refresh_token.scope,
        )
        # Rotation changes the credential, not the session's original dates.
        # Legacy naive metadata is interpreted as UTC, as in is_valid().
        absolute_end = old_refresh_token.expires_at
        if absolute_end.tzinfo is None:
            absolute_end = absolute_end.replace(tzinfo=timezone.utc)
        initial_start = old_refresh_token.created_at
        if initial_start.tzinfo is None:
            initial_start = initial_start.replace(tzinfo=timezone.utc)
        token_pair.refresh_token.created_at = initial_start
        token_pair.refresh_token.expires_at = absolute_end
        token_pair.access_token.exp = min(token_pair.access_token.exp, absolute_end)
        response = token_pair.encode(settings=self.settings)
        self.token_storage.replace(old_refresh_token_id, token_pair.refresh_token)
        return response

    @staticmethod
    def verify_access_token(
        token: str,
        *,
        settings: Settings,
    ) -> AccessToken:
        """
        Verify JWT access token and return decoded AccessToken.
        """
        try:
            access_token = AccessToken.decode(
                token,
                settings=settings,
            )

            if not access_token.is_valid():
                raise TokenExpiredError()

            return access_token

        except TokenError:
            raise

        except Exception as exc:
            raise TokenError(
                "Failed to verify access token"
            ) from exc

    def verify_refresh_token(
        self,
        refresh_token_id: str,
    ) -> bool:
        """
        Verify refresh token existence and validity.
        """
        try:
            refresh_token = self.token_storage.get(
                refresh_token_id
            )

            return refresh_token.is_valid()

        except TokenNotFoundError:
            return False

    def revoke_token(
        self,
        refresh_token_id: str,
    ) -> None:
        """
        Revoke one refresh token.
        """
        self.token_storage.delete(refresh_token_id)

    def revoke_user_tokens(
        self,
        username: str,
    ) -> None:
        """
        Revoke all refresh tokens belonging to one username.
        """
        self.token_storage.revoke_user_tokens(username)


class AuthManager:
    """
    High-level authentication manager.

    Admin and User authentication are intentionally separate.
    """

    def __init__(
        self,
        *,
        auth_service: AuthServiceAbstract,
        token_storage: TokenStorage,
        subject_type: SubjectType,
        settings: Settings,
    ):
        self.auth_service = auth_service
        self.token_storage = token_storage
        self.subject_type = subject_type

        self.token_service = TokenService(
            token_storage=token_storage,
            settings=settings,
        )

    def login(
        self,
        *,
        login_request: LoginRequest,
    ) -> dict[str, Any]:
        """
        Complete login flow.

        Issue only scopes allowed for the authenticated subject.
        """
        user_auth = self.auth_service.authenticate_user(
            login_request=login_request
        )

        issued_scope = self.resolve_scope(
            allowed_scope=user_auth.scope,
            requested_scope=login_request.scope,
        )

        return self.token_service.create_token_pair(
            username=user_auth.username,
            subject_id=user_auth.id,
            subject_type=self.subject_type,
            scope=issued_scope,
        )

    def refresh(
        self,
        *,
        refresh_request: RefreshRequest,
    ) -> dict[str, Any]:
        """
        Complete refresh flow.

        Checks:
            - refresh token exists;
            - refresh token is valid;
            - token belongs to this authentication realm;
            - user/admin still exists.
        """
        refresh_token = self.token_storage.get(
            refresh_request.refresh_token
        )

        if refresh_token.subject_type != self.subject_type:
            raise TokenError(
                "Refresh token subject type mismatch"
            )

        if not refresh_token.is_valid():
            raise TokenError("Invalid refresh token")

        login_request = LoginRequest(
            username=refresh_token.username
        )

        if not self.auth_service.validate_user_exists(
            login_request=login_request,
            expected_subject_id=refresh_token.subject_id,
        ):
            raise UserNotValidError(
                username=refresh_token.username
            )

        return self.token_service.renew_tokens(
            refresh_request.refresh_token
        )

    def logout(
        self,
        *,
        logout_request: LogoutRequest,
        access_token: str | None = None,
    ) -> None:
        """
        Logout by revoking refresh tokens.
        """
        if logout_request.refresh_token:
            refresh_token = self.token_storage.get(logout_request.refresh_token)
            if refresh_token.subject_type != self.subject_type:
                raise TokenError("Refresh token subject type mismatch")
            self.token_service.revoke_token(logout_request.refresh_token)
            return

        if logout_request.username:
            if access_token is None:
                raise TokenError("Access token is required")
            principal = self.token_service.verify_access_token(
                access_token, settings=self.token_service.settings,
            )
            subject_id = (
                principal.get_admin_id() if self.subject_type == "admin"
                else principal.get_user_id()
            )
            self.token_storage.revoke_user_tokens(
                logout_request.username,
                subject_id=subject_id,
                subject_type=self.subject_type,
            )
            return

        raise TokenError(
            "refresh_token or username is required"
        )

    @staticmethod
    def resolve_scope(
        *,
        allowed_scope: list[str],
        requested_scope: list[str] | None,
    ) -> list[str]:
        """
        Resolve requested scopes safely.

        If requested_scope is empty:
            issue all allowed scopes.

        If requested_scope is provided:
            all requested scopes must be allowed.
        """
        if not requested_scope:
            return list(allowed_scope)

        allowed = set(allowed_scope)
        requested = set(requested_scope)

        forbidden = requested - allowed

        if forbidden:
            raise TokenError(
                f"Requested forbidden scopes: {sorted(forbidden)}"
            )

        return list(dict.fromkeys(requested_scope))
