import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from tests.proof_fixture import good_proof
from workbench.agent_close import CLOSER_AGENTS
from workbench.confirmed_close import RELEASE_JOB_AGENT
from workbench.errors import Problem
from workbench.store import Store

SHA, OTHER_SHA = 'abc1234', 'fff9999'
TITLE = 'Work'
PROOF = good_proof(SHA).replace('n/a: not a runtime change', 'release r1, /readyz returned 200')
NO_PROOF = 'Done, see PR.'
FAILING_PROOF = PROOF.replace('exit 0', 'exit 1')
CLOSER = sorted(CLOSER_AGENTS)[0]
DECISION = {'status': 'review', 'result': PROOF, 'review_reason': 'decision', 'reason': 'Ship it?'}
QUESTION = {'what': 'Ship it?', 'why': 'Ready', 'recommendation': 'Yes', 'kind': 'hands_on',
            'options': [{'label': 'Yes'}, {'label': 'Later'}]}
FINDINGS = {'title': 'Findings', 'content': 'Found', 'kind': 'research'}
REVIEW = {'reviewer': 'opus-review', 'verdict': 'pass', 'reference': 'ticket comment 1', 'commit': SHA}


def nothing(_case: 'Case') -> None:
    return None


@dataclass(frozen=True)
class Spoil:
    acts_before_the_ticket_exists: bool = False
    result: str = PROOF
    live: bool = True
    born: Callable[['Case'], dict] = lambda _case: {}
    early: Callable[['Case'], None] = nothing
    claimed: Callable[['Case'], None] = nothing
    late: Callable[['Case'], None] = nothing


@dataclass
class Case:
    store: Store
    project: str
    spoil: Spoil
    fields: dict = field(default_factory=dict)
    key: str = ''
    token: str = ''
    refusals: list[str] = field(default_factory=list)

    def task(self) -> dict:
        return self.store.detail(self.key)

    def update(self, actor: str = 'agent', token: str = '', **change: object) -> dict:
        return self.store.update_task(self.key, {'version': self.task()['version'], **change}, actor, token)

    def held_token(self) -> str:
        return self.token if self.task()['status'] == 'in_progress' else ''

    def deliver(self, health: str) -> None:
        receipt = {'commit_sha': SHA, 'branch': 'main', 'health_status': health}
        self.store.record_delivery(self.key, receipt, 'agent', human=True)

    def begin(self, **fields: object) -> None:
        self.key = self.store.create_task({**self.fields, **fields}, 'filer', authenticated=True)['id']
        self.apply(self.spoil.early)
        self.token = self.store.claim({}, 'agent', self.key)['claim_token']
        self.deliver('healthy')
        self.update(token=self.token, result=self.spoil.result)
        self.apply(self.spoil.claimed)

    def apply(self, spoiler: Callable[['Case'], None]) -> None:
        try:
            spoiler(self)
        except Problem as failed:
            raise RuntimeError(f'The spoiler could not be applied: {failed.message}') from failed

    def let_go(self, **release: object) -> None:
        self.store.claim(release, 'agent', self.key, self.token, 'release')

    def keep_result_in_review(self) -> None:
        if self.spoil.result != PROOF:
            self.update('human', status='review', result=self.spoil.result)

    def wait_for_release(self, **condition: object) -> None:
        waits = {'kind': 'commit_live', 'project': self.project, 'commit': SHA, **condition}
        blocker = {'cause': 'dependency', 'reason': 'Waiting for the release',
                   'resolution': {'owner': 'agent', 'action': 'Wait for the release', 'condition': waits}}
        self.let_go(to_status='blocked', blocker=blocker)

    def release(self, **named: object) -> None:
        commit = SHA if self.spoil.live else OTHER_SHA
        release = {'commit_sha': commit, 'release_id': 'r1', 'covers': [commit]}
        if named:
            asked = {name: self.task()[name] for name in ('title', 'description', 'acceptance', 'work_type', 'labels')}
            release['confirmed'] = {self.key: {'commits': [commit], 'asked': asked}}
            self.store.record_live_release(self.project, release, RELEASE_JOB_AGENT, False, RELEASE_JOB_AGENT)
        else:
            self.store.record_live_release(self.project, release, CLOSER, human=True)

    def go_live(self) -> None:
        if self.spoil.live:
            self.release()

    def finished(self) -> bool:
        closed = [task for status in ('done', 'cancelled')
                  for task in self.store.listing({'project_id': self.project, 'status': status})]
        return any(TITLE in task['title'] for task in closed if task['id'] == self.key or not self.key)


def update_done(case: Case) -> None:
    case.go_live()
    if case.task()['status'] == 'review':
        case.update(status='done')
    else:
        case.update(token=case.token, status='done', result=case.spoil.result)


def next_task(case: Case) -> None:
    case.go_live()
    current = {'id': case.key, 'version': case.task()['version'], 'claim_token': case.token,
               'result': case.spoil.result}
    case.store.next_task({'complete_current': current}, 'agent')


def approve(case: Case) -> None:
    case.go_live()
    case.store.review_task(case.key, {'action': 'approve', 'version': case.task()['version']}, 'human', human=True)


def submit_document(case: Case) -> None:
    token = case.held_token()
    doc = case.store.save_document({**FINDINGS, 'project_id': case.project, 'task_id': case.key}, 'agent', None, token)
    submit = {'action': 'submit', 'revision': doc['revision'], 'version': doc['version']}
    case.store.review_document(doc['id'], submit, 'agent', token)


