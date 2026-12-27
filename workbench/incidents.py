import sqlite3
from datetime import datetime

from workbench.errors import Problem, require, string

KIND = 'incident'
FIELD_LIMIT = 2000
BROKE_LIMIT = 200
MAX_PREVENTION_TICKETS = 20


def happened_at(value: object) -> str:
    message = 'happened_at must be a date or time like 2027-01-31 or 2027-01-31T14:05Z'
    require(isinstance(value, str), message)
    try:
        datetime.fromisoformat(value)
    except ValueError as error:
        raise Problem(400, message) from error
    return value


def prevention_tickets(db: sqlite3.Connection, value: object) -> list[str]:
    require(isinstance(value, list) and len(value) <= MAX_PREVENTION_TICKETS
            and all(isinstance(ticket, str) for ticket in value), 'prevention must be a list of ticket ids')
    tickets = list(dict.fromkeys(ticket.strip().upper() for ticket in value))
    for ticket in tickets:
        require(db.execute('SELECT 1 FROM tasks WHERE id=?', (ticket,)).fetchone(),
                f'prevention ticket {ticket} does not exist', 404)
    return tickets


def incident_fields(db: sqlite3.Connection, old: dict, data: dict) -> dict:
    values = {'prevention': [], **old, **{name: value for name, value in data.items() if value is not None}}
    return {
        'happened_at': happened_at(values.get('happened_at')),
        'broke': string(values, 'broke', required=True, limit=BROKE_LIMIT),
        'cause': string(values, 'cause', required=True, limit=FIELD_LIMIT),
        'prevention': prevention_tickets(db, values['prevention']),
    }


def as_document(fields: dict) -> dict:
    tickets = ', '.join(fields['prevention']) or 'none yet'
    return {
        'kind': KIND,
        'title': f"Incident {fields['happened_at'][:10]}: {fields['broke']}",
        'content': (f"When: {fields['happened_at']}\n\nWhat broke: {fields['broke']}\n\n"
                    f"Cause: {fields['cause']}\n\nPrevention tickets: {tickets}\n"),
        'source': {KIND: fields},
    }
