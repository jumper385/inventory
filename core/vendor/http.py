"""Tiny shared JSON POST helper. stdlib urllib is enough for the vendor APIs."""

import json
import urllib.error
import urllib.parse
import urllib.request


def post_json(url: str, payload: dict, headers: dict | None = None, form: bool = False) -> dict:
    body = urllib.parse.urlencode(payload) if form else json.dumps(payload)
    request = urllib.request.Request(url, data=body.encode(), headers={
        "Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
        "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(
            f"Vendor API {error.code} from {url}: {error.read().decode(errors='replace')}"
        ) from error
