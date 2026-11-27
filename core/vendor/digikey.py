"""Digi-Key product search (Product Information V4).

Needs DIGIKEY_CLIENT_ID and DIGIKEY_CLIENT_SECRET from a production app on the Digi-Key
API developer portal. Two-legged OAuth: a client-credentials token is fetched once and
reused until it expires.

Keyword search: POST {"Keywords": ..., "RecordCount": ...}; each product carries
ManufacturerProductNumber, Manufacturer.Name, Description.ProductDescription, ProductUrl,
and ProductVariations whose first entry holds the DigiKeyProductNumber.
"""

import os
import time

from core.vendor import http
from core.vendor.record import Offer

_TOKEN_URL = "https://api.digikey.com/v1/oauth2/token"
_SEARCH_URL = "https://api.digikey.com/products/v4/search/keyword"

_token: str | None = None
_token_expiry = 0.0


def configured() -> bool:
    return bool(os.environ.get("DIGIKEY_CLIENT_ID")
                and os.environ.get("DIGIKEY_CLIENT_SECRET"))


def search(query: str, limit: int = 10) -> list[Offer]:
    data = http.post_json(
        _SEARCH_URL, {"Keywords": query, "RecordCount": limit},
        headers={"Authorization": f"Bearer {_access_token()}",
                 "X-DIGIKEY-Client-Id": os.environ["DIGIKEY_CLIENT_ID"]})
    return [offer(product) for product in data.get("Products", [])]


def offer(product: dict) -> Offer:
    variation = (product.get("ProductVariations") or [{}])[0]
    return Offer(
        vendor="digikey",
        vendor_pn=variation.get("DigiKeyProductNumber"),
        mpn=product.get("ManufacturerProductNumber"),
        manufacturer=(product.get("Manufacturer") or {}).get("Name"),
        description=(product.get("Description") or {}).get("ProductDescription"),
        url=product.get("ProductUrl"),
        raw=product,
    )


def _access_token() -> str:
    global _token, _token_expiry
    if _token is not None and time.time() < _token_expiry:
        return _token
    data = http.post_json(_TOKEN_URL, {
        "grant_type": "client_credentials",
        "client_id": os.environ["DIGIKEY_CLIENT_ID"],
        "client_secret": os.environ["DIGIKEY_CLIENT_SECRET"],
    }, form=True)
    _token = data["access_token"]
    _token_expiry = time.time() + data.get("expires_in", 0) - 60
    return _token
