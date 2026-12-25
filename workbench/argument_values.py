from workbench.errors import unencodable_text


def allowed_types(schema: dict) -> tuple[str, ...]:
    declared = schema.get('type', ())
    return (declared,) if isinstance(declared, str) else tuple(declared)


def null_problem(name: str, schema: dict, is_read_only: bool) -> str:
    if 'null' in allowed_types(schema) or not (name == 'id' or is_read_only):
        return ''
    return f'{name} must not be null'


def unknown_field_problem(label: str, item: object, item_schema: dict) -> str:
    if not isinstance(item, dict) or item_schema.get('additionalProperties') is not False:
        return ''
    accepted = item_schema.get('properties', {})
    unknown = sorted(set(item) - set(accepted))
    if not unknown:
        return ''
    return f"{label} has unknown field(s) {', '.join(unknown)}; accepted: {', '.join(sorted(accepted))}"


def list_problem(name: str, value: object, schema: dict, is_stale: bool) -> str:
    if not isinstance(value, list):
        return f'{name} must be a list'
    item_schema = schema.get('items', {})
    for index, item in enumerate(value):
        label = f'{name}[{index}]'
        if allowed_types(item_schema) == ('string',) and not isinstance(item, str):
            return f'{label} must be text'
        unknown = '' if is_stale else unknown_field_problem(label, item, item_schema)
        if unknown:
            return unknown
    return ''


def value_problem(name: str, value: object, definition: dict, is_stale: bool) -> str:
    input_schema = definition['inputSchema']
    schema = input_schema['properties'].get(name, {})
    if value is None:
        return null_problem(name, schema, definition.get('annotations', {}).get('readOnlyHint') is True)
    if name == 'id' and name in input_schema['required'] and not str(value).strip():
        return 'id must not be empty'
    broken = unencodable_text(value, name)
    if broken:
        return f'{broken} must be valid Unicode text'
    types = allowed_types(schema)
    if types and set(types) <= {'string', 'null'} and not isinstance(value, str):
        return f'{name} must be text'
    if types == ('boolean',) and not isinstance(value, bool):
        return f'{name} must be true or false, not {value!r}'
    if types == ('array',):
        return list_problem(name, value, schema, is_stale)
    return ''


def refuse_invalid_values(definition: dict, args: dict, is_stale: bool) -> None:
    found = [value_problem(name, value, definition, is_stale) for name, value in args.items()]
    problems = [problem for problem in found if problem]
    if problems:
        raise ValueError(f"Tool {definition['name']}: {'; '.join(problems)}.")
