import itertools
import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.finishing_fixture import ROUTES, SPOILERS, Spoil, drive, without_a_checkpoint_per_call
from workbench.store import Store

STATUS_WRITES = Path(__file__).resolve().parents[1] / 'scripts' / 'status_writes.json'
CELL = re.compile(r'\A(enforced|(not enforced|cannot arise): \S.*)\Z')
CANNOT_ARISE = 'cannot arise: '
RULES = ('no Proof block', 'Proof shows failing tests', 'held label', "Kevin's hold", "awaits Kevin's decision",
         'open question', 'sent back', 'open subticket', 'unfinished dependency', 'commit not live',
         'release not healthy')
ENFORCED = 'enforced'
E = ENFORCED
LINES_ONLY = 'not enforced: only the presence of the Proof lines is checked, not what they say'
NOT_COMPARED = 'not enforced: the Proof commit is never compared with the live releases'
NOT_READ = 'not enforced: delivery records are not read'
KEVIN = "not enforced: Kevin's own approval finishes it whatever the Proof, labels, history or releases say"
HIS_ANSWER = 'cannot arise: his approval is the answer the ticket waits for'
DOCUMENT = ('not enforced: an investigation closes when its document is submitted; Proof, releases and delivery '
            'records are not read')
CONFIRMED = "not enforced: the release job's confirmation closes it; the Proof block and delivery records are not read"
OWN_PROOF = ('not enforced: it takes its own proof (commit, live note, a passing review by another agent) and does '
             'not read the Proof block')
HELD_BY_DESIGN = ("not enforced: it is the route that closes needs-kevin and security tickets; only hold and on-hold "
                  "wait for Kevin's reported answer")
DELIVERY_COUNTS = 'not enforced: a healthy default-branch delivery on the ticket stands in for a release record'
RELEASE_COUNTS = 'not enforced: a live release record is accepted without reading the newer unhealthy delivery'
CANCELLED = 'not enforced: cancelling drops the work, so Proof, dependencies and releases are not read'
NOT_PARKED = 'cannot arise: a ticket in a decision review is not parked waiting for a release'
NEW = 'cannot arise: a ticket that does not exist yet has no hold, review, question, history, subticket or delivery'
BORN_DONE = (E, LINES_ONLY, E, NEW, NEW, NEW, NEW, NEW, E, NOT_COMPARED, NEW)
TABLE = {
    'update_task': (E, LINES_ONLY, E, E, E, E, E, E, E, NOT_COMPARED, NOT_READ),
    'update_task: submit for review': (E, E, E, E, E, E, E, E, E, NOT_COMPARED, E),
    'next_task': (E, LINES_ONLY, E, E, E, E, E, E, E, NOT_COMPARED, NOT_READ),
    'review_task': (KEVIN, KEVIN, KEVIN, E, HIS_ANSWER, E, KEVIN, E, E, KEVIN, KEVIN),
    'submit_document': (DOCUMENT, DOCUMENT, E, E, E, E, E, E, E, DOCUMENT, DOCUMENT),
    'reevaluate_reviews': (E, E, E, E, E, E, E, E, E, NOT_COMPARED, E),
    'confirmed_release': (CONFIRMED, CONFIRMED, E, E, NOT_PARKED, E, E, E, E, E, CONFIRMED),
    'release_wait': (E, E, E, E, NOT_PARKED, E, E, E, E, E, E),
    'update_task: cancel': (CANCELLED, CANCELLED, E, E, E, E, E, E, CANCELLED, CANCELLED, CANCELLED),
    'agent_close': (OWN_PROOF, OWN_PROOF, HELD_BY_DESIGN, E, E, E, E, E, E, DELIVERY_COUNTS, RELEASE_COUNTS),
    'create_task': BORN_DONE,
    'batch_create_tasks': BORN_DONE,
}


class FinishingRoutesBench422(unittest.TestCase):
    def test_bench_415_each_route_that_finishes_a_ticket_answers_each_rule_as_the_table_says(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store, projects = Store(Path(folder.name) / 'db.sqlite'), (f'p{number}' for number in itertools.count())
        self.addCleanup(without_a_checkpoint_per_call(store).close)
        listed = {site.get('finishes') for site in json.loads(STATUS_WRITES.read_text(encoding='utf-8')).values()}
        self.assertLessEqual(listed - {None}, set(TABLE), 'a finishing route in status_writes.json has no row')
        self.assertEqual((set(TABLE), RULES), (set(ROUTES), tuple(SPOILERS)))
        for route in TABLE:
            with self.subTest(route=route, rule='none broken'):
                self.assertTrue(drive(store, next(projects), route, Spoil()).finished())
        cells = [(route, rule, cell) for route, row in TABLE.items() for rule, cell in zip(RULES, row, strict=True)]
        for route, rule, cell in cells:
            with self.subTest(route=route, rule=rule):
                self.assertRegex(cell, CELL)
                if not cell.startswith(CANNOT_ARISE):
                    case = drive(store, next(projects), route, SPOILERS[rule])
                    self.assertEqual(case.finished(), cell != ENFORCED, case.refusals)
