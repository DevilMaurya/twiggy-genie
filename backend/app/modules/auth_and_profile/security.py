from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import OrderedDict, deque
from typing import Protocol

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from datetime import datetime
from app.modules.auth_and_profile.schemas import AuthUserContext


class IPasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...
    def verify(self, password_hash: str, password: str) -> bool: ...


class ITokenGenerator(Protocol):
    def generate(self, prefix: str) -> str: ...
    def hash_token(self, raw_token: str) -> str: ...


class Argon2PasswordHasher:
    """Argon2id password hasher per Module 01 spec."""

    def __init__(self) -> None:
        self._hasher = PasswordHasher()

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False


class CSPRNGTokenGenerator:
    """256-bit CSPRNG opaque token generator with SHA-256 hashing at rest."""

    def generate(self, prefix: str) -> str:
        return f"{prefix}{secrets.token_urlsafe(32)}"

    def hash_token(self, raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class TokenLRUCache:
    """Thread-safe bounded LRU cache with TTL and synchronous userId eviction."""

    def __init__(self, ttl_seconds: int = 30, max_size: int = 2000) -> None:
        self._ttl_seconds = ttl_seconds
        self._max_size = max_size
        self._lock = threading.Lock()
        # token_hash -> (cache_expires_monotonic, token_expires_utc, AuthUserContext)
        self._entries: OrderedDict[str, tuple[float, datetime | None, AuthUserContext]] = (
            OrderedDict()
        )

    def get(self, token_hash: str, now_utc: datetime | None = None) -> AuthUserContext | None:
        now = time.monotonic()
        with self._lock:
            item = self._entries.get(token_hash)
            if item is None:
                return None
            cache_expires_at, token_expires_utc, ctx = item
            if now >= cache_expires_at or (
                now_utc is not None
                and token_expires_utc is not None
                and now_utc >= token_expires_utc
            ):
                del self._entries[token_hash]
                return None
            self._entries.move_to_end(token_hash)
            return ctx

    def set(
        self,
        token_hash: str,
        ctx: AuthUserContext,
        token_expires_utc: datetime | None = None,
    ) -> None:
        cache_expires_at = time.monotonic() + self._ttl_seconds
        with self._lock:
            self._entries[token_hash] = (cache_expires_at, token_expires_utc, ctx)
            self._entries.move_to_end(token_hash)
            while len(self._entries) > self._max_size:
                self._entries.popitem(last=False)

    def invalidate_token(self, token_hash: str) -> None:
        with self._lock:
            self._entries.pop(token_hash, None)

    def invalidate_user(self, user_id: str) -> None:
        with self._lock:
            keys_to_delete = [
                k for k, (_, _, ctx) in self._entries.items() if ctx.user_id == user_id
            ]
            for key in keys_to_delete:
                del self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class SlidingWindowRateLimiter:
    """Simple per-IP sliding-window limiter for /login and /signup."""

    def __init__(self, max_requests: int = 20, window_seconds: int = 60) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                retry_after = max(1, int(self._window_seconds - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0
