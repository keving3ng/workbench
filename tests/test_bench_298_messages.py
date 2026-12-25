import tempfile
import unittest
from pathlib import Path

from workbench import routes
from workbench.blockers import CAUSES, CONDITION_KINDS, OWNERS
from workbench.documents import KINDS
from workbench.errors import Problem
from workbench.planning import MILESTONE_STATES
from workbench.review_reasons import REVIEW_REASONS
from workbench.schedules import SCHEDULE_STATES
from workbench.statuses import NEW_TASK_STATES, STATES
from workbench.store import CANCELLATION_RESOLUTIONS, MODEL_COMPLEXITIES, PROJECT_STATUSES, Store
from workbench.work_categories import CATEGORIES
from workbench.work_types import WORK_TYPES

BAD = 'bogus'
MISSING = 'APP-99'
NEW_STATES = ', '.join(NEW_TASK_STATES)
TASK = {'project_id': 'app', 'title': 'T'}
UNKNOWN_BLOCKER = {'cause': 'dependency', 'reason': 'r', 'resolution': {'owner': 'agent', 'action': 'a',
                                                                       'task_id': MISSING}}
DISPATCH = {'machine': 'm', 'coordinator': 'c', 'model': 'm', 'effort': 'medium'}


class RefusalsNameTheBadValueBench298(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name) / 'workbench.db')
        self.store.save_project({'id': 'app', 'name': 'App'}, 'human')
        self.ticket = self.store.create_task({**TASK, 'work_type': 'proposal'}, 'human')
        self.milestone = self.store.save_milestone(TASK, 'human', human=True)
        self.document = self.store.save_document(
            {**TASK, 'task_id': self.ticket['id'], 'content': 'c', 'kind': 'proposal'}, 'human')

    def send(self, method: str, path: str, values: dict) -> object:
        is_read = method == 'GET'
        context = routes.RouteContext(
            store=self.store, actor='agent-a', query=values if is_read else {}, has_body=lambda: not is_read,
            read_body=lambda maximum=None: values)
        return routes.handle(method, ['api', *path.split('/')], context).data

    def refused(self, call: tuple[str, str, dict], status: int, named: tuple[str, ...]) -> None:
        with self.subTest(call=call):
            with self.assertRaises(Problem) as refused:
                self.send(*call)
            self.assertEqual(refused.exception.status, status)
            for text in named:
                self.assertIn(text, refused.exception.message)

    def check_references(self) -> None:
        for fields in ({'depends_on': [MISSING]}, {'parent_id': MISSING},
                       {'status': 'blocked', 'blocker': UNKNOWN_BLOCKER}):
            self.refused(('POST', 'tasks', {**TASK, **fields}), 404, (MISSING,))
            batch = {'project_id': 'app', 'tasks': [{'title': 'first'}, {'title': 'second', **fields}]}
            self.refused(('POST', 'tasks/batch', batch), 404, (MISSING, 'tasks[1] "second"'))
        for bad_item, named in (({}, ('tasks[1]', 'title is required')), (5, ('tasks[1]', 'must be an object')),
                                ({'title': 'second', 'status': BAD}, ('tasks[1] "second"', BAD, NEW_STATES))):
            batch = {'project_id': 'app', 'tasks': [{'title': 'first'}, bad_item]}
            self.refused(('POST', 'tasks/batch', batch), 400, named)

        self.refused(('POST', 'tasks', {**TASK, 'milestone_id': MISSING}), 404, (MISSING,))
        for collection in ('milestones', 'documents', 'schedules', 'artifacts'):
            self.refused(('GET', f'{collection}/{MISSING}', {}), 404, (MISSING,))

    def check_choices(self) -> None:
        change = {'version': self.ticket['version']}
        ticket, review = f"tasks/{self.ticket['id']}", f"documents/{self.document['id']}/reviews"
        submit = {'action': 'submit', 'version': self.document['version'], 'revision': 1}
        condition = {**UNKNOWN_BLOCKER, 'resolution': {'owner': 'agent', 'action': 'a', 'condition': {'kind': BAD}}}
        question = {'id': 'q', 'prompt': 'p', 'type': BAD, 'options': []}
        blocker = {**UNKNOWN_BLOCKER, 'cause': BAD}
        owner = {**UNKNOWN_BLOCKER, 'resolution': {'owner': BAD, 'action': 'a'}}
        for method, path, values, choices in (
            ('POST', 'tasks', {**TASK, 'status': BAD}, (NEW_STATES,)),
            ('POST', 'tasks', {**TASK, 'status': 'blocked', 'blocker': blocker}, CAUSES),
            ('POST', 'tasks', {**TASK, 'status': 'blocked', 'blocker': owner}, OWNERS),
            ('POST', 'tasks', {**TASK, 'status': 'blocked', 'blocker': condition}, CONDITION_KINDS),
            ('POST', 'tasks', {**TASK, 'work_type': BAD}, WORK_TYPES),
            ('POST', 'tasks', {**TASK, 'work_category': BAD}, (*CATEGORIES, 'null')),
            ('POST', 'tasks', {**TASK, 'model_selection': {'complexity': BAD}}, (*MODEL_COMPLEXITIES, 'null')),
            ('PATCH', ticket, {**change, 'status': 'cancelled', 'cancellation': {'resolution': BAD}},
             CANCELLATION_RESOLUTIONS),
            ('PATCH', ticket, {**change, 'status': 'review', 'result': 'r', 'review_reason': BAD}, REVIEW_REASONS),
            ('GET', ticket, {'events': BAD}, ('full', 'summary')),
            ('POST', f'{ticket}/dispatches', {**DISPATCH, 'effort': BAD}, ('medium',)),
            ('POST', f'{ticket}/dispatches', {**DISPATCH, 'phase': BAD}, ('planning', 'implementation')),
            ('POST', f'{ticket}/dispatches', {**DISPATCH, 'trigger': BAD}, ('auto', 'tap')),
            ('POST', f'{ticket}/dispatches', {**DISPATCH, 'outcome': BAD}, ('started', 'failed')),
            ('PATCH', 'projects/app', {'name': 'App', 'status': BAD}, PROJECT_STATUSES),
            ('GET', 'projects/app/context', {'sections': BAD}, ('documents', 'memories', 'milestones', 'tasks')),
            ('GET', 'search', {'q': 'T', 'kind': f'tasks,{BAD}'}, ('comments', 'documents', 'memory', 'tasks', 'all')),
            ('POST', 'schedules', {**TASK, 'daily_time': '09:00', 'work_type': BAD}, WORK_TYPES),
            ('POST', 'schedules', {**TASK, 'daily_time': '09:00', 'status': BAD}, SCHEDULE_STATES),
            ('POST', 'schedules', {**TASK, 'daily_time': '09:00', 'status': BAD, 'enabled': True}, SCHEDULE_STATES),
            ('POST', review, {**submit, 'decision': {'actions': [BAD]}}, ('approve', 'reject', 'request_changes')),
            ('POST', review, {**submit, 'decision': {'questions': [question]}}, ('single', 'multiple')),
            ('POST', 'documents', {**TASK, 'content': 'c', 'kind': BAD}, KINDS),
            ('POST', review, {'action': BAD}, ('submit', 'publish')),
            ('POST', 'claim-next', {'work_type': BAD}, WORK_TYPES),
            ('POST', 'tasks/next', {'work_type': BAD}, WORK_TYPES),
            ('GET', 'audit', {'event_type': BAD}, ('dispatch', 'delivery', 'schedule')),
            ('GET', 'schedules', {'status': BAD}, ('enabled', 'paused', 'all')),
            ('GET', 'tasks', {'status': BAD}, (*STATES, 'active', 'all')),
            ('GET', 'tasks', {'sort_by': BAD}, ('priority', 'updated')),
            ('GET', 'tasks', {'work_type': BAD}, WORK_TYPES),
            ('GET', 'tasks/ready-queue', {'work_type': BAD}, WORK_TYPES),
            ('GET', 'documents', {'status': BAD}, ('in_review', 'published', 'answered')),
            ('GET', 'documents', {'kind': BAD}, KINDS),
            ('GET', 'documents', {'work_type': BAD}, WORK_TYPES),
            ('GET', 'milestones', {'status': BAD}, MILESTONE_STATES),
        ):
            self.refused((method, path, values), 400, (BAD, *choices))

    def check_reference_filters(self) -> None:
        for path, field, known in (
            ('documents', 'task_id', self.ticket['id']),
            ('tasks', 'parent_id', self.ticket['id']),
            ('tasks', 'milestone_id', self.milestone['id']),
            ('tasks/ready-queue', 'milestone_id', self.milestone['id']),
        ):
            self.refused(('GET', path, {field: MISSING}), 400, (field, MISSING))
            with self.subTest(path=path, known=known):
                self.assertIn('items', self.send('GET', path, {field: known.lower()}))

    def test_bench_298_refusals_name_the_bad_value_and_the_valid_choices(self) -> None:
        self.check_references()
        self.check_choices()
        self.check_reference_filters()
        for path, values in (('tasks', {'status': 'backlog'}), ('tasks', {'status': 'active'}),
                             ('documents', {'status': 'draft', 'kind': 'proposal', 'work_type': 'proposal'}),
                             ('milestones', {'status': 'planned'}), ('schedules', {'status': 'all'})):
            with self.subTest(valid=values):
                self.assertIn('items', self.send('GET', path, values))


if __name__ == '__main__':
    unittest.main()
