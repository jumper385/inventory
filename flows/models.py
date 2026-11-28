from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from core.db import LotStatus, LotType, MovementReason, SlotKind

ID = Annotated[int, Field(gt=0)]
Positive = Annotated[int, Field(gt=0)]
Quantity = Annotated[int, Field(ge=0)]
Name = Annotated[str, Field(min_length=1)]
# Scanned text is kept byte for byte: Python counts the ECIA separators as whitespace.
Raw = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def reject_null_values(self):
        non_null = {
            "name", "path", "part_id", "vendor", "vendor_pn", "quantity",
            "status", "lot_type", "slot_kind", "accepts_cut_tape", "reason",
            "no_enrich",
        }
        for field in self.model_fields_set & non_null:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class NodeCreate(Payload):
    name: Name
    parent_id: ID | None = None


class NodeUpdate(Payload):
    name: Name | None = None
    parent_id: ID | None = None


class PathCreate(Payload):
    path: Name


class LocationCreate(NodeCreate):
    slot_kind: SlotKind = SlotKind.STANDARD
    tape_width_mm: Positive | None = None
    pnp_slot: Quantity | None = None
    accepts_cut_tape: bool = False
    max_lots: Positive | None = None


class LocationUpdate(NodeUpdate):
    slot_kind: SlotKind | None = None
    tape_width_mm: Positive | None = None
    pnp_slot: Quantity | None = None
    accepts_cut_tape: bool | None = None
    max_lots: Positive | None = None


class PartCreate(Payload):
    name: Name
    description: str | None = None
    mpn: str | None = None
    manufacturer: str | None = None
    category_id: ID | None = None
    category: Name | None = None
    no_enrich: bool = False


class PartUpdate(Payload):
    name: Name | None = None
    description: str | None = None
    mpn: str | None = None
    manufacturer: str | None = None
    category_id: ID | None = None
    no_enrich: bool | None = None


class VendorPartCreate(Payload):
    part_id: ID
    vendor: Name
    vendor_pn: Name
    url: str | None = None


class VendorPartUpdate(Payload):
    part_id: ID | None = None
    vendor: Name | None = None
    vendor_pn: Name | None = None
    url: str | None = None


class LotCreate(Payload):
    part_id: ID
    quantity: Quantity
    lot_type: LotType = LotType.OTHER
    status: LotStatus = LotStatus.ACTIVE
    location_id: ID | None = None
    vendor_part_id: ID | None = None
    tape_width_mm: Positive | None = None
    order_ref: str | None = None
    raw_scan: Raw | None = None
    note: str | None = None


class LotUpdate(Payload):
    quantity: Quantity | None = None
    location_id: ID | None = None
    status: LotStatus | None = None
    lot_type: LotType | None = None
    vendor_part_id: ID | None = None
    tape_width_mm: Positive | None = None
    order_ref: str | None = None
    reason: MovementReason = MovementReason.ADJUST
    note: str | None = None
