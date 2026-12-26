#!/usr/bin/env python
"""Demo data for the DVS workspace (dvs.py). Every figure and person is made up.

    python seed_dvs_demo.py            # rebuild the DVS demo data, dated up to today
    python seed_dvs_demo.py --purge    # remove it

Run seed_demo_data.py first (it makes the demo farmers and the Masvingo vet).
Province and district names are real places; dip tanks, officers, animals, cases and
orders are not. Rows carry is_demo, or hang off a row that does, so --purge can't
touch real records. Run it again shortly before a demonstration: dates follow today.

Refuses to run with PFUMA_ENV=production unless --allow-production is given.
"""
import argparse
import datetime
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dvs  # noqa: E402
from seed_demo_data import DEMO_MARKER, DEMO_PASSWORD, check_phone_clash, connect, insert_user, phone  # noqa: E402

D = datetime.timedelta
AREAS = {
    'Manicaland': 'Buhera Chimanimani Chipinge Makoni Mutare Mutasa Nyanga',
    'Mashonaland Central': 'Bindura Guruve Mazowe Mbire Mount_Darwin Muzarabani Rushinga Shamva',
    'Mashonaland East': 'Chikomba Goromonzi Hwedza Marondera Mudzi Murehwa Mutoko Seke Uzumba-Maramba-Pfungwe',
    'Mashonaland West': 'Chegutu Hurungwe Kariba Makonde Mhondoro-Ngezi Sanyati Zvimba',
    'Masvingo': 'Bikita Chiredzi Chivi Gutu Masvingo Mwenezi Zaka',
    'Matabeleland North': 'Binga Bubi Hwange Lupane Nkayi Tsholotsho Umguza',
    'Matabeleland South': 'Beitbridge Bulilima Gwanda Insiza Mangwe Matobo Umzingwane',
    'Midlands': 'Chirumhanzu Gokwe_North Gokwe_South Gweru Kwekwe Mberengwa Shurugwi Zvishavane',
}
TREES = ['Marula', 'Mopani', 'Baobab', 'Musasa', 'Mutondo', 'Muhacha', 'Mukwa', 'Mupfura', 'Mutamba', 'Munhondo', 'Muzhanje', 'Mukute',
         'Muonde', 'Musekesa', 'Mutohwe', 'Mubvamaropa', 'Mutsviri', 'Mususu', 'Muunga', 'Mushuma', 'Munyii', 'Mutufu', 'Mupangara', 'Muuyu']
FIRST = ['Tendai', 'Rudo', 'Farai', 'Chipo', 'Tapiwa', 'Nyasha', 'Kudzai', 'Themba', 'Memory', 'Blessing', 'Simba', 'Loveness', 'Tatenda', 'Hlengani', 'Tsakani']
LAST = ['Chauke', 'Moyo', 'Hove', 'Baloyi', 'Shumba', 'Mlambo', 'Zhou', 'Sithole', 'Gumbo', 'Maluleke', 'Dube', 'Marima', 'Mhlanga', 'Chirove']
FIELD, DISTRICT, DIRECTOR = '0782210801', '0782210802', '0782219901'
PERMIT_NOTE = 'Demo data (DVS)'
FARM_PHONES = '07822209'       # demo farms made here, on top of those from seed_demo_data.py
FARMS = [                      # owner, farm, district, cattle, goats
    ('Hlengani Baloyi', 'Baloyi Homestead', 'Chiredzi', 14, 9), ('Tsakani Maluleke', 'Maluleke Cattle', 'Chiredzi', 22, 0),
    ('Rudo Sithole', 'Sithole Family Farm', 'Chiredzi', 9, 12), ('Tapiwa Mlambo', 'Mlambo Livestock', 'Chiredzi', 17, 6),
    ('Memory Chirove', 'Chirove Plot', 'Chiredzi', 6, 15), ('Blessing Mhlanga', 'Mhlanga Ranch', 'Chiredzi', 31, 0),
    ('Themba Dube', 'Dube Homestead', 'Chiredzi', 11, 8), ('Nyasha Marima', 'Marima Farm', 'Zaka', 13, 5),
    ('Kudzai Shumba', 'Shumba Family Farm', 'Zaka', 8, 10), ('Simba Zhou', 'Zhou Livestock', 'Bikita', 16, 4),
    ('Loveness Gumbo', 'Gumbo Homestead', 'Chivi', 10, 14), ('Tatenda Hove', 'Hove Cattle', 'Mwenezi', 27, 7),
    ('Chipo Moyo', 'Moyo Family Farm', 'Gutu', 12, 6)]
SIGNS = {
    dvs.FMD: 'Lame, drooling, mouth blisters', 'Theileriosis (January disease)': 'Swollen lymph nodes, fever, difficult breathing',
    'Lumpy skin disease': 'Skin lumps, fever, off feed', 'Anthrax': 'Sudden death, blood from the nose',
    'Heartwater': 'Nervous signs, high-stepping walk', 'Babesiosis (redwater)': 'Red urine, pale gums, weak',
    'Anaplasmosis (gall sickness)': 'Yellow gums, constipated, weak', 'Blackleg': 'Lame, swollen muscle, crackling under the skin'}


