import unittest


def good_proof(sha: str) -> str:
    return (f"## Proof\nchange: {sha} on main, pushed to origin/main\nslop: check PASS\ntests: `npm test` exit 0\n"
            "red/green: n/a: not a fix\nui: n/a: no UI change\nlive: n/a: not a runtime change\n"
            "not verified: n/a: nothing outstanding")


def finished_wait(test: 'unittest.TestCase', sha: str, proof_sha: str, **flags: object) -> dict:
    condition = dict(kind='finished_live', project='app', commit=sha, proof=good_proof(proof_sha),
                     open_check=flags.get('open_check', False))
    resolution = {'owner': 'agent', 'action': 'Ships', 'condition': condition}
    if flags.get('named_open'):
        resolution['task_id'] = test.store.create_task({'project_id': 'app', 'title': 'Named'}, 'agent')['id']
    task = test.blocked(resolution=resolution)
    if flags.get('named_open'):
        test.store.update_task(task['id'], {'version': task['version'], 'depends_on': []}, 'agent', '')
    if flags.get('labels'):
        test.store.update_task(task['id'], {'version': task['version'], 'labels': flags['labels']}, 'agent', '')
    return test.store.detail(task['id'])


def release_and_reevaluate(store: object, commit: str) -> None:
    release = {'commit_sha': commit, 'release_id': commit, 'covers': [commit]}
    store.record_live_release('app', release, 'claude-mac', human=True)
    with store.transaction() as db:
        store.reevaluate_reviews_in(db, 'test')


def finished_wait_then_released(test: 'unittest.TestCase', sha: str, proof_sha: str, **flags: object) -> dict:
    task = finished_wait(test, sha, proof_sha, **flags)
    release_and_reevaluate(test.store, sha)
    return test.store.detail(task['id'])
