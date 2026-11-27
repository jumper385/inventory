"""The common structured record every vendor parser produces."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Offer:
    """One buyable part from one vendor's catalogue. `raw` is the vendor's own JSON for
    this product, kept verbatim so the metadata can be audited later."""
    vendor: str
    vendor_pn: str | None
    mpn: str | None
    manufacturer: str | None
    description: str | None
    url: str | None
    raw: dict

    def part_row(self) -> dict:
        """Kwargs for stock.create_part: the part named by its MPN."""
        return {"name": self.mpn or self.vendor_pn, "mpn": self.mpn,
                "manufacturer": self.manufacturer, "description": self.description}

    def vendor_part_row(self, part_id: int) -> dict:
        """Kwargs for stock.create_vendor_part once the part exists."""
        return {"part_id": part_id, "vendor": self.vendor,
                "vendor_pn": self.vendor_pn, "url": self.url}