def purge(c):
    tank = "SELECT id FROM dvs_tanks WHERE is_demo"
    for entity, table in (('incident', 'dvs_incidents'), ('return', 'dvs_returns')):
        for t in ('dvs_log', 'dvs_revisions'):
            c.execute(f"DELETE FROM {t} WHERE entity=%s AND entity_id IN (SELECT id FROM {table} WHERE tank_id IN ({tank}))", (entity,))
    c.execute(f"DELETE FROM dvs_log WHERE entity='order' AND entity_id IN (SELECT id FROM dvs_orders WHERE is_demo OR tank_id IN ({tank}))")
    c.execute("DELETE FROM dvs_log WHERE entity='rule' AND entity_id IN (SELECT id FROM dvs_rules WHERE is_demo)")
    c.execute("DELETE FROM dvs_log WHERE entity='permit' AND entity_id IN (SELECT id FROM movement_permits WHERE special_instructions=%s)", (PERMIT_NOTE,))
    c.execute("DELETE FROM movement_permits WHERE special_instructions=%s", (PERMIT_NOTE,))
    c.execute(f"DELETE FROM dvs_orders WHERE is_demo OR tank_id IN ({tank})")
    c.execute(f"DELETE r FROM dvs_session_rows r JOIN dvs_sessions s ON s.id=r.session_id WHERE s.tank_id IN ({tank})")
    for t in ('dvs_sessions', 'dvs_herd_moves', 'dvs_chemical', 'dvs_returns', 'dvs_incidents', 'dvs_vaccinations', 'dvs_cards', 'dvs_coverage'):
        c.execute(f"DELETE FROM {t} WHERE tank_id IN ({tank})")
    c.execute("DELETE FROM dvs_queries WHERE to_unit_id IN (SELECT id FROM dvs_units WHERE is_demo)")
    for t in ('dvs_campaigns', 'dvs_rules', 'dvs_postings', 'dvs_tanks', 'dvs_units'):
        c.execute(f"DELETE FROM {t} WHERE is_demo")
    # Their animals, records, permits, clearances and groups go with them (ON DELETE CASCADE).
    c.execute("DELETE FROM users WHERE role='Farmer' AND phone LIKE %s AND avatar_seed=%s", (FARM_PHONES + '%', DEMO_MARKER))
    c.execute("DELETE FROM users WHERE phone IN (%s,%s,%s) AND avatar_seed=%s", (FIELD, DISTRICT, DIRECTOR, DEMO_MARKER))


def share(rng, total, caps):
    """Split total over caps without passing any cap."""
    out = list(caps)
    while sum(out) > total:
        i = rng.randrange(len(out))
        if out[i]:
            out[i] -= 1
    return out


