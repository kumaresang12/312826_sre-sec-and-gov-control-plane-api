
import math
import logging
logger = logging.getLogger(__name__)

from schemas.controls import (
    ControlDefinition,
    ControlListResponse,
    ListControlsParams,
    Pagination,
)
import asyncio

from service.databaseService import DatabaseService

CONTROL_TO_CONTROL_SET_TABLE = "controls_to_control_set"
CONTROLS_TABLE = "controls"


class ControlNotFoundError(Exception):
    """Raised when a control_id does not match any row in the controls table."""
    def __init__(self, control_id: str):
        self.control_id = control_id
        self.error_code = "CONTROL_NOT_FOUND"
        self.message = f"Control with ID '{control_id}' not found"
        super().__init__(self.message)


def _map_control(row: dict) -> ControlDefinition:
    """Map a DB row dict to a ControlDefinition."""
    return ControlDefinition(
        control_id=row["control_id"],
        title=row["title"],
        statement=row["statement"],
        required_tests=row.get("required_tests") or [],
        required_evidence=row.get("required_evidence") or [],
        frequency=row["frequency"],
        owner=row["owner"],
        enabled=row["is_active"],
    )

async def list_control_service(adapter: DatabaseService, params: ListControlsParams) -> ControlListResponse:
    logger.debug("list_control_service called with params: %s", params)

    filters = [{"field": "is_active", "value": params.enabled}]
    if params.owner:
        filters.append({"field": "owner", "value": params.owner})
    if params.frequency:
        filters.append({"field": "frequency", "value": params.frequency.value})

    if params.control_set:
        cs_rows = await adapter.find(
            CONTROL_TO_CONTROL_SET_TABLE,
            filters=[{"field": "control_set", "value": params.control_set}],
        )
        if not cs_rows:
            logger.info("No controls found for control_set: %s", params.control_set)
            return ControlListResponse(
                controls=[],
                pagination=Pagination(
                    page=params.page,
                    page_size=params.page_size,
                    total_count=0,
                    total_pages=0,
                ),
            )
        control_ids = [row["control_id"] for row in cs_rows]
        filters.append({"field": "control_id", "operator": "in", "value": control_ids})

    total_count, paginated_rows = await asyncio.gather(
    adapter.count(CONTROLS_TABLE, filters=filters),
    adapter.find(
        CONTROLS_TABLE,
        filters=filters,
        order_by="control_id",
        order_dir="ASC",
        limit=params.page_size,
        offset=(params.page - 1) * params.page_size)
    )

    total_pages = math.ceil(total_count / params.page_size) if total_count > 0 else 0

    controls = [_map_control(row) for row in paginated_rows]

    logger.debug(
        "Returning %d controls (page %d/%d), total_count=%d",
        len(controls),
        params.page,
        total_pages,
        total_count
    )
    return ControlListResponse(
        controls=controls,
        pagination=Pagination(
            page=params.page,
            page_size=params.page_size,
            total_count=total_count,
            total_pages=total_pages,
        ),
    )


async def get_control_service(adapter: DatabaseService, control_id: str) -> ControlDefinition:
    """Fetch a single control by its ID."""
    logger.debug("get_control_service called with control_id: %s", control_id)
    rows = await adapter.find(CONTROLS_TABLE, filters=[{"field": "control_id", "value": control_id}])
    if not rows:
        logger.info("Control not found: %s", control_id)
        raise ControlNotFoundError(control_id)
    logger.debug("Control found: %s", control_id)
    return _map_control(rows[0])
