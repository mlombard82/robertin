from __future__ import annotations

from wp.scum.log_tail import split_complete_lines
from wp.scum.parser import parse_chat, parse_login

SERVER = "test-srv"


def test_parse_chat_global_message():
    line = (
        "2026.04.29-12.34.56: '76561198000000001:Alice(7)' 'Global: welcomepackAbCd1234'"
    )
    out = parse_chat(line, SERVER)
    assert out is not None
    assert out.steam_id == "76561198000000001"
    assert out.server_id == SERVER
    assert out.message == "welcomepackAbCd1234"


def test_parse_chat_ignores_local_channel():
    line = (
        "2026.04.29-12.34.56: '76561198000000001:Alice(7)' 'Local: welcomepackAbCd1234'"
    )
    assert parse_chat(line, SERVER) is None


def test_parse_chat_ignores_non_chat_line():
    assert parse_chat("garbage line", SERVER) is None


def test_parse_login_in():
    line = (
        "2026.04.29-12.34.56: '76561198000000002:Bob(13)' logged in at: X=1 Y=2 Z=3"
    )
    out = parse_login(line, SERVER)
    assert out is not None
    assert out.steam_id == "76561198000000002"
    assert out.player_name == "Bob"
    assert out.server_id == SERVER


def test_parse_login_ignores_other_events():
    assert parse_login("2026.04.29-12.34.56: SomeUnrelated event", SERVER) is None


def test_split_complete_lines_handles_partial():
    buf = b"line one\nline two\npartial"
    lines, consumed = split_complete_lines(buf)
    assert lines == ["line one", "line two"]
    assert consumed == len(b"line one\nline two\n")


def test_split_complete_lines_all_complete():
    buf = b"a\nb\n"
    lines, consumed = split_complete_lines(buf)
    assert lines == ["a", "b"]
    assert consumed == len(buf)


def test_split_complete_lines_empty():
    assert split_complete_lines(b"") == ([], 0)
