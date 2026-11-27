from dataclasses import asdict

from fastapi import APIRouter, UploadFile

from core import scanner
from core.label import read_label
from flows.models import Payload, Raw

router = APIRouter(prefix="/scan", tags=["scan"])


class ScanText(Payload):
    payload: Raw


@router.post("/image")
def scan_image(file: UploadFile):
    return [asdict(found) for found in scanner.scan(file.file.read())]


@router.post("/text")
def scan_text(body: ScanText):
    label, part = read_label(body.payload), scanner.parse(body.payload)
    return {"label": label and asdict(label), "part": part and asdict(part)}
