import re

TASK_ID_PATTERN = re.compile(r'\b[A-Z][A-Z0-9]*-\d+\b')
HELD_CANCELLATIONS = ('duplicate', 'superseded')
HELD_NAMES_SQL = ','.join(f"'{name}'" for name in HELD_CANCELLATIONS)
HELD_PREREQUISITE_SQL = ("(dep.status='cancelled' AND json_extract(dep.cancellation,'$.resolution') IN "
                         f"({HELD_NAMES_SQL}))")
OPEN_PREREQUISITE_SQL = ("(dep.status NOT IN ('done','cancelled') OR "
                         f"(t.status IN ('needs_spec','ready','blocked') AND {HELD_PREREQUISITE_SQL}))")
