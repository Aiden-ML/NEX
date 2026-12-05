"""Create synthetic data and verify authenticated local ingestion and retrieval.

Run against a disposable NEX API with local publication and no model configured.
Creates one organization/account/source/document per run. Credentials stay in
memory; output includes only resource identifiers and verification results.
"""

import argparse
import json
import secrets
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

RESPONSE_LIMIT = 1024 * 1024
POLICY = "The NEX demo policy requires one manager approval before publishing a report."


class NoRedirect(HTTPRedirectHandler):
    """Keep requests and credentials on the explicitly selected API origin."""

    def redirect_request(self, request, response, code, message, headers, new_url):
        raise HTTPError(request.full_url, code, "redirect refused", headers, response)


class ApiClient:
    """Send bounded JSON requests; reject errors without printing response bodies."""

    def __init__(self, base_url: str):
        address = urlsplit(base_url)
        if (
            address.scheme not in {"http", "https"}
            or not address.hostname
            or address.username is not None
            or address.password is not None
            or address.path not in {"", "/"}
            or address.query
            or address.fragment
        ):
            raise ValueError("base URL must be an HTTP(S) origin without credentials")
        self.base_url = base_url.rstrip("/")
        self.token: str | None = None
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, method: str, path: str, payload=None):
        """Return decoded JSON; fail on HTTP errors, oversized or invalid responses."""
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            self.base_url + path, data=body, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                content = response.read(RESPONSE_LIMIT + 1)
        except HTTPError as error:
            raise RuntimeError(f"{method} {path} returned HTTP {error.code}") from None
        if len(content) > RESPONSE_LIMIT:
            raise RuntimeError("response exceeds the example's byte limit")
        return json.loads(content)


def run(base_url: str) -> dict:
    """Exercise one fresh dummy account; raise if persisted evidence is missing."""
    client = ApiClient(base_url)
    organization = "example-" + uuid4().hex[:12]
    credentials = {
        "organization": organization,
        "username": "demo-user",
        "password": secrets.token_urlsafe(24),
    }
    client.call(
        "POST",
        "/v1/auth/organizations",
        {**credentials, "organization_name": "NEX disposable example"},
    )
    client.token = client.call("POST", "/v1/auth/login", credentials)["token"]
    session = client.call("GET", "/v1/session")
    source = client.call(
        "POST", "/v1/data/sources", {"name": "NEX demo policy", "kind": "file"}
    )
    intake = client.call(
        "POST",
        "/v1/data/documents/text",
        {
            "source_id": source["id"],
            "document_key": "demo-policy",
            "name": "demo-policy.txt",
            "text": POLICY,
        },
    )
    version_id = intake["version"]["id"]
    processed = client.call(
        "POST",
        f"/v1/data/documents/{version_id}/process",
        {"job_id": intake["job_id"]},
    )
    if processed["status"] != "published":
        raise RuntimeError("document did not reach published status")
    result = client.call(
        "POST",
        "/v1/capabilities/rag_search/execute",
        {
            "arguments": {
                "query": "NEX demo manager approval publishing report",
                "limit": 3,
            }
        },
    )
    matches = [
        item for item in result["output"]["evidence"] if POLICY in item["content"]
    ]
    if not matches:
        raise RuntimeError("retrieval did not return the newly published policy")
    preview = client.call("GET", f"/v1/data/documents/{version_id}/preview")
    if POLICY not in json.dumps(preview):
        raise RuntimeError("published preview does not contain the synthetic policy")
    return {
        "result": "passed",
        "role": session["role"],
        "source_id": source["id"],
        "version_id": version_id,
        "evidence_ids": [item["id"] for item in matches],
        "model_calls": 0,
        "note": "Synthetic records remain in the selected API database.",
    }


def main() -> int:
    """Run the example; return one on failure without exposing credentials."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    arguments = parser.parse_args()
    try:
        print(json.dumps(run(arguments.base_url), ensure_ascii=False, indent=2))
    except (ValueError, KeyError, RuntimeError, URLError, TimeoutError):
        print(
            "Example failed; inspect the disposable API's redacted logs.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
