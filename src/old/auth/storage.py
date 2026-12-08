

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from threading import Lock

from src.web.auth.exceptions import TokenError, TokenNotFoundError
from src.web.auth.tokens import RefreshToken, SubjectType, hash_token


class TokenStorage(ABC):
    @abstractmethod
    def put(self, refresh_token: RefreshToken) -> None:
        raise NotImplementedError

    @abstractmethod
    def get(self, token_id: str) -> RefreshToken:
        raise NotImplementedError

    @abstractmethod
    def delete(self, token_id: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def replace(self, token_id: str, successor: RefreshToken) -> None:
        """Atomically replace a valid refresh token with its successor."""
        raise NotImplementedError

    @abstractmethod
    def cleanup_expired_tokens(self) -> int:
        """
        Remove expired/used/revoked tokens.

        Returns:
            Number of removed tokens.
        """
        raise NotImplementedError

    @abstractmethod
    def get_user_tokens(self, username: str) -> list[RefreshToken]:
        raise NotImplementedError

    @abstractmethod
    def revoke_user_tokens(
        self, username: str, *, subject_id: int | None = None,
        subject_type: SubjectType | None = None,
    ) -> int:
        raise NotImplementedError

    @abstractmethod
    def count(self) -> int:
        raise NotImplementedError

    @abstractmethod
    def clear(self) -> None:
        raise NotImplementedError


class TokenStorageMemory1(TokenStorage):
    """
    In-memory refresh token storage.

    Good for:
        - development
        - tests
        - local experiments

    Not good for production:
        - data is lost after process restart
        - not shared between multiple workers/processes
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._refresh_tokens: dict[str, RefreshToken] = {}

    def put(self, refresh_token: RefreshToken) -> None:
        """
        Store refresh token by hash, not by raw token_id.
        """
        with self._lock:
            if refresh_token.token_hash in self._refresh_tokens:
                raise RuntimeError("Generated duplicate refresh token")
            self._refresh_tokens[refresh_token.token_hash] = refresh_token.model_copy(deep=True)

    def get(self, token_id: str) -> RefreshToken:
        """
        Get refresh token by raw token_id.

        The raw token is hashed before lookup.
        """
        token_hash = hash_token(token_id)

        with self._lock:
            token = self._refresh_tokens.get(token_hash)

            if token is None:
                raise TokenNotFoundError()

            return token.model_copy(deep=True)

    def delete(self, token_id: str) -> None:
        """
        Delete refresh token by raw token_id.
        """
        token_hash = hash_token(token_id)

        with self._lock:
            if token_hash not in self._refresh_tokens:
                raise TokenNotFoundError()

            del self._refresh_tokens[token_hash]

    def replace(self, token_id: str, successor: RefreshToken) -> None:
        old_hash = hash_token(token_id)
        with self._lock:
            old = self._refresh_tokens.get(old_hash)
            if old is None:
                raise TokenNotFoundError()
            if not old.is_valid():
                raise TokenError("Invalid refresh token")
            if successor.token_hash in self._refresh_tokens:
                raise RuntimeError("Generated duplicate refresh token")
            self._refresh_tokens[successor.token_hash] = successor.model_copy(deep=True)
            del self._refresh_tokens[old_hash]

    def cleanup_expired_tokens(self) -> int:
        """
        Remove expired, used, or revoked refresh tokens.
        """
        now = datetime.now(timezone.utc)

        with self._lock:
            removable_token_hashes = [
                token_hash
                for token_hash, token in self._refresh_tokens.items()
                if token.expires_at <= now
                or token.used
                or token.revoked
            ]

            for token_hash in removable_token_hashes:
                del self._refresh_tokens[token_hash]

            return len(removable_token_hashes)

    def get_user_tokens(self, username: str) -> list[RefreshToken]:
        """
        Get all refresh tokens for username.
        """
        with self._lock:
            return [
                token.model_copy(deep=True)
                for token in self._refresh_tokens.values()
                if token.username == username
            ]

    def revoke_user_tokens(
        self, username: str, *, subject_id: int | None = None,
        subject_type: SubjectType | None = None,
    ) -> int:
        """
        Revoke all refresh tokens for username.

        Useful for:
            - logout from all devices
            - password change
            - account disable
        """
        count = 0

        with self._lock:
            for token in self._refresh_tokens.values():
                if (
                    token.username == username
                    and (subject_id is None or token.subject_id == subject_id)
                    and (subject_type is None or token.subject_type == subject_type)
                ):
                    token.revoke()
                    count += 1

        return count

    def count(self) -> int:
        with self._lock:
            return len(self._refresh_tokens)

    def clear(self) -> None:
        """
        Clear all tokens.

        Mainly useful for tests.
        """
        with self._lock:
            self._refresh_tokens.clear()