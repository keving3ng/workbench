import json
import unittest

FINDING = {'by': 'bullpen-release', 'labels': ['release-finding']}


def good_proof(sha: str) -> str:
    return (f"## Proof\nchange: {sha} on main, pushed to origin/main\nslop: check PASS\ntests: `npm test` exit 0\n"
            "red/green: n/a: not a fix\nui: n/a: no UI change\nlive: n/a: not a runtime change\n"
            "not verified: n/a: nothing outstanding")


def finished_wait(test: 'unittest.TestCase', sha: str, proof_sha: str, **flags: object) -> dict:
    proof = good_proof(proof_sha).replace('exit 0', 'exit 1' if flags.get('failing') else 'exit 0')
    home = flags.get('home', 'app')
    if home != 'app':
        test.store.save_project({'id': home, 'name': home}, 'human')
    condition = dict(kind='finished_live', project=flags.get('project', home), commit=sha, proof=proof,
                     open_check=flags.get('open_check', False))
    resolution = {'owner': 'agent', 'action': 'Ships', 'condition': condition}
    if flags.get('named_open'):
        resolution['task_id'] = test.store.create_task({'project_id': 'app', 'title': 'Named'}, 'agent')['id']
    if flags.get('after'):
        resolution['task_id'] = flags['after']
    route = flags.get('route', 'release')
    blocker = test.blocker(resolution=resolution)
    if route in ('unclaimed', 'human'):
        task = test.store.create_task({'project_id': home, 'title': 'Work', 'status': 'blocked', 'blocker': blocker},
                                      'agent' if route == 'unclaimed' else 'human')
    else:
        creator = flags.get('by', 'agent')
        task = test.store.create_task({'project_id': home, 'title': 'Work'}, creator, authenticated='by' in flags)
        claimed = test.store.claim({}, 'agent', task['id'])
        if route == 'update':
            change = {'version': claimed['version'], 'status': 'blocked', 'blocker': blocker}
            task = test.store.update_task(task['id'], change, 'agent', claimed['claim_token'])
        else:
            release = {'to_status': 'blocked', 'blocker': blocker}
            task = test.store.claim(release, 'agent', task['id'], claimed['claim_token'], 'release')
    if flags.get('named_open'):
        test.store.update_task(task['id'], {'version': task['version'], 'depends_on': []}, 'agent', '')
    if flags.get('cancelled_prerequisite'):
        prerequisite = test.store.create_task({'project_id': 'app', 'title': 'Dropped'}, 'agent')
        test.store.update_task(prerequisite['id'], {'version': prerequisite['version'], 'status': 'cancelled',
                               'cancellation': {'resolution': 'wont_do', 'reason': 'Dropped'}}, 'human', '')
        test.store.update_task(task['id'], {'version': task['version'], 'depends_on': [prerequisite['id']]},
                               'agent', '')
    if flags.get('labels'):
        test.store.update_task(task['id'], {'version': task['version'], 'labels': flags['labels']}, 'agent', '')
    if flags.get('kevin'):
        with test.store.transaction() as db:
            test.store.event(db, task['id'], home, 'review_decided', 'human', '{}')
    return test.store.detail(task['id'])


def release_and_reevaluate(store: object, commit: str, project: str = 'app') -> None:
    release = {'commit_sha': commit, 'release_id': commit, 'covers': [commit]}
    store.record_live_release(project, release, 'claude-mac', human=True)
    with store.transaction() as db:
        store.reevaluate_reviews_in(db, 'test')


def finished_wait_then_released(test: 'unittest.TestCase', sha: str, proof_sha: str, **flags: object) -> dict:
    task = finished_wait(test, sha, proof_sha, **flags)
    release_and_reevaluate(test.store, sha, flags.get('project', flags.get('home', 'app')))
    return test.store.detail(task['id'])


def close_record(store: object, key: str, project: str = 'app') -> tuple:
    task = store.detail(key)
    auto_done = [(e['actor'], json.loads(e['body'])['via']) for e in task['events'] if e['kind'] == 'auto_done']
    listed = key in [item['task_id'] for item in store.recently_auto_done(project)]
    with store.connect() as db:
        return task['status'], auto_done, listed, store.review_submitter(db, key)
