"""Monthly licence keys for client installs, checked offline (no server, no cost).

The seller keeps an Ed25519 private key and signs a small JSON payload
(client name + expiry date). Each copy of the app ships only the PUBLIC key
(``license_pubkey.txt`` next to this file) and verifies the signature locally.

No public key file -> licensing is off (the seller's own copy / development).
A missing or expired licence never abandons open positions: the app keeps
managing stops and targets and only stops opening new trades.
"""

from __future__ import annotations

import base64
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

PUBKEY_FILE = Path(__file__).with_name("license_pubkey.txt")
LICENSE_FILE = "license.txt"  # inside the state dir
HALT_PREFIX = "licença"


def _crypto():
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519
    except ImportError:
        print(
            "error: cryptography is not installed; pip install -r requirements.txt",
            file=sys.stderr,
        )
        raise
    return serialization, ed25519


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass
class LicenseStatus:
    ok: bool
    reason: str = ""
    client: str = ""
    expires: str = ""
    days_left: int | None = None
    enabled: bool = True


def enabled() -> bool:
    return PUBKEY_FILE.is_file() and PUBKEY_FILE.read_text(encoding="utf-8").strip() != ""


def keygen(out_dir: Path) -> tuple[Path, str]:
    """New key pair. Returns (private key path, public key text). Keep the private key SECRET."""
    serialization, ed25519 = _crypto()
    key = ed25519.Ed25519PrivateKey.generate()
    out_dir.mkdir(parents=True, exist_ok=True)
    priv = out_dir / "autotrader_licenca_PRIVADA.pem"
    if priv.exists():
        raise FileExistsError(f"{priv} already exists; refusing to overwrite it")
    priv.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return priv, _b64e(pub)


def issue(private_pem: Path, client: str, days: int = 31, start: date | None = None) -> str:
    """Signed licence text for one client, valid for ``days`` from ``start`` (today)."""
    serialization, _ = _crypto()
    key = serialization.load_pem_private_key(private_pem.read_bytes(), password=None)
    start = start or date.today()
    payload = {"v": 1, "c": client.strip(), "exp": (start + timedelta(days=days)).isoformat()}
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return f"AT1.{_b64e(body)}.{_b64e(key.sign(body))}"


def verify(text: str, pubkey: str | None = None, today: date | None = None) -> LicenseStatus:
    if pubkey is None:
        if not enabled():
            return LicenseStatus(True, "licença não exigida nesta cópia", enabled=False)
        pubkey = PUBKEY_FILE.read_text(encoding="utf-8").strip()
    text = (text or "").strip()
    if not text:
        return LicenseStatus(False, "nenhuma licença ativada")
    try:
        tag, body_b64, sig_b64 = text.split(".")
        if tag != "AT1":
            raise ValueError
        body, sig = _b64d(body_b64), _b64d(sig_b64)
    except ValueError:
        return LicenseStatus(False, "chave de licença em formato inválido")
    _, ed25519 = _crypto()
    try:
        ed25519.Ed25519PublicKey.from_public_bytes(_b64d(pubkey)).verify(sig, body)
        payload = json.loads(body.decode("utf-8"))
        exp = date.fromisoformat(payload["exp"])
    except Exception:
        return LicenseStatus(False, "chave de licença inválida")
    left = (exp - (today or date.today())).days
    st = LicenseStatus(left >= 0, "", payload.get("c", ""), exp.isoformat(), left)
    if left < 0:
        st.reason = f"licença venceu em {exp.strftime('%d/%m/%Y')}"
    return st


def license_path(base: Path, state_dir: str = "state") -> Path:
    return base / state_dir / LICENSE_FILE


def current(base: Path, state_dir: str = "state", today: date | None = None) -> LicenseStatus:
    if not enabled():
        return LicenseStatus(True, "licença não exigida nesta cópia", enabled=False)
    p = license_path(base, state_dir)
    text = p.read_text(encoding="utf-8") if p.is_file() else ""
    return verify(text, today=today)


def activate(base: Path, text: str, state_dir: str = "state") -> LicenseStatus:
    st = verify(text)
    if st.ok:
        p = license_path(base, state_dir)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.strip() + "\n", encoding="utf-8")
    return st
