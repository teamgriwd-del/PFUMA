"""Is the animal moving? The decision behind the (trial) "not moving" alert.

The GA5067's accelerometer gives a step count in its position (0x01) and
heartbeat (0x03) reports. Per the payload PDF it is *accumulated* and resets
once a day (0xC1 / AT+SRTIME, default 00:00 on the collar's clock). But the
PDF's own 0x03 example calls the heartbeat step field "0 (Reserved)", so until
a real collar shows a heartbeat with steps, heartbeat counts are not trusted.

Rules (Codex design consult, 2026-12-06, HANDOFF.md "Codex response: smart
alerts"):
- Steps are the main test. A fresh GPS fix that moved more than 25 m also counts
  as movement, but a *missing* fix proves nothing (it may be poor GPS).
- The window must be covered end to end: a baseline report at or before its
  start, a report at its end, and no gap longer than 1.5x the reporting
  interval. Incomplete or doubtful data -> "unknown" -> no alert, no clearing.
- A counter that goes down is a daily reset only if the reset time lies between
  the two reports; otherwise it's unknown (an old frame or a glitch).
- Times are the collar's UTC report times, converted to Zimbabwe time (UTC+2).
  The server's clock is used only to ignore stale (backfilled) reports.

Everything here is pure (no database), so it can be tested directly.
"""
import datetime
import math

ZW = datetime.timedelta(hours=2)
STEP_RESET_HM = (0, 0)          # collar default; confirm with AT+SRTIME on the real collar
CLOCK_SKEW = datetime.timedelta(minutes=5)   # a report up to this far 'in the future' is accepted
STILL_STEPS_MAX = 30            # fewer than this many steps in the window = still
MOVE_M = 25                     # a fresh fix this far from the window's first fix = moved
GAP_FACTOR = 1.5                # longest allowed gap between reports, x the interval
DEFAULTS = {'still_enabled': False, 'still_hours': 3, 'day_start': '06:00', 'day_end': '18:00'}
HOURS_CHOICES = (2, 3, 4, 6)


def parse_t(v):
    """'YYYY-MM-DD HH:MM:SS' (UTC) or a datetime -> naive UTC datetime."""
    if isinstance(v, datetime.datetime):
        return v.replace(tzinfo=None)
    return datetime.datetime.fromisoformat(str(v)[:19])


def hm_to_min(s):
    h, m = str(s).split(':')[:2]
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(s)
    return h * 60 + m


def local(t):
    return t + ZW


def _reset_between(a, b, reset_hm=STEP_RESET_HM):
    """Did the collar's daily step reset happen after report a and at/before report b (UTC)?"""
    la, lb = local(a), local(b)
    day = la.date()
    while day <= lb.date():
        r = datetime.datetime(day.year, day.month, day.day, *reset_hm)
        if la < r <= lb:
            return True
        day += datetime.timedelta(days=1)
    return False


def step_delta(prev, cur, reset_hm=STEP_RESET_HM):
    """Steps taken between two reports, or None if we can't tell."""
    if prev['steps'] is None or cur['steps'] is None:
        return None
    if _reset_between(prev['t'], cur['t'], reset_hm):
        # Only the steps since the reset are known (a lower bound): enough to
        # prove movement, never to prove stillness.
        return cur['steps'] if cur['steps'] >= STILL_STEPS_MAX else None
    if cur['steps'] >= prev['steps']:
        return cur['steps'] - prev['steps']
    return None               # went down without a reset: an old frame or a glitch


def _dist_m(a, b):
    lat = math.radians((a[0] + b[0]) / 2)
    dy = (a[0] - b[0]) * 111320
    dx = (a[1] - b[1]) * 111320 * math.cos(lat)
    return math.hypot(dx, dy)


def assess(samples, fixes, end, window_min, interval_min, reset_hm=STEP_RESET_HM):
    """samples: [{'t': utc datetime, 'steps': int}] usable step readings, any order.
    fixes: [{'t', 'lat', 'lon'}] GPS fixes. end: time of the newest report.
    Returns {'state': 'still' | 'moving' | None, 'steps': n, 'since': start, 'why': str}."""
    start = end - datetime.timedelta(minutes=window_min)
    max_gap = datetime.timedelta(minutes=max(GAP_FACTOR * interval_min, interval_min + 5))
    pts = sorted((s for s in samples if s['t'] <= end), key=lambda s: s['t'])
    # Same-time readings (a resent frame, or a position and a heartbeat in one
    # second) count once if they agree. If they disagree we can't tell which is
    # right, so we don't guess.
    dedup = []
    for s in pts:
        if dedup and s['t'] == dedup[-1]['t']:
            if s['steps'] != dedup[-1]['steps']:
                return {'state': None, 'why': 'two different step counts at the same time'}
            continue
        dedup.append(s)
    before = [s for s in dedup if s['t'] <= start]
    if not before or start - before[-1]['t'] > max_gap:
        return {'state': None, 'why': 'no report at the start of the window'}
    seq = [before[-1]] + [s for s in dedup if start < s['t'] <= end]
    if seq[-1]['t'] != end:
        return {'state': None, 'why': 'no report at the end of the window'}
    total = 0
    for a, b in zip(seq, seq[1:]):
        if b['t'] - a['t'] > max_gap:
            return {'state': None, 'why': f"a gap of {int((b['t'] - a['t']).total_seconds() // 60)} min"}
        d = step_delta(a, b, reset_hm)
        if d is None:
            return {'state': None, 'why': 'step count jumped or reset unexpectedly'}
        total += d
    if total >= STILL_STEPS_MAX:
        return {'state': 'moving', 'steps': total, 'since': start, 'why': f'{total} steps'}
    win = sorted((f for f in fixes if start <= f['t'] <= end), key=lambda f: f['t'])
    if win:
        first = (win[0]['lat'], win[0]['lon'])
        far = max(_dist_m(first, (f['lat'], f['lon'])) for f in win)
        if far > MOVE_M:
            return {'state': 'moving', 'steps': total, 'since': start, 'why': f'moved {round(far)} m'}
    return {'state': 'still', 'steps': total, 'since': start, 'why': f'{total} steps, no move over {MOVE_M} m'}


def in_daytime(start, end, day_start, day_end):
    """The whole window [start, end] (UTC) falls inside the farmer's daytime on one day."""
    ls, le = local(start), local(end)
    if ls.date() != le.date():
        return False
    a, b = hm_to_min(day_start), hm_to_min(day_end)
    return a <= ls.hour * 60 + ls.minute and le.hour * 60 + le.minute <= b
