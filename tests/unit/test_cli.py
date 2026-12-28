import csv
import io
import json

import pytest

from koha_api import Profile, cli
from koha_api.config import read_profiles, write_profiles


@pytest.fixture
def run(fake, capsys):
    write_profiles({"default": Profile(fake.url, "id", "s3cret")})

    def call(*argv):
        code = cli.main(argv)
        out, err = capsys.readouterr()
        return code, out, err

    return call


def type_in(monkeypatch, text):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_login_tests_the_key_before_saving_it(fake, own_config, monkeypatch, capsys):
    type_in(monkeypatch, "id\nwrong\n")
    assert cli.main(["login", fake.url]) == 1
    assert not own_config.exists()
    type_in(monkeypatch, f"{fake.url}/cgi-bin/koha/mainpage.pl\nid\ns3cret\n")
    assert cli.main(["login", "--profile", "two"]) == 0
    assert read_profiles() == {"two": Profile(fake.url, "id", "s3cret")}
    assert "s3cret" not in "".join(capsys.readouterr())


def test_login_accepts_a_key_without_permissions(fake, monkeypatch):
    fake.answer("GET", "/libraries", 403, {"error": "x", "required_permissions": [{"catalogue": "1"}]})
    type_in(monkeypatch, "id\ns3cret\n")
    assert cli.main(["login", fake.url]) == 0


def test_login_keeps_the_other_profiles_and_logout_removes_one(run, fake, monkeypatch):
    type_in(monkeypatch, "id\ns3cret\n")
    assert run("login", fake.url, "--profile", "two")[0] == 0
    assert run("logout", "--profile", "two")[0] == 0
    assert list(read_profiles()) == ["default"]


def test_a_table_with_the_usual_columns_and_a_note_that_there_is_more(run):
    code, out, err = run("patrons", "list", "--limit", "2")
    assert code == 0
    assert out.splitlines() == [
        "patron_id  cardnumber  surname",
        "---------  ----------  -------",
        "1          C1          Khan 1",
        "2          C2          Khan 2",
    ]
    assert "The first 2." in err


def test_no_note_when_everything_was_shown(run, fake):
    fake.rows = fake.rows[:2]
    assert run("patrons", "list", "--limit", "2")[2] == ""


def test_csv_of_every_row(run):
    _, out, err = run("patrons", "list", "--all", "--csv", "--fields", "surname,patron_id")
    rows = list(csv.reader(io.StringIO(out)))
    assert (rows[0], rows[-1], len(rows), err) == (["surname", "patron_id"], ["Khan 250", "250"], 251, "")


def test_json(run):
    assert json.loads(run("patrons", "list", "--limit", "1", "--json", "--fields", "patron_id")[1]) == [
        {"patron_id": 1}
    ]


def test_nothing_found_is_still_valid_json(run, fake):
    fake.rows = []
    assert json.loads(run("patrons", "list", "--json")[1]) == []
    assert run("patrons", "list")[2] == "Nothing found.\n"


def test_filters(run, fake):
    run("patrons", "search", "surname~khan", "library_id=CPL", "restricted=true", "email=null")
    assert json.loads(fake.sent("/patrons")[0]["query"]["q"]) == {
        "-and": [{"surname": {"-like": "%khan%"}}, {"library_id": "CPL"}, {"restricted": True}, {"email": None}]
    }


def test_filters_with_an_embedded_record(run, fake):
    run("patrons", "search", "library_id=CPL", "library.name~x", "--embed", "library")
    query = json.loads(fake.sent("/patrons")[0]["query"]["q"])
    assert query == {"-and": [{"me.library_id": "CPL"}, {"library.name": {"-like": "%x%"}}]}


def test_a_500_on_a_filter_points_to_the_field_name(run, fake):
    fake.answer("GET", "/patrons", 500, {"error": "Something went wrong, check Koha logs for details."})
    assert "field name is wrong" in run("patrons", "search", "bogus=1")[2]
    assert "field name is wrong" not in run("patrons", "list")[2]


def test_an_unknown_field_is_named_with_the_real_ones(run):
    code, _, err = run("patrons", "list", "--fields", "name")
    assert code == 1
    assert "no field name" in err and "surname" in err


def test_a_field_of_an_embedded_record(run, fake):
    fake.rows = [{"item_id": 1, "biblio": {"title": "Ulysses"}}, {"item_id": 2, "biblio": None}]
    out = run("get", "/patrons", "--embed", "biblio", "--csv", "--fields", "item_id,biblio.title")[1]
    assert out == "item_id,biblio.title\n1,Ulysses\n2,\n"
    assert fake.sent("/patrons")[0]["headers"]["X-Koha-Embed"] == "biblio"


