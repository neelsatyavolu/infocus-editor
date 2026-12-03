"""The Mac's side of "Connect AI account": a key pair whose public half goes out in
every heartbeat, and installing credentials that arrive sealed to it.

The key is hybrid: X25519 plus ML-KEM-768, published as base64(MAGIC | X25519 | ML-KEM).
`infocus-editor connect` seals to both (see `seal`), so a stored sign-in stays closed
unless both are broken, including by a future quantum computer. A Mac that hasn't
updated still publishes a bare X25519 key and gets libsodium's sealed box, which this
side can also still open.

Payload (JSON):
  {"backend": "claude", "kind": "oauth_token", "value": "sk-ant-oat01-…"}
  {"backend": "codex"|"grok", "kind": "auth_json", "value": "<auth.json contents>"}
"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey, MLKEM768PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox

from editor.backends.cli import write_private
from editor.backends.claude import TOKEN_ITEM, TOKEN_RE
from editor.config import BACKEND_NAMES

KEY_ITEM = "pairing_key"
KEM_ITEM = "pairing_kem_key"
# Starts both the hybrid public key and a hybrid payload; a sealed box can't be mistaken for it.
MAGIC = b"IFPQ\x02"
X25519_LEN, KEM_PUBLIC_LEN, KEM_CT_LEN, NONCE_LEN = 32, 1184, 1088, 12
INFO = b"infocus-editor pairing v2"
MAX_AUTH_JSON = 48_000


@dataclass(frozen=True)
class Credential:
    id: str
    backend: str
    ciphertext: str


@dataclass(frozen=True)
class Ack:
    id: str
    ok: bool
    error: str | None = None

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "ok": self.ok}
        if self.error:
            out["error"] = self.error[:300]
        return out


class InstallError(Exception):
    """A plain reason that can go back to the Portal (never contains the secret)."""


def _hybrid_key(kem_shared: bytes, dh_shared: bytes, eph: bytes, kem_ct: bytes, x_pub: bytes, kem_pub: bytes) -> bytes:
    """HKDF-SHA256 over both secrets, bound to the ephemeral key, the KEM ciphertext and the recipient's keys."""
    transcript = hashes.Hash(hashes.SHA256())
    for part in (eph, kem_ct, x_pub, kem_pub):
        transcript.update(part)
    return HKDF(hashes.SHA256(), 32, salt=None, info=INFO + transcript.finalize()).derive(kem_shared + dh_shared)


def _split_public(raw: bytes) -> tuple[bytes, bytes]:
    if len(raw) != len(MAGIC) + X25519_LEN + KEM_PUBLIC_LEN or not raw.startswith(MAGIC):
        raise ValueError("The editing Mac's key is malformed.")
    rest = raw[len(MAGIC):]
    return rest[:X25519_LEN], rest[X25519_LEN:]


def seal(public_key_b64: str, payload: Mapping[str, Any]) -> str:
    """Seals JSON to the Mac's key. A hybrid key only ever gets the hybrid form: no fallback to X25519 alone."""
    raw = base64.b64decode(public_key_b64, validate=True)
    plain = json.dumps(dict(payload)).encode()
    if len(raw) == X25519_LEN and not raw.startswith(MAGIC):
        # A Mac that hasn't updated yet; it moves to the hybrid key within minutes of updating.
        return base64.b64encode(SealedBox(PublicKey(raw)).encrypt(plain)).decode()
    x_pub, kem_pub = _split_public(raw)
    kem_shared, kem_ct = MLKEM768PublicKey.from_public_bytes(kem_pub).encapsulate()
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes_raw()
    dh_shared = eph.exchange(X25519PublicKey.from_public_bytes(x_pub))
    key = _hybrid_key(kem_shared, dh_shared, eph_pub, kem_ct, x_pub, kem_pub)
    nonce = os.urandom(NONCE_LEN)
    body = ChaCha20Poly1305(key).encrypt(nonce, plain, MAGIC)
    return base64.b64encode(MAGIC + eph_pub + kem_ct + nonce + body).decode()


