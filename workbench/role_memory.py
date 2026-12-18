"""BENCH-178: each Boardroom role has a profile document and a memory document, both Workbench documents.

The profile is written by whoever creates the role. The memory is written only by the role itself.
"""

from workbench.errors import require

ROLE_PROJECT = 'bench'
PROFILE_KIND = 'document'
MEMORY_KIND = 'memory'


def profile_title(role: str) -> str:
    return f'Role profile: {role}'


def memory_title(role: str) -> str:
    return f'Role memory: {role}'


def role_rows(store: object) -> dict[str, dict]:
    """Role documents keyed by title, so a repeated ensure finds the documents it made before."""
    rows = store.list_documents({'project_id': ROLE_PROJECT})
    return {row['title']: row for row in rows}


def ensure_role_documents(store: object, role: str, actor: str) -> dict:
    """Create the profile and memory documents for a role if they are missing. Returns their ids."""
    require(role.strip() != '', 'A role needs a name')
    existing = role_rows(store)
    for title, kind, content in (
        (profile_title(role), PROFILE_KIND, f'Profile for the {role} role.\n'),
        (memory_title(role), MEMORY_KIND, f'Memory for the {role} role.\n'),
    ):
        if title not in existing:
            data = {'project_id': ROLE_PROJECT, 'title': title, 'kind': kind, 'content': content}
            existing[title] = store.save_document(data, actor)
    return {'profile': existing[profile_title(role)]['id'], 'memory': existing[memory_title(role)]['id']}


def write_role_memory(store: object, role: str, content: str, actor: str) -> dict:
    """Replace a role's memory. Only the role itself may write it."""
    require(actor == role, 'Only the role can write its own memory', 403)
    memory = role_rows(store).get(memory_title(role))
    require(memory is not None, 'Ensure the role documents before writing its memory', 409)
    data = {
        'project_id': ROLE_PROJECT,
        'title': memory_title(role),
        'kind': MEMORY_KIND,
        'content': content,
        'version': memory['version'],
    }
    return store.save_document(data, actor, key=memory['id'])
