KEY_CHARS = 7


def same_commit(one: str, other: str) -> bool:
    return one.startswith(other) or other.startswith(one)
