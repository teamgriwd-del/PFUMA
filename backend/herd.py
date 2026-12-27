"""Group records and herd import: one job for many animals.

A farmer with 1,000 cattle can't log dipping one animal at a time. Here the job
(dipping, vaccination...) is described once and saved for every animal chosen.
Each animal still gets its own row in health_events, so passports, due dates and
follow-ups work exactly as they do for a single record.

A client_key made on the device means a retry on a bad network can't save twice.
"""
import csv
import datetime
import hashlib
import io
import json
import re

import pymysql
from flask import g, jsonify, request

import protocols

MAX_ANIMALS = 5000
KINDS = ('dipping', 'vaccination', 'treatment', 'other')
DIPPING = 'Dipping (Tick Control)'   # the name the farmer's schedule looks for

SCHEMA = """CREATE TABLE IF NOT EXISTS herd_jobs (
  id            INT AUTO_INCREMENT PRIMARY KEY,
  client_key    VARCHAR(64) NOT NULL,
  owner_id      INT NOT NULL,
  kind          VARCHAR(12) NOT NULL,      -- dipping / vaccination / treatment / other / import
  event_type    VARCHAR(200) NOT NULL,
  product       VARCHAR(100),
  batch         VARCHAR(60),
  notes         VARCHAR(500),
  event_date    DATE NOT NULL,
  next_due_date DATE NULL,
  animals       INT NOT NULL,
  body_hash     CHAR(64) NOT NULL,         -- what was sent, so a reused key with other contents is refused
  created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_herd_job (owner_id, client_key),
  FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
)"""

# The electronic number of an RFID ear tag, apart from the number printed on the
# visible tag (animals.tag_id). Tags fall off and get replaced, so an animal can
# have several over its life. `code` is text: formats differ and zeros matter.
TAGS_SCHEMA = """CREATE TABLE IF NOT EXISTS animal_eids (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  animal_id   INT NOT NULL,
  code        VARCHAR(64) NOT NULL,        -- as supplied, without spaces, upper case
  active_code VARCHAR(64) NULL,            -- same as code while it's on the animal, NULL once replaced
  fitted_on   DATE NOT NULL,
  ended_on    DATE NULL,
  end_reason  VARCHAR(160),
  added_by    INT NULL,
  created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_active_eid (active_code),  -- one tag can't be on two animals at once
  KEY idx_eid_code (code),
  FOREIGN KEY (animal_id) REFERENCES animals(id) ON DELETE CASCADE
)"""

COLUMNS = {
    'name': ('name', 'animal', 'animal name'),
    'tag': ('tag', 'ear tag', 'tag number', 'tag no', 'tag id', 'eartag', 'visual tag', 'printed tag'),
    'eid': ('eid', 'rfid', 'rfid number', 'rfid no', 'rfid tag', 'rfid ear tag', 'electronic tag', 'electronic id', 'electronic number'),
    'species': ('species', 'type', 'kind'),
    'breed': ('breed',),
    'born': ('born', 'birth date', 'date of birth', 'dob', 'birthdate'),
    'brand': ('brand', 'brand mark', 'brand id'),
    'weight': ('weight', 'weight kg', 'current weight'),
}
SPECIES = {
    'cattle': 'Cattle', 'cow': 'Cattle', 'cows': 'Cattle', 'bull': 'Cattle', 'ox': 'Cattle', 'oxen': 'Cattle',
    'heifer': 'Cattle', 'steer': 'Cattle', 'calf': 'Cattle', 'goat': 'Goat', 'goats': 'Goat',
    'sheep': 'Sheep', 'pig': 'Pig', 'pigs': 'Pig',
}


def ensure_schema(c, add_column_if_missing):
    c.execute(SCHEMA)
    c.execute(TAGS_SCHEMA)
    add_column_if_missing('health_events', 'job_id', 'job_id INT NULL, ADD INDEX idx_health_job (job_id)')
    # Which import and spreadsheet row an animal came from.
    add_column_if_missing('animals', 'import_job', 'import_job INT NULL, ADD INDEX idx_animal_import (import_job)')
    add_column_if_missing('animals', 'import_line', 'import_line INT NULL')


class Bad(Exception):
    pass


def today():
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).date()   # Zimbabwe


def _text(v, label, most):
    v = str(v or '').strip()
    if len(v) > most:
        raise Bad(f'{label} is too long ({most} characters at most).')
    return v


def _day(v, label):
    try:
        return datetime.date.fromisoformat(str(v or '').strip())
    except ValueError:
        raise Bad(f'{label} is not a valid date.')


