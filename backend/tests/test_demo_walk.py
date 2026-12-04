"""The demo walk: exact small steps, and a full loop that breaches and returns once."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import collars
import ga5067
import geofence as gf

LAT0, LON0 = -18.1865, 31.5518
DLAT, DLON = 1 / 110540, 1 / (111320 * 0.9500)
PADDOCK = {'polygon': [[LAT0, LON0], [LAT0, LON0 + 200 * DLON],
                       [LAT0 - 150 * DLAT, LON0 + 200 * DLON], [LAT0 - 150 * DLAT, LON0]],
           'buffer_m': 15}


class DemoWalk(unittest.TestCase):
    def test_one_metre_step_moves_one_metre(self):
        for s in (3.0, 30.0, 60.0, 100.0):
            a = collars.demo_point(PADDOCK, s)
            b = collars.demo_point(PADDOCK, s + 1)
            self.assertAlmostEqual(gf.distance_m(a[0], a[1], b[0], b[1]), 1.0, delta=0.05)

    def test_one_metre_survives_the_collar_frame(self):
        # Through the real encoder + decoder (1e-6 degree resolution, ~11 cm).
        a = collars.demo_point(PADDOCK, 40.0)
        b = collars.demo_point(PADDOCK, 41.0)
        fa = ga5067.decode_frame(ga5067.build_position(1_700_000_000, a[0], a[1]))
        fb = ga5067.decode_frame(ga5067.build_position(1_700_000_001, b[0], b[1]))
        self.assertAlmostEqual(gf.distance_m(fa['lat'], fa['lon'], fb['lat'], fb['lon']), 1.0, delta=0.2)

    def test_starts_inside_and_loop_breaches_and_returns_once(self):
        lat, lon, _, loop = collars.demo_point(PADDOCK, 0)
        self.assertGreater(gf.signed_distance_m(lat, lon, PADDOCK['polygon']), 20)
        state, events, s = {'zone_state': None, 'out_streak': 0}, [], 0.0
        while s < loop:
            s += 1.0
            lat, lon, _, _ = collars.demo_point(PADDOCK, s)
            state, ev = gf.evaluate(state, gf.signed_distance_m(lat, lon, PADDOCK['polygon']), 15)
            if ev:
                events.append(ev)
        self.assertEqual(events, ['breach', 'returned'])

    def test_reaches_45m_outside(self):
        far = min(gf.signed_distance_m(*collars.demo_point(PADDOCK, s)[:2], PADDOCK['polygon'])
                  for s in range(0, 200))
        self.assertAlmostEqual(far, -collars.DEMO_OUT_M, delta=1.5)


def _poly(xy):
    """Corners given in metres east/north of a Zimbabwe point."""
    return [[LAT0 + y * DLAT, LON0 + x * DLON] for x, y in xy]


class OddShapes(unittest.TestCase):
    """The walk must start inside, go out, and come back for any paddock shape."""
    SHAPES = {
        'L-shaped': _poly([(0, 0), (200, 0), (200, 60), (60, 60), (60, 200), (0, 200)]),
        'long and narrow (200 m x 20 m)': _poly([(0, 0), (200, 0), (200, 20), (0, 20)]),
        'U-shaped': _poly([(0, 0), (180, 0), (180, 180), (130, 180), (130, 50), (50, 50), (50, 180), (0, 180)]),
        'triangle': _poly([(0, 0), (150, 0), (75, 120)]),
    }

    def test_every_shape_breaches_then_returns_once(self):
        for name, poly in self.SHAPES.items():
            with self.subTest(shape=name):
                pad = {'polygon': poly, 'buffer_m': 15}
                lat, lon, _, loop = collars.demo_point(pad, 0)
                self.assertGreater(gf.signed_distance_m(lat, lon, poly), 0, 'starts inside')
                state, events, s = {'zone_state': None, 'out_streak': 0}, [], 0.0
                while s < loop:
                    s += 1.0
                    lat, lon, _, _ = collars.demo_point(pad, s)
                    state, ev = gf.evaluate(state, gf.signed_distance_m(lat, lon, poly), 15)
                    if ev:
                        events.append(ev)
                self.assertEqual(events, ['breach', 'returned'])

    def test_steps_stay_one_metre_on_odd_shapes(self):
        for name, poly in self.SHAPES.items():
            with self.subTest(shape=name):
                pad = {'polygon': poly}
                for s in (5.0, 33.0, 70.0):
                    a, b = collars.demo_point(pad, s), collars.demo_point(pad, s + 1)
                    self.assertAlmostEqual(gf.distance_m(a[0], a[1], b[0], b[1]), 1.0, delta=0.05)


    def test_fallback_starts_inside_tiny_and_thin_paddocks(self):
        # Too small for any edge to pass the normal checks: the fallback path is used.
        for name, poly in {'6 m square': _poly([(0, 0), (6, 0), (6, 6), (0, 6)]),
                           'thin zig-zag': _poly([(0, 0), (40, 0), (40, 3), (3, 3), (3, 40), (0, 40)])}.items():
            with self.subTest(shape=name):
                pad = {'polygon': poly}
                lat, lon, _, loop = collars.demo_point(pad, 0)
                self.assertGreater(gf.signed_distance_m(lat, lon, poly), 0, 'starts inside')
                far = min(gf.signed_distance_m(*collars.demo_point(pad, s)[:2], poly) for s in range(int(loop)))
                self.assertLess(far, -30, 'still walks well outside')
                # Crosses the fence exactly twice per loop: once out, once back.
                inside = [gf.signed_distance_m(*collars.demo_point(pad, s / 4)[:2], poly) > 0 for s in range(int(loop * 4))]
                self.assertEqual(sum(1 for x, y in zip(inside, inside[1:] + inside[:1]) if x != y), 2)


    def test_sliver_never_gives_an_unchecked_start(self):
        # 60 m long, 0.3 m wide: grid points can all miss it. Either a checked
        # walk (start inside) or a clear DemoPathError, never a start outside.
        poly = _poly([(0, 0), (60, 0), (60, 0.3), (0, 0.3)])
        try:
            lat, lon, _, _ = collars.demo_point({'polygon': poly}, 0)
        except collars.DemoPathError:
            return
        self.assertGreater(gf.signed_distance_m(lat, lon, poly), 0)


class LiveWindows(unittest.TestCase):
    """Live tracking is a daily window on the collar's own clock."""
    def at(self, hh, mm):
        import datetime
        return datetime.datetime(2026, 12, 4, hh, mm)

    def test_afternoon_window(self):
        self.assertEqual(collars.live_periods(30, self.at(14, 0), 30), [
            {'interval_min': 30, 'start': '00:00', 'end': '13:59'},
            {'interval_min': 1, 'start': '14:00', 'end': '14:29'},
            {'interval_min': 30, 'start': '14:30', 'end': '23:59'}])

    def test_window_across_midnight(self):
        self.assertEqual(collars.live_periods(60, self.at(23, 50), 30), [
            {'interval_min': 1, 'start': '00:00', 'end': '00:19'},
            {'interval_min': 60, 'start': '00:20', 'end': '23:49'},
            {'interval_min': 1, 'start': '23:50', 'end': '23:59'}])

    def test_window_at_midnight_and_end_of_day(self):
        self.assertEqual(collars.live_periods(10, self.at(0, 0), 30)[0], {'interval_min': 1, 'start': '00:00', 'end': '00:29'})
        self.assertEqual(collars.live_periods(10, self.at(23, 30), 30)[-1], {'interval_min': 1, 'start': '23:30', 'end': '23:59'})

    def test_fits_the_collar_frame(self):
        for h, m in ((0, 0), (9, 15), (23, 59)):
            frame = ga5067.set_schedule(7, collars.live_periods(30, self.at(h, m), 120))
            self.assertEqual(len(frame), 25)


if __name__ == '__main__':
    unittest.main()
