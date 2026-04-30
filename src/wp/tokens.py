from __future__ import annotations

import re
import secrets
import string

PREFIX = "welcomepack"
SUFFIX_LEN = 8
ALPHABET = string.ascii_letters + string.digits

TOKEN_RE = re.compile(rf"{PREFIX}[A-Za-z0-9]{{{SUFFIX_LEN}}}")


def generate_token() -> str:
    suffix = "".join(secrets.choice(ALPHABET) for _ in range(SUFFIX_LEN))
    return f"{PREFIX}{suffix}"


def is_wp_token(message: str) -> bool:
    return TOKEN_RE.fullmatch(message) is not None


def extract_token(message: str) -> str | None:
    m = TOKEN_RE.search(message)
    return m.group(0) if m else None
