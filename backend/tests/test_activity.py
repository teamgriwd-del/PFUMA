"""The "not moving" decision (activity.py), case by case from the Codex consult."""
import datetime as dt
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import activity as a  # noqa: E402

# 2026-12-07 08:00 UTC = 10:00 in Zimbabwe
T0 = dt.datetime(2026, 12, 7, 8, 0, 0)


def series(steps, every=30, start=T0):
    return [{'t': start + dt.timedelta(minutes=i * every), 'steps': s} for i, s in enumerate(steps)]


class Assess(unittest.TestCase):
    def test_still_for_three_hours(self):
        s = series([500, 505, 510, 512, 515, 518, 520])          # 20 steps in 3 h
        r = a.assess(s, [], s[-1]['t'], 180, 30)
        self.assertEqual(r['state'], 'still')
        self.assertEqual(r['steps'], 20)

    def test_moving(self):
        s = series([500, 505, 510, 600, 615, 618, 620])
        self.assertEqual(a.assess(s, [], s[-1]['t'], 180, 30)['state'], 'moving')

    def test_hourly_saver_preset_is_covered(self):
        s = series([500, 501, 502, 503], every=60)
        self.assertEqual(a.assess(s, [], s[-1]['t'], 180, 60)['state'], 'still')

    def test_missing_report_means_unknown_not_still(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        del s[3]; del s[3]                                         # a 90-minute hole
        self.assertIsNone(a.assess(s, [], s[-1]['t'], 180, 30)['state'])

    def test_no_baseline_before_window(self):
        s = series([500, 505, 510, 512])                           # only 90 min of history
        self.assertIsNone(a.assess(s, [], s[-1]['t'], 180, 30)['state'])

    def test_counter_down_without_reset_is_unknown(self):
        s = series([500, 505, 510, 3, 5, 8, 9])                    # dropped at midday: not the reset
        self.assertIsNone(a.assess(s, [], s[-1]['t'], 180, 30)['state'])

    def test_resent_duplicate_counts_once(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        s.insert(3, dict(s[3]))
        self.assertEqual(a.assess(s, [], s[-1]['t'], 180, 30)['state'], 'still')

    def test_conflicting_same_time_readings_are_unknown(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        s.insert(3, {'t': s[3]['t'], 'steps': 700})              # a heartbeat that disagrees
        self.assertIsNone(a.assess(s, [], s[-1]['t'], 180, 30)['state'])

    def test_out_of_order_input_is_sorted(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        self.assertEqual(a.assess(list(reversed(s)), [], s[-1]['t'], 180, 30)['state'], 'still')

    def test_gps_move_over_25m_is_movement(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        fixes = [{'t': T0 + dt.timedelta(minutes=10), 'lat': -18.0, 'lon': 31.0},
                 {'t': T0 + dt.timedelta(minutes=150), 'lat': -18.0004, 'lon': 31.0}]   # ~44 m
        self.assertEqual(a.assess(s, fixes, s[-1]['t'], 180, 30)['state'], 'moving')

    def test_gps_drift_under_25m_stays_still(self):
        s = series([500, 505, 510, 512, 515, 518, 520])
        fixes = [{'t': T0 + dt.timedelta(minutes=10), 'lat': -18.0, 'lon': 31.0},
                 {'t': T0 + dt.timedelta(minutes=150), 'lat': -18.0001, 'lon': 31.0}]   # ~11 m
        self.assertEqual(a.assess(s, fixes, s[-1]['t'], 180, 30)['state'], 'still')


class Reset(unittest.TestCase):
    def test_reset_at_midnight_zimbabwe(self):
        before = {'t': dt.datetime(2026, 12, 7, 21, 50), 'steps': 4000}    # 23:50 local
        after = {'t': dt.datetime(2026, 12, 7, 22, 20), 'steps': 10}       # 00:20 local
        self.assertIsNone(a.step_delta(before, after))                     # 10 < 30: can't prove stillness
        after['steps'] = 80
        self.assertEqual(a.step_delta(before, after), 80)                  # but proves movement

    def test_no_reset_in_between(self):
        p = {'t': T0, 'steps': 100}
        self.assertEqual(a.step_delta(p, {'t': T0 + dt.timedelta(minutes=30), 'steps': 130}), 30)
        self.assertIsNone(a.step_delta(p, {'t': T0 + dt.timedelta(minutes=30), 'steps': 50}))


class Daytime(unittest.TestCase):
    def test_window_inside_day(self):
        self.assertTrue(a.in_daytime(T0 - dt.timedelta(hours=1), T0 + dt.timedelta(hours=2), '06:00', '18:00'))

    def test_window_starting_before_dawn(self):
        # 04:00 UTC = 06:00 local is the earliest start, so the earliest 3-h alert is 09:00 local
        self.assertFalse(a.in_daytime(dt.datetime(2026, 12, 7, 3, 30), dt.datetime(2026, 12, 7, 6, 30), '06:00', '18:00'))
        self.assertTrue(a.in_daytime(dt.datetime(2026, 12, 7, 4, 0), dt.datetime(2026, 12, 7, 7, 0), '06:00', '18:00'))

    def test_window_running_into_night(self):
        self.assertFalse(a.in_daytime(dt.datetime(2026, 12, 7, 14, 0), dt.datetime(2026, 12, 7, 17, 0), '06:00', '18:00'))

    def test_turnout_time_setting(self):
        start, end = dt.datetime(2026, 12, 7, 5, 0), dt.datetime(2026, 12, 7, 8, 0)   # 07:00-10:00 local
        self.assertFalse(a.in_daytime(start, end, '08:00', '18:00'))


if __name__ == '__main__':
    unittest.main()
