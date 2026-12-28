"""ZRP workspace: one livestock complaint, five views (station team, Officer in
Charge, then district, provincial and national).

A complaint is written once, at the station that received it. Every figure above it
is counted from those same rows, so one complaint is counted once even when another
station secures the animals. "Secured" and "returned" are steps for the same animals
and are never added together.

Access comes from a dated posting (zrp_postings), as for DVS. The post decides what
an officer sees; rank does not. Command posts and anti-stock theft posts are separate
lines and are always shown as such. An officer without a posting keeps the ordinary
police dashboard and gets 403 here.

PFUMA never makes up a police number: RRB, CR and court references are typed in from
the station's own books. Nothing here is connected to a police system. The screens
are our proposal and ZRP has not confirmed them (DOCUMENTATION/stakeholder-research/).
"""
import datetime
import functools
import hashlib
import json
import re
import unicodedata

from flask import g, jsonify, request

import districts
from dvs import (DEMO_MARKER, NOT_LINKED, ZW, Stop, broken_line, clean, current_posting, day, key, marks, month_of, month_span, months_back, phone_time, text, today,
                 utcnow, whole)
from herd import norm_tag

KINDS = {'theft': 'Theft suspected', 'missing': 'Missing, cause not known', 'found': 'Found, owner not known'}
STAGES = {'investigating': 'Being investigated', 'court': 'Waiting for trial', 'closed': 'Closed'}
SPECIES = ('Cattle', 'Goat', 'Sheep', 'Donkey', 'Pig')
SIGN_DAYS = 7        # days after month end before a station's lists are late (our setting)
TELL_DAYS = 14       # days without word to the farmer before it is flagged (our setting)
HEADS = ('bulls', 'calves', 'cows', 'oxen', 'steers', 'pigs', 'sheep', 'goats', 'other_count')

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS zrp_units (
      id INT AUTO_INCREMENT PRIMARY KEY,
      kind VARCHAR(10) NOT NULL,              -- national / province / district / station
      name VARCHAR(100) NOT NULL,
      parent_id INT NULL,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_zrp_unit_parent (parent_id)
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_postings (
      id INT AUTO_INCREMENT PRIMARY KEY,
      user_id INT NOT NULL, unit_id INT NOT NULL,
      post VARCHAR(80) NOT NULL,
      line VARCHAR(12) NOT NULL,              -- command / stock_theft
      in_charge BOOLEAN NOT NULL DEFAULT FALSE,   -- Officer or Member in Charge of a station
      starts_on DATE NOT NULL, ends_on DATE NULL, revoked_at DATETIME NULL,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_zrp_post_user (user_id), KEY idx_zrp_post_unit (unit_id),
      FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_cases (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NOT NULL UNIQUE,
      station_id INT NOT NULL,
      kind VARCHAR(10) NOT NULL,              -- theft / missing / found
      rrb_no VARCHAR(40), cr_no VARCHAR(40), court_ref VARCHAR(60),   -- from the station's books
      farmer_id INT NULL,                     -- when the reporter has a PFUMA account
      reporter VARCHAR(120), reporter_phone VARCHAR(20),
      place VARCHAR(160), happened_on DATE NULL, details VARCHAR(1000),
      received_at DATETIME NOT NULL, received_by INT NULL, receiver VARCHAR(160),
      assigned_to INT NULL, acted_at DATETIME NULL,
      reviewed_at DATETIME NULL, reviewer VARCHAR(160), told_at DATETIME NULL,
      stage VARCHAR(14) NOT NULL DEFAULT 'investigating',
      court_at DATETIME NULL, closed_at DATETIME NULL, outcome VARCHAR(300),
      KEY idx_zrp_case (station_id, received_at), KEY idx_zrp_case_open (stage, station_id)
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_case_animals (
      id INT AUTO_INCREMENT PRIMARY KEY,
      case_id INT NOT NULL,
      theft_report_id INT NULL UNIQUE,        -- the farmer's own report in PFUMA
      animal_id INT NULL,
      species VARCHAR(20) NOT NULL, name VARCHAR(80), tag VARCHAR(64), description VARCHAR(200),
      head INT NOT NULL DEFAULT 1,
      secured INT NOT NULL DEFAULT 0, returned INT NOT NULL DEFAULT 0,    -- returned <= secured <= head
      secured_station_id INT NULL, secured_at DATETIME NULL, returned_at DATETIME NULL,
      withdrawn BOOLEAN NOT NULL DEFAULT FALSE,    -- the farmer said it was a mistake
      farmer_has BOOLEAN NOT NULL DEFAULT FALSE,   -- the farmer got it back without the police: not secured, not handed back
      farmer_says VARCHAR(10) NULL,                -- withdrawn / recovered: what the farmer told PFUMA. The station still decides.
      unmatched_animal_id INT NULL,                -- the PFUMA animal with this tag, which the station found is a different one
      KEY idx_zrp_ca (case_id), KEY idx_zrp_ca_tag (tag), KEY idx_zrp_ca_animal (animal_id), KEY idx_zrp_ca_sec (secured_station_id),
      FOREIGN KEY (case_id) REFERENCES zrp_cases(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_updates (
      id INT AUTO_INCREMENT PRIMARY KEY,
      case_id INT NOT NULL, message VARCHAR(300) NOT NULL,
      drafter VARCHAR(160), drafted_at DATETIME NOT NULL,
      approver VARCHAR(160), sent_at DATETIME NULL, how VARCHAR(12),     -- app / phone / in person
      notification_id INT NULL,
      KEY idx_zrp_upd (case_id),
      FOREIGN KEY (case_id) REFERENCES zrp_cases(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_checks (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NOT NULL UNIQUE,  -- made on the phone, so a retry can't count twice
      station_id INT NOT NULL, issuing_station_id INT NULL,
      place VARCHAR(160), clearance_no VARCHAR(60), permit_no VARCHAR(20),
      paper_count INT NULL, counted INT NOT NULL,
      result VARCHAR(10) NOT NULL,             -- agrees / partial / differs / not_found
      data LONGTEXT NOT NULL,                  -- what each record said at that moment
      checked_by INT NULL, checker VARCHAR(160),
      saved_at DATETIME NOT NULL, received_at DATETIME NOT NULL,
      followed_at DATETIME NULL, follower VARCHAR(160), follow_note VARCHAR(400),
      KEY idx_zrp_chk (station_id, saved_at), KEY idx_zrp_chk_iss (issuing_station_id), KEY idx_zrp_chk_no (clearance_no)
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_month_ends (
      id INT AUTO_INCREMENT PRIMARY KEY,
      station_id INT NOT NULL, month CHAR(7) NOT NULL,
      data LONGTEXT NOT NULL,                  -- both lists, frozen when signed
      signed_by INT NULL, signer VARCHAR(160), signed_at DATETIME NOT NULL,
      UNIQUE KEY uq_zrp_month (station_id, month)
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_queries (
      id INT AUTO_INCREMENT PRIMARY KEY,
      from_unit_id INT NOT NULL, to_unit_id INT NOT NULL, case_id INT NULL,
      asker VARCHAR(160), subject VARCHAR(160) NOT NULL, message VARCHAR(600) NOT NULL, asked_at DATETIME NOT NULL,
      reply VARCHAR(600), replier VARCHAR(160), replied_at DATETIME NULL,
      KEY idx_zrp_q_to (to_unit_id, replied_at), KEY idx_zrp_q_from (from_unit_id)
    )""",
    """CREATE TABLE IF NOT EXISTS zrp_log (
      id BIGINT AUTO_INCREMENT PRIMARY KEY,
      case_id INT NOT NULL, action VARCHAR(80) NOT NULL, detail VARCHAR(500),
      user_id INT NULL, actor VARCHAR(160), at DATETIME NOT NULL,
      KEY idx_zrp_log (case_id, id),
      FOREIGN KEY (case_id) REFERENCES zrp_cases(id) ON DELETE CASCADE
    )""",
]


def ensure_schema(c, add_column_if_missing):
    for ddl in SCHEMA:
        c.execute(ddl)
    add_column_if_missing('zrp_case_animals', 'farmer_has', "farmer_has BOOLEAN NOT NULL DEFAULT FALSE")
    add_column_if_missing('zrp_case_animals', 'farmer_says', "farmer_says VARCHAR(10) NULL")
    add_column_if_missing('zrp_case_animals', 'unmatched_animal_id', "unmatched_animal_id INT NULL")
    add_column_if_missing('sale_clearances', 'station_id', "station_id INT NULL")   # who cleared it


# ── posting and scope ────────────────────────────────────────────
def broken_posting(c, p):
    return broken_line(c, p, 'zrp_units', ('station', 'district', 'province', 'national'))


def posting_of(c, user):
    """This user's current ZRP posting with its place in the force, or None."""
    if not user or user.get('role') != 'Police' or user.get('verification_status') != 'verified':
        return None
    c.execute("""SELECT p.*, u.kind, u.name AS unit_name, u.parent_id FROM zrp_postings p LEFT JOIN zrp_units u ON u.id=p.unit_id
                  WHERE p.user_id=%s AND p.revoked_at IS NULL AND p.starts_on<=%s AND (p.ends_on IS NULL OR p.ends_on>=%s)
                  ORDER BY p.starts_on DESC, p.id DESC LIMIT 1""", (user['id'], today(), today()))
    p = c.fetchone()
    if not p:
        return None
    if broken_posting(c, p):
        raise Stop(NOT_LINKED, 409)
    p['level'] = p['kind'] if p['kind'] != 'station' else 'lead' if p['in_charge'] else 'team'
    p['full_name'] = user['full_name']
    p['chain'], up = [], p['unit_id']
    while up:
        c.execute("SELECT id, kind, name, parent_id FROM zrp_units WHERE id=%s", (up,))
        u = c.fetchone()
        if not u:
            break
        p['chain'].append(u)
        up = u['parent_id']
    p['at'] = {u['kind']: u for u in p['chain']}
    p['station'] = unit_label(p['kind'], p['unit_name'])
    p['label'] = f"{user['full_name']}, {p['post']}, {p['station']}"[:160]
    return p


def unit_label(kind, name):
    return {'national': 'Police General Headquarters', 'province': f'{name} province', 'district': f'{name} district',
            'station': f'{name} Police Station'}[kind]


STATIONS = """SELECT s.id, s.name, d.id AS district_id, d.name AS district, p.id AS province_id, p.name AS province
                FROM zrp_units s JOIN zrp_units d ON d.id=s.parent_id JOIN zrp_units p ON p.id=d.parent_id WHERE s.kind='station'"""


def stations(c, me, unit_id=None):
    col = {'team': 's.id', 'lead': 's.id', 'district': 'd.id', 'province': 'p.id', 'national': 'p.parent_id'}[me['level']]
    sql, args = f"{STATIONS} AND {col}=%s", [me['unit_id']]
    if unit_id:
        sql += " AND (s.id=%s OR d.id=%s OR p.id=%s)"; args += [unit_id] * 3
    c.execute(sql + " ORDER BY p.name, d.name, s.name", args)
    return c.fetchall()


def ids_of(rows):
    return [r['id'] for r in rows] or [0]


def users_at(c, unit_id, lead_only=False):
    """User ids whose current posting is at this office, by the same test that opens their workspace."""
    c.execute("SELECT DISTINCT user_id FROM zrp_postings WHERE unit_id=%s AND revoked_at IS NULL", (unit_id,))
    out = set()
    for r in c.fetchall():
        me = current_posting(c, r['user_id'], posting_of)
        if me and me['unit_id'] == unit_id and (me['level'] == 'lead' or not lead_only):
            out.add(r['user_id'])
    return out


def own_farmers(me):
    """A demo posting only ever meets demo farmers, and a real one never does."""
    return ("u.avatar_seed=%s" if me['is_demo'] else "(u.avatar_seed IS NULL OR u.avatar_seed<>%s)"), [DEMO_MARKER]


def note(c, me, case_id, action, detail=None, at=None):
    c.execute("INSERT INTO zrp_log (case_id, action, detail, user_id, actor, at) VALUES (%s,%s,%s,%s,%s,%s)",
              (case_id, action[:80], (detail or '')[:500] or None, me.get('user_id'), me['label'], at or utcnow()))


# An animal the police are still looking for or holding. The same test decides what a road
# check flags and what can't be sold, so the two can't disagree.
LIVE = "k.stage<>'closed' AND NOT a.withdrawn AND NOT a.farmer_has AND a.returned<a.head"


def _case_of(c, a, lock):
    """Names for a case animal. Only the case row is locked, never the stations."""
    c.execute(f"SELECT rrb_no, station_id, stage FROM zrp_cases WHERE id=%s {lock}", (a['case_id'],))
    k = c.fetchone()
    c.execute("SELECT id, name FROM zrp_units WHERE id IN (%s,%s)", (k['station_id'], a['secured_station_id'] or 0))
    names = {u['id']: unit_label('station', u['name']) for u in c.fetchall()}
    home = names[k['station_id']]
    return {**a, 'rrb_no': k['rrb_no'], 'stage': k['stage'], 'station': home, 'held': a['secured'] > a['returned'], 'held_at': names.get(a['secured_station_id'], home)}


def name_words(x):
    """The words of a person's name, in any order: 'MOYO Tendai' and 'Tendai Moyo' are the same."""
    return sorted(re.findall(r'\w+', unicodedata.normalize('NFKC', x or '').casefold()))


def shared_names(a, b):
    return {w for w in set(name_words(a)) & set(name_words(b)) if len(w) > 1 and w not in ('mr', 'mrs', 'ms', 'miss', 'dr')}


SIDES = 'north|south|east|west|central'
TOWN = 'urban|town|city|municipality'
UNSURE = {'or', 'and', 'either', 'via', 'then', 'not', 'from', 'near', 'province', 'provinces', 'district', 'districts', 'rural', 'peri', *TOWN.split('|'), *SIDES.split('|')}


def district_finder():
    """Returns find(text): the one district a written place names, or None when a person has to read it.
    'Gutu, Masvingo Province' is Gutu. None for 'Masvingo Province' (no district), 'Gutu or Masvingo District'
    (two), 'Gutu, Masvingo' (Masvingo is a district too) and 'Gutu, Midlands' (Gutu isn't in Midlands).
    A town and the rural district around it are two places: 'Mutare Urban', 'Mutare Rural' and a plain 'Mutare',
    which could be either, never match each other. Gutu has no separate town, so 'Gutu Rural' is Gutu and 'Gutu Urban' is None."""
    plain = lambda x: ' '.join('mount' if w == 'mt' else w for w in re.findall(r'[a-z]+', (x or '').lower()))
    # From the checked list, never from the office table: that can be empty, or hold only demo offices.
    known, parts = {}, {}      # the province of each name, and which of 'rural' and 'urban' it has
    for group, part in ((districts.DISTRICTS, 'rural'), (districts.CITIES, 'urban'), (districts.TOWNS, 'urban')):
        for p, names in group.items():
            for d in map(plain, names):
                name = re.sub(' (?:rural|urban)$', '', d)
                known[name] = plain(p)
                parts.setdefault(name, set()).add('rural' if d.endswith(' rural') else part)
    cities = {plain(d) for names in districts.CITIES.values() for d in names}      # a plain 'Harare' is the city
    same = {plain(other): plain(d) for other, d in districts.ALSO.items()}
    known.update({other: known[d] for other, d in same.items()})
    longest = lambda names: sorted(names, key=len, reverse=True)
    # a province that shares its name with a district only counts as the province when it says so
    provinces = [(p, re.compile(rf"\b{p}{' (?:metropolitan )?province' if p in known else '(?: province)?'}\b")) for p in longest(set(known.values()))]
    places = [(d, re.compile(rf'\b{d}\b(?: ({SIDES})\b)?(?: (rural|{TOWN})\b)?(?: district\b)?')) for d in longest(known)]

    def place(m, d):
        d, part = same.get(d, d), m[2] and ('rural' if m[2] == 'rural' else 'urban')
        if part and part not in parts[d]:
            return None
        if len(parts[d]) == 1 or (d in cities and part == 'urban'):
            part = None
        return (d, *filter(None, [m[1], part]))

    def find(text):
        if re.search(r'[/&+?;]', text or ''):
            return None
        left, within, hits = plain(text), set(), set()
        for p, there in provinces:
            left, n = there.subn(' | ', left)
            if n:
                within.add(p)
        for d, there in places:
            hits |= {place(m, d) for m in there.finditer(left)}
            left = there.sub(' | ', left)
        if len(hits) != 1 or None in hits or UNSURE & set(left.split()):      # a word that changes the meaning was left over
            return None
        hit = hits.pop()
        return hit if within <= {known[hit[0]]} else None
    return find


def on_case(c, animal_id, lock=''):
    """The open station case this animal is on, or None. With `lock` it reads what is saved right now."""
    c.execute(f"SELECT * FROM zrp_case_animals a WHERE a.animal_id=%s AND NOT a.withdrawn AND NOT a.farmer_has AND a.returned<a.head ORDER BY a.id {lock}", (animal_id,))
    return next((k for k in (_case_of(c, a, lock) for a in c.fetchall()) if k['stage'] != 'closed'), None)


def link_report(c, animal_id, report_id):
    """The farmer reported an animal a station already has on a case: one case, not two."""
    k = on_case(c, animal_id)
    if not k:
        return
    if k['theft_report_id']:      # reported again after closing the first report
        c.execute("SELECT status FROM theft_reports WHERE id=%s", (k['theft_report_id'],))
        if (c.fetchone() or {}).get('status') == 'open':
            return
    c.execute("UPDATE zrp_case_animals SET theft_report_id=%s, farmer_says=NULL WHERE id=%s", (report_id, k['id']))
    # Messages go to this farmer when every matched animal on the case is theirs.
    c.execute("""UPDATE zrp_cases k SET k.farmer_id=(SELECT farmer_id FROM theft_reports WHERE id=%s) WHERE k.id=%s AND k.farmer_id IS NULL AND k.kind<>'found'
                    AND NOT EXISTS (SELECT 1 FROM zrp_case_animals z JOIN animals a ON a.id=z.animal_id JOIN theft_reports r ON r.id=%s
                                     WHERE z.case_id=k.id AND a.owner_id<>r.farmer_id)""", (report_id, k['case_id'], report_id))
    note(c, {'label': 'The farmer'}, k['case_id'], 'Farmer also reported it in PFUMA')


def report_case(c, report_id, lock=True):
    """The station case behind a farmer's report, and whether police hold the animal."""
    c.execute(f"SELECT * FROM zrp_case_animals WHERE theft_report_id=%s {'FOR UPDATE' if lock else ''}", (report_id,))
    a = c.fetchone()
    return a and _case_of(c, a, 'LOCK IN SHARE MODE' if lock else '')


def theft_closed(c, report_id, status):
    """The farmer closed their own report. The station's case keeps the animal, and it still
    can't be sold, until an Officer in Charge releases it (act, 'release')."""
    c.execute("SELECT * FROM zrp_case_animals WHERE theft_report_id=%s FOR UPDATE", (report_id,))
    a = c.fetchone()
    if not a or a['withdrawn'] or a['farmer_has'] or a['returned'] == a['head']:
        return
    name = a['name'] or a['tag'] or a['species']
    c.execute("UPDATE zrp_case_animals SET farmer_says=%s WHERE id=%s", (status, a['id']))
    if status == 'recovered':
        note(c, {'label': 'The farmer'}, a['case_id'], 'Farmer says the animal is back', name)
    else:
        note(c, {'label': 'The farmer'}, a['case_id'], 'Farmer withdrew the report', name)


def for_farmer(c, report_id):
    """What the farmer sees about the police side of their own report."""
    c.execute("""SELECT k.id, k.rrb_no, k.cr_no, k.stage, u.name FROM zrp_case_animals a JOIN zrp_cases k ON k.id=a.case_id
                   JOIN zrp_units u ON u.id=k.station_id WHERE a.theft_report_id=%s""", (report_id,))
    k = c.fetchone()
    if not k:
        return None
    c.execute("SELECT message, sent_at FROM zrp_updates WHERE case_id=%s AND sent_at IS NOT NULL ORDER BY id DESC LIMIT 5", (k['id'],))
    return {'station': unit_label('station', k['name']), 'rrb_no': k['rrb_no'], 'cr_no': k['cr_no'], 'stage': STAGES[k['stage']],
            'updates': [clean(x) for x in c.fetchall()], 'held_at': (lambda r: r['held_at'] if r['held'] else None)(report_case(c, report_id, lock=False))}


HIGH = ('province', 'national')      # these posts get counts and references, not names or free text


def register(app, get_db, require_auth, require_role, create_notification):

    def route(path, methods=('GET',), levels=None):
        """Opens the database, loads the posting, commits on success and turns Stop into JSON."""
        def deco(fn):
            @app.route(path, methods=list(methods), endpoint=f'zrp_{fn.__name__}')
            @require_auth
            @require_role('Police')
            @functools.wraps(fn)
            def wrapper(**kw):
                db = get_db()
                try:
                    c = db.cursor()
                    me = posting_of(c, g.current_user)
                    if not me:
                        raise Stop('This account has no ZRP posting', 403)
                    if levels and me['level'] not in levels:
                        raise Stop('Your post does not cover this action', 403)
                    out = fn(c, me, **kw)
                    db.commit()
                    body, code = out if isinstance(out, tuple) and len(out) == 2 and isinstance(out[1], int) else (out, 200)
                    return jsonify(clean(body)), code
                except Stop as e:
                    db.rollback()
                    return jsonify({'error': e.message, **e.extra}), e.code
                finally:
                    db.close()
            return wrapper
        return deco

    def body():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise Stop('Nothing was sent')
        return d

    def tell(c, me, user_ids, title, message):
        for u in set(user_ids) - {me['user_id']}:
            create_notification(c, u, 'stock_theft', title[:150], message[:300], related_user_id=me['user_id'])

    @app.route('/zrp/me', methods=['GET'])
    @require_auth
    def zrp_me():
        db = get_db()
        try:
            me = posting_of(db.cursor(), g.current_user)
            if not me:
                return jsonify({'posting': None})
            return jsonify({'posting': clean({k: me[k] for k in ('level', 'full_name', 'post', 'line', 'station', 'unit_id', 'unit_name', 'label', 'starts_on')})
                            | {'is_demo': bool(me['is_demo'])}, 'lists': {'kinds': KINDS, 'stages': STAGES, 'species': SPECIES}})
        finally:
            db.close()

    def incident_day(at):
        return ((at or utcnow()) + ZW).date().isoformat()

    # ── loose reports: farmers' PFUMA reports no station has taken yet ──
    def loose_reports(c, me, station_rows=None):
        own, args = own_farmers(me)
        sql = f"""SELECT r.id, r.animal_id, r.reported_utc, r.last_seen_place, r.details, a.name, a.tag_id, a.species, u.id AS farmer_id,
                         u.full_name AS farmer, u.phone, u.district, u.province
                    FROM theft_reports r JOIN users u ON u.id=r.farmer_id JOIN animals a ON a.id=r.animal_id
                   WHERE r.status='open' AND {own} AND NOT EXISTS (SELECT 1 FROM zrp_case_animals x WHERE x.theft_report_id=r.id)"""
        if me['level'] != 'national':
            sql += " AND u.province=%s"; args.append(me['at']['province']['name'])
            if me['level'] != 'province':
                sql += " AND TRIM(u.district)=%s"; args.append(me['at']['district']['name'])
        c.execute(sql + " ORDER BY r.reported_utc", args)
        rows = c.fetchall()
        for r in rows:
            r['incident'] = f"{r['farmer_id']}-{incident_day(r['reported_utc'])}"
            if me['level'] in HIGH:
                r['farmer'] = r['phone'] = r['details'] = r['last_seen_place'] = None
        return rows

    # ── cases ──
    CASE = """SELECT k.*, s.name AS station, s.parent_id AS district_id, d.name AS district, au.full_name AS assignee,
                     (SELECT COALESCE(SUM(head),0) FROM zrp_case_animals a WHERE a.case_id=k.id AND NOT withdrawn) AS head,
                     (SELECT COALESCE(SUM(secured),0) FROM zrp_case_animals a WHERE a.case_id=k.id AND NOT withdrawn) AS secured,
                     (SELECT COALESCE(SUM(returned),0) FROM zrp_case_animals a WHERE a.case_id=k.id AND NOT withdrawn) AS returned,
                     (SELECT GROUP_CONCAT(DISTINCT species ORDER BY species SEPARATOR ', ') FROM zrp_case_animals a WHERE a.case_id=k.id) AS species,
                     (SELECT GROUP_CONCAT(DISTINCT u2.name) FROM zrp_case_animals a JOIN zrp_units u2 ON u2.id=a.secured_station_id
                       WHERE a.case_id=k.id AND a.secured_station_id<>k.station_id) AS elsewhere
                FROM zrp_cases k JOIN zrp_units s ON s.id=k.station_id JOIN zrp_units d ON d.id=s.parent_id
                LEFT JOIN users au ON au.id=k.assigned_to"""

    def in_scope(ids):
        m = marks(ids)
        return f"(k.station_id IN ({m}) OR EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.case_id=k.id AND z.secured_station_id IN ({m})))", [*ids, *ids]

    def slim(me, k):
        """A case as this post may see it. Above district, no names or phone numbers."""
        k = dict(k)
        for x in ('client_key', 'farmer_id', 'received_by'):
            k.pop(x, None)
        for x in ('head', 'secured', 'returned'):
            k[x] = int(k[x])
        k['days'] = max(0, ((utcnow() + ZW).date() - (k['received_at'] + ZW).date()).days)
        k['quiet_days'] = max(0, (utcnow() - (k['told_at'] or k['received_at'])).days)
        k['own'] = k['station_id'] == me['unit_id']
        if me['level'] in HIGH:
            k['reporter'] = k['reporter_phone'] = k['details'] = k['outcome'] = k['place'] = None
        return k

    def the_case(c, me, case_id, lock=False):
        if lock:
            c.execute("SELECT id FROM zrp_cases WHERE id=%s FOR UPDATE", (case_id,)); c.fetchone()
        where, args = in_scope(ids_of(stations(c, me)))
        # A locking read, so this sees what another officer saved while we waited.
        c.execute(f"{CASE} WHERE k.id=%s AND {where}{' LOCK IN SHARE MODE' if lock else ''}", (case_id, *args))
        k = c.fetchone()
        if not k:
            raise Stop('That case is not in your area', 404)
        return k

    @route('/zrp/cases')
    def list_cases(c, me):
        show, unit = request.args.get('show', 'open'), request.args.get('unit', type=int)
        q, ids = (request.args.get('q') or '').strip(), ids_of(stations(c, me, unit))
        signed, extra_out = {}, {}
        # The lists match the figures on the first screen: a case belongs to its own station.
        # Cases a station only helped with are under 'held' and 'linked', and in a search.
        if q or show in ('held', 'linked'):
            where, args = in_scope(ids)
        else:
            where, args = f"k.station_id IN ({marks(ids)})", [*ids]
        extra = {'open': "k.stage<>'closed'", 'mine': "k.stage<>'closed' AND k.assigned_to=%s", 'court': "k.stage='court'", 'closed': "k.stage='closed'",
                 'waiting': "k.stage<>'closed' AND k.acted_at IS NULL", 'untold': "k.stage<>'closed' AND COALESCE(k.told_at,k.received_at)<%s",
                 'held': f"k.stage<>'closed' AND EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.case_id=k.id AND NOT z.withdrawn AND z.secured>z.returned AND z.secured_station_id IN ({marks(ids)}))",
                 'period': "k.kind<>'found' AND k.received_at>=%s AND k.received_at<%s",
                 'linked': "EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.case_id=k.id AND z.secured_station_id<>k.station_id)"}
        if show not in extra:
            raise Stop('Unknown list')
        if show == 'mine':
            args.append(me['user_id'])
        if show == 'untold':
            args.append(utcnow() - datetime.timedelta(days=TELL_DAYS))
        if show == 'held':
            args += ids
        if show == 'period':      # exactly the cases behind one figure in Compare and report
            p = period(c, ids, whole(request.args.get('months'), 'Months', 1, 6))
            which = 'before' if request.args.get('last_year') else 'now'
            where, args, signed = f"k.station_id IN ({marks(p['full'] or [0])})", [*(p['full'] or [0]), *span(p[which])], p['cases' if which == 'now' else 'cases_before']
            extra_out = {'signed': sum(x[which] for x in p['count'].values()), 'unlisted': p['unlisted'](p[which]), 'from': p[which][-1], 'to': p[which][0]}
        sql = f"{CASE} WHERE {where} AND {extra[show]}"
        if q:
            tag = norm_tag(q); hits = [h['id'] for h in find_tag(c, me, tag)] or [0]      # an old or electronic tag finds the case too
            sql += f" AND (k.rrb_no LIKE %s OR k.cr_no LIKE %s OR EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.case_id=k.id AND (z.tag=%s OR z.animal_id IN ({marks(hits)}))))"
            args += [f'%{q}%', f'%{q}%', tag, *hits]
        c.execute(f"{sql} ORDER BY k.received_at DESC LIMIT {5000 if show == 'period' else 300}", args)
        rows = [slim(me, k) for k in c.fetchall()]
        for r in rows if show == 'period' and not extra_out['unlisted'] else []:
            r['late'] = r['id'] not in signed
        return extra_out | {'cases': rows, 'loose': loose_reports(c, me) if show in ('open', 'waiting') and not q and not unit else []}

    def add_case(c, me, d, k):
        kind = d.get('kind')
        if kind not in KINDS:
            raise Stop('Choose what is known')
        rrb = text(d.get('rrb_no'), size=40)
        c.execute("SELECT id FROM zrp_units WHERE id=%s FOR UPDATE", (me['unit_id'],)); c.fetchall()   # one new case at a time per station
        if rrb:
            c.execute("SELECT 1 FROM zrp_cases WHERE station_id=%s AND rrb_no=%s LOCK IN SHARE MODE", (me['unit_id'], rrb))
            if c.fetchone():
                raise Stop('Your station already has a case with this RRB number', 409)
        rows, farmer = [], None
        wanted = d.get('report_ids') or []
        if wanted:
            open_now = {r['id']: r for r in loose_reports(c, me)}
            for rid in dict.fromkeys(wanted):
                r = open_now.get(rid)
                c.execute("SELECT status FROM theft_reports WHERE id=%s FOR UPDATE", (rid,))
                live = c.fetchone()
                c.execute("SELECT 1 FROM zrp_case_animals WHERE theft_report_id=%s LOCK IN SHARE MODE", (rid,))
                if not r or not live or live['status'] != 'open' or c.fetchone():
                    raise Stop('One of these reports was already taken or closed. Reload the page.', 409)
                if farmer and farmer['farmer_id'] != r['farmer_id']:
                    raise Stop('These reports are from different farmers. Make one case each.')
                farmer = r
                rows.append({'theft_report_id': rid, 'animal_id': r['animal_id'], 'species': r['species'], 'name': r['name'], 'tag': norm_tag(r['tag_id'] or '') or None, 'head': 1})
        for a in d.get('animals') or []:
            if a.get('species') not in SPECIES:
                raise Stop('Choose the kind of animal')
            tag = norm_tag(str(a.get('tag') or ''))[:64] or None
            head = whole(a.get('head') or 1, 'Number of animals', 1, 2000)
            if tag and head != 1:
                raise Stop('A tag belongs to one animal. Put each tagged animal on its own line.')
            hits = [h for h in find_tag(c, me, tag) if h['species'] == a['species']] if tag else []
            hit = hits[0] if len(hits) == 1 else {}      # several animals with one tag: matched to none, a person decides
            rows.append({'theft_report_id': None, 'animal_id': hit.get('id'), 'species': a['species'], 'name': hit.get('name'), 'tag': tag,
                         'description': text(a.get('description'), size=200), 'head': head})
        if not rows:
            raise Stop('Add at least one animal')
        if len(rows) > 200:
            raise Stop('Put no more than 200 lines on one case')
        for f in ('tag', 'animal_id'):
            seen = [r[f] for r in rows if r[f]]
            if len(set(seen)) != len(seen):
                raise Stop('One animal is on this report twice. Its printed and electronic tags are the same animal.')
        beasts = sorted(r['animal_id'] for r in rows if r['animal_id'])
        if beasts:      # a sale takes the same lock, so either the sale or this case is first
            c.execute(f"SELECT id FROM animals WHERE id IN ({marks(beasts)}) ORDER BY id FOR UPDATE", beasts); c.fetchall()
        for r in rows:
            if not r['animal_id']:
                continue
            other = on_case(c, r['animal_id'], 'LOCK IN SHARE MODE')
            if other:
                raise Stop(f"{r['name'] or r['tag']} is already on {'RRB ' + other['rrb_no'] if other['rrb_no'] else 'a case'} at {other['station']}. Use that case.", 409)
            if not r['theft_report_id']:      # the farmer also reported it in PFUMA: join the two
                c.execute("""SELECT r.id, r.farmer_id FROM theft_reports r WHERE r.animal_id=%s AND r.status='open'
                                AND NOT EXISTS (SELECT 1 FROM zrp_case_animals x WHERE x.theft_report_id=r.id) ORDER BY r.id DESC LIMIT 1 FOR UPDATE""", (r['animal_id'],))
                rep = c.fetchone()
                if rep:
                    r['theft_report_id'], r['farmer_id'] = rep['id'], rep['farmer_id']
        phone = farmer['phone'] if farmer else text(d.get('reporter_phone'), size=20)
        # PFUMA messages go to the farmer whose own report is on the case. A phone number typed at the
        # desk only picks an account when the name and the animals agree with it.
        owners = {r['farmer_id'] for r in rows if r.get('farmer_id')} | ({farmer['farmer_id']} if farmer else set())
        if len(owners) > 1:
            raise Stop('These animals were reported by different farmers. Make one case each.')
        farmer_id = owners.pop() if owners else None
        link = d.get('link_account')      # None: not asked yet. False: don't use the account. Otherwise the code from the question the officer said yes to.
        if phone and not farmer and kind != 'found' and link is not False:
            own, args = own_farmers(me)
            number = phone.replace(' ', '')
            c.execute(f"SELECT u.id, u.full_name FROM users u WHERE u.role='Farmer' AND u.phone=%s AND {own}", (number, *args))
            acct = c.fetchone()
            if acct and acct['id'] != farmer_id:
                of = {farmer_id} - {None}
                if beasts:
                    c.execute(f"SELECT DISTINCT owner_id FROM animals WHERE id IN ({marks(beasts)})", beasts)
                    of |= {r['owner_id'] for r in c.fetchall()}
                if of - {acct['id']}:
                    raise Stop('This phone number belongs to a different PFUMA farmer from the one who has these animals. Check the number.', 409)
                theirs, given = name_words(acct['full_name']), name_words(text(d.get('reporter'), size=120))
                shared = shared_names(acct['full_name'], d.get('reporter'))
                if not shared:
                    raise Stop('This phone number belongs to a PFUMA account in another name. Check the number.', 409)
                if theirs != given or len(given) < 2:      # relatives share names, and often a phone
                    # The yes only counts for this report, this account and this reporter.
                    asked = hashlib.sha256(json.dumps([k, acct['id'], acct['full_name'], number, given]).encode()).hexdigest()[:32]
                    if link != asked:
                        hint = re.sub(r'\w+', lambda m: m[0] if set(name_words(m[0])) & shared else m[0][0] + '•••', acct['full_name'])
                        raise Stop(f"This phone number is on PFUMA under {hint}. Ask the person for the full name on their account. Is it the same person?", 409, confirm=asked)
                farmer_id = acct['id']
        when = day(d.get('happened_on'), 'Date it happened', False)
        if when and when > today():
            raise Stop('The date it happened is in the future')
        reporter = farmer['farmer'] if farmer else text(d.get('reporter'), None if kind == 'found' else 'Name of the person reporting', 120)
        c.execute("""INSERT INTO zrp_cases (client_key, station_id, kind, rrb_no, cr_no, farmer_id, reporter, reporter_phone, place, happened_on, details,
                       received_at, received_by, receiver) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, me['unit_id'], kind, rrb, text(d.get('cr_no'), size=40), farmer_id, reporter, phone,
                   text(d.get('place'), size=160) or (farmer or {}).get('last_seen_place'), when, text(d.get('details'), size=1000),
                   farmer['reported_utc'] if farmer and farmer['reported_utc'] else utcnow(), me['user_id'], me['label']))
        cid = c.lastrowid
        for r in rows:
            c.execute("""INSERT INTO zrp_case_animals (case_id, theft_report_id, animal_id, species, name, tag, description, head)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (cid, r['theft_report_id'], r['animal_id'], r['species'], r['name'], r['tag'], r.get('description'), r['head']))
        linked = [r['theft_report_id'] for r in rows if r['theft_report_id']]
        if linked:
            c.execute(f"UPDATE theft_reports SET handled_by=%s, police_case_no=COALESCE(%s, police_case_no) WHERE id IN ({marks(linked)})",
                      (me['user_id'], text(d.get('cr_no'), size=40), *linked))
        heads = sum(r['head'] for r in rows)
        note(c, me, cid, 'Report received', f"{heads} animal{'s' if heads != 1 else ''}" + (f", RRB {rrb}" if rrb else ''))
        return cid, farmer_id, rrb

    @route('/zrp/cases', ('POST',), ('team', 'lead'))
    def new_case(c, me):
        d = body(); k = key(d.get('client_key'))
        c.execute("SELECT id, received_by FROM zrp_cases WHERE client_key=%s", (k,))
        old = c.fetchone()
        if old:
            if old['received_by'] != me['user_id']:
                raise Stop('That record key is already used', 409)
            return {'id': old['id']}
        cid, farmer_id, rrb = add_case(c, me, d, k)
        if farmer_id:
            create_notification(c, farmer_id, 'stock_theft', f"{me['station']} has your report"[:150],
                                f"Your report is with {me['station']}.{f' RRB number {rrb}.' if rrb else ''} You will be told here when there is news.")
        tell(c, me, users_at(c, me['unit_id'], True), 'New livestock report', f"{me['full_name']} recorded a new report{f', RRB {rrb}' if rrb else ''}.")
        return {'id': cid}, 201

    SAFE = re.compile(r'Report received|Given to an officer|Sent to court|Numbers entered|Farmer told|Case opened from a check')

    @route('/zrp/cases/<int:case_id>')
    def one_case(c, me, case_id):
        k = the_case(c, me, case_id)
        c.execute("""SELECT a.*, u.name AS held_at FROM zrp_case_animals a LEFT JOIN zrp_units u ON u.id=a.secured_station_id WHERE a.case_id=%s ORDER BY a.id""", (case_id,))
        animals = c.fetchall()
        tagged = [a['animal_id'] for a in animals if a['animal_id']]
        old = {}
        if tagged:
            c.execute(f"SELECT animal_id, code, ended_on FROM animal_eids WHERE active_code IS NULL AND animal_id IN ({marks(tagged)}) ORDER BY id", tagged)
            old = {r['animal_id']: r for r in c.fetchall()}
        for a in animals:
            if me['level'] in HIGH:
                a['description'] = None
            a['retagged'] = {'code': old[a['animal_id']]['code'], 'on': old[a['animal_id']]['ended_on']} if a['animal_id'] in old else None
        c.execute("""SELECT x.id, x.message, x.drafter, x.drafted_at, x.approver, x.sent_at, x.how, n.read_at IS NOT NULL AS seen
                       FROM zrp_updates x LEFT JOIN notifications n ON n.id=x.notification_id WHERE x.case_id=%s ORDER BY x.id DESC""", (case_id,))
        updates = c.fetchall()
        c.execute("SELECT action, detail, actor, at FROM zrp_log WHERE case_id=%s ORDER BY at, id", (case_id,))
        history = c.fetchall()
        if me['level'] in HIGH:      # what was done and by whom, without the free text
            history = [h if SAFE.match(h['action']) else h | {'detail': None} for h in history]
        c.execute("""SELECT q.id, q.subject, q.asked_at, q.replied_at, q.reply, u.name AS to_unit FROM zrp_queries q JOIN zrp_units u ON u.id=q.to_unit_id
                      WHERE q.case_id=%s ORDER BY q.id DESC""", (case_id,))
        questions = [q | {'answered': bool(q['replied_at'])} | ({'reply': None, 'subject': None} if me['level'] in HIGH else {}) for q in c.fetchall()]
        to = None
        if k['farmer_id'] and me['level'] not in HIGH:
            c.execute("SELECT full_name FROM users WHERE id=%s", (k['farmer_id'],))
            to = (c.fetchone() or {}).get('full_name')
        out = {'case': slim(me, k) | {'has_account': bool(k['farmer_id']), 'messages_to': to}, 'animals': animals, 'history': history, 'questions': questions}
        if me['level'] in HIGH:
            updates = [dict(u, message=None) for u in updates]
        out['updates'] = [dict(u, seen=bool(u['seen'])) for u in updates]
        if k['station_id'] == me['unit_id'] and me['level'] == 'lead':
            here = users_at(c, me['unit_id'])      # never empty: the officer asking is one of them
            c.execute(f"SELECT id, full_name AS name FROM users WHERE id IN ({marks(here)}) ORDER BY full_name", (*here,))
            out['staff'] = c.fetchall()
        return out

    def secure_rows(c, me, k, rows, where):
        """rows: [(locked case-animal row, how many)]"""
        for a, n in rows:
            c.execute("UPDATE zrp_case_animals SET secured=secured+%s, secured_station_id=%s, secured_at=%s WHERE id=%s", (n, me['unit_id'], utcnow(), a['id']))
        total = sum(n for _, n in rows)
        c.execute("UPDATE zrp_cases SET acted_at=COALESCE(acted_at,%s) WHERE id=%s", (utcnow(), k['id']))
        note(c, me, k['id'], f"{total} animal{'s' if total != 1 else ''} secured", ', '.join(x for x in (where, ', '.join(a['name'] or a['tag'] or a['species'] for a, _ in rows)) if x))
        tell(c, me, users_at(c, k['station_id']), f"{total} animal{'s' if total != 1 else ''} secured",
             f"{me['station']} secured {total} from your report{' RRB ' + k['rrb_no'] if k['rrb_no'] else ''}. Name who follows up.")
        return total

    def locked_animals(c, case_id):
        # Farmers' reports first: closing a report outside the case locks in that order too.
        c.execute("SELECT id FROM theft_reports WHERE id IN (SELECT theft_report_id FROM zrp_case_animals WHERE case_id=%s) ORDER BY id FOR UPDATE", (case_id,)); c.fetchall()
        c.execute("SELECT * FROM zrp_case_animals WHERE case_id=%s ORDER BY id FOR UPDATE", (case_id,))
        return {a['id']: a for a in c.fetchall()}

    def picked(d, animals, most, what):
        out = []
        for x in d.get('animals') or []:
            a = animals.get(x.get('id'))
            if not a or a['withdrawn'] or a['farmer_has']:
                raise Stop('That animal is not on this case')
            n = whole(x.get('n'), 'Number of animals', 0, 100000)
            if n > most(a):
                raise Stop(f"Only {most(a)} of {a['name'] or a['tag'] or a['species']} can be {what}", 409)
            if n:
                out.append((a, n))
        if not out:
            raise Stop('Choose at least one animal')
        if len({a['id'] for a, _ in out}) != len(out):
            raise Stop('An animal was listed twice')
        return out

    @route('/zrp/cases/<int:case_id>/<what>', ('POST',), ('team', 'lead'))
    def act(c, me, case_id, what):
        import theft
        d = body()
        lead_only = ('assign', 'review', 'stage', 'handover', 'send', 'release')
        if what not in (*lead_only, 'numbers', 'note', 'secure', 'draft', 'unmatch'):
            raise Stop('Not found', 404)
        if what in lead_only and me['level'] != 'lead':
            raise Stop('Only the Officer or Member in Charge can do this', 403)
        animals = locked_animals(c, case_id) if what in ('secure', 'handover', 'stage', 'unmatch', 'release') else {}
        k = the_case(c, me, case_id, lock=True)
        if k['station_id'] != me['unit_id']:
            raise Stop('This case belongs to another station. Ask that station instead.', 403)
        if k['stage'] == 'closed' and what not in ('draft', 'send', 'review'):
            raise Stop('This case is closed', 409)
        now = utcnow()

        def put(**f):
            c.execute(f"UPDATE zrp_cases SET {', '.join(f'{x}=%s' for x in f)} WHERE id=%s", (*f.values(), case_id))

        if what == 'assign':
            uid = whole(d.get('user_id'), 'Officer', 1, 10**9)
            if uid not in users_at(c, me['unit_id']):
                raise Stop('That officer is not posted to your station')
            c.execute("SELECT full_name FROM users WHERE id=%s", (uid,))
            name = c.fetchone()['full_name']
            put(assigned_to=uid)
            note(c, me, case_id, 'Given to an officer', name)
            tell(c, me, {uid}, 'A case was given to you', f"{'RRB ' + k['rrb_no'] if k['rrb_no'] else 'A new report'}: {int(k['head'])} animals, {k['place'] or k['station']}.")
        elif what == 'review':
            put(reviewed_at=now, reviewer=me['label'])
            note(c, me, case_id, 'Reviewed', text(d.get('note'), size=500))
        elif what == 'note':
            put(acted_at=now)
            note(c, me, case_id, 'Action recorded', text(d.get('note'), 'What was done', 500))
        elif what == 'numbers':
            rrb, cr = text(d.get('rrb_no'), size=40), text(d.get('cr_no'), size=40)
            if rrb:
                c.execute("SELECT 1 FROM zrp_cases WHERE station_id=%s AND rrb_no=%s AND id<>%s", (me['unit_id'], rrb, case_id))
                if c.fetchone():
                    raise Stop('Your station already has a case with this RRB number', 409)
            put(rrb_no=rrb, cr_no=cr)
            c.execute("UPDATE theft_reports SET police_case_no=%s WHERE id IN (SELECT theft_report_id FROM zrp_case_animals WHERE case_id=%s)", (cr, case_id))
            note(c, me, case_id, 'Numbers entered from the books', f"RRB {rrb or 'none'} (was {k['rrb_no'] or 'none'}), CR {cr or 'none'} (was {k['cr_no'] or 'none'})")
        elif what == 'stage':
            stage = d.get('stage')
            if stage == 'court':
                if not k['cr_no']:
                    raise Stop('Enter the CR number first')
                ref = text(d.get('note'), 'Court reference', 60)
                put(stage='court', court_at=now, court_ref=ref, acted_at=k['acted_at'] or now)
                note(c, me, case_id, 'Sent to court', ref)
            elif stage == 'closed':
                if any(a['secured'] > a['returned'] and not a['withdrawn'] for a in animals.values()):
                    raise Stop('Animals are still held for this case. Record their handover first.', 409)
                why = text(d.get('note'), 'Outcome', 300)
                put(stage='closed', closed_at=now, outcome=why, acted_at=k['acted_at'] or now)
                note(c, me, case_id, 'Case closed', why)
            else:
                raise Stop('Choose court or closed')
        elif what == 'unmatch':      # the tag on the report belongs to a different animal in PFUMA
            a = animals.get(d.get('row_id'))
            if not a or not a['animal_id']:
                raise Stop('That animal is not matched to PFUMA')
            if a['theft_report_id'] or a['secured']:
                raise Stop('This match comes from the farmer\'s own report or from custody, so it stays', 409)
            c.execute("UPDATE zrp_case_animals SET animal_id=NULL, name=NULL, unmatched_animal_id=%s WHERE id=%s", (a['animal_id'], a['id']))
            note(c, me, case_id, 'Match to a PFUMA animal removed', f"{a['name'] or ''} {a['tag'] or ''}: {text(d.get('note'), 'Reason', 300)}".strip())
        elif what == 'release':      # the farmer withdrew or found it: the station agrees and lets go
            a = animals.get(d.get('row_id'))
            if not a or not a['farmer_says'] or a['withdrawn'] or a['farmer_has']:
                raise Stop('The farmer has not said this animal is back or reported by mistake')
            if a['secured'] > a['returned']:
                raise Stop('Police hold this animal. Record its handover instead.', 409)
            why = text(d.get('note'), 'How you confirmed it', 300)
            c.execute(f"UPDATE zrp_case_animals SET {'farmer_has' if a['farmer_says'] == 'recovered' else 'withdrawn'}=TRUE WHERE id=%s", (a['id'],))
            put(acted_at=k['acted_at'] or now)
            note(c, me, case_id, 'Station released the animal', f"{a['name'] or a['tag'] or a['species']}: {why}")
        elif what == 'secure':
            secure_rows(c, me, k, picked(d, animals, lambda a: a['head'] - a['secured'], 'secured'), text(d.get('place'), 'Where they were found', 160))
        elif what == 'handover':
            rows = picked(d, animals, lambda a: a['secured'] - a['returned'], 'handed back')
            to, ref = text(d.get('received_by'), 'Who received the animals', 120), text(d.get('reference'), 'Reference', 60)
            for a, n in rows:
                c.execute("UPDATE zrp_case_animals SET returned=returned+%s, returned_at=%s WHERE id=%s", (n, now, a['id']))
                if a['theft_report_id'] and a['returned'] + n == a['head']:
                    c.execute("SELECT * FROM theft_reports WHERE id=%s FOR UPDATE", (a['theft_report_id'],))
                    r = c.fetchone()
                    if r and r['status'] == 'open':
                        theft.close_report(c, r, 'recovered', g.current_user, f"Handed over at {me['station']}", create_notification)
            put(acted_at=k['acted_at'] or now)
            total = sum(n for _, n in rows)
            note(c, me, case_id, f"{total} animal{'s' if total != 1 else ''} handed back", f"Received by {to}. Released by {me['full_name']}. Reference {ref}")
        elif what == 'draft':
            c.execute("INSERT INTO zrp_updates (case_id, message, drafter, drafted_at) VALUES (%s,%s,%s,%s)", (case_id, text(d.get('message'), 'Message', 300), me['label'], now))
            tell(c, me, users_at(c, me['unit_id'], True), 'A message to a farmer needs your approval', f"{'RRB ' + k['rrb_no'] if k['rrb_no'] else 'A case'} at {me['station']}.")
        elif what == 'send':
            c.execute("SELECT * FROM zrp_updates WHERE id=%s AND case_id=%s FOR UPDATE", (d.get('update_id'), case_id))
            u = c.fetchone()
            if not u or u['sent_at']:
                raise Stop('That message was already sent', 409)
            how, nid = d.get('how'), None
            if how == 'app':
                if not k['farmer_id']:
                    raise Stop('This farmer has no PFUMA account. Tell them by phone or in person.')
                create_notification(c, k['farmer_id'], 'stock_theft', f"Message from {me['station']}"[:150], u['message'], related_user_id=me['user_id'])
                nid = c.lastrowid
            elif how not in ('phone', 'in person'):
                raise Stop('Choose how the farmer was told')
            c.execute("UPDATE zrp_updates SET approver=%s, sent_at=%s, how=%s, notification_id=%s WHERE id=%s", (me['label'], now, how, nid, u['id']))
            put(told_at=now)
            note(c, me, case_id, 'Farmer told', {'app': 'Message sent in PFUMA', 'phone': 'By phone', 'in person': 'In person'}[how])
        return {'ok': True}

    # ── checking papers and tags ──
    def find_tag(c, me, code):
        """PFUMA animals that carry, or used to carry, this tag."""
        own, args = own_farmers(me)
        c.execute(f"""SELECT a.id, a.name, a.tag_id, a.brand_id, a.species, u.district, e.ended_on, e.active_code IS NOT NULL OR a.tag_id=%s AS current
                        FROM animals a JOIN users u ON u.id=a.owner_id LEFT JOIN animal_eids e ON e.animal_id=a.id AND e.code=%s
                       WHERE {own} AND (a.tag_id=%s OR e.id IS NOT NULL) ORDER BY a.id LIMIT 5""", (code, code, *args, code))
        return c.fetchall()

    def look_up(c, me, clearance_no, permit_no, paper, counted, codes):
        lines, tags, issuing, on_paper, covered = [], [], None, set(), False
        own, args = own_farmers(me)

        def line(label, state, detail, who=None):
            lines.append({'label': label, 'state': state, 'detail': detail, 'who': who})      # who: names, kept from oversight posts

        record, rows, permit = {}, [], None
        if clearance_no:
            c.execute(f"""SELECT sc.animal_id, sc.status, sc.seller_id, sc.station_id, sc.resolved_at, sc.buyer_destination, sc.movement_permit_number, a.owner_id,
                                 u.full_name AS seller, u.district
                            FROM sale_clearances sc JOIN users u ON u.id=sc.seller_id JOIN animals a ON a.id=sc.animal_id
                           WHERE sc.clearance_register_no=%s AND {own}""", (clearance_no, *args))
            rows = c.fetchall()
            if not rows:
                line('Police clearance', 'unknown', f'{clearance_no} is not in PFUMA. It may still be a real paper. Ask the station that issued it.')
            elif len({r['seller_id'] for r in rows}) > 1:
                line('Police clearance', 'unknown', f'More than one seller has a clearance numbered {clearance_no}. Ask the station that issued it.')
                rows = []
            else:
                good, r = [x for x in rows if x['status'] == 'cleared'], rows[0]
                n = record['clearance'] = len(good)
                goes = sorted({(x['buyer_destination'] or '').strip() for x in good} - {''})
                issuing = next((x['station_id'] for x in rows if x['station_id']), None)
                on_paper, covered = {x['animal_id'] for x in good}, True
                who = f"{r['seller']}, {r['district']}{'. Going to ' + ', '.join(goes) if goes else ''}"
                if not good:
                    line('Police clearance', 'bad', f"The record says {r['status']}, not cleared", who)
                else:
                    line('Police clearance', 'ok' if n == counted else 'bad', f"The record covers {n}. {counted} counted. Cleared {(good[0]['resolved_at'] or utcnow()).strftime('%d %b %Y')}", who)
        else:
            line('Police clearance', 'unknown', 'No number was shown')
        lots = [x for x in rows if x['status'] == 'cleared'] or rows      # every animal on the clearance has its own entry
        refs = [(x['movement_permit_number'] or '').strip().upper() for x in lots]
        named = set(refs) - {''}
        if permit_no:
            c.execute(f"""SELECT m.*, u.full_name AS owner FROM movement_permits m JOIN users u ON u.id=m.owner_id WHERE m.permit_number=%s AND {own}""", (permit_no, *args))
            found = c.fetchall()
            if len(found) != 1:
                line('Vet movement permit', 'unknown', f'{permit_no} is not in PFUMA. It may still be a real paper. Ask the DVS office.' if not found else f'More than one permit is numbered {permit_no}. Ask the DVS office.')
            else:
                p = permit = found[0]
                n = record['permit'] = sum(int(p[h] or 0) for h in HEADS)
                over = p['expires_at'] and p['expires_at'] < datetime.datetime.now()
                until = f"valid until {p['expires_at'].strftime('%d %b %Y')}" if p['expires_at'] else 'no end date'
                if p['status'] != 'issued':
                    line('Vet movement permit', 'bad', f"The record says {p['status']}", p['owner'])
                else:
                    line('Vet movement permit', 'bad' if over or n != counted else 'ok',
                         f"The record covers {n}. {counted} counted. " + (f"It ran out on {p['expires_at'].strftime('%d %b %Y')}" if over else until[0].upper() + until[1:]), f"{p['owner']}. {p['from_district']} to {p['to_district']}")
        else:
            line('Vet movement permit', 'unknown', 'No number was shown' + (f". The clearance names permit {', '.join(sorted(named))}" if named else ''))
        # Two good papers can still belong to two different loads.
        if rows and permit:
            wrong, ask, names = [], [], None
            other, blank = sum(1 for x in refs if x and x != permit_no), refs.count('')
            if other:
                wrong.append(f"{other} of {len(lots)} animals on the clearance {'has' if other == 1 else 'have'} another permit, {', '.join(sorted(named - {permit_no}))}")
            if blank:
                ask.append(f"the clearance has no permit number for {blank} of {len(lots)} animals")
            if permit['owner_id'] != rows[0]['seller_id'] and {permit['owner_id']} != {r['owner_id'] for r in rows}:
                wrong.append('they are for different people'); names = f"Clearance: {rows[0]['seller']}. Permit: {permit['owner']}"
            elif on_paper and permit['animal_id'] not in on_paper:
                ask.append('the permit was asked for with an animal that is not on the clearance')
            find = district_finder()
            to, goals = find(permit['to_district']), [((x['buyer_destination'] or '').strip(), find(x['buyer_destination'])) for x in lots]
            blank = sum(1 for g, _ in goals if not g)
            other = sorted({g for g, d in goals if d and to and d != to})
            vague = sorted({g for g, d in goals if g and not d})
            if other:
                ask.append('the clearance and the permit name different destinations')
                names = '. '.join(x for x in (names, f"Clearance: {', '.join(other)}. Permit: {permit['to_district']}") if x)
            if blank:
                ask.append(f"no destination is written for {blank} of {len(lots)} animals on the clearance")
            if vague:
                ask.append("the clearance's destination doesn't name one district")
                names = '. '.join(x for x in (names, f"Clearance: {', '.join(vague)}") if x)
            if not to:
                ask.append("the permit's destination doesn't name one district")
                names = '. '.join(x for x in (names, f"Permit: {permit['to_district']}") if x)
            start, home = find(permit['from_district']), find(rows[0]['district'])
            if not (start and home) or (start != home and start[0] == home[0] and 1 in (len(start), len(home))):      # 'Mutare' against 'Mutare Urban'
                ask.append("the starting district couldn't be compared with the seller's farm")
                names = '. '.join(x for x in (names, f"Permit from {permit['from_district'] or 'nowhere written'}. Farm in {rows[0]['district'] or 'no district written'}") if x)
            elif start != home:
                ask.append("the permit starts in a different district from the seller's farm")
                names = '. '.join(x for x in (names, f"Permit from {permit['from_district']}. Farm in {rows[0]['district']}") if x)
            if wrong or ask:
                line('Do the papers belong together', 'bad' if wrong else 'review', ('; '.join(wrong + ask)).capitalize(), names)
            else:
                line('Do the papers belong together', 'ok', 'Same person, same start and same destination')
        if paper is not None:
            differs = [f'{w} {n}' for w, n in record.items() if n != paper]
            line('Number written on the paper', 'bad' if differs or paper != counted else 'ok',
                 f"The paper says {paper}. " + (f"Our record: {', '.join(differs)}." if differs else 'It matches our record.' if record else 'Nothing to compare it with.'))
        seen, known, again, unsure = {}, set(), 0, set()
        for code in codes:
            hits = find_tag(c, me, code)
            t = {'code': code, 'state': 'unknown', 'animal_id': None, 'detail': 'Not in PFUMA', 'row_id': None, 'report_id': None, 'name': None}
            same = f"(a.tag=%s{f' OR a.animal_id IN ({marks(hits)})' if hits else ''})"
            c.execute(f"""SELECT a.id, a.theft_report_id, a.secured, a.secured_at, a.unmatched_animal_id, k.rrb_no, k.kind, k.received_at, s.name AS station, h.name AS held_at FROM zrp_case_animals a
                            JOIN zrp_cases k ON k.id=a.case_id JOIN zrp_units s ON s.id=k.station_id LEFT JOIN zrp_units h ON h.id=a.secured_station_id
                           WHERE {LIVE} AND (k.kind<>'found' OR a.secured>a.returned) AND s.is_demo=%s AND {same} ORDER BY a.unmatched_animal_id IS NOT NULL, a.secured>a.returned, a.id LIMIT 1""", (me['is_demo'], code, *[h['id'] for h in hits]))
            x, report = c.fetchone(), None
            settled = not (x and x['unmatched_animal_id'] and x['unmatched_animal_id'] in {h['id'] for h in hits})
            if hits and not (x and settled):      # reported by the farmer, and no open case has it
                c.execute(f"""SELECT r.id, r.reported_utc FROM theft_reports r WHERE r.status='open' AND r.animal_id IN ({marks(hits)}) ORDER BY r.id LIMIT 1""", [h['id'] for h in hits])
                report = c.fetchone()
            if hits:
                h = hits[0]
                paper_says = ('On the clearance' if h['id'] in on_paper else 'Not on the clearance shown') if covered else 'No clearance to compare with'
                t.update(name=h['name'], state='extra' if covered and h['id'] not in on_paper else 'ok', animal_id=h['id'],
                         detail=f"{h['species']}, brand {h['brand_id'] or 'not recorded'}. {paper_says}")
                if len(hits) > 1:
                    t.update(state='unknown', name=None, animal_id=None, detail=f'{len(hits)} animals in PFUMA use this tag. Check the brand.')
                elif h['id'] in seen:      # the answer must not depend on which tag was read first
                    t.update(state='again' if h['current'] else 'retired', detail=f"The same animal as {seen[h['id']]}. Counted once." + ('' if h['current'] else ' This tag was replaced and should not be in use.'))
                    if h['current'] and h['id'] not in unsure:
                        known.add(h['id'])
                    again += 1
                    if settled:
                        tags.append(t)
                        continue
                elif not h['current']:
                    t['detail'] += '. This tag was replaced and should not be in use'
                    if t['state'] == 'ok':
                        t['state'] = 'retired'
                else:
                    known.add(h['id'])
                    c.execute("SELECT code, ended_on FROM animal_eids WHERE animal_id=%s AND active_code IS NULL ORDER BY id DESC LIMIT 1", (h['id'],))
                    e = c.fetchone()
                    if e:
                        t['detail'] += f". New tag fitted {e['ended_on'].strftime('%d %b %Y') if e['ended_on'] else ''}, the old one was {e['code']}"
                if len(hits) == 1:
                    seen[h['id']] = code
            more = t['detail'] if hits else ''
            if not settled and not report:      # the station said this tag is on a different animal: nobody may be held on it
                unsure |= {h['id'] for h in hits}; known -= unsure
                t.update(state='unsure', detail=f"This tag is on {'RRB ' + x['rrb_no'] if x['rrb_no'] else 'a case'} at {x['station']}, but that station found the PFUMA animal with this tag is a different one. "
                                                f"Ask {x['station']} before you act. {more}".strip())
            elif x and settled and x['secured']:
                t.update(state='held', row_id=x['id'], detail=f"Already secured at {x['held_at']} on {(x['secured_at'] + ZW).strftime('%d %b')}{', RRB ' + x['rrb_no'] if x['rrb_no'] else ''}. It should be in police hands. {more}".strip())
            elif x or report:
                x = x if settled else None
                at = (x or {}).get('received_at') or (report or {}).get('reported_utc')
                t.update(state='wanted', row_id=(x or {}).get('id'), report_id=(x or {}).get('theft_report_id') or (report or {}).get('id'),
                         detail=f"Reported missing or stolen{' on ' + (at + ZW).strftime('%d %b') if at else ''}{' at ' + x['station'] if x else ''}. {more}".strip())
            tags.append(t)
        beasts = len(tags) - again
        if beasts > counted:
            line('Tags against the count', 'review', f'{beasts} animals have a tag here, but {counted} were counted. Count again.')
        states = {x['state'] for x in lines} | {t['state'] for t in tags}
        result = ('differs' if {'bad', 'extra', 'wanted', 'held'} & states else 'not_found' if 'unknown' in states
                  else 'partial' if {'review', 'retired', 'unsure'} & states or len(known) < counted else 'agrees')
        return result, {'v': 2, 'lines': lines, 'tags': tags, 'cover': {'counted': counted, 'known': len(known), 'unchecked': max(0, counted - beasts)}}, issuing

    def check_view(r, me):
        r = dict(r); r['data'] = json.loads(r['data'])
        if me['level'] in HIGH:
            r['follow_note'] = r['place'] = None
            old = r['data'].get('v') != 2      # saved before names had their own field: show the answer, not the sentence
            for x in r['data']['lines']:
                x['who'] = None
                if old:
                    x['detail'] = 'The station has the details'
            for t in r['data']['tags'] if old else []:
                t['detail'] = 'The station has the details'
        if r['checked_by'] != g.current_user['id']:   # the phone finds its own check by this key
            r.pop('client_key', None)
        return r

    CHECK = "SELECT x.*, s.name AS station, i.name AS issuing FROM zrp_checks x JOIN zrp_units s ON s.id=x.station_id LEFT JOIN zrp_units i ON i.id=x.issuing_station_id"

    @route('/zrp/checks', ('POST',))
    def new_check(c, me):
        d = body(); k = key(d.get('client_key'))
        c.execute(f"{CHECK} WHERE x.client_key=%s", (k,))
        old = c.fetchone()
        if old:
            if old['checked_by'] != me['user_id']:
                raise Stop('That record key is already used', 409)
            return check_view(old, me)
        saved = phone_time(d.get('saved_at'))
        unit = whole(d['unit_id'], 'Station', 1, 10**9) if d.get('unit_id') else me['unit_id']
        label, station = me['label'], me['station']
        if unit != me['unit_id']:      # saved without signal, then the officer moved: it belongs to the post they held
            on = (saved + ZW).date()
            c.execute("""SELECT p.post, u.name FROM zrp_postings p JOIN zrp_units u ON u.id=p.unit_id WHERE p.user_id=%s AND p.unit_id=%s AND u.kind='station' AND p.starts_on<=%s
                            AND (p.ends_on IS NULL OR p.ends_on>=%s) AND (p.revoked_at IS NULL OR p.revoked_at>=%s) ORDER BY p.id DESC LIMIT 1""", (me['user_id'], unit, on, on, saved))
            was = c.fetchone()
            if not was:
                raise Stop('You were not posted to that station when this check was saved', 409)
            station = unit_label('station', was['name']); label = f"{me['full_name']}, {was['post']}, {station}"[:160]
        elif me['level'] not in ('team', 'lead'):
            raise Stop('Your post does not cover this action', 403)
        cl, pm = (text(d.get('clearance_no'), size=60) or '').upper() or None, (text(d.get('permit_no'), size=20) or '').upper() or None
        codes = list(dict.fromkeys(x for x in (norm_tag(str(t))[:64] for t in d.get('tags') or []) if x))
        if len(codes) > 200:
            raise Stop('Check no more than 200 tags at a time')
        if not (cl or pm or codes):
            raise Stop('Enter a clearance number, a permit number or at least one tag')
        paper = whole(d['paper_count'], 'Number on the paper', 0, 5000) if str(d.get('paper_count') or '').strip() else None
        counted = whole(d.get('counted'), 'Animals you count', 1, 5000)
        result, data, issuing = look_up(c, me, cl, pm, paper, counted, codes)
        c.execute("""INSERT INTO zrp_checks (client_key, station_id, issuing_station_id, place, clearance_no, permit_no, paper_count, counted, result, data,
                       checked_by, checker, saved_at, received_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, unit, issuing, text(d.get('place'), size=160), cl, pm, paper, counted, result, json.dumps(clean(data)), me['user_id'], label, saved, utcnow()))
        cid = c.lastrowid
        if result == 'differs' and issuing and issuing != unit:
            tell(c, me, users_at(c, issuing, True), 'A clearance does not match your register', f"{cl} was shown to {station} for {counted} animals.")
        c.execute(f"{CHECK} WHERE x.id=%s", (cid,))
        return check_view(c.fetchone(), me), 201

    @route('/zrp/checks')
    def list_checks(c, me):
        if request.args.get('key'):      # the phone asks what became of a check it saved
            c.execute(f"{CHECK} WHERE x.client_key=%s AND x.checked_by=%s", (request.args['key'], me['user_id']))
            return {'checks': [check_view(r, me) for r in c.fetchall()]}
        ids = ids_of(stations(c, me, request.args.get('unit', type=int))); m = marks(ids)
        sql = f"{CHECK} WHERE (x.station_id IN ({m}) OR x.issuing_station_id IN ({m}))"
        if request.args.get('show') == 'differs':
            sql += " AND x.result='differs'"
        c.execute(sql + " ORDER BY x.saved_at DESC, x.id DESC LIMIT 150", (*ids, *ids))
        return {'checks': [check_view(r, me) for r in c.fetchall()]}

    def the_check(c, me, check_id, lock=False):
        ids = ids_of(stations(c, me)); m = marks(ids)
        if lock:
            c.execute("SELECT id FROM zrp_checks WHERE id=%s FOR UPDATE", (check_id,)); c.fetchone()
        c.execute(f"{CHECK} WHERE x.id=%s AND (x.station_id IN ({m}) OR x.issuing_station_id IN ({m}) OR x.checked_by=%s){' LOCK IN SHARE MODE' if lock else ''}", (check_id, *ids, *ids, me['user_id']))
        r = c.fetchone()
        if not r:
            raise Stop('That check is not in your area', 404)
        return r

    @route('/zrp/checks/<int:check_id>')
    def one_check(c, me, check_id):
        r = check_view(the_check(c, me, check_id), me)
        r['before'] = []
        if r['clearance_no']:
            c.execute("""SELECT x.id, x.saved_at, x.place, x.counted, s.name AS station FROM zrp_checks x JOIN zrp_units s ON s.id=x.station_id
                          WHERE x.clearance_no=%s AND x.id<>%s AND x.saved_at<=%s AND s.is_demo=%s ORDER BY x.saved_at DESC LIMIT 10""", (r['clearance_no'], check_id, r['saved_at'], me['is_demo']))
            r['before'] = [x | ({'place': None} if me['level'] in HIGH else {}) for x in c.fetchall()]
        rows = [t['row_id'] for t in r['data']['tags'] if t['row_id']]
        reports = [t['report_id'] for t in r['data']['tags'] if t['report_id']]
        r['held'] = {}
        if rows or reports:
            c.execute(f"""SELECT a.id, a.theft_report_id, a.case_id, a.secured, a.returned FROM zrp_case_animals a WHERE a.id IN ({marks(rows or [0])}) OR a.theft_report_id IN ({marks(reports or [0])})""", (*(rows or [0]), *(reports or [0])))
            got = c.fetchall()
            for t in r['data']['tags']:
                a = next((x for x in got if x['id'] == t['row_id'] or (t['report_id'] and x['theft_report_id'] == t['report_id'])), None)
                if a and a['secured']:
                    r['held'][t['code']] = {'case_id': a['case_id'], 'now': 'Handed back' if a['returned'] >= a['secured'] else 'Secured'}
        return r

    @route('/zrp/checks/<int:check_id>/secure', ('POST',), ('team', 'lead'))
    def secure_check(c, me, check_id):
        r = check_view(the_check(c, me, check_id, lock=True), me)
        if r['station_id'] != me['unit_id']:
            raise Stop('Only the station that made this check can record it', 403)
        d = body(); want = set(d.get('codes') or [])
        place = r['place'] or text(d.get('place'), 'Where you found them', 160)
        tags = [t for t in r['data']['tags'] if t['state'] == 'wanted' and t['code'] in want]
        if not tags:
            raise Stop('Choose at least one animal that was reported')
        # An animal nobody has a case for yet: this station opens one with the farmer's report.
        loose = {}
        for t in tags:
            if t['report_id']:
                c.execute("SELECT status, farmer_id, reported_utc FROM theft_reports WHERE id=%s FOR UPDATE", (t['report_id'],))
                rep = c.fetchone()
                if t['row_id']:      # already on a case when it was checked
                    continue
                c.execute("SELECT id FROM zrp_case_animals WHERE theft_report_id=%s LOCK IN SHARE MODE", (t['report_id'],))
                a = c.fetchone()
                if a:
                    t['row_id'] = a['id']
                elif not rep or rep['status'] != 'open':
                    raise Stop(f"The report on {t['code']} was closed. Check it again.", 409)
                else:
                    loose.setdefault((rep['farmer_id'], incident_day(rep['reported_utc'])), []).append(t)      # one day's reports are one incident
        for (farmer_id, on), group in loose.items():
            c.execute("""SELECT u.full_name, u.phone, r.last_seen_place, r.reported_utc FROM theft_reports r JOIN users u ON u.id=r.farmer_id WHERE r.id=%s""", (group[0]['report_id'],))
            f = c.fetchone()
            c.execute("""INSERT INTO zrp_cases (client_key, station_id, kind, farmer_id, reporter, reporter_phone, place, received_at, received_by, receiver)
                         VALUES (%s,%s,'theft',%s,%s,%s,%s,%s,%s,%s)""", (f"check-{check_id}-{farmer_id}-{on}", me['unit_id'], farmer_id, f['full_name'], f['phone'], f['last_seen_place'], f['reported_utc'] or utcnow(), me['user_id'], me['label']))
            cid = c.lastrowid
            note(c, me, cid, 'Case opened from a check', "The farmer's PFUMA report had no station yet")
            for t in group:
                c.execute("""INSERT INTO zrp_case_animals (case_id, theft_report_id, animal_id, species, name, tag)
                             SELECT %s, r.id, a.id, a.species, a.name, a.tag_id FROM theft_reports r JOIN animals a ON a.id=r.animal_id WHERE r.id=%s""", (cid, t['report_id']))
                t['row_id'] = c.lastrowid
        rows = [t['row_id'] for t in tags]
        if len(set(rows)) != len(rows):
            raise Stop('Two of these tags are the same animal. Choose one.')
        c.execute(f"SELECT * FROM zrp_case_animals WHERE id IN ({marks(rows)}) ORDER BY id FOR UPDATE", rows)
        by_case, at_check = {}, {t['row_id']: t.get('animal_id') for t in tags}
        for a in c.fetchall():
            was = at_check[a['id']]
            if was and (a['unmatched_animal_id'] == was or a['animal_id'] not in (None, was)):
                raise Stop(f"The station has since found that the PFUMA animal with tag {a['tag']} is a different one. Ask that station, then check it again.", 409)
            if a['withdrawn'] or a['farmer_has'] or a['secured'] >= a['head']:
                raise Stop(f"{a['name'] or a['tag']} was already recorded. Reload the page.", 409)
            by_case.setdefault(a['case_id'], []).append((a, 1))
        done = 0
        for cid, group in sorted(by_case.items()):
            c.execute("SELECT * FROM zrp_cases WHERE id=%s FOR UPDATE", (cid,))
            k = c.fetchone()
            if k['stage'] == 'closed':
                raise Stop('That case was closed. Ask its station.', 409)
            done += secure_rows(c, me, k, group, place)
        return {'secured': done}

    @route('/zrp/checks/<int:check_id>/follow', ('POST',), ('lead',))
    def follow_check(c, me, check_id):
        r = the_check(c, me, check_id, lock=True)
        if r['followed_at']:
            raise Stop('This was already followed up', 409)
        if me['unit_id'] != (r['issuing_station_id'] or r['station_id']):
            raise Stop('The station that issued the clearance follows this up', 403)
        c.execute("UPDATE zrp_checks SET followed_at=%s, follower=%s, follow_note=%s WHERE id=%s", (utcnow(), me['label'], text(body().get('note'), 'What you found', 400), check_id))
        return {'ok': True}

    # ── month end ──
    def month_lists(c, station_id, month):
        """The two lists as they stood when the month ended."""
        a, b = month_span(month)
        end = datetime.datetime.combine(b, datetime.time()) - ZW
        c.execute("""SELECT k.id, k.rrb_no, k.cr_no, k.court_ref, k.received_at, k.court_at,
                            (SELECT COALESCE(SUM(head),0) FROM zrp_case_animals z WHERE z.case_id=k.id AND NOT withdrawn) AS head,
                            (SELECT GROUP_CONCAT(DISTINCT species ORDER BY species SEPARATOR ', ') FROM zrp_case_animals z WHERE z.case_id=k.id) AS species
                       FROM zrp_cases k WHERE k.station_id=%s AND k.kind<>'found' AND k.received_at<%s AND (k.closed_at IS NULL OR k.closed_at>=%s) ORDER BY k.received_at""", (station_id, end, end))
        rows = clean([dict(r, head=int(r['head'])) for r in c.fetchall()])
        cut = end.isoformat()
        new = received(c, station_id, month)
        court = [r for r in rows if r['court_at'] and r['court_at'] < cut]
        c.execute(f"SELECT species, SUM(head) n FROM zrp_case_animals WHERE NOT withdrawn AND case_id IN ({marks(new or [0])}) GROUP BY species", new or [0])
        return {'investigating': [r for r in rows if r not in court], 'court': court, 'new': len(new), 'new_ids': new, 'reported': {r['species']: int(r['n']) for r in c.fetchall()}}

    def received(c, station_id, month):
        c.execute("SELECT id FROM zrp_cases WHERE station_id=%s AND kind<>'found' AND received_at>=%s AND received_at<%s ORDER BY id", (station_id, *span([month])))
        return [r['id'] for r in c.fetchall()]

    def span(months):
        return tuple(datetime.datetime.combine(x, datetime.time()) - ZW for x in (month_span(min(months))[0], month_span(max(months))[1]))

    def period(c, ids, n):
        """The last n finished months, the same months a year earlier, and the stations that signed
        all of them. Complaints and animals reported are the signed numbers, so they never drift.
        Lists signed before PFUMA kept their case numbers and animals still count, under 'old':
        we say those details are not known instead of guessing them."""
        last = months_back(month_of(today()), 1)
        now = [months_back(last, i) for i in range(n)]
        before = [months_back(m, 12) for m in now]
        c.execute(f"SELECT station_id, month, data FROM zrp_month_ends WHERE station_id IN ({marks(ids)}) AND month IN ({marks(now + before)})", (*ids, *now, *before))
        done = {}
        for r in c.fetchall():
            done.setdefault(r['station_id'], {})[r['month']] = json.loads(r['data'])
        full = [s for s in done if len(done[s]) == 2 * n]
        old = {s for s in full if any('new_ids' not in done[s][m] or 'reported' not in done[s][m] for m in now)}
        beasts = {s: {} for s in full if s not in old}
        for s, kinds in beasts.items():
            for m in now:
                for kind, n_ in done[s][m]['reported'].items():
                    kinds[kind] = kinds.get(kind, 0) + n_
        listed = lambda ms: {i for s in full for m in ms for i in done[s][m].get('new_ids', [])}
        return {'now': now, 'before': before, 'full': full, 'old': old, 'beasts': beasts, 'cases_before': listed(before),
                'unlisted': lambda ms: any('new_ids' not in done[s][m] for s in full for m in ms), 'missing': {s: [m for m in now + before if m not in done.get(s, {})] for s in ids},
                'count': {s: {k: sum(done[s][m]['new'] for m in ms) for k, ms in (('now', now), ('before', before))} for s in full},
                'cases': listed(now)}

    def added(c, me, station_id, month, signed):
        """Complaints dated in a signed month that reached the station's list after it was signed."""
        listed = json.loads(signed['data']).get('new_ids') if signed else None
        more = set(received(c, station_id, month)) - set(listed) if listed is not None else set()
        if not more:
            return []
        c.execute(f"{CASE} WHERE k.id IN ({marks(more)}) ORDER BY k.received_at", list(more))
        return [slim(me, k) for k in c.fetchall()]

    @route('/zrp/month-end')
    def month_end(c, me):
        last = months_back(month_of(today()), 1)
        month = request.args.get('month') or last
        _, after = month_span(month)
        if month > last:
            raise Stop('That month is not finished')
        rows = stations(c, me, request.args.get('unit', type=int)); ids = ids_of(rows)
        c.execute(f"SELECT station_id, signer, signed_at, data FROM zrp_month_ends WHERE month=%s AND station_id IN ({marks(ids)})", (month, *ids))
        done = {r['station_id']: r for r in c.fetchall()}
        late = today() >= after + datetime.timedelta(days=SIGN_DAYS)
        out = {'month': month, 'last': last, 'months': [months_back(last, n) for n in range(12)], 'late': late}
        if len(rows) == 1:
            s = done.get(rows[0]['id'])
            return out | {'station': unit_label('station', rows[0]['name']), 'signer': s and s['signer'], 'signed_at': s and s['signed_at'],
                          'lists': json.loads(s['data']) if s else month_lists(c, rows[0]['id'], month), 'added': added(c, me, rows[0]['id'], month, s), 'unlisted': bool(s) and 'new_ids' not in json.loads(s['data']), 'can_sign': me['level'] == 'lead' and not s}
        for r in rows:
            s = done.get(r['id']); x = json.loads(s['data']) if s else None
            r.update(signed=bool(s), signer=s and s['signer'], signed_at=s and s['signed_at'], investigating=len(x['investigating']) if x else None,
                     court=len(x['court']) if x else None, new=x['new'] if x else None)
        return out | {'stations': rows}

    @route('/zrp/month-end', ('POST',), ('lead',))
    def sign_month(c, me):
        month = body().get('month')
        month_span(month)
        if month >= month_of(today()):
            raise Stop('That month is not finished')
        c.execute("SELECT id FROM zrp_units WHERE id=%s FOR UPDATE", (me['unit_id'],)); c.fetchall()
        c.execute("SELECT 1 FROM zrp_month_ends WHERE station_id=%s AND month=%s LOCK IN SHARE MODE", (me['unit_id'], month))
        if c.fetchone():
            raise Stop('This month is already signed', 409)
        c.execute("INSERT INTO zrp_month_ends (station_id, month, data, signed_by, signer, signed_at) VALUES (%s,%s,%s,%s,%s,%s)",
                  (me['unit_id'], month, json.dumps(month_lists(c, me['unit_id'], month)), me['user_id'], me['label'], utcnow()))
        return {'ok': True}, 201

    # ── comparing places ──
    CHILD = {'national': 'province', 'province': 'district', 'district': 'station', 'team': 'station', 'lead': 'station'}

    def grouped(rows, kind):
        if kind == 'station':
            return [{'id': r['id'], 'name': r['name'], 'stations': [r['id']]} for r in rows]
        out = {}
        for r in rows:
            out.setdefault(r[f'{kind}_id'], {'id': r[f'{kind}_id'], 'name': r[kind], 'stations': []})['stations'].append(r['id'])
        return list(out.values())

    @route('/zrp/compare')
    def compare(c, me):
        """The last finished months against the same months a year earlier. Only stations
        that signed every one of those months are counted, in both years."""
        n = whole(request.args.get('months') or 3, 'Months', 1, 6)
        unit = request.args.get('unit', type=int)
        rows = stations(c, me, unit)
        if not rows:
            raise Stop('That place is not in your area', 404)
        kind, title = CHILD[me['level']], me['station']
        if unit:
            c.execute("SELECT kind, name FROM zrp_units WHERE id=%s", (unit,))
            u = c.fetchone(); kind, title = CHILD.get(u['kind'], 'station'), unit_label(u['kind'], u['name'])
        ids = ids_of(rows); p = period(c, ids, n)
        full, now, before = set(p['full']), p['now'], p['before']
        c.execute(f"""SELECT station_id, COUNT(*) n FROM zrp_cases WHERE station_id IN ({marks(ids)}) AND kind<>'found' AND received_at>=%s AND received_at<%s
                       GROUP BY station_id""", (*ids, *span(now)))
        live = {r['station_id']: r['n'] for r in c.fetchall()}
        # Reported is the signed number. Secured and handed back are live, for those same complaints.
        known, signed = p['beasts'], p['cases'] or [0]
        c.execute(f"""SELECT k.station_id, z.species, SUM(IF(z.withdrawn,0,z.head)) head, SUM(IF(z.withdrawn,0,z.secured)) secured, SUM(IF(z.withdrawn,0,z.returned)) returned
                        FROM zrp_cases k JOIN zrp_case_animals z ON z.case_id=k.id WHERE k.id IN ({marks(signed)}) GROUP BY k.station_id, z.species""", list(signed))
        beasts = [r for r in c.fetchall() if r['station_id'] in known]
        places = []
        for g_ in grouped(rows, kind):
            use = [s for s in g_['stations'] if s in full]
            x = {'id': g_['id'], 'name': g_['name'], 'stations': len(g_['stations']), 'signed': len(use)}
            if kind == 'station' and not use:
                x['missing'] = p['missing'][g_['id']]
            if use:
                x.update(now=sum(p['count'][s]['now'] for s in use), before=sum(p['count'][s]['before'] for s in use),
                         late=sum(live.get(s, 0) - p['count'][s]['now'] for s in use), old=sum(s in p['old'] for s in use))
                if x['old'] < len(use):
                    mine = [r for r in beasts if r['station_id'] in use]
                    x.update({f: int(sum(r[f] for r in mine)) for f in ('secured', 'returned')}, head=sum(sum(known[s].values()) for s in use if s in known))
                    x['corrected'] = int(sum(r['head'] for r in mine)) - x['head']      # withdrawn since signing, below zero
            places.append(x)
        total = {f: sum(x.get(f) or 0 for x in places) for f in ('now', 'before', 'late', 'old', 'corrected', 'head', 'secured', 'returned', 'stations', 'signed')}
        species = {}
        row = lambda name: species.setdefault(name, {'species': name, 'head': 0, 'secured': 0, 'returned': 0})
        for kinds in known.values():
            for name, n_ in kinds.items():
                row(name)['head'] += n_
        for r in beasts:
            for f in ('secured', 'returned'):
                row(r['species'])[f] += int(r[f])
        use = p['full'] or [0]      # road checks come from the same stations as every other figure here
        c.execute(f"""SELECT result, COUNT(*) n FROM zrp_checks WHERE station_id IN ({marks(use)}) AND saved_at>=%s AND saved_at<%s GROUP BY result""", (*use, *span(now)))
        return {'title': title, 'split': kind, 'unit': unit, 'from': now[-1], 'to': now[0], 'before_from': before[-1], 'before_to': before[0], 'months': n, 'places': places, 'total': total,
                'species': sorted(species.values(), key=lambda s: -s['head']), 'checks': {r['result']: r['n'] for r in c.fetchall()}, 'as_at': utcnow(), 'prepared_by': me['label'], 'demo': bool(me['is_demo'])}

    # ── first screen ──
    @route('/zrp/overview')
    def overview(c, me):
        rows = stations(c, me); ids = ids_of(rows); m = marks(ids); now = utcnow()
        quiet = now - datetime.timedelta(days=TELL_DAYS)
        c.execute(f"""SELECT station_id, COUNT(*) open, SUM(acted_at IS NULL) waiting, SUM(COALESCE(told_at,received_at)<%s) untold, SUM(assigned_to IS NULL) unassigned
                        FROM zrp_cases WHERE stage<>'closed' AND station_id IN ({m}) GROUP BY station_id""", (quiet, *ids))
        per = {r['station_id']: r for r in c.fetchall()}
        c.execute(f"""SELECT z.secured_station_id AS s, SUM(z.secured-z.returned) n FROM zrp_case_animals z JOIN zrp_cases k ON k.id=z.case_id
                       WHERE k.stage<>'closed' AND z.secured>z.returned AND NOT z.withdrawn AND z.secured_station_id IN ({m}) GROUP BY z.secured_station_id""", ids)
        held = {r['s']: int(r['n']) for r in c.fetchall()}
        last = months_back(month_of(today()), 1)
        c.execute(f"SELECT station_id FROM zrp_month_ends WHERE month=%s AND station_id IN ({m})", (last, *ids))
        signed = {r['station_id'] for r in c.fetchall()}
        c.execute(f"""SELECT COALESCE(issuing_station_id, station_id) AS s, COUNT(*) n FROM zrp_checks WHERE result='differs' AND followed_at IS NULL
                         AND COALESCE(issuing_station_id, station_id) IN ({m}) GROUP BY s""", ids)
        differs = {r['s']: r['n'] for r in c.fetchall()}
        kids = []
        for p in grouped(rows, CHILD[me['level']]):
            kids.append({'id': p['id'], 'name': p['name'], 'stations': len(p['stations']), 'signed': len(signed & set(p['stations'])),
                         **{f: int(sum(per.get(s, {}).get(f) or 0 for s in p['stations'])) for f in ('open', 'waiting', 'untold')},
                         'held': sum(held.get(s, 0) for s in p['stations']), 'differs': sum(differs.get(s, 0) for s in p['stations'])})
        total = {f: sum(k[f] for k in kids) for f in ('open', 'waiting', 'untold', 'held', 'differs', 'stations', 'signed')}
        first = months_back(month_of(today()), 5)
        c.execute(f"""SELECT DATE_FORMAT(k.received_at + INTERVAL 2 HOUR, '%%Y-%%m') AS month, COUNT(*) AS n FROM zrp_cases k WHERE k.kind<>'found' AND k.station_id IN ({m})
                        AND k.received_at>=%s GROUP BY 1""", (*ids, datetime.datetime.combine(month_span(first)[0], datetime.time()) - ZW))
        by = {r['month']: r['n'] for r in c.fetchall()}
        trend = [{'month': x, 'complaints': by.get(x, 0)} for x in (months_back(month_of(today()), i) for i in range(5, -1, -1))]
        loose = loose_reports(c, me)

        # what needs this officer first
        items, station = [], me['level'] in ('team', 'lead')

        def add(rank, tone, tag, title, detail, tab, target=None, at=None):
            items.append({'rank': rank, 'tone': tone, 'tag': tag, 'title': title, 'detail': detail, 'at': at, 'go': {'tab': tab, 'id': target}})
        name = lambda k: f"RRB {k['rrb_no']}" if k['rrb_no'] else 'Report without an RRB number'
        where, args = in_scope(ids)
        c.execute(f"""{CASE} WHERE {where} AND k.stage<>'closed' AND EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.case_id=k.id AND z.secured>z.returned
                        AND z.secured_station_id<>k.station_id) ORDER BY k.received_at DESC LIMIT 5""", args)
        for k in c.fetchall():
            add(0, 'sick', 'Secured', f"{int(k['secured'])} of {int(k['head'])} animals from {name(k)} secured at {k['elsewhere']}", f"Reported at {k['station']}, {k['district']}. {int(k['returned'])} handed back", 'cases', k['id'])
        if loose:
            n = len(loose)
            add(1, 'sick', 'New from farmers', f"{n} PFUMA theft report{'s have' if n > 1 else ' has'} no station yet", ', '.join(dict.fromkeys(r['district'] or '' for r in loose)), 'cases', None, loose[0]['reported_utc'])
        if station:
            extra, xargs = (" AND k.assigned_to=%s", [me['user_id']]) if me['level'] == 'team' else ("", [])
            c.execute(f"{CASE} WHERE k.station_id=%s AND k.stage<>'closed' AND k.acted_at IS NULL{extra} ORDER BY k.received_at LIMIT 6", (me['unit_id'], *xargs))
            for k in c.fetchall():
                add(2, 'review', 'No action yet', f"{name(k)}: {int(k['head'])} {k['species']}", f"{KINDS[k['kind']]}, {k['place'] or 'place not given'}. Given to {k['assignee'] or 'nobody yet'}", 'cases', k['id'], k['received_at'])
        else:
            for p in sorted(kids, key=lambda p: -p['waiting'])[:3]:
                if p['waiting']:
                    add(2, 'review', 'No action yet', f"{p['name']}: {p['waiting']} of {p['open']} open cases have no action recorded", f"{p['untold']} farmers not told for {TELL_DAYS} days", 'cases', {'unit': p['id'], 'name': p['name'], 'show': 'waiting'})
        if me['level'] == 'lead':
            c.execute(f"""SELECT k.id, k.rrb_no, a.name, a.tag, a.farmer_says FROM zrp_case_animals a JOIN zrp_cases k ON k.id=a.case_id
                           WHERE k.station_id=%s AND a.farmer_says IS NOT NULL AND {LIVE} ORDER BY a.id LIMIT 5""", (me['unit_id'],))
            for r in c.fetchall():
                add(1, 'review', 'Confirm', f"Farmer {'says ' + (r['name'] or r['tag']) + ' is back' if r['farmer_says'] == 'recovered' else 'withdrew the report on ' + (r['name'] or r['tag'])}",
                    f"{name(r)}. The animal can't be sold until you release it", 'cases', r['id'])
            c.execute("""SELECT x.id, k.id AS case_id, k.rrb_no, x.drafted_at FROM zrp_updates x JOIN zrp_cases k ON k.id=x.case_id WHERE x.sent_at IS NULL AND k.station_id=%s ORDER BY x.id LIMIT 5""", (me['unit_id'],))
            for u in c.fetchall():
                add(1, 'review', 'Approve', f"Message to the farmer, {name(u)}", 'Written by your station, not sent yet', 'cases', u['case_id'], u['drafted_at'])
        if total['differs']:
            add(1 if me['level'] == 'lead' else 3, 'review', 'Papers differ', f"{total['differs']} clearance check{'s' if total['differs'] > 1 else ''} to follow up", 'What was shown on the road is different from the record', 'register')
        gone = total['stations'] - total['signed']
        if gone:
            month = month_span(last)[0].strftime('%B')
            add(3, 'review', 'Month end', f"{month} lists not signed" if station else f"{gone} of {total['stations']} {month} lists not signed",
                'Cases being investigated and waiting for trial', 'monthend')
        c.execute("SELECT id, subject, asker, asked_at FROM zrp_queries WHERE to_unit_id=%s AND replied_at IS NULL ORDER BY asked_at LIMIT 5", (me['unit_id'],))
        for q in c.fetchall():
            add(1, 'info', 'Question', q['subject'], f"From {q['asker']}", 'queries', None, q['asked_at'])

        # sale clearances waiting in this area, from the ordinary PFUMA queue
        own, fargs = own_farmers(me)
        sql = f"""SELECT sc.id, a.name AS animal, a.species, u.full_name AS seller, u.district, sc.created_at, sc.leader_clearance IS NOT NULL AS leader
                    FROM sale_clearances sc JOIN animals a ON a.id=sc.animal_id JOIN users u ON u.id=sc.seller_id WHERE sc.status='pending' AND {own}"""
        if me['level'] != 'national':
            sql += " AND u.province=%s"; fargs.append(me['at']['province']['name'])
            if me['level'] != 'province':
                sql += " AND TRIM(u.district)=%s"; fargs.append(me['at']['district']['name'])
        c.execute(sql + " ORDER BY sc.created_at", fargs)
        clear = c.fetchall()
        if me['level'] in HIGH:
            for r in clear:
                r['seller'] = None
        out = {'total': total, 'children': kids, 'split': CHILD[me['level']], 'trend': trend, 'attention': sorted(items, key=lambda x: x['rank']), 'last_month': last,
               'clearances': {'n': len(clear), 'rows': clear[:6]}, 'loose': len(loose)}
        if station:
            c.execute(f"{CASE} WHERE k.station_id=%s AND k.stage<>'closed' ORDER BY k.received_at DESC LIMIT 8", (me['unit_id'],))
            out['cases'] = [slim(me, k) for k in c.fetchall()]
            c.execute(f"{CHECK} WHERE x.station_id=%s ORDER BY x.saved_at DESC LIMIT 5", (me['unit_id'],))
            out['checks'] = [check_view(r, me) for r in c.fetchall()]
        return out

    # ── questions between offices ──
    def can_ask(c, me):
        """Offices under this one. A station may ask any station in its province, and its district."""
        if me['level'] in ('team', 'lead'):
            c.execute(f"{STATIONS} AND p.id=%s AND s.id<>%s ORDER BY d.name, s.name", (me['at']['province']['id'], me['unit_id']))
            d = me['at']['district']
            return [{'id': d['id'], 'name': unit_label('district', d['name'])}] + [{'id': s['id'], 'name': f"{unit_label('station', s['name'])}, {s['district']}"} for s in c.fetchall()]
        rows, out = stations(c, me), {}
        for s in rows:
            for kind in {'national': ('province', 'district'), 'province': ('district',), 'district': ()}[me['level']]:
                out[s[f'{kind}_id']] = unit_label(kind, s[kind])
            if me['level'] != 'national':
                out[s['id']] = f"{unit_label('station', s['name'])}, {s['district']}"
        return [{'id': i, 'name': n} for i, n in out.items()]

    @route('/zrp/queries')
    def queries(c, me):
        c.execute("""SELECT q.*, t.name AS to_name, t.kind AS to_kind FROM zrp_queries q JOIN zrp_units t ON t.id=q.to_unit_id
                      WHERE q.to_unit_id=%s OR q.from_unit_id=%s ORDER BY q.replied_at IS NOT NULL, q.asked_at DESC LIMIT 100""", (me['unit_id'], me['unit_id']))
        rows = c.fetchall()
        for q in rows:
            q['to_unit'] = unit_label(q.pop('to_kind'), q.pop('to_name')); q['to_me'] = q['to_unit_id'] == me['unit_id']
        return {'queries': rows, 'units': can_ask(c, me)}

    @route('/zrp/queries', ('POST',))
    def ask(c, me):
        d = body(); to = whole(d.get('unit_id'), 'Office', 1, 10**9)
        if to not in {u['id'] for u in can_ask(c, me)}:
            raise Stop('You cannot ask that office', 403)
        cid = None
        if d.get('case_id'):
            cid = the_case(c, me, whole(d['case_id'], 'Case', 1, 10**9))['id']
        subject = text(d.get('subject'), 'Subject', 160)
        c.execute("INSERT INTO zrp_queries (from_unit_id, to_unit_id, case_id, asker, subject, message, asked_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                  (me['unit_id'], to, cid, me['label'], subject, text(d.get('message'), 'Question', 600), utcnow()))
        if cid:
            note(c, me, cid, 'Asked another office', subject)
        tell(c, me, users_at(c, to), 'A question for your office', f"{subject}. From {me['label']}")
        return {'ok': True}, 201

    @route('/zrp/queries/<int:query_id>/reply', ('POST',))
    def reply(c, me, query_id):
        c.execute("SELECT * FROM zrp_queries WHERE id=%s FOR UPDATE", (query_id,))
        q = c.fetchone()
        if not q or q['to_unit_id'] != me['unit_id']:
            raise Stop('Not found', 404)
        if q['replied_at']:
            raise Stop('This was already answered', 409)
        answer = text(body().get('reply'), 'Answer', 600)
        c.execute("UPDATE zrp_queries SET reply=%s, replier=%s, replied_at=%s WHERE id=%s", (answer, me['label'], utcnow(), query_id))
        if q['case_id']:
            note(c, me, q['case_id'], 'Another office answered', answer)
        tell(c, me, users_at(c, q['from_unit_id']), 'Your question was answered', q['subject'])
        return {'ok': True}

    # ── who holds which post ──
    @route('/zrp/posts')
    def posts(c, me):
        chain = [u['id'] for u in me['chain']]
        below = {x for s in stations(c, me) for x in ((s['id'],) if me['level'] != 'national' else (s['province_id'],))}
        if me['level'] == 'province':
            below |= {s['district_id'] for s in stations(c, me)}
        ids = sorted(below | set(chain))
        c.execute(f"""SELECT p.id, p.user_id, p.post, p.line, p.starts_on, u.full_name AS name, n.kind, n.name AS unit FROM zrp_postings p JOIN users u ON u.id=p.user_id JOIN zrp_units n ON n.id=p.unit_id
                       WHERE p.unit_id IN ({marks(ids)}) AND p.revoked_at IS NULL AND p.starts_on<=%s AND (p.ends_on IS NULL OR p.ends_on>=%s)
                       ORDER BY FIELD(n.kind,'national','province','district','station'), n.name, p.in_charge DESC, p.post""", (*ids, today(), today()))
        # one row per officer: the post they work from now, and nobody whose posting is faulty
        rows = [r for r in c.fetchall() if (current_posting(c, r.pop('user_id'), posting_of) or {}).get('id') == r['id']]
        for r in rows:
            r['place'] = unit_label(r['kind'], r.pop('unit'))
        return {'posts': rows}
