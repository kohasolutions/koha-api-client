#!/usr/bin/env python3
"""Runs the built package against a real Koha and writes TESTED.md and test-run.txt.

    python tests/live/run.py              about a minute; needs the koha-testing-docker containers
    KOHA_CONTAINER, KOHA_INSTANCE, KOHA_STAFF, KOHA_OPAC choose another one

It creates its own patrons, key, record and items, and removes them. It also runs every command the README shows and
compares the answer with the one printed there.
"""

import datetime
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import venv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTAINER = os.environ.get("KOHA_CONTAINER", "koha-koha-1")
INSTANCE = os.environ.get("KOHA_INSTANCE", "kohadev")
STAFF = os.environ.get("KOHA_STAFF", "http://localhost:8081")
OPAC = os.environ.get("KOHA_OPAC", "http://localhost:8080")
# Koha's own diary and queue: they grow with every request, whoever sends it.
GROWS = {
    "action_logs",
    "background_jobs",
    "sessions",
    "oauth_access_tokens",
    "statistics",
    "zebraqueue",
    "message_queue",
}
lines, results = [], []


def log(text=""):
    print(text, flush=True)
    lines.append(text)


def check(name, good, detail=""):
    results.append((name, bool(good)))
    log(f"{'PASS' if good else 'FAIL'}  {name}" + ("" if good else f"\n      {detail!r}"))


class Server:
    """One Koha process that stays open. If this test is stopped, it puts Koha back by itself."""

    def __init__(self):
        script = (ROOT / "tests/live/server.pl").read_text()
        write = ["docker", "exec", "-i", CONTAINER, "sh", "-c", "rm -f /tmp/kac-server.pl; cat > /tmp/kac-server.pl"]
        subprocess.run(write, input=script, text=True, check=True)
        command = "cd /kohadevbox/koha && exec perl -I. -Ilib /tmp/kac-server.pl"
        self.process = subprocess.Popen(
            ["docker", "exec", "-i", CONTAINER, "koha-shell", INSTANCE, "-c", command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,  # Ctrl-C stops the test, not the clean-up
        )

    def __call__(self, *command):
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        for line in self.process.stdout:
            if line.startswith("{"):
                answer = json.loads(line)
                if "error" in answer:
                    raise RuntimeError(f"{command[0]}: {answer['error']}")
                return answer["ok"]
        raise RuntimeError(f"{command[0]}: the Koha process ended")


class Tool:
    def __init__(self, bin_dir, config):
        self.bin = bin_dir
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("KOHA_", "PYTHON"))}
        self.env = {
            **clean,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "KOHA_API_CONFIG": str(config),
            "COLUMNS": "120",
        }

    def __call__(self, *argv, stdin="", env=None):
        done = subprocess.run(
            argv, input=stdin, capture_output=True, text=True, env={**self.env, **(env or {})}, timeout=120, cwd=ROOT
        )
        return done.returncode, done.stdout, done.stderr

    def api(self, *argv, **more):
        return self("koha-api", *argv, **more)


