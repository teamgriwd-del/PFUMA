"""Paddock maths and breach rules. A ~200 m x 150 m paddock near Marondera.

Run from backend/:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import geofence as gf  # noqa: E402

LAT0, LON0 = -18.1865, 31.5518
DLAT = 1 / 110_540          # 1 m north
DLON = 1 / (111_320 * 0.9500)  # ~1 m east at this latitude

PADDOCK = [
    [LAT0, LON0],
    [LAT0, LON0 + 200 * DLON],
    [LAT0 - 150 * DLAT, LON0 + 200 * DLON],
    [LAT0 - 150 * DLAT, LON0],
]


def at(east_m, south_m):
    return LAT0 - south_m * DLAT, LON0 + east_m * DLON


class Maths(unittest.TestCase):
    def test_area(self):
        self.assertAlmostEqual(gf.area_m2(PADDOCK) / 10_000, 3.0, delta=0.05)

    def test_signed_distance(self):
        self.assertAlmostEqual(gf.signed_distance_m(*at(100, 75), PADDOCK), 75, delta=1)   # middle
        self.assertAlmostEqual(gf.signed_distance_m(*at(100, 5), PADDOCK), 5, delta=0.5)   # just in
        self.assertAlmostEqual(gf.signed_distance_m(*at(100, -30), PADDOCK), -30, delta=0.5)  # 30 m north, out
        self.assertAlmostEqual(gf.signed_distance_m(*at(230, 75), PADDOCK), -30, delta=0.5)   # 30 m east, out

    def test_concave_paddock(self):
        # An L shape: the notch is outside even though it's within the bounding box.
        L = [at(0, 0), at(200, 0), at(200, 50), at(60, 50), at(60, 150), at(0, 150)]
        self.assertLess(gf.signed_distance_m(*at(150, 120), L), 0)
        self.assertGreater(gf.signed_distance_m(*at(30, 120), L), 0)

    def test_validation(self):
        with self.assertRaises(ValueError):
            gf.validate_polygon([[LAT0, LON0], [LAT0, LON0 + DLON]])
        with self.assertRaises(ValueError):
            gf.validate_polygon([[LAT0, LON0], [LAT0, LON0 + DLON], [LAT0 + DLAT, LON0]])  # 0.5 m²
        self.assertEqual(len(gf.validate_polygon(PADDOCK + [PADDOCK[0]])), 4)  # closing point dropped


class Rules(unittest.TestCase):
    def run_track(self, distances, buffer_m=15):
        state, events = {'zone_state': None, 'out_streak': 0}, []
        for d in distances:
            state, ev = gf.evaluate(state, d, buffer_m)
            events.append(ev)
        return events

    def test_gps_jitter_on_the_fence_never_alerts(self):
        # Grazing along the fence: readings jump +-12 m around the line.
        self.assertEqual(set(self.run_track([5, -8, 3, -12, -6, 2, -11, 4])), {None})

    def test_one_bad_reading_never_alerts(self):
        self.assertEqual(set(self.run_track([40, -60, 40, 38])), {None})

    def test_real_breach_alerts_once_then_returns_once(self):
        ev = self.run_track([50, 20, -25, -40, -80, -120, -60, -10, 3, 20, 40])
        self.assertEqual([e for e in ev if e], ['breach', 'returned'])
        self.assertEqual(ev.index('breach'), 3)   # second clear reading outside
        self.assertEqual(ev.index('returned'), 9)  # first reading >= 5 m back inside

    def test_edge_reading_does_not_break_a_breach(self):
        self.assertIn('breach', self.run_track([30, -20, -5, -30]))

    def test_second_escape_alerts_again(self):
        ev = self.run_track([30, -30, -30, 30, 30, -40, -40])
        self.assertEqual([e for e in ev if e], ['breach', 'returned', 'breach'])

    def test_bigger_buffer_for_a_noisy_area(self):
        self.assertEqual(set(self.run_track([10, -20, -25, -22], buffer_m=30)), {None})


if __name__ == '__main__':
    unittest.main()
