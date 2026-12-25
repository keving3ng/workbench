import unittest
from datetime import datetime, timezone

from workbench.okr_summary import OKR_SPECS, OkrSpec, build_summary

NOW = 1_800_000_000.0
HOUR = 3600.0


def row(metric: str, day: str, value: float | None, recorded_hours_ago: float) -> dict:
    return {'metric': metric, 'sampled_at': f'{day}T00:00:00Z', 'day': day, 'value': value,
            'detail': {}, 'recorded_at': NOW - recorded_hours_ago * HOUR}


class OkrSummaryTests(unittest.TestCase):
    def test_row_with_history_reports_latest_value_day_and_age(self) -> None:
        spec = OkrSpec('Pickup', 'Runners', 's', 'pickup', 60, 'lower')
        rows = [row('pickup', '2026-12-22', 120.0, 30), row('pickup', '2026-12-23', 396.0, 3)]
        entry = build_summary((spec,), rows, NOW)[0]
        self.assertEqual(entry, {'title': 'Pickup', 'metric': 'pickup', 'category': 'Runners', 'unit': 's',
                                 'target': 60,
                                 'direction': 'lower', 'value': 396.0, 'day': '2026-12-23', 'age_hours': 3.0,
                                 'live': False, 'weekly': False, 'fills_in': '', 'trend': None, 'ticket': ''})

    def test_row_without_history_reports_null_not_zero(self) -> None:
        spec = OkrSpec('Pickup', 'Runners', 's', 'pickup')
        entry = build_summary((spec,), [], NOW)[0]
        self.assertIsNone(entry['value'])
        self.assertIsNone(entry['day'])
        self.assertIsNone(entry['age_hours'])

    def test_null_latest_value_falls_back_to_the_newest_real_value(self) -> None:
        spec = OkrSpec('Pickup', 'Runners', 's', 'pickup')
        rows = [row('pickup', '2026-12-22', 120.0, 50), row('pickup', '2026-12-23', None, 2)]
        entry = build_summary((spec,), rows, NOW)[0]
        self.assertEqual(entry['value'], 120.0)
        self.assertEqual(entry['day'], '2026-12-22')
        self.assertEqual(entry['age_hours'], 50.0)

    def test_today_partial_row_is_skipped_for_the_latest_value(self) -> None:
        spec = OkrSpec('Share', 'Runners', '%', 'share')
        today = '2026-12-24'
        now = datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()
        rows = [row('share', '2026-12-23', 98.0, 14), row('share', today, 0.0, 1)]
        self.assertEqual(build_summary((spec,), rows, now)[0]['value'], 98.0)
        this_week = [rows[0], {**rows[1], 'value': 97.0, 'weekly': True}]
        self.assertEqual(build_summary((spec,), this_week, now)[0]['value'], 97.0)

    def test_bench_319_trend_compares_the_latest_value_with_the_usual_one(self) -> None:
        spec = OkrSpec('Pickup', 'Runners', 's', 'pickup')
        cases = (
            ([40.0, 50.0, 400.0], None),
            ([40.0, None, 50.0, 48.0, 400.0], {'change': 'up', 'usual': 48.0}),
            ([40.0, 50.0, 48.0, 20.0], {'change': 'down', 'usual': 48.0}),
            ([40.0, 50.0, 48.0, 50.0], {'change': 'flat', 'usual': 48.0}),
            ([1.2, 1.3, 1.2, 1.3, 1.3], {'change': 'flat', 'usual': 1.25}),
            ([0.0, 0.0, 0.0, 0.0], {'change': 'flat', 'usual': 0.0}),
            ([900.0, 900.0, *[10.0] * 7, 20.0], {'change': 'up', 'usual': 10.0}),
        )
        for values, trend in cases:
            with self.subTest(values=values):
                rows = [row('pickup', f'2026-12-{day:02d}', value, 1) for day, value in enumerate(values, 1)]
                self.assertEqual(build_summary((spec,), rows, NOW)[0]['trend'], trend)

    def test_scales_to_sixty_okrs_in_eight_categories_without_code_changes(self) -> None:
        specs = tuple(
            OkrSpec(f'OKR {number}', f'Category {number % 8}', '%', f'metric_{number}')
            for number in range(60)
        )
        rows = [row(f'metric_{number}', '2026-12-23', float(number), 1) for number in range(60)]
        summary = build_summary(specs, rows, NOW)
        self.assertEqual(len(summary), 60)
        self.assertEqual(len({entry['category'] for entry in summary}), 8)
        self.assertEqual([entry['value'] for entry in summary], [float(number) for number in range(60)])

    def test_the_real_list_has_one_entry_per_spec_with_sixteen_distinct_tickets(self) -> None:
        self.assertEqual(len(build_summary(OKR_SPECS, [], NOW)), len(OKR_SPECS))
        tickets = {spec.ticket for spec in OKR_SPECS}
        self.assertNotIn('', tickets)
        self.assertEqual(len(tickets), 16)


if __name__ == '__main__':
    unittest.main()
