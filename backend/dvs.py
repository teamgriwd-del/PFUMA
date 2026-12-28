"""DVS workspace: one set of records, four views (field officer, district vet,
provincial vet, Chief Director).

The record starts once, at the dip tank. Everything above it (the monthly dipping
return, the district list, the provincial table, the national brief) is worked out
from those same rows, so nobody retypes a figure and any total can be opened down
to the session it came from.

Layout follows the 2021 DVS field manual: form 001 (monthly dipping return), 002
(disease investigation), 005 (vaccination) and 009 (quarantine order), each with a
compiler and a separate validator. See DOCUMENTATION/stakeholder-research/.

Access comes from a dated posting (dvs_postings), never from the free-text
organisation on an account. A vet without a posting keeps the ordinary PFUMA vet
dashboard and gets 403 here. Times are stored in UTC; dates are Zimbabwe dates.
"""
import datetime
import functools
import json
import re

import pymysql
from flask import g, jsonify, request

ZW = datetime.timedelta(hours=2)          # Zimbabwe is UTC+2 all year
FMD = 'Foot-and-mouth disease'
# Form 002 is due within 24 hours for these and 7 days for the rest (manual
# IP/DVFS/001, 7.13). The list itself is ours to confirm with DVS.
URGENT = (FMD, 'Anthrax', 'Theileriosis (January disease)', 'Rabies', 'Newcastle disease', 'Lumpy skin disease')
DISEASES = URGENT + ('Heartwater', 'Babesiosis (redwater)', 'Anaplasmosis (gall sickness)', 'Blackleg', 'Unknown')
SPECIES = ('Cattle', 'Goats', 'Sheep', 'Pigs', 'Poultry', 'Donkeys', 'Dogs', 'Wildlife')
MOVES = {'moved_in': 1, 'birth': 1, 'moved_out': -1, 'death_disease': -1, 'death_starvation': -1, 'slaughter': -1}
LEVEL = {'ahmc': 'field', 'district': 'district', 'province': 'province', 'national': 'national'}
RETURN_DAYS = 7                           # days after month end before a return is late (our setting)
ACTIVE_ORDER = "(o.status='active' AND o.starts_on<=%s AND (o.ends_on IS NULL OR o.ends_on>=%s))"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS dvs_units (
      id INT AUTO_INCREMENT PRIMARY KEY,
      kind VARCHAR(10) NOT NULL,              -- national / province / district / ahmc
      name VARCHAR(100) NOT NULL,
      parent_id INT NULL,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_dvs_unit_parent (parent_id), KEY idx_dvs_unit_name (kind, name)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_tanks (
      id INT AUTO_INCREMENT PRIMARY KEY,
      ahmc_id INT NOT NULL,
      name VARCHAR(100) NOT NULL,
      brand_code VARCHAR(5), ward VARCHAR(10),
      sector VARCHAR(20) DEFAULT 'Communal',
      facility VARCHAR(30) DEFAULT 'Communal dip tank',
      fmd_zone VARCHAR(20) DEFAULT 'Free',    -- Free / Surveillance / Vaccination
      lat DECIMAL(9,6), lon DECIMAL(9,6),
      product VARCHAR(60),
      base_cattle INT NOT NULL DEFAULT 0,     -- census before the first row in dvs_herd_moves
      goats INT NOT NULL DEFAULT 0, sheep INT NOT NULL DEFAULT 0,
      stock_owners INT NOT NULL DEFAULT 0,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_dvs_tank_ahmc (ahmc_id)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_postings (
      id INT AUTO_INCREMENT PRIMARY KEY,
      user_id INT NOT NULL,
      unit_id INT NOT NULL,
      post VARCHAR(80) NOT NULL,
      permit_rank VARCHAR(5) NULL,            -- VEA / AHI / GVO when this post may sign a V27
      can_sign_orders BOOLEAN NOT NULL DEFAULT FALSE,
      starts_on DATE NOT NULL, ends_on DATE NULL, revoked_at DATETIME NULL,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_dvs_post_user (user_id), KEY idx_dvs_post_unit (unit_id),
      FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_coverage (
      posting_id INT NOT NULL, tank_id INT NOT NULL,
      PRIMARY KEY (posting_id, tank_id),
      FOREIGN KEY (posting_id) REFERENCES dvs_postings(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_cards (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tank_id INT NOT NULL,
      card_no VARCHAR(10) NOT NULL,
      owner_name VARCHAR(120) NOT NULL,
      village VARCHAR(80),
      cattle INT NOT NULL DEFAULT 0, goats INT NOT NULL DEFAULT 0, sheep INT NOT NULL DEFAULT 0,
      UNIQUE KEY uq_dvs_card (tank_id, card_no)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_sessions (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NOT NULL UNIQUE,  -- made on the phone, so a retry can't count twice
      tank_id INT NOT NULL,
      held_on DATE NOT NULL,
      status VARCHAR(10) NOT NULL,             -- complete / stopped / cancelled
      reason VARCHAR(300),
      owners_seen INT NOT NULL DEFAULT 0,
      cattle_brought INT NOT NULL DEFAULT 0, cattle_dipped INT NOT NULL DEFAULT 0,
      goats_dipped INT NOT NULL DEFAULT 0, sheep_dipped INT NOT NULL DEFAULT 0,
      fees_usd DECIMAL(10,2) NOT NULL DEFAULT 0,
      recorded_by INT NULL, recorder VARCHAR(160),
      saved_at DATETIME NULL,                  -- when it was saved on the phone
      received_at DATETIME NOT NULL,           -- when the server got it
      KEY idx_dvs_sess (tank_id, held_on), KEY idx_dvs_sess_day (held_on)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_session_rows (
      id INT AUTO_INCREMENT PRIMARY KEY,
      session_id INT NOT NULL, card_id INT NOT NULL,
      registered INT NOT NULL, brought INT NOT NULL, dipped INT NOT NULL,
      goats INT NOT NULL DEFAULT 0, sheep INT NOT NULL DEFAULT 0,
      note VARCHAR(160),
      UNIQUE KEY uq_dvs_row (session_id, card_id),
      FOREIGN KEY (session_id) REFERENCES dvs_sessions(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_herd_moves (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NULL UNIQUE,
      tank_id INT NOT NULL, card_id INT NULL,
      moved_on DATE NOT NULL, kind VARCHAR(20) NOT NULL, head INT NOT NULL, delta INT NOT NULL,
      note VARCHAR(160), recorded_by INT NULL, at DATETIME NOT NULL,
      KEY idx_dvs_move (tank_id, moved_on)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_chemical (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NULL UNIQUE,
      tank_id INT NOT NULL, session_id INT NULL,
      on_date DATE NOT NULL, kind VARCHAR(10) NOT NULL,   -- opening / received / used
      litres DECIMAL(8,2) NOT NULL,                       -- used is negative
      note VARCHAR(160), recorded_by INT NULL,
      KEY idx_dvs_chem (tank_id, on_date)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_returns (
      id INT AUTO_INCREMENT PRIMARY KEY,
      tank_id INT NOT NULL, month CHAR(7) NOT NULL,
      status VARCHAR(10) NOT NULL,             -- submitted / returned / validated
      revision INT NOT NULL DEFAULT 1,
      data LONGTEXT NOT NULL,                  -- the signed figures, frozen
      compiled_by INT NULL, compiler VARCHAR(160), submitted_at DATETIME,
      validated_by INT NULL, validator VARCHAR(160), validated_at DATETIME,
      return_reason VARCHAR(400),
      UNIQUE KEY uq_dvs_return (tank_id, month), KEY idx_dvs_ret_month (month, status)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_incidents (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NOT NULL UNIQUE,
      ref VARCHAR(20) UNIQUE,
      tank_id INT NOT NULL, session_id INT NULL, card_id INT NULL,
      species VARCHAR(20) NOT NULL, disease VARCHAR(60) NOT NULL,
      signs VARCHAR(400), sick INT NOT NULL, deaths INT NOT NULL,
      reported_by INT NULL, reporter VARCHAR(160),
      phoned_at DATETIME NULL,                 -- officer says the district was phoned
      saved_at DATETIME NOT NULL, received_at DATETIME NOT NULL,
      acked_by INT NULL, acker VARCHAR(160), acked_at DATETIME NULL,
      form_status VARCHAR(10) NOT NULL DEFAULT 'due',      -- due / submitted / returned / validated
      form_due_at DATETIME NOT NULL,
      form LONGTEXT NULL, form_revision INT NOT NULL DEFAULT 0,
      form_by INT NULL, form_author VARCHAR(160), form_at DATETIME NULL, form_reason VARCHAR(400),
      validated_by INT NULL, validator VARCHAR(160), validated_at DATETIME NULL,
      lab_status VARCHAR(10) NOT NULL DEFAULT 'none',      -- none / sent / positive / negative
      lab_ref VARCHAR(60), lab_at DATETIME NULL, lab_note VARCHAR(300),
      closed_at DATETIME NULL, closed_by INT NULL, outcome VARCHAR(400),
      KEY idx_dvs_inc_tank (tank_id, received_at), KEY idx_dvs_inc_open (closed_at)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_revisions (
      id INT AUTO_INCREMENT PRIMARY KEY,
      entity VARCHAR(12) NOT NULL, entity_id INT NOT NULL, revision INT NOT NULL,
      data LONGTEXT NOT NULL, author VARCHAR(160), at DATETIME NOT NULL,
      UNIQUE KEY uq_dvs_rev (entity, entity_id, revision)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_orders (
      id INT AUTO_INCREMENT PRIMARY KEY,
      ref VARCHAR(20) UNIQUE, incident_id INT NULL,
      district_id INT NOT NULL, tank_id INT NULL,          -- no tank = whole district
      property_name VARCHAR(160) NOT NULL, responsible VARCHAR(160), contact VARCHAR(60), land VARCHAR(160),
      species VARCHAR(20) NOT NULL DEFAULT 'Cattle', animals INT NOT NULL,
      problem VARCHAR(200) NOT NULL, conditions TEXT NOT NULL,
      stops_dipping BOOLEAN NOT NULL DEFAULT TRUE,
      starts_on DATE NOT NULL, ends_on DATE NULL,
      status VARCHAR(10) NOT NULL DEFAULT 'active',        -- active / lifted
      signed_by INT NULL, signer VARCHAR(120), designation VARCHAR(80), station VARCHAR(120), signed_at DATETIME NOT NULL,
      lifted_by INT NULL, lifter VARCHAR(160), lifted_at DATETIME NULL, lift_reason VARCHAR(400),
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      KEY idx_dvs_order (district_id, status)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_rules (
      id INT AUTO_INCREMENT PRIMARY KEY,
      code VARCHAR(30) NOT NULL, title VARCHAR(160) NOT NULL, detail VARCHAR(500), source VARCHAR(300),
      active BOOLEAN NOT NULL DEFAULT FALSE,
      starts_on DATE NULL, ends_on DATE NULL,
      is_demo BOOLEAN NOT NULL DEFAULT FALSE,
      UNIQUE KEY uq_dvs_rule (code, is_demo)               -- one demo copy and one real copy
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_permit_reviews (
      permit_id INT PRIMARY KEY,
      origin_tank_id INT NULL, purpose VARCHAR(20), cull_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
      inspected_on DATE NULL, inspection VARCHAR(6) NULL,  -- pass / fail
      inspector VARCHAR(160), inspection_note VARCHAR(300),
      held BOOLEAN NOT NULL DEFAULT FALSE, hold_reason VARCHAR(400), held_by VARCHAR(160), held_at DATETIME NULL,
      FOREIGN KEY (permit_id) REFERENCES movement_permits(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_campaigns (
      id INT AUTO_INCREMENT PRIMARY KEY,
      disease VARCHAR(60) NOT NULL, vaccine VARCHAR(80), target_pct INT NOT NULL DEFAULT 90,
      starts_on DATE NOT NULL, ends_on DATE NOT NULL, is_demo BOOLEAN NOT NULL DEFAULT FALSE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_campaign_tanks (
      campaign_id INT NOT NULL, tank_id INT NOT NULL, target INT NOT NULL,
      PRIMARY KEY (campaign_id, tank_id),
      FOREIGN KEY (campaign_id) REFERENCES dvs_campaigns(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_vaccinations (
      id INT AUTO_INCREMENT PRIMARY KEY,
      client_key VARCHAR(64) NOT NULL UNIQUE,
      campaign_id INT NOT NULL, tank_id INT NOT NULL, done_on DATE NOT NULL,
      vaccinated INT NOT NULL, doses_used INT NOT NULL, doses_wasted INT NOT NULL DEFAULT 0,
      batch VARCHAR(40), expiry DATE NULL, team_supervisor VARCHAR(120),
      recorded_by INT NULL, recorder VARCHAR(160), at DATETIME NOT NULL,
      validated_by INT NULL, validator VARCHAR(160), validated_at DATETIME NULL,
      KEY idx_dvs_vacc (campaign_id, tank_id)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_queries (
      id INT AUTO_INCREMENT PRIMARY KEY,
      from_unit_id INT NOT NULL, to_unit_id INT NOT NULL,
      asked_by INT NULL, asker VARCHAR(160), subject VARCHAR(160) NOT NULL, message VARCHAR(600) NOT NULL,
      asked_at DATETIME NOT NULL,
      reply VARCHAR(600), replier VARCHAR(160), replied_at DATETIME NULL,
      KEY idx_dvs_q_to (to_unit_id, replied_at), KEY idx_dvs_q_from (from_unit_id)
    )""",
    """CREATE TABLE IF NOT EXISTS dvs_log (
      id BIGINT AUTO_INCREMENT PRIMARY KEY,
      entity VARCHAR(12) NOT NULL, entity_id INT NOT NULL,
      action VARCHAR(40) NOT NULL, detail VARCHAR(500),
      user_id INT NULL, actor VARCHAR(160), at DATETIME NOT NULL,
      KEY idx_dvs_log (entity, entity_id, id)
    )""",
]


def ensure_schema(c):
    for ddl in SCHEMA:
        c.execute(ddl)
    # Before 2026-12-28 a rule code could exist only once, so a demo rule kept the real one out.
    old = "SELECT 1 FROM information_schema.statistics WHERE table_schema=DATABASE() AND table_name='dvs_rules' AND index_name='code'"
    c.execute(old)
    if c.fetchone():
        try:
            c.execute("ALTER TABLE dvs_rules DROP INDEX code, ADD UNIQUE KEY uq_dvs_rule (code, is_demo)")
        except Exception:      # another worker may have just done it
            c.execute(old)
            if c.fetchone():
                raise


class Stop(Exception):
    """Ends the request with a message for the user."""
    def __init__(self, message, code=400, **extra):
        super().__init__(message)
        self.message, self.code, self.extra = message, code, extra


# ── small helpers ────────────────────────────────────────────────
def utcnow():
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)


def today():
    return (utcnow() + ZW).date()


def month_of(d):
    return d.strftime('%Y-%m')


def month_span(month):
    """First day of the month and first day of the next."""
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', str(month or '')):
        raise Stop('Give the month as YYYY-MM')
    a = datetime.date(int(month[:4]), int(month[5:]), 1)
    return a, (a + datetime.timedelta(days=32)).replace(day=1)


def months_back(month, n):
    a, _ = month_span(month)
    for _ in range(n):
        a = (a - datetime.timedelta(days=1)).replace(day=1)
    return month_of(a)


def clean(v):
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, datetime.datetime):
        return v.isoformat() + 'Z'
    if isinstance(v, datetime.date):
        return v.isoformat()
    if v.__class__.__name__ == 'Decimal':
        return float(v)
    return v


def whole(v, label, low=0, high=100000):
    try:
        if isinstance(v, bool) or float(v or 0) != int(float(v or 0)):
            raise ValueError
        n = int(float(v or 0))
    except (TypeError, ValueError, OverflowError):
        raise Stop(f'{label} must be a whole number')
    if not low <= n <= high:
        raise Stop(f'{label} must be between {low} and {high}')
    return n


def amount(v, label, high=100000):
    try:
        n = round(float(v or 0), 2)
    except (TypeError, ValueError):
        raise Stop(f'{label} must be a number')
    if not 0 <= n <= high:
        raise Stop(f'{label} must be between 0 and {high}')
    return n


def text(v, label=None, size=300):
    s = str(v or '').strip()[:size]
    if not s and label:
        raise Stop(f'{label} is needed')
    return s or None


def day(v, label, required=True):
    if not v:
        if required:
            raise Stop(f'{label} is needed')
        return None
    try:
        return datetime.date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Stop(f'{label} is not a valid date')


def key(v):
    s = str(v or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', s):
        raise Stop('This record has no valid key. Reload the page and try again.')
    return s


def phone_time(v):
    """The time the phone saved a record. Never later than now, never older than 35 days."""
    now = utcnow()
    try:
        t = datetime.datetime.fromisoformat(str(v).replace('Z', '+00:00'))
        t = t.astimezone(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)
    except (TypeError, ValueError):
        return now
    return min(max(t, now - datetime.timedelta(days=35)), now)


def marks(items):
    return ','.join(['%s'] * len(items))


# ── posting and scope ────────────────────────────────────────────
def broken_line(c, p, units, line):
    """True when a posting's office is missing, has no unbroken line up to the country, or when the
    account, the posting and the offices aren't all demo or all real. Nothing can be scoped safely
    then, so the officer is told instead of shown another area's records."""
    if p['kind'] not in line or is_demo_user(c, p['user_id']) != bool(p['is_demo']):
        return True
    up = p['unit_id']
    for kind in line[line.index(p['kind']):]:
        c.execute(f"SELECT kind, parent_id, is_demo FROM {units} WHERE id=%s", (up,))
        u = c.fetchone()
        if not u or u['kind'] != kind or bool(u['is_demo']) != bool(p['is_demo']):
            return True
        up = u['parent_id']
    return up is not None      # nothing sits above the country


def broken_posting(c, p):
    return broken_line(c, p, 'dvs_units', ('ahmc', 'district', 'province', 'national'))


NOT_LINKED = "Your posting isn't linked to its district and province yet. Ask the PFUMA administrator to finish setting it up."


def posting_of(c, user):
    """This user's current DVS posting with its place in the hierarchy, or None."""
    if not user or user.get('role') != 'Veterinarian' or user.get('verification_status') != 'verified':
        return None
    c.execute("""SELECT p.*, u.kind, u.name AS unit_name, u.parent_id FROM dvs_postings p LEFT JOIN dvs_units u ON u.id=p.unit_id
                  WHERE p.user_id=%s AND p.revoked_at IS NULL AND p.starts_on<=%s AND (p.ends_on IS NULL OR p.ends_on>=%s)
                  ORDER BY p.starts_on DESC, p.id DESC LIMIT 1""", (user['id'], today(), today()))
    p = c.fetchone()
    if not p:
        return None
    if broken_posting(c, p):
        raise Stop(NOT_LINKED, 409)
    p['level'] = LEVEL[p['kind']]
    p['full_name'] = user['full_name']
    p['station'] = {'national': 'DVS head office', 'province': f"{p['unit_name']} province",
                    'district': f"{p['unit_name']} district"}.get(p['kind'], p['unit_name'])
    p['label'] = f"{user['full_name']}, {p['post']}, {p['station']}"[:160]
    chain, up = [], p['unit_id']
    while up:
        c.execute("SELECT id, kind, name, parent_id FROM dvs_units WHERE id=%s", (up,))
        u = c.fetchone()
        if not u:
            break
        chain.append(u)
        up = u['parent_id']
    p['chain'] = chain
    return p


TANK_SQL = """SELECT t.*, a.name AS ahmc, d.id AS district_id, d.name AS district, p.id AS province_id, p.name AS province
                FROM dvs_tanks t JOIN dvs_units a ON a.id=t.ahmc_id JOIN dvs_units d ON d.id=a.parent_id
                JOIN dvs_units p ON p.id=d.parent_id"""


def tanks_in_scope(c, me, unit_id=None, tank_id=None):
    where, args = ['t.is_demo=%s'], [bool(me['is_demo'])]      # a demo posting and a real one never share a figure
    if me['level'] == 'field':
        where.append("t.id IN (SELECT tank_id FROM dvs_coverage WHERE posting_id=%s)"); args.append(me['id'])
    elif me['level'] != 'national':
        where.append(f"{'d' if me['level'] == 'district' else 'p'}.id=%s"); args.append(me['unit_id'])
    if unit_id:
        where.append("(a.id=%s OR d.id=%s OR p.id=%s)"); args += [unit_id] * 3
    if tank_id:
        where.append("t.id=%s"); args.append(tank_id)
    c.execute(TANK_SQL + " WHERE " + " AND ".join(where) + " ORDER BY p.name, d.name, a.name, t.name", args)
    return c.fetchall()


def the_tank(c, me, tank_id):
    rows = tanks_in_scope(c, me, tank_id=whole(tank_id, 'Dip tank', 1, 10**9))
    if not rows:
        raise Stop('That dip tank is not in your area', 404)
    return rows[0]


def scope_districts(c, me):
    """Districts this posting may handle movement permits for."""
    if me['level'] == 'national':
        c.execute("SELECT id, name FROM dvs_units WHERE kind='district' AND is_demo=%s", (bool(me['is_demo']),))
    elif me['level'] == 'province':
        c.execute("SELECT id, name FROM dvs_units WHERE kind='district' AND parent_id=%s", (me['unit_id'],))
    else:
        c.execute("SELECT id, name FROM dvs_units WHERE kind='district' AND id=%s",
                  (me['unit_id'] if me['level'] == 'district' else me['parent_id'],))
    return {r['id']: r['name'] for r in c.fetchall()}


def log(c, me, entity, entity_id, action, detail=None, at=None):
    c.execute("INSERT INTO dvs_log (entity, entity_id, action, detail, user_id, actor, at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
              (entity, entity_id, action, (detail or '')[:500] or None, me['user_id'], me['label'], at or utcnow()))


def history(c, entity, entity_id):
    c.execute("SELECT action, detail, actor, at FROM dvs_log WHERE entity=%s AND entity_id=%s ORDER BY at, id", (entity, entity_id))
    return c.fetchall()


def current_posting(c, user_id, find):
    """The posting this account would open its workspace with, or None when it couldn't.
    `find` is the DVS or ZRP posting_of, so a notice and the workspace can't disagree."""
    c.execute("SELECT * FROM users WHERE id=%s", (user_id,))
    u = c.fetchone()
    if not u or u['account_status'] == 'suspended':
        return None
    try:
        return find(c, u)
    except Stop:      # a faulty posting costs that officer the notice, never the sender's action
        return None


def staff_at(c, unit_ids, tank_id=None):
    """User ids whose current posting is at these offices (and the field officers covering a tank)."""
    ids, out = set(unit_ids), set()
    if ids:
        c.execute(f"SELECT DISTINCT user_id FROM dvs_postings WHERE unit_id IN ({marks(ids)}) AND revoked_at IS NULL", (*ids,))
        for r in c.fetchall():
            me = current_posting(c, r['user_id'], posting_of)
            if me and me['unit_id'] in ids:
                out.add(r['user_id'])
    if tank_id:
        c.execute("SELECT DISTINCT p.user_id FROM dvs_postings p JOIN dvs_coverage v ON v.posting_id=p.id WHERE v.tank_id=%s AND p.revoked_at IS NULL", (tank_id,))
        for r in c.fetchall():
            me = current_posting(c, r['user_id'], posting_of)
            if me and me['level'] == 'field' and tanks_in_scope(c, me, tank_id=tank_id):
                out.add(r['user_id'])
    return out


# ── figures ──────────────────────────────────────────────────────
def census_on(c, tank, before):
    """Cattle on the register at the start of `before`."""
    c.execute("SELECT COALESCE(SUM(delta),0) n FROM dvs_herd_moves WHERE tank_id=%s AND moved_on<%s", (tank['id'], before))
    return int(tank['base_cattle'] + c.fetchone()['n'])


def compute_return(c, tank, month):
    """Form DVFS/001 for one tank and month, worked out from the records below it."""
    a, b = month_span(month)
    tid = tank['id']
    previous = census_on(c, tank, a)
    c.execute("SELECT kind, SUM(head) n FROM dvs_herd_moves WHERE tank_id=%s AND moved_on>=%s AND moved_on<%s GROUP BY kind", (tid, a, b))
    mv = {r['kind']: int(r['n']) for r in c.fetchall()}
    c.execute("""SELECT id, held_on, status, reason, owners_seen, cattle_dipped, goats_dipped, sheep_dipped, fees_usd
                   FROM dvs_sessions WHERE tank_id=%s AND held_on>=%s AND held_on<%s ORDER BY held_on""", (tid, a, b))
    every = c.fetchall()
    held = [s for s in every if s['status'] != 'cancelled']
    n = len(held)

    def dipped(field):
        total = sum(s[field] for s in held)
        return {'sessions': n, 'dipped': total, 'average': round(total / n, 1) if n else None}

    c.execute("""SELECT COALESCE(SUM(CASE WHEN on_date<%s THEN litres END),0) bf,
                        COALESCE(SUM(CASE WHEN on_date>=%s AND on_date<%s AND kind<>'used' THEN litres END),0) got,
                        COALESCE(-SUM(CASE WHEN on_date>=%s AND on_date<%s AND kind='used' THEN litres END),0) used
                   FROM dvs_chemical WHERE tank_id=%s""", (a, a, b, a, b, tid))
    ch = {k: round(float(v), 2) for k, v in c.fetchone().items()}
    c.execute("""SELECT COALESCE(SUM(fees_usd),0) n FROM dvs_sessions WHERE tank_id=%s AND status<>'cancelled'
                    AND held_on>=%s AND held_on<%s""", (tid, a.replace(month=1), b))
    year = round(float(c.fetchone()['n']), 2)
    net = sum(MOVES[k] * v for k, v in mv.items())
    return {
        'month': month,
        'place': {k: clean(tank[k]) for k in ('province', 'district', 'ahmc', 'fmd_zone', 'sector', 'facility', 'name',
                                               'brand_code', 'ward', 'lat', 'lon')},
        'cattle': {'owners': tank['stock_owners'], 'previous': previous, **{k: mv.get(k, 0) for k in MOVES},
                   'census': previous + net, **dipped('cattle_dipped'),
                   'stopped_sessions': sum(s['status'] == 'stopped' for s in held)},
        'chemical': {'product': tank['product'], 'brought_forward': ch['bf'], 'received': ch['got'],
                     'available': round(ch['bf'] + ch['got'], 2), 'used': ch['used'],
                     'balance': round(ch['bf'] + ch['got'] - ch['used'], 2)},
        'goats': {'census': tank['goats'], **dipped('goats_dipped')},
        'sheep': {'census': tank['sheep'], **dipped('sheep_dipped')},
        'fees': {'month': round(float(sum(s['fees_usd'] for s in held)), 2), 'year': year},
        'sessions': [{'id': s['id'], 'held_on': s['held_on'].isoformat(), 'status': s['status'], 'reason': s['reason'],
                      'owners_seen': s['owners_seen'], 'cattle_dipped': s['cattle_dipped']} for s in every],
    }


def differences(signed, live):
    """Figures on a signed return that no longer match the records under it."""
    out = []
    for part in ('cattle', 'chemical', 'goats', 'sheep', 'fees'):
        for k, v in live[part].items():
            if signed.get(part, {}).get(k) != v:
                out.append({'field': f'{part}.{k}', 'signed': signed.get(part, {}).get(k), 'records': v})
    return out


def tank_figures(c, tanks, month):
    """Adds the working figures for `month` to each tank row (one grouped query per measure)."""
    if not tanks:
        return tanks
    ids = [t['id'] for t in tanks]
    m, (a, b), last, now = marks(ids), month_span(month), months_back(month_of(today()), 1), today()

    def grab(sql, args=()):
        c.execute(sql, (*args, *ids))
        return {r['tank_id']: r for r in c.fetchall()}

    herd = grab(f"SELECT tank_id, SUM(delta) n FROM dvs_herd_moves WHERE moved_on<%s AND tank_id IN ({m}) GROUP BY tank_id", (b,))
    sess = grab(f"""SELECT tank_id, COUNT(*) n, SUM(cattle_dipped) dipped, SUM(status='stopped') stopped, SUM(fees_usd) fees
                      FROM dvs_sessions WHERE status<>'cancelled' AND held_on>=%s AND held_on<%s AND tank_id IN ({m}) GROUP BY tank_id""", (a, b))
    lastdip = grab(f"SELECT tank_id, MAX(held_on) d FROM dvs_sessions WHERE status<>'cancelled' AND tank_id IN ({m}) GROUP BY tank_id")
    chem = grab(f"""SELECT tank_id, SUM(litres) litres, -SUM(CASE WHEN kind='used' AND on_date>=%s THEN litres END)
                      / NULLIF(SUM(kind='used' AND on_date>=%s),0) per_session FROM dvs_chemical WHERE tank_id IN ({m}) GROUP BY tank_id""",
                (now - datetime.timedelta(days=60),) * 2)
    inc = grab(f"""SELECT tank_id, COUNT(*) reports, SUM(sick) sick, SUM(deaths) deaths, SUM(validated_at IS NULL) awaiting
                     FROM dvs_incidents WHERE received_at>=%s AND received_at<%s AND tank_id IN ({m}) GROUP BY tank_id""", (a - ZW, b - ZW))
    opened = grab(f"SELECT tank_id, COUNT(*) n, SUM(disease='{FMD}') fmd FROM dvs_incidents WHERE closed_at IS NULL AND tank_id IN ({m}) GROUP BY tank_id")
    order = grab(f"""SELECT o.tank_id, COUNT(*) n, SUM(o.animals) animals, SUM(o.stops_dipping) stops FROM dvs_orders o
                      WHERE {ACTIVE_ORDER} AND o.tank_id IN ({m}) GROUP BY o.tank_id""", (now, now))
    ret = grab(f"SELECT tank_id, status FROM dvs_returns WHERE month=%s AND tank_id IN ({m})", (last,))
    for t in tanks:
        i = t['id']
        s, k, d = sess.get(i, {}), chem.get(i, {}), inc.get(i, {})
        t['census'] = int(t['base_cattle'] + (herd.get(i, {}).get('n') or 0))
        t['sessions'], t['dipped'], t['stopped'] = int(s.get('n') or 0), int(s.get('dipped') or 0), int(s.get('stopped') or 0)
        t['fees'] = float(s.get('fees') or 0)
        t['last_session'] = lastdip.get(i, {}).get('d')
        t['litres'] = round(float(k.get('litres') or 0), 1)
        t['per_session'] = round(float(k['per_session']), 2) if k.get('per_session') else None
        t['sessions_left'] = int(t['litres'] / t['per_session']) if t['per_session'] else None
        t['low_chemical'] = t['sessions_left'] is not None and t['sessions_left'] < 2
        t['reports'], t['sick'], t['deaths'] = (int(d.get(x) or 0) for x in ('reports', 'sick', 'deaths'))
        t['awaiting'] = int(d.get('awaiting') or 0)
        t['open_cases'] = int(opened.get(i, {}).get('n') or 0)
        t['quarantined'] = int(order.get(i, {}).get('animals') or 0)
        t['orders'] = int(order.get(i, {}).get('n') or 0)
        t['dipping_stopped'] = bool(order.get(i, {}).get('stops') or opened.get(i, {}).get('fmd'))
        t['last_return'] = ret.get(i, {}).get('status') or 'missing'
        t['turnup'] = round(100 * t['dipped'] / t['sessions'] / t['census']) if t['sessions'] and t['census'] else None
    return tanks


SUMS = ('census', 'dipped', 'sessions', 'reports', 'sick', 'deaths', 'awaiting', 'open_cases', 'quarantined', 'orders', 'litres')


def rollup(tanks):
    out = {k: round(sum(t[k] for t in tanks), 1) if k == 'litres' else sum(t[k] for t in tanks) for k in SUMS}
    out['tanks'] = len(tanks)
    out['low_chemical'] = sum(t['low_chemical'] for t in tanks)
    out['dipping_stopped'] = sum(t['dipping_stopped'] for t in tanks)
    out['returns_in'] = sum(t['last_return'] in ('submitted', 'validated') for t in tanks)
    out['returns_validated'] = sum(t['last_return'] == 'validated' for t in tanks)
    # Average share of the herd brought per session. Weighted by herd size and sessions; a PFUMA ratio, not a form 001 box.
    expected = sum(t['census'] * t['sessions'] for t in tanks)
    out['turnup'] = round(100 * out['dipped'] / expected) if expected else None
    return out


def group_by_child(me_level, tanks, unit=None):
    """Rows for the next level down: provinces, districts, centres."""
    kind = unit['kind'] if unit else {'national': 'national', 'province': 'province', 'district': 'district'}[me_level]
    k_id, k_name = {'national': ('province_id', 'province'), 'province': ('district_id', 'district'),
                    'district': ('ahmc_id', 'ahmc')}[kind]
    groups = {}
    for t in tanks:
        groups.setdefault((t[k_id], t[k_name]), []).append(t)
    return [{'id': i, 'name': n, **rollup(ts)} for (i, n), ts in sorted(groups.items(), key=lambda x: x[0][1])]


# ── dipping stops, movement checks ───────────────────────────────
def dipping_stopped(c, tank_id):
    c.execute(f"SELECT o.ref FROM dvs_orders o WHERE {ACTIVE_ORDER} AND o.stops_dipping AND o.tank_id=%s LIMIT 1",
              (today(), today(), tank_id))
    o = c.fetchone()
    if o:
        return f"Dipping is stopped at this tank by order {o['ref']}."
    c.execute("SELECT ref FROM dvs_incidents WHERE tank_id=%s AND closed_at IS NULL AND disease=%s LIMIT 1", (tank_id, FMD))
    i = c.fetchone()
    return f"Dipping is stopped at this tank while case {i['ref']} (suspected foot-and-mouth) is open." if i else None


DEMO_MARKER = 'pfuma-demo-2026'      # users.avatar_seed on every demo account (seed_demo_data.py)


def is_demo_user(c, user_id):
    c.execute("SELECT 1 FROM users WHERE id=%s AND avatar_seed=%s", (user_id, DEMO_MARKER))
    return bool(c.fetchone())


def rule_on(c, code, demo):
    """Demo rules are for demo requests and real rules for real ones."""
    c.execute("""SELECT * FROM dvs_rules WHERE code=%s AND is_demo=%s AND active AND (starts_on IS NULL OR starts_on<=%s)
                    AND (ends_on IS NULL OR ends_on>=%s)""", (code, demo, today(), today()))
    return c.fetchone()


def permit_checks(c, p):
    """Every check on one movement request. state: ok / stop / pending. A person still decides."""
    c.execute("SELECT * FROM dvs_permit_reviews WHERE permit_id=%s", (p['id'],))
    rv = c.fetchone() or {}
    demo = is_demo_user(c, p['owner_id'])
    out = []

    def add(label, state, detail):
        out.append({'label': label, 'state': state, 'detail': detail})

    def district(name):
        c.execute("SELECT id, name FROM dvs_units WHERE kind='district' AND name=%s AND is_demo=%s ORDER BY id LIMIT 1", ((name or '').strip(), demo))
        return c.fetchone()

    def orders(d_id, tank_id):
        c.execute(f"""SELECT o.ref, o.tank_id, t.name tank FROM dvs_orders o LEFT JOIN dvs_tanks t ON t.id=o.tank_id
                       WHERE {ACTIVE_ORDER} AND o.district_id=%s""", (today(), today(), d_id))
        rows = c.fetchall()
        return ([r for r in rows if r['tank_id'] is None or r['tank_id'] == tank_id], [r for r in rows if r['tank_id'] not in (None, tank_id)])

    origin, dest = district(p['from_district']), district(p['to_district'])
    if not origin:
        add('Origin', 'pending', f"{p['from_district']} is not on the DVS district list")
    else:
        hit, near = orders(origin['id'], rv.get('origin_tank_id'))
        if hit:
            add('Orders at origin', 'stop', f"Order {hit[0]['ref']} covers {hit[0]['tank'] or 'the whole of ' + origin['name']}")
        elif not rv.get('origin_tank_id'):
            add('Orders at origin', 'pending', 'Record which dip tank the animals come from'
                + (f". {near[0]['tank']} is under order {near[0]['ref']}" if near else ''))
        else:
            add('Orders at origin', 'ok', 'No order covers this dip tank')
    if not dest:
        add('Orders at destination', 'pending', f"{p['to_district']} is not on the DVS district list")
    else:
        hit, near = orders(dest['id'], None)
        add('Orders at destination', 'stop' if hit else 'ok',
            f"Order {hit[0]['ref']} covers the whole of {dest['name']}" if hit else
            (f"No district-wide order. {near[0]['tank']} is under order {near[0]['ref']}" if near else 'No order in force'))
    breeding = [f"{p[k]} {k if p[k] != 1 else k[:-1]}" for k in ('cows', 'bulls') if p.get(k)]
    if re.search(r'heifer', p.get('other_description') or '', re.I) and p.get('other_count'):
        breeding.append(f"{p['other_count']} heifer{'s' if p['other_count'] != 1 else ''}")
    rule = rule_on(c, 'breeding_stop', demo)
    if rule and breeding:
        if rv.get('purpose') == 'slaughter' and rv.get('cull_confirmed'):
            add('Breeding animals', 'ok', 'Confirmed as culls going to slaughter')
        elif rv.get('purpose') == 'slaughter':
            add('Breeding animals', 'pending', f"{', '.join(breeding)}: the inspector must confirm they are culls")
        else:
            add('Breeding animals', 'stop', f"{', '.join(breeding)}: {rule['title']}")
    else:
        add('Breeding animals', 'ok', 'None in this request' if not breeding else 'No rule in force')
    import theft
    stolen = theft.stolen(c, p['animal_id'])
    add('Stolen report', 'stop' if stolen else 'ok', 'Reported stolen' if stolen else 'None')
    if rule_on(c, 'inspection_needed', demo):
        if rv.get('inspection') == 'fail':
            add('Inspection', 'stop', f"Failed: {rv.get('inspection_note') or 'no reason given'}")
        elif rv.get('inspection') == 'pass':
            add('Inspection', 'ok', f"Passed {rv['inspected_on']:%d %b %Y}, {rv['inspector']}")
        else:
            add('Inspection', 'pending', 'Not done yet')
    if rv.get('held'):
        add('Hold', 'stop', rv['hold_reason'])
    return out, rv


def issue_block(c, permit_id, user):
    """Called by app.py before a vet signs a movement permit.
    Returns (error or None, signer or None). `signer` is set for an officer with a DVS
    posting: their area, rank, name and station then come from the posting, not the form."""
    c.execute("SELECT * FROM movement_permits WHERE id=%s", (permit_id,))
    p = c.fetchone()
    checks, _ = permit_checks(c, p)
    stops = [x for x in checks if x['state'] == 'stop']
    if stops:
        return f"This permit can't be signed. {stops[0]['label']}: {stops[0]['detail']}.", None
    me = posting_of(c, user)
    if not me:
        return None, None
    if not handles(c, me, p):
        return 'This movement starts outside your area', None
    if not me['permit_rank']:
        return 'Your posting does not include signing movement permits', None
    waiting = [x for x in checks if x['state'] == 'pending']
    if waiting:
        return f"Finish the checks first. {waiting[0]['label']}: {waiting[0]['detail']}.", None
    return None, {'rank': me['permit_rank'], 'name': me['full_name'], 'station': me['station'], 'posting': me}


def handles(c, me, permit):
    if me['level'] == 'field' and not me['permit_rank']:
        return False
    if bool(me['is_demo']) != is_demo_user(c, permit['owner_id']):
        return False
    return (permit['from_district'] or '').strip().lower() in {n.lower() for n in scope_districts(c, me).values()}


def farm_area(c, me, place='u'):
    """(SQL condition on users u, args) for the registered farms this posting looks after.
    A demo posting only reaches demo farmers and a real one never does, so a demo can run beside real accounts."""
    own, args = 'u.avatar_seed=%s' if me['is_demo'] else '(u.avatar_seed IS NULL OR u.avatar_seed<>%s)', [DEMO_MARKER]
    if me['level'] == 'national':
        return own, args
    names = list(scope_districts(c, me).values())
    province = next(u['name'] for u in me['chain'] if u['kind'] == 'province')
    return f"{own} AND {place}.province=%s AND TRIM({place}.district) IN ({marks(names)})", [*args, province, *names]


def in_farm_area(c, me, user_id):
    where, args = farm_area(c, me)
    c.execute(f"SELECT 1 FROM users u WHERE u.id=%s AND u.role='Farmer' AND {where}", (user_id, *args))
    return bool(c.fetchone())


# ── routes ───────────────────────────────────────────────────────
def register(app, get_db, require_auth, require_role, create_notification):

    @app.errorhandler(Stop)
    def stopped(e):
        """The pages outside /dvs and /zrp also look up postings, and don't catch Stop themselves."""
        return jsonify({'error': e.message, **e.extra}), e.code

    def route(path, methods=('GET',), levels=None):
        """Opens the database, loads the posting, commits on success and turns Stop into JSON."""
        def deco(fn):
            @app.route(path, methods=list(methods), endpoint=f'dvs_{fn.__name__}')
            @require_auth
            @require_role('Veterinarian')
            @functools.wraps(fn)
            def wrapper(**kw):
                db = get_db()
                try:
                    c = db.cursor()
                    me = posting_of(c, g.current_user)
                    if not me:
                        raise Stop('This account has no DVS posting', 403)
                    if levels and me['level'] not in levels:
                        raise Stop('Your posting does not cover this action', 403)
                    out = fn(c, me, **kw)
                    db.commit()
                    # PyMySQL returns () for no rows, so only a (body, status) pair counts as one.
                    body, code = out if isinstance(out, tuple) and len(out) == 2 and isinstance(out[1], int) else (out, 200)
                    return jsonify(clean(body)), code
                except Stop as e:
                    db.rollback()
                    return jsonify({'error': e.message}), e.code
                finally:
                    db.close()
            return wrapper
        return deco

    def body():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise Stop('Nothing was sent')
        return d

    def tell(c, me, user_ids, kind, title, message):
        for u in user_ids - {me['user_id']}:
            create_notification(c, u, kind, title[:150], message[:300], related_user_id=me['user_id'])

    def once(c, table, k, me, column='recorded_by'):
        """A record already received under this key (a phone retrying after a lost reply)."""
        c.execute(f"SELECT * FROM {table} WHERE client_key=%s", (k,))
        r = c.fetchone()
        if r and r[column] != me['user_id']:
            raise Stop('That record key is already used', 409)
        return r

    def lock(c, table, row_id):
        c.execute(f"SELECT * FROM {table} WHERE id=%s FOR UPDATE", (row_id,))
        r = c.fetchone()
        if not r:
            raise Stop('Not found', 404)
        return r

    # ── who am I ──
    @app.route('/dvs/me', methods=['GET'])
    @require_auth
    def dvs_me():
        db = get_db()
        try:
            c = db.cursor()
            me = posting_of(c, g.current_user)
            if not me:
                return jsonify({'posting': None})
            return jsonify({'posting': clean({k: me[k] for k in ('level', 'full_name', 'post', 'station', 'unit_id', 'unit_name', 'label',
                                                                'permit_rank', 'starts_on', 'is_demo')})
                            | {'can_sign_orders': bool(me['can_sign_orders'])},
                            'lists': {'diseases': DISEASES, 'urgent': URGENT, 'species': SPECIES, 'fmd': FMD}})
        finally:
            db.close()

    # ── overview ──
    def attention(c, me, tanks):
        ids, items, now = [t['id'] for t in tanks], [], utcnow()
        names = {t['id']: t for t in tanks}
        if ids:
            c.execute(f"SELECT * FROM dvs_incidents WHERE closed_at IS NULL AND tank_id IN ({marks(ids)}) ORDER BY received_at DESC", ids)
            for i in c.fetchall():
                t = names[i['tank_id']]
                where = f"{t['name']}, {t['district']}"
                late = i['form_status'] in ('due', 'returned') and i['form_due_at'] < now
                go = {'tab': 'disease', 'id': i['id']}
                if not i['acked_at']:
                    items.append({'rank': 0, 'tone': 'sick', 'tag': 'New report', 'title': f"{i['disease']} suspected at {where}",
                                  'detail': f"{i['ref']}: {i['sick']} sick, {i['deaths']} dead. Not yet acknowledged", 'at': i['received_at'], 'go': go})
                elif i['disease'] == FMD and me['level'] in ('province', 'national'):
                    lab = {'none': 'no laboratory result', 'sent': 'waiting for the laboratory', 'positive': 'laboratory positive',
                           'negative': 'laboratory negative'}[i['lab_status']]
                    items.append({'rank': 0, 'tone': 'sick', 'tag': 'Foot-and-mouth', 'title': f"Suspected foot-and-mouth at {where}",
                                  'detail': f"{i['ref']}: {i['sick']} sick, {i['deaths']} dead, {lab}. "
                                            + (f"{t['quarantined']} animals in quarantine" if t['orders'] else 'No quarantine order yet'), 'at': i['received_at'], 'go': go})
                elif late:
                    items.append({'rank': 1, 'tone': 'sick', 'tag': 'Form 002 late', 'title': f"{i['ref']}: investigation form is late",
                                  'detail': f"{i['disease']}, {where}", 'at': i['form_due_at'], 'go': go})
                elif i['form_status'] == 'returned' and me['level'] == 'field':
                    items.append({'rank': 1, 'tone': 'review', 'tag': 'Fix form', 'title': f"{i['ref']}: form 002 sent back",
                                  'detail': i['form_reason'], 'at': i['form_due_at'], 'go': go})
                elif i['form_status'] == 'due' and me['level'] == 'field':
                    items.append({'rank': 2, 'tone': 'review', 'tag': 'Form 002 due', 'title': f"{i['ref']}: fill the investigation form",
                                  'detail': f"{i['disease']}, {where}", 'at': i['form_due_at'], 'go': go})
                elif i['form_status'] == 'submitted' and me['level'] == 'district':
                    items.append({'rank': 2, 'tone': 'review', 'tag': 'Validate', 'title': f"{i['ref']}: form 002 is ready to check",
                                  'detail': f"{i['disease']}, {where}", 'at': i['form_at'], 'go': go})
        c.execute("SELECT * FROM dvs_queries WHERE to_unit_id=%s AND replied_at IS NULL ORDER BY asked_at", (me['unit_id'],))
        for q in c.fetchall():
            items.append({'rank': 1, 'tone': 'info', 'tag': 'Question', 'title': q['subject'], 'detail': f"From {q['asker']}",
                          'at': q['asked_at'], 'go': {'tab': 'queries'}})
        last = months_back(month_of(today()), 1)
        label = month_span(last)[0].strftime('%B')
        gone = [t for t in tanks if t['last_return'] in ('missing', 'returned')]
        late = today() >= month_span(last)[1] + datetime.timedelta(days=RETURN_DAYS)
        if gone and late:
            places = sorted({t['district'] for t in gone}) if me['level'] in ('province', 'national') else [t['name'] for t in gone]
            items.append({'rank': 3, 'tone': 'review', 'tag': 'Returns', 'title': f"{len(gone)} {label} dipping return{'s' if len(gone) != 1 else ''} outstanding",
                          'detail': ', '.join(places[:4]) + (f" and {len(places) - 4} more" if len(places) > 4 else ''),
                          'go': {'tab': 'returns'}})
        ready = [t for t in tanks if t['last_return'] == 'submitted']
        if ready and me['level'] == 'district':
            items.append({'rank': 3, 'tone': 'review', 'tag': 'Validate', 'title': f"{len(ready)} {label} return{'s' if len(ready) != 1 else ''} to validate",
                          'detail': ', '.join(t['name'] for t in ready[:4]), 'go': {'tab': 'returns'}})
        low = [t for t in tanks if t['low_chemical']]
        if low:
            places = sorted({t['district'] for t in low}) if me['level'] in ('province', 'national') else [t['name'] for t in low]
            items.append({'rank': 4, 'tone': 'quarantine', 'tag': 'Dip chemical', 'title': f"{len(low)} dip tank{'s have' if len(low) != 1 else ' has'} less than two sessions of chemical left",
                          'detail': ', '.join(places[:4]) + (f" and {len(places) - 4} more" if len(places) > 4 else ''), 'go': {'tab': 'area'}})
        if me['level'] in ('district', 'province'):
            n = len([p for p in permit_rows(c, me) if p['status'] == 'pending'])
            if n:
                items.append({'rank': 4, 'tone': 'info', 'tag': 'Movement', 'title': f"{n} movement request{'s' if n != 1 else ''} waiting",
                              'detail': 'Checked against orders and rules in force', 'go': {'tab': 'movement'}})
        return sorted(items, key=lambda x: x['rank'])

    @route('/dvs/overview')
    def overview(c, me):
        month = month_of(today())
        tanks = tank_figures(c, tanks_in_scope(c, me), month)
        ids = [t['id'] for t in tanks]
        first = month_span(months_back(month, 6))[0]
        trend = {months_back(month, n): {'month': months_back(month, n), 'dipped': 0, 'reports': 0} for n in range(6, -1, -1)}
        if ids:
            c.execute(f"""SELECT DATE_FORMAT(held_on,'%%Y-%%m') m, SUM(cattle_dipped) n FROM dvs_sessions
                           WHERE status<>'cancelled' AND held_on>=%s AND tank_id IN ({marks(ids)}) GROUP BY m""", (first, *ids))
            for r in c.fetchall():
                if r['m'] in trend:
                    trend[r['m']]['dipped'] = int(r['n'] or 0)
            c.execute(f"""SELECT DATE_FORMAT(received_at + INTERVAL 2 HOUR,'%%Y-%%m') m, COUNT(*) n FROM dvs_incidents
                           WHERE received_at>=%s AND tank_id IN ({marks(ids)}) GROUP BY m""", (first, *ids))
            for r in c.fetchall():
                if r['m'] in trend:
                    trend[r['m']]['reports'] = int(r['n'])
        return {'month': month, 'last_month': months_back(month, 1), 'as_at': utcnow(), 'totals': rollup(tanks),
                'attention': attention(c, me, tanks), 'trend': list(trend.values()),
                'children': [] if me['level'] == 'field' else group_by_child(me['level'], tanks),
                'diseases': disease_table(c, ids, *month_span(month)),
                'tanks': [slim(t) for t in tanks] if me['level'] == 'field' else []}

    def slim(t):
        return {k: t[k] for k in ('id', 'name', 'ahmc', 'district', 'province', 'ward', 'fmd_zone', 'census', 'sessions', 'dipped',
                                  'stopped', 'turnup', 'last_session', 'litres', 'sessions_left', 'low_chemical', 'open_cases',
                                  'reports', 'sick', 'deaths', 'quarantined', 'orders', 'dipping_stopped', 'last_return', 'stock_owners')}

    def disease_table(c, ids, a, b):
        """Reports received between two Zimbabwe dates, by disease and province."""
        if not ids:
            return []
        c.execute(f"""SELECT i.disease, p.name province, COUNT(*) reports, SUM(i.sick) sick, SUM(i.deaths) deaths,
                             SUM(i.validated_at IS NULL) awaiting, SUM(i.lab_status='positive') lab_positive
                        FROM dvs_incidents i JOIN dvs_tanks t ON t.id=i.tank_id JOIN dvs_units a ON a.id=t.ahmc_id
                        JOIN dvs_units d ON d.id=a.parent_id JOIN dvs_units p ON p.id=d.parent_id
                       WHERE i.received_at>=%s AND i.received_at<%s AND i.tank_id IN ({marks(ids)})
                       GROUP BY i.disease, p.name ORDER BY SUM(i.sick) DESC""",
                  (datetime.datetime.combine(a, datetime.time()) - ZW, datetime.datetime.combine(b, datetime.time()) - ZW, *ids))
        out = {}
        for r in c.fetchall():
            d = out.setdefault(r['disease'], {'disease': r['disease'], 'reports': 0, 'sick': 0, 'deaths': 0, 'awaiting': 0, 'lab_positive': 0, 'provinces': []})
            for k in ('reports', 'sick', 'deaths', 'awaiting', 'lab_positive'):
                d[k] += int(r[k] or 0)
            d['provinces'].append({'name': r['province'], 'reports': int(r['reports']), 'sick': int(r['sick']), 'deaths': int(r['deaths'])})
        return sorted(out.values(), key=lambda x: -x['sick'])

    # ── areas: country → province → district → centre → tank ──
    @route('/dvs/area')
    def area(c, me):
        month = request.args.get('month') or month_of(today())
        month_span(month)
        unit = None
        if request.args.get('unit'):
            uid = whole(request.args['unit'], 'Area', 1, 10**9)
            c.execute("SELECT id, kind, name, parent_id FROM dvs_units WHERE id=%s", (uid,))
            unit = c.fetchone()
        tanks = tank_figures(c, tanks_in_scope(c, me, unit_id=unit['id'] if unit else None), month)
        if not tanks:
            raise Stop('That area is not under your posting', 404)
        trail, up, own = [], unit, me['unit_id']
        while up and up['id'] != own and up['kind'] != 'national':
            trail.insert(0, {'id': up['id'], 'name': up['name'], 'kind': up['kind']})
            c.execute("SELECT id, kind, name, parent_id FROM dvs_units WHERE id=%s", (up['parent_id'],))
            up = c.fetchone()
        kind = unit['kind'] if unit else me['kind']
        show_tanks = kind in ('district', 'ahmc')
        return {'month': month, 'last_month': months_back(month_of(today()), 1), 'kind': kind, 'name': unit['name'] if unit else me['station'],
                'trail': trail, 'totals': rollup(tanks),
                'children': [] if show_tanks else group_by_child(me['level'], tanks, unit),
                'tanks': [slim(t) for t in tanks] if show_tanks else []}

    @route('/dvs/tanks/<int:tank_id>')
    def tank(c, me, tank_id):
        t = the_tank(c, me, tank_id)
        month = month_of(today())
        tank_figures(c, [t], month)
        c.execute("""SELECT id, held_on, status, reason, owners_seen, cattle_brought, cattle_dipped, goats_dipped, sheep_dipped,
                            recorder, saved_at, received_at FROM dvs_sessions WHERE tank_id=%s ORDER BY held_on DESC, id DESC LIMIT 20""", (tank_id,))
        sessions = c.fetchall()
        c.execute("SELECT month, status, revision, submitted_at, validated_at FROM dvs_returns WHERE tank_id=%s ORDER BY month DESC LIMIT 7", (tank_id,))
        returns = c.fetchall()
        c.execute("SELECT on_date, kind, litres, note FROM dvs_chemical WHERE tank_id=%s ORDER BY on_date DESC, id DESC LIMIT 12", (tank_id,))
        chemical = c.fetchall()
        c.execute("SELECT id, ref, disease, species, sick, deaths, received_at, form_status, closed_at FROM dvs_incidents WHERE tank_id=%s ORDER BY id DESC LIMIT 12", (tank_id,))
        cases = c.fetchall()
        c.execute("SELECT moved_on, kind, head, note FROM dvs_herd_moves WHERE tank_id=%s ORDER BY moved_on DESC, id DESC LIMIT 12", (tank_id,))
        moves = c.fetchall()
        cards = []
        if me['level'] in ('field', 'district'):       # owners' names stay in the district
            c.execute("SELECT id, card_no, owner_name, village, cattle, goats, sheep FROM dvs_cards WHERE tank_id=%s ORDER BY card_no", (tank_id,))
            cards = c.fetchall()
        return {'tank': {**slim(t), **{k: t[k] for k in ('brand_code', 'sector', 'facility', 'lat', 'lon', 'product', 'goats', 'sheep', 'per_session')}},
                'stopped_reason': dipping_stopped(c, tank_id), 'sessions': sessions, 'returns': returns, 'chemical': chemical,
                'cases': cases, 'moves': moves, 'cards': cards}

    @route('/dvs/sessions/<int:sid>')
    def session(c, me, sid):
        c.execute("SELECT * FROM dvs_sessions WHERE id=%s", (sid,))
        s = c.fetchone()
        if not s:
            raise Stop('Not found', 404)
        t = the_tank(c, me, s['tank_id'])
        c.execute("""SELECT r.registered, r.brought, r.dipped, r.goats, r.sheep, r.note, k.card_no, k.owner_name
                       FROM dvs_session_rows r JOIN dvs_cards k ON k.id=r.card_id WHERE r.session_id=%s ORDER BY k.card_no""", (sid,))
        rows = c.fetchall()
        if me['level'] not in ('field', 'district'):
            for r in rows:
                r.pop('owner_name')
        c.execute("SELECT -SUM(litres) n FROM dvs_chemical WHERE session_id=%s", (sid,))
        s['litres_used'] = c.fetchone()['n'] or 0
        c.execute("SELECT id, ref, disease, sick, deaths FROM dvs_incidents WHERE session_id=%s", (sid,))
        s['cases'] = c.fetchall()
        s.pop('client_key'); s.pop('recorded_by')
        return {'session': s, 'tank': {'id': t['id'], 'name': t['name'], 'district': t['district']}, 'rows': rows}

    # ── field officer: record a session ──
    def add_incident(c, me, t, d, session_id, card_ids):
        k = key(d.get('client_key'))
        disease = d.get('disease')
        species = d.get('species') or 'Cattle'
        if disease not in DISEASES:
            raise Stop('Choose the suspected disease (or Unknown)')
        if species not in SPECIES:
            raise Stop('Choose the species')
        sick = whole(d.get('sick'), 'Number sick', 0, 5000)
        deaths = whole(d.get('deaths'), 'Number dead', 0, 5000)
        if not sick + deaths:
            raise Stop('Enter how many animals are sick or dead')
        signs = text(d.get('signs'), 'What you saw', 400)
        card = d.get('card_id') or None
        if card and int(card) not in card_ids:
            raise Stop('That stock card is not at this dip tank')
        now, seen = utcnow(), phone_time(d.get('saved_at'))
        due = seen + (datetime.timedelta(hours=24) if disease in URGENT else datetime.timedelta(days=7))
        c.execute("""INSERT INTO dvs_incidents (client_key, tank_id, session_id, card_id, species, disease, signs, sick, deaths,
                       reported_by, reporter, phoned_at, saved_at, received_at, form_due_at)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, t['id'], session_id, card, species, disease, signs, sick, deaths, me['user_id'], me['label'],
                   phone_time(d['phoned_at']) if d.get('phoned_at') else None, seen, now, due))
        iid = c.lastrowid
        ref = f"C-{seen + ZW:%y}-{iid:04d}"
        c.execute("UPDATE dvs_incidents SET ref=%s WHERE id=%s", (ref, iid))
        log(c, me, 'incident', iid, 'Reported from the field', f"{sick} sick, {deaths} dead. {signs}", seen)
        if d.get('phoned_at'):
            log(c, me, 'incident', iid, 'District phoned', None, phone_time(d['phoned_at']))
        log(c, me, 'incident', iid, 'Received by PFUMA', None, now)
        tell(c, me, staff_at(c, [t['district_id']]), 'dvs_case', f"{disease} suspected: {t['name']}",
             f"{ref}: {sick} sick, {deaths} dead ({species.lower()}). Open Disease reports to acknowledge.")
        return iid, ref

    def month_open(c, tank_id, held_on):
        c.execute("SELECT status FROM dvs_returns WHERE tank_id=%s AND month=%s", (tank_id, month_of(held_on)))
        r = c.fetchone()
        if r and r['status'] == 'validated':
            raise Stop(f"The {held_on:%B} return is already validated. Ask the district to send it back before changing its records.", 409)

    def recent(v, label):
        d = day(v, label)
        if d > today():
            raise Stop(f"{label} can't be in the future")
        if d < today() - datetime.timedelta(days=35):
            raise Stop(f'{label} is more than 35 days ago. Ask the district office to correct old records.')
        return d

    @route('/dvs/sessions', ['POST'], ['field'])
    def record_session(c, me):
        d = body()
        k = key(d.get('client_key'))
        t = the_tank(c, me, d.get('tank_id'))
        c.execute("SELECT id FROM dvs_tanks WHERE id=%s FOR UPDATE", (t['id'],))   # one writer per tank at a time
        old = once(c, 'dvs_sessions', k, me)
        if old:
            return {'id': old['id'], 'received_at': old['received_at'], 'duplicate': True}
        held = recent(d.get('held_on'), 'The dip date')
        month_open(c, t['id'], held)
        status = d.get('status')
        if status not in ('complete', 'stopped', 'cancelled'):
            raise Stop('Say whether the session was completed, stopped or cancelled')
        reason = text(d.get('reason'), None if status == 'complete' else 'A reason')
        blocked = dipping_stopped(c, t['id'])
        if blocked and status != 'cancelled':
            raise Stop(blocked, 409)
        c.execute("SELECT id FROM dvs_sessions WHERE tank_id=%s AND held_on=%s AND status<>'cancelled'", (t['id'], held))
        if c.fetchone() and status != 'cancelled':
            raise Stop(f"A session on {held:%d %b} is already recorded at {t['name']}", 409)
        c.execute("SELECT * FROM dvs_cards WHERE tank_id=%s", (t['id'],))
        cards = {r['id']: r for r in c.fetchall()}
        case = d.get('incident')
        if case and status == 'complete' and case.get('disease') == FMD:
            raise Stop('The DVS manual says to stop dipping when foot-and-mouth is strongly suspected. Record the session as stopped.')
        rows, seen = [], set()
        for r in (d.get('rows') or []) if status != 'cancelled' else []:
            card = cards.get(whole(r.get('card_id'), 'Stock card', 1, 10**9))
            if not card or card['id'] in seen:
                raise Stop('A stock card is listed twice or is not at this dip tank')
            seen.add(card['id'])
            who = f"Card {card['card_no']}"
            brought = whole(r.get('brought'), f'{who}: cattle brought', 0, card['cattle'])
            dipped = whole(r.get('dipped'), f'{who}: cattle dipped', 0, brought)
            goats = whole(r.get('goats'), f'{who}: goats', 0, card['goats'])
            sheep = whole(r.get('sheep'), f'{who}: sheep', 0, card['sheep'])
            rows.append((card['id'], card['cattle'], brought, dipped, goats, sheep, text(r.get('note'), size=160)))
        if status == 'complete' and not any(r[3] + r[4] + r[5] for r in rows):
            raise Stop('No animals were dipped. Record the session as cancelled instead.')
        litres = amount(d.get('litres_used'), 'Chemical used', 1000) if status != 'cancelled' else 0
        c.execute("SELECT COALESCE(SUM(litres),0) n FROM dvs_chemical WHERE tank_id=%s", (t['id'],))
        stock = round(float(c.fetchone()['n']), 2)
        if litres > stock:
            raise Stop(f'Only {stock} litres are on the stock record. Record the delivery first.')
        fees = amount(d.get('fees'), 'Fees collected') if status != 'cancelled' else 0
        now = utcnow()
        c.execute("""INSERT INTO dvs_sessions (client_key, tank_id, held_on, status, reason, owners_seen, cattle_brought, cattle_dipped,
                       goats_dipped, sheep_dipped, fees_usd, recorded_by, recorder, saved_at, received_at)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, t['id'], held, status, reason, sum(1 for r in rows if r[2] + r[4] + r[5]), sum(r[2] for r in rows),
                   sum(r[3] for r in rows), sum(r[4] for r in rows), sum(r[5] for r in rows), fees, me['user_id'], me['label'],
                   phone_time(d.get('saved_at')), now))
        sid = c.lastrowid
        if rows:
            c.executemany("""INSERT INTO dvs_session_rows (session_id, card_id, registered, brought, dipped, goats, sheep, note)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", [(sid, *r) for r in rows])
        if litres:
            c.execute("INSERT INTO dvs_chemical (tank_id, session_id, on_date, kind, litres, recorded_by) VALUES (%s,%s,%s,'used',%s,%s)",
                      (t['id'], sid, held, -litres, me['user_id']))
        out = {'id': sid, 'received_at': now}
        if case:
            _, out['incident_ref'] = add_incident(c, me, t, case, sid, cards)
        return out, 201

    @route('/dvs/incidents', ['POST'], ['field', 'district'])
    def report_case(c, me):
        d = body()
        t = the_tank(c, me, d.get('tank_id'))
        c.execute("SELECT id FROM dvs_tanks WHERE id=%s FOR UPDATE", (t['id'],))
        old = once(c, 'dvs_incidents', key(d.get('client_key')), me, 'reported_by')
        if old:
            return {'id': old['id'], 'ref': old['ref'], 'received_at': old['received_at'], 'duplicate': True}
        c.execute("SELECT id FROM dvs_cards WHERE tank_id=%s", (t['id'],))
        iid, ref = add_incident(c, me, t, d, None, {r['id'] for r in c.fetchall()})
        return {'id': iid, 'ref': ref, 'received_at': utcnow()}, 201

    @route('/dvs/cards/<int:card_id>/moves', ['POST'], ['field'])
    def herd_move(c, me, card_id):
        d = body()
        k = key(d.get('client_key'))
        card = lock(c, 'dvs_cards', card_id)
        t = the_tank(c, me, card['tank_id'])
        if once(c, 'dvs_herd_moves', k, me):
            return {'cattle': card['cattle'], 'duplicate': True}
        kind = d.get('kind')
        if kind not in MOVES:
            raise Stop('Choose what changed')
        head = whole(d.get('head'), 'Number of cattle', 1, 2000)
        on = recent(d.get('moved_on'), 'The date')
        month_open(c, t['id'], on)
        delta = MOVES[kind] * head
        if card['cattle'] + delta < 0:
            raise Stop(f"Card {card['card_no']} only has {card['cattle']} cattle")
        c.execute("""INSERT INTO dvs_herd_moves (client_key, tank_id, card_id, moved_on, kind, head, delta, note, recorded_by, at)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, t['id'], card_id, on, kind, head, delta, text(d.get('note'), size=160), me['user_id'], utcnow()))
        c.execute("UPDATE dvs_cards SET cattle=cattle+%s WHERE id=%s", (delta, card_id))
        return {'cattle': card['cattle'] + delta}, 201

    @route('/dvs/tanks/<int:tank_id>/chemical', ['POST'], ['field'])
    def chemical_in(c, me, tank_id):
        d = body()
        k = key(d.get('client_key'))
        t = the_tank(c, me, tank_id)
        if once(c, 'dvs_chemical', k, me):
            return {'duplicate': True}
        litres = amount(d.get('litres'), 'Litres received', 1000)
        if not litres:
            raise Stop('Enter the litres received')
        on = recent(d.get('on_date'), 'The date')
        month_open(c, t['id'], on)
        c.execute("INSERT INTO dvs_chemical (client_key, tank_id, on_date, kind, litres, note, recorded_by) VALUES (%s,%s,%s,'received',%s,%s,%s)",
                  (k, tank_id, on, litres, text(d.get('note'), size=160), me['user_id']))
        return {'litres': litres}, 201

    # ── form 001 ──
    @route('/dvs/returns')
    def returns(c, me):
        month = request.args.get('month') or months_back(month_of(today()), 1)
        a, b = month_span(month)
        tanks = tanks_in_scope(c, me)
        ids = [t['id'] for t in tanks]
        got, dip = {}, {}
        if ids:
            c.execute(f"SELECT * FROM dvs_returns WHERE month=%s AND tank_id IN ({marks(ids)})", (month, *ids))
            got = {r['tank_id']: r for r in c.fetchall()}
            c.execute(f"""SELECT tank_id, COUNT(*) n, SUM(cattle_dipped) dipped FROM dvs_sessions WHERE status<>'cancelled'
                            AND held_on>=%s AND held_on<%s AND tank_id IN ({marks(ids)}) GROUP BY tank_id""", (a, b, *ids))
            dip = {r['tank_id']: r for r in c.fetchall()}
        due = b + datetime.timedelta(days=RETURN_DAYS)
        rows = []
        for t in tanks:
            r = got.get(t['id'])
            s = r['status'] if r else ('open' if today() < b else 'missing')
            rows.append({'tank_id': t['id'], 'tank': t['name'], 'ahmc': t['ahmc'], 'district': t['district'], 'province': t['province'],
                         'status': s, 'late': s in ('missing', 'returned') and today() > due, 'revision': r['revision'] if r else 0,
                         'submitted_at': r['submitted_at'] if r else None, 'validated_at': r['validated_at'] if r else None,
                         'reason': r['return_reason'] if r and s == 'returned' else None,
                         'sessions': int(dip.get(t['id'], {}).get('n') or 0), 'dipped': int(dip.get(t['id'], {}).get('dipped') or 0)})
        return {'month': month, 'due_on': due, 'months': [months_back(month_of(today()), n) for n in range(0, 7)], 'rows': rows}

    @route('/dvs/returns/<int:tank_id>/<month>')
    def one_return(c, me, tank_id, month):
        t = the_tank(c, me, tank_id)
        live = compute_return(c, t, month)
        c.execute("SELECT * FROM dvs_returns WHERE tank_id=%s AND month=%s", (tank_id, month))
        r = c.fetchone()
        ended = today() >= month_span(month)[1]
        if not r:
            return {'status': 'missing' if ended else 'open', 'data': live, 'differences': [], 'history': [], 'can_submit': ended and me['level'] == 'field'}
        signed = json.loads(r['data'])
        out = {k: r[k] for k in ('id', 'status', 'revision', 'compiler', 'submitted_at', 'validator', 'validated_at', 'return_reason')}
        # A returned form shows the corrected figures the officer is about to sign; otherwise the signed ones.
        return {**out, 'data': live if r['status'] == 'returned' else signed, 'differences': differences(signed, live),
                'history': history(c, 'return', r['id']), 'can_submit': r['status'] == 'returned' and me['level'] == 'field',
                'can_check': me['level'] == 'district' and r['compiled_by'] != me['user_id']}

    @route('/dvs/returns/<int:tank_id>/<month>/submit', ['POST'], ['field'])
    def submit_return(c, me, tank_id, month):
        t = the_tank(c, me, tank_id)
        if today() < month_span(month)[1]:
            raise Stop('The month is not over yet. You can sign this return from the 1st.')
        c.execute("SELECT id FROM dvs_tanks WHERE id=%s FOR UPDATE", (tank_id,))
        c.execute("SELECT * FROM dvs_returns WHERE tank_id=%s AND month=%s", (tank_id, month))
        r, now = c.fetchone(), utcnow()
        if r and r['status'] != 'returned':
            raise Stop('This return is already with the district', 409)
        data = json.dumps(compute_return(c, t, month))
        if r:
            rid, rev = r['id'], r['revision'] + 1
            c.execute("""UPDATE dvs_returns SET status='submitted', revision=%s, data=%s, compiled_by=%s, compiler=%s, submitted_at=%s,
                           validated_by=NULL, validator=NULL, validated_at=NULL, return_reason=NULL WHERE id=%s""",
                      (rev, data, me['user_id'], me['label'], now, rid))
        else:
            rev = 1
            c.execute("INSERT INTO dvs_returns (tank_id, month, status, data, compiled_by, compiler, submitted_at) VALUES (%s,%s,'submitted',%s,%s,%s,%s)",
                      (tank_id, month, data, me['user_id'], me['label'], now))
            rid = c.lastrowid
        c.execute("INSERT INTO dvs_revisions (entity, entity_id, revision, data, author, at) VALUES ('return',%s,%s,%s,%s,%s)", (rid, rev, data, me['label'], now))
        log(c, me, 'return', rid, 'Signed and sent' if rev == 1 else f'Corrected and sent (version {rev})')
        tell(c, me, staff_at(c, [t['district_id']]), 'dvs_return', f"Dipping return: {t['name']}", f"The {month} return is ready to validate.")
        return {'status': 'submitted', 'revision': rev}

    @route('/dvs/returns/<int:tank_id>/<month>/check', ['POST'], ['district'])
    def check_return(c, me, tank_id, month):
        d = body()
        t = the_tank(c, me, tank_id)
        month_span(month)
        c.execute("SELECT * FROM dvs_returns WHERE tank_id=%s AND month=%s FOR UPDATE", (tank_id, month))
        r, now = c.fetchone(), utcnow()
        if not r:
            raise Stop('This return has not been sent yet', 404)
        if d.get('revision') != r['revision']:
            raise Stop('A newer version of this return has arrived. Open it again.', 409)
        if d.get('action') == 'validate':
            if r['status'] != 'submitted':
                raise Stop('This return is not waiting for validation', 409)
            if r['compiled_by'] == me['user_id']:
                raise Stop('Someone else must validate a return you compiled', 403)
            if differences(json.loads(r['data']), compute_return(c, t, month)):
                raise Stop('The dip records changed after this return was signed. Send it back so the officer can sign the new figures.', 409)
            c.execute("UPDATE dvs_returns SET status='validated', validated_by=%s, validator=%s, validated_at=%s WHERE id=%s",
                      (me['user_id'], me['label'], now, r['id']))
            log(c, me, 'return', r['id'], 'Validated')
        elif d.get('action') == 'send_back':
            if r['status'] == 'returned':
                raise Stop('This return was already sent back', 409)
            reason = text(d.get('reason'), 'A reason', 400)
            c.execute("UPDATE dvs_returns SET status='returned', return_reason=%s, validated_by=NULL, validator=NULL, validated_at=NULL WHERE id=%s", (reason, r['id']))
            log(c, me, 'return', r['id'], 'Sent back for correction', reason)
            tell(c, me, staff_at(c, [], tank_id), 'dvs_return', f"Return sent back: {t['name']}", reason)
        else:
            raise Stop('Choose validate or send back')
        return {'ok': True}

    # ── disease cases, form 002 ──
    def the_case(c, me, iid, for_update=False):
        c.execute("SELECT * FROM dvs_incidents WHERE id=%s" + (" FOR UPDATE" if for_update else ""), (iid,))
        i = c.fetchone()
        if not i:
            raise Stop('Not found', 404)
        return i, the_tank(c, me, i['tank_id'])

    @route('/dvs/incidents')
    def cases(c, me):
        tanks = {t['id']: t for t in tanks_in_scope(c, me)}
        if not tanks:
            return []
        c.execute(f"""SELECT id, ref, tank_id, species, disease, sick, deaths, saved_at, received_at, acked_at, form_status, form_due_at,
                             form_at, validated_at, lab_status, closed_at FROM dvs_incidents WHERE tank_id IN ({marks(tanks)})
                       ORDER BY closed_at IS NOT NULL, received_at DESC LIMIT 400""", list(tanks))
        out = c.fetchall()
        for i in out:
            t = tanks[i['tank_id']]
            i.update(tank=t['name'], district=t['district'], province=t['province'],
                     late=i['form_status'] in ('due', 'returned') and not i['closed_at'] and i['form_due_at'] < utcnow())
        return out

    @route('/dvs/incidents/<int:iid>')
    def case(c, me, iid):
        i, t = the_case(c, me, iid)
        people = me['level'] in ('field', 'district')
        owner = None
        if i['card_id'] and people:
            c.execute("SELECT card_no, owner_name, village, cattle FROM dvs_cards WHERE id=%s", (i['card_id'],))
            owner = c.fetchone()
        c.execute("SELECT id, ref, status, animals, starts_on, ends_on, signer FROM dvs_orders WHERE incident_id=%s ORDER BY id", (iid,))
        orders = c.fetchall()
        # Last month's cattle movements at this tank, for tracing (manual IP/DVFS/005, 7.6).
        c.execute("""SELECT moved_on, kind, head, note FROM dvs_herd_moves WHERE tank_id=%s AND kind IN ('moved_in','moved_out')
                        AND moved_on>=%s ORDER BY moved_on DESC""", (t['id'], (i['saved_at'] + ZW).date() - datetime.timedelta(days=31)))
        trace = c.fetchall()
        form = json.loads(i['form']) if i['form'] else None
        if form and not people:
            form.pop('narrative', None)
        for k in ('client_key', 'reported_by', 'acked_by', 'form_by', 'validated_by', 'closed_by'):
            if k != 'form_by':
                i.pop(k)
        mine = i.pop('form_by') == me['user_id']
        i['form'] = form
        i['late'] = i['form_status'] in ('due', 'returned') and not i['closed_at'] and i['form_due_at'] < utcnow()
        tank_figures(c, [t], month_of(today()))
        return {'case': i, 'tank': slim(t), 'owner': owner, 'orders': orders, 'trace': trace, 'history': history(c, 'incident', iid),
                'is_fmd': i['disease'] == FMD, 'can_check': me['level'] == 'district' and not mine}

    @route('/dvs/incidents/<int:iid>/ack', ['POST'], ['district'])
    def ack_case(c, me, iid):
        i, t = the_case(c, me, iid, True)
        if i['acked_at']:
            raise Stop(f"Already acknowledged by {i['acker']}", 409)
        c.execute("UPDATE dvs_incidents SET acked_by=%s, acker=%s, acked_at=%s WHERE id=%s", (me['user_id'], me['label'], utcnow(), iid))
        log(c, me, 'incident', iid, 'Acknowledged by the district')
        tell(c, me, staff_at(c, [], t['id']), 'dvs_case', f"{i['ref']} acknowledged", f"{me['label']} has your report.")
        if i['disease'] in URGENT:
            tell(c, me, staff_at(c, [t['province_id']]), 'dvs_case', f"{i['disease']} suspected: {t['name']}, {t['district']}",
                 f"{i['ref']}: {i['sick']} sick, {i['deaths']} dead. The district is investigating.")
        return {'ok': True}

    @route('/dvs/incidents/<int:iid>/form', ['POST'], ['field', 'district'])
    def submit_form(c, me, iid):
        d = body()
        i, t = the_case(c, me, iid, True)
        if i['closed_at']:
            raise Stop('This case is closed', 409)
        if i['form_status'] in ('submitted', 'validated'):
            raise Stop('The form is already with the validator', 409)

        def picks(k):
            v = d.get(k) or []
            return [str(x)[:60] for x in v][:12] if isinstance(v, list) else []

        form = {'sex': text(d.get('sex'), size=20), 'age_group': text(d.get('age_group'), size=30),
                'humans_affected': whole(d.get('humans_affected'), 'People affected', 0, 10000),
                'census': whole(d.get('census'), 'Animals at the locality', 1),
                'signs': text(d.get('signs'), 'Clinical signs', 600), 'post_mortem': text(d.get('post_mortem'), size=600),
                'diagnosis': text(d.get('diagnosis'), 'Diagnosis', 100), 'basis': picks('basis'), 'source': picks('source'),
                'samples': picks('samples'), 'sample_count': whole(d.get('sample_count'), 'Samples taken', 0, 5000),
                'first_case_on': clean(day(d.get('first_case_on'), 'First case date')),
                'investigated_on': clean(day(d.get('investigated_on'), 'Investigation date')),
                'interventions': picks('interventions'), 'treated': whole(d.get('treated'), 'Animals treated or destroyed'),
                'outbreak_status': d.get('outbreak_status') if d.get('outbreak_status') in ('Continuing', 'Ended') else 'Continuing',
                'narrative': text(d.get('narrative'), 'The narrative report' if i['disease'] == FMD else None, 3000)}
        sick, deaths = whole(d.get('sick'), 'Total sick', 0, 5000), whole(d.get('deaths'), 'Total dead', 0, 5000)
        if not sick + deaths:
            raise Stop('Enter how many animals are sick or dead')
        if sick > form['census'] or deaths > form['census']:
            raise Stop("Cases can't be more than the animals at the locality")
        if not form['basis']:
            raise Stop('Tick what the diagnosis is based on')
        if not form['first_case_on'] <= form['investigated_on'] <= today().isoformat():
            raise Stop('Check the dates: first case, then investigation, not in the future')
        form.update(sick=sick, deaths=deaths, species=i['species'])
        rev, now, raw = i['form_revision'] + 1, utcnow(), json.dumps(form)
        c.execute("""UPDATE dvs_incidents SET form=%s, form_revision=%s, form_status='submitted', form_by=%s, form_author=%s, form_at=%s,
                       form_reason=NULL, sick=%s, deaths=%s WHERE id=%s""", (raw, rev, me['user_id'], me['label'], now, sick, deaths, iid))
        c.execute("INSERT INTO dvs_revisions (entity, entity_id, revision, data, author, at) VALUES ('incident',%s,%s,%s,%s,%s)", (iid, rev, raw, me['label'], now))
        log(c, me, 'incident', iid, 'Form 002 sent' if rev == 1 else f'Form 002 corrected (version {rev})',
            f"{sick} sick, {deaths} dead. " + ('Within the deadline' if now <= i['form_due_at'] else 'After the deadline'))
        tell(c, me, staff_at(c, [t['district_id']]), 'dvs_case', f"Form 002 ready: {i['ref']}", f"{i['disease']} at {t['name']}.")
        return {'ok': True, 'revision': rev}

    @route('/dvs/incidents/<int:iid>/check', ['POST'], ['district'])
    def check_form(c, me, iid):
        d = body()
        i, t = the_case(c, me, iid, True)
        if i['form_status'] != 'submitted':
            raise Stop('There is no form waiting to be checked', 409)
        if d.get('revision') != i['form_revision']:
            raise Stop('A newer version of the form has arrived. Open it again.', 409)
        if i['form_by'] == me['user_id']:
            raise Stop('Someone else must validate a form you filled in', 403)
        if d.get('action') == 'validate':
            c.execute("UPDATE dvs_incidents SET form_status='validated', validated_by=%s, validator=%s, validated_at=%s WHERE id=%s",
                      (me['user_id'], me['label'], utcnow(), iid))
            log(c, me, 'incident', iid, 'Form 002 validated')
            tell(c, me, staff_at(c, [t['province_id']]), 'dvs_case', f"{i['ref']} validated: {i['disease']}",
                 f"{i['sick']} sick, {i['deaths']} dead at {t['name']}, {t['district']}.")
        elif d.get('action') == 'send_back':
            reason = text(d.get('reason'), 'A reason', 400)
            c.execute("UPDATE dvs_incidents SET form_status='returned', form_reason=%s WHERE id=%s", (reason, iid))
            log(c, me, 'incident', iid, 'Form 002 sent back', reason)
            tell(c, me, staff_at(c, [], t['id']), 'dvs_case', f"Fix form 002: {i['ref']}", reason)
        else:
            raise Stop('Choose validate or send back')
        return {'ok': True}

    @route('/dvs/incidents/<int:iid>/followup', ['POST'], ['field', 'district'])
    def followup(c, me, iid):
        """New running totals after a visit. Totals so far, not additions."""
        d = body()
        i, _ = the_case(c, me, iid, True)
        if i['closed_at']:
            raise Stop('This case is closed', 409)
        sick, deaths = whole(d.get('sick'), 'Total sick', 0, 5000), whole(d.get('deaths'), 'Total dead', 0, 5000)
        if not sick + deaths:
            raise Stop('Enter how many animals are sick or dead')
        note = text(d.get('note'), 'What you found', 400)
        c.execute("UPDATE dvs_incidents SET sick=%s, deaths=%s WHERE id=%s", (sick, deaths, iid))
        log(c, me, 'incident', iid, 'Follow-up visit', f"Sick {i['sick']} → {sick}, dead {i['deaths']} → {deaths}. {note}")
        return {'ok': True}

    @route('/dvs/incidents/<int:iid>/lab', ['POST'], ['district'])
    def lab(c, me, iid):
        d = body()
        i, _ = the_case(c, me, iid, True)
        if i['closed_at']:
            raise Stop('This case is closed', 409)
        s = d.get('status')
        if (i['lab_status'], s) not in (('none', 'sent'), ('sent', 'positive'), ('sent', 'negative')):
            raise Stop('Record the samples as sent first, then the result')
        ref = text(d.get('lab_ref'), 'The laboratory reference', 60)
        note = text(d.get('note'))
        c.execute("UPDATE dvs_incidents SET lab_status=%s, lab_ref=%s, lab_at=%s, lab_note=%s WHERE id=%s", (s, ref, utcnow(), note, iid))
        log(c, me, 'incident', iid, {'sent': 'Samples sent to the laboratory', 'positive': 'Laboratory result: positive',
                                     'negative': 'Laboratory result: negative'}[s], f"{ref}. {note or ''}")
        return {'ok': True}

    @route('/dvs/incidents/<int:iid>/close', ['POST'], ['district'])
    def close_case(c, me, iid):
        d = body()
        i, t = the_case(c, me, iid, True)
        if i['closed_at']:
            raise Stop('This case is already closed', 409)
        if i['form_status'] != 'validated':
            raise Stop('Validate form 002 before closing the case')
        c.execute(f"SELECT o.ref FROM dvs_orders o WHERE o.incident_id=%s AND {ACTIVE_ORDER}", (iid, today(), today()))
        o = c.fetchone()
        if o:
            raise Stop(f"Order {o['ref']} is still in force. Lift it first.")
        outcome = text(d.get('outcome'), 'The outcome', 400)
        c.execute("UPDATE dvs_incidents SET closed_at=%s, closed_by=%s, outcome=%s WHERE id=%s", (utcnow(), me['user_id'], outcome, iid))
        log(c, me, 'incident', iid, 'Case closed', outcome)
        tell(c, me, staff_at(c, [], t['id']), 'dvs_case', f"{i['ref']} closed", outcome)
        return {'ok': True}

    # ── orders, form 009 ──
    @route('/dvs/orders')
    def orders(c, me):
        d_ids = list(scope_districts(c, me))
        if not d_ids:
            return []
        args = list(d_ids)
        extra = ''
        if me['level'] == 'field':
            extra = " AND (o.tank_id IS NULL OR o.tank_id IN (SELECT tank_id FROM dvs_coverage WHERE posting_id=%s))"
            args.append(me['id'])
        c.execute(f"""SELECT o.*, d.name district, p.name province, t.name tank, i.ref case_ref, i.disease FROM dvs_orders o
                        JOIN dvs_units d ON d.id=o.district_id JOIN dvs_units p ON p.id=d.parent_id
                        LEFT JOIN dvs_tanks t ON t.id=o.tank_id LEFT JOIN dvs_incidents i ON i.id=o.incident_id
                       WHERE o.district_id IN ({marks(d_ids)}){extra} ORDER BY o.status, o.signed_at DESC LIMIT 200""", args)
        rows = c.fetchall()
        for o in rows:
            o['in_force'] = o['status'] == 'active' and o['starts_on'] <= today() and (not o['ends_on'] or o['ends_on'] >= today())
            for k in ('signed_by', 'lifted_by') + (('responsible', 'contact') if me['level'] == 'national' else ()):
                o.pop(k)
        return rows

    @route('/dvs/orders', ['POST'], ['district', 'province'])
    def sign_order(c, me):
        d = body()
        if not me['can_sign_orders']:
            raise Stop('Your posting does not include signing quarantine orders', 403)
        if d.get('confirm') is not True:
            raise Stop('Confirm that you are signing this order')
        t = the_tank(c, me, d.get('tank_id'))
        c.execute("SELECT id FROM dvs_tanks WHERE id=%s FOR UPDATE", (t['id'],))
        case_id = d.get('incident_id') or None
        if case_id:
            i, _ = the_case(c, me, case_id)
            if i['tank_id'] != t['id'] or i['closed_at']:
                raise Stop('That case is closed or belongs to another dip tank')
        c.execute(f"SELECT o.ref FROM dvs_orders o WHERE o.tank_id=%s AND {ACTIVE_ORDER}", (t['id'], today(), today()))
        o = c.fetchone()
        if o:
            raise Stop(f"Order {o['ref']} is already in force at {t['name']}", 409)
        starts, ends = day(d.get('starts_on'), 'Start date'), day(d.get('ends_on'), 'End date', False)
        if starts < today() or (ends and ends < starts):
            raise Stop('Check the order dates')
        species = d.get('species') if d.get('species') in SPECIES else 'Cattle'
        now = utcnow()
        c.execute("""INSERT INTO dvs_orders (incident_id, district_id, tank_id, property_name, responsible, contact, land, species, animals,
                       problem, conditions, stops_dipping, starts_on, ends_on, signed_by, signer, designation, station, signed_at)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (case_id, t['district_id'], t['id'], text(d.get('property_name'), 'The property', 160), text(d.get('responsible'), 'The responsible person', 160),
                   text(d.get('contact'), size=60), text(d.get('land'), 'The land covered', 160), species, whole(d.get('animals'), 'Animals covered', 1),
                   text(d.get('problem'), 'The problem', 200), text(d.get('conditions'), 'The conditions', 2000), bool(d.get('stops_dipping', True)),
                   starts, ends, me['user_id'], me['full_name'], me['post'], me['station'], now))
        oid = c.lastrowid
        ref = f"Q-{now + ZW:%y}-{oid:04d}"
        c.execute("UPDATE dvs_orders SET ref=%s WHERE id=%s", (ref, oid))
        log(c, me, 'order', oid, 'Signed')
        if case_id:
            log(c, me, 'incident', case_id, f'Quarantine order {ref} signed', f"{t['name']}, {d.get('animals')} {species.lower()}")
        tell(c, me, staff_at(c, [t['district_id'], t['province_id']], t['id']), 'dvs_order', f"Quarantine order {ref}: {t['name']}",
             'Movement requests from this dip tank are now stopped.')
        return {'id': oid, 'ref': ref}, 201

    @route('/dvs/orders/<int:oid>/lift', ['POST'], ['district', 'province'])
    def lift_order(c, me, oid):
        o = lock(c, 'dvs_orders', oid)
        if o['district_id'] not in scope_districts(c, me):
            raise Stop('Not found', 404)
        if not me['can_sign_orders']:
            raise Stop('Your posting does not include lifting quarantine orders', 403)
        if o['status'] != 'active':
            raise Stop('This order was already lifted', 409)
        reason = text(body().get('reason'), 'A reason', 400)
        c.execute("UPDATE dvs_orders SET status='lifted', lifted_by=%s, lifter=%s, lifted_at=%s, lift_reason=%s WHERE id=%s",
                  (me['user_id'], me['label'], utcnow(), reason, oid))
        log(c, me, 'order', oid, 'Lifted', reason)
        if o['incident_id']:
            log(c, me, 'incident', o['incident_id'], f"Quarantine order {o['ref']} lifted", reason)
        tell(c, me, staff_at(c, [o['district_id']], o['tank_id']), 'dvs_order', f"Order {o['ref']} lifted", reason)
        return {'ok': True}

    # ── movement permits ──
    def permit_rows(c, me):
        names = list(scope_districts(c, me).values())
        if not names:
            return []
        c.execute(f"""SELECT mp.*, a.name animal_name, a.species, a.tag_id, a.brand_id, u.full_name owner_name, u.phone owner_phone, v.full_name vet_name
                        FROM movement_permits mp JOIN animals a ON a.id=mp.animal_id JOIN users u ON u.id=mp.owner_id
                        LEFT JOIN users v ON v.id=mp.vet_id
                       WHERE TRIM(mp.from_district) IN ({marks(names)}) AND %s=(u.avatar_seed<=>%s) AND (mp.status='pending' OR mp.created_at>NOW()-INTERVAL 60 DAY)
                       ORDER BY mp.status='pending' DESC, mp.created_at DESC LIMIT 200""", [*names, bool(me['is_demo']), DEMO_MARKER])
        return c.fetchall()

    @route('/dvs/permits', levels=['district', 'province'])
    def permits(c, me):
        out = []
        for p in permit_rows(c, me):
            checks, rv = permit_checks(c, p) if p['status'] == 'pending' else ([], {})
            p.pop('vet_signature_path', None)
            state = p['status']
            if state == 'pending':
                state = ('held' if rv.get('held') else 'stopped' if any(x['state'] == 'stop' for x in checks)
                         else 'checks' if any(x['state'] == 'pending' for x in checks) else 'ready')
            out.append({**p, 'state': state, 'checks': checks, 'review': rv, 'history': history(c, 'permit', p['id'])})
        tanks = [{'id': t['id'], 'name': t['name'], 'district': t['district']} for t in tanks_in_scope(c, me)]
        return {'permits': out, 'tanks': tanks, 'can_sign': bool(me['permit_rank'])}

    @route('/dvs/permits/<int:pid>/review', ['POST'], ['district', 'province'])
    def review_permit(c, me, pid):
        d = body()
        p = lock(c, 'movement_permits', pid)
        if not handles(c, me, p):
            raise Stop('Not found', 404)
        if p['status'] != 'pending':
            raise Stop('This request is already decided', 409)
        c.execute("INSERT IGNORE INTO dvs_permit_reviews (permit_id) VALUES (%s)", (pid,))
        act = d.get('action')
        if act == 'origin':
            t = the_tank(c, me, d.get('tank_id'))
            if t['district'].lower() != p['from_district'].strip().lower():
                raise Stop(f"{t['name']} is not in {p['from_district']}")
            purpose = d.get('purpose')
            if purpose not in ('breeding', 'slaughter', 'sale', 'grazing', 'other'):
                raise Stop('Choose the reason for the movement')
            c.execute("UPDATE dvs_permit_reviews SET origin_tank_id=%s, purpose=%s, cull_confirmed=FALSE, inspection=NULL WHERE permit_id=%s", (t['id'], purpose, pid))
            log(c, me, 'permit', pid, 'Origin recorded', f"{t['name']}, for {purpose}")
        elif act == 'inspect':
            on = recent(d.get('inspected_on'), 'The inspection date')
            res = d.get('result')
            if res not in ('pass', 'fail'):
                raise Stop('Choose passed or failed')
            note = text(d.get('note'), 'A reason' if res == 'fail' else None)
            c.execute("UPDATE dvs_permit_reviews SET inspection=%s, inspected_on=%s, inspector=%s, inspection_note=%s, cull_confirmed=%s WHERE permit_id=%s",
                      (res, on, me['label'], note, bool(d.get('cull_confirmed')), pid))
            log(c, me, 'permit', pid, f"Inspection {'passed' if res == 'pass' else 'failed'}", note)
        elif act == 'hold':
            reason = text(d.get('reason'), 'A reason', 400)
            c.execute("UPDATE dvs_permit_reviews SET held=TRUE, hold_reason=%s, held_by=%s, held_at=%s WHERE permit_id=%s", (reason, me['label'], utcnow(), pid))
            log(c, me, 'permit', pid, 'Put on hold', reason)
            create_notification(c, p['owner_id'], 'permit_held', 'Movement permit on hold', f"{me['station']}: {reason}"[:300],
                                related_user_id=me['user_id'], animal_id=p['animal_id'])
        elif act == 'release':
            c.execute("UPDATE dvs_permit_reviews SET held=FALSE, hold_reason=NULL WHERE permit_id=%s", (pid,))
            log(c, me, 'permit', pid, 'Hold removed', text(d.get('reason'), 'A reason', 400))
        else:
            raise Stop('Unknown action')
        return {'ok': True}

    # ── registered farms: the vet's overview, limited to the posting's area ──
    def farm_rows(c, me, farm_id=None):
        where, args = farm_area(c, me)
        if farm_id:
            where, args = where + ' AND u.id=%s', [*args, farm_id]
        c.execute(f"""SELECT u.id, u.full_name owner, u.phone, u.org_name farm, u.province, u.district, u.verification_status, u.created_at,
                             COUNT(a.id) animals, COALESCE(SUM(a.species='Cattle'),0) cattle
                        FROM users u LEFT JOIN animals a ON a.owner_id=u.id
                       WHERE u.role='Farmer' AND u.account_status='active' AND {where}
                       GROUP BY u.id ORDER BY u.province, u.district, u.org_name, u.full_name""", args)
        rows = c.fetchall()
        if not rows:
            return []
        ids = [r['id'] for r in rows]
        c.execute(f"""SELECT a.owner_id, MAX(h.event_date) last FROM health_events h JOIN animals a ON a.id=h.animal_id
                       WHERE a.owner_id IN ({marks(ids)}) GROUP BY a.owner_id""", ids)
        last = {r['owner_id']: r['last'] for r in c.fetchall()}
        c.execute(f"SELECT owner_id, COUNT(*) n FROM movement_permits WHERE status='pending' AND owner_id IN ({marks(ids)}) GROUP BY owner_id", ids)
        waiting = {r['owner_id']: r['n'] for r in c.fetchall()}
        for r in rows:
            r.update(cattle=int(r['cattle']), last_record=last.get(r['id']), permits_waiting=waiting.get(r['id'], 0),
                     farm=r['farm'] or ('Farm' if me['level'] == 'national' else r['owner']))
            if me['level'] == 'national':      # owners stay with the offices that deal with them
                r['owner'] = r['phone'] = None
        return rows

    @route('/dvs/farms')
    def farms(c, me):
        national = me['level'] == 'national'
        rows = farm_rows(c, me)
        week = datetime.datetime.now() - datetime.timedelta(days=7)
        where, args = farm_area(c, me)

        permits = []
        for p in permit_rows(c, me):
            if p['status'] != 'pending':
                continue
            checks, rv = permit_checks(c, p)
            stop = next((x for x in checks if x['state'] == 'stop'), None)
            wait = next((x for x in checks if x['state'] == 'pending'), None)
            permits.append({**{k: p[k] for k in ('id', 'species', 'from_district', 'to_district', 'period_days', 'created_at', 'other_count', 'other_description',
                                                 'bulls', 'cows', 'oxen', 'steers', 'calves', 'goats', 'sheep', 'pigs')},
                            'owner_id': None if national else p['owner_id'], 'owner': None if national else p['owner_name'], 'phone': None if national else p['owner_phone'],
                            'state': 'held' if rv.get('held') else 'stopped' if stop else 'checks' if wait else 'ready',
                            'why': rv.get('hold_reason') if rv.get('held') else (stop or wait or {}).get('detail')})

        c.execute(f"""SELECT s.id, s.seller_id, s.created_at, s.buyer_name, s.buyer_destination, a.name animal, a.species, a.tag_id, a.brand_id,
                             u.full_name seller, u.phone, u.org_name farm, u.district, u.province
                        FROM sale_clearances s JOIN animals a ON a.id=s.animal_id JOIN users u ON u.id=s.seller_id
                       WHERE s.status='pending' AND s.vet_officer_signature_path IS NULL AND {where} ORDER BY s.created_at""", args)
        clearances = c.fetchall()
        if national:
            for r in clearances:
                r['seller'] = r['phone'] = r['seller_id'] = None

        area, area_args = farm_area(c, me, 'co')
        c.execute(f"""SELECT v.id, v.reason, v.preferred_date, v.status, v.vet_id, v.requested_by, v.created_at, co.name cooperative, co.district, co.province,
                             co.dip_tank_location, u.full_name requester
                        FROM cooperative_vet_requests v JOIN cooperatives co ON co.id=v.cooperative_id JOIN users u ON u.id=v.requested_by
                       WHERE (v.status='open' OR (v.status='claimed' AND v.vet_id=%s)) AND {area} ORDER BY v.preferred_date IS NULL, v.preferred_date""", [me['user_id'], *area_args])
        visits = [{**r, 'mine': r['vet_id'] == me['user_id'], **({'requester': None, 'requested_by': None} if national else {})} for r in c.fetchall()]

        c.execute("SELECT o.id, o.disease_name, o.district, o.province, o.details, o.affected_farms, o.animals_at_risk, o.verified_status, o.created_at, r.full_name reporter"
                  " FROM outbreaks o JOIN users r ON r.id=o.reported_by WHERE o.status='active' AND o.verified_status IN ('pending','verified')"
                  + ' AND %s=(r.avatar_seed<=>%s)' + ('' if national else ' AND o.province=%s') + ' ORDER BY o.created_at DESC',
                  [bool(me['is_demo']), DEMO_MARKER, *([] if national else [next(u['name'] for u in me['chain'] if u['kind'] == 'province')])])
        outbreaks = c.fetchall()

        groups = {}
        for r in rows:
            g_ = groups.setdefault(r['province' if me['level'] == 'national' else 'district'] or 'Not given', {'farms': 0, 'animals': 0, 'recording': 0, 'permits': 0})
            g_['farms'] += 1
            g_['animals'] += r['animals']
            g_['recording'] += bool(r['last_record'] and r['last_record'] >= week)
        for p in permits:
            name = p['from_district'].strip()
            if national:
                c.execute("SELECT p.name FROM dvs_units d JOIN dvs_units p ON p.id=d.parent_id WHERE d.kind='district' AND d.name=%s AND d.is_demo=%s", (name, bool(me['is_demo'])))
                name = (c.fetchone() or {}).get('name')
            if name in groups:
                groups[name]['permits'] += 1
        return {'farms': rows, 'permits': permits, 'clearances': clearances, 'visits': visits, 'outbreaks': outbreaks,
                'groups': [{'name': n, **v} for n, v in groups.items()],
                'totals': {'farms': len(rows), 'animals': sum(r['animals'] for r in rows), 'recording': sum(v['recording'] for v in groups.values())}}

    @route('/dvs/farms/<int:farm_id>')
    def farm(c, me, farm_id):
        rows = farm_rows(c, me, farm_id)
        if not rows:
            raise Stop('That farm is not in your area', 404)
        c.execute("SELECT id, name, species, breed, tag_id, brand_id, birth_date, current_weight FROM animals WHERE owner_id=%s ORDER BY species, name", (farm_id,))
        animals = c.fetchall()
        c.execute("""SELECT h.id, h.animal_id, a.name animal, h.event_type, h.notes, h.event_date, h.next_due_date FROM health_events h JOIN animals a ON a.id=h.animal_id
                      WHERE a.owner_id=%s ORDER BY h.event_date DESC, h.id DESC LIMIT 300""", (farm_id,))
        events = c.fetchall()
        for a in animals:
            own = [e for e in events if e['animal_id'] == a['id']]
            a['last_event'] = own[0] if own else None
            a['due'] = next((e['next_due_date'] for e in own if e['next_due_date']), None)
        c.execute("""SELECT id, status, permit_number, from_district, to_district, period_days, created_at, species_note, bulls, cows, oxen, steers, calves, goats, sheep, pigs,
                             other_count, other_description FROM (SELECT mp.*, a.species species_note FROM movement_permits mp JOIN animals a ON a.id=mp.animal_id
                             WHERE mp.owner_id=%s) x ORDER BY created_at DESC LIMIT 30""", (farm_id,))
        return {'farm': rows[0], 'animals': animals, 'events': events[:12], 'permits': [{**p, 'species': p.pop('species_note')} for p in c.fetchall()]}

    @route('/dvs/broadcast', ['POST'])
    def broadcast(c, me):
        """A message to every registered farmer in the officer's area, or one part of it."""
        d = body()
        message, title = text(d.get('message'), 'A message', 300), text(d.get('title'), size=120) or f"Message from {me['station']}"
        where, args = farm_area(c, me)
        part = text(d.get('part'), size=60)
        if part:
            where, args = where + f" AND u.{'province' if me['level'] == 'national' else 'district'}=%s", [*args, part]
        c.execute(f"SELECT u.id FROM users u WHERE u.role='Farmer' AND u.account_status='active' AND {where}", args)
        ids = [r['id'] for r in c.fetchall()]
        if not ids:
            raise Stop('There are no registered farmers there')
        for u in ids:
            create_notification(c, u, 'broadcast', title, message, related_user_id=me['user_id'])
        log(c, me, 'broadcast', me['unit_id'], f'Message sent to {len(ids)} farmers', f'{title}: {message}')
        return {'sent': len(ids)}

    # ── movement rules ──
    @route('/dvs/rules')
    def rules(c, me):
        c.execute("SELECT * FROM dvs_rules WHERE is_demo=%s ORDER BY id", (bool(me['is_demo']),))
        rows = c.fetchall()
        for r in rows:
            r['active'] = bool(r['active'])
            r['history'] = history(c, 'rule', r['id'])
        return rows

    @route('/dvs/rules/<int:rid>', ['POST'], ['national'])
    def set_rule(c, me, rid):
        d = body()
        r = lock(c, 'dvs_rules', rid)
        if bool(r['is_demo']) != bool(me['is_demo']):
            raise Stop('Not found', 404)
        if not isinstance(d.get('active'), bool):
            raise Stop('Say whether the rule is on or off')
        reason = text(d.get('reason'), 'The directive or reason', 300)
        c.execute("UPDATE dvs_rules SET active=%s, starts_on=%s WHERE id=%s", (d['active'], today() if d['active'] else r['starts_on'], rid))
        log(c, me, 'rule', rid, 'Switched on' if d['active'] else 'Switched off', reason)
        c.execute("SELECT id FROM dvs_units WHERE kind IN ('province','district') AND is_demo=%s", (bool(me['is_demo']),))
        tell(c, me, staff_at(c, [u['id'] for u in c.fetchall()]), 'dvs_rule', f"Movement rule {'on' if d['active'] else 'off'}: {r['title']}", reason)
        return {'ok': True}

    # ── vaccination, form 005 ──
    @route('/dvs/vaccination')
    def vaccination(c, me):
        tanks = {t['id']: t for t in tanks_in_scope(c, me)}
        out = []
        if not tanks:
            return out
        ids = list(tanks)
        c.execute("SELECT * FROM dvs_campaigns WHERE is_demo=%s ORDER BY starts_on DESC", (bool(me['is_demo']),))
        for camp in c.fetchall():
            c.execute(f"""SELECT ct.tank_id, ct.target, COALESCE(SUM(v.vaccinated),0) done, COALESCE(SUM(v.doses_wasted),0) wasted,
                                 COALESCE(SUM(v.id IS NOT NULL AND v.validated_at IS NULL),0) waiting, MAX(v.done_on) last_on
                            FROM dvs_campaign_tanks ct LEFT JOIN dvs_vaccinations v ON v.campaign_id=ct.campaign_id AND v.tank_id=ct.tank_id
                           WHERE ct.campaign_id=%s AND ct.tank_id IN ({marks(ids)}) GROUP BY ct.tank_id, ct.target""", (camp['id'], *ids))
            rows = c.fetchall()
            if not rows:
                continue
            for r in rows:
                t = tanks[r['tank_id']]
                r.update(tank=t['name'], ahmc=t['ahmc'], district=t['district'], province=t['province'],
                         done=int(r['done']), wasted=int(r['wasted']), waiting=int(r['waiting']))
            c.execute(f"""SELECT v.id, v.tank_id, v.done_on, v.vaccinated, v.doses_used, v.doses_wasted, v.batch, v.expiry, v.team_supervisor,
                                 v.recorder, v.recorded_by, v.validator, v.validated_at FROM dvs_vaccinations v
                           WHERE v.campaign_id=%s AND v.tank_id IN ({marks(ids)}) ORDER BY v.validated_at IS NOT NULL, v.done_on DESC LIMIT 60""", (camp['id'], *ids))
            recs = c.fetchall()
            for r in recs:
                r['tank'] = tanks[r['tank_id']]['name']
                r['mine'] = r.pop('recorded_by') == me['user_id']
            target, done = sum(r['target'] for r in rows), sum(r['done'] for r in rows)
            out.append({**camp, 'target': target, 'done': done, 'coverage': round(100 * done / target) if target else None,
                        'wasted': sum(r['wasted'] for r in rows), 'rows': sorted(rows, key=lambda r: r['done'] / max(r['target'], 1)), 'records': recs})
        return out

    @route('/dvs/vaccination/<int:cid>', ['POST'], ['field'])
    def add_vaccination(c, me, cid):
        d = body()
        k = key(d.get('client_key'))
        t = the_tank(c, me, d.get('tank_id'))
        c.execute("SELECT * FROM dvs_campaign_tanks WHERE campaign_id=%s AND tank_id=%s FOR UPDATE", (cid, t['id']))
        plan = c.fetchone()
        if not plan:
            raise Stop('This dip tank is not in that campaign', 404)
        if once(c, 'dvs_vaccinations', k, me):
            return {'duplicate': True}
        c.execute("SELECT COALESCE(SUM(vaccinated),0) n FROM dvs_vaccinations WHERE campaign_id=%s AND tank_id=%s", (cid, t['id']))
        left = plan['target'] - int(c.fetchone()['n'])
        n = whole(d.get('vaccinated'), 'Animals vaccinated', 1)
        if n > left:
            raise Stop(f'Only {left} animals are left to vaccinate at this tank')
        used = whole(d.get('doses_used'), 'Doses used', n)
        on, expiry = recent(d.get('done_on'), 'The date'), day(d.get('expiry'), 'Vaccine expiry date')
        if expiry < on:
            raise Stop('This vaccine had expired on that date')
        c.execute("""INSERT INTO dvs_vaccinations (client_key, campaign_id, tank_id, done_on, vaccinated, doses_used, doses_wasted, batch, expiry,
                       team_supervisor, recorded_by, recorder, at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (k, cid, t['id'], on, n, used, whole(d.get('doses_wasted'), 'Doses wasted'), text(d.get('batch'), 'Batch number', 40), expiry,
                   text(d.get('team_supervisor'), 'Team supervisor', 120), me['user_id'], me['label'], utcnow()))
        return {'ok': True}, 201

    @route('/dvs/vaccination/records/<int:vid>/validate', ['POST'], ['district'])
    def validate_vaccination(c, me, vid):
        v = lock(c, 'dvs_vaccinations', vid)
        the_tank(c, me, v['tank_id'])
        if v['validated_at']:
            raise Stop('Already validated', 409)
        if v['recorded_by'] == me['user_id']:
            raise Stop('Someone else must validate your record', 403)
        c.execute("UPDATE dvs_vaccinations SET validated_by=%s, validator=%s, validated_at=%s WHERE id=%s", (me['user_id'], me['label'], utcnow(), vid))
        return {'ok': True}

    # ── questions down, answers up ──
    @route('/dvs/queries')
    def queries(c, me):
        c.execute("""SELECT q.*, f.name from_unit, t.name to_unit, t.kind to_kind FROM dvs_queries q JOIN dvs_units f ON f.id=q.from_unit_id
                       JOIN dvs_units t ON t.id=q.to_unit_id WHERE q.from_unit_id=%s OR q.to_unit_id=%s
                      ORDER BY q.replied_at IS NOT NULL, q.asked_at DESC LIMIT 100""", (me['unit_id'], me['unit_id']))
        rows = c.fetchall()
        for q in rows:
            q['to_me'] = q['to_unit_id'] == me['unit_id']
            q.pop('asked_by')
        below = {'national': "kind IN ('province','district')", 'province': "kind='district' AND parent_id=%s",
                 'district': "kind='ahmc' AND parent_id=%s", 'field': '1=0'}[me['level']]
        c.execute(f"SELECT id, kind, name FROM dvs_units WHERE is_demo=%s AND {below} ORDER BY kind='district', name", (bool(me['is_demo']), *([me['unit_id']] if '%s' in below else [])))
        return {'queries': rows, 'units': c.fetchall()}

    @route('/dvs/queries', ['POST'], ['district', 'province', 'national'])
    def ask(c, me):
        d = body()
        uid = whole(d.get('unit_id'), 'Office', 1, 10**9)
        c.execute("SELECT id, kind, name, parent_id FROM dvs_units WHERE id=%s AND is_demo=%s", (uid, bool(me['is_demo'])))
        u = c.fetchone()
        if not u or uid == me['unit_id'] or not (me['level'] == 'national' or u['parent_id'] == me['unit_id']):
            raise Stop('Choose an office under yours')
        subject, msg = text(d.get('subject'), 'A subject', 160), text(d.get('message'), 'A question', 600)
        c.execute("INSERT INTO dvs_queries (from_unit_id, to_unit_id, asked_by, asker, subject, message, asked_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                  (me['unit_id'], uid, me['user_id'], me['label'], subject, msg, utcnow()))
        tell(c, me, staff_at(c, [uid]), 'dvs_query', f"Question: {subject}", msg)
        return {'ok': True}, 201

    @route('/dvs/queries/<int:qid>/reply', ['POST'])
    def reply(c, me, qid):
        q = lock(c, 'dvs_queries', qid)
        if q['to_unit_id'] != me['unit_id']:
            raise Stop('Not found', 404)
        if q['replied_at']:
            raise Stop('This was already answered', 409)
        msg = text(body().get('reply'), 'An answer', 600)
        c.execute("UPDATE dvs_queries SET reply=%s, replier=%s, replied_at=%s WHERE id=%s", (msg, me['label'], utcnow(), qid))
        tell(c, me, staff_at(c, [q['from_unit_id']]), 'dvs_query', f"Answer: {q['subject']}", msg)
        return {'ok': True}

    # ── state of animal health report ──
    @route('/dvs/report')
    def report(c, me):
        """Follows the headings of the DVS weekly highlights: health, quarantine, vaccination, chemicals, returns."""
        end = day(request.args.get('end') or today().isoformat(), 'End date')
        days = whole(request.args.get('days') or 7, 'Days', 1, 92)
        start, stop = end - datetime.timedelta(days=days - 1), end + datetime.timedelta(days=1)
        unit_id = request.args.get('unit') and whole(request.args['unit'], 'Area', 1, 10**9)
        tanks = tank_figures(c, tanks_in_scope(c, me, unit_id=unit_id), month_of(today()))
        if not tanks:
            raise Stop('That area is not under your posting', 404)
        ids, m = [t['id'] for t in tanks], marks(tanks)
        split = {'national': 'province', 'province': 'district'}.get(me['level'], 'ahmc')
        c.execute(f"""SELECT tank_id, COUNT(*) n, SUM(cattle_dipped) dipped FROM dvs_sessions WHERE status<>'cancelled' AND held_on>=%s
                         AND held_on<%s AND tank_id IN ({m}) GROUP BY tank_id""", (start, stop, *ids))
        dip = {r['tank_id']: r for r in c.fetchall()}
        places = {}
        for t in tanks:
            p = places.setdefault(t[split], {'name': t[split], 'tanks': 0, 'sessions': 0, 'dipped': 0, 'low_chemical': 0, 'returns_in': 0, 'returns_validated': 0})
            p['tanks'] += 1
            p['sessions'] += int(dip.get(t['id'], {}).get('n') or 0)
            p['dipped'] += int(dip.get(t['id'], {}).get('dipped') or 0)
            p['low_chemical'] += t['low_chemical']
            p['returns_in'] += t['last_return'] in ('submitted', 'validated')
            p['returns_validated'] += t['last_return'] == 'validated'
        d_ids = sorted({t['district_id'] for t in tanks})
        c.execute(f"""SELECT o.ref, o.animals, o.species, o.problem, o.starts_on, o.ends_on, t.name tank, d.name district, p.name province
                        FROM dvs_orders o JOIN dvs_units d ON d.id=o.district_id JOIN dvs_units p ON p.id=d.parent_id
                        LEFT JOIN dvs_tanks t ON t.id=o.tank_id WHERE {ACTIVE_ORDER} AND o.district_id IN ({marks(d_ids)}) ORDER BY o.starts_on DESC""",
                  (today(), today(), *d_ids))
        in_force = c.fetchall()
        names = sorted({t['district'] for t in tanks})
        c.execute(f"""SELECT SUM(status='issued' AND issued_at>=%s AND issued_at<%s) issued, SUM(status='pending') pending,
                             SUM(status='pending' AND EXISTS (SELECT 1 FROM dvs_permit_reviews r WHERE r.permit_id=movement_permits.id AND r.held)) held
                        FROM movement_permits WHERE TRIM(from_district) IN ({marks(names)}) AND %s=(owner_id IN (SELECT id FROM users WHERE avatar_seed=%s))""",
                  (start, stop, *names, bool(me['is_demo']), DEMO_MARKER))
        moves = {k: int(v or 0) for k, v in c.fetchone().items()}
        c.execute(f"""SELECT cp.disease, cp.target_pct, SUM(x.target) target, SUM(x.done) done FROM dvs_campaigns cp JOIN
                        (SELECT ct.campaign_id, ct.tank_id, ct.target, COALESCE(SUM(v.vaccinated),0) done FROM dvs_campaign_tanks ct
                           LEFT JOIN dvs_vaccinations v ON v.campaign_id=ct.campaign_id AND v.tank_id=ct.tank_id AND v.done_on<%s
                          WHERE ct.tank_id IN ({m}) GROUP BY ct.campaign_id, ct.tank_id, ct.target) x ON x.campaign_id=cp.id
                       WHERE cp.starts_on<%s GROUP BY cp.id, cp.disease, cp.target_pct""", (stop, *ids, stop))
        vacc = [{'disease': v['disease'], 'target_pct': v['target_pct'], 'target': int(v['target']), 'done': int(v['done']),
                 'coverage': round(100 * int(v['done']) / int(v['target'])) if v['target'] else None} for v in c.fetchall()]
        return {'title': 'State of animal health', 'area': me['station'], 'split': split, 'start': start, 'end': end, 'as_at': utcnow(),
                'demo': any(t['is_demo'] for t in tanks), 'last_month': months_back(month_of(today()), 1),
                'diseases': disease_table(c, ids, start, stop), 'orders': in_force, 'movement': moves, 'vaccination': vacc,
                'places': list(places.values()), 'prepared_by': me['label']}
