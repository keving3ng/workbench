import sqlite3
import tempfile
import unittest
from pathlib import Path

import spend_fixture as made
import test_http
from session_fixture import signed_in
from test_usage_rows import usage

from scripts.mac_spend import spend_body
from scripts.mac_ticket_usage import ticket_rows
from scripts.mac_tool_times import tool_weeks
from workbench.auth import AuthStore
from workbench.errors import Problem
from workbench.spend import TOKEN_COLUMNS
from workbench.store import Store


class SpendBench366(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def record(self, *rows: dict, now: float = made.NOW) -> int:
        return self.server.store.record_spend_rows({'rows': list(rows)}, now=now)

    def days(self, now: float = made.NOW) -> dict:
        return {period['start']: period for period in self.server.store.spend(now)['periods']['day']}

    def bearer(self, agent: str, scope: str = 'exact') -> dict:
        token = AuthStore(self.server.store).mint_token({'agent': agent, 'scope': scope}, 'kevin')['token']
        return {'Authorization': f'Bearer {token}'}

    def test_list_prices_and_an_unknown_model_leaves_its_day_incomplete_not_free(self) -> None:
        bullpen = usage(recorded_at='2026-12-02T03:00:00Z', estimated_cost_usd=0.42)
        self.server.store.record_usage_row(bullpen, 'bullpen', now=made.NOW)
        haiku, sonnet, unknown = 'claude-haiku-5-5', 'claude-sonnet-5-6', 'claude-opus-5-7'
        self.record(
            made.row('2026-12-01', 'gpt-6-luna', 'mac_codex'),
            made.row('2026-12-20', sonnet, web_searches=3, **made.EVERY_KIND),
            made.row('2026-12-21', sonnet, fast=True, web_searches=3, **made.EVERY_KIND),
            made.row('2026-12-22', haiku, **made.IN_AND_OUT),
            made.row('2026-12-23', haiku, prompt_band=1, **made.IN_AND_OUT),
            made.row('2026-12-24', sonnet, **made.IN_AND_OUT), made.row('2026-12-24', unknown, **made.IN_AND_OUT),
            made.row('2026-12-25', unknown, **made.IN_AND_OUT))
        days = self.days()
        for day, usd in (('12-01', .42), ('12-20', 18.63), ('12-21', 37.23), ('12-22', .6), ('12-23', 3.0)):
            with self.subTest(day):
                period = days[f'2026-{day}']
                self.assertEqual((period['equivalent_usd'], period['complete']), (usd, True), period['gaps'])
        for day, usd in (('24', 12.0), ('25', None)):
            with self.subTest(day):
                period = days[f'2026-12-{day}']
                self.assertEqual((period['equivalent_usd'], period['complete'], len(period['gaps'])), (usd, False, 1))
                self.assertNotIn(unknown, period['by_model'])

    def test_a_rerun_never_lowers_a_stored_day(self) -> None:
        for tokens_in, tokens_out, paid in ((100, 10, 2.0), (40, 30, 1.0), (0, 0, None)):
            self.record(made.row('2026-12-20', 'moonshot/kimi', 'openrouter', input_tokens=tokens_in,
                                 output_tokens=tokens_out, paid_usd=paid))
        day = self.days()['2026-12-20']
        self.assertEqual((day['tokens']['input'], day['tokens']['output']), (100, 30))
        self.assertIn({'name': 'OpenRouter', 'usd': 2.0}, day['paid'])

    def test_bench_366_a_day_reported_before_it_ended_is_not_complete(self) -> None:
        for reported, complete in (('2026-12-27T01:15:00+00:00', False), ('2026-12-28T01:15:00+00:00', True)):
            with self.subTest(reported):
                sent = made.row('2026-12-26', 'claude-sonnet-5-6', **made.IN_AND_OUT)
                self.record(sent, now=made.at(reported))
                day = self.days(made.NEXT_NOON)['2026-12-26']
                gaps = [gap for gap in day['gaps'] if gap.startswith('Claude on your Mac')]
                self.assertEqual(not gaps, complete, day['gaps'])

    def test_only_the_macs_exact_token_writes_and_a_cap_breach_files_one_ask(self) -> None:
        body = {'rows': [made.row('2026-12-20', 'claude-sonnet-5-6')]}
        mac = {'X-Agent': 'claude-mac', **self.bearer('claude-mac')}
        cases = (
            ('no token', {'X-Agent': 'claude-mac'}, 401),
            ('other agent', {'X-Agent': 'bullpen', **self.bearer('bullpen')}, 403),
            ('prefix token claiming the Mac', {'X-Agent': 'claude-mac', **self.bearer('claude', 'prefix')}, 403),
            ('signed in', signed_in(self.server), 403), ('the Mac', mac, 201))
        for path, sent in (('spend-usage', body), ('tool-times', {'weeks': [made.SECOND_TOOL_WEEK]})):
            for name, headers, status in cases:
                with self.subTest(name, path=path):
                    self.assertEqual(self.call('POST', f'/api/okr/{path}', sent, auth=False, extra=headers)[0], status)
        self.assertEqual(self.call('GET', '/api/okr/spend', auth=False)[0], 401)
        self.assertEqual(self.call('GET', '/api/okr/spend', auth=False, extra=mac)[0], 200)
        store, cap = self.server.store, {'metric': 'list_price', 'period': 'day', 'limit_usd': 1.0}
        self.assertEqual(store.usage_caps(made.NOW)['status'], 'not set')
        other = {'X-Agent': 'bullpen', **self.bearer('bullpen')}
        self.assertEqual(self.call('POST', '/api/usage-caps', cap, auth=False, extra=other)[0], 403)
        store.set_usage_cap(cap, 'human', now=made.NOW)
        for tokens in (made.MILLION, 2 * made.MILLION):
            self.record(made.row('2026-12-27', 'claude-sonnet-5-6', input_tokens=tokens))
        store.set_usage_cap(cap, 'human', now=made.NOW)
        [ask] = store.list_open_asks(human=True)
        self.assertIn('day cap of $1.00', ask['body']['what'])
        self.assertIn('Claude on your Mac', ask['body']['why'])
        self.assertEqual(store.set_usage_cap({**cap, 'limit_usd': None}, 'human', now=made.NOW)['status'], 'not set')
        self.server.store.record_tool_weeks({'weeks': [{**made.SECOND_TOOL_WEEK, 'calls': 1, 'kinds': {}}]})
        status, _, report = self.call('GET', '/api/okr/spend', auth=False, extra=mac)
        self.assertEqual((status, report['tool_weeks']), (200, [made.SECOND_TOOL_WEEK]))

    def test_future_and_old_days_are_refused_by_the_toronto_date(self) -> None:
        cases = (
            ('2026-12-27', '2026-12-28T04:59:00+00:00', True), ('2026-12-28', '2026-12-28T04:59:00+00:00', False),
            ('2026-12-28', '2026-12-28T05:00:00+00:00', True), ('2026-01-01', '2026-12-27T17:00:00+00:00', True),
            ('2025-12-31', '2026-12-27T17:00:00+00:00', False), ('20261220', '2026-12-27T17:00:00+00:00', False))
        for day, moment, accepted in cases:
            with self.subTest(day=day, moment=moment):
                sent, now = made.row(day, 'claude-sonnet-5-6'), made.at(moment)
                if accepted:
                    self.assertEqual(self.record(sent, now=now), 1)
                    continue
                with self.assertRaises(Problem) as refused:
                    self.record(sent, now=now)
                self.assertEqual(refused.exception.status, 400)

    def test_the_mac_parser_counts_each_call_once_on_its_toronto_day(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            rows = spend_body(*made.write_transcripts(Path(folder)))['rows']
            agents = spend_body(*made.write_agents(Path(folder) / 'agents'), today='2026-12-28')
            claims = ticket_rows(made.write_claims(Path(folder) / 'claims'), '2026-12-20', '2026-12-27')
            log, state = made.write_tool_calls(Path(folder) / 'tools'), Path(folder) / 'sleep.json'
            weeks = [tool_weeks(log.parent, text, state, made.TODAY) for text in (made.SLEEP_LOG, made.LATER_SLEEP_LOG)]
            log.write_text(log.read_text() + '{"type"\n')
            with self.assertRaises(RuntimeError):
                tool_weeks(log.parent, made.SLEEP_LOG, state, made.TODAY)
        self.assertEqual([(row['idempotency_key'], row['input_tokens'], row['quality_flags']) for row in claims], [
            ('mac_claude-2026-12-20:unattributed', made.MILLION, None),
            ('mac_claude-2026-12-20:ABC-1', made.MILLION, None),
            ('mac_claude-2026-12-20:ABC-2', 2 * made.MILLION, ['overlapping_claims']),
            ('mac_claude-2026-12-21:unattributed', made.MILLION, None),
        ])
        for row in claims:
            self.server.store.record_usage_row(row, 'claude-mac', now=made.NOW)
        self.assertEqual(weeks, [[made.FIRST_TOOL_WEEK, made.SECOND_TOOL_WEEK]] * 2)
        columns = ('day', 'model', 'prompt_band', 'requests', *TOKEN_COLUMNS)
        self.assertEqual([tuple(row[column] for column in columns) for row in rows], [
            ('2026-12-20', 'gpt-6-luna', 0, 2, 65, 10, 0, 0, 40), ('2026-12-20', 'moonshot/kimi', 0, 1, 50, 3, 0, 0, 0),
            ('2026-12-27', 'claude-haiku-5-5', 1, 1, 1, 0, 0, 0, 100_000),
            ('2026-12-27', 'claude-opus-5-6', 0, 1, 70, 7, 0, 0, 0),
            ('2026-12-27', 'claude-sonnet-5-6', 0, 1, 10, 5, 10, 20, 0),
        ])
        self.assertEqual(self.record(*rows), len(rows))
        counted, idle = agents['counters']
        self.assertEqual((counted, idle['claude_calls'], idle['tickets_rereviewed_7d']), (made.COUNTED, 0, 1))
        for sent in (counted, {**counted, 'claude_calls': 1}):
            self.server.store.record_spend_rows({**agents, 'counters': [sent]}, now=made.NEXT_NOON)
        stored = self.server.store.spend(made.NEXT_NOON)['counters']
        self.assertEqual((stored['days'], stored['reported_through']), ([made.COUNTED], '2026-12-28'))
        with self.assertRaises(Problem):
            self.server.store.record_spend_rows({**agents, 'counters': [{**counted, 'text': 'said'}]}, now=made.NOW)
        for refused in made.REFUSED_TOOL_WEEKS:
            with self.subTest(refused=refused), self.assertRaises(Problem):
                self.server.store.record_tool_weeks({'weeks': [refused]}, now=made.NOW)

    def test_migration_adds_the_spend_table_to_an_existing_database(self) -> None:
        path = Path(self.directory.name) / 'db.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript('DROP TABLE spend_usage; DROP TABLE spend_counters; DROP TABLE spend_tool_weeks')
        self.server.store = Store(path)
        self.assertEqual(self.record(made.row('2026-12-20', 'claude-sonnet-5-6')), 1)
        report = self.server.store.spend(made.NOW)
        self.assertEqual((report['counters']['days'], report['tool_weeks']), ([], []))


if __name__ == '__main__':
    unittest.main()