def test_a_name_cannot_drive_the_terminal(run, fake):
    fake.rows = [{"patron_id": 1, "surname": "a\x1b[2J\nb", "cardnumber": "x"}]
    assert "\x1b" not in run("patrons", "list")[1]


def test_columns_line_up_for_wide_and_combining_letters(run, fake):
    fake.rows = [{"patron_id": 1, "cardnumber": name, "surname": "end"} for name in ("图书馆", "हिन्दी", "abc")]
    lines = run("patrons", "list")[1].splitlines()[2:]
    assert {cli.width_of(line[: line.index("end")]) for line in lines} == {23}


def test_get_says_when_there_is_more(run):
    code, out, err = run("get", "/patrons", "_per_page=1")
    assert (code, len(out.splitlines())) == (0, 3)
    assert "1 of 250" in err


def test_delete_asks_first(run, fake, monkeypatch):
    fake.answer("DELETE", "/holds/7", 204, None)
    type_in(monkeypatch, "y\n")  # piped input is not a person agreeing
    assert run("delete", "/holds/7")[0] == 1
    assert fake.sent("/holds/7") == []
    assert run("delete", "/holds/7", "--yes")[0] == 0
    assert len(fake.sent("/holds/7")) == 1


def test_post_reads_the_body_from_a_file(run, fake, tmp_path):
    fake.answer("POST", "/holds", 201, {"hold_id": 7})
    (tmp_path / "hold.json").write_text('{"patron_id": 1}')
    assert "hold_id  7" in run("post", "/holds", "--data", f"@{tmp_path / 'hold.json'}")[1]
    assert json.loads(fake.sent("/holds")[0]["body"]) == {"patron_id": 1}
    assert run("post", "/holds", "--data", "{oops")[0] == 1
    assert len(fake.sent("/holds")) == 1


def test_place_and_cancel_a_hold(run, fake):
    fake.answer("POST", "/holds", 201, {"hold_id": 7, "patron_id": 1, "priority": 1})
    fake.answer("DELETE", "/holds/7", 204, None)
    assert run("holds", "place", "--patron", "1", "--biblio", "5", "--library", "CPL")[0] == 0
    assert json.loads(fake.sent("/holds")[0]["body"]) == {"patron_id": 1, "biblio_id": 5, "pickup_library_id": "CPL"}
    assert run("holds", "cancel", "7")[1] == "Hold 7 is cancelled.\n"


def test_a_marc_record_comes_out_untouched(run, fake):
    marc = b"00042nam a22\x1e\x1f\x1d"
    fake.answer("GET", "/biblios/5", 200, marc, {"Content-Type": "application/marc"})
    assert run("biblios", "get", "5", "--format", "marc")[1].encode() == marc
    assert fake.sent("/biblios/5")[0]["headers"]["Accept"] == "application/marc"


def test_get_says_when_there_may_be_more_rows(run, fake):
    for rows, said in ((20, True), (19, False)):
        fake.answer("GET", "/biblios", 200, [{"biblio_id": n} for n in range(rows)])
        assert ("Add --all" in run("get", "/biblios")[2]) is said


def test_check_shows_what_the_key_may_read(run, fake):
    refused = {
        "error": "Authorization failure. Missing required permission(s).",
        "required_permissions": [{"circulate": "x"}],
    }
    for name in ("items", "biblios", "holds"):
        fake.answer("GET", f"/{name}", 200, [], {"X-Total-Count": "3"})
    fake.answer("GET", "/checkouts", 403, refused)
    code, out, _ = run("check")
    assert code == 0
    assert "patrons    yes, 250 in all" in out
    assert "checkouts  no: " in out and "circulate (x)" in out


@pytest.mark.parametrize(
    "argv",
    [["patrons", "list", "--limit", "0"], ["patrons", "search"], ["get", "/x", "novalue"], ["holds", "cancel", "x"]],
)
def test_wrong_usage_stops_before_any_request(run, fake, argv):
    with pytest.raises(SystemExit) as stopped:
        run(*argv)
    assert stopped.value.code == 2
    assert fake.requests == []


def test_a_server_that_is_not_koha(run, fake):
    fake.answer("POST", "/oauth/token", 404, b"<html>nginx</html>", {"Content-Type": "text/html"})
    code, _, err = run("check")
    assert code == 1
    assert "Traceback" not in err