class Pairing:
    def __init__(self, keychain, pool, codex_home, grok_home):
        self._keychain = keychain
        self._pool = pool
        self._homes = {"codex": codex_home, "grok": grok_home}
        self._key = self._load_or_create()
        self._kem = self._load_or_create_kem()

    def _load_or_create(self) -> PrivateKey:
        stored = self._keychain.get(KEY_ITEM)
        if stored:
            try:
                return PrivateKey(base64.b64decode(stored))
            except (ValueError, TypeError):
                pass  # unreadable: make a new pair (old pairing codes stop working)
        key = PrivateKey.generate()
        self._keychain.set(KEY_ITEM, base64.b64encode(bytes(key)).decode())
        return key

    def _load_or_create_kem(self) -> MLKEM768PrivateKey:
        stored = self._keychain.get(KEM_ITEM)
        if stored:
            try:
                return MLKEM768PrivateKey.from_seed_bytes(base64.b64decode(stored))
            except (ValueError, TypeError):
                pass  # unreadable: make a new one (old pairing codes stop working)
        kem = MLKEM768PrivateKey.generate()
        self._keychain.set(KEM_ITEM, base64.b64encode(kem.private_bytes_raw()).decode())
        return kem

    @property
    def public_key(self) -> str:
        kem_pub = self._kem.public_key().public_bytes_raw()
        return base64.b64encode(MAGIC + bytes(self._key.public_key) + kem_pub).decode()

    def _open_hybrid(self, raw: bytes) -> bytes:
        head = len(MAGIC) + X25519_LEN + KEM_CT_LEN + NONCE_LEN
        if len(raw) <= head:
            raise ValueError("too short")
        eph = raw[len(MAGIC):len(MAGIC) + X25519_LEN]
        kem_ct = raw[len(MAGIC) + X25519_LEN:len(MAGIC) + X25519_LEN + KEM_CT_LEN]
        nonce, body = raw[head - NONCE_LEN:head], raw[head:]
        kem_shared = self._kem.decapsulate(kem_ct)
        x_priv = X25519PrivateKey.from_private_bytes(bytes(self._key))
        dh_shared = x_priv.exchange(X25519PublicKey.from_public_bytes(eph))
        x_pub = bytes(self._key.public_key)
        key = _hybrid_key(kem_shared, dh_shared, eph, kem_ct, x_pub, self._kem.public_key().public_bytes_raw())
        return ChaCha20Poly1305(key).decrypt(nonce, body, MAGIC)

    def unseal(self, ciphertext: str) -> dict[str, Any]:
        try:
            raw = base64.b64decode(ciphertext)
            # Sealed before this Mac had a hybrid key: libsodium's sealed box to the X25519 half.
            plain = self._open_hybrid(raw) if raw.startswith(MAGIC) else SealedBox(self._key).decrypt(raw)
            data = json.loads(plain)
        except (CryptoError, InvalidTag, ValueError, TypeError) as e:
            raise InstallError("Couldn't decrypt the sign-in; it was sealed for a different Mac key.") from e
        if not isinstance(data, dict):
            raise InstallError("The sign-in payload is malformed.")
        return data

    def install_all(self, credentials: Sequence[Credential]) -> list[Ack]:
        return [self.install(c) for c in credentials]

    def install(self, cred: Credential) -> Ack:
        try:
            data = self.unseal(cred.ciphertext)
            backend = str(data.get("backend") or "")
            if backend != cred.backend or backend not in BACKEND_NAMES:
                raise InstallError("The sign-in is for a different AI service than expected.")
            self._write(backend, str(data.get("kind") or ""), str(data.get("value") or ""))
            problem = self._verify(backend)
            if problem:
                raise InstallError(problem)
            self._pool.reset(backend)
            return Ack(cred.id, True)
        except InstallError as e:
            return Ack(cred.id, False, str(e))
        except Exception as e:  # noqa: BLE001 - never echo the payload
            return Ack(cred.id, False, f"Couldn't install the sign-in ({e.__class__.__name__}).")

    def _write(self, backend: str, kind: str, value: str) -> None:
        if backend == "claude":
            if kind != "oauth_token" or not TOKEN_RE.match(value):
                raise InstallError("That isn't a Claude subscription token (it should start with sk-ant-oat01-).")
            self._keychain.set(TOKEN_ITEM, value)
            return
        if kind != "auth_json" or len(value) > MAX_AUTH_JSON:
            raise InstallError(f"The {backend} sign-in isn't an auth.json file.")
        try:
            parsed = json.loads(value)
        except ValueError as e:
            raise InstallError(f"The {backend} sign-in isn't valid JSON.") from e
        if not isinstance(parsed, dict) or not parsed:
            raise InstallError(f"The {backend} sign-in is empty.")
        write_private(self._homes[backend] / "auth.json", value)

    def _verify(self, backend: str) -> str | None:
        target = self._pool.get(backend)
        return target.verify() if target is not None else None


def parse_credentials(items: Sequence[Mapping[str, Any]] | None) -> tuple[Credential, ...]:
    out = []
    for item in items or []:
        try:
            out.append(Credential(str(item["id"]), str(item["backend"]), str(item["ciphertext"])))
        except (KeyError, TypeError):
            continue
    return tuple(out)
