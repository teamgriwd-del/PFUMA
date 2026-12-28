"""GA5067 collars, paddocks and breach alerts: database tables + HTTP routes.

How it fits together:
  1. GRIWD registers a collar (admin) -> it gets a secret URL token and a
     claim code. GRIWD types the AT commands from the setup sheet into the
     vendor's BLE app once, so the collar reports to PFUMA by itself (LTE).
  2. The farmer scans the QR sticker (or types the claim code) -> the collar
     is theirs, linked to an animal and their paddock. No Bluetooth.
  3. The collar POSTs frames to /iot/ga5067/<token>/up. We decode them
     (ga5067.py), store positions, run the boundary rules (geofence.py), and
     raise in-app notifications.
  4. Settings the farmer changes are queued and handed to the collar the
     next time it calls /iot/ga5067/<token>/down.

The legacy /iot-devices, /iot/telemetry and iot_* tables belong to the old
custom collar + base station and are left untouched.
"""

import json
import math
import os
import random
import secrets
import time
import datetime
from decimal import Decimal

from flask import g, jsonify, request, Response

import pymysql

import activity
import ga5067
import geofence as gf
import officers

PUBLIC_URL = os.environ.get('PFUMA_PUBLIC_URL', 'https://38-247-146-172.sslip.io:8443').rstrip('/')

# Reporting presets the farmer picks from ("how fast do you want to know?").
# Battery figures scale the vendor's LTE Cat-1 spec: ~2 years at one fix an
# hour, ~1 year at one every 30 minutes.
PRESETS = {
    'demo':     {'interval': 2,  'steps': 0,   'label': 'Demo: every 2 minutes', 'battery': 'a few weeks'},
    'fast':     {'interval': 10, 'steps': 120, 'label': 'Every 10 minutes',      'battery': 'about 4 months'},
    'balanced': {'interval': 30, 'steps': 120, 'label': 'Every 30 minutes',      'battery': 'about 1 year'},
    'saver':    {'interval': 60, 'steps': 120, 'label': 'Every hour',            'battery': 'about 2 years'},
    # "Pause tracking". The GA5067 can't be switched off remotely (only with
    # its magnet), and it only picks up commands when it reports. So a paused
    # collar still checks in twice a day, which keeps "Resume" possible.
    'paused':   {'interval': 720, 'steps': 120, 'label': 'Paused: checks in every 12 hours', 'battery': 'several years',
                 'hidden': True},
}
PAUSED = 'paused'
# A phone that stands in for a collar (see /collars/phone): same pipeline, its own serial prefix.
PHONE_PREFIX = 'PFT-'          # new trackers; 'PHONE-' was used on 2026-12-09 and still counts
PHONE_PREFIXES = ('PFT-', 'PHONE-')
MAX_PHONE_TRACKERS = 3
PHONE_MAX_ACCURACY_M = 40   # rougher fixes are skipped, so the fence check doesn't jump about
PHONE_QUIET_S = 120


def is_phone(col):
    return str(col.get('serial') or '').startswith(PHONE_PREFIXES)
# Battery: the collar reports volts and percent in every message. Its
# Li-SOCl2 cell sits near 3.6 V most of its life and falls fast at the end.
BATTERY_LOW_PCT, BATTERY_CRITICAL_PCT = 20, 10


def battery_level(pct, volts):
    """'good' / 'low' / 'critical' / None (not heard yet), for the colour and the advice."""
    if pct is None and volts is None:
        return None
    v = float(volts) if volts is not None else None
    if (pct is not None and pct < BATTERY_CRITICAL_PCT) or (v is not None and 0 < v < 3.2):
        return 'critical'
    if (pct is not None and pct < BATTERY_LOW_PCT) or (v is not None and 0 < v < 3.4):
        return 'low'
    return 'good'
