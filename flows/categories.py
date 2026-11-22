from core import location, records
from flows.crud import DB, read_router
from flows.models import NodeCreate, NodeUpdate, PathCreate

router = read_router("/categories", "category")


@router.post("", status_code=201)
def create_category(payload: NodeCreate, conn: DB):
    node_id = location.create_node(conn, "category", payload.model_dump())
    return dict(records.get(conn, "category", node_id))


@router.post("/path")
def create_category_path(payload: PathCreate, conn: DB):
    node_id = location.create_path(conn, "category", payload.path)
    return dict(records.get(conn, "category", node_id))


@router.patch("/{record_id}")
def update_category(record_id: int, payload: NodeUpdate, conn: DB):
    return dict(location.update_node(
        conn, "category", record_id, payload.model_dump(exclude_unset=True),
    ))
