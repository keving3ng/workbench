import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import spend_fixture as made
import test_http
from session_fixture import signed_in
from test_usage_rows import usage

from scripts.mac_spend import spend_rows
from workbench.auth import AuthStore
from workbench.errors import Problem
from workbench.store import Store


class SpendBench366(unittest.TestCase):
    setUp = test_http.HTTP.setUp
    tearDown = test_http.HTTP.tearDown
    call = test_http.HTTP.call

    def record(self, *rows: dict, now: float = made.NOW) -> int:
        return self.server.store.record_spend_rows({'rows': list(rows)}, now=now)

    def days(self) -> dict:
        return {period['start']: period for period in self.server.store.spend(made.NOW)['periods']['day']}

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
            made.row('2026-12-25', unknown, **made.IN_AND_OUT),
        )
        days = self.days()
        for day, usd in (('12-01', 0.42), ('12-20', 18.63), ('12-21', 37.23), ('12-22', 0.6), ('12-23', 3.0)):
            with self.subTest(day):
                period = days[f'2026-{day}']
                self.assertEqual((period['equivalent_usd'], period['complete']), (usd, True), period['gaps'])
        for day, usd in (('24', 12.0), ('25', None)):
            with self.subTest(day):
                period = days[f'2026-12-{day}']
                self.assertEqual((period['equivalent_usd'], period['complete'], len(period['gaps'])), (usd, False, 1))
                self.assertNotIn(unknown, period['by_model'])

    def test_a_rerun_never_lowers_a_stored_day(self) -> None:
        def report(tokens_in: int, tokens_out: int, paid: float | None) -> None:
            self.record(made.row('2026-12-20', 'moonshot/kimi', 'openrouter', input_tokens=tokens_in,
                                 output_tokens=tokens_out, paid_usd=paid))

        report(100, 10, 2.0)
        report(40, 30, 1.0)
        report(0, 0, None)
        day = self.days()['2026-12-20']
        self.assertEqual((day['tokens']['input'], day['tokens']['output']), (100, 30))
        self.assertIn({'name': 'OpenRouter', 'usd': 2.0}, day['paid'])

    def test_bench_366_a_day_reported_before_it_ended_is_not_complete(self) -> None:
        for reported, complete in (('2026-12-27T01:15:00+00:00', False), ('2026-12-28T01:15:00+00:00', True)):
            with self.subTest(reported):
                sent = made.row('2026-12-26', 'claude-sonnet-5-6', **made.IN_AND_OUT)
                self.record(sent, now=datetime.fromisoformat(reported).timestamp())
                later = datetime.fromisoformat('2026-12-28T17:00:00+00:00').timestamp()
                periods = self.server.store.spend(later)['periods']['day']
                day = next(period for period in periods if period['start'] == '2026-12-26')
                gaps = [gap for gap in day['gaps'] if gap.startswith('Claude on your Mac')]
                self.assertEqual(not gaps, complete, day['gaps'])

    def test_only_the_macs_exact_token_writes(self) -> None:
        body = {'rows': [made.row('2026-12-20', 'claude-sonnet-5-6')]}
        mac = {'X-Agent': 'claude-mac', **self.bearer('claude-mac')}
        cases = (
            ('no token', {'X-Agent': 'claude-mac'}, 401),
            ('other agent', {'X-Agent': 'bullpen', **self.bearer('bullpen')}, 403),
            ('prefix token claiming the Mac', {'X-Agent': 'claude-mac', **self.bearer('claude', 'prefix')}, 403),
            ('signed in', signed_in(self.server), 403), ('the Mac', mac, 201),
        )
        for name, headers, status in cases:
            with self.subTest(name):
                got = self.call('POST', '/api/okr/spend-usage', body, auth=False, extra=headers)[0]
                self.assertEqual(got, status)
        self.assertEqual(self.call('GET', '/api/okr/spend', auth=False)[0], 401)
        self.assertEqual(self.call('GET', '/api/okr/spend', auth=False, extra=mac)[0], 200)

    def test_future_and_old_days_are_refused_by_the_toronto_date(self) -> None:
        cases = (
            ('2026-12-27', '2026-12-28T04:59:00+00:00', True), ('2026-12-28', '2026-12-28T04:59:00+00:00', False),
            ('2026-12-28', '2026-12-28T05:00:00+00:00', True), ('2026-01-01', '2026-12-27T17:00:00+00:00', True),
            ('2025-12-31', '2026-12-27T17:00:00+00:00', False), ('20261220', '2026-12-27T17:00:00+00:00', False),
        )
        for day, moment, accepted in cases:
            with self.subTest(day=day, moment=moment):
                sent, now = made.row(day, 'claude-sonnet-5-6'), datetime.fromisoformat(moment).timestamp()
                if accepted:
                    self.assertEqual(self.record(sent, now=now), 1)
                    continue
                with self.assertRaises(Problem) as refused:
                    self.record(sent, now=now)
                self.assertEqual(refused.exception.status, 400)

    def test_the_mac_parser_counts_each_call_once_on_its_toronto_day(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            rows = spend_rows(*made.write_transcripts(Path(folder)))
        columns = ('day', 'model', 'prompt_band', 'requests', 'input_tokens', 'output_tokens',
                   'cache_write_5m_tokens', 'cache_write_1h_tokens', 'cache_read_tokens')
        self.assertEqual([tuple(row[column] for column in columns) for row in rows], [
            ('2026-12-20', 'gpt-6-luna', 0, 2, 65, 10, 0, 0, 40),
            ('2026-12-20', 'moonshot/kimi', 0, 1, 50, 3, 0, 0, 0),
            ('2026-12-27', 'claude-haiku-5-5', 1, 1, 1, 0, 0, 0, 100_000),
            ('2026-12-27', 'claude-opus-5-6', 0, 1, 70, 7, 0, 0, 0),
            ('2026-12-27', 'claude-sonnet-5-6', 0, 1, 10, 5, 10, 20, 0),
        ])
        self.assertEqual(self.record(*rows), len(rows))

    def test_migration_adds_the_spend_table_to_an_existing_database(self) -> None:
        path = Path(self.directory.name) / 'db.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('DROP TABLE spend_usage')
        self.server.store = Store(path)
        self.assertEqual(self.record(made.row('2026-12-20', 'claude-sonnet-5-6')), 1)


if __name__ == '__main__':
    unittest.main()
