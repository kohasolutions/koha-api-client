# koha-api-client

An open source SDK and command line for the REST API of the Koha library system. It signs in for you, reads long lists
page by page, prints tables, CSV or JSON, and when Koha refuses a request it says why and what to change.

[![Checks](https://github.com/kohasolutions/koha-api-client/actions/workflows/ci.yml/badge.svg)](https://github.com/kohasolutions/koha-api-client/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/koha-api-client)](https://pypi.org/project/koha-api-client/)
[![Tested on Koha 26.11](https://img.shields.io/badge/tested_on-Koha_26.11-2e7d32)](https://github.com/kohasolutions/koha-api-client/blob/main/TESTED.md)
[![MIT licence](https://img.shields.io/badge/licence-MIT-blue)](https://github.com/kohasolutions/koha-api-client/blob/main/LICENSE)

## Who this is for

- Library staff and administrators who want data out of Koha without writing a program.
- Developers who connect Koha to another system and do not want to write the sign-in and the paging again.

You need Python on your own computer and an API key of your Koha. Nothing is installed on the server.

## Step 1: Install Python and pipx

koha-api-client is a Python program, so your computer needs Python first (3.11 or newer). It also needs pipx, a free tool that
installs Python programs. You do this once. Only this step differs between Windows and Ubuntu.

### On Windows

1. Download Python from [python.org/downloads](https://www.python.org/downloads/), open the file and click **Install**.
2. Click **Start**, type `PowerShell` and open it.
3. Check Python. The first time, this may download it, so wait until it prints a number:

   ```powershell
   py --version
   ```

4. Install pipx:

   ```powershell
   py -m pip install --user pipx
   py -m pipx ensurepath
   ```

5. **Close PowerShell and open it again**, so that it finds the new program.

### On Ubuntu

Use Ubuntu 24.04 or newer: the Python of 22.04 is too old. Open the Terminal:

```bash
sudo apt update
sudo apt install python3 pipx
pipx ensurepath
```

**Close the Terminal and open it again**, so that it finds the new programs.

### On a Mac

With [Homebrew](https://brew.sh): `brew install pipx`, then `pipx ensurepath`. Close the Terminal and open it again.

### Check it

```bash
pipx --version
```

It must print a number. From here on, the commands are the same on every system.

## Step 2: Install koha-api-client and sign in

First [switch the API on in Koha](#before-you-start-switch-the-api-on-in-koha). Then:

```bash
pipx install koha-api-client
koha-api login
```

`login` asks for the address of the staff interface, the client ID and the secret. It tests them before it saves them.

```console
$ koha-api libraries list name~ville
library_id  name         city  country
----------  -----------  ----  -------
CPL         Centerville
```

## Before you start: switch the API on in Koha

A new Koha does not accept API keys. Someone with the right to change system preferences does this once:

1. **Koha administration > System preferences**: search for `RESTOAuth2ClientCredentials` and choose *Enable*.
2. Create a patron only for this purpose, with only the permissions the work needs (**More > Set permissions**):

   | To work with | The patron needs |
   |---|---|
   | libraries, items, biblios | `catalogue` |
   | patrons | `borrowers`: `list_borrowers` to read, `edit_borrowers` to change |
   | checkouts | `circulate`: `circulate_remaining_permissions` |
   | holds | `reserveforothers`: `place_holds` |

3. On that patron's record: **More > Manage API keys > Generate a new client id/key pair**. Copy the secret now: Koha
   shows it only once.

`koha-api check` then shows what the key may read, and names the permission that is missing.

## Usage

`field=value` matches the whole value, `field~value` a part of it. Several conditions must all be true.

```console
$ koha-api patrons search surname~benn --fields patron_id,cardnumber,surname,library_id
patron_id  cardnumber      surname  library_id
---------  --------------  -------  ----------
32         23529000318858  Bennett  MPL
```

```console
$ koha-api biblios search title~perl --limit 3 --fields biblio_id,title,author
biblio_id  title                        author
---------  ---------------------------  ---------------------
5          Perl best practices /        Conway, Damian
11         CGI programming with Perl /  Guelich, Scott.
13         Programming the Perl DBI /   Descartes, Alligator.
The first 3. Add --all for every row, or --limit N.
```

Lists stop at 20 rows. `--all` gives every row, `--csv` a file for a spreadsheet:

```bash
koha-api patrons list --all --csv > patrons.csv
koha-api checkouts list --all --csv --embed patron,item.biblio \
  --fields due_date,patron.cardnumber,item.external_id,item.biblio.title > loans.csv
```

One record, also as MARC:

```bash
koha-api patrons get 51
koha-api biblios get 262 --format marcxml        # or marc, marc-in-json, text
```

Holds:

```bash
koha-api holds place --patron 51 --biblio 262 --library CPL
koha-api holds list patron_id=51
koha-api holds cancel 1234
```

Every other endpoint, with the paths and parameters of <https://api.koha-community.org>:

```console
$ koha-api get /libraries/CPL --fields library_id,name,pickup_location
library_id       CPL
name             Centerville
pickup_location  true
```

```bash
koha-api get /acquisitions/vendors --all --csv
koha-api post /checkouts --data '{"patron_id": 51, "item_id": 900}'
koha-api delete /holds/1234                      # asks first; --yes for scripts
```

### Options

| Option | What it does |
|---|---|
| `--json`, `--csv` | the output, instead of a table |
| `--fields A,B` | these fields, in this order; `biblio.title` reads inside an embedded record |
| `--embed A,B` | ask Koha to add related records |
| `--limit N`, `--all` | how many rows |
| `--profile NAME` | another saved Koha: `koha-api login --profile test` |
| `--timeout SECONDS` | how long to wait (60) |
| `--insecure` | accept an invalid HTTPS certificate; for test servers only |

For scripts and CI, set `KOHA_URL`, `KOHA_CLIENT_ID` and `KOHA_CLIENT_SECRET` instead of using `login`. Without a key,
`KOHA_URL` alone reaches Koha's public endpoints (`/public/...`). The exit code is 0 for success, 1 when Koha refused or
could not be reached, 2 for a mistake in the command.

## From Python

```python
from koha_api import Koha, KohaError, contains

koha = Koha.from_config()  # or Koha("https://staff.library.example.org", client_id, client_secret)

for patron in koha.patrons.list(surname=contains("khan"), library_id="CPL"):
    print(patron["cardnumber"], patron["surname"])

patron = koha.patrons.find(cardnumber="23529000318858")  # one record, or None

try:
    hold = koha.post("/holds", {"patron_id": 51, "biblio_id": 262, "pickup_library_id": "CPL"})
except KohaError as error:
    print(error.message, error.status)
```

`patrons`, `items`, `biblios`, `holds`, `checkouts` and `libraries` have `get`, `find` and `list`.

- `find` and `list` also take any [Koha query](https://api.koha-community.org) as their first argument, such as
  `{"due_date": {"<": "2027-01-01T00:00:00Z"}}`.
- A read is sent again when Koha is away for a moment; nothing that writes ever is.
- Records are plain dictionaries with Koha's own field names, so a field added by a new Koha version is there at once.

Ready-made scripts are in [examples/](https://github.com/kohasolutions/koha-api-client/tree/main/examples): overdue loans
as CSV, new items, and correcting email addresses from a CSV file (a dry run first).

## Troubleshooting

| What you see | What to do |
|---|---|
| `Koha does not accept API keys yet.` | Switch on `RESTOAuth2ClientCredentials` |
| `Koha does not know this client ID and secret.` | Copy both again, or make a new key |
| `The key works, but its patron may not do this` | Give the patron the permission the message names |
| `Koha's public API is switched off.` | Switch on `RESTPublicAPI` |
| `Koha's public API wants a sign-in for this.` | Switch on `RESTPublicAnonymousRequests` |
| `... sends requests on to ...` | Log in again with the address the browser shows |
| `The HTTPS certificate ... cannot be trusted` | Correct the certificate |

## Compatibility

Run against a real Koha before each release: [TESTED.md](https://github.com/kohasolutions/koha-api-client/blob/main/TESTED.md)
has the version and every check. Older Koha versions have fewer endpoints.

## Security

- The key is saved in `~/.config/koha-api/config.toml` (Windows: `%APPDATA%\koha-api`), readable only by you. It is not
  encrypted: `koha-api logout` removes it, and deleting the key in Koha ends it everywhere.
- The secret is never a command option, because other users of the computer could see it there.
- Requests go only to the address you saved. A redirect to another address is refused, not followed.
- Lists of patrons are personal data. Delete exported files when the work is done.

## Contributing

Issues and pull requests are welcome; see [CONTRIBUTING.md](https://github.com/kohasolutions/.github/blob/main/CONTRIBUTING.md).

```bash
python -m venv .venv && .venv/bin/pip install -e . --group dev
.venv/bin/pytest && .venv/bin/ruff check . && .venv/bin/mypy
.venv/bin/python tests/live/run.py               # against koha-testing-docker
```

## Related

- [Show Koha data in your own website or app](https://github.com/kohasolutions/koha-api-spec/blob/main/WHAT-YOU-CAN-SHOW.md): what you can show, with ready examples
- [Python, TypeScript and PHP side by side](https://github.com/kohasolutions/koha-api-spec/blob/main/COMPARE.md): the same example in each
- [koha-api-client-js](https://github.com/kohasolutions/koha-api-client-js): this SDK for TypeScript and JavaScript
- [koha-api-client-php](https://github.com/kohasolutions/koha-api-client-php): this SDK for PHP
- [koha-health-check](https://github.com/kohasolutions/koha-health-check): find out why a Koha server is broken
- [koha-sql-reports](https://github.com/kohasolutions/koha-sql-reports): SQL reports that work on current Koha
- Knowledge base: [Koha articles](https://kohasolutions.com/knowledge-base)

<!-- about:start -->
## About Koha Solutions

**Koha Solutions** helps libraries run Koha well: Koha hosting, migration and support for libraries worldwide.
Our mission: empowering libraries with smart digital solutions.

We work with college, university, school and public libraries, entirely online. What we do:

- **Koha Cloud** ([myopac.com](https://myopac.com)): Koha's library workflows as a fully managed service. We set it
  up, host it, back it up and upgrade it, so the library can look after its readers instead of a server.
- **Koha Certificate** ([kohasolutions.com/koha-certificate](https://kohasolutions.com/koha-certificate)): Koha
  training on a running library system, with assignments scored from the work trainees actually do.
- **Custom websites** for libraries and institutions, built by the same team
  ([kohasolutions.com/custom-website](https://kohasolutions.com/custom-website)).
- **Services** for libraries that run their own Koha: installation, migration from other systems, support,
  customisation, RFID and multilingual catalogues ([kohasolutions.com/koha-services](https://kohasolutions.com/koha-services)).

The tools in this organisation are free and open source, built from the problems we solve for libraries every day.
Practical answers to everyday Koha questions are in our [knowledge base](https://kohasolutions.com/knowledge-base).

**Talk to us:** [kohasolutions.com/contact](https://kohasolutions.com/contact) ·
[LinkedIn](https://www.linkedin.com/company/kohasolutions) · [YouTube](https://www.youtube.com/@kohasolutions) ·
[GitHub](https://github.com/kohasolutions)
<!-- about:end -->

## Licence

MIT. Not affiliated with or endorsed by the Koha Community; Koha is free software at <https://koha-community.org>.
