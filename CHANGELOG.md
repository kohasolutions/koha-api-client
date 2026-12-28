# Changelog

## [1.0.0]

First release.

- `koha-api` command: `login`, `logout`, `check`, lists and records of patrons, items, biblios, holds, checkouts and
  libraries, placing and cancelling holds, and any other endpoint through `get`, `post`, `put` and `delete`
- Python library `koha_api`: `get`, `find` and `list` for the six kinds of record, and any other endpoint
- A read is sent again, twice at most, when Koha is away for a moment (502, 503, 504)
- Refusals explained with the setting or the permission to change
