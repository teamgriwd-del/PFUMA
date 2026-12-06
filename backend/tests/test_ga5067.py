"""GA5067 codec tests. Frames marked PDF are copied from the Agriseen
payload document; the rest are built for Zimbabwe (southern hemisphere),
which the PDF's examples never cover.

Run from backend/:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ga5067 as g  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(' ', ''))


class Checksum(unittest.TestCase):
    def test_pdf_examples_that_carry_real_checksums(self):
        # PDF §2.7, §3.8, §3.9, §3.10, §3.14: device responses and downlinks.
        for frame in ['8009010003000390', '80B5010137', '8000010182', '80C0010142',
                      '00B501B6', '000101', '00C00108C9', '00C2010929F5', '80B1010133']:
            b = h(frame)
            self.assertEqual(g.checksum(b[:-1]), b[-1], frame)

    def test_position_example_checksum_is_random_in_pdf(self):
        # The PDF says this example's CK (DF) is a made-up value; we must reject it.
        with self.assertRaises(g.FrameError):
            g.decode_frame(h('800163B5431901589F7D06CA2D2500001800000000016B63FC0C3300DF'))


class Uplinks(unittest.TestCase):
    def fix_ck(self, hexstr):
        b = bytearray(h(hexstr))
        b[-1] = g.checksum(b[:-1])
        return bytes(b)

    def test_pdf_position_fields(self):
        d = g.decode_frame(self.fix_ck('800163B5431901589F7D06CA2D2500001800000000016B63FC0C3300DF'))
        self.assertEqual(d['kind'], 'position')
        self.assertEqual(d['fix_time'], '2023-01-04 09:12:57')  # 1672823577 UTC
        self.assertAlmostEqual(d['lat'], 22.585213)
        self.assertAlmostEqual(d['lon'], 113.913125)
        self.assertEqual(d['heading'], 24)
        self.assertEqual(d['battery_v'], 3.63)
        self.assertEqual(d['battery_pct'], 99)
        self.assertEqual(d['temp_c'], -10.12)
        self.assertEqual(d['humidity_pct'], 51)
        self.assertEqual(d['alarms'], [])

    def test_pdf_heartbeat(self):
        d = g.decode_frame(self.fix_ck('800364E3F32400000168640D6B403096'))
        self.assertEqual(d['kind'], 'heartbeat')
        self.assertEqual(d['battery_v'], 3.60)
        self.assertEqual(d['battery_pct'], 100)
        self.assertEqual(d['temp_c'], 34.35)
        self.assertEqual(d['humidity_pct'], 64)
        self.assertEqual(d['alarms'], ['no_gps_fix', 'resend_enabled'])  # 0x30

    def test_pdf_alarm_frame(self):
        d = g.decode_frame(self.fix_ck('800440014E1023'))
        self.assertEqual(d['kind'], 'alarm')
        self.assertEqual(d['battery_v'], 3.34)
        self.assertEqual(d['battery_pct'], 16)
        self.assertEqual(d['alarm_byte'], 0x40)  # see the note in ga5067.py

    def test_every_fixed_frame_length_matches_the_pdf_examples(self):
        for hexstr in ['800163B5431901589F7D06CA2D2500001800000000016B63FC0C3300DF',
                       '800364E3F32400000168640D6B403096', '800440014E1023', '8009010003000390']:
            b = h(hexstr)
            self.assertEqual(g._frame_length(b, 0), len(b), hexstr[:4])

    def test_pdf_version(self):
        d = g.decode_frame(h('8009010003000390'))
        self.assertEqual((d['hardware'], d['firmware']), ('1.0', '3.0.3'))

    def test_pdf_ibeacon_frame_length_and_count(self):
        frame = self.fix_ck('8005652F3A040A03E80005C503E8001DC203E80018AE03E8001BAF03E80014A8'
                            '03E8000EA803E80008C003E8000AB327433039A803E80003B300000168640A57341077')
        d = g.decode_frame(frame)
        self.assertEqual(len(d['beacons']), 10)
        self.assertEqual(d['beacons'][0], '03E80005C5')
        self.assertEqual(d['temp_c'], 26.47)

    def test_command_response(self):
        d = g.decode_frame(h('80B0010132'))
        self.assertEqual((d['kind'], d['request_id'], d['ok']), ('response', 1, True))


class Zimbabwe(unittest.TestCase):
    def test_southern_hemisphere_round_trip(self):
        # A paddock near Marondera: south latitude, east longitude.
        f = g.build_position(1764835200, -18.186512, 31.551842, steps=340, battery_pct=88)
        d = g.decode_frame(f)
        self.assertAlmostEqual(d['lat'], -18.186512, places=6)
        self.assertAlmostEqual(d['lon'], 31.551842, places=6)
        self.assertEqual(d['steps'], 340)

    def test_twos_complement_fallback(self):
        # If the collar actually sends two's complement, we must still land in Zimbabwe.
        import struct
        f = bytearray(g.build_position(1764835200, 0, 31.5))
        struct.pack_into('>i', f, 6, -17_829_000)
        f[-1] = g.checksum(f[:-1])
        self.assertAlmostEqual(g.decode_frame(bytes(f))['lat'], -17.829, places=6)


class Transport(unittest.TestCase):
    frame = g.build_position(1764835200, -17.8, 31.0)

    def test_binary_hex_json(self):
        for body, kind in [(self.frame, 'binary'),
                           (self.frame.hex().upper().encode(), 'hex'),
                           (('{"imei":"861234","data":"%s"}' % self.frame.hex()).encode(), 'json:data')]:
            raw, transport = g.extract_payload(body)
            self.assertEqual((raw, transport), (self.frame, kind))

    def test_several_frames_in_one_body(self):
        body = self.frame + g.build_alarm(0x02) + g.build_position(1764835800, -17.81, 31.01)
        frames = g.split_frames(body)
        self.assertEqual([g.decode_frame(f)['kind'] for f in frames], ['position', 'alarm', 'position'])

    def test_rejects_junk(self):
        with self.assertRaises(g.FrameError):
            g.extract_payload(b'hello')


class Downlinks(unittest.TestCase):
    def test_schedule_matches_pdf_example(self):
        # PDF §3.1 example: period 1 on, every 60 min, 00:00-23:59, others off.
        self.assertEqual(g.set_schedule(1, [{'interval_min': 60, 'start': '00:00', 'end': '23:59'}]).hex().upper(),
                         '00B00101003C0000173B000000000000000000000000000040')

    def test_step_threshold_matches_pdf(self):
        self.assertEqual(g.set_step_threshold(1, 2345).hex().upper(), '00C2010929F5')

    def test_timezone_matches_pdf(self):
        self.assertEqual(g.set_timezone(1, 8).hex().upper(), '00C00108C9')

    def test_trigger_fix_matches_pdf(self):
        self.assertEqual(g.trigger_fix().hex(), '000101')

    def test_position_mode_matches_pdf(self):
        self.assertEqual(g.set_position_mode(1, gps_first=True, store_and_resend=False).hex().upper(), '00B10101B3')


if __name__ == '__main__':
    unittest.main()


class PowerAndBattery(unittest.TestCase):
    """Added 2026-12-06 with Pause / Restart and the battery gauge."""

    def test_restart_matches_the_pdf_example(self):
        self.assertEqual(g.restart(1), h('00B501B6'))          # PDF §3.8

    def test_restart_answer_is_read_as_a_command_response(self):
        f = g.decode_frame(h('80B50101') + bytes([g.checksum(h('80B50101'))]))
        self.assertEqual((f['kind'], f['request_id'], f['ok']), ('response', 1, True))

    def test_real_collar_low_battery_alarm(self):
        # Sent by Arnold's GA5067 on 2026-12-06 (cell measured 2.98 V with a meter).
        f = g.decode_frame(h('800422012200C9'))
        self.assertEqual((f['kind'], f['battery_v'], f['battery_pct']), ('alarm', 2.9, 0))
        self.assertIn('low_battery', f['alarms'])

    def test_battery_level(self):
        import collars
        self.assertIsNone(collars.battery_level(None, None))
        self.assertEqual(collars.battery_level(99, 3.63), 'good')
        self.assertEqual(collars.battery_level(16, 3.34), 'low')
        self.assertEqual(collars.battery_level(0, 2.9), 'critical')
        self.assertEqual(collars.battery_level(80, 3.1), 'critical')   # volts say it's nearly done

    def test_paused_preset_keeps_the_collar_reachable(self):
        import collars
        p = collars.PRESETS[collars.PAUSED]
        self.assertTrue(p['hidden'])
        self.assertLessEqual(p['interval'], 24 * 60)   # still checks in at least daily, so Resume can reach it