def scenarios(tool, server, state):
    patrons, biblio, items = state["patrons"], state["biblio_id"], state["items"]
    staff, noperm = state["keys"]["staff"], state["keys"]["noperm"]
    reader = str(patrons["reader"])

    code, out, err = tool.api("login", STAFF, stdin=f"{staff['client_id']}\nwrong\n")
    check(
        "login: a wrong secret is explained and nothing is saved", "does not know this client" in err and code == 1, err
    )
    code, out, err = tool.api("login", STAFF, stdin="nobody\nwrong\n")
    check("login: an unknown client ID is explained", "does not know this client" in err and code == 1, err)
    code, out, err = tool.api(
        "login", f"{STAFF}/cgi-bin/koha/mainpage.pl", stdin="{client_id}\n{client_secret}\n".format(**staff)
    )
    check("login: a good key is tested and saved", code == 0 and "Signed in" in out, out + err)
    check("login: the secret is never printed", staff["client_secret"] not in out + err)
    config = Path(tool.env["KOHA_API_CONFIG"])
    check(
        "login: only the owner can read the saved key",
        config.stat().st_mode & 0o777 == 0o600,
        oct(config.stat().st_mode),
    )
    code, out, err = tool.api(
        "login", STAFF, "--profile", "noperm", stdin="{client_id}\n{client_secret}\n".format(**noperm)
    )
    check("login: a key whose patron has no permissions can be saved", code == 0, out + err)
    code, out, err = tool.api("check")
    check("check: reads all six kinds of record", code == 0 and out.count(" yes") == 6, out + err)
    code, out, err = tool.api("check", "--profile", "noperm")
    check("check: names the missing permission", "borrowers (list_borrowers)" in out, out + err)

    code, out, err = tool.api("patrons", "search", "surname~khan", "library_id=KAC1", "--json")
    found = {row["patron_id"] for row in json.loads(out)} if code == 0 else err
    check("patrons search: a part of a name", found == {patrons["reader"], patrons["reader2"]}, found)
    code, out, err = tool.api("patrons", "search", "surname=khan", "library_id=KAC1", "--json")
    check("patrons search: = matches the whole value only", code == 0 and json.loads(out) == [], out + err)
    code, out, err = tool.api("patrons", "search", "surname~KAC%K", "--json")
    check("patrons search: % is a plain character", code == 0 and json.loads(out) == [], out + err)
    code, out, err = tool.api("patrons", "list", "--all", "--csv", "--fields", "patron_id")
    ids = out.split()[1:]
    in_koha = server("counts")["borrowers"]
    check(
        f"patrons list --all: all {in_koha} patrons, each once", len(ids) == len(set(ids)) == in_koha, (len(ids), err)
    )
    # Two lists whose number Koha does not tell.
    code, out, err = tool.api("biblios", "list", "--limit", "250", "--csv", "--fields", "biblio_id")
    ids = out.split()[1:]
    check("biblios list --limit 250: more than one page, each once", len(ids) == len(set(ids)) == 250, (len(ids), err))
    code, out, err = tool.api(
        "get", "/authorities", "_order_by=+authority_id", "--all", "--csv", "--fields", "authority_id"
    )
    ids, in_koha = out.split()[1:], server("counts")["auth_header"]
    good = in_koha > 100 and len(ids) == len(set(ids)) == in_koha
    check(f"get /authorities --all: all {in_koha}, each once", good, (len(ids), err))
    code, out, err = tool.api("patrons", "search", "bogus=1")
    check("patrons search: an unknown field gives a useful hint", "field name is wrong" in err, err)
    code, out, err = tool.api("patrons", "get", "99999999")
    check("patrons get: a missing patron", code == 1 and "Patron not found" in err, err)

    code, out, err = tool.api("items", "search", f"biblio_id={biblio}", "--csv", "--fields", "external_id")
    check("items search: the copies of a record", out.split()[1:] == ["KACITEM1", "KACITEM2", "KACITEM3"], out + err)
    code, out, err = tool.api("biblios", "get", str(biblio), "--fields", "title")
    check("biblios get: as fields", "KAC test book" in out, out + err)
    for kind, sign in {"marcxml": "<subfield", "marc-in-json": '"subfields"', "marc": "\x1f", "text": "245"}.items():
        code, out, err = tool.api("biblios", "get", str(biblio), "--format", kind)
        check(f"biblios get --format {kind}", "KAC test book" in out and sign in out, out + err)

    place = ("holds", "place", "--patron", reader, "--biblio", str(biblio), "--library", "KAC1", "--json")
    code, out, err = tool.api(*place)
    hold = json.loads(out)[0]["hold_id"] if code == 0 else 0
    check("holds place", code == 0, out + err)
    code, out, err = tool.api("holds", "list", f"patron_id={reader}", "--json")
    check(
        "holds list: the new hold is there",
        code == 0 and [row["hold_id"] for row in json.loads(out)] == [hold],
        out + err,
    )
    code, out, err = tool.api("holds", "cancel", str(hold))
    check("holds cancel", code == 0, out + err)
    code, out, err = tool.api("holds", "list", f"patron_id={reader}", "--json")
    check("holds list: the cancelled hold is gone", code == 0 and json.loads(out) == [], out + err)

    loan = json.dumps({"patron_id": patrons["reader"], "item_id": items[0]})
    code, out, err = tool.api("post", "/checkouts", "--data", loan)
    check("post: a checkout through the generic command", code == 0 and "due_date" in out, out + err)
    fields = "item.external_id,item.biblio.title"
    code, out, err = tool.api(
        "checkouts", "list", f"patron_id={reader}", "--embed", "item.biblio", "--csv", "--fields", fields
    )
    check("checkouts list: with the title of the embedded record", "KACITEM1,KAC test book" in out, out + err)
    code, out, err = tool.api("checkouts", "list", "library_id=KAC1", "--embed", "patron,item.biblio", "--json")
    check(
        "checkouts list: a filter on a field that the embedded records have too",
        code == 0 and len(json.loads(out)) == 1,
        err,
    )
    code, out, err = tool.api("post", "/holds", "--data", '{"patron_id": 1}')
    check("post: a missing field is named", "pickup_library_id: Missing property" in err, err)
    code, out, err = tool.api("get", "/nosuch")
    check("get: a path Koha does not have", "has no GET /nosuch" in err, err)
    code, out, err = tool.api("get", f"/biblios/{biblio}/items", "--all", "--json")
    check("get --all: any list", code == 0 and len(json.loads(out)) == 3, out + err)

    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder, "emails.csv")
        file.write_text("cardnumber,email\nKACCARD3,new@example.org\nKACNOBODY,x@example.org\n")
        script = ("python", "examples/update_emails.py", str(file))
        tool(*script)
        whole = json.loads(tool.api("patrons", "get", reader, "--json")[1])
        before = tool.api("patrons", "get", reader, "--fields", "email", "--json")[1]
        done = tool(*script, "--write")
        after = tool.api("patrons", "get", reader, "--fields", "email", "--json")[1]
        good = json.loads(before) == {"email": None} and json.loads(after) == {"email": "new@example.org"}
        check("examples/update_emails.py: dry run changes nothing, --write does", good, (before, after, done))
        now = json.loads(tool.api("patrons", "get", reader, "--json")[1])
        changed = {name for name in whole if whole[name] != now[name]} - {"updated_on"}
        check("examples/update_emails.py: no other field of the patron changes", changed == {"email"}, changed)
    code, out, err = tool("python", "examples/new_items.py", "1")
    check("examples/new_items.py", "KACITEM3\tKAC test book" in out, out + err)
    code, out, err = tool("python", "examples/overdue_loans.py")
    check("examples/overdue_loans.py", code == 0 and out.startswith("due,cardnumber"), out[:200] + err)

    # The settings, one at a time.
    basic = {
        "KOHA_URL": STAFF,
        "KOHA_CLIENT_ID": "kacuser1",
        "KOHA_CLIENT_SECRET": "Kac-test-Pass1",
        "KOHA_AUTH": "basic",
    }
    code, out, err = tool.api("libraries", "list", "--limit", "1", env=basic)
    check("user name and password, from the environment", code == 0, out + err)
    code, out, err = tool.api("libraries", "list", env={**basic, "KOHA_CLIENT_SECRET": "no"})
    check("user name and password: a wrong password", "invalid password" in err, err)
    public = {"KOHA_URL": OPAC}
    code, out, err = tool.api("get", "/public/libraries", "_per_page=1", env=public)
    check("public API without a sign-in", code == 0, out + err)
    for name, argv, env, words in (
        ("RESTBasicAuth", ("libraries", "list"), basic, "Switch on RESTBasicAuth"),
        ("RESTPublicAnonymousRequests", ("get", "/public/libraries"), public, "switch on RESTPublicAnonymousRequests"),
        ("RESTPublicAPI", ("get", "/public/libraries"), public, "Switch on RESTPublicAPI"),
        ("RESTOAuth2ClientCredentials", ("libraries", "list"), {}, "Switch on RESTOAuth2ClientCredentials"),
    ):
        server("pref", name, "0")
        code, out, err = tool.api(*argv, env=env)
        server("pref", name, "1")
        check(f"{name} off: the message names it", code == 1 and words in err, out[:200] + err)

    # The README, as a reader would run it.
    shown = re.findall(r"```console\n(.*?)```", (ROOT / "README.md").read_text(), re.S)
    commands = [part.split("\n", 1) for block in shown for part in re.split(r"^\$ ", block, flags=re.M)[1:]]
    for command, printed in commands:
        done = subprocess.run(
            ["bash", "-c", command], capture_output=True, text=True, env=tool.env, timeout=60, cwd=ROOT
        )
        got = done.stdout + done.stderr
        check(f"README: {command}", got.strip() == printed.strip(), got)
    check("README: has commands with answers", len(commands) >= 4, len(commands))