def seed(c, rng):
    today, now = dvs.today(), dvs.utcnow()
    this = dvs.month_of(today)
    first = dvs.month_span(dvs.months_back(this, 6))[0]

    def unit(kind, name, parent):
        c.execute("INSERT INTO dvs_units (kind, name, parent_id, is_demo) VALUES (%s,%s,%s,TRUE)", (kind, name, parent))
        return c.lastrowid

    head = unit('national', 'Zimbabwe', None)
    prov, dist, ahmc, tanks = {}, {}, {}, []
    for p, names in AREAS.items():
        prov[p] = unit('province', p, head)
        for d in (x.replace('_', ' ') for x in names.split()):
            dist[d] = unit('district', d, prov[p])
            pool = TREES[:6] if d == 'Chiredzi' else rng.sample(TREES[6:], 6)
            for n in (1, 2):
                centre = ahmc[(d, n)] = unit('ahmc', f'{d} Centre {n}', dist[d])
                for k in range(3):
                    name = pool[(n - 1) * 3 + k]
                    base = rng.randint(180, 620)
                    zone = ('Vaccination' if d in ('Chiredzi', 'Mwenezi', 'Beitbridge', 'Hwange', 'Binga') else
                            'Surveillance' if d in ('Zaka', 'Bikita', 'Chipinge', 'Gwanda', 'Tsholotsho', 'Mbire') else 'Free')
                    t = dict(name=name, d=d, p=p, base=base, owners=max(8, base // 11), goats=rng.randint(60, 300), sheep=rng.randint(0, 60),
                             zone=zone, per=round(base / 130, 1), low=rng.random() < .09, centre=n)
                    if d == 'Chiredzi':
                        t.update(base=rng.randint(110, 190), owners=rng.randint(11, 14), low=name == 'Baobab', per=1.0)
                    c.execute("""INSERT INTO dvs_tanks (ahmc_id, name, brand_code, ward, fmd_zone, sector, product, base_cattle, goats, sheep, stock_owners, is_demo)
                                 VALUES (%s,%s,%s,%s,%s,%s,'Amitraz 12.5%% (demo)',%s,%s,%s,%s,TRUE)""",
                              (centre, name, f'{d[:2].upper()}{n}{k + 1}X', str(rng.randint(1, 30)), zone, rng.choice(['Communal'] * 4 + ['A1']),
                               t['base'], t['goats'], t['sheep'], t['owners']))
                    t['id'] = c.lastrowid
                    tanks.append(t)

    # ── people ──
    c.execute("SELECT id, full_name FROM users WHERE phone=%s AND role='Veterinarian'", (phone('Veterinarian', 8, 1),))
    pvo = c.fetchone()
    if not pvo:
        sys.exit('Run seed_demo_data.py first: the Masvingo demo vet is missing')
    check_phone_clash(c, [FIELD, DISTRICT, DIRECTOR])
    people = {}
    for k, name, ph, org, pr, di, tier in (
            ('field', 'Farai Chauke', FIELD, 'DVS Chiredzi Centre 1', 'Masvingo', 'Chiredzi', 'field'),
            ('district', 'Dr Rumbidzai Hove', DISTRICT, 'DVS Chiredzi District', 'Masvingo', 'Chiredzi', 'field'),
            ('national', 'Dr Tendekai Marange', DIRECTOR, 'DVS Head Office', 'Harare', 'Harare Urban', 'national')):
        people[k] = insert_user(c, full_name=name, phone=ph, role='Veterinarian', org_name=org, province=pr, district=di, officer_tier=tier)
        # On a public server, give these accounts a password that isn't written in the repository.
        if os.environ.get('PFUMA_DVS_DEMO_PASSWORD'):
            import bcrypt
            c.execute("UPDATE users SET password_hash=%s WHERE id=%s",
                      (bcrypt.hashpw(os.environ['PFUMA_DVS_DEMO_PASSWORD'].encode(), bcrypt.gensalt()).decode(), people[k]))
    people['province'] = pvo['id']
    label = {}
    for k, uid, u, post, rank, orders in (
            ('field', people['field'], ahmc[('Chiredzi', 1)], 'Veterinary Extension Officer', None, False),
            ('district', people['district'], dist['Chiredzi'], 'District Veterinary Officer', 'GVO', True),
            ('province', people['province'], prov['Masvingo'], 'Provincial Veterinary Officer', 'GVO', True),
            ('national', people['national'], head, 'Chief Director', None, False)):
        c.execute("INSERT INTO dvs_postings (user_id, unit_id, post, permit_rank, can_sign_orders, starts_on, is_demo) VALUES (%s,%s,%s,%s,%s,%s,TRUE)",
                  (uid, u, post, rank, orders, first))
        if k == 'field':
            c.executemany("INSERT INTO dvs_coverage (posting_id, tank_id) VALUES (%s,%s)",
                          [(c.lastrowid, t['id']) for t in tanks if t['d'] == 'Chiredzi' and t['name'] != 'Muhacha'])
    label['field'] = 'Farai Chauke, Veterinary Extension Officer, Chiredzi Centre 1'
    label['district'] = 'Dr Rumbidzai Hove, District Veterinary Officer, Chiredzi district'
    label['province'] = f"{pvo['full_name']}, Provincial Veterinary Officer, Masvingo province"
    label['national'] = 'Dr Tendekai Marange, Chief Director, DVS head office'

    def officer(t):
        return label['field'] if t['d'] == 'Chiredzi' and t['name'] != 'Muhacha' else f"Demo officer, Veterinary Extension Officer, {t['d']} Centre {t['centre']}"

    def boss(t):
        return label['district'] if t['d'] == 'Chiredzi' else f"Demo vet, District Veterinary Officer, {t['d']} district"

    # ── herd changes, sessions, chemical ──
    moves, chem, sessions = [], [], []
    for t in tanks:
        marula = t['d'] == 'Chiredzi' and t['name'] == 'Marula'
        herd, n = t['base'], 0
        for m in range(6, -1, -1):
            a, b = dvs.month_span(dvs.months_back(this, m))
            last = min(b, today) - D(days=1)
            if last < a:
                continue
            if marula and m == 0:
                plan = [('birth', 3), ('moved_out', 2), ('death_disease', 1), ('slaughter', 2)]
            elif marula and m == 1:      # end the month on 122
                gap = 122 - herd
                plan = [('birth' if gap > 0 else 'moved_out', abs(gap))] if gap else []
            else:
                plan = [('birth', rng.randint(1, 1 + t['base'] // 60))]
                plan += [(k, rng.randint(1, 3)) for k, chance in (('moved_in', .3), ('moved_out', .4), ('death_disease', .3), ('death_starvation', .08), ('slaughter', .5)) if rng.random() < chance]
            for kind, head_n in plan:
                on = a + D(days=rng.randint(0, (last - a).days))
                moves.append((t['id'], on, kind, head_n, dvs.MOVES[kind] * head_n, datetime.datetime.combine(on, datetime.time(9))))
                herd += dvs.MOVES[kind] * head_n
        t['now'] = herd
        t['goats_now'] = t['goats']
        stock = round(t['per'] * rng.uniform(4, 7), 1)
        chem.append((t['id'], first - D(days=1), 'opening', stock))
        days = [today - D(days=k) for k in range(rng.randint(1, 13), (today - first).days, 14)]
        if marula:
            days = [today - D(days=7), today - D(days=14)] + [x for x in (today - D(days=k) for k in range(30, 400, 14)) if x >= first]
            days = [x for x in days if x >= first]
        for on in sorted(days):
            # Keep the stock above zero, except that "low" tanks stop being resupplied at the end.
            if stock < t['per'] * 2 and not (t['low'] and (today - on).days < 40):
                got = round(t['per'] * rng.uniform(5, 8), 1)
                chem.append((t['id'], on - D(days=1), 'received', got)); stock = round(stock + got, 1)
            if stock < t['per']:
                sessions.append((t, on, 'cancelled', 'No dip chemical', 0, 0, 0)); continue
            if rng.random() < .04 and not marula:
                sessions.append((t, on, 'cancelled', rng.choice(['Dip tank being repaired', 'No water']), 0, 0, 0)); continue
            stock = round(stock - t['per'], 1); chem.append((t['id'], on, 'used', -t['per']))
            n = int(herd * rng.uniform(.52, .9))
            if marula:
                n = {7: 100, 14: 104}.get((today - on).days, n)
            sessions.append((t, on, 'complete', None, n, int(t['goats'] * rng.uniform(.2, .6)), int(t['sheep'] * rng.uniform(.1, .5))))
        if marula:                        # 5 L in hand, 4 L delivered, 2 L used this month
            month_start = dvs.month_span(this)[0]
            chem = [x for x in chem if x[0] != t['id']]
            chem.append((t['id'], first - D(days=1), 'opening', 5 + sum(1 for s in sessions if s[0] is t and s[1] < month_start)))
            chem += [(t['id'], s[1], 'used', -1.0) for s in sessions if s[0] is t]
            chem.append((t['id'], today - D(days=min(8, today.day - 1)), 'received', 4))
    c.executemany("INSERT INTO dvs_herd_moves (tank_id, moved_on, kind, head, delta, at) VALUES (%s,%s,%s,%s,%s,%s)", moves)
    c.executemany("INSERT INTO dvs_chemical (tank_id, on_date, kind, litres) VALUES (%s,%s,%s,%s)", chem)

    # Stock cards for the Chiredzi tanks (the ones the field officer opens).
    cards = {}
    for t in tanks:
        if t['d'] != 'Chiredzi':
            continue
        k, fixed = t['owners'], 12
        caps = [fixed] + [1] * (k - 1)
        while sum(caps) < t['now']:
            caps[rng.randrange(1, k)] += 1
        numbers = [12] + [x for x in range(1, k + 1) if x != 12][:k - 1]
        names = rng.sample([f'{a} {b}' for a in FIRST for b in LAST], k)
        rows = []
        for no, n, who in zip(numbers, caps, names):
            goats = rng.randint(0, 14)
            c.execute("INSERT INTO dvs_cards (tank_id, card_no, owner_name, village, cattle, goats, sheep) VALUES (%s,%s,%s,%s,%s,%s,0)",
                      (t['id'], f'{no:03d}', who, f"Village {rng.randint(1, 9)}", n, goats))
            rows.append((c.lastrowid, n, goats))
        cards[t['id']] = rows
        c.execute("UPDATE dvs_tanks SET goats=%s, sheep=0 WHERE id=%s", (sum(r[2] for r in rows), t['id']))

    batch, lines = [], []
    for t, on, status, why, n, goats, sheep in sessions:
        key = f"demo-{t['id']}-{on:%Y%m%d}"
        rows = cards.get(t['id'])
        if rows and status == 'complete':
            n = min(n, sum(r[1] for r in rows))
            got, g_got = share(rng, n, [r[1] for r in rows]), [rng.randint(0, r[2]) for r in rows]
            lines += [(key, r[0], r[1], x, x, y, 0, None if x else 'Did not come') for r, x, y in zip(rows, got, g_got)]
            goats, sheep, seen = sum(g_got), 0, sum(1 for x, y in zip(got, g_got) if x + y)
        else:
            seen = int(t['owners'] * .7) if n else 0
        at = datetime.datetime.combine(on, datetime.time(9)) + D(minutes=rng.randint(0, 90))
        batch.append((key, t['id'], on, status, why, seen, n, n, goats, sheep, round(n * .1, 2), officer(t), at, at + D(minutes=rng.choice([0, 0, 1, 40, 190]))))
    c.executemany("""INSERT INTO dvs_sessions (client_key, tank_id, held_on, status, reason, owners_seen, cattle_brought, cattle_dipped, goats_dipped,
                       sheep_dipped, fees_usd, recorder, saved_at, received_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", batch)
    c.execute("SELECT id, client_key, tank_id, held_on FROM dvs_sessions WHERE client_key LIKE 'demo-%'")
    found = c.fetchall()
    ids = {r['client_key']: r['id'] for r in found}
    c.executemany("INSERT INTO dvs_session_rows (session_id, card_id, registered, brought, dipped, goats, sheep, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                  [(ids[x[0]], *x[1:]) for x in lines])

    # ── form 001 returns: older months validated, last month still coming in ──
    c.execute(dvs.TANK_SQL + " WHERE t.is_demo")
    full = {r['id']: r for r in c.fetchall()}
    out, last_month = [], dvs.months_back(this, 1)
    for m in range(6, 0, -1):
        month = dvs.months_back(this, m)
        end = dvs.month_span(month)[1]
        for t in tanks:
            data = json.dumps(dvs.compute_return(c, full[t['id']], month))
            sent = datetime.datetime.combine(end + D(days=rng.randint(0, 5)), datetime.time(8, rng.randint(0, 59)))
            sent = min(sent, now)
            status, reason = 'validated', None
            if month == last_month:
                x = rng.random()
                status = 'validated' if x < .7 else 'submitted' if x < .87 else 'returned' if x < .9 else 'missing'
                if t['d'] == 'Chiredzi':
                    status = {'Marula': 'validated', 'Mopani': 'submitted', 'Baobab': 'returned', 'Musasa': 'submitted', 'Mutondo': 'missing'}.get(t['name'], 'validated')
            if status == 'missing':
                continue
            if status == 'returned':
                reason = 'Dip chemical used looks low for the number of sessions. Check the stock book and send again.'
            ok = status == 'validated'
            mine = people['field'] if officer(t) == label['field'] else None
            out.append((t['id'], month, status, data, mine, officer(t), sent, people['district'] if ok and t['d'] == 'Chiredzi' else None,
                        boss(t) if ok else None, min(sent + D(days=1), now) if ok else None, reason))
    c.executemany("""INSERT INTO dvs_returns (tank_id, month, status, data, compiled_by, compiler, submitted_at, validated_by, validator, validated_at, return_reason)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", out)
    c.execute("SELECT r.* FROM dvs_returns r JOIN dvs_tanks t ON t.id=r.tank_id WHERE t.is_demo")
    trail, revs = [], []
    for r in c.fetchall():
        revs.append(('return', r['id'], 1, r['data'], r['compiler'], r['submitted_at']))
        trail.append(('return', r['id'], 'Signed and sent', None, r['compiler'], r['submitted_at']))
        if r['status'] == 'validated':
            trail.append(('return', r['id'], 'Validated', None, r['validator'], r['validated_at']))
        if r['status'] == 'returned':
            trail.append(('return', r['id'], 'Sent back for correction', r['return_reason'], boss(next(t for t in tanks if t['id'] == r['tank_id'])),
                          min(r['submitted_at'] + D(days=1), now)))

    # ── disease cases ──
    by = {(t['d'], t['name']): t for t in tanks}
    outside = [t for t in tanks if t['d'] != 'Chiredzi']
    gutu = next(t for t in tanks if t['d'] == 'Gutu')
    common = ['Theileriosis (January disease)'] * 6 + ['Heartwater'] * 3 + ['Babesiosis (redwater)'] * 3 + ['Anaplasmosis (gall sickness)'] * 2 + ['Lumpy skin disease'] * 3 + ['Blackleg', 'Anthrax']
    plan = [(rng.choice(outside), rng.choice(common), rng.randint(15, 175), 'closed') for _ in range(95)]
    plan += [(rng.choice(outside), rng.choice(common), rng.randint(0, 12), rng.choice(['validated', 'validated', 'submitted', 'due'])) for _ in range(20)]
    plan += [(gutu, dvs.FMD, 5, 'validated'),
             (by['Chiredzi', 'Baobab'], 'Theileriosis (January disease)', 2, 'submitted'),
             (by['Chiredzi', 'Mopani'], 'Heartwater', 4, 'returned'),
             (by['Chiredzi', 'Mutondo'], 'Babesiosis (redwater)', 11, 'validated'),
             (by['Chiredzi', 'Musasa'], 'Theileriosis (January disease)', 48, 'closed'),
             (by['Chiredzi', 'Mopani'], 'Lumpy skin disease', 90, 'closed')]
    for n, (t, disease, ago, state) in enumerate(plan):
        seen = now - D(days=ago, minutes=rng.randint(60, 400))
        got = min(seen + D(minutes=rng.choice([1, 2, 22, 75, 240])), now)
        urgent = disease in dvs.URGENT
        due = seen + (D(hours=24) if urgent else D(days=7))
        sick, dead = rng.randint(1, 6), rng.choice([0, 0, 0, 1, 1, 2])
        acked = min(got + D(minutes=rng.randint(4, 180)), now) if ago or state != 'due' else None
        done = state in ('submitted', 'validated', 'closed', 'returned')
        form_at = min(seen + (D(hours=rng.randint(5, 23)) if urgent else D(days=rng.randint(1, 5))), now) if done else None
        ok_at = min(form_at + D(hours=rng.randint(1, 20)), now) if state in ('validated', 'closed') else None
        day = (seen + dvs.ZW).date()
        form = {'sex': 'Both', 'age_group': 'Adult', 'humans_affected': 0, 'census': t['now'], 'signs': SIGNS[disease], 'post_mortem': None,
                'diagnosis': disease, 'basis': ['Clinical signs'], 'source': ['Vectors'] if disease != dvs.FMD else ['Illegal movement'],
                'samples': ['Blood/serum'], 'sample_count': 10 if disease == dvs.FMD else 2, 'first_case_on': day.isoformat(),
                'investigated_on': (form_at + dvs.ZW).date().isoformat() if form_at else None, 'interventions': ['Treatment'] if disease != dvs.FMD else ['Quarantine'],
                'treated': sick if disease != dvs.FMD else 0, 'outbreak_status': 'Ended' if state == 'closed' else 'Continuing',
                'narrative': f'Demo narrative. {sick} cattle seen at {t["name"]}. Owners told to keep the herds apart and report new cases.',
                'sick': sick, 'deaths': dead, 'species': 'Cattle'}
        status = {'closed': 'validated'}.get(state, state)
        mine = people['field'] if officer(t) == label['field'] else None
        why = 'The date of the first case and the number of samples do not agree with the stock card. Please check.' if state == 'returned' else None
        closed = min(ok_at + D(days=rng.randint(2, 9)), now) if state == 'closed' else None
        lab = 'sent' if disease == dvs.FMD else rng.choice(['none', 'none', 'positive']) if ok_at else 'none'
        c.execute("""INSERT INTO dvs_incidents (client_key, tank_id, species, disease, signs, sick, deaths, reported_by, reporter, saved_at, received_at,
                       acker, acked_at, form_status, form_due_at, form, form_revision, form_by, form_author, form_at, form_reason, validator, validated_at,
                       lab_status, lab_ref, lab_at, closed_at, outcome) VALUES (%s,%s,'Cattle',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  (f"demo-case-{n:04d}-{t['id']}", t['id'], disease, SIGNS[disease], sick, dead, mine, officer(t), seen, got, boss(t) if acked else None, acked,
                   status, due, json.dumps(form) if done else None, 1 if done else 0, mine if done else None, officer(t) if done else None, form_at, why,
                   boss(t) if ok_at else None, ok_at, lab, f'DEMO-LAB-{n:03d}' if lab != 'none' else None, ok_at if lab != 'none' else None, closed,
                   'No new cases after follow-up visits' if closed else None))
        iid = c.lastrowid
        c.execute("UPDATE dvs_incidents SET ref=%s WHERE id=%s", (f'C-{seen + dvs.ZW:%y}-{iid:04d}', iid))
        for when, what, detail, who in ((seen, 'Reported from the field', f'{sick} sick, {dead} dead. {SIGNS[disease]}', officer(t)), (got, 'Received by PFUMA', None, officer(t)),
                                        (acked, 'Acknowledged by the district', None, boss(t)), (form_at, 'Form 002 sent', None, officer(t)),
                                        (form_at and why and min(form_at + D(hours=3), now), 'Form 002 sent back', why, boss(t)),
                                        (ok_at, 'Form 002 validated', None, boss(t)), (closed, 'Case closed', 'No new cases after follow-up visits', boss(t))):
            if when:
                trail.append(('incident', iid, what, detail, who, when))
        if done:
            revs.append(('incident', iid, 1, json.dumps(form), officer(t), form_at))
        if t is gutu and disease == dvs.FMD:
            signed = ok_at
            c.execute("""INSERT INTO dvs_orders (incident_id, district_id, tank_id, property_name, responsible, contact, land, animals, problem, conditions, starts_on,
                           signer, designation, station, signed_at, is_demo) VALUES (%s,%s,%s,%s,'Demo dip committee','(demo)','All grazing used by this dip tank',%s,
                           'Suspected foot-and-mouth disease','No cloven-hoofed animals in or out. No dipping. Report new cases the same day.',%s,
                           'Demo vet','District Veterinary Officer','Gutu district',%s,TRUE)""",
                      (iid, dist['Gutu'], t['id'], f"{t['name']} communal dip tank", t['now'], (signed + dvs.ZW).date(), signed))
            oid = c.lastrowid
            ref = f'Q-{signed + dvs.ZW:%y}-{oid:04d}'
            c.execute("UPDATE dvs_orders SET ref=%s WHERE id=%s", (ref, oid))
            trail += [('order', oid, 'Signed', None, boss(t), signed), ('incident', iid, f'Quarantine order {ref} signed', None, boss(t), signed)]

    # ── rules, movement requests ──
    for code, title, detail, source in (
            ('breeding_stop', 'Breeding animal permits are stopped', 'Applies to breeding cows, active bulls and heifers. Culls going to slaughter are checked at inspection.',
             'The Herald, 22 November 2026, as reported. Demo setting: confirm against the DVS directive.'),
            ('inspection_needed', 'Inspection before movement', 'Animals are inspected before a permit is signed.', 'The Herald, 22 November 2026, as reported. Demo setting: confirm against the DVS directive.')):
        c.execute("INSERT INTO dvs_rules (code, title, detail, source, active, starts_on, is_demo) VALUES (%s,%s,%s,%s,TRUE,%s,TRUE)", (code, title, detail, source, today - D(days=34)))
        trail.append(('rule', c.lastrowid, 'Switched on', 'Demo setting', label['national'], now - D(days=34)))
    farmers, herds = [], farms(c, today)
    for seq in (1, 2):
        c.execute("SELECT a.id, a.owner_id FROM animals a JOIN users u ON u.id=a.owner_id WHERE u.phone=%s AND a.species='Cattle' ORDER BY a.id LIMIT 3", (phone('Farmer', 8, seq),))
        farmers += c.fetchall()
    if len(farmers) < 5:
        sys.exit('Run seed_demo_data.py first: the Masvingo demo farmers have no cattle')
    marula = by['Chiredzi', 'Marula']
    for a, cols, src, dst, how, origin, purpose in (
            (herds[0], {'other_count': 2, 'other_description': 'Heifers for breeding'}, 'Chiredzi', 'Bikita', 'Lorry, Ngundu road', marula['id'], 'breeding'),
            (herds[5], {'oxen': 4}, 'Chiredzi', 'Chivi', 'On foot, then lorry from Ngundu', None, None),
            (herds[7], {'steers': 6}, 'Zaka', 'Masvingo', 'Lorry to the abattoir', next(t['id'] for t in tanks if t['d'] == 'Zaka'), 'slaughter'),
            (herds[9], {'cows': 1}, 'Bikita', 'Masvingo', 'Lorry to the abattoir', next(t['id'] for t in tanks if t['d'] == 'Bikita'), 'slaughter'),
            (farmers[4], {'steers': 3}, 'Gutu', 'Masvingo', 'Lorry', gutu['id'], 'sale')):
        vals = {'animal_id': a['id'], 'owner_id': a['owner_id'], 'from_district': src, 'to_district': dst, 'period_days': 7, 'route_method': how, 'special_instructions': PERMIT_NOTE, **cols}
        c.execute(f"INSERT INTO movement_permits ({','.join(vals)}) VALUES ({','.join(['%s'] * len(vals))})", list(vals.values()))
        if origin:
            c.execute("INSERT INTO dvs_permit_reviews (permit_id, origin_tank_id, purpose) VALUES (%s,%s,%s)", (c.lastrowid, origin, purpose))

    # ── vaccination ──
    for disease, vaccine, where, start, span, lo, hi in (
            (dvs.FMD, 'FMD trivalent (demo)', {'Chiredzi', 'Mwenezi', 'Beitbridge', 'Hwange', 'Binga'}, 24, 45, .55, 1.0),
            ('Anthrax', 'Anthrax spore (demo)', {'Gokwe North', 'Gokwe South', 'Makonde', 'Hurungwe', 'Zaka', 'Bikita', 'Gutu'}, 70, 60, .8, 1.0)):
        c.execute("INSERT INTO dvs_campaigns (disease, vaccine, target_pct, starts_on, ends_on, is_demo) VALUES (%s,%s,90,%s,%s,TRUE)",
                  (disease, vaccine, today - D(days=start), today - D(days=start - span)))
        cid, n = c.lastrowid, 0
        for t in (x for x in tanks if x['d'] in where):
            c.execute("INSERT INTO dvs_campaign_tanks (campaign_id, tank_id, target) VALUES (%s,%s,%s)", (cid, t['id'], t['now']))
            if t['name'] in ('Mutondo',):
                continue
            left = int(t['now'] * (0.6 if t['name'] == 'Baobab' else rng.uniform(lo, hi)))
            for part in (left // 2, left - left // 2):
                n += 1
                on = today - D(days=rng.randint(2, start - 2))
                ok = not (t['d'] == 'Chiredzi' and n % 3 == 0) and rng.random() < .85
                at = datetime.datetime.combine(on, datetime.time(13))
                c.execute("""INSERT INTO dvs_vaccinations (client_key, campaign_id, tank_id, done_on, vaccinated, doses_used, doses_wasted, batch, expiry, team_supervisor,
                               recorded_by, recorder, at, validator, validated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'Demo supervisor',%s,%s,%s,%s,%s)""",
                          (f'demo-vacc-{cid}-{n:04d}', cid, t['id'], on, part, part, rng.randint(0, 6), f'DEMO-{rng.randint(100, 999)}', today + D(days=300),
                           people['field'] if officer(t) == label['field'] else None, officer(t), at, boss(t) if ok else None, min(at + D(days=1), now) if ok else None))

    # ── questions between offices ──
    for a, b, who, subj, msg, ago, reply, replier in (
            (head, prov['Masvingo'], 'national', 'Foot-and-mouth: movement out of Gutu', 'Which routes out of Gutu are covered, and who is on the roadblock?', 3,
             'The main road and the Chatsworth turn-off are covered with ZRP. No cattle have left since the order.', label['province']),
            (prov['Masvingo'], dist['Chiredzi'], 'province', 'Outstanding dipping returns', "Two of last month's returns are not in. When will they reach us?", 1, None, None),
            (dist['Chiredzi'], ahmc[('Chiredzi', 1)], 'district', 'Baobab dip chemical', 'How many sessions can Baobab still run with the chemical in hand?', 1, None, None)):
        c.execute("INSERT INTO dvs_queries (from_unit_id, to_unit_id, asked_by, asker, subject, message, asked_at, reply, replier, replied_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                  (a, b, people[who], label[who], subj, msg, now - D(days=ago, hours=3), reply, replier, now - D(days=ago - 1, hours=20) if reply else None))
    c.executemany("INSERT INTO dvs_log (entity, entity_id, action, detail, actor, at) VALUES (%s,%s,%s,%s,%s,%s)", trail)
    c.executemany("INSERT INTO dvs_revisions (entity, entity_id, revision, data, author, at) VALUES (%s,%s,%s,%s,%s,%s)", revs)
    print(f'{len(tanks)} dip tanks, {len(batch)} sessions, {len(out)} returns, {len(plan)} disease cases')


def farms(c, today):
    """Registered PFUMA farms for the demo officers' area. Returns one animal per farm.
    Own random stream, so the dip tank figures stay as they were."""
    rng, D, first = random.Random(5067), datetime.timedelta, []
    check_phone_clash(c, [f'{FARM_PHONES}{n:02d}' for n in range(1, len(FARMS) + 1)])
    names = ['Danda', 'Mazhanje', 'Bhiza', 'Chena', 'Nhema', 'Ruvara', 'Gwenzi', 'Shiri', 'Nyenyedzi', 'Mvura', 'Tsuro', 'Ziso', 'Dombo', 'Gore', 'Rusero', 'Mwedzi']
    for n, (owner, farm, d, cattle, goats) in enumerate(FARMS, 1):
        uid = insert_user(c, full_name=owner, phone=f'{FARM_PHONES}{n:02d}', role='Farmer', org_name=farm, province='Masvingo', district=d,
                          farm_size_ha=rng.randint(6, 180), species_farmed='Cattle, Goat' if goats else 'Cattle')
        ids, quiet = [], n % 4 == 0             # some farms have recorded nothing lately
        for i in range(cattle + goats):
            cow = i < cattle
            c.execute("""INSERT INTO animals (owner_id, name, species, breed, birth_date, tag_id, brand_id, current_weight, for_sale)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,FALSE)""",
                      (uid, f"{names[i % len(names)]}{'' if i < len(names) else ' ' + str(i // len(names) + 1)}", 'Cattle' if cow else 'Goat',
                       rng.choice(['Mashona', 'Tuli', 'Nguni', 'Brahman cross']) if cow else rng.choice(['Matebele', 'Boer cross']),
                       today - D(days=rng.randint(200, 2800)), f'DM-{n:02d}{i + 1:03d}', f'{farm[:2].upper()}{n}D', rng.randint(180, 520) if cow else rng.randint(18, 55)))
            ids.append(c.lastrowid)
        first.append({'id': ids[0], 'owner_id': uid})
        for a in ids[:cattle]:
            for what, note, back, due in (('Anthrax vaccination', 'Yearly dose', rng.randint(60, 420), 365), ('Dipping', 'Plunge dip', rng.randint(20, 60) if quiet else rng.randint(1, 12), None)):
                on = today - D(days=back)
                c.execute("INSERT INTO health_events (animal_id, event_type, notes, event_date, next_due_date) VALUES (%s,%s,%s,%s,%s)",
                          (a, what, note, datetime.datetime.combine(on, datetime.time(8)), on + D(days=due) if due else None))
        if n in (2, 4, 8):
            c.execute("""INSERT INTO sale_clearances (animal_id, seller_id, status, notes, dip_tank_name, buyer_name, buyer_destination, transport_mode)
                         VALUES (%s,%s,'pending','Demo data (DVS)',%s,'Demo buyer','Masvingo','vehicle')""", (ids[1], uid, 'Marula' if d == 'Chiredzi' else None))
        if n in (3, 9):
            c.execute("INSERT INTO cooperatives (name, description, province, district, dip_tank_location, created_by) VALUES (%s,'Demo data (DVS)','Masvingo',%s,%s,%s)",
                      (f'{d} Livestock Group (demo)', d, 'Mopani dip tank' if d == 'Chiredzi' else None, uid))
            c.execute("INSERT INTO cooperative_vet_requests (cooperative_id, requested_by, reason, preferred_date) VALUES (%s,%s,%s,%s)",
                      (c.lastrowid, uid, 'Pregnancy checks and dehorning for 40 cattle' if d == 'Chiredzi' else 'Lumpy skin vaccination for the whole group', today + D(days=6)))
    return first


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--purge', action='store_true')
    ap.add_argument('--allow-production', action='store_true')
    args = ap.parse_args()
    if os.environ.get('PFUMA_ENV', '').lower() == 'production' and not args.allow_production:
        sys.exit('This is the live server. Demo data was not added.')
    db = connect()
    try:
        c = db.cursor()
        dvs.ensure_schema(c)
        purge(c)
        if not args.purge:
            seed(c, random.Random(20261226))
        db.commit()
    finally:
        db.close()
    if args.purge:
        print('DVS demo data removed')
    else:
        print('\nField, district and director use PFUMA_DVS_DEMO_PASSWORD; the provincial vet keeps the shared demo password.'
              if os.environ.get('PFUMA_DVS_DEMO_PASSWORD') else f'\nPassword for all four: {DEMO_PASSWORD}')
        for who, ph in (('Field officer (Chiredzi Centre 1)', FIELD), ('District vet (Chiredzi)', DISTRICT),
                        ('Provincial vet (Masvingo)', phone('Veterinarian', 8, 1)), ('Chief Director', DIRECTOR)):
            print(f'  {who:<36}{ph}')


if __name__ == '__main__':
    main()