def reevaluate(case: Case) -> None:
    case.go_live()
    case.store.reevaluate_reviews('sweep')


def cancel(case: Case) -> None:
    case.go_live()
    case.update(token=case.held_token(), status='cancelled',
                cancellation={'resolution': 'wont_do', 'reason': 'Not needed'})


def agent_close(case: Case) -> None:
    case.go_live()
    close = {'version': case.task()['version'], 'outcome': 'done',
             'proof': {'commit': SHA, 'live': 'release r1', 'review': REVIEW}}
    case.store.agent_close(case.key, close, CLOSER, CLOSER)


def born_done(case: Case) -> dict:
    case.go_live()
    return {**case.fields, 'status': 'done', 'result': case.spoil.result}


def park_for_close(case: Case) -> None:
    case.begin()
    case.let_go()


def park_for_review(case: Case) -> None:
    case.begin()
    case.update(token=case.token, **DECISION)
    case.keep_result_in_review()


def park_for_sweep(case: Case) -> None:
    case.begin()
    case.let_go()
    case.update('human', status='review', result=PROOF)
    case.keep_result_in_review()


def park_for_confirmation(case: Case) -> None:
    case.begin()
    case.wait_for_release()


def park_until_live(case: Case) -> None:
    case.begin()
    case.wait_for_release(kind='finished_live', proof=case.spoil.result, open_check=False)


ROUTES = {
    'update_task': (Case.begin, update_done),
    'update_task: submit for review': (Case.begin, lambda case: case.update(
        token=case.held_token(), status='review', result=case.spoil.result)),
    'next_task': (Case.begin, next_task),
    'review_task': (park_for_review, approve),
    'submit_document': (lambda case: case.begin(title=f'Investigate: {TITLE}'), submit_document),
    'reevaluate_reviews': (park_for_sweep, reevaluate),
    'confirmed_release': (park_for_confirmation, lambda case: case.release(confirmed=True)),
    'release_wait': (park_until_live, Case.release),
    'agent_close': (park_for_close, agent_close),
    'update_task: cancel': (Case.begin, cancel),
    'create_task': (nothing, lambda case: case.store.create_task(born_done(case), 'agent')),
    'batch_create_tasks': (nothing, lambda case: case.store.batch_create_tasks({'tasks': [born_done(case)]}, 'agent')),
}


def sent_back(case: Case) -> None:
    case.token = case.store.claim({}, 'agent', case.key)['claim_token']
    case.update(token=case.token, **DECISION)
    decision = {'action': 'request_changes', 'feedback': 'Not yet', 'version': case.task()['version']}
    case.store.review_task(case.key, decision, 'human', human=True)


def finished_prerequisite(case: Case) -> dict:
    finished = {'project_id': case.project, 'title': 'First', 'status': 'done', 'result': PROOF}
    return {'depends_on': [case.store.create_task(finished, 'human')['id']]}


def reopen_prerequisite(case: Case) -> None:
    first = case.fields['depends_on'][0]
    case.store.update_task(first, {'version': case.store.detail(first)['version'], 'status': 'ready'}, 'human', '')


def ask_kevin(case: Case) -> None:
    case.store.file_question({**QUESTION, 'task_id': case.key}, 'agent', 'tok-a', 'agent', case.token)


SPOILERS = {
    'no Proof block': Spoil(result=NO_PROOF),
    'Proof shows failing tests': Spoil(result=FAILING_PROOF),
    'held label': Spoil(born=lambda _case: {'labels': ['needs-kevin']}),
    "Kevin's hold": Spoil(late=lambda case: case.store.place_kevin_hold({'task_id': case.key, 'reason': 'Stop'},
                                                                         'human')),
    "awaits Kevin's decision": Spoil(claimed=lambda case: case.update(token=case.token, **DECISION)),
    'open question': Spoil(claimed=ask_kevin),
    'sent back': Spoil(early=sent_back),
    'open subticket': Spoil(late=lambda case: case.store.create_task(
        {'project_id': case.project, 'title': 'Child', 'parent_id': case.key}, 'agent', case.held_token())),
    'unfinished dependency': Spoil(
        acts_before_the_ticket_exists=True, born=finished_prerequisite, late=reopen_prerequisite),
    'commit not live': Spoil(live=False),
    'release not healthy': Spoil(late=lambda case: case.deliver('unhealthy')),
}


def without_a_checkpoint_per_call(store: Store) -> sqlite3.Connection:
    return store.connect()


def drive(store: Store, project: str, route: str, spoil: Spoil) -> Case:
    store.save_project({'id': project, 'name': project, 'require_proof': True}, 'human')
    case = Case(store, project, spoil)
    case.fields = {'project_id': project, 'title': TITLE, 'status': 'ready', **spoil.born(case)}
    park, fire = ROUTES[route]
    acts = (spoil.early, spoil.claimed, spoil.late) != (nothing, nothing, nothing)
    if park is nothing and acts and not spoil.acts_before_the_ticket_exists:
        raise ValueError(f'{route} has no ticket for this spoiler to act on: the cell cannot arise')
    for step in (park, lambda case: case.apply(spoil.late), fire):
        try:
            step(case)
        except Problem as refusal:
            case.refusals.append(refusal.message)
    return case