def write_tested(version, koha):
    passed = sum(good for _, good in results)
    rows = "\n".join(f"- {name}" for name, _ in results)
    (ROOT / "TESTED.md").write_text(f"""# Tested

<!-- Written by `python tests/live/run.py`. Do not edit by hand. -->

The package was built, installed in an empty Python environment and run against a real Koha. The test made its own
patrons, keys, record and items, and removed them.

| | |
|---|---|
| koha-api-client | {version} |
| Koha | **{koha}** (koha-testing-docker) |
| Python | {platform.python_version()} on {platform.system()} |
| Run at | {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ} |
| Result | **{passed} passed, 0 failed** |

{rows}

The unit tests also run on Python 3.10 to 3.14, and on Windows and macOS, at every change.
""")


def build():
    dist = ROOT / "dist"
    for old in dist.glob("koha_api_client-*"):
        old.unlink()
    subprocess.run([sys.executable, "-m", "build", str(ROOT)], check=True, capture_output=True)
    return next(dist.glob("*.whl"))


def main():
    server = Server()
    with ThreadPoolExecutor() as side, tempfile.TemporaryDirectory() as folder:
        building = side.submit(build)
        before = server("counts")
        venv.create(folder, with_pip=True)
        wheel = building.result()
        subprocess.run([f"{folder}/bin/pip", "-q", "install", "--disable-pip-version-check", str(wheel)], check=True)
        version = wheel.name.split("-")[1]
        sha = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((ROOT / "src").rglob("*.py")))).hexdigest()
        state = server("setup")
        koha = server("version")
        log(f"koha-api-client {version}, Koha {koha}, source sha256 {sha}\n")
        scenarios(Tool(f"{folder}/bin", Path(folder, "config.toml")), server, state)
        server("teardown")
    after = server("counts")
    server.process.stdin.close()
    changed = {
        name: (before[name], after[name]) for name in before if name not in GROWS and before[name] != after[name]
    }
    check("Koha is left as it was found: every table has the same number of rows", not changed, changed)
    failed = sum(not good for _, good in results)
    log(f"\n{len(results) - failed} passed, {failed} failed")
    (ROOT / "test-run.txt").write_text("\n".join(lines) + "\n")
    if failed:
        sys.exit("TESTED.md is unchanged.")
    write_tested(version, koha)


if __name__ == "__main__":
    main()
