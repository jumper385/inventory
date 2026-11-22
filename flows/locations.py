from core import location, records
from flows.crud import DB, read_router
from flows.models import LocationCreate, LocationUpdate, PathCreate

router = read_router("/locations", "location")


@router.post("", status_code=201)
def create_location(payload: LocationCreate, conn: DB):
    node_id = location.create_node(conn, "location", payload.model_dump())
    return dict(records.get(conn, "location", node_id))


@router.post("/path")
def create_location_path(payload: PathCreate, conn: DB):
    node_id = location.create_path(conn, "location", payload.path)
    return dict(records.get(conn, "location", node_id))


@router.patch("/{record_id}")
def update_location(record_id: int, payload: LocationUpdate, conn: DB):
    return dict(location.update_node(
        conn, "location", record_id, payload.model_dump(exclude_unset=True),
    ))
