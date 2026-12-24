import os
import stat
import sys

import pytest

from koha_api import KohaError, Profile
from koha_api.config import clean_url, load, read_profiles, write_profiles


@pytest.mark.parametrize(
    ("pasted", "clean"),
    [
        ("staff.example.org", "https://staff.example.org"),
        (" http://localhost:8081/ ", "http://localhost:8081"),
        ("https://staff.example.org/cgi-bin/koha/mainpage.pl?x=1#y", "https://staff.example.org"),
        ("https://example.org/library/api/v1/patrons", "https://example.org/library"),
    ],
)
def test_the_address_is_taken_from_what_was_pasted(pasted, clean):
    assert clean_url(pasted) == clean


@pytest.mark.parametrize("bad", ["", "ftp://x.org", "https://", "http://[1", "https://x.org:port", "https://a:b@x.org"])
def test_a_bad_address_is_refused(bad):
    with pytest.raises(KohaError):
        clean_url(bad)


def test_profiles_come_back_as_saved(own_config):
    saved = {
        "default": Profile("https://a.example.org", "id", 'q"uo\\te=ü😀#\t', "oauth"),
        "test-2": Profile("http://localhost:8081", "u", "p", "basic", True),
    }
    write_profiles(saved)
    assert read_profiles() == saved


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no file modes")
def test_only_the_owner_can_read_the_file(own_config):
    previous = os.umask(0)
    try:
        own_config.parent.mkdir()
        own_config.write_text("")
        own_config.chmod(0o644)  # someone opened it up: saving closes it again
        write_profiles({"default": Profile("https://a.example.org")})
    finally:
        os.umask(previous)
    assert stat.S_IMODE(own_config.stat().st_mode) == 0o600
    assert [path.name for path in own_config.parent.iterdir()] == ["config.toml"]


def test_the_environment_wins_over_the_file_but_not_over_a_named_profile(monkeypatch):
    write_profiles({"default": Profile("https://file.example.org"), "other": Profile("https://other.example.org")})
    assert load().url == "https://file.example.org"
    monkeypatch.setenv("KOHA_URL", "https://env.example.org")
    monkeypatch.setenv("KOHA_CLIENT_ID", "id")
    assert (load().url, load().auth) == ("https://env.example.org", "oauth")
    assert load("other").url == "https://other.example.org"


def test_what_is_missing_is_said():
    with pytest.raises(KohaError, match="koha-api login"):
        load()
    write_profiles({"default": Profile("https://a.example.org")})
    with pytest.raises(KohaError, match="Saved profiles: default"):
        load("nope")


@pytest.mark.parametrize(
    "text", ["not toml", "[a]\nx = 1", 'url = "https://a.org"', '[a]\nurl="https://a.org"\nauth="x"']
)
def test_a_damaged_file_is_an_error_and_not_a_traceback(own_config, text):
    own_config.parent.mkdir()
    own_config.write_text(text)
    with pytest.raises(KohaError):
        read_profiles()
