import re

SUMMARY = 'One-paragraph summary.'
DECISION_QUOTE = 'Reported from Kevin'
DECISION_SOURCE = 'Source'
TEMPLATES = {
    'proposal': ('Goal', 'Steps', 'Done when', 'Risks'),
    'research': ('Answer', 'Evidence', 'Next'),
    'decision': ('Question', DECISION_QUOTE, DECISION_SOURCE, 'What it means'),
}
EXAMPLES = {
    DECISION_QUOTE: '> his exact words, nothing else',
    DECISION_SOURCE: 'ticket, document or message id that records them',
}
HEADING = re.compile(r'^##[ \t]+(.+?)[ \t]*$', re.MULTILINE)


def sections(content: str) -> dict[str, list[str]]:
    parts = HEADING.split(content)
    return {name: [line for line in body.splitlines() if line.strip()]
            for name, body in zip(parts[1::2], parts[2::2], strict=True)}


def problems(kind: str, content: str) -> list[str]:
    found = sections(content)
    wrong = [name for name in TEMPLATES[kind] if not found.get(name)]
    quoted = found.get(DECISION_QUOTE, [])
    if kind == 'decision' and not all(line.startswith('>') for line in quoted):
        wrong.append(f'{DECISION_QUOTE} (quote lines only)')
    return wrong


def template_hint(kind: str, content: str) -> dict:
    if kind not in TEMPLATES:
        return {}
    wrong = problems(kind, content)
    if not wrong:
        return {}
    shape = '\n\n'.join([SUMMARY, *(f"## {name}\n{EXAMPLES.get(name, '...')}" for name in TEMPLATES[kind])])
    return {'schema_warnings': [f'missing section: {name}' for name in wrong], 'template': shape}
