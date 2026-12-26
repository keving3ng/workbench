from workbench.review_reasons import TASK_ID

DECISION = 'decision'
APPROVAL = 'approval'
MANUAL_STEP = 'manual_step'
PERMISSION = 'permission'
CLOSING = 'closing'
CATEGORIES = (DECISION, APPROVAL, MANUAL_STEP, PERMISSION, CLOSING)
RAW_PREFIX = 'asks_raw_'


def is_ask(ask: object) -> bool:
    return (
        isinstance(ask, dict)
        and set(ask) == {'category', 'tickets'}
        and ask['category'] in CATEGORIES
        and isinstance(ask['tickets'], list)
        and all(isinstance(ticket, str) and TASK_ID.fullmatch(ticket) for ticket in ask['tickets'])
    )


def asks_of_row(value: object, detail: dict) -> list[dict] | None:
    asks = detail.get('asks')
    if value is None or not isinstance(asks, list) or len(asks) != value or not all(map(is_ask, asks)):
        return None
    return asks


def is_storable(metric: str, value: object, detail: dict) -> bool:
    return not metric.startswith(RAW_PREFIX) or value is None or asks_of_row(value, detail) is not None
