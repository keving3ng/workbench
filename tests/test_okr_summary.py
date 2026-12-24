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
                                 'ticket': ''})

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

    def test_the_real_list_has_one_entry_per_spec_and_its_tickets_cover_the_raw_rows(self) -> None:
        self.assertEqual(len(build_summary(OKR_SPECS, [], NOW)), len(OKR_SPECS))
        tickets = {spec.ticket for spec in OKR_SPECS}
        self.assertNotIn('', tickets)
        self.assertEqual(len(tickets), 16)


if __name__ == '__main__':
    unittest.main()
