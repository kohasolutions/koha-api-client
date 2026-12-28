"""The `koha-api` command."""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import re
import shutil
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from itertools import islice
from typing import Any
from urllib.parse import urlsplit

from . import __version__, config
from .client import FORMATS, Collection, Koha, contains
from .errors import KohaError

# The columns of the table, when --fields does not choose others.
COLUMNS = {
    "patrons": (
        "patron_id",
        "cardnumber",
        "surname",
        "firstname",
        "category_id",
        "library_id",
        "expiry_date",
    ),
    "items": ("item_id", "external_id", "biblio_id", "callnumber", "home_library_id", "checked_out_date"),
    "biblios": ("biblio_id", "title", "author", "publication_year", "isbn"),
    "holds": (
        "hold_id",
        "patron_id",
        "biblio_id",
        "item_id",
        "pickup_library_id",
        "priority",
        "status",
        "hold_date",
    ),
    "checkouts": ("checkout_id", "patron_id", "item_id", "library_id", "checkout_date", "due_date"),
    "libraries": ("library_id", "name", "city", "country"),
}
WORDS = {"true": True, "false": False, "null": None}


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        code: int = args.run(args) or 0
        sys.stdout.flush()
        return code
    except KohaError as error:
        print(f"koha-api: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:  # `koha-api ... | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def parser() -> argparse.ArgumentParser:
    connection = argparse.ArgumentParser(add_help=False)
    group = connection.add_argument_group("connection")
    group.add_argument("--profile", metavar="NAME", help="which saved Koha to use (default: default)")
    group.add_argument("--timeout", type=float, default=60, metavar="SECONDS", help="how long to wait (default: 60)")
    group.add_argument("--insecure", action="store_true", help="accept an invalid HTTPS certificate; test servers only")

    output = argparse.ArgumentParser(add_help=False)
    group = output.add_argument_group("output")
    kind = group.add_mutually_exclusive_group()
    kind.add_argument("--json", action="store_const", const="json", dest="output", help="print JSON")
    kind.add_argument("--csv", action="store_const", const="csv", dest="output", help="print CSV, for a spreadsheet")
    group.add_argument("--fields", metavar="A,B,C", help="show these fields, in this order")
    group.add_argument("--embed", default="", metavar="A,B", help="ask Koha to add related records, such as biblio")

    rows = argparse.ArgumentParser(add_help=False)
    group = rows.add_argument_group("how many")
    many = group.add_mutually_exclusive_group()
    many.add_argument("--limit", type=positive, default=20, metavar="N", help="at most this many rows (default: 20)")
    many.add_argument("--all", action="store_true", help="every row")

    top = argparse.ArgumentParser(prog="koha-api", description="Call the REST API of a Koha library system.")
    top.add_argument("--version", action="version", version=f"koha-api {__version__}")
    commands = top.add_subparsers(title="commands", required=True, metavar="COMMAND")

    def add(name: str, run: Any, text: str, *parents: argparse.ArgumentParser, to: Any = None) -> Any:
        made = (to or commands).add_parser(name, help=text, description=text, parents=[connection, *parents])
        made.set_defaults(run=run, name=name)
        return made

    login = add("login", run_login, "Save the address and API key of a Koha, after testing them")
    login.add_argument("url", nargs="?", help="the address of the staff interface")
    login.add_argument("--auth", choices=config.AUTH_KINDS, default="oauth", help="oauth = API key (default)")
    add("logout", run_logout, "Remove a saved Koha and its key from this computer")
    add("check", run_check, "Test the sign-in and show what the key may read")

    get = add("get", run_get, "GET any endpoint: koha-api get /patrons _per_page=5", output)
    get.add_argument("--all", action="store_true", help="follow every page of a list")
    for method in ("post", "put", "delete"):
        made = add(method, run_send, f"{method.upper()} any endpoint", output)
        made.add_argument("path")
        if method == "delete":
            made.add_argument("--yes", action="store_true", help="do not ask")
        else:
            made.add_argument(
                "--data", default=None, metavar="JSON", help="the body; @file reads a file, - reads input"
            )
    get.add_argument("path")
    get.add_argument("params", nargs="*", type=pair, metavar="name=value", help="query parameters, as Koha names them")

    for name in COLUMNS:
        group_parser = commands.add_parser(name, help=f"list and read {name}")
        actions = group_parser.add_subparsers(title="actions", required=True, metavar="ACTION")
        text = f"List {name}. field=value matches the whole value, field~value a part of it"
        for verb in ("list", "search"):
            made = add(verb, run_list, text, output, rows, to=actions)
            made.add_argument("filters", nargs="*" if verb == "list" else "+", type=condition, metavar="field=value")
            made.set_defaults(collection=name)
        made = add("get", run_record, f"Show one of the {name}", output, to=actions)
        made.add_argument("id")
        made.set_defaults(collection=name, format="json")
        if name == "biblios":
            made.add_argument("--format", choices=FORMATS, default="json", help="marcxml, marc... give the MARC record")
        if name == "holds":
            place = add("place", run_place, "Place a hold", output, to=actions)
            place.add_argument("--patron", type=positive, required=True, metavar="ID", help="patron_id")
            what = place.add_mutually_exclusive_group(required=True)
            what.add_argument("--biblio", type=positive, metavar="ID", help="biblio_id: the next available copy")
            what.add_argument("--item", type=positive, metavar="ID", help="item_id: this copy only")
            place.add_argument("--library", required=True, metavar="CODE", help="where the patron picks it up")
            cancel = add("cancel", run_cancel, "Cancel a hold", to=actions)
            cancel.add_argument("id", type=positive)
    return top


# Commands -------------------------------------------------------------------------------------------------------


def connect(args: argparse.Namespace) -> Koha:
    return Koha.from_profile(config.load(args.profile), insecure=args.insecure, timeout=args.timeout)


def run_login(args: argparse.Namespace) -> int:
    name = config.check_name(args.profile or "default")
    profiles = config.read_profiles()
    url = config.clean_url(args.url or ask("Koha address: "))
    if url.startswith("http://") and not is_local(url):
        note("Warning: http:// sends the key unprotected over the network. Use https:// if this Koha has it.")
    client_id = secret = ""
    if args.auth != "none":
        client_id = ask("Client ID: " if args.auth == "oauth" else "User name: ")
        secret = ask("Client secret: " if args.auth == "oauth" else "Password: ", hidden=True)
    profile = config.Profile(url, client_id, secret, args.auth, args.insecure)
    koha = Koha.from_profile(profile, timeout=args.timeout)
    koha.sign_in()
    test_request(koha)
    profiles[name] = profile
    path = config.write_profiles(profiles)
    print(f"Signed in to {url}\nSaved in {path}{'' if name == 'default' else f' as {name}'}")
    return 0


def test_request(koha: Koha) -> None:
    """Fails on a wrong sign-in. A missing permission is fine: the sign-in itself worked."""
    try:
        koha.get("/libraries" if koha.auth != "none" else "/public/libraries", {"_per_page": 1})
    except KohaError as error:
        if not (error.status == 403 and isinstance(error.body, dict) and error.body.get("required_permissions")):
            raise


def run_logout(args: argparse.Namespace) -> int:
    name = args.profile or "default"
    profiles = config.read_profiles()
    if name not in profiles:
        raise KohaError(f"There is no profile named {name}.")
    del profiles[name]
    config.write_profiles(profiles)
    print(f"Removed {name} from this computer. The key itself still works: delete it in Koha if nobody needs it.")
    return 0


def run_check(args: argparse.Namespace) -> int:
    koha = connect(args)
    koha.sign_in()
    test_request(koha)
    print(f"{koha.url}: the sign-in works")
    if koha.auth == "none":
        return 0
    for name in COLUMNS:
        try:
            total = koha.request("GET", f"/{name}", {"_per_page": 1}).total
            print(f"  {name:<10} yes{'' if total is None else f', {total} in all'}")
        except KohaError as error:
            if error.status != 403:
                raise
            print(f"  {name:<10} no: {error.fix or error.message}")
    return 0


def run_get(args: argparse.Namespace) -> int:
    koha, params = connect(args), dict(args.params)
    if args.all:
        show(koha.pages(args.path, params, embed=args.embed), args)
        return 0
    response = koha.request("GET", args.path, params, embed=args.embed)
    if response.is_json:
        rows = response.json()
        show(rows, args)
        if isinstance(rows, list) and response.total is not None and response.total > len(rows):
            note(f"{len(rows)} of {response.total}. Add --all for every row.")
        elif isinstance(rows, list) and response.total is None and str(len(rows)) == str(params.get("_per_page", 20)):
            note("Koha does not tell how many there are. Add --all for every row.")
    else:
        write_bytes(response.content)
    return 0


def run_send(args: argparse.Namespace) -> int:
    koha, method = connect(args), args.name.upper()
    body = None
    if method == "DELETE":
        if not args.yes and not confirm(f"DELETE {args.path} on {koha.url}?"):
            raise KohaError("Nothing was deleted.", "To delete without the question, add --yes")
    elif args.data is not None:
        body = read_data(args.data)
    answer = koha.request(method, args.path, body=body, embed=args.embed).json()
    if answer is None:
        note("Done.")
    else:
        show(answer, args)
    return 0


def run_list(args: argparse.Namespace) -> int:
    collection: Collection = getattr(connect(args), args.collection)
    own = "me." if args.embed else ""  # see Collection.search
    parts = [
        {field if "." in field else own + field: value.query() if isinstance(value, contains) else value}
        for field, value in args.filters
    ]
    limit = None if args.all else args.limit
    rows = collection.list({"-and": parts} if parts else None, limit=limit and limit + 1, embed=args.embed)
    try:
        if limit is None:
            show(rows, args, COLUMNS[args.collection])
            return 0
        found = list(rows)
    except KohaError as error:
        if error.status == 500 and parts:  # Koha's whole answer to a field it does not know
            error.fix = (
                f"Most often a field name is wrong. To see them: koha-api {args.collection} list --limit 1 --json\n"
                f"If they are right: {error.fix}"
            )
        raise
    show(islice(found, limit), args, COLUMNS[args.collection])
    if len(found) > limit:
        note(f"The first {limit}. Add --all for every row, or --limit N.")
    return 0


def run_record(args: argparse.Namespace) -> int:
    koha = connect(args)
    collection: Collection = getattr(koha, args.collection)
    if args.format == "json":
        show(collection.get(args.id, embed=args.embed), args)
    else:
        path = f"{collection.path}/{positive(args.id)}"
        write_bytes(koha.request("GET", path, accept=FORMATS[args.format]).content)
    return 0


def run_place(args: argparse.Namespace) -> int:
    body = {"patron_id": args.patron, "pickup_library_id": args.library}
    body.update({"biblio_id": args.biblio} if args.biblio else {"item_id": args.item})
    show([connect(args).post("/holds", body)], args, COLUMNS["holds"])
    return 0


def run_cancel(args: argparse.Namespace) -> int:
    connect(args).delete(f"/holds/{args.id}")
    print(f"Hold {args.id} is cancelled.")
    return 0


# Input ----------------------------------------------------------------------------------------------------------


def positive(text: str) -> int:
    if not text.isascii() or not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError(f"not a whole number above 0: {text}")
    return int(text)


def pair(text: str) -> tuple[str, str]:
    name, sign, value = text.partition("=")
    if not sign or not name:
        raise argparse.ArgumentTypeError(f"expected name=value, got: {text}")
    return name, value


def condition(text: str) -> tuple[str, Any]:
    match = re.match(r"([A-Za-z_][\w.]*)([=~])(.*)$", text, re.DOTALL)
    if not match:
        raise argparse.ArgumentTypeError(f"expected field=value or field~part, got: {text}")
    field, sign, value = match.groups()
    return field, contains(value) if sign == "~" else WORDS.get(value, value)


def ask(question: str, hidden: bool = False) -> str:
    """Asks on the terminal; reads one line when the answers are piped in."""
    try:
        answer = getpass.getpass(question) if hidden and sys.stdin.isatty() else input(question)
    except EOFError:
        answer = ""
    if not answer.strip():
        raise KohaError("Nothing was entered, so nothing was saved.")
    return answer.strip()


def confirm(question: str) -> bool:
    return sys.stdin.isatty() and input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def read_data(text: str) -> Any:
    try:
        if text == "-":
            text = sys.stdin.read()
        elif text.startswith("@"):
            with open(text[1:], encoding="utf-8") as file:
                text = file.read()
        return json.loads(text)
    except OSError as error:
        raise KohaError(f"Cannot read the file: {error}") from None
    except ValueError as error:
        raise KohaError(f"--data is not valid JSON: {error}") from None


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")


# Output ---------------------------------------------------------------------------------------------------------


def note(text: str) -> None:
    """For the person, not for the file the output goes to."""
    print(text, file=sys.stderr)


def write_bytes(content: bytes) -> None:
    sys.stdout.flush()
    sys.stdout.buffer.write(content if content.endswith(b"\n") or not sys.stdout.isatty() else content + b"\n")


def show(data: Any, args: argparse.Namespace, columns: Sequence[str] = ()) -> None:
    chosen = [name.strip() for name in args.fields.split(",") if name.strip()] if args.fields else []
    single = isinstance(data, dict)
    if not single and (isinstance(data, str | int | float) or data is None):
        print(json.dumps(data, ensure_ascii=False))
        return
    rows: Iterable[Any] = [data] if single else data
    if args.output == "json":
        kept = [pick(row, chosen) if chosen else row for row in rows]
        print(json.dumps(kept[0] if single else kept, ensure_ascii=False, indent=2))
        return
    if args.output == "csv":
        write_csv(rows, chosen)
        return
    if single:
        record = (
            pick(data, chosen) if chosen else {name: value for name, value in data.items() if value not in (None, "")}
        )
        width = max((len(name) for name in record), default=0)
        for name, value in record.items():
            print(f"{name:<{width}}  {cell(value)}")
        return
    table = list(rows)
    if not table:
        note("Nothing found.")
    elif not isinstance(table[0], dict):
        print("\n".join(cell(row) for row in table))
    else:
        known = [name for name in columns if name in table[0]]
        write_table(table, chosen or known or list(table[0])[:6])


def pick(row: Any, names: Sequence[str]) -> dict[str, Any]:
    """The chosen fields of a row; `biblio.title` reads inside an embedded record."""
    picked = {}
    for name in names:
        value: Any = row
        for number, part in enumerate(name.split(".")):
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif number and value is None:
                break  # the related record is not there for this row
            else:
                has = ", ".join(row) if isinstance(row, dict) else "none"
                raise KohaError(f"There is no field {name}.", f"Fields: {has}")
        picked[name] = value
    return picked


def plain(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else str(value)


def cell(value: Any) -> str:
    """One line, without control characters: a name in the catalogue must not be able to drive the terminal."""
    return "".join(" " if unicodedata.category(char) in ("Cc", "Zl", "Zp") else char for char in plain(value))


def width_of(text: str) -> int:
    """Columns on the screen: a Chinese character takes two, a vowel sign none."""
    wide = sum(1 + (unicodedata.east_asian_width(char) in "WF") for char in text)
    return wide - sum(unicodedata.category(char) in ("Mn", "Me", "Cf") for char in text)


def write_csv(rows: Iterable[Any], chosen: Sequence[str]) -> None:
    writer = None
    for row in rows:
        if not isinstance(row, dict):
            row = {"value": row}
        names = list(chosen) or list(row)
        if writer is None:
            header = names
            writer = csv.writer(sys.stdout, lineterminator="\n")
            writer.writerow(header)
        values = pick(row, chosen) if chosen else row
        writer.writerow([plain(values.get(name)) for name in header])


def write_table(rows: Sequence[Any], names: Sequence[str]) -> None:
    lines = [list(names)] + [[cell(value) for value in pick(row, names).values()] for row in rows]
    widths = [max(width_of(line[index]) for line in lines) for index in range(len(names))]
    if sys.stdout.isatty():  # on a screen, shorten long values; in a file or a pipe, keep them whole
        widest = max(shutil.get_terminal_size().columns // len(names) * 2, 12)
        widths = [min(width, widest) for width in widths]
    for line in [lines[0], ["-" * width for width in widths], *lines[1:]]:
        cells = []
        for text, width in zip(line, widths, strict=True):
            if width_of(text) > width:
                while width_of(text) > width - 3:
                    text = text[:-1]
                text += "..."
            cells.append(text + " " * (width - width_of(text)))
        print("  ".join(cells).rstrip())
