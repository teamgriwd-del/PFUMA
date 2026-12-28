"""Stock-theft reports, and the police's (only) window onto collar locations.

Arnold's decision (2026-12-06): police see collar locations **only for animals
a farmer has reported stolen**. Reporting is the farmer's consent; it lasts
until the report is closed (recovered or withdrawn). Police in every province
can see open reports (stock theft crosses provinces, see officer_region() in
app.py), but only the trail from shortly before the animal was last seen.
Every time a police officer opens a trail it is logged, and the farmer can see
that log.

While a report is open the animal can't be listed, cleared for sale,
transferred, or given a movement permit (animal_trade_block / is_stolen in
app.py), and its collar can't be paused or removed.
"""
import datetime

from flask import g, jsonify, request

import collars as col_mod
import officers

TRAIL_BEFORE = datetime.timedelta(hours=24)   # trail starts this long before "last seen"
TRACK_MINUTES = 30

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS theft_reports (
      id              INT AUTO_INCREMENT PRIMARY KEY,
      animal_id       INT NOT NULL,
      collar_id       INT NULL,                 -- the collar on it when reported
      farmer_id       INT NOT NULL,
      status          VARCHAR(12) NOT NULL DEFAULT 'open',   -- open / recovered / withdrawn
      last_seen_at    DATETIME NULL,            -- UTC, from the farmer
      last_seen_place VARCHAR(160),
      details         TEXT,
      police_case_no  VARCHAR(40),              -- ZRP CR number, set by police
      handled_by      INT NULL,                 -- police officer who took it
      reported_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      reported_utc    DATETIME NULL,            -- UTC, to match collar_positions.fix_time
      closed_at       TIMESTAMP NULL,
      closed_utc      DATETIME NULL,
      closed_by       INT NULL,
      close_note      VARCHAR(300),
      KEY idx_theft_animal (animal_id, status),
      KEY idx_theft_status (status, reported_at),
      FOREIGN KEY (animal_id) REFERENCES animals(id) ON DELETE CASCADE,
      FOREIGN KEY (farmer_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS theft_report_log (
      id         BIGINT AUTO_INCREMENT PRIMARY KEY,
      report_id  INT NOT NULL,
      user_id    INT NOT NULL,
      role       VARCHAR(20),
      action     VARCHAR(30) NOT NULL,          -- reported / viewed_trail / tracked / case_no / recovered / withdrawn
      at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
      KEY idx_theft_log (report_id, at),
      FOREIGN KEY (report_id) REFERENCES theft_reports(id) ON DELETE CASCADE
    )""",
]


def ensure_schema(c):
    for ddl in SCHEMA:
        c.execute(ddl)


def open_report(c, animal_id):
    """The open theft report on this animal, or None."""
    if not animal_id:
        return None
    c.execute("SELECT * FROM theft_reports WHERE animal_id=%s AND status='open' ORDER BY id DESC LIMIT 1", (animal_id,))
    return c.fetchone()


STOLEN_BLOCK = ("This animal has been reported stolen. It can't be sold, cleared, transferred or moved until the "
                "report is closed.")


def stolen(c, animal_id):
    """Why the police side stops this animal being traded or moved, or None.
    Either the farmer reported it here, or a station has it on an open case."""
    if open_report(c, animal_id):
        return STOLEN_BLOCK
    import zrp
    k = zrp.on_case(c, animal_id)
    return k and (f"This animal is on an open police case at {k['station']}. It can't be sold, cleared, transferred or moved until "
                  "that station releases it. If you withdrew your report or have the animal back, ask them to confirm it.")


def _clean(v):
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d %H:%M:%S')
    if v is not None and v.__class__.__name__ == 'Decimal':
        return float(v)
    return v


def _log(c, report_id, action):
    c.execute("INSERT INTO theft_report_log (report_id, user_id, role, action) VALUES (%s,%s,%s,%s)",
              (report_id, g.current_user['id'], g.current_user['role'], action))


def _is_police(user):
    return user['role'] == 'Police' and user.get('verification_status') == 'verified'


def _collar_summary(c, collar_id, for_police=False):
    """Collar state for a report card. Police get no serial and no current position:
    the only locations they see are the bounded trail points (theft_trail)."""
    if not collar_id:
        return None
    c.execute("""SELECT id, serial, last_lat, last_lon, last_fix_at, last_seen_at, battery_pct, battery_v, alarm_byte,
                        preset, TIMESTAMPDIFF(SECOND, last_seen_at, NOW()) AS seen_s,
                        TIMESTAMPDIFF(SECOND, NOW(), live_until) AS live_left_s, live_minutes, live_until
                   FROM collars WHERE id=%s""", (collar_id,))
    col = c.fetchone()
    if not col:
        return None
    alarms = col_mod.ga5067.decode_alarm(col['alarm_byte'] or 0)
    left = col['live_left_s']
    out = {
        'id': col['id'], 'serial': col['serial'],
        'last_lat': _clean(col['last_lat']), 'last_lon': _clean(col['last_lon']),
        'last_fix_at': _clean(col['last_fix_at']), 'seen_ago': col_mod._ago(col['seen_s']),
        'battery_pct': col['battery_pct'], 'battery_v': _clean(col['battery_v']),
        'removed': 'removed' in alarms, 'switched_off': 'powered_off' in alarms,
        'live_left_min': max(1, round(left / 60)) if left is not None and left > 0 else None,
        'live_requested': bool(col['live_minutes']) and col['live_until'] is None,
    }
    if for_police:
        for k in ('serial', 'last_lat', 'last_lon', 'last_fix_at'):
            out.pop(k)
    return out


def _report_view(c, r, for_police):
    v = {k: _clean(r[k]) for k in ('id', 'animal_id', 'status', 'last_seen_at', 'last_seen_place', 'details',
                                     'police_case_no', 'reported_at', 'closed_at', 'close_note')}
    c.execute("""SELECT a.name, a.tag_id, a.brand_id, a.species, a.breed, a.image_url,
                        u.full_name, u.phone, u.province, u.district, u.org_name
                   FROM animals a JOIN users u ON u.id=%s WHERE a.id=%s""", (r['farmer_id'], r['animal_id']))
    a = c.fetchone() or {}
    v['animal'] = {k: a.get(k) for k in ('name', 'tag_id', 'brand_id', 'species', 'breed', 'image_url')}
    v['farmer'] = {'name': a.get('full_name'), 'phone': a.get('phone'), 'province': a.get('province'),
                   'district': a.get('district'), 'farm': a.get('org_name')}
    if for_police:
        import zrp
        k = zrp.report_case(c, r['id'], lock=False)
        v['station'] = k and k['station']
        if officers.oversees():
            v['farmer'].update(name=None, phone=None, farm=None)
            v.update(details=None, close_note=None, last_seen_place=None, read_only=True)
    v['collar'] = _collar_summary(c, r['collar_id'], for_police) if r['status'] == 'open' or not for_police else None
    if r['handled_by']:
        c.execute("SELECT full_name FROM users WHERE id=%s", (r['handled_by'],))
        h = c.fetchone()
        v['handled_by'] = h['full_name'] if h else None
    if not for_police:
        import zrp
        v['station_case'] = zrp.for_farmer(c, r['id'])
        # The farmer sees who looked at their animal's trail.
        c.execute("""SELECT l.action, l.at, u.full_name, l.role FROM theft_report_log l JOIN users u ON u.id=l.user_id
                      WHERE l.report_id=%s ORDER BY l.id DESC LIMIT 50""", (r['id'],))
        v['log'] = [{'action': x['action'], 'at': _clean(x['at']), 'by': x['full_name'], 'role': x['role']}
                    for x in c.fetchall()]
    return v


def close_report(c, r, status, user, note, create_notification):
    """Closes an open report as recovered or withdrawn. The caller holds the row lock."""
    police = _is_police(user)
    c.execute("""UPDATE theft_reports SET status=%s, closed_at=NOW(), closed_utc=UTC_TIMESTAMP(), closed_by=%s, close_note=%s
                  WHERE id=%s AND status='open'""", (status, user['id'], note, r['id']))
    _log(c, r['id'], status)
    import zrp   # keeps the station's case in step
    zrp.theft_closed(c, r['id'], status)
    if r['collar_id']:   # stop live tracking: back to the farmer's own setting
        c.execute("SELECT * FROM collars WHERE id=%s", (r['collar_id'],))
        collar = c.fetchone()
        if collar and collar['live_minutes']:
            c.execute("UPDATE collars SET live_until=NULL, live_minutes=NULL WHERE id=%s", (collar['id'],))
            col_mod.queue_preset(c, collar['id'], collar['preset'])
    if police:
        create_notification(c, r['farmer_id'], 'stock_theft', '✅ Your animal was recovered',
                            f"{user['full_name']} marked it recovered.{' ' + note if note else ''}",
                            animal_id=r['animal_id'])
    elif r['handled_by'] and officers.reachable(c, [r['handled_by']], 'Police'):
        create_notification(c, r['handled_by'], 'stock_theft', f'Theft report {status}',
                            f"The farmer marked their theft report {status}.", animal_id=r['animal_id'])


def register(app, get_db, require_auth, require_role, create_notification):

    def notify_police(c, province, title, message, animal_id):
        """Police with jurisdiction over the farm's province, plus national-tier police.
        A demo farmer's report only reaches demo police, and a real one never does."""
        c.execute("""SELECT id FROM users WHERE role='Police' AND verification_status='verified'
                       AND (officer_tier='national' OR COALESCE(jurisdiction_province, province)=%s) AND (avatar_seed <=> %s) = %s""",
                  (province, officers.DEMO_MARKER, officers.is_demo(g.current_user)))
        for p in officers.reachable(c, [r['id'] for r in c.fetchall()]):
            create_notification(c, p, 'stock_theft', title[:150], message[:300], animal_id=animal_id)

    @app.route('/animals/<int:animal_id>/report-stolen', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def report_stolen(animal_id):
        d = request.json or {}
        db = get_db(); c = db.cursor()
        c.execute("SELECT a.id, a.name, a.tag_id, a.owner_id, u.province, u.district FROM animals a "
                  "JOIN users u ON u.id=a.owner_id WHERE a.id=%s", (animal_id,))
        a = c.fetchone()
        if not a or a['owner_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "Animal not found"}), 404
        # Lock the animal row so two quick taps (or a report racing a bid being
        # accepted) can't both pass the "already reported?" check.
        # Ending the transaction first means the reads after the lock are current.
        db.rollback()
        c.execute("SELECT owner_id FROM animals WHERE id=%s FOR UPDATE", (animal_id,))
        if (c.fetchone() or {}).get('owner_id') != g.current_user['id']:
            db.close(); return jsonify({"error": "Animal not found"}), 404
        if open_report(c, animal_id):
            db.close(); return jsonify({"error": "This animal is already reported stolen"}), 409
        last_seen = None
        if d.get('last_seen_at'):
            try:   # the farmer gives Zimbabwe time (UTC+2); stored as UTC
                last_seen = datetime.datetime.fromisoformat(str(d['last_seen_at'])[:16]) - datetime.timedelta(hours=2)
            except ValueError:
                db.close(); return jsonify({"error": "Give the date and time you last saw it"}), 400
            if last_seen > datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(minutes=5):
                db.close(); return jsonify({"error": "The last-seen time can't be in the future"}), 400
        c.execute("SELECT * FROM collars WHERE animal_id=%s AND owner_id=%s AND NOT is_demo ORDER BY id DESC LIMIT 1",
                  (animal_id, g.current_user['id']))
        collar = c.fetchone()
        c.execute("""INSERT INTO theft_reports (animal_id, collar_id, farmer_id, last_seen_at, last_seen_place, details, reported_utc)
                     VALUES (%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP())""",
                  (animal_id, collar['id'] if collar else None, g.current_user['id'], last_seen,
                   (d.get('last_seen_place') or '').strip()[:160] or None, (d.get('details') or '').strip()[:2000] or None))
        rid = c.lastrowid
        _log(c, rid, 'reported')
        import zrp
        zrp.link_report(c, animal_id, rid)      # a station may already have this animal on a case
        tracking = ''
        if collar:
            # Make the collar as findable as possible: resume it if paused, then track live.
            if collar['preset'] == col_mod.PAUSED:
                col_mod.set_paused(c, collar, False)
                c.execute("SELECT * FROM collars WHERE id=%s", (collar['id'],))
                collar = c.fetchone()
            col_mod.start_live(c, collar, TRACK_MINUTES)
            tracking = ' Its collar is tracking live, and the police can follow it.'
        name = a['name'] or a['tag_id'] or 'An animal'
        where = ', '.join(x for x in (a['district'], a['province']) if x)
        notify_police(c, a['province'], f"🚨 Stock theft reported: {name}",
                      f"{name} was reported stolen{' in ' + where if where else ''}."
                      f"{' It wears a GPS collar: open Stolen animals to follow it.' if collar else ''}", animal_id)
        db.commit(); db.close()
        return jsonify({"id": rid, "message": f"Reported stolen. The police have been told.{tracking}"}), 201

    @app.route('/theft-reports', methods=['GET'])
    @require_auth
    def list_theft_reports():
        """Police: open reports from every province, plus the last 30 days of closed ones.
        Farmer: their own reports."""
        user = g.current_user
        db = get_db(); c = db.cursor()
        if _is_police(user):
            w, args = officers.world(user)
            c.execute(f"""SELECT r.* FROM theft_reports r JOIN users u ON u.id=r.farmer_id WHERE {w} AND (r.status='open'
                            OR r.closed_at > NOW() - INTERVAL 30 DAY) ORDER BY r.status='open' DESC, r.reported_at DESC LIMIT 200""", args)
            police = True
        elif user['role'] == 'Farmer':
            c.execute("SELECT * FROM theft_reports WHERE farmer_id=%s ORDER BY reported_at DESC LIMIT 100", (user['id'],))
            police = False
        else:
            db.close(); return jsonify({"error": "Not found"}), 404
        out = [_report_view(c, r, police) for r in c.fetchall()]
        db.close()
        return jsonify(out)

    def _get(c, report_id):
        c.execute("SELECT * FROM theft_reports WHERE id=%s", (report_id,))
        r = c.fetchone()
        user = g.current_user
        if not r or not (_is_police(user) or (user['role'] == 'Farmer' and r['farmer_id'] == user['id'])):
            return None
        return r

    @app.route('/theft-reports/<int:report_id>/trail', methods=['GET'])
    @require_auth
    def theft_trail(report_id):
        """The collar's positions from 24 h before the animal was last seen (or reported) until
        the report was closed. Police only while it's open; every look is logged."""
        db = get_db(); c = db.cursor()
        r = _get(c, report_id)
        if not r:
            db.close(); return jsonify({"error": "Not found"}), 404
        police = _is_police(g.current_user)
        if police and r['status'] != 'open':
            db.close(); return jsonify({"error": "This report is closed: its trail is no longer shared with the police"}), 403
        if not r['collar_id']:
            db.close(); return jsonify({"positions": [], "collar": None})
        start = (r['last_seen_at'] or r['reported_utc']) - TRAIL_BEFORE
        end = r['closed_utc'] or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(minutes=5)
        c.execute("""SELECT fix_time, lat, lon, speed_kmh FROM collar_positions
                      WHERE collar_id=%s AND fix_time >= %s AND fix_time <= %s ORDER BY fix_time LIMIT 5000""",
                  (r['collar_id'], start, end))
        pts = [{'t': _clean(p['fix_time']), 'lat': float(p['lat']), 'lon': float(p['lon']), 'speed_kmh': p['speed_kmh']}
               for p in c.fetchall()]
        if police:
            # The police page refreshes every 30 s: log one look per officer per 15 minutes,
            # so the farmer's list shows real visits, not refreshes.
            c.execute("""SELECT 1 FROM theft_report_log WHERE report_id=%s AND user_id=%s AND action='viewed_trail'
                           AND at > NOW() - INTERVAL 15 MINUTE LIMIT 1""", (report_id, g.current_user['id']))
            if not c.fetchone():
                _log(c, report_id, 'viewed_trail')
                db.commit()
        out = {'positions': pts, 'collar': _collar_summary(c, r['collar_id'], police)}
        db.close()
        return jsonify(out)

    @app.route('/theft-reports/<int:report_id>/track', methods=['POST'])
    @require_auth
    def theft_track(report_id):
        """Police or the farmer: track the stolen animal's collar live for 30 minutes."""
        db = get_db(); c = db.cursor()
        r = _get(c, report_id)
        if not r or r['status'] != 'open':
            db.close(); return jsonify({"error": "Open report not found"}), 404
        if not r['collar_id']:
            db.close(); return jsonify({"error": "This animal has no collar"}), 400
        c.execute("SELECT * FROM collars WHERE id=%s", (r['collar_id'],))
        collar = c.fetchone()
        if collar['preset'] == col_mod.PAUSED:
            col_mod.set_paused(c, collar, False)
            c.execute("SELECT * FROM collars WHERE id=%s", (r['collar_id'],))
            collar = c.fetchone()
        col_mod.start_live(c, collar, TRACK_MINUTES)
        _log(c, report_id, 'tracked')
        db.commit(); db.close()
        return jsonify({"message": "Live tracking asked for. It starts when the collar next checks in, then it sends "
                                   "its position every minute for 30 minutes."})

    @app.route('/theft-reports/<int:report_id>', methods=['PATCH'])
    @require_auth
    def theft_update(report_id):
        """Police: set the ZRP case number, take the case, mark recovered.
        Farmer: mark recovered, or withdraw (found it / reported by mistake)."""
        d = request.json or {}
        db = get_db(); c = db.cursor()
        if not _get(c, report_id):
            db.close(); return jsonify({"error": "Not found"}), 404
        c.execute("SELECT * FROM theft_reports WHERE id=%s FOR UPDATE", (report_id,))
        r = c.fetchone()
        if r['status'] != 'open':
            db.close(); return jsonify({"error": "This report is already closed"}), 409
        user = g.current_user
        police = _is_police(user)
        import zrp
        k = zrp.report_case(c, report_id)
        if k and police:      # the case has one owner; this page must not change it from the side
            db.close(); return jsonify({"error": f"{k['station']} has this on a case. That station records what happens to the animal."}), 409
        if k and k['held'] and d.get('status'):
            db.close(); return jsonify({"error": f"The police are holding this animal at {k['held_at']}. The report closes when they hand it back to you."}), 409
        if 'police_case_no' in d:
            if not police:
                db.close(); return jsonify({"error": "Only the police can set the case number"}), 403
            case_no = (d.get('police_case_no') or '').strip()[:40] or None
            c.execute("UPDATE theft_reports SET police_case_no=%s, handled_by=%s WHERE id=%s", (case_no, user['id'], report_id))
            _log(c, report_id, 'case_no')
            create_notification(c, r['farmer_id'], 'stock_theft', '👮 Police are handling your theft report',
                                f"{user['full_name']} took your report{' (case ' + case_no + ')' if case_no else ''}.",
                                animal_id=r['animal_id'])
        status = d.get('status')
        if status:
            if status not in ('recovered', 'withdrawn') or (status == 'withdrawn' and police):
                db.close(); return jsonify({"error": "status must be 'recovered' (or 'withdrawn' by the farmer)"}), 400
            note = (d.get('note') or '').strip()[:300] or None
            close_report(c, r, status, user, note, create_notification)
        db.commit()
        c.execute("SELECT * FROM theft_reports WHERE id=%s", (report_id,))
        out = _report_view(c, c.fetchone(), police)
        db.close()
        return jsonify(out)