# "Track live": the collar reports every minute (the fastest the GA5067 allows,
# per its AT-command PDF) for a while, then goes back to the farmer's setting.
LIVE_DEFAULT_MIN, LIVE_MAX_MIN = 30, 120
LIVE_PURPOSE = 'Setting: live tracking, every minute'
ZW_UTC_OFFSET_H = 2   # the collar's clock is set to Zimbabwe time at claim (AT+TIMEZONE=2 / 0xC0)
CODE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'  # no 0/O/1/I/L: easy to read off a sticker


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS paddocks (
      id         INT AUTO_INCREMENT PRIMARY KEY,
      owner_id   INT NOT NULL,
      name       VARCHAR(80) NOT NULL,
      polygon    TEXT NOT NULL,              -- JSON [[lat, lon], ...]
      buffer_m   INT NOT NULL DEFAULT 15,    -- GPS-error allowance before "outside" counts
      area_ha    DECIMAL(9,2),
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS collars (
      id            INT AUTO_INCREMENT PRIMARY KEY,
      serial        VARCHAR(40) NOT NULL UNIQUE,  -- as printed on the collar label
      model         VARCHAR(30) NOT NULL DEFAULT 'GA5067-LTE',
      token         VARCHAR(64) NOT NULL UNIQUE,  -- secret URL path: identifies + authenticates the collar
      claim_code    VARCHAR(16) NOT NULL UNIQUE,  -- on the farmer's QR sticker
      is_demo       BOOLEAN NOT NULL DEFAULT FALSE,
      owner_id      INT NULL,
      animal_id     INT NULL,
      paddock_id    INT NULL,
      label         VARCHAR(60),
      preset        VARCHAR(12) NOT NULL DEFAULT 'balanced',
      transport     VARCHAR(40),                  -- how this collar formats HTTP bodies, learned from its first uplink
      last_seen_at  TIMESTAMP NULL,
      last_fix_at   DATETIME NULL,                -- UTC, from the collar's GPS
      last_lat      DECIMAL(10,7),
      last_lon      DECIMAL(10,7),
      last_dist_m   DECIMAL(9,1),                 -- + inside / - outside the paddock
      battery_pct   INT,
      battery_v     DECIMAL(4,2),
      temp_c        DECIMAL(5,2),
      humidity_pct  INT,
      steps         INT,
      alarm_byte    INT NOT NULL DEFAULT 0,
      firmware      VARCHAR(20),
      zone_state    VARCHAR(4),
      out_streak    INT NOT NULL DEFAULT 0,
      quiet_alerted_at TIMESTAMP NULL,
      demo_step     INT NOT NULL DEFAULT 0,       -- demo collars: decimetres walked along the demo path
      live_until    TIMESTAMP NULL,               -- "Track live" ends at this time (set when the collar picks it up)
      live_minutes  INT NULL,                     -- "Track live" asked for this long, not yet picked up
      next_rid      INT NOT NULL DEFAULT 1,       -- next downlink request id (1-250)
      apn           VARCHAR(60),                  -- the SIM's APN, for the setup sheet
      resume_preset VARCHAR(12) NULL,             -- while paused: the setting to go back to
      hb_steps_seen TINYINT NOT NULL DEFAULT 0,   -- a heartbeat (0x03) has carried steps > 0: its step field is real
      still_since   DATETIME NULL,                -- UTC: start of the window the 'not moving' alert fired for
      still_alerted_at TIMESTAMP NULL,            -- 'not moving' alert sent for this still spell
      created_by    INT NULL,
      created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      claimed_at    TIMESTAMP NULL,
      FOREIGN KEY (owner_id)   REFERENCES users(id)    ON DELETE SET NULL,
      FOREIGN KEY (animal_id)  REFERENCES animals(id)  ON DELETE SET NULL,
      FOREIGN KEY (paddock_id) REFERENCES paddocks(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS collar_positions (
      id          BIGINT AUTO_INCREMENT PRIMARY KEY,
      collar_id   INT NOT NULL,
      fix_time    DATETIME NOT NULL,            -- UTC
      lat         DECIMAL(10,7) NOT NULL,
      lon         DECIMAL(10,7) NOT NULL,
      speed_kmh   INT,
      heading     INT,
      altitude_m  INT,
      steps       INT,
      dist_m      DECIMAL(9,1),
      received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      KEY idx_collar_positions (collar_id, fix_time),
      FOREIGN KEY (collar_id) REFERENCES collars(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS collar_events (
      id         INT AUTO_INCREMENT PRIMARY KEY,
      collar_id  INT NOT NULL,
      owner_id   INT NULL,
      kind       VARCHAR(20) NOT NULL,         -- breach, returned, removed, low_battery, powered_off, sos, quiet, back_online
      title      VARCHAR(150) NOT NULL,
      message    VARCHAR(300) NOT NULL,
      lat        DECIMAL(10,7),
      lon        DECIMAL(10,7),
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      ack_at     TIMESTAMP NULL,
      KEY idx_collar_events_owner (owner_id, ack_at),
      FOREIGN KEY (collar_id) REFERENCES collars(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS collar_commands (
      id         INT AUTO_INCREMENT PRIMARY KEY,
      collar_id  INT NOT NULL,
      request_id INT,
      frame_hex  VARCHAR(200) NOT NULL,
      purpose    VARCHAR(80) NOT NULL,
      status     ENUM('pending','sent','acked','failed') NOT NULL DEFAULT 'pending',
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      sent_at    TIMESTAMP NULL,
      acked_at   TIMESTAMP NULL,
      KEY idx_collar_commands (collar_id, status),
      FOREIGN KEY (collar_id) REFERENCES collars(id) ON DELETE CASCADE
    )""",
    # Every request that reaches a collar URL, kept raw. This is how we learn
    # what a real GA5067 actually sends (body format, headers, IMEI).
    """CREATE TABLE IF NOT EXISTS collar_activity (
      collar_id   INT NOT NULL,
      fix_time    DATETIME NOT NULL,            -- UTC, the collar's report time
      kind        VARCHAR(10) NOT NULL,         -- position / heartbeat
      steps       INT NOT NULL,                 -- the collar's accumulated step count
      received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY (collar_id, fix_time, kind),  -- a resent frame is stored once
      FOREIGN KEY (collar_id) REFERENCES collars(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS collar_alert_settings (
      owner_id      INT PRIMARY KEY,
      still_enabled TINYINT NOT NULL DEFAULT 0,
      still_hours   INT NOT NULL DEFAULT 3,
      day_start     CHAR(5) NOT NULL DEFAULT '06:00',
      day_end       CHAR(5) NOT NULL DEFAULT '18:00',
      share_with_vets TINYINT NOT NULL DEFAULT 0,  -- vets in the farmer's province see these collars
      updated_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS collar_raw_uplinks (
      id          BIGINT AUTO_INCREMENT PRIMARY KEY,
      token       VARCHAR(64),
      collar_id   INT NULL,
      direction   VARCHAR(4) NOT NULL,          -- up / down
      method      VARCHAR(8),
      remote_ip   VARCHAR(64),
      headers     TEXT,
      body_hex    TEXT,
      result      VARCHAR(400),
      received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      KEY idx_collar_raw (collar_id, received_at)
    )""",
]


def ensure_schema(c):
    for ddl in SCHEMA:
        c.execute(ddl)
    # Columns added after the first version of these tables.
    for table, column, ddl in [
        ('collars', 'live_until', 'ALTER TABLE collars ADD COLUMN live_until TIMESTAMP NULL'),
        ('collars', 'live_minutes', 'ALTER TABLE collars ADD COLUMN live_minutes INT NULL'),
        ('collars', 'next_rid', 'ALTER TABLE collars ADD COLUMN next_rid INT NOT NULL DEFAULT 1'),
        ('collars', 'apn', 'ALTER TABLE collars ADD COLUMN apn VARCHAR(60)'),
        ('collars', 'setup_started_at', 'ALTER TABLE collars ADD COLUMN setup_started_at TIMESTAMP NULL'),
        ('collars', 'resume_preset', 'ALTER TABLE collars ADD COLUMN resume_preset VARCHAR(12) NULL'),
        ('collars', 'hb_steps_seen', 'ALTER TABLE collars ADD COLUMN hb_steps_seen TINYINT NOT NULL DEFAULT 0'),
        ('collars', 'still_since', 'ALTER TABLE collars ADD COLUMN still_since DATETIME NULL'),
        ('collars', 'still_alerted_at', 'ALTER TABLE collars ADD COLUMN still_alerted_at TIMESTAMP NULL'),
        ('collar_alert_settings', 'share_with_vets',
         'ALTER TABLE collar_alert_settings ADD COLUMN share_with_vets TINYINT NOT NULL DEFAULT 0'),
    ]:
        c.execute("""SELECT COUNT(*) AS n FROM information_schema.COLUMNS
                     WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s""", (table, column))
        r = c.fetchone()
        if not (r['n'] if isinstance(r, dict) else r[0]):
            c.execute(ddl)


# ── helpers ──────────────────────────────────────────────────────────

def _clean(v):
    if isinstance(v, Decimal):
        return float(v)
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d %H:%M:%S')
    return v


def _row(r):
    return {k: _clean(v) for k, v in r.items()} if r else r


def _new_code(c):
    while True:
        code = 'PF-' + ''.join(secrets.choice(CODE_ALPHABET) for _ in range(4)) + '-' + \
               ''.join(secrets.choice(CODE_ALPHABET) for _ in range(4))
        c.execute("SELECT 1 FROM collars WHERE claim_code=%s", (code,))
        if not c.fetchone():
            return code


def _norm_code(code):
    raw = ''.join(ch for ch in (code or '').upper() if ch.isalnum())
    if raw.startswith('PF'):
        raw = raw[2:]
    return f'PF-{raw[:4]}-{raw[4:8]}' if len(raw) == 8 else None


def _norm_serial(serial):
    return ''.join(ch for ch in (serial or '').strip().upper() if ch.isalnum() or ch in '-_')[:40]


def _norm_apn(apn):
    return ''.join(ch for ch in (apn or '').strip() if ch.isalnum() or ch in '.-_')[:60]


def _ago(seconds):
    if seconds is None:
        return 'never'
    s = int(seconds)
    if s < 90:
        return 'just now'
    if s < 3600:
        return f'{s // 60} minutes ago'
    if s < 172800:
        h = s // 3600
        return f'{h} hour{"s" if h != 1 else ""} ago'
    return f'{s // 86400} days ago'


def quiet_after_s(preset):
    """How long without a call from the collar before we say it's gone quiet:
    three missed reports plus 10 minutes of slack."""
    return PRESETS.get(preset, PRESETS['balanced'])['interval'] * 60 * 3 + 600


def _collar_name(c, collar):
    if collar.get('animal_id'):
        c.execute("SELECT name, tag_id FROM animals WHERE id=%s", (collar['animal_id'],))
        a = c.fetchone()
        if a:
            return a['name'] or a['tag_id'] or 'Your animal'
    return collar.get('label') or f"Collar {collar['serial']}"


def _paddock(c, paddock_id):
    if not paddock_id:
        return None
    c.execute("SELECT * FROM paddocks WHERE id=%s", (paddock_id,))
    p = c.fetchone()
    if p:
        p['polygon'] = json.loads(p['polygon'])
    return p


def _queue(c, collar_id, frame, purpose, request_id=None):
    c.execute("""INSERT INTO collar_commands (collar_id, request_id, frame_hex, purpose)
                 VALUES (%s,%s,%s,%s)""", (collar_id, request_id, frame.hex().upper(), purpose))


RID_REST_DAYS = 7


def _next_request_id(c, collar_id):
    """Request ids are one byte (1-250) and the collar echoes only that id in
    its answer, so an answer can't say which command it belongs to if the id
    was used twice. A per-collar counter that skips ids still in use.

    Assumption (GA5067 protocol limit, not something code can remove): a
    command unanswered for a day is marked failed, and its id then rests for
    RID_REST_DAYS before reuse. An answer arriving within that time still
    finds its own command; one arriving later than that could be taken for a
    newer command with the same id. A collar that has been away for over a
    week answers its old commands long before that matters, because pending
    commands are only sent when it checks in."""
    c.execute("SELECT next_rid FROM collars WHERE id=%s FOR UPDATE", (collar_id,))
    r = c.fetchone()
    rid = (r and r.get('next_rid')) or 1
    c.execute("""UPDATE collar_commands SET status='failed'
                  WHERE collar_id=%s AND status='sent' AND sent_at < NOW() - INTERVAL 1 DAY""", (collar_id,))
    c.execute("""SELECT id, request_id FROM collar_commands
                  WHERE collar_id=%s AND request_id IS NOT NULL AND status IN ('pending','sent')
                  ORDER BY id""", (collar_id,))
    rows = c.fetchall()
    c.execute(f"""SELECT DISTINCT request_id FROM collar_commands
                   WHERE collar_id=%s AND request_id IS NOT NULL AND status='failed'
                     AND sent_at > NOW() - INTERVAL {RID_REST_DAYS} DAY""", (collar_id,))
    resting = {x['request_id'] for x in c.fetchall()}
    in_use = {x['request_id'] for x in rows} | resting
    if len(in_use) >= 250:
        in_use = {x['request_id'] for x in rows}           # cut the rest short before giving anything up
    if len(in_use) >= 250:
        # Every id is taken (a collar that never answers): give up on the
        # oldest unanswered command and take its id.
        oldest = rows[0]
        c.execute("UPDATE collar_commands SET status='failed' WHERE id=%s", (oldest['id'],))
        in_use.discard(oldest['request_id'])
        rid = oldest['request_id']
    for _ in range(250):
        if rid not in in_use:
            break
        rid = rid % 250 + 1
    c.execute("UPDATE collars SET next_rid=%s WHERE id=%s", (rid % 250 + 1, collar_id))
    return rid


def queue_preset(c, collar_id, preset):
    """Replace any unsent reporting settings with the new preset's. (The clock
    command is labelled 'Clock:' so a preset change never drops it.)"""
    p = PRESETS[preset]
    c.execute("DELETE FROM collar_commands WHERE collar_id=%s AND status='pending' AND purpose LIKE 'Setting:%%'",
              (collar_id,))
    rid = _next_request_id(c, collar_id)
    _queue(c, collar_id, ga5067.set_schedule(rid, [{'interval_min': p['interval'], 'start': '00:00', 'end': '23:59'}]),
           f"Setting: report {p['label'].lower()}", rid)
    rid = _next_request_id(c, collar_id)
    _queue(c, collar_id, ga5067.set_step_threshold(rid, p['steps']),
           'Setting: fix even when standing still' if p['steps'] == 0 else 'Setting: skip fixes when resting', rid)


# Commands still on their way to the collar, and whether the waiting ones
# undo a pause the collar has already taken up (so the page can say
# "resuming…"). Used in the farmer's and the admin's collar lists.
WAITING_SQL = """
    (SELECT COUNT(*) FROM collar_commands cc WHERE cc.collar_id=col.id AND cc.status IN ('pending','sent')) AS settings_waiting,
    (SELECT COUNT(*) FROM collar_commands cc WHERE cc.collar_id=col.id AND cc.status IN ('pending','sent')
        AND cc.purpose LIKE 'Setting: report%%') AS schedule_waiting,
    (col.preset <> 'paused'
     AND EXISTS (SELECT 1 FROM collar_commands cc WHERE cc.collar_id=col.id AND cc.status IN ('pending','sent')
                    AND cc.purpose LIKE 'Setting: report%%')
     -- the schedule the collar had (or was being sent) before the one now waiting
     AND (SELECT c3.purpose FROM collar_commands c3 WHERE c3.collar_id=col.id AND c3.status IN ('acked','sent')
             AND c3.purpose LIKE 'Setting: report%%'
             AND c3.id < (SELECT MAX(c4.id) FROM collar_commands c4 WHERE c4.collar_id=col.id
                           AND c4.status IN ('pending','sent') AND c4.purpose LIKE 'Setting: report%%')
           ORDER BY c3.id DESC LIMIT 1) LIKE 'Setting: report paused%%') AS was_paused"""


def set_paused(c, collar, pause):
    """Pause or resume tracking. Returns the new preset. Takes effect when the
    collar next reports (it can't be reached in between)."""
    cid = collar['id']
    if pause:
        if collar['preset'] == PAUSED:
            return PAUSED
        c.execute("""UPDATE collars SET resume_preset=%s, preset=%s, live_until=NULL, live_minutes=NULL
                      WHERE id=%s""", (collar['preset'], PAUSED, cid))
        new = PAUSED
    else:
        if collar['preset'] != PAUSED:
            return collar['preset']
        new = collar.get('resume_preset') or ('demo' if collar.get('is_demo') else 'balanced')
        # Fence state starts fresh: the animal may have moved a lot while paused.
        c.execute("""UPDATE collars SET preset=%s, resume_preset=NULL, zone_state=NULL, out_streak=0,
                       still_since=NULL, still_alerted_at=NULL WHERE id=%s""", (new, cid))
    if not collar.get('is_demo'):
        queue_preset(c, cid, new)
    return new


STOLEN_COLLAR = "This animal is reported stolen: its collar stays on and tracking until the report is closed."


STOLEN_ANIMAL = ("This animal is reported stolen. A collar can't be put on it until the report is closed, "
                 "so the police case keeps the collar it started with.")


def animal_stolen(c, animal_id):
    import theft   # theft imports this module
    return bool(theft.open_report(c, animal_id))


def collar_stolen(c, collar_id):
    """Is this collar on an animal with an open theft report (backend/theft.py)?"""
    c.execute("SELECT 1 FROM theft_reports WHERE collar_id=%s AND status='open' LIMIT 1", (collar_id,))
    return c.fetchone() is not None


def release_collar(c, collar_id):
    """Unlink a collar from its farmer. The sticker keeps working, so it can be linked again
    (e.g. sold with the animal). Its history stays, no longer shown to the old farmer."""
    c.execute("""UPDATE collars SET owner_id=NULL, animal_id=NULL, paddock_id=NULL, claimed_at=NULL,
                   zone_state=NULL, out_streak=0, live_until=NULL,
                   still_since=NULL, still_alerted_at=NULL WHERE id=%s""", (collar_id,))
    c.execute("UPDATE collar_events SET owner_id=NULL WHERE collar_id=%s", (collar_id,))


def queue_restart(c, collar_id):
    rid = _next_request_id(c, collar_id)
    _queue(c, collar_id, ga5067.restart(rid), 'Restart the collar', rid)


def zw_now():
    """The time on the collar's own clock (Zimbabwe, UTC+2)."""
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=ZW_UTC_OFFSET_H)


def live_periods(normal_min, start, minutes):
    """The collar's daily reporting windows for live tracking: every minute
    from `start` (collar clock) for `minutes`, its normal interval the rest of
    the day. Because the collar keeps time itself, it drops back to normal at
    the end of the window even if it has no signal then. (The windows repeat
    daily, so the server also puts the all-day setting back the next time the
    collar calls in: see end_live_if_due.)"""
    s = start.hour * 60 + start.minute
    e = s + minutes - 1                                  # last live minute
    hm = lambda m: f'{(m // 60) % 24:02d}:{m % 60:02d}'
    live, normal = {'interval_min': 1}, {'interval_min': normal_min}
    if e <= 1439:
        out = []
        if s > 0:
            out.append({**normal, 'start': '00:00', 'end': hm(s - 1)})
        out.append({**live, 'start': hm(s), 'end': hm(e)})
        if e < 1439:
            out.append({**normal, 'start': hm(e + 1), 'end': '23:59'})
        return out
    e -= 1440                                            # crosses midnight
    return [{**live, 'start': '00:00', 'end': hm(e)},
            {**normal, 'start': hm(e + 1), 'end': hm(s - 1)},
            {**live, 'start': hm(s), 'end': '23:59'}]


def start_live(c, collar, minutes):
    """Ask for live tracking. The window is fixed when the collar actually
    picks the command up (ga5067_downlink), so a collar that checks in 25
    minutes later still gets its full 30 minutes."""
    cid = collar['id']
    normal = PRESETS.get(collar['preset'], PRESETS['balanced'])['interval']
    c.execute("DELETE FROM collar_commands WHERE collar_id=%s AND status='pending' AND purpose LIKE 'Setting:%%'", (cid,))
    rid = _next_request_id(c, cid)
    _queue(c, cid, ga5067.set_schedule(rid, live_periods(normal, zw_now(), minutes)), LIVE_PURPOSE, rid)
    rid = _next_request_id(c, cid)
    _queue(c, cid, ga5067.set_step_threshold(rid, 0), 'Setting: fix even when standing still', rid)
    c.execute("SELECT 1 FROM collar_commands WHERE collar_id=%s AND status='pending' AND purpose='Find it now'", (cid,))
    if not c.fetchone():
        _queue(c, cid, ga5067.trigger_fix(), 'Find it now')
    c.execute("UPDATE collars SET live_minutes=%s, live_until=NULL WHERE id=%s", (minutes, cid))


def end_live_if_due(c, collar):
    """Live tracking has run its time: put the farmer's own setting back."""
    c.execute("""UPDATE collars SET live_until=NULL, live_minutes=NULL
                  WHERE id=%s AND live_until IS NOT NULL AND live_until < NOW()""", (collar['id'],))
    if c.rowcount:
        queue_preset(c, collar['id'], collar['preset'])


# ── ingest: the single path every frame takes (real collar or demo) ──

def _event(c, create_notification, collar, kind, title, message, lat=None, lon=None, notify=True):
    c.execute("""INSERT INTO collar_events (collar_id, owner_id, kind, title, message, lat, lon)
                 VALUES (%s,%s,%s,%s,%s,%s,%s)""",
              (collar['id'], collar.get('owner_id'), kind, title, message, lat, lon))
    if notify and collar.get('owner_id'):
        create_notification(c, collar['owner_id'], f'collar_{kind}', title[:150], message[:300],
                            animal_id=collar.get('animal_id'))


ALARM_EVENTS = {
    'removed':     ('⚠️ Collar taken off {name}', "The collar on {name} says it was taken off. If you didn't do this, check on the animal now."),
    'sos':         ('🆘 SOS from {name}\'s collar', "Someone pressed the SOS on {name}'s collar. Go and check."),
    'low_battery': ('🔋 Collar battery low: {name}', "The collar on {name} is at {pct}% battery. Replace the battery soon so you don't lose tracking."),
    'powered_off': ('⏻ Collar switched off: {name}', "The collar on {name} was switched off. Tracking has stopped until it's switched back on."),
}


def ingest(c, create_notification, collar, frames):
    """Apply decoded frames to one collar. `collar` is its DB row (dict)."""
    name = _collar_name(c, collar)
    paddock = _paddock(c, collar.get('paddock_id'))
    state = {'zone_state': collar.get('zone_state'), 'out_streak': collar.get('out_streak') or 0}
    prev_alarm = collar.get('alarm_byte') or 0
    last_fix = _clean(collar.get('last_fix_at'))
    updates = {}

    if collar.get('quiet_alerted_at'):
        _event(c, create_notification, collar, 'back_online', f'📶 {name} is reporting again',
               f"The collar on {name} is sending again.", notify=False)
        updates['quiet_alerted_at'] = None

    positions = sorted((f for f in frames if f['kind'] == 'position'), key=lambda f: f['fix_time'])
    others = [f for f in frames if f['kind'] != 'position']

    for f in positions:
        dist = gf.signed_distance_m(f['lat'], f['lon'], paddock['polygon']) if paddock else None
        c.execute("""INSERT INTO collar_positions (collar_id, fix_time, lat, lon, speed_kmh, heading, altitude_m, steps, dist_m)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (collar['id'], f['fix_time'], f['lat'], f['lon'], f['speed_kmh'], f['heading'],
                   f['altitude_m'], f['steps'], None if dist is None else round(dist, 1)))
        if last_fix and f['fix_time'] <= last_fix:
            continue  # an old fix resent after a coverage gap: keep it for the trail, don't alert on it
        last_fix = f['fix_time']
        updates.update(last_fix_at=f['fix_time'], last_lat=f['lat'], last_lon=f['lon'],
                       last_dist_m=None if dist is None else round(dist, 1))
        # Paused: keep the position, but no fence warnings (the farmer switched them off).
        if paddock and collar.get('preset') != PAUSED:
            state, ev = gf.evaluate(state, dist, paddock['buffer_m'])
            if ev == 'breach':
                _event(c, create_notification, collar, 'breach', f"🚨 {name} has left {paddock['name']}",
                       f"{name} is {gf.describe_distance(dist)} outside {paddock['name']}. Go and check, or open "
                       f"Collars to see where.", f['lat'], f['lon'])
            elif ev == 'returned':
                _event(c, create_notification, collar, 'returned', f"✅ {name} is back in {paddock['name']}",
                       f"{name} has come back inside {paddock['name']}.", f['lat'], f['lon'])

    for f in frames:
        if 'battery_pct' in f:
            updates.update(battery_pct=f['battery_pct'], battery_v=f['battery_v'])
        if 'temp_c' in f:
            updates.update(temp_c=f['temp_c'], humidity_pct=f['humidity_pct'], steps=f['steps'])
        if 'alarm_byte' in f:
            new = f['alarm_byte']
            for bit, key in ((2, 'removed'), (0, 'sos'), (1, 'low_battery'), (3, 'powered_off')):
                if new & (1 << bit) and not prev_alarm & (1 << bit):
                    title, msg = ALARM_EVENTS[key]
                    pct = f.get('battery_pct', '?')
                    if key == 'low_battery':
                        volts = f' ({f["battery_v"]:.2f} V)' if f.get('battery_v') is not None else ''
                        when = 'now' if isinstance(pct, int) and pct < BATTERY_CRITICAL_PCT else 'soon'
                        msg = (f"The collar on {{name}} is at {{pct}}% battery{volts}. Replace the battery {when} "
                               f"so you don't lose tracking.")
                    _event(c, create_notification, collar, key, title.format(name=name),
                           msg.format(name=name, pct=pct), updates.get('last_lat'), updates.get('last_lon'))
            # Alarm frames are one-off reports; position/heartbeat frames carry the current state.
            prev_alarm = (prev_alarm | new) if f['kind'] == 'alarm' else new
            updates['alarm_byte'] = prev_alarm

    for f in others:
        if f['kind'] == 'version':
            updates['firmware'] = f['firmware']
        elif f['kind'] == 'response' and f.get('request_id') is not None:
            # Its own command: still 'sent', or given up on but its id still resting (see _next_request_id).
            c.execute(f"""UPDATE collar_commands SET status=%s, acked_at=NOW()
                           WHERE collar_id=%s AND request_id=%s
                             AND (status='sent' OR (status='failed' AND acked_at IS NULL
                                  AND sent_at > NOW() - INTERVAL {RID_REST_DAYS} DAY))
                           ORDER BY id DESC LIMIT 1""",
                      ('acked' if f['ok'] else 'failed', collar['id'], f['request_id']))

    updates.update(zone_state=state['zone_state'], out_streak=state['out_streak'])
    sets = ', '.join(f'{k}=%s' for k in updates)
    c.execute(f"UPDATE collars SET last_seen_at=NOW(){', ' + sets if sets else ''} WHERE id=%s",
              (*updates.values(), collar['id']))

    newest, hb_ok = record_activity(c, collar, frames)
    check_still(c, create_notification, collar, name, newest, hb_ok, prev_alarm)


# ── "Not moving" (trial): see activity.py and HANDOFF "Codex response: smart alerts" ──

def alert_settings(c, owner_id):
    c.execute("""SELECT still_enabled, still_hours, day_start, day_end, share_with_vets
                   FROM collar_alert_settings WHERE owner_id=%s""", (owner_id,))
    r = c.fetchone()
    cfg = dict(activity.DEFAULTS, share_with_vets=False)
    if r:
        cfg.update(still_enabled=bool(r['still_enabled']), still_hours=int(r['still_hours']),
                   day_start=r['day_start'], day_end=r['day_end'], share_with_vets=bool(r['share_with_vets']))
    return cfg


def notify_shared_vets(c, create_notification, owner_id, title, message, animal_id=None):
    """A farmer who shares their collars with vets: tell the verified vets for their province.
    Capped at 25 on purpose (a province has far fewer active vets); field-tier vets first,
    then by id, so the same vets always get the farm's warnings rather than a random 25.
    All of them can still see the farm under Shared collars."""
    c.execute("""SELECT v.id FROM users v JOIN users f ON f.id=%s
                  WHERE v.role='Veterinarian' AND v.verification_status='verified'
                    AND COALESCE(v.jurisdiction_province, v.province) = f.province
                    AND (v.avatar_seed <=> %s) = (f.avatar_seed <=> %s)      -- demo vets hear about demo farms only
                  ORDER BY (v.officer_tier = 'national'), v.id""", (owner_id, officers.DEMO_MARKER, officers.DEMO_MARKER))
    for v in officers.reachable(c, [r['id'] for r in c.fetchall()], 'Veterinarian')[:25]:
        create_notification(c, v, 'collar_shared_alert', title[:150], message[:300], animal_id=animal_id)


def record_activity(c, collar, frames):
    """Keep every step reading (position and heartbeat), once each. Returns the
    newest report time in these frames and whether heartbeat steps are trusted."""
    hb_ok = bool(collar.get('hb_steps_seen'))
    newest = None
    for f in frames:
        if f['kind'] not in ('position', 'heartbeat') or f.get('steps') is None:
            continue
        if f['kind'] == 'heartbeat' and f['steps'] > 0 and not hb_ok:
            hb_ok = True     # the PDF calls this field "reserved"; this collar proves otherwise
            c.execute("UPDATE collars SET hb_steps_seen=1 WHERE id=%s", (collar['id'],))
        c.execute("INSERT IGNORE INTO collar_activity (collar_id, fix_time, kind, steps) VALUES (%s,%s,%s,%s)",
                  (collar['id'], f['fix_time'], f['kind'], f['steps']))
        t = activity.parse_t(f['fix_time'])
        newest = t if newest is None or t > newest else newest
    if newest is not None and random.random() < 0.05:     # retention: now and then is enough
        c.execute("DELETE FROM collar_activity WHERE collar_id=%s AND fix_time < %s",
                  (collar['id'], newest - datetime.timedelta(days=30)))
    return newest, hb_ok


def assess_collar(c, collar, end, hours, hb_ok):
    """activity.assess() over this collar's stored readings, for the window ending at `end`."""
    interval = PRESETS.get(collar.get('preset'), PRESETS['balanced'])['interval']
    lo = end - datetime.timedelta(minutes=hours * 60 + 2 * interval)
    kinds = ('position', 'heartbeat') if hb_ok else ('position',)
    c.execute(f"""SELECT fix_time, steps FROM collar_activity WHERE collar_id=%s AND fix_time >= %s AND fix_time <= %s
                   AND kind IN ({','.join(['%s'] * len(kinds))})""", (collar['id'], lo, end, *kinds))
    samples = [{'t': activity.parse_t(r['fix_time']), 'steps': r['steps']} for r in c.fetchall()]
    c.execute("SELECT fix_time, lat, lon FROM collar_positions WHERE collar_id=%s AND fix_time >= %s AND fix_time <= %s",
              (collar['id'], lo, end))
    fixes = [{'t': activity.parse_t(r['fix_time']), 'lat': float(r['lat']), 'lon': float(r['lon'])} for r in c.fetchall()]
    return activity.assess(samples, fixes, end, hours * 60, interval)


def check_still(c, create_notification, collar, name, newest, hb_ok, alarm_byte):
    """On each fresh report: alert once per still spell, clear silently on movement."""
    if newest is None or collar.get('is_demo') or not collar.get('owner_id'):
        return
    cfg = alert_settings(c, collar['owner_id'])
    if not cfg['still_enabled'] or collar.get('preset') == PAUSED:
        return
    alarms = ga5067.decode_alarm(alarm_byte or 0)
    if 'removed' in alarms or 'powered_off' in alarms:
        return
    interval = PRESETS.get(collar.get('preset'), PRESETS['balanced'])['interval']
    utc_now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    if utc_now - newest > datetime.timedelta(minutes=max(2 * interval, 15)):
        return                       # a backfilled old report: history only
    if newest - utc_now > activity.CLOCK_SKEW:
        return                       # the collar's clock is ahead: kept for diagnosis, never alerted on
    # Future-dated rows (a wrong clock) mustn't block the real, current ones.
    c.execute("SELECT MAX(fix_time) AS m FROM collar_activity WHERE collar_id=%s AND fix_time <= %s",
              (collar['id'], utc_now + activity.CLOCK_SKEW))
    m = c.fetchone()['m']
    if m is not None and activity.parse_t(m) > newest:
        return                       # out of order: a newer report is already in
    r = assess_collar(c, collar, newest, cfg['still_hours'], hb_ok)
    if r['state'] == 'moving':
        c.execute("UPDATE collars SET still_since=NULL, still_alerted_at=NULL WHERE id=%s AND still_alerted_at IS NOT NULL",
                  (collar['id'],))
    elif r['state'] == 'still' and activity.in_daytime(r['since'], newest, cfg['day_start'], cfg['day_end']):
        # The UPDATE is the guard: two reports at once can't both fire.
        c.execute("UPDATE collars SET still_since=%s, still_alerted_at=NOW() WHERE id=%s AND still_alerted_at IS NULL",
                  (r['since'], collar['id']))
        if c.rowcount:
            h = cfg['still_hours']
            since = activity.local(r['since']).strftime('%H:%M')
            c.execute("SELECT last_lat, last_lon FROM collars WHERE id=%s", (collar['id'],))
            pos = c.fetchone() or {}
            _event(c, create_notification, collar, 'not_moving', f"🐄 {name} hasn't moved for {h} hours",
                   f"{name}'s collar counted fewer than {activity.STILL_STEPS_MAX} steps since {since} and it hasn't "
                   f"changed place. Resting can be normal, but {name} may need checking. Check the animal, and that "
                   f"the collar is still on.", pos.get('last_lat'), pos.get('last_lon'))
            if cfg.get('share_with_vets'):
                c.execute("SELECT full_name, district FROM users WHERE id=%s", (collar['owner_id'],))
                f = c.fetchone() or {}
                notify_shared_vets(c, create_notification, collar['owner_id'],
                                   f"🐄 {f.get('full_name', 'A farmer')}'s {name} hasn't moved for {h} hours",
                                   f"Shared with you by the farmer{' in ' + f['district'] if f.get('district') else ''}: "
                                   f"fewer than {activity.STILL_STEPS_MAX} steps since {since}. See Shared collars.",
                                   collar.get('animal_id'))


def process_body(c, create_notification, collar, body):
    """Decode an HTTP body and ingest it. Returns (summary, transport)."""
    payload, transport = ga5067.extract_payload(body)
    frames = [ga5067.decode_frame(f) for f in ga5067.split_frames(payload)]
    ingest(c, create_notification, collar, frames)
    if collar.get('transport') != transport:
        c.execute("UPDATE collars SET transport=%s WHERE id=%s", (transport, collar['id']))
    return ', '.join(f['kind'] for f in frames), transport


# ── demo walk: a continuous walk out of the paddock and back ─────────

DEMO_OUT_M = 45   # how far past the fence the demo animal wanders


def _demo_frame(paddock):
    """Local metric frame (x east, y north, metres) centred on the paddock,
    plus the converters back to lat/lon."""
    poly = paddock['polygon']
    lat0 = sum(p[0] for p in poly) / len(poly)
    lon0 = sum(p[1] for p in poly) / len(poly)
    k = math.cos(math.radians(lat0))
    to_xy = lambda lat, lon: ((lon - lon0) * gf.EARTH_M_PER_DEG_LON * k, (lat - lat0) * gf.EARTH_M_PER_DEG_LAT)
    to_ll = lambda x, y: (lat0 + y / gf.EARTH_M_PER_DEG_LAT, lon0 + x / (gf.EARTH_M_PER_DEG_LON * k))
    return [to_xy(*p) for p in poly], to_ll


_DEMO_PATHS = {}


def demo_path(paddock):
    """A closed walk in metres: grazing inside, out through one fence to 45 m
    beyond, along a little, and back in. Works for odd shapes (L-shaped,
    long and narrow): each fence edge is tried, longest first, and the first
    one where the start is really inside and the way out really is outside
    is used. Returns (waypoints_xy, to_latlon)."""
    key = json.dumps(paddock['polygon'])
    if key in _DEMO_PATHS:
        return _DEMO_PATHS[key]
    poly = paddock['polygon']
    pts, to_ll = _demo_frame(paddock)
    sd = lambda x, y: gf.signed_distance_m(*to_ll(x, y), poly)     # + inside, - outside
    along = lambda p, q, n=12: [(p[0] + (q[0] - p[0]) * i / n, p[1] + (q[1] - p[1]) * i / n) for i in range(1, n)]

    edges = sorted(zip(pts, pts[1:] + pts[:1]), key=lambda e: -math.hypot(e[1][0] - e[0][0], e[1][1] - e[0][1]))
    for (ax, ay), (bx, by) in edges:
        length = math.hypot(bx - ax, by - ay)
        if length < 2:
            continue
        tx, ty = (bx - ax) / length, (by - ay) / length
        mx, my = (ax + bx) / 2, (ay + by) / 2
        wx, wy = -ty, tx                                   # a normal; flip it to point inside
        if sd(mx + wx, my + wy) < 0:
            wx, wy = -wx, -wy
        side = min(15.0, length * 0.3)
        for depth in (25.0, 15.0, 8.0, 4.0):
            S = (mx + wx * depth, my + wy * depth)
            M = (mx, my)
            O = (mx - wx * DEMO_OUT_M, my - wy * DEMO_OUT_M)
            O2 = (O[0] + tx * side, O[1] + ty * side)
            M2 = (mx + tx * side, my + ty * side)
            R = (M2[0] + wx * min(10.0, depth), M2[1] + wy * min(10.0, depth))
            ok = (sd(*S) >= depth * 0.6 and sd(*R) > 1.5
                  and all(sd(*q) > 0 for q in along(S, M))            # starts inside, walks to the fence
                  and all(sd(*q) < 0 for q in along(M, O)[1:])        # and really goes out
                  and sd(*O) <= -DEMO_OUT_M * 0.8 and sd(*O2) < -10
                  and all(sd(*q) > 0 for q in along(R, S)))
            if ok:
                _DEMO_PATHS[key] = ([S, M, O, O2, M2, R, S], to_ll)
                return _DEMO_PATHS[key]
    # Nothing fits (a tiny or very odd paddock). Candidate starts: the point
    # deepest inside (grid search) and, for every edge, a point just inside
    # its middle. Keep only walks that are checked: start inside, the way to
    # the fence inside, the way out outside.
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    best, G = -1e9, None
    for i in range(41):
        for j in range(41):
            q = (min(xs) + (max(xs) - min(xs)) * i / 40, min(ys) + (max(ys) - min(ys)) * j / 40)
            d = sd(*q)
            if d > best:
                best, G = d, q
    exits, starts = [], ([G] if best > 0 else [])
    for (ax, ay), (bx, by) in edges:
        length = math.hypot(bx - ax, by - ay)
        if length < 0.5:
            continue
        mx, my = (ax + bx) / 2, (ay + by) / 2
        nx, ny = (by - ay) / length, -(bx - ax) / length
        if sd(mx + nx * 0.1, my + ny * 0.1) > 0:          # make it point outwards
            nx, ny = -nx, -ny
        O = (mx + nx * DEMO_OUT_M, my + ny * DEMO_OUT_M)
        if sd(*O) < 0 and all(sd(*q) < 0 for q in along((mx, my), O)[1:]):
            exits.append(((mx, my), O))
        for off in (2.0, 1.0, 0.5, 0.2):
            q = (mx - nx * off, my - ny * off)
            if sd(*q) > 0:
                starts.append(q)
                break
    found = None
    for S in starts:
        for M, O in exits:
            if all(sd(*q) > -0.05 for q in along(S, M, 24)):
                score = sd(*O) - 0.1 * sd(*S)               # far outside, and a start well inside
                if found is None or score < found[0]:
                    found = (score, [S, M, O, M, S])   # back the same, checked, way
    if not found:
        raise DemoPathError()
    _DEMO_PATHS[key] = (found[1], to_ll)
    return _DEMO_PATHS[key]


class DemoPathError(ValueError):
    """No checked demo walk fits this paddock."""


def demo_point(paddock, s_m):
    """Where the demo animal is after walking `s_m` metres (the walk loops).
    Returns (lat, lon, heading_deg, loop_length_m). No random noise, so a
    1 m step shows on the map as exactly 1 m."""
    way, to_ll = demo_path(paddock)
    segs = [(a, b, math.hypot(b[0] - a[0], b[1] - a[1])) for a, b in zip(way, way[1:])]
    total = sum(l for _, _, l in segs)
    d = s_m % total
    for a, b, l in segs:
        if d <= l or (a, b, l) == segs[-1]:
            t = d / l if l else 0
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            heading = (math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) + 360) % 360
            lat, lon = to_ll(x, y)
            return lat, lon, heading, total
        d -= l


# ── routes ───────────────────────────────────────────────────────────

def register(app, get_db, require_auth, require_role, require_admin, limiter, create_notification):

    def _owned(c, collar_id):
        c.execute("SELECT * FROM collars WHERE id=%s", (collar_id,))
        col = c.fetchone()
        if not col or (col['owner_id'] != g.current_user['id'] and g.current_user['role'] != 'Admin'):
            return None
        return col

    def _log_raw(c, token, collar_id, direction, body, result):
        hdrs = {k: v for k, v in request.headers.items() if k.lower() not in ('cookie', 'authorization')}
        c.execute("""INSERT INTO collar_raw_uplinks (token, collar_id, direction, method, remote_ip, headers, body_hex, result)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (token[:64], collar_id, direction, request.method,
                   request.headers.get('X-Forwarded-For', request.remote_addr), json.dumps(hdrs)[:4000],
                   body[:2048].hex().upper(), result[:400]))
        if random.random() < 0.02:
            c.execute("DELETE FROM collar_raw_uplinks WHERE received_at < NOW() - INTERVAL 30 DAY")

    # ── Collar-facing (the device calls these; the token in the path is its key) ──

    @app.route('/iot/ga5067/<token>/up', methods=['POST', 'PUT'])
    @app.route('/api/iot/ga5067/<token>/up', methods=['POST', 'PUT'])
    @limiter.limit("120 per minute")
    def ga5067_uplink(token):
        body = request.get_data(cache=False)[:8192]
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM collars WHERE token=%s", (token,))
        collar = c.fetchone()
        if not collar:
            _log_raw(c, token, None, 'up', body, 'unknown collar token')
            db.commit(); db.close()
            return Response('unknown collar', status=404, mimetype='text/plain')
        try:
            summary, _ = process_body(c, create_notification, collar, body)
            result, status = f'ok: {summary}', 200
        except (ga5067.FrameError, ValueError, IndexError) as e:
            db.rollback()
            c.execute("UPDATE collars SET last_seen_at=NOW() WHERE id=%s", (collar['id'],))
            result, status = f'not decoded: {e}', 200  # 200 so the collar doesn't retry forever; we keep the raw bytes
        end_live_if_due(c, collar)
        _log_raw(c, token, collar['id'], 'up', body, result)
        db.commit(); db.close()
        return Response('OK', status=status, mimetype='text/plain')

    @app.route('/iot/ga5067/<token>/down', methods=['GET', 'POST'])
    @app.route('/api/iot/ga5067/<token>/down', methods=['GET', 'POST'])
    @limiter.limit("120 per minute")
    def ga5067_downlink(token):
        body = request.get_data(cache=False)[:8192]
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM collars WHERE token=%s", (token,))
        collar = c.fetchone()
        if not collar:
            _log_raw(c, token, None, 'down', body, 'unknown collar token')
            db.commit(); db.close()
            return Response('unknown collar', status=404, mimetype='text/plain')
        c.execute("UPDATE collars SET last_seen_at=NOW() WHERE id=%s", (collar['id'],))
        end_live_if_due(c, collar)
        c.execute("""SELECT * FROM collar_commands WHERE collar_id=%s AND status='pending'
                     ORDER BY id LIMIT 1""", (collar['id'],))
        cmd = c.fetchone()
        if not cmd:
            _log_raw(c, token, collar['id'], 'down', body, 'nothing queued')
            db.commit(); db.close()
            return Response(b'', status=200, mimetype='application/octet-stream')
        if cmd['purpose'] == LIVE_PURPOSE:
            minutes = collar.get('live_minutes') or LIVE_DEFAULT_MIN
            normal = PRESETS.get(collar['preset'], PRESETS['balanced'])['interval']
            frame = ga5067.set_schedule(cmd['request_id'], live_periods(normal, zw_now(), minutes))
            c.execute("UPDATE collar_commands SET frame_hex=%s WHERE id=%s", (frame.hex().upper(), cmd['id']))
            c.execute("UPDATE collars SET live_until = NOW() + INTERVAL %s MINUTE WHERE id=%s", (minutes, collar['id']))
            cmd['frame_hex'] = frame.hex().upper()
        out, ctype = ga5067.encode_response(bytes.fromhex(cmd['frame_hex']), collar.get('transport') or 'binary')
        c.execute("UPDATE collar_commands SET status='sent', sent_at=NOW() WHERE id=%s", (cmd['id'],))
        _log_raw(c, token, collar['id'], 'down', body, f"sent: {cmd['purpose']}")
        db.commit(); db.close()
        return Response(out, status=200, mimetype=ctype)

    # ── Farmer ──

    def _collar_view(c, col, now_s):
        seen = col.get('seen_s')
        fix = col.get('fix_s')
        # A PFUMA tracker sends every few seconds while its screen is open, so after
        # 2 minutes of silence it has been stopped: show "No update", not a stale
        # "Outside" that keeps the alarm going.
        quiet_limit = PHONE_QUIET_S if is_phone(col) else quiet_after_s(col['preset'])
        if col['last_seen_at'] is None:
            status = 'waiting'
        elif seen is not None and seen > quiet_limit:
            status = 'quiet'
        elif col['preset'] == PAUSED:
            status = 'paused'
        elif not col['paddock_id']:
            status = 'no_paddock'
        elif col['zone_state'] == 'out':
            status = 'outside'
        elif col['last_dist_m'] is not None and float(col['last_dist_m']) < 0:
            status = 'edge'
        else:
            status = 'inside'
        v = _row(col)
        v.update(
            status=status,
            seen_ago=_ago(seen), fix_ago=_ago(fix),
            alarms=ga5067.decode_alarm(col['alarm_byte'] or 0),
            preset_label=PRESETS.get(col['preset'], PRESETS['balanced'])['label'],
            preset_battery=PRESETS.get(col['preset'], PRESETS['balanced'])['battery'],
        )
        left = col.get('live_left_s')
        v['live_left_min'] = math.ceil(left / 60) if left is not None and left > 0 else None
        # Asked for, but the collar hasn't checked in to pick it up yet.
        v['live_requested'] = bool(col.get('live_minutes')) and col.get('live_until') is None
        v['every_min'] = PRESETS.get(col['preset'], PRESETS['balanced'])['interval']
        v.update(_power_view(col))
        v['stolen'] = bool(col.get('stolen_open'))
        v['is_phone'] = is_phone(col)
        v['not_moving_since'] = (activity.local(activity.parse_t(col['still_since'])).strftime('%H:%M')
                                 if col.get('still_alerted_at') and col.get('still_since') else None)
        for k in ('token', 'seen_s', 'fix_s', 'live_left_s', 'live_until', 'live_minutes', 'next_rid', 'apn',
                  'demo_step', 'out_streak', 'created_by', 'resume_preset', 'was_paused', 'schedule_waiting',
                  'still_since', 'still_alerted_at', 'hb_steps_seen', 'stolen_open'):
            v.pop(k, None)
        return v

    def _power_view(col):
        """Battery and pause state, shared by the farmer's and the admin's views."""
        # Only the reporting-schedule command decides "pausing…" / "resuming…".
        # (The collar takes one command per check-in, so others may queue behind it.)
        waiting = int(col.get('schedule_waiting') or 0)
        paused = col['preset'] == PAUSED
        seen = col.get('seen_s')
        # When it reports next, on the setting it is still running (the old one while a change waits).
        running = PRESETS.get(col.get('resume_preset') if paused and waiting else
                              (PAUSED if (not paused and waiting and col.get('was_paused')) else col['preset']),
                              PRESETS['balanced'])['interval']
        next_min = max(0, math.ceil((running * 60 - seen) / 60)) if seen is not None else None
        alarms = ga5067.decode_alarm(col['alarm_byte'] or 0)
        return {
            'paused': paused,
            'pause_pending': paused and waiting > 0,
            'resume_pending': (not paused) and waiting > 0 and bool(col.get('was_paused')),
            'next_checkin_min': next_min,
            'battery_v': float(col['battery_v']) if col.get('battery_v') is not None else None,
            'battery_level': battery_level(col.get('battery_pct'), col.get('battery_v')),
            'switched_off': 'powered_off' in alarms,
        }

    def _check_quiet(c, cols):
        """Raise the "gone quiet" alert the first time a farmer's collar list
        is opened after a collar stops calling in (no background job needed)."""
        for col in cols:
            # A PFUMA tracker only sends while its screen is open: stopping it isn't "gone quiet".
            if (col['last_seen_at'] and not col['quiet_alerted_at'] and not col['is_demo'] and not is_phone(col)
                    and col['seen_s'] is not None and col['seen_s'] > quiet_after_s(col['preset'])):
                name = _collar_name(c, col)
                _event(c, create_notification, col, 'quiet', f"📵 {name}'s collar has gone quiet",
                       f"No signal from {name}'s collar since {_ago(col['seen_s'])}. It may be out of network "
                       f"coverage. To make it send now, hold the magnet on the collar's power mark for 2 seconds.")
                c.execute("UPDATE collars SET quiet_alerted_at=NOW() WHERE id=%s", (col['id'],))

    COLLAR_SELECT = """
        SELECT col.*, a.name AS animal_name, a.tag_id AS animal_tag, a.species AS animal_species,
               p.name AS paddock_name,
               TIMESTAMPDIFF(SECOND, col.last_seen_at, NOW()) AS seen_s,
               TIMESTAMPDIFF(SECOND, col.last_fix_at, UTC_TIMESTAMP()) AS fix_s,
               TIMESTAMPDIFF(SECOND, NOW(), col.live_until) AS live_left_s,
               (SELECT COUNT(*) FROM theft_reports t WHERE t.collar_id=col.id AND t.status='open') AS stolen_open,
               """ + WAITING_SQL + """
          FROM collars col
          LEFT JOIN animals a ON a.id = col.animal_id
          LEFT JOIN paddocks p ON p.id = col.paddock_id
    """

    @app.route('/collars', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def list_collars():
        db = get_db(); c = db.cursor()
        c.execute(COLLAR_SELECT + " WHERE col.owner_id=%s ORDER BY col.claimed_at", (g.current_user['id'],))
        cols = c.fetchall()
        _check_quiet(c, cols)
        db.commit()
        out = [_collar_view(c, col, time.time()) for col in cols]
        db.close()
        return jsonify({'collars': out, 'presets': PRESETS})

    @app.route('/collars/claim', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    @limiter.limit("20 per hour")
    def claim_collar():
        d = request.json or {}
        typed = (d.get('code') or '').strip()
        code, serial = _norm_code(typed), _norm_serial(typed)
        if not code and len(serial) < 4:
            return jsonify({"error": "Type the code from the sticker (like PF-AB3K-9XQ2) or the serial number on the collar's label."}), 400
        db = get_db(); c = db.cursor()
        # The PF- code from GRIWD's sticker, or the serial printed on the collar itself.
        c.execute("SELECT * FROM collars WHERE (claim_code=%s OR serial=%s) AND NOT is_demo", (code or '', serial))
        col = c.fetchone()
        if not col:
            db.close()
            # 8 letters/digits could be a sticker code typed without "PF-" or a
            # short serial; only something starting "PF" is surely a code.
            if code and ''.join(ch for ch in typed.upper() if ch.isalnum()).startswith('PF'):
                return jsonify({"error": "We couldn't find a collar with that code. Check the sticker, or type the serial number from the collar's label instead."}), 404
            return jsonify({"error": "This collar isn't on PFUMA yet. You can connect it yourself now.",
                            "can_set_up": True, "serial": serial}), 404
        if col['owner_id'] == g.current_user['id']:
            db.close(); return jsonify({"error": "This collar is already on your farm.", "collar_id": col['id']}), 409
        if col['owner_id']:
            db.close(); return jsonify({"error": "This collar is registered to another farm. Ask GRIWD support for help."}), 409
        animal_id = d.get('animal_id')
        if animal_id:
            c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
            a = c.fetchone()
            if not a or a['owner_id'] != g.current_user['id']:
                db.close(); return jsonify({"error": "Pick one of your own animals"}), 403
            if animal_stolen(c, animal_id):
                db.close(); return jsonify({"error": STOLEN_ANIMAL}), 409
        # With exactly one paddock, the collar goes straight into it: one less step.
        c.execute("SELECT id FROM paddocks WHERE owner_id=%s", (g.current_user['id'],))
        pads = c.fetchall()
        paddock_id = pads[0]['id'] if len(pads) == 1 else None
        # Only if still unclaimed: of two farmers claiming at the same moment, one wins.
        c.execute("""UPDATE collars SET owner_id=%s, animal_id=%s, paddock_id=%s, claimed_at=NOW(),
                       zone_state=NULL, out_streak=0, alarm_byte=0 WHERE id=%s AND owner_id IS NULL""",
                  (g.current_user['id'], animal_id, paddock_id, col['id']))
        if c.rowcount != 1:
            db.rollback(); db.close()
            return jsonify({"error": "This collar was just added to another farm. Ask GRIWD support for help."}), 409
        if not col['is_demo']:
            rid = _next_request_id(c, col['id'])
            _queue(c, col['id'], ga5067.set_timezone(rid, 2), 'Clock: Zimbabwe time (UTC+2)', rid)
            queue_preset(c, col['id'], col['preset'])
        db.commit(); db.close()
        return jsonify({"message": "Collar linked ✅", "collar_id": col['id']})

    @app.route('/collars/new', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    @limiter.limit("10 per hour")
    def farmer_new_collar():
        """A farmer connects a collar GRIWD hasn't registered: it's added to
        their farm straight away and they get the same guided setup as GRIWD
        staff (magnet, Agriseen's BLE app, then a live "connected" check)."""
        d = request.json or {}
        serial = _norm_serial(d.get('serial'))
        if len(serial) < 4:
            return jsonify({"error": "Type the serial number printed on the collar's label"}), 400
        apn = _norm_apn(d.get('apn')) or 'default'
        db = get_db(); c = db.cursor()
        c.execute("SELECT owner_id FROM collars WHERE serial=%s", (serial,))
        found = c.fetchone()
        if found:
            db.close()
            if found['owner_id'] == g.current_user['id']:
                return jsonify({"error": "This collar is already on your farm."}), 409
            return jsonify({"error": "That collar is already on PFUMA. Add it with its serial number instead, or ask GRIWD support."}), 409
        animal_id = d.get('animal_id') or None
        if animal_id:
            c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
            a = c.fetchone()
            if not a or a['owner_id'] != g.current_user['id']:
                db.close(); return jsonify({"error": "Pick one of your own animals"}), 403
        c.execute("SELECT id FROM paddocks WHERE owner_id=%s", (g.current_user['id'],))
        pads = c.fetchall()
        token, claim = secrets.token_urlsafe(24), _new_code(c)
        try:
            c.execute("""INSERT INTO collars (serial, model, token, claim_code, apn, owner_id, animal_id, paddock_id,
                                              claimed_at, created_by, setup_started_at)
                         VALUES (%s,'GA5067-LTE',%s,%s,%s,%s,%s,%s,NOW(),%s,NOW())""",
                      (serial, token, claim, apn, g.current_user['id'], animal_id,
                       pads[0]['id'] if len(pads) == 1 else None, g.current_user['id']))
        except pymysql.err.IntegrityError:
            # Someone added the same serial a moment ago.
            db.rollback(); db.close()
            return jsonify({"error": "That collar was just added to PFUMA. Add it with its serial number instead, or ask GRIWD support."}), 409
        cid = c.lastrowid
        rid = _next_request_id(c, cid)
        _queue(c, cid, ga5067.set_timezone(rid, 2), 'Clock: Zimbabwe time (UTC+2)', rid)
        queue_preset(c, cid, 'balanced')
        c.execute("SELECT * FROM collars WHERE id=%s", (cid,))
        sheet = _setup_sheet(c, c.fetchone())
        db.commit(); db.close()
        return jsonify(sheet), 201

    @app.route('/collars/<int:collar_id>/setup', methods=['GET', 'POST'])
    @require_auth
    @require_role('Farmer')
    def farmer_collar_setup(collar_id):
        """The guided setup for a collar on this farm that hasn't connected yet
        (or needs setting up again, e.g. a new SIM)."""
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col or col['is_demo']:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if request.method == 'POST':
            col = _start_setup(c, collar_id); db.commit()
        sheet = _setup_sheet(c, col)
        db.close()
        return jsonify(sheet)

    @app.route('/collars/demo', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def create_demo_collar():
        """A virtual collar for trying the feature (or showing it at an event)
        with no hardware. Its frames go through exactly the same decoder and
        alert rules as a real collar's."""
        db = get_db(); c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM collars WHERE owner_id=%s AND is_demo", (g.current_user['id'],))
        if c.fetchone()['n'] >= 3:
            db.close(); return jsonify({"error": "You already have 3 demo collars"}), 409
        c.execute("SELECT id FROM paddocks WHERE owner_id=%s ORDER BY id LIMIT 1", (g.current_user['id'],))
        pad = c.fetchone()
        serial = 'DEMO-' + secrets.token_hex(3).upper()
        c.execute("""INSERT INTO collars (serial, model, token, claim_code, is_demo, owner_id, paddock_id, label,
                                          preset, claimed_at, created_by)
                     VALUES (%s,'GA5067-LTE (demo)',%s,%s,TRUE,%s,%s,%s,'demo',NOW(),%s)""",
                  (serial, secrets.token_urlsafe(24), _new_code(c), g.current_user['id'],
                   pad['id'] if pad else None, 'Demo collar', g.current_user['id']))
        cid = c.lastrowid
        db.commit(); db.close()
        return jsonify({"message": "Demo collar added", "collar_id": cid}), 201

    @app.route('/collars/<int:collar_id>', methods=['PATCH'])
    @require_auth
    @require_role('Farmer')
    def update_collar(collar_id):
        d = request.json or {}
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        sets, vals = [], []
        if 'animal_id' in d and d['animal_id'] != col.get('animal_id') and collar_stolen(c, collar_id):
            db.close(); return jsonify({"error": STOLEN_COLLAR}), 409
        if 'animal_id' in d:
            if d['animal_id']:
                c.execute("SELECT owner_id FROM animals WHERE id=%s", (d['animal_id'],))
                a = c.fetchone()
                if not a or a['owner_id'] != g.current_user['id']:
                    db.close(); return jsonify({"error": "Pick one of your own animals"}), 403
                if d['animal_id'] != col.get('animal_id') and animal_stolen(c, d['animal_id']):
                    db.close(); return jsonify({"error": STOLEN_ANIMAL}), 409
            sets.append('animal_id=%s'); vals.append(d['animal_id'] or None)
        if 'paddock_id' in d:
            if d['paddock_id']:
                c.execute("SELECT owner_id FROM paddocks WHERE id=%s", (d['paddock_id'],))
                p = c.fetchone()
                if not p or p['owner_id'] != g.current_user['id']:
                    db.close(); return jsonify({"error": "Pick one of your own paddocks"}), 403
            sets += ['paddock_id=%s', 'zone_state=NULL', 'out_streak=0']; vals.append(d['paddock_id'] or None)
        if 'label' in d:
            sets.append('label=%s'); vals.append((d['label'] or '').strip()[:60] or None)
        if 'apn' in d and not col['is_demo']:
            sets.append('apn=%s'); vals.append(_norm_apn(d['apn']) or 'default')
        if 'preset' in d:
            if d['preset'] not in PRESETS or d['preset'] == PAUSED or (d['preset'] == 'demo' and not col['is_demo']):
                db.close(); return jsonify({"error": "Unknown setting"}), 400
            sets += ['preset=%s', 'live_until=NULL', 'live_minutes=NULL']; vals.append(d['preset'])
            if not col['is_demo']:
                queue_preset(c, col['id'], d['preset'])
        if sets:
            c.execute(f"UPDATE collars SET {', '.join(sets)} WHERE id=%s", (*vals, collar_id))
        db.commit(); db.close()
        return jsonify({"message": "Saved"})

    @app.route('/collars/<int:collar_id>/locate', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def locate_collar(collar_id):
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        c.execute("""SELECT 1 FROM collar_commands WHERE collar_id=%s AND status='pending' AND purpose='Find it now'""",
                  (collar_id,))
        if not c.fetchone():
            _queue(c, collar_id, ga5067.trigger_fix(), 'Find it now')
        db.commit(); db.close()
        return jsonify({"message": "Asked the collar for its position. It answers the next time it checks in."})

    @app.route('/collars/<int:collar_id>/unlink', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def unlink_collar(collar_id):
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if col['is_demo']:
            c.execute("DELETE FROM collars WHERE id=%s", (collar_id,))
        else:
            if collar_stolen(c, collar_id):
                db.close(); return jsonify({"error": STOLEN_COLLAR}), 409
            release_collar(c, collar_id)
        db.commit(); db.close()
        return jsonify({"message": "Collar removed from your farm"})

    @app.route('/collars/<int:collar_id>/track', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def collar_track(collar_id):
        hours = max(1, min(int(request.args.get('hours', 24)), 24 * 14))
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        c.execute("""SELECT fix_time, lat, lon, dist_m, speed_kmh FROM collar_positions
                      WHERE collar_id=%s AND fix_time >= UTC_TIMESTAMP() - INTERVAL %s HOUR
                      ORDER BY fix_time DESC LIMIT 500""", (collar_id, hours))
        rows = [_row(r) for r in reversed(c.fetchall())]
        db.close()
        return jsonify(rows)

    @app.route('/collars/<int:collar_id>/demo-step', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    @limiter.limit("120 per minute")
    def demo_step(collar_id):
        """Move a demo collar `pace_m` metres along its walk (0.5–30 m; the
        dashboard calls this every 1.5 s while "Walk" is on)."""
        try:
            pace = min(max(float((request.json or {}).get('pace_m', 3)), 0.5), 30.0)
        except (TypeError, ValueError):
            pace = 3.0
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col or not col['is_demo']:
            db.close(); return jsonify({"error": "Only demo collars can be moved by hand"}), 404
        pad = _paddock(c, col['paddock_id'])
        if not pad:
            db.close(); return jsonify({"error": "Put the demo collar in a paddock first"}), 400
        walked = (col['demo_step'] or 0) / 10 + pace
        try:
            lat, lon, heading, loop = demo_point(pad, walked)
        except DemoPathError:
            db.close()
            return jsonify({"error": "This paddock is too small or thin for the demo walk. Draw a bigger paddock to try the demo."}), 400
        # Each fix must be newer than the last, or the "old resent fix" guard
        # in ingest() rightly ignores it (steps can land in the same second).
        ts = int(time.time())
        if col['last_fix_at']:
            last = int(col['last_fix_at'].replace(tzinfo=datetime.timezone.utc).timestamp())
            ts = max(ts, last + 1)
        frame = ga5067.build_position(ts, lat, lon, speed=min(255, round(pace / 1.5 * 3.6)), heading=round(heading),
                                      steps=150 + int(walked * 1.4), battery_pct=93, temp_c=26.5, humidity=41)
        c.execute("UPDATE collars SET demo_step=%s WHERE id=%s", (round((walked % loop) * 10), collar_id))
        process_body(c, create_notification, col, frame)  # the same path a real collar's bytes take
        db.commit(); db.close()
        return jsonify({"walked_m": round(walked % loop, 1), "loop_m": round(loop, 1), "frame": frame.hex().upper()})

    # ── PFUMA tracker (internally "phone"): a phone carried in the paddock stands in for a collar ──
    # The phone sends its own GPS fix; the server turns it into the same 0x01
    # frame a GA5067 sends and runs it through process_body(), so the live map,
    # fence check, breach/return alerts and trail are exactly the collar's.

    @app.route('/collars/phone', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def create_phone_tracker():
        d = request.json or {}
        db = get_db(); c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM collars WHERE owner_id=%s AND (serial LIKE %s OR serial LIKE %s)",
                  (g.current_user['id'], PHONE_PREFIXES[0] + '%', PHONE_PREFIXES[1] + '%'))
        if c.fetchone()['n'] >= MAX_PHONE_TRACKERS:
            db.close(); return jsonify({"error": f"You already have {MAX_PHONE_TRACKERS} PFUMA trackers"}), 409
        animal_id = d.get('animal_id') or None
        if animal_id:
            c.execute("SELECT id FROM animals WHERE id=%s AND owner_id=%s", (animal_id, g.current_user['id']))
            if not c.fetchone():
                db.close(); return jsonify({"error": "That animal isn't on your farm"}), 404
            c.execute("SELECT id FROM collars WHERE animal_id=%s", (animal_id,))
            if c.fetchone():
                db.close(); return jsonify({"error": "That animal already has a collar"}), 409
        pad_id = d.get('paddock_id') or None
        if pad_id:
            c.execute("SELECT id FROM paddocks WHERE id=%s AND owner_id=%s", (pad_id, g.current_user['id']))
            if not c.fetchone():
                db.close(); return jsonify({"error": "Pick one of your own paddocks"}), 404
        else:
            c.execute("SELECT id FROM paddocks WHERE owner_id=%s ORDER BY id LIMIT 1", (g.current_user['id'],))
            pad = c.fetchone()
            pad_id = pad['id'] if pad else None
        serial = PHONE_PREFIX + secrets.token_hex(3).upper()
        label = (str(d.get('label') or '').strip() or 'PFUMA tracker')[:60]
        c.execute("""INSERT INTO collars (serial, model, token, claim_code, is_demo, owner_id, animal_id, paddock_id,
                                          label, preset, claimed_at, created_by)
                     VALUES (%s,'PFUMA tracker',%s,%s,FALSE,%s,%s,%s,%s,'demo',NOW(),%s)""",
                  (serial, secrets.token_urlsafe(24), _new_code(c), g.current_user['id'], animal_id,
                   pad_id, label, g.current_user['id']))
        cid = c.lastrowid
        db.commit(); db.close()
        return jsonify({"message": "PFUMA tracker added", "collar_id": cid, "serial": serial}), 201

    @app.route('/collars/<int:collar_id>/phone-fix', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    @limiter.limit("90 per minute")
    def phone_fix(collar_id):
        """One GPS fix from the phone: {lat, lon, accuracy_m, speed_mps?, heading?, battery_pct?}."""
        d = request.json or {}
        try:
            lat, lon = float(d['lat']), float(d['lon'])
            acc = float(d.get('accuracy_m') or 0)
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "lat and lon are required"}), 400
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            return jsonify({"error": "That isn't a valid position"}), 400
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col or not is_phone(col):
            db.close(); return jsonify({"error": "Only a PFUMA tracker can send positions this way"}), 404
        if acc > PHONE_MAX_ACCURACY_M:
            # A rough fix (indoors, just started) would make the fence check jump about: skip it.
            c.execute("UPDATE collars SET last_seen_at=NOW() WHERE id=%s", (collar_id,))
            db.commit(); db.close()
            return jsonify({"used": False, "reason": f"GPS accuracy {round(acc)} m: waiting for a better fix"})

        def num(key, lo, hi, default):
            try:
                v = float(d.get(key))
                return min(max(v, lo), hi) if math.isfinite(v) else default
            except (TypeError, ValueError):
                return default
        speed_kmh = round(num('speed_mps', 0, 70, 0) * 3.6)
        heading = round(num('heading', 0, 359, 0))
        batt = round(num('battery_pct', 0, 100, 100))
        ts = int(time.time())
        if col['last_fix_at']:  # each fix must be newer than the last, or ingest() treats it as a resend
            last = int(col['last_fix_at'].replace(tzinfo=datetime.timezone.utc).timestamp())
            ts = max(ts, last + 1)
        frame = ga5067.build_position(ts, lat, lon, speed=min(255, speed_kmh), heading=heading,
                                      steps=0, battery_v=3.6, battery_pct=batt, temp_c=25.0, humidity=50)
        process_body(c, create_notification, col, frame)  # the same path a collar's bytes take
        c.execute("SELECT zone_state, last_dist_m, paddock_id FROM collars WHERE id=%s", (collar_id,))
        now = c.fetchone()
        dist = now['last_dist_m']
        # Outside its own paddock but standing inside another of the farmer's paddocks?
        # Usually the wrong paddock was chosen: say so, so it can be switched in one tap.
        inside_other = None
        if dist is not None and float(dist) < 0:
            c.execute("SELECT id FROM paddocks WHERE owner_id=%s AND id<>%s", (col['owner_id'], now['paddock_id']))
            for r in c.fetchall():
                other = _paddock(c, r['id'])
                if other and gf.signed_distance_m(lat, lon, other['polygon']) >= 0:
                    inside_other = {'id': other['id'], 'name': other['name']}
                    break
        own = _paddock(c, now['paddock_id']) if now['paddock_id'] else None
        db.commit(); db.close()
        return jsonify({"used": True, "paddock": bool(now['paddock_id']), "paddock_name": own['name'] if own else None,
                        "zone": now['zone_state'], "dist_m": None if dist is None else float(dist),
                        "inside_other": inside_other})

    VET_FIELDS = ('id', 'display_name', 'animal_name', 'animal_tag', 'animal_species', 'status', 'seen_ago',
                  'last_lat', 'last_lon', 'battery_pct', 'battery_v', 'battery_level', 'paused', 'switched_off',
                  'not_moving_since', 'alarms', 'paddock_name')

    @app.route('/vet/shared-collars', methods=['GET'])
    @require_auth
    @require_role('Veterinarian')
    def vet_shared_collars():
        """Collars of farmers who chose to share them with vets, in this vet's province
        (national-tier vets: all provinces). Read-only."""
        me = g.current_user
        if me.get('verification_status') != 'verified':
            return jsonify({"error": "Your vet account must be verified first"}), 403
        db = get_db(); c = db.cursor()
        sql = """SELECT u.id, u.full_name, u.phone, u.org_name, u.district, u.province
                   FROM collar_alert_settings s JOIN users u ON u.id = s.owner_id
                  WHERE s.share_with_vets = 1 AND u.role = 'Farmer'"""
        w, params = officers.world(me)
        sql += f" AND {w}"
        if me.get('officer_tier') != 'national':
            region = me.get('jurisdiction_province') or me.get('province')
            if not region:
                db.close(); return jsonify([])
            sql += " AND u.province = %s"; params.append(region)
        c.execute(sql + " ORDER BY u.full_name LIMIT 300", params)
        farms = []
        for f in c.fetchall():
            c.execute(COLLAR_SELECT + " WHERE col.owner_id=%s AND NOT col.is_demo ORDER BY col.claimed_at", (f['id'],))
            cols = [{k: v for k, v in _collar_view(c, col, time.time()).items() if k in VET_FIELDS}
                    for col in c.fetchall()]
            if cols:
                farms.append({'farmer': {k: f[k] for k in ('id', 'full_name', 'phone', 'org_name', 'district', 'province')},
                              'collars': cols})
        db.close()
        return jsonify(farms)

    @app.route('/collars/alert-settings', methods=['GET', 'PUT'])
    @require_auth
    @require_role('Farmer')
    def collar_alert_settings():
        """The farmer's smart-alert choices (the 'not moving' trial, off by default)."""
        uid = g.current_user['id']
        db = get_db(); c = db.cursor()
        if request.method == 'PUT':
            d = request.json or {}
            cur = alert_settings(c, uid)
            try:
                on = bool(d.get('still_enabled', cur['still_enabled']))
                share = bool(d.get('share_with_vets', cur['share_with_vets']))
                hours = int(d.get('still_hours', cur['still_hours']))
                start, end = str(d.get('day_start', cur['day_start']))[:5], str(d.get('day_end', cur['day_end']))[:5]
                a, b = activity.hm_to_min(start), activity.hm_to_min(end)
            except (TypeError, ValueError):
                db.close(); return jsonify({"error": "Use times like 06:00 and 18:00"}), 400
            if hours not in activity.HOURS_CHOICES:
                db.close(); return jsonify({"error": "Choose 2, 3, 4 or 6 hours"}), 400
            if b - a < hours * 60:
                db.close(); return jsonify({"error": f"Daytime must be at least {hours} hours long"}), 400
            c.execute("""INSERT INTO collar_alert_settings (owner_id, still_enabled, still_hours, day_start, day_end, share_with_vets)
                         VALUES (%s,%s,%s,%s,%s,%s)
                         ON DUPLICATE KEY UPDATE still_enabled=VALUES(still_enabled), still_hours=VALUES(still_hours),
                                                 day_start=VALUES(day_start), day_end=VALUES(day_end),
                                                 share_with_vets=VALUES(share_with_vets)""",
                      (uid, on, hours, f'{a // 60:02d}:{a % 60:02d}', f'{b // 60:02d}:{b % 60:02d}', share))
            # A new choice starts every collar's still spell afresh.
            c.execute("UPDATE collars SET still_since=NULL, still_alerted_at=NULL WHERE owner_id=%s", (uid,))
            db.commit()
        cfg = alert_settings(c, uid)
        db.close()
        return jsonify({**cfg, 'hours_choices': list(activity.HOURS_CHOICES), 'steps_max': activity.STILL_STEPS_MAX})

    @app.route('/collars/<int:collar_id>/pause', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def pause_collar(collar_id):
        """{"pause": true} pauses tracking, {"pause": false} resumes it."""
        pause = bool((request.json or {}).get('pause', True))
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if pause and collar_stolen(c, collar_id):
            db.close(); return jsonify({"error": STOLEN_COLLAR}), 409
        new = set_paused(c, col, pause)
        db.commit(); db.close()
        return jsonify({"preset": new, "paused": new == PAUSED})

    @app.route('/collars/<int:collar_id>/live', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def live_tracking(collar_id):
        """Start (minutes > 0) or stop (minutes = 0) live tracking on a real collar."""
        try:
            minutes = int((request.json or {}).get('minutes', LIVE_DEFAULT_MIN))
        except (TypeError, ValueError):
            minutes = LIVE_DEFAULT_MIN
        db = get_db(); c = db.cursor()
        col = _owned(c, collar_id)
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if col['is_demo']:
            db.close(); return jsonify({"error": "Demo collars move with the Walk button"}), 400
        if col['preset'] == PAUSED and minutes > 0:
            db.close(); return jsonify({"error": "This collar is paused. Resume it first, then track live."}), 400
        if minutes <= 0:
            c.execute("UPDATE collars SET live_until=NULL, live_minutes=NULL WHERE id=%s", (collar_id,))
            queue_preset(c, collar_id, col['preset'])
            db.commit(); db.close()
            return jsonify({"message": "Live tracking stopped. The collar goes back to your normal setting."})
        minutes = min(max(minutes, 10), LIVE_MAX_MIN)
        start_live(c, col, minutes)
        every = PRESETS.get(col['preset'], PRESETS['balanced'])['interval']
        db.commit(); db.close()
        return jsonify({"message": f"Live tracking asked for. It starts when the collar next checks in (within about "
                                   f"{every} minutes), then it sends its position every minute for {minutes} minutes."})

    @app.route('/collars/live', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def live_board():
        """Everything the live dashboard needs in one call: each collar's
        status plus its recent trail."""
        try:
            minutes = min(max(int(request.args.get('minutes', 60)), 5), 24 * 60)
        except ValueError:
            minutes = 60
        db = get_db(); c = db.cursor()
        c.execute(COLLAR_SELECT + " WHERE col.owner_id=%s ORDER BY col.claimed_at", (g.current_user['id'],))
        cols = c.fetchall()
        _check_quiet(c, cols)
        db.commit()
        trails = {}
        if cols:
            ids = [col['id'] for col in cols]
            c.execute(f"""SELECT collar_id, fix_time, lat, lon, dist_m, speed_kmh, heading FROM collar_positions
                           WHERE collar_id IN ({','.join(['%s'] * len(ids))})
                             AND fix_time >= UTC_TIMESTAMP() - INTERVAL %s MINUTE
                           ORDER BY fix_time, id""", (*ids, minutes))
            for r in c.fetchall():
                trails.setdefault(r['collar_id'], []).append([
                    float(r['lat']), float(r['lon']),
                    int(r['fix_time'].replace(tzinfo=datetime.timezone.utc).timestamp()),
                    None if r['dist_m'] is None else float(r['dist_m']), r['speed_kmh'], r['heading']])
        out = []
        for col in cols:
            v = _collar_view(c, col, time.time())
            tr = trails.get(col['id'], [])[-600:]
            trails[col['id']] = tr
            v['speed_kmh'] = tr[-1][4] if tr else None
            v['heading'] = tr[-1][5] if tr else None
            v['moved_m'] = round(gf.distance_m(tr[-2][0], tr[-2][1], tr[-1][0], tr[-1][1]), 1) if len(tr) > 1 else None
            out.append(v)
        db.close()
        return jsonify({'collars': out, 'trails': {str(k): v for k, v in trails.items()}, 'minutes': minutes})

    # Paddocks

    @app.route('/paddocks', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def list_paddocks():
        db = get_db(); c = db.cursor()
        c.execute("""SELECT p.*, (SELECT COUNT(*) FROM collars col WHERE col.paddock_id=p.id) AS collar_count
                       FROM paddocks p WHERE owner_id=%s ORDER BY id""", (g.current_user['id'],))
        rows = []
        for r in c.fetchall():
            r = _row(r); r['polygon'] = json.loads(r['polygon']); rows.append(r)
        db.close()
        return jsonify(rows)

    def _paddock_input(d):
        poly = gf.validate_polygon(d.get('polygon'))
        name = (d.get('name') or '').strip()[:80] or 'My paddock'
        buffer_m = max(10, min(int(d.get('buffer_m') or gf.DEFAULT_BUFFER_M), 100))
        return name, poly, buffer_m, round(gf.area_m2(poly) / 10_000, 2)

    @app.route('/paddocks', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def create_paddock():
        try:
            name, poly, buffer_m, area = _paddock_input(request.json or {})
        except (ValueError, TypeError, IndexError) as e:
            return jsonify({"error": str(e) if isinstance(e, ValueError) else "Draw at least 3 corners"}), 400
        db = get_db(); c = db.cursor()
        c.execute("SELECT COUNT(*) AS n FROM paddocks WHERE owner_id=%s", (g.current_user['id'],))
        if c.fetchone()['n'] >= 20:
            db.close(); return jsonify({"error": "20 paddocks is the limit"}), 409
        c.execute("INSERT INTO paddocks (owner_id, name, polygon, buffer_m, area_ha) VALUES (%s,%s,%s,%s,%s)",
                  (g.current_user['id'], name, json.dumps(poly), buffer_m, area))
        pid = c.lastrowid
        # First paddock: every collar without one goes into it.
        c.execute("UPDATE collars SET paddock_id=%s, zone_state=NULL, out_streak=0 WHERE owner_id=%s AND paddock_id IS NULL",
                  (pid, g.current_user['id']))
        db.commit(); db.close()
        return jsonify({"id": pid, "area_ha": area, "message": "Paddock saved"}), 201

    @app.route('/paddocks/<int:paddock_id>', methods=['PATCH'])
    @require_auth
    @require_role('Farmer')
    def update_paddock(paddock_id):
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM paddocks WHERE id=%s", (paddock_id,))
        p = c.fetchone()
        if not p or p['owner_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "Paddock not found"}), 404
        d = request.json or {}
        merged = {'name': d.get('name', p['name']), 'polygon': d.get('polygon', json.loads(p['polygon'])),
                  'buffer_m': d.get('buffer_m', p['buffer_m'])}
        try:
            name, poly, buffer_m, area = _paddock_input(merged)
        except (ValueError, TypeError, IndexError) as e:
            db.close(); return jsonify({"error": str(e) if isinstance(e, ValueError) else "Draw at least 3 corners"}), 400
        c.execute("UPDATE paddocks SET name=%s, polygon=%s, buffer_m=%s, area_ha=%s WHERE id=%s",
                  (name, json.dumps(poly), buffer_m, area, paddock_id))
        if 'polygon' in d or 'buffer_m' in d:
            c.execute("UPDATE collars SET zone_state=NULL, out_streak=0 WHERE paddock_id=%s", (paddock_id,))
        db.commit(); db.close()
        return jsonify({"area_ha": area, "message": "Paddock saved"})

    @app.route('/paddocks/<int:paddock_id>', methods=['DELETE'])
    @require_auth
    @require_role('Farmer')
    def delete_paddock(paddock_id):
        db = get_db(); c = db.cursor()
        c.execute("SELECT owner_id FROM paddocks WHERE id=%s", (paddock_id,))
        p = c.fetchone()
        if not p or p['owner_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "Paddock not found"}), 404
        c.execute("UPDATE collars SET zone_state=NULL, out_streak=0 WHERE paddock_id=%s", (paddock_id,))
        c.execute("DELETE FROM paddocks WHERE id=%s", (paddock_id,))
        db.commit(); db.close()
        return jsonify({"message": "Paddock deleted"})

    # Alerts

    @app.route('/collar-events', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def collar_events():
        db = get_db(); c = db.cursor()
        c.execute("""SELECT e.*, TIMESTAMPDIFF(SECOND, e.created_at, NOW()) AS age_s
                       FROM collar_events e WHERE e.owner_id=%s ORDER BY e.id DESC LIMIT 50""",
                  (g.current_user['id'],))
        rows = []
        for r in c.fetchall():
            r = _row(r); r['ago'] = _ago(r.pop('age_s')); rows.append(r)
        db.close()
        return jsonify(rows)

    @app.route('/collar-events/ack', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def ack_collar_events():
        ids = (request.json or {}).get('ids')
        db = get_db(); c = db.cursor()
        if ids:
            ids = [int(i) for i in ids][:200]
            c.execute(f"UPDATE collar_events SET ack_at=NOW() WHERE owner_id=%s AND ack_at IS NULL AND id IN ({','.join(['%s'] * len(ids))})",
                      (g.current_user['id'], *ids))
        else:
            c.execute("UPDATE collar_events SET ack_at=NOW() WHERE owner_id=%s AND ack_at IS NULL", (g.current_user['id'],))
        db.commit(); db.close()
        return jsonify({"message": "Done"})

    # ── Admin: collar stock + setup sheets ──

    def _start_setup(c, collar_id):
        """A new setup attempt (first time, new SIM, new APN): only messages
        from now on count as "Connected", never older ones."""
        c.execute("UPDATE collars SET setup_started_at=NOW() WHERE id=%s", (collar_id,))
        c.execute("SELECT * FROM collars WHERE id=%s", (collar_id,))
        return c.fetchone()

    def _setup_sheet(c, col, apn=None):
        apn = apn or col.get('apn') or 'default'
        since = col.get('setup_started_at') or datetime.datetime(1970, 1, 2)
        c.execute("""SELECT COUNT(*) AS n, MIN(received_at) AS first_at, MAX(received_at) AS last_at FROM collar_raw_uplinks
                      WHERE collar_id=%s AND direction='up' AND received_at >= %s""", (col['id'], since))
        up = c.fetchone()
        c.execute("""SELECT TIMESTAMPDIFF(SECOND, MAX(received_at), NOW()) AS s FROM collar_raw_uplinks
                      WHERE collar_id=%s AND direction='up' AND received_at < %s""", (col['id'], since))
        before = c.fetchone() or {}
        c.execute("""SELECT result, body_hex, received_at FROM collar_raw_uplinks
                      WHERE collar_id=%s ORDER BY id DESC LIMIT 1""", (col['id'],))
        last = c.fetchone()
        c.execute("SELECT TIMESTAMPDIFF(SECOND, last_seen_at, NOW()) AS s, battery_pct, transport, firmware FROM collars WHERE id=%s",
                  (col['id'],))
        st = c.fetchone() or {}
        # AT+CAT=TEST,11223344 sends those four bytes (or that text): spot it whichever way it arrives.
        c.execute("""SELECT 1 FROM collar_raw_uplinks WHERE collar_id=%s AND direction='up' AND received_at >= %s
                        AND (body_hex LIKE '%%11223344%%' OR body_hex LIKE '%%3131323233333434%%') LIMIT 1""", (col['id'], since))
        test_seen = bool(c.fetchone())
        return {
            'id': col['id'], 'apn': apn,
            # Connection check for this setup attempt only (see _start_setup).
            'connected': bool(up and up['n']),
            'heard_before': before.get('s') is not None,
            'heard_before_ago': _ago(before['s']) if before.get('s') is not None else None,
            'messages': up['n'] if up else 0,
            'first_message_at': _clean(up['first_at']) if up else None,
            'last_heard': _ago(st.get('s')) if st.get('s') is not None else None,
            'last_result': last['result'] if last else None,
            'test_message_seen': test_seen,
            'battery_pct': st.get('battery_pct'), 'transport': st.get('transport'), 'firmware': st.get('firmware'),
            'serial': col['serial'], 'claim_code': col['claim_code'],
            'claim_url': f"{PUBLIC_URL}/#claim={col['claim_code']}",
            'uplink_url': f"{PUBLIC_URL}/api/iot/ga5067/{col['token']}/up",
            'downlink_url': f"{PUBLIC_URL}/api/iot/ga5067/{col['token']}/down",
            'at_commands': ga5067.provisioning_commands(PUBLIC_URL, col['token'], apn),
            'check_commands': ['AT+CAT=CFG', 'AT+TPERIOD', 'AT+TIMEZONE'],
        }

    @app.route('/admin/collars', methods=['GET'])
    @require_auth
    @require_admin
    def admin_collars():
        db = get_db(); c = db.cursor()
        c.execute("""SELECT col.id, col.serial, col.model, col.claim_code, col.is_demo, col.owner_id, col.preset, col.apn,
                            col.last_seen_at, col.battery_pct, col.battery_v, col.alarm_byte, col.resume_preset,
                            col.firmware, col.transport, col.created_at, col.claimed_at, """ + WAITING_SQL + """,
                            u.full_name AS owner_name, u.phone AS owner_phone, a.name AS animal_name,
                            TIMESTAMPDIFF(SECOND, col.last_seen_at, NOW()) AS seen_s,
                            (SELECT COUNT(*) FROM collar_raw_uplinks r WHERE r.collar_id=col.id) AS raw_count
                       FROM collars col
                       LEFT JOIN users u ON u.id=col.owner_id
                       LEFT JOIN animals a ON a.id=col.animal_id
                      WHERE NOT col.is_demo OR %s
                      ORDER BY col.id DESC LIMIT 500""", (request.args.get('demo') == '1',))
        rows = []
        for r in c.fetchall():
            pv = _power_view(r)
            r = _row(r); r.update(pv); r['seen_ago'] = _ago(r.pop('seen_s'))
            for k in ('resume_preset', 'was_paused', 'schedule_waiting', 'alarm_byte'):
                r.pop(k, None)
            rows.append(r)
        c.execute("SELECT COUNT(*) AS n FROM collar_raw_uplinks WHERE collar_id IS NULL")
        unknown = c.fetchone()['n']
        db.close()
        return jsonify({'collars': rows, 'unknown_token_requests': unknown})

    @app.route('/admin/collars', methods=['POST'])
    @require_auth
    @require_admin
    def admin_add_collar():
        d = request.json or {}
        serial = ''.join(ch for ch in (d.get('serial') or '').strip().upper() if ch.isalnum() or ch in '-_')[:40]
        if len(serial) < 4:
            return jsonify({"error": "Type the serial number printed on the collar label"}), 400
        db = get_db(); c = db.cursor()
        c.execute("SELECT id FROM collars WHERE serial=%s", (serial,))
        if c.fetchone():
            db.close(); return jsonify({"error": "That serial is already registered"}), 409
        apn = _norm_apn(d.get('apn')) or 'default'
        col = {'serial': serial, 'token': secrets.token_urlsafe(24), 'claim_code': _new_code(c), 'apn': apn}
        try:
            c.execute("""INSERT INTO collars (serial, model, token, claim_code, apn, created_by, setup_started_at)
                         VALUES (%s,%s,%s,%s,%s,%s,NOW())""",
                      (serial, (d.get('model') or 'GA5067-LTE')[:30], col['token'], col['claim_code'], apn, g.current_user['id']))
        except pymysql.err.IntegrityError:
            db.rollback(); db.close()
            return jsonify({"error": "A collar with that serial was just registered"}), 409
        col['id'] = c.lastrowid
        col['setup_started_at'] = None   # just created: everything it sends counts
        sheet = _setup_sheet(c, col)
        db.commit(); db.close()
        return jsonify(sheet), 201

    @app.route('/admin/collars/<int:collar_id>/setup', methods=['GET', 'POST'])
    @require_auth
    @require_admin
    def admin_collar_setup(collar_id):
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM collars WHERE id=%s", (collar_id,))
        col = c.fetchone()
        if not col:
            db.close(); return jsonify({"error": "Not found"}), 404
        if request.method == 'POST':                       # "Set it up again"
            col = _start_setup(c, collar_id); db.commit()
        sheet = _setup_sheet(c, col)
        db.close()
        return jsonify(sheet)

    @app.route('/admin/collars/<int:collar_id>', methods=['PATCH'])
    @require_auth
    @require_admin
    def admin_update_collar(collar_id):
        """Fix the APN (e.g. the SIM was swapped to another network)."""
        d = request.json or {}
        apn = ''.join(ch for ch in (d.get('apn') or '').strip() if ch.isalnum() or ch in '.-_')[:60]
        if not apn:
            return jsonify({"error": "Type the APN"}), 400
        db = get_db(); c = db.cursor()
        c.execute("UPDATE collars SET apn=%s WHERE id=%s AND NOT is_demo", (apn, collar_id))
        db.commit(); db.close()
        return jsonify({"message": "Saved"})

    @app.route('/admin/collars/<int:collar_id>/pause', methods=['POST'])
    @require_auth
    @require_admin
    def admin_pause_collar(collar_id):
        pause = bool((request.json or {}).get('pause', True))
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM collars WHERE id=%s", (collar_id,))
        col = c.fetchone()
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if pause and collar_stolen(c, collar_id):
            db.close(); return jsonify({"error": STOLEN_COLLAR}), 409
        new = set_paused(c, col, pause)
        db.commit(); db.close()
        return jsonify({"preset": new, "paused": new == PAUSED})

    @app.route('/admin/collars/<int:collar_id>/release', methods=['POST'])
    @require_auth
    @require_admin
    def admin_release_collar(collar_id):
        """Take a collar off its farmer (wrong farmer, returned, swapped). Its sticker works again."""
        db = get_db(); c = db.cursor()
        c.execute("SELECT id, serial, owner_id FROM collars WHERE id=%s AND NOT is_demo", (collar_id,))
        col = c.fetchone()
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if collar_stolen(c, collar_id):
            db.close(); return jsonify({"error": STOLEN_COLLAR}), 409
        release_collar(c, collar_id)
        db.commit(); db.close()
        return jsonify({"message": f"{col['serial']} is back in stock. Its sticker code works again."})

    @app.route('/admin/collars/<int:collar_id>', methods=['DELETE'])
    @require_auth
    @require_admin
    def admin_delete_collar(collar_id):
        """Delete a collar registered by mistake (or retired). Only while no farmer has it."""
        db = get_db(); c = db.cursor()
        c.execute("SELECT id, serial, owner_id FROM collars WHERE id=%s AND NOT is_demo", (collar_id,))
        col = c.fetchone()
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        if col['owner_id']:
            db.close(); return jsonify({"error": "A farmer has this collar. Take it off the farmer first."}), 409
        # Its commands, positions and events go with it (ON DELETE CASCADE); its token stops working.
        c.execute("DELETE FROM collars WHERE id=%s", (collar_id,))
        db.commit(); db.close()
        return jsonify({"message": f"{col['serial']} deleted."})

    @app.route('/admin/collars/<int:collar_id>/restart', methods=['POST'])
    @require_auth
    @require_admin
    def admin_restart_collar(collar_id):
        db = get_db(); c = db.cursor()
        c.execute("SELECT id, is_demo FROM collars WHERE id=%s", (collar_id,))
        col = c.fetchone()
        if not col or col['is_demo']:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        c.execute("SELECT 1 FROM collar_commands WHERE collar_id=%s AND status IN ('pending','sent') AND purpose='Restart the collar'", (collar_id,))
        if not c.fetchone():
            queue_restart(c, collar_id)
        db.commit(); db.close()
        return jsonify({"message": "The collar will restart when it next checks in."})

    @app.route('/admin/collars/<int:collar_id>/activity', methods=['GET'])
    @require_auth
    @require_admin
    def admin_collar_activity(collar_id):
        """Every step reading, oldest first, with the steps between readings: the field
        evidence for whether the collar's step count can be trusted (HANDOFF, smart alerts)."""
        db = get_db(); c = db.cursor()
        c.execute("SELECT id, serial, preset, hb_steps_seen, is_demo FROM collars WHERE id=%s", (collar_id,))
        col = c.fetchone()
        if not col:
            db.close(); return jsonify({"error": "Collar not found"}), 404
        c.execute("""SELECT fix_time, kind, steps, received_at FROM collar_activity WHERE collar_id=%s
                     ORDER BY fix_time DESC, kind LIMIT 500""", (collar_id,))
        rows = list(reversed(c.fetchall()))
        prev = {}
        out = []
        for r in rows:
            t = activity.parse_t(r['fix_time'])
            p = prev.get('any')
            d = activity.step_delta(p, {'t': t, 'steps': r['steps']}) if p else None
            out.append({'utc': t.strftime('%Y-%m-%d %H:%M:%S'), 'local': activity.local(t).strftime('%Y-%m-%d %H:%M'),
                        'kind': r['kind'], 'steps': r['steps'], 'delta': d,
                        'received': _clean(r['received_at'])})
            prev['any'] = {'t': t, 'steps': r['steps']}
        now3 = None
        if rows:
            end = activity.parse_t(rows[-1]['fix_time'])
            now3 = assess_collar(c, col, end, 3, bool(col['hb_steps_seen']))
            now3 = {k: (activity.local(v).strftime('%H:%M') if isinstance(v, datetime.datetime) else v) for k, v in now3.items()}
        db.close()
        return jsonify({'serial': col['serial'], 'heartbeat_steps_seen': bool(col['hb_steps_seen']),
                        'readings': out, 'last_3h': now3})

    @app.route('/admin/collar-uplinks', methods=['GET'])
    @require_auth
    @require_admin
    def admin_collar_uplinks():
        """Raw requests as received: how we check what a real collar sends."""
        db = get_db(); c = db.cursor()
        cid = request.args.get('collar_id')
        if cid == 'unknown':
            c.execute("SELECT * FROM collar_raw_uplinks WHERE collar_id IS NULL ORDER BY id DESC LIMIT 50")
        elif cid:
            c.execute("SELECT * FROM collar_raw_uplinks WHERE collar_id=%s ORDER BY id DESC LIMIT 50", (int(cid),))
        else:
            c.execute("SELECT * FROM collar_raw_uplinks ORDER BY id DESC LIMIT 50")
        rows = []
        for r in c.fetchall():
            r = _row(r)
            r['token'] = (r['token'] or '')[:6] + '…'
            r['headers'] = json.loads(r['headers'] or '{}')
            rows.append(r)
        db.close()
        return jsonify(rows)
