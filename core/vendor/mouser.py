"""Mouser product search (Search API v1).

Needs MOUSER_API_KEY (My Mouser -> Search API).

Keyword search: POST {"SearchByKeywordRequest": {"keyword": ..., "records": ...}};
each part carries MouserPartNumber, ManufacturerPartNumber, Manufacturer, Description
and ProductDetailUrl.
"""

import os

from core.vendor import http
from core.vendor.record import Offer

_URL = "https://api.mouser.com/api/v1/search/keyword"


def configured() -> bool:
    return bool(os.environ.get("MOUSER_API_KEY"))


def search(query: str, limit: int = 10) -> list[Offer]:
    data = http.post_json(
        f"{_URL}?apiKey={os.environ['MOUSER_API_KEY']}",
        {"SearchByKeywordRequest": {"keyword": query, "records": limit, "startingRecord": 0}})
    parts = (data.get("SearchResults") or {}).get("Parts") or []
    return [offer(part) for part in parts]


def offer(part: dict) -> Offer:
    vendor_pn = part.get("MouserPartNumber")
    return Offer(
        vendor="mouser",
        vendor_pn=None if vendor_pn in (None, "", "N/A") else vendor_pn,  # Mouser emits "N/A"
        mpn=part.get("ManufacturerPartNumber"),
        manufacturer=part.get("Manufacturer"),
        description=part.get("Description"),
        url=part.get("ProductDetailUrl"),
        raw=part,
    )
