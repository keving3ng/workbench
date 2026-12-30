import hashlib
import json
import sys
from pathlib import Path

from workbench import ticket_schema, verified_done
from workbench.event_kinds import AUTHOR_SIGNED_IN, EVENT_KINDS
from workbench.statuses import DEFAULT_NEW_STATUS, LEGACY_NEEDS_SPEC, NEEDS_SPEC, NEW_TASK_STATES, STATES, TERMINAL
from workbench.store import CANCELLATION_RESOLUTIONS

CONTRACT_VERSION = 1
HASH_KEY = 'hash'
CONTRACT_FILE = Path(__file__).resolve().parents[1] / 'contract' / 'workbench.json'
REGENERATE_COMMAND = 'python3 -m workbench.contract --write'


def field_shape(item: ticket_schema.Field) -> dict:
    shape: dict = {'name': item.name, 'kind': item.kind, 'required': item.required}
    if item.kind == ticket_schema.TEXT:
        shape['limit'] = item.limit
    if item.kind == ticket_schema.ENUM:
        shape['choices'] = list(item.choices)
    return shape


def field_shapes(items: tuple[ticket_schema.Field, ...]) -> list[dict]:
    return [field_shape(item) for item in items]


def status_lists() -> dict:
    return {
        'all': list(STATES),
        'final': list(TERMINAL),
        'new_ticket': list(NEW_TASK_STATES),
        'default_new': DEFAULT_NEW_STATUS,
        'legacy_names': {LEGACY_NEEDS_SPEC: NEEDS_SPEC},
        'transitions': {status: list(targets) for status, targets in ticket_schema.TRANSITIONS.items()},
    }


def comment_shapes() -> dict:
    types = {name: field_shapes(items) for name, items in ticket_schema.COMMENT_SHAPES.items()}
    types[ticket_schema.ACTIVITY] = field_shapes(ticket_schema.ACTIVITY_FIELDS)
    return {
        'schema_version': ticket_schema.SCHEMA_VERSION,
        'types': types,
        'author_signed_in_field': AUTHOR_SIGNED_IN,
        'now_fields': field_shapes(ticket_schema.NOW_FIELDS),
        'link_fields': field_shapes(ticket_schema.LINK_FIELDS),
    }


def held_label_rule() -> dict:
    return {
        'normalize': {
            'unicode_form': verified_done.LABEL_UNICODE_FORM,
            'drop_unicode_category': verified_done.INVISIBLE_CATEGORY,
            'trim': True,
            'casefold': True,
            'joiner_pattern': verified_done.LABEL_JOINERS.pattern,
            'joined_with': verified_done.LABEL_JOINED_WITH,
        },
        'exact': sorted(verified_done.HUMAN_ONLY_LABELS | verified_done.HOLD_LABELS),
        'prefixes': [verified_done.HELD_LABEL_PREFIX],
        'contains': [verified_done.SECURITY_MARK],
    }


def contract_content() -> dict:
    return {
        'contract_version': CONTRACT_VERSION,
        'statuses': status_lists(),
        'event_kinds': list(EVENT_KINDS),
        'comments': comment_shapes(),
        'cancellation_resolutions': list(CANCELLATION_RESOLUTIONS),
        'held_labels': held_label_rule(),
    }


def content_hash(content: dict) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def contract_document() -> dict:
    content = contract_content()
    return {**content, HASH_KEY: content_hash(content)}


def load_contract() -> dict:
    return json.loads(CONTRACT_FILE.read_text(encoding='utf-8'))


def contract_problem(committed: dict, generated: dict) -> str | None:
    if committed == generated:
        return None
    return f'contract/workbench.json differs from the code: regenerate it with {REGENERATE_COMMAND}'


def write_contract() -> None:
    CONTRACT_FILE.parent.mkdir(exist_ok=True)
    temporary = CONTRACT_FILE.with_name(CONTRACT_FILE.name + '.tmp')
    temporary.write_text(json.dumps(contract_document(), indent=2, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(CONTRACT_FILE)


def main(argv: list[str]) -> int:
    if '--write' in argv:
        write_contract()
        sys.stdout.write(f'contract: wrote {CONTRACT_FILE}\n')
        return 0
    problem = contract_problem(load_contract(), contract_document())
    if problem:
        sys.stderr.write(problem + '\n')
        return 1
    sys.stdout.write('contract: contract/workbench.json is current\n')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
