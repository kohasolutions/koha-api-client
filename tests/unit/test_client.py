import json
import socket

import pytest

from koha_api import Koha, KohaError, contains


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def client(fake, **more):
    return Koha(fake.url, "id", "s3cret", **more)


def test_one_token_serves_many_requests_and_is_renewed_before_it_ends(fake):
    clock = Clock()
    koha = client(fake, clock=clock)
    koha.get("/libraries")
    clock.now += 3500
    koha.get("/libraries")
    assert fake.tokens == 1
    clock.now += 45  # 3545 s: Koha would still take it, but the last minute is not used
    koha.get("/libraries")
    assert fake.tokens == 2


def test_a_token_dropped_by_the_server_is_renewed_once(fake):
    koha = client(fake)
    koha.get("/libraries")
    fake.valid.clear()
    assert koha.get("/libraries")[0]["library_id"] == "CPL"
    assert fake.tokens == 2


def test_a_lasting_401_ends_with_an_error_and_not_a_loop(fake):
    fake.answer("GET", "/items", 401, {"error": "Authentication failure."})
    with pytest.raises(KohaError, match="did not accept the sign-in"):
        client(fake).get("/items")
    assert len(fake.sent("/items")) == 2


def test_all_pages_come_once_in_a_fixed_order(fake):
    rows = list(client(fake).patrons.list())
    assert [row["patron_id"] for row in rows] == list(range(1, 251))
    sent = fake.sent("/patrons")
    assert [request["query"]["_page"] for request in sent] == ["1", "2", "3"]
    assert {request["query"]["_order_by"] for request in sent} == {"+patron_id"}


def test_pages_stop_when_the_last_page_is_exactly_full(fake):
    fake.rows = fake.rows[:200]
    assert len(list(client(fake).patrons.list())) == 200
    assert len(fake.sent("/patrons")) == 2


def test_a_limit_does_not_fetch_more_than_it_needs(fake):
    assert len(list(client(fake).patrons.search(limit=5))) == 5
    assert [request["query"]["_per_page"] for request in fake.sent("/patrons")] == ["5"]
    assert list(client(fake).patrons.search(limit=0)) == []


def test_a_limit_above_one_page(fake):
    assert len(list(client(fake).patrons.search(limit=150))) == 150


@pytest.mark.parametrize(
    ("arguments", "query"),
    [
        ({"surname": "Khan"}, {"surname": "Khan"}),
        ({"surname": contains("50%_a\\b")}, {"surname": {"-like": "%50\\%\\_a\\\\b%"}}),
        ({"q": {"a": 1}, "b": None}, {"-and": [{"a": 1}, {"b": None}]}),
    ],
)
def test_search_fields_become_a_koha_query(fake, arguments, query):
    list(client(fake).patrons.search(**arguments))
    assert json.loads(fake.sent("/patrons")[0]["query"]["q"]) == query


def test_with_an_embedded_record_the_fields_are_named_exactly(fake):
    list(client(fake).patrons.search({"due": 1}, embed="library", library_id="CPL", **{"library.name": "x"}))
    query = json.loads(fake.sent("/patrons")[0]["query"]["q"])
    assert query == {"-and": [{"due": 1}, {"me.library_id": "CPL", "library.name": "x"}]}


def test_post_sends_json(fake):
    fake.answer("POST", "/holds", 201, {"hold_id": 7})
    assert client(fake).post("/holds", {"patron_id": 1}) == {"hold_id": 7}
    sent = fake.sent("/holds")[0]
    assert json.loads(sent["body"]) == {"patron_id": 1}
    assert sent["headers"]["Content-Type"] == "application/json"


def test_an_empty_answer_is_none(fake):
    fake.answer("DELETE", "/holds/7", 204, None)
    assert client(fake).delete("/holds/7") is None


def test_a_redirect_is_not_followed_so_the_key_goes_nowhere_else(fake):
    fake.answer("POST", "/oauth/token", 302, None, {"Location": "https://elsewhere.example.org/"})
    with pytest.raises(KohaError, match="elsewhere"):
        client(fake).get("/libraries")
    assert len(fake.requests) == 1


@pytest.mark.parametrize("path", ["https://evil.example.org/x", "//evil.example.org/x"])
def test_another_servers_address_is_refused(fake, path):
    with pytest.raises(KohaError, match="path only"):
        client(fake).get(path)
    assert fake.requests == []


@pytest.mark.parametrize("path", ["libraries", "/libraries", "/api/v1/libraries"])
def test_the_path_may_be_written_in_three_ways(fake, path):
    assert client(fake).get(path)


def test_an_id_cannot_reach_another_endpoint(fake):
    with pytest.raises(KohaError):
        client(fake).patrons.get("1/account?x=1")
    assert fake.requests[-1]["path"] == "/patrons/1%2Faccount%3Fx%3D1"


def test_a_web_page_instead_of_an_api_answer(fake):
    fake.answer("POST", "/oauth/token", 200, b"<html>", {"Content-Type": "text/html"})
    with pytest.raises(KohaError, match="not as Koha's API"):
        client(fake).get("/libraries")


def test_no_sign_in_sends_no_credentials(fake):
    fake.answer("GET", "/public/libraries", 200, [])
    Koha(fake.url).get("/public/libraries")
    assert "Authorization" not in fake.requests[0]["headers"]


def test_basic_sign_in(fake):
    fake.answer("GET", "/libraries", 200, [])
    Koha(fake.url, "user", "päss", auth="basic").get("/libraries")
    assert fake.requests[0]["headers"]["Authorization"] == "Basic dXNlcjpww6Rzcw=="


def test_nobody_listening():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with pytest.raises(KohaError, match="Cannot reach"):
        Koha(f"http://127.0.0.1:{port}").get("/x")


def test_a_silent_server_times_out():
    with socket.create_server(("127.0.0.1", 0)) as silent:
        koha = Koha(f"http://127.0.0.1:{silent.getsockname()[1]}", timeout=0.2)
        with pytest.raises(KohaError, match=r"did not answer in 0\.2 seconds"):
            koha.get("/x")


def test_the_secret_is_never_shown(fake):
    from koha_api import Profile

    assert "s3cret" not in repr(client(fake)) + repr(Profile(fake.url, "id", "s3cret"))
