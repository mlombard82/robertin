from __future__ import annotations

import re

from wp.tokens import TOKEN_RE, extract_token, generate_token, is_wp_token


def test_token_format():
    t = generate_token()
    assert t.startswith("welcomepack")
    assert len(t) == len("welcomepack") + 8
    assert re.fullmatch(r"welcomepack[A-Za-z0-9]{8}", t)


def test_is_wp_token_strict():
    assert is_wp_token("welcomepackAbCd1234")
    assert not is_wp_token("welcomepackAbCd123")  # 7 chars
    assert not is_wp_token("welcomepackAbCd1234X")  # 9 chars
    assert not is_wp_token("welcomepackAbCd-234")  # bad char
    assert not is_wp_token("hello welcomepackAbCd1234")  # extra context


def test_extract_token_finds_inside_other_text():
    assert extract_token("welcomepackAbCd1234") == "welcomepackAbCd1234"
    # extract is non-strict (uses search), not used for ingestion.
    assert extract_token("hello welcomepackAbCd1234 world") == "welcomepackAbCd1234"
    assert extract_token("nope") is None


def test_token_uniqueness_at_scale():
    seen = set()
    for _ in range(20_000):
        t = generate_token()
        assert TOKEN_RE.fullmatch(t)
        seen.add(t)
    # Birthday-bounded; 20k samples in a 62**8 space => collisions astronomically unlikely.
    assert len(seen) == 20_000