def when(v):
    """(what to store, the day) for a date or date-and-time a person gave; (None, None) if they gave none."""
    v = str(v or '').strip()
    if not v:
        return None, None
    try:
        t = datetime.datetime.fromisoformat(v.replace('Z', '+00:00'))
    except ValueError:
        day = parse_day(v)
        return day, day
    if t.tzinfo:
        t = t.astimezone(datetime.timezone(datetime.timedelta(hours=2))).replace(tzinfo=None)
    return t, t.date()


def _key(d):
    k = str(d.get('client_key') or '').strip()
    if not 8 <= len(k) <= 64:
        raise Bad('client_key is required.')
    return k


def norm_tag(v):
    return re.sub(r'\s+', '', str(v or '')).upper()


def parse_day(v):
    v = v.strip()
    if not v:
        return None
    for f in ('%Y-%m-%d', '%d/%m/%Y', '%d-%m-%Y', '%Y/%m/%d', '%d %b %Y', '%d %B %Y'):
        try:
            return datetime.datetime.strptime(v, f).date()
        except ValueError:
            pass
    raise Bad(f'Date "{v}" not understood. Use day/month/year, for example 25/03/2023.')


def body_hash(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def parse_herd(text, default_species, have_tags):
    """Rows pasted from a spreadsheet, or a CSV file. Returns one dict per row, each with an 'error' or None."""
    text = text.lstrip('\ufeff').strip('\r\n')
    if not text.strip():
        raise Bad('There is nothing to import.')
    first = text.splitlines()[0]
    sep = max('\t;,', key=first.count)
    lines = list(csv.reader(io.StringIO(text), delimiter=sep))
    head = [re.sub(r'[^a-z ]+', ' ', h.lower()).strip() for h in lines[0]]
    head = [re.sub(r' +', ' ', h) for h in head]
    at = {}
    for col, names in COLUMNS.items():
        found = [i for i, h in enumerate(head) if h in names]
        if len(found) > 1:   # never pick one and drop the other
            raise Bad(f'Two columns mean the same thing: "{lines[0][found[0]].strip()}" and "{lines[0][found[1]].strip()}". Rename or remove one.')
        if found:
            at[col] = found[0]
    if not {'name', 'tag', 'eid'} & set(at):
        raise Bad('The first row must be headings, with at least "Name", "Ear tag" or "RFID number".')
    body = [(i, r) for i, r in enumerate(lines[1:], start=2) if any(x.strip() for x in r)]
    if not body:
        raise Bad('There are headings but no animals under them.')
    if len(body) > MAX_ANIMALS:
        raise Bad(f'That is {len(body)} rows. Import {MAX_ANIMALS} at a time.')
    seen, seen_eid, out = {}, {}, []
    for line, r in body:
        get = lambda col: r[at[col]].strip() if col in at and at[col] < len(r) else ''
        a = {'line': line, 'error': None}
        try:
            tag = _text(get('tag'), 'Ear tag', 40)
            eid = norm_tag(_text(get('eid'), 'RFID number', 64))
            if any(re.fullmatch(r'\d(\.\d+)?E\+?\d+', x, re.I) for x in (tag, eid)):
                raise Bad('The spreadsheet shortened this tag number. Format the column as Text and copy it again.')
            a['tag'], a['eid'] = tag, eid
            a['name'] = _text(get('name'), 'Name', 80) or tag or eid
            if not a['name']:
                raise Bad('Needs a name or an ear tag.')
            sp = get('species').lower()
            a['species'] = SPECIES.get(sp) if sp else default_species
            if not a['species']:
                raise Bad(f'Species "{get("species")}" not known. Use Cattle, Goat, Sheep or Pig.')
            a['breed'] = _text(get('breed'), 'Breed', 80)
            a['brand'] = _text(get('brand'), 'Brand', 40)
            born = parse_day(get('born'))
            if born and not datetime.date(1980, 1, 1) <= born <= today():
                raise Bad(f'Birth date {born:%d/%m/%Y} can\'t be right.')
            a['born'] = born.isoformat() if born else None
            w = re.sub(r'\s*kg$', '', get('weight'), flags=re.I)
            try:
                a['weight'] = round(float(w), 2) if w else 0
            except ValueError:
                raise Bad(f'Weight "{get("weight")}" is not a number.')
            if not 0 <= a['weight'] <= 2000:
                raise Bad(f'Weight {get("weight")} can\'t be right.')
            t = norm_tag(tag)
            if t:
                if t in have_tags:
                    raise Bad('This ear tag is already in your herd.')
                if t in seen:
                    raise Bad(f'Same ear tag as row {seen[t]}.')
                seen[t] = line
            if eid:
                if eid in seen_eid:
                    raise Bad(f'Same RFID number as row {seen_eid[eid]}.')
                seen_eid[eid] = line
        except Bad as ex:
            a['error'] = str(ex)
        a.setdefault('name', get('name')); a.setdefault('tag', get('tag')); a.setdefault('eid', get('eid'))
        out.append(a)
    return out


def register(app, get_db, require_auth, require_role, require_verified, close_cases, stock_images):

    def existing(c, key, digest):
        c.execute("SELECT * FROM herd_jobs WHERE owner_id=%s AND client_key=%s", (g.current_user['id'], key))
        j = c.fetchone()
        if j and digest is not None and j['body_hash'] != digest:
            raise Bad(f"An earlier version of this was already saved, for {j['animals']} animals. Close this and check the herd before saving again.")
        return j

    def view(j):
        return {**{k: j[k] for k in ('id', 'kind', 'event_type', 'product', 'batch', 'notes', 'animals')},
                'event_date': j['event_date'].isoformat(),
                'next_due_date': j['next_due_date'].isoformat() if j['next_due_date'] else None}

    def new_job(c, key, digest, kind, event_type, day, count, due=None, product=None, batch=None, notes=None):
        c.execute("""INSERT INTO herd_jobs (client_key, owner_id, kind, event_type, product, batch, notes, event_date, next_due_date, animals, body_hash)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (key, g.current_user['id'], kind, event_type, product or None, batch or None, notes or None, day, due, count, digest))
        return c.lastrowid

    def run(fn):
        """Shared handling: plain errors as 400, a repeated key as the first answer, nothing half saved."""
        db = get_db(); c = db.cursor()
        try:
            out = fn(c, request.get_json(silent=True) or {})
            db.commit()
            return out
        except Bad as ex:
            db.rollback(); return jsonify({"error": str(ex)}), 400
        except pymysql.err.IntegrityError as ex:
            db.rollback()
            if ex.args[0] == 1062:   # two copies arrived together, or a tag was registered a moment ago
                return jsonify({"error": "This was being saved already, or a tag was just registered. Try again."}), 409
            raise
        except Exception:
            db.rollback(); raise
        finally:
            db.close()

    @app.route('/herd/jobs', methods=['GET'])
    @require_auth
    @require_role('Farmer')
    def herd_jobs():
        db = get_db(); c = db.cursor()
        c.execute("SELECT * FROM herd_jobs WHERE owner_id=%s ORDER BY id DESC LIMIT 20", (g.current_user['id'],))
        out = [view(j) for j in c.fetchall()]
        db.close()
        return jsonify(out)

    @app.route('/herd/jobs', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    def herd_record():
        def go(c, d):
            key = _key(d)
            digest = body_hash({x: v for x, v in d.items() if x != 'client_key'})
            j = existing(c, key, digest)
            if j:
                return jsonify({**view(j), 'repeat': True})
            kind = d.get('kind')
            if kind not in KINDS:
                raise Bad('Choose what was done.')
            event_type = DIPPING if kind == 'dipping' else _text(d.get('event_type'), 'What was done', 200)
            if not event_type:
                raise Bad('Say what was done.')
            if kind != 'vaccination' and any(event_type.lower().startswith(v['name'].lower())
                                             for s in protocols.PROTOCOLS for v in protocols.enforceable_vaccines(s)):
                raise Bad('That name would count as a vaccination. Choose Vaccination, or start the name differently.')
            product, batch = _text(d.get('product'), 'Product', 100), _text(d.get('batch'), 'Batch number', 60)
            note = _text(d.get('notes'), 'Notes', 300)
            notes = '. '.join(x for x in (product, f'Batch {batch}' if batch else '', note) if x)   # shown on each animal
            day = _day(d.get('event_date'), 'The date')
            if day > today():
                raise Bad('The date is in the future.')
            due = _day(d.get('next_due_date'), 'The next date') if d.get('next_due_date') else None
            if due and due <= day:
                raise Bad('The next date must be after the day it was done.')
            ids = d.get('animal_ids')
            if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
                raise Bad('Choose at least one animal.')
            ids = sorted(set(ids))
            if len(ids) > MAX_ANIMALS:
                raise Bad(f'{MAX_ANIMALS} animals at a time.')

            me = g.current_user['id']
            c.execute("""SELECT a.id, a.name, a.birth_date,
                                (SELECT m.status FROM marketplace_listings m WHERE m.animal_id=a.id AND m.user_id=a.owner_id
                                  AND m.status IN ('pending_clearance','available','sold') ORDER BY m.created_at DESC LIMIT 1) AS market,
                                EXISTS(SELECT 1 FROM theft_reports t WHERE t.animal_id=a.id AND t.status='open') AS stolen
                           FROM animals a WHERE a.owner_id=%s AND a.id IN %s""", (me, ids))
            rows = c.fetchall()
            if len(rows) != len(ids):
                raise Bad('Some of these animals are not in your herd. Reload the page and choose again.')
            for why, bad in (('sold', [a['name'] for a in rows if a['market'] == 'sold']),
                             ('reported stolen', [a['name'] for a in rows if a['stolen']]),
                             ('born after this date', [a['name'] for a in rows if a['birth_date'] and a['birth_date'] > day])):
                if bad:
                    more = f' and {len(bad) - 3} more' if len(bad) > 3 else ''
                    raise Bad(f'Take these out first, they are {why}: {", ".join(bad[:3])}{more}.')

            job = new_job(c, key, digest, kind, event_type, day, len(rows), due, product, batch, note)
            c.executemany("""INSERT INTO health_events (animal_id, animal_name, event_type, notes, performed_by, event_date, next_due_date, job_id)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                          [(a['id'], a['name'], event_type, notes, me, day, due, job) for a in rows])
            c.execute("SELECT id, animal_id FROM health_events WHERE job_id=%s", (job,))
            events = {r['animal_id']: r['id'] for r in c.fetchall()}
            closed, waiting = close_cases(c, events, event_type, g.current_user) if kind == 'vaccination' else ([], [])
            j = existing(c, key, digest)
            return jsonify({**view(j), 'cases_closed': len(closed), 'awaiting_vet': len(waiting)}), 201
        return run(go)

    @app.route('/herd/import', methods=['POST'])
    @require_auth
    @require_role('Farmer')
    @require_verified
    def herd_import():
        """Without save: checks the list and says what's wrong. With save: adds the good rows."""
        def go(c, d):
            save = d.get('save') is True
            digest = body_hash(d.get('text'), d.get('species'))
            if save:
                key = _key(d)
                c.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (g.current_user['id'],))   # one import at a time
                c.fetchone()
                j = existing(c, key, digest)
                if not j:   # the same list again, after the page was closed before the answer came
                    c.execute("SELECT * FROM herd_jobs WHERE owner_id=%s AND kind='import' AND body_hash=%s", (g.current_user['id'], digest))
                    j = c.fetchone()
                if j:
                    return jsonify({'added': j['animals'], 'repeat': True})
            text = d.get('text')
            if not isinstance(text, str):
                raise Bad('There is nothing to import.')
            if len(text) > 2_000_000:
                raise Bad('That list is too big. Split it into smaller ones.')
            default = d.get('species') if d.get('species') in ('Cattle', 'Goat', 'Sheep', 'Pig') else 'Cattle'
            me = g.current_user['id']
            c.execute("SELECT tag_id FROM animals WHERE owner_id=%s AND tag_id<>''", (me,))
            try:
                rows = parse_herd(text, default, {norm_tag(r['tag_id']) for r in c.fetchall()})
            except csv.Error:
                raise Bad('This list could not be read. Save the spreadsheet as CSV and try again.')
            eids = [r['eid'] for r in rows if r.get('eid') and not r['error']]
            if eids:
                c.execute("SELECT active_code FROM animal_eids WHERE active_code IN %s", (eids,))
                taken = {r['active_code'] for r in c.fetchall()}
                for r in rows:
                    if not r['error'] and r['eid'] in taken:
                        r['error'] = 'This RFID number is already on an animal in PFUMA. If you bought it, use Claim animal.'
            good, bad = [r for r in rows if not r['error']], [r for r in rows if r['error']]
            if not save:
                return jsonify({'ready': len(good), 'untagged': sum(not (r['tag'] or r['eid']) for r in good), 'rfid': sum(bool(r['eid']) for r in good),
                                'no_birth_date': sum(not r['born'] for r in good),
                                'preview': good[:5], 'problems': bad[:200], 'problem_count': len(bad)})
            if not good:
                raise Bad('No row in this list can be added.')
            job = new_job(c, key, digest, 'import', 'Herd import', today(), len(good))
            c.executemany("""INSERT INTO animals (owner_id, name, species, breed, birth_date, tag_id, brand_id, sire_id, dam_id,
                                                  birth_weight, current_weight, image_url, for_sale, import_job, import_line)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,'','',0,%s,%s,FALSE,%s,%s)""",
                          [(me, r['name'], r['species'], r['breed'], r['born'], r['tag'], r['brand'], r['weight'],
                            stock_images.get(r['species'], stock_images['Cattle']), job, r['line']) for r in good])
            if eids:
                c.execute("SELECT id, import_line FROM animals WHERE import_job=%s", (job,))
                at = {r['import_line']: r['id'] for r in c.fetchall()}
                c.executemany("INSERT INTO animal_eids (animal_id, code, active_code, fitted_on, added_by) VALUES (%s,%s,%s,%s,%s)",
                              [(at[r['line']], r['eid'], r['eid'], today(), me) for r in good if r['eid']])
            return jsonify({'added': len(good), 'skipped': len(bad)}), 201
        return run(go)
