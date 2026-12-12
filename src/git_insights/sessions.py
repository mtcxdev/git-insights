"""Server-side session and OAuth state storage for the portable control plane."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .github_app import Identity, OAuthAttempt, UserTokens, positive_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_attempts (
 state_hash TEXT PRIMARY KEY, browser_hash TEXT NOT NULL,
 ciphertext BLOB NOT NULL, expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
 session_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
 ciphertext BLOB NOT NULL, expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS cli_tokens (
 token_hash TEXT PRIMARY KEY, session_hash TEXT NOT NULL REFERENCES sessions(session_hash) ON DELETE CASCADE,
 ciphertext BLOB NOT NULL, expires_at REAL NOT NULL
);
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class SessionStore:
    def __init__(self, path: str | Path, encryption_key: bytes, *, clock: Callable = time.time):
        from cryptography.fernet import Fernet
        if str(path) == ":memory:":
            raise ValueError("Persistent session storage required.")
        self.path = str(path)
        self.cipher = Fernet(encryption_key)
        self.clock = clock
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _encrypt(self, obj: dict) -> bytes:
        return self.cipher.encrypt(json.dumps(obj, separators=(",", ":")).encode())

    def _decrypt(self, value: bytes) -> dict:
        return json.loads(self.cipher.decrypt(value))

    def save(self, attempt: OAuthAttempt) -> None:
        with self._db() as db:
            db.execute("DELETE FROM oauth_attempts WHERE expires_at<=?", (self.clock(),))
            db.execute("INSERT INTO oauth_attempts VALUES (?,?,?,?)",
                       (digest(attempt.state), digest(attempt.browser_session),
                        self._encrypt(asdict(attempt)), attempt.expires_at))

    def consume(self, state: str, browser_session: str, now: float) -> OAuthAttempt | None:
        with self._db() as db:
            row = db.execute("SELECT ciphertext FROM oauth_attempts WHERE state_hash=? "
                             "AND browser_hash=? AND expires_at>?",
                             (digest(state),digest(browser_session),now)).fetchone()
            if row is None:
                return None
            attempt = OAuthAttempt(**self._decrypt(row[0]))
            if attempt.state != state or attempt.browser_session != browser_session:
                return None
            db.execute("DELETE FROM oauth_attempts WHERE state_hash=?",(digest(state),))
            return attempt

    def create(self, identity: Identity, tokens: UserTokens, *, ttl: int = 86400) -> str:
        positive_id(identity.id)
        if not 1 <= ttl <= 30 * 86400:
            raise ValueError("Invalid session lifetime.")
        expires = min(self.clock()+ttl,tokens.refresh_expires_at)
        if expires <= self.clock() or tokens.expires_at <= self.clock():
            raise ValueError("Expired GitHub credentials.")
        sid = secrets.token_urlsafe(32)
        with self._db() as db:
            db.execute("INSERT INTO sessions VALUES (?,?,?,?)",
                       (digest(sid),identity.id,self._encrypt({"user_id":identity.id,"tokens":asdict(tokens)}),expires))
        return sid

    def read(self, sid: str) -> tuple[int, UserTokens] | None:
        with self._db() as db:
            row = db.execute("SELECT user_id,ciphertext FROM sessions WHERE session_hash=? AND expires_at>?",
                             (digest(sid),self.clock())).fetchone()
            if row is None:
                return None
            payload = self._decrypt(row[1])
            if payload["user_id"] != row[0]:
                return None
            tokens = UserTokens(**payload["tokens"])
            if tokens.refresh_expires_at <= self.clock():
                return None
            return row[0],tokens

    def replace_tokens(self, sid: str, previous_refresh: str, tokens: UserTokens) -> bool:
        """CAS guards stale writes. Caller must serialize remote refresh per session."""
        if tokens.expires_at <= self.clock() or tokens.refresh_expires_at <= self.clock():
            raise ValueError("Expired GitHub credentials.")
        with self._db() as db:
            row = db.execute("SELECT user_id,ciphertext,expires_at FROM sessions WHERE session_hash=? AND expires_at>?",
                             (digest(sid),self.clock())).fetchone()
            if row is None:
                return False
            payload = self._decrypt(row[1])
            if payload["user_id"] != row[0] or payload["tokens"]["refresh_token"] != previous_refresh:
                return False
            db.execute("UPDATE sessions SET ciphertext=?,expires_at=? WHERE session_hash=?",
                       (self._encrypt({"user_id":row[0],"tokens":asdict(tokens)}),
                        min(row[2],tokens.refresh_expires_at),digest(sid)))
            return True

    def revoke(self, sid: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE session_hash=?",(digest(sid),))

    def revoke_user(self, user: int) -> None:
        positive_id(user)
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE user_id=?",(user,))

    def actor_token(self, user: int, github) -> str:
        """Trusted dispatcher: use a current session, never a permanent grant.

        Caller shares the API refresh lock. No credential is returned if the
        actor has no live session. Refresh uses compare-and-swap under SQLite.
        """
        from .github import GitHubError
        with self._db() as db:
            row = db.execute("SELECT session_hash,ciphertext,expires_at FROM sessions "
                             "WHERE user_id=? AND expires_at>? ORDER BY expires_at DESC LIMIT 1",
                             (user,self.clock())).fetchone()
        if not row:
            raise GitHubError("Actor session unavailable.",status=401)
        payload = self._decrypt(row[1])
        if payload["user_id"] != user:
            raise GitHubError("Actor session unavailable.",status=401)
        tokens = UserTokens(**payload["tokens"])
        if tokens.refresh_expires_at <= self.clock():
            raise GitHubError("Actor session unavailable.",status=401)
        if tokens.expires_at <= self.clock()+60:
            updated = github.refresh(tokens.refresh_token)
            with self._db() as db:
                current = db.execute("SELECT ciphertext,expires_at FROM sessions WHERE session_hash=? "
                                     "AND user_id=? AND expires_at>?",(row[0],user,self.clock())).fetchone()
                if not current or current[0] != row[1]:
                    raise GitHubError("Actor session changed.",status=401)
                db.execute("UPDATE sessions SET ciphertext=?,expires_at=? WHERE session_hash=?",
                           (self._encrypt({"user_id":user,"tokens":asdict(updated)}),
                            min(current[1],updated.refresh_expires_at),row[0]))
            tokens = updated
        return tokens.access_token

    def issue_cli_token(self, sid: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._db() as db:
            row = db.execute("SELECT expires_at FROM sessions WHERE session_hash=? AND expires_at>?",
                             (digest(sid),self.clock())).fetchone()
            if not row:
                raise ValueError("Session expired.")
            db.execute("DELETE FROM cli_tokens WHERE session_hash=?",(digest(sid),))
            db.execute("INSERT INTO cli_tokens VALUES (?,?,?,?)",
                       (digest(token),digest(sid),self._encrypt({"sid":sid}),row[0]))
        return token

    def resolve_cli_token(self, token: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT t.ciphertext,t.session_hash FROM cli_tokens t JOIN sessions s "
                             "ON s.session_hash=t.session_hash WHERE t.token_hash=? "
                             "AND t.expires_at>? AND s.expires_at>?",(digest(token),self.clock(),self.clock())).fetchone()
            if not row:
                return None
            sid = self._decrypt(row[0])["sid"]
            return sid if digest(sid)==row[1] else None

    def revoke_cli_token(self, token: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM cli_tokens WHERE token_hash=?",(digest(token),))

    def prune(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM cli_tokens WHERE expires_at<=?",(self.clock(),))
            db.execute("DELETE FROM sessions WHERE expires_at<=?",(self.clock(),))
            db.execute("DELETE FROM oauth_attempts WHERE expires_at<=?",(self.clock(),))
