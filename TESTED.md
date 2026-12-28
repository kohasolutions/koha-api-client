# Tested

<!-- Written by `python tests/live/run.py`. Do not edit by hand. -->

The package was built, installed in an empty Python environment and run against a real Koha. The test made its own
patrons, keys, record and items, and removed them.

| | |
|---|---|
| koha-api-client | 1.0.1 |
| Koha | **26.11.00** (koha-testing-docker) |
| Python | 3.12.3 on Linux |
| Run at | 2026-12-28T08:39:01Z |
| Result | **49 passed, 0 failed** |

- login: a wrong secret is explained and nothing is saved
- login: an unknown client ID is explained
- login: a good key is tested and saved
- login: the secret is never printed
- login: only the owner can read the saved key
- login: a key whose patron has no permissions can be saved
- check: reads all six kinds of record
- check: names the missing permission
- patrons search: a part of a name
- patrons search: = matches the whole value only
- patrons search: % is a plain character
- patrons list --all: all 546 patrons, each once
- biblios list --limit 250: more than one page, each once
- get /authorities --all: all 1720, each once
- patrons search: an unknown field gives a useful hint
- patrons get: a missing patron
- items search: the copies of a record
- biblios get: as fields
- biblios get --format marcxml
- biblios get --format marc-in-json
- biblios get --format marc
- biblios get --format text
- holds place
- holds list: the new hold is there
- holds cancel
- holds list: the cancelled hold is gone
- post: a checkout through the generic command
- checkouts list: with the title of the embedded record
- checkouts list: a filter on a field that the embedded records have too
- post: a missing field is named
- get: a path Koha does not have
- get --all: any list
- examples/update_emails.py: dry run changes nothing, --write does
- examples/update_emails.py: no other field of the patron changes
- examples/new_items.py
- examples/overdue_loans.py
- user name and password, from the environment
- user name and password: a wrong password
- public API without a sign-in
- RESTBasicAuth off: the message names it
- RESTPublicAnonymousRequests off: the message names it
- RESTPublicAPI off: the message names it
- RESTOAuth2ClientCredentials off: the message names it
- README: koha-api libraries list name~ville
- README: koha-api patrons search surname~benn --fields patron_id,cardnumber,surname,library_id
- README: koha-api biblios search title~perl --limit 3 --fields biblio_id,title,author
- README: koha-api get /libraries/CPL --fields library_id,name,pickup_location
- README: has commands with answers
- Koha is left as it was found: every table has the same number of rows

The unit tests also run on Python 3.10 to 3.14, and on Windows and macOS, at every change.
