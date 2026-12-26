import re

CODE_BLOCK = re.compile(r'```.*?(```|\Z)', re.DOTALL)
COMMAND_BLOCK = re.compile(r'```(?:bash|sh|zsh|shell|powershell|console)\b(.*?)(?:```|\Z)', re.DOTALL)
NOT_PROSE = re.compile(r'`[^`\n]*`|https?://\S+|^\s*\|.*$|^\s*>.*$|\"[^\"\n]*\"|“[^”\n]*”', re.MULTILINE)
SENTENCE = re.compile(r'[^.!?\n]+[.!?]*')
ASKING_WORDS = re.compile(
    r'\b(should (i|we|it|this|that|they|the|a|an|your|bullpen|leon|workbench)\b|(do|would|did|are|have) you\b|want me|'
    r'(can|may|shall) (i|we|it)\b|(can|could|will|would) you\b|is (it|that|this) (ok|okay|fine)\b|ok(ay)? (to|with)\b|'
    r'which (one|of|do|would|should)\b|yes or no\b|what (do|would|should)\b|decision \d)|^\W*(may|want)\b',
    re.IGNORECASE)
TELLING_WORDS = re.compile(
    r'\b(please (allow|fix|look|pick|try|run|reply|answer|say|tell|confirm|approve|open|sign|paste|check|close|'
    r'install|choose)|(reply|say|answer) (yes|no(?! longer)|with|(?-i:[A-E])\b)|options?: a\b|'
    r'(send|paste) me (the|what|its|your|a)\b|'
    r'i need (from )?(you|your|kevin)\b|(needs?|waiting (on|for)|until) (you|your|kevin|kevin\'s) '
    r'(to|say|says|yes|ok|okay|approval|approve|answer|decision|decide|merge|go|go-ahead|pick|choose)\b|'
    r'(waiting|blocked) on you\b|(step|thing) (for|is) you(rs)?\b|mark \d+ to \d+)',
    re.IGNORECASE)
NOT_AN_ASK = re.compile(r'\b(coordinator|nothing|no release)\b', re.IGNORECASE)
CLOSING_WORDS = re.compile(r'\b(close|closing|mark\b.{0,60}\bdone)\b', re.IGNORECASE)
APPROVAL_WORDS = re.compile(
    r'\b(approv\w*|release|deploy\w*|push|publish|merge|install|delete|remove|ship|go ahead|ok(ay)? to|'
    r'(can|may|shall) i)\b', re.IGNORECASE)
HANDS_WORDS = re.compile(
    r'\b((can|could|will|would) you (please )?(run|open|sign|paste|plug|install|check|send|restart|log)|'
    r'please (run|open|sign|paste|plug|install))\b', re.IGNORECASE)
TICKET_ID = re.compile(r'\b[A-Z][A-Z0-9_]+-\d+\b')
WORD = re.compile(r'[a-z0-9]{3,}')
SAME_ASK_SHARE = 0.7


def asking_text(message: str) -> str:
    prose = NOT_PROSE.sub(' ', CODE_BLOCK.sub(' ', message))
    sentences = [sentence.strip() for sentence in SENTENCE.findall(prose)]
    return ' '.join(
        sentence for sentence in sentences if not NOT_AN_ASK.search(sentence)
        and ((sentence.endswith('?') and ASKING_WORDS.search(sentence)) or TELLING_WORDS.search(sentence)))


def ask_in(message: str) -> dict | None:
    asking = asking_text(message)
    commands = ' '.join(COMMAND_BLOCK.findall(message))
    if commands or HANDS_WORDS.search(asking):
        category = 'manual_step'
    elif not asking:
        return None
    elif CLOSING_WORDS.search(asking):
        category = 'closing'
    else:
        category = 'approval' if APPROVAL_WORDS.search(asking) else 'decision'
    text = f'{asking} {commands}'
    return {'category': category, 'tickets': sorted(set(TICKET_ID.findall(text))),
            'words': frozenset(WORD.findall(text.lower()))}


def is_same_ask(one: frozenset[str], other: frozenset[str]) -> bool:
    smaller = min(len(one), len(other))
    return smaller > 0 and len(one & other) / max(len(one), len(other)) >= SAME_ASK_SHARE
