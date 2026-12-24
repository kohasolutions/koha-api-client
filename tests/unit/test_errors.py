"""Every body here is what Koha 26.11.00 sent (tests/live/run.py asks the real one again before each release)."""

import pytest

from koha_api.errors import from_response

CASES = [
    (400, {"error": "Unimplemented grant type"}, "/oauth/token", "does not accept API keys", "RESTOAuth2ClientCred"),
    (403, {"error": "unauthorized_client"}, "/oauth/token", "does not know this client", "Manage API keys"),
    (403, {"error": "access_denied"}, "/oauth/token", "does not know this client", "Manage API keys"),
    (401, {"error": "Basic authentication disabled"}, "/libraries", "user name and password", "RESTBasicAuth"),
    (403, {"error": "Invalid password", "required_permissions": None}, "/libraries", "invalid password", ""),
    (401, {"error": "Authentication failure."}, "/patrons", "did not accept the sign-in", "koha-api login"),
    (401, {"error": "Authentication failure."}, "/public/items", "wants a sign-in", "RESTPublicAnonymousRequests"),
    (
        404,
        {"error": "Patron not found", "error_code": "not_found"},
        "/patrons/9",
        r"Patron not found \(/patrons/9\)",
        "",
    ),
    (404, None, "/nosuch", "has no GET /nosuch", "api.koha-community.org"),
    (406, ["application/json", "text/plain"], "/biblios/1", "format", "application/json, text/plain"),
    (400, [{"message": "Malformed query string", "path": "/query/x"}], "/libraries", "x: Malformed query string", ""),
    (
        400,
        {"errors": [{"message": "Missing property.", "path": "/body/pickup_library_id"}], "status": 400},
        "/holds",
        "pickup_library_id: Missing property",
        "",
    ),
    (503, {"error": "System is under maintenance."}, "/x", "not available right now", "maintenance"),
    (500, None, "/x", "failed while answering", "plack"),
    (
        403,
        {"error": "Configuration prevents the usage of this endpoint by unprivileged users"},
        "/public/libraries",
        "public API is switched off",
        "RESTPublicAPI",
    ),
    (418, "odd", "/x", r"refused GET /x \(418\)", ""),
]


@pytest.mark.parametrize(("status", "body", "path", "message", "fix"), CASES)
def test_the_reason_and_the_fix(status, body, path, message, fix):
    import re

    error = from_response(status, body, "GET", path)
    assert re.search(message, error.message)
    assert fix in error.fix
    assert (error.status, error.body) == (status, body)


@pytest.mark.parametrize(
    ("needed", "words"),
    [
        ([{"borrowers": "list_borrowers"}], "borrowers (list_borrowers)"),
        ([{"catalogue": "1"}, {"tools": "x"}], "catalogue or tools (x)"),
        ({"borrowers": "edit_borrowers"}, "borrowers (edit_borrowers)"),
    ],
)
def test_the_missing_permission_is_named(needed, words):
    body = {"error": "Authorization failure. Missing required permission(s).", "required_permissions": needed}
    error = from_response(403, body, "GET", "/patrons")
    assert f"needs the permission: {words}." in error.fix
