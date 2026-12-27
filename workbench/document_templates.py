from workbench.ticket_schema import problem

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
HEADING = '## '


def sections(content: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in content.splitlines():
        if line.startswith(HEADING):
            lines = found.setdefault(line.removeprefix(HEADING).strip(), [])
        elif line.strip():
            lines.append(line)
    return found


def problems(kind: str, content: str) -> list[dict]:
    found = sections(content)
    wrong = [problem(f'## {name}', 'a section with text', EXAMPLES.get(name, '...'))
             for name in TEMPLATES[kind] if not found.get(name)]
    quoted = found.get(DECISION_QUOTE, [])
    if kind == 'decision' and not all(line.startswith('>') for line in quoted):
        wrong.append(problem(f'## {DECISION_QUOTE}', 'quote lines only', EXAMPLES[DECISION_QUOTE]))
    return wrong


def template_hint(kind: str, content: str) -> dict:
    if kind not in TEMPLATES:
        return {}
    wrong = problems(kind, content)
    if not wrong:
        return {}
    shape = '\n\n'.join([SUMMARY, *(f"## {name}\n{EXAMPLES.get(name, '...')}" for name in TEMPLATES[kind])])
    return {'schema_warnings': wrong, 'template': shape}
