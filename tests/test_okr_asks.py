import tempfile
import unittest
from pathlib import Path
from unittest import mock

import asks_fixture as made
import test_http

from scripts.mac_asks import rows_not_stored, rows_to_post


class AsksOfKevinBench339(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def patch(self, key: str, day: int, change: dict) -> None:
        version = self.call('GET', f'/api/tasks/{key}')[2]['version']
        status, _, body = self.call('PATCH', f'/api/tasks/{key}', {'version': version, **change})
        self.assertEqual(status, 200, body)
        with self.server.store.transaction() as db:
            db.execute('UPDATE events SET created_at=? WHERE id=(SELECT MAX(id) FROM events WHERE task_id=?)',
                       (made.stamp(day), key))

    def blocked_ticket(self, resolution: dict) -> str:
        key = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'work'})[2]['id']
        self.patch(key, 20, made.blocked(resolution))
        return key

    def test_each_ask_counts_once_and_sources_and_categories_both_add_up_to_the_total(self) -> None:
        self.enterContext(mock.patch('workbench.store.refuse_agent_kevin_blocker'))
        store = self.server.store
        self.call('POST', '/api/projects', {'id': 'app', 'name': 'App'})
        keys = [self.blocked_ticket(resolution) for resolution in made.STEPS]
        self.patch(keys[0], 21, {'status': 'ready'})
        self.patch(keys[0], 22, made.blocked(made.STEPS[0]))
        waiting = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'pick'})[2]['id']
        question = {'status': 'review', 'result': 'Two ways', 'review_reason': 'decision', 'reason': 'Which one?'}
        self.patch(waiting, 21, question)
        closed = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'closed by itself'})[2]['id']
        self.patch(closed, 21, question)
        released = self.call('POST', '/api/tasks', {'project_id': 'app', 'title': 'live, needs closing'})[2]['id']
        with store.transaction() as db:
            db.executemany('INSERT INTO events(task_id,kind,actor,body,created_at) VALUES(?,?,?,?,?)', [
                (closed, 'auto_done', 'x', '', made.stamp(21)),
                (released, 'updated', 'x', '{"status": "review", "via": "release"}', made.stamp(21))])
        self.patch(closed, 22, {'labels': ['later']})
        quiet = {source: [] for source in ('bullpen', 'keg_stamper', 'mac_prompts')}
        by_day = {20: {**quiet, 'leon': [made.ask('approval', keys[1])], 'threads': [made.ask('decision', keys[1])]},
                  21: {**quiet, 'leon': [], 'threads': [made.ask('decision'), made.ask('decision')]},
                  22: {**quiet, 'leon': [made.ask('closing')], 'threads': None}}
        rows = [made.raw_row(source, day, asks) for day, posted in by_day.items() for source, asks in posted.items()]
        store.write_okr_history({'rows': rows})
        for asks in made.BROKEN_ASKS:
            row = {**made.raw_row('leon', 19, []), 'value': 1, 'detail': {'asks': asks}}
            self.assertEqual(self.call('POST', '/api/okr/history', {'rows': [row]})[0], 400, asks)
        store.write_okr_history({'rows': [made.raw_row('leon', 19, [made.ask('decision')])]}, made.stamp(19))
        with store.transaction() as db:
            made.store_broken_row(db, 'asks_raw_bullpen', '2026-12-19')
        daily = {row['day']: row for row in store.asks_of_kevin(made.NOW.timestamp())['daily']}
        full, twice, partial, unposted = (daily[f'2026-12-{day}'] for day in (20, 21, 22, 19))
        self.assertEqual(full['sources'], {'leon': 1, 'bullpen': 0, 'keg_stamper': 0, 'threads': 0, 'mac_prompts': 0,
                                           'tickets': 4})
        self.assertEqual(full['categories'], {'decision': 1, 'approval': 1, 'manual_step': 2, 'permission': 0,
                                              'closing': 1})
        self.assertEqual((full['total'], twice['total'], twice['categories']['closing']), (5, 4, 1))
        self.assertEqual(twice['sources']['threads'], 2)
        self.assertEqual((partial['total'], partial['missing'], partial['categories']['closing']),
                         (None, ['threads'], None))
        self.assertEqual((partial['sources']['leon'], partial['sources']['tickets']), (1, 0))
        self.assertEqual({unposted['sources'][source] for source in ('leon', 'bullpen', 'threads')}, {None},
                         'a day still running, a broken row and no row are all not measured')
        status, _, report = self.call('GET', '/api/okr/asks-of-kevin')
        self.assertEqual((status, list(report['not_measured'])), (200, ['project_chat']))
        live = self.call('GET', '/api/okr/history?metric=asks_from_tickets')[2]
        self.assertEqual([row['value'] for row in live], [day['sources']['tickets'] for day in report['daily']])

    def test_the_mac_script_counts_thread_asks_and_prompts_that_reached_kevin(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            transcripts, logs = made.write_mac_files(Path(folder))
            rows = rows_to_post(made.NOW, transcripts, logs)
            (transcripts / 'one' / 'b.jsonl').write_text(made.message(20, 'x', 'Should I stop?')[:-9] + '\n')
            self.assertEqual(rows_to_post(made.NOW, transcripts, logs), rows, 'BENCH-379: a bad line is skipped')
        found = {(row['metric'], row['day'][-2:]): row for row in rows if row['value']}
        self.assertEqual({key: row['value'] for key, row in found.items()}, {
            ('asks_raw_threads', '20'): 1, ('asks_raw_threads', '21'): 2, ('asks_raw_threads', '22'): 1,
            ('asks_raw_mac_prompts', '21'): 2})
        self.assertEqual(found['asks_raw_threads', '20']['detail']['asks'], [made.ask('approval', 'APP-7')])
        self.assertEqual({ask['category'] for ask in found['asks_raw_threads', '21']['detail']['asks']},
                         {'manual_step', 'decision'})
        self.assertEqual(found['asks_raw_mac_prompts', '21']['detail']['not_clicked_on_the_mac'], 1)
        self.assertEqual(min(row['day'] for row in rows), '2026-12-20', 'days before the first record are not zero')
        self.assertEqual(rows_not_stored(rows[:2], {'asks_raw_threads': {rows[0]['day']}}), rows[1:2])
