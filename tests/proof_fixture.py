import unittest


def good_proof(sha: str) -> str:
    return (f"## Proof\nchange: {sha} on main, pushed to origin/main\nslop: check PASS\ntests: `npm test` exit 0\n"
            "red/green: n/a: not a fix\nui: n/a: no UI change\nlive: n/a: not a runtime change\n"
            "not verified: n/a: nothing outstanding")


def finished_wait(test: 'unittest.TestCase', sha: str, proof_sha: str, open_check: bool = False,
                  labels: list[str] | None = None) -> dict:
    proof = good_proof(proof_sha)
    condition = dict(kind='finished_live', project='app', commit=sha, proof=proof, open_check=open_check)
    task = test.blocked(resolution={'owner': 'agent', 'action': 'Ships', 'condition': condition})
    if labels:
        test.store.update_task(task['id'], {'version': task['version'], 'labels': labels}, 'agent', '')
    return test.store.detail(task['id'])


def release_and_reevaluate(store: object, commit: str) -> None:
    release = {'commit_sha': commit, 'release_id': commit, 'covers': [commit]}
    store.record_live_release('app', release, 'claude-mac', human=True)
    with store.transaction() as db:
        store.reevaluate_reviews_in(db, 'test')
