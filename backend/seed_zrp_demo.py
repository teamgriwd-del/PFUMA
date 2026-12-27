#!/usr/bin/env python
"""Demo data for the ZRP workspace (zrp.py). Every station, person and figure is made up.

    python seed_zrp_demo.py            # rebuild the ZRP demo data, dated up to today
    python seed_zrp_demo.py --purge    # remove it

Run seed_demo_data.py and seed_dvs_demo.py first, and this again after either of them.
Provinces and districts are real places; the police stations, officers and cases are not.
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
import zrp  # noqa: E402
from seed_demo_data import DEMO_MARKER, DEMO_PASSWORD, check_phone_clash, connect, insert_user, phone  # noqa: E402
from seed_dvs_demo import AREAS, FIRST, LAST, TREES  # noqa: E402

D = datetime.timedelta
NOTE = 'Demo data (ZRP)'
TEAM = phone('Police', 8, 1)                     # the Masvingo officer from seed_demo_data.py
LEAD, DISTRICT, PROVINCE, NATIONAL = '0782310801', '0782310802', '0782310803', '0782319901'
OTHERS = ['0782310811', '0782310812', '0782310813', '0782310814', '0782310815', '0782310816', '0782319902']
CLEARANCE, PERMIT = 'DEMO-CL-0147', 'DEMO-V27-0318'
TAGS = ['DEMO-RF-0101', 'DEMO-RF-0102', 'DEMO-RF-0977']   # the last one was changed; the old tag was DEMO-RF-0103
MONTHS = 19
VOLUME = 1                                       # the tests use fewer cases
PLACES = ['Grazing area near the river', 'Kraal, at night', 'Dip tank road', 'Along the railway', 'Village pasture', 'Near the business centre']
OUTCOMES = ['Animals returned to the owner', 'Found strayed, not stolen', 'Accused convicted', 'Not enough evidence, file closed']


def purge(c):
    demo = "SELECT id FROM zrp_units WHERE is_demo"
    c.execute("DELETE FROM theft_reports WHERE details=%s", (NOTE,))
    c.execute(f"DELETE FROM zrp_cases WHERE station_id IN ({demo})")            # animals, messages and history go with them
    for t in ('zrp_checks', 'zrp_month_ends'):
        c.execute(f"DELETE FROM {t} WHERE station_id IN ({demo})")
    c.execute(f"DELETE FROM zrp_queries WHERE to_unit_id IN ({demo})")
    c.execute("DELETE FROM sale_clearances WHERE notes=%s", (NOTE,))
    c.execute("DELETE FROM movement_permits WHERE special_instructions=%s", (NOTE,))
    c.execute("DELETE FROM animal_eids WHERE code LIKE 'DEMO-RF-%%'")
    c.execute("DELETE FROM zrp_postings WHERE is_demo")
    c.execute("DELETE FROM zrp_units WHERE is_demo")
    c.execute(f"DELETE FROM users WHERE avatar_seed=%s AND phone IN ({dvs.marks(OTHERS + [LEAD, DISTRICT, PROVINCE, NATIONAL])})",
              (DEMO_MARKER, *OTHERS, LEAD, DISTRICT, PROVINCE, NATIONAL))


def seed(c, rng):
    today, now = dvs.today(), dvs.utcnow()
    this = dvs.month_of(today)

    def unit(kind, name, parent):
        c.execute("INSERT INTO zrp_units (kind, name, parent_id, is_demo) VALUES (%s,%s,%s,TRUE)", (kind, name, parent))
        return c.lastrowid

    head, prov, dist, st, place = unit('national', 'Zimbabwe', None), {}, {}, {}, {}
    for p, names in {**AREAS, 'Bulawayo': 'Bulawayo_Central Bulawayo_West', 'Harare': 'Harare_Central Harare_South Chitungwiza'}.items():
        prov[p] = unit('province', p, head)
        for d in (x.replace('_', ' ') for x in names.split()):
            dist[d] = unit('district', d, prov[p])
            pool = {'Chiredzi': ['Marula', 'Sisal', 'Mopane Bridge', 'Lowveld East'], 'Masvingo': ['Baobab', 'Granite Hill', 'Lakeside']}.get(d) \
                or [f'{t} {w}' for t, w in zip(rng.sample(TREES[6:], 2), ('Hill', 'Drift'))]
            for n in pool:
                st[(d, n)] = unit('station', n, dist[d]); place[(d, n)] = p
    marula, baobab, sisal = st[('Chiredzi', 'Marula')], st[('Masvingo', 'Baobab')], st[('Chiredzi', 'Sisal')]

    # ── people ──
    c.execute("SELECT id, full_name FROM users WHERE phone=%s AND role='Police'", (TEAM,))
    team = c.fetchone()
    if not team:
        sys.exit('Run seed_demo_data.py first: the Masvingo demo officer is missing')
    check_phone_clash(c, [LEAD, DISTRICT, PROVINCE, NATIONAL, *OTHERS])
    coord, uid, label = 'Anti-Stock Theft Coordinator', {TEAM: team['id']}, {}
    staff = [(TEAM, team['full_name'], baobab, 'Anti-stock theft team member', 'stock_theft', False, 'Masvingo', 'Masvingo'),
             (LEAD, 'Tafadzwa Mukono', marula, 'Officer in Charge', 'command', True, 'Masvingo', 'Chiredzi'),
             (DISTRICT, 'Rejoice Chuma', dist['Chiredzi'], f'District {coord}', 'stock_theft', False, 'Masvingo', 'Chiredzi'),
             (PROVINCE, 'Lovemore Tsuro', prov['Masvingo'], f'Provincial {coord}', 'stock_theft', False, 'Masvingo', 'Masvingo'),
             (NATIONAL, 'Patience Gwara', head, f'National {coord}', 'stock_theft', False, 'Harare', 'Harare Urban'),
             (OTHERS[0], 'Munyaradzi Sango', marula, 'Anti-stock theft team member', 'stock_theft', False, 'Masvingo', 'Chiredzi'),
             (OTHERS[1], 'Tariro Ngwenya', marula, 'Anti-stock theft team member', 'stock_theft', False, 'Masvingo', 'Chiredzi'),
             (OTHERS[2], 'Brighton Zuze', baobab, 'Member in Charge', 'command', True, 'Masvingo', 'Masvingo'),
             (OTHERS[3], 'Shingai Mbizi', sisal, 'Member in Charge', 'command', True, 'Masvingo', 'Chiredzi'),
             (OTHERS[4], 'Fungai Nzou', dist['Chiredzi'], 'Officer Commanding District', 'command', False, 'Masvingo', 'Chiredzi'),
             (OTHERS[5], 'Gladys Mhofu', prov['Masvingo'], 'Officer Commanding Province', 'command', False, 'Masvingo', 'Masvingo'),
             (OTHERS[6], 'Simon Garwe', head, 'Deputy Commissioner-General, Operations', 'command', False, 'Harare', 'Harare Urban')]
    for ph, name, u, post, line, charge, pr, di in staff:
        if ph != TEAM:
            uid[ph] = insert_user(c, full_name=name, phone=ph, role='Police', org_name='Zimbabwe Republic Police (demo)', province=pr, district=di,
                                  jurisdiction_province=pr, badge_number=f'DEMO-{ph[-4:]}', officer_tier='national' if u == head else 'field')
            # On a public server, give these accounts a password that isn't written in the repository.
            secret = os.environ.get('PFUMA_ZRP_DEMO_PASSWORD') or os.environ.get('PFUMA_DVS_DEMO_PASSWORD')
            if secret:
                import bcrypt
                c.execute("UPDATE users SET password_hash=%s WHERE id=%s", (bcrypt.hashpw(secret.encode(), bcrypt.gensalt()).decode(), uid[ph]))
        c.execute("INSERT INTO zrp_postings (user_id, unit_id, post, line, in_charge, starts_on, is_demo) VALUES (%s,%s,%s,%s,%s,%s,TRUE)",
                  (uid[ph], u, post, line, charge, today - D(days=rng.randint(120, 500))))
        c.execute("SELECT kind, name FROM zrp_units WHERE id=%s", (u,))
        x = c.fetchone(); label[ph] = f"{name}, {post}, {zrp.unit_label(x['kind'], x['name'])}"[:160]

    # ── nineteen months of complaints ──
    c.execute("SELECT COALESCE(MAX(id),0) n FROM zrp_cases"); cid = c.fetchone()['n']
    first = dvs.months_back(this, MONTHS - 1)
    start = datetime.datetime.combine(dvs.month_span(first)[0], datetime.time())
    cases, animals, logs, kept = [], [], [], {}
    for (d, n), sid in st.items():
        weight = {'Harare': .4, 'Bulawayo': .4, 'Masvingo': 1.25, 'Matabeleland South': 1.2, 'Midlands': 1.1}.get(place[(d, n)], 1) * (2.2 if sid == sisal else 1)
        t, serial = start, 0
        while True:
            growth = 1.18 if d in ('Chiredzi', 'Zaka') and t > now - D(days=360) else .95 if t > now - D(days=360) else 1
            t += D(days=rng.expovariate(weight * growth * VOLUME / 13))
            if t > now - D(days=6 if sid == marula else 2):
                break
            serial += 1; cid += 1
            kind = rng.choices(['theft', 'missing', 'found'], [70, 22, 8])[0]
            sp = rng.choices(zrp.SPECIES, [58, 28, 7, 5, 2])[0]
            size = rng.randint(1, 5) if sp in ('Cattle', 'Donkey') else rng.randint(1, 9)
            age = (now - t).days
            stage, court, closed = 'investigating', None, None
            if rng.random() < .97 and age > 14:
                end = t + D(days=rng.randint(8, 110))
                if rng.random() < .3:
                    court = t + (end - t) * .6
                    if court < now:
                        stage = 'court'
                    else:
                        court = None
                if end < now:
                    stage, closed = 'closed', end
            got = rng.randint(1, size) if rng.random() < .48 and age > 3 else 0
            back = got if closed or rng.random() < .6 else 0
            slow = sid == sisal and age < 45     # the station that needs help
            if slow:
                stage, court, closed, got, back = 'investigating', None, None, 0, 0
            acted = None if slow and rng.random() < .7 or age < 40 and stage == 'investigating' and not got and rng.random() < .3 else t + D(hours=rng.randint(2, 60))
            told = None if slow or not acted else min(now, max(acted, now - D(days=rng.randint(0, 26)) if stage != 'closed' else acted))
            rep = f'{rng.choice(FIRST)} {rng.choice(LAST)} (demo)'
            num = f'{40000 + serial + sid % 7 * 500}'
            kept.setdefault(sid, []).append(dict(id=cid, rrb_no=num, cr_no=f"{serial % 60 + 1}/{t:%m/%y}" if kind == 'theft' else None, court_ref=f'CRB {serial}/{t:%y}' if court else None,
                                                 received_at=t, court_at=court, closed_at=closed, head=size, species=sp, kind=kind))
            cases.append((cid, f'seed-zrp-{cid:08d}', sid, kind, num, kept[sid][-1]['cr_no'], kept[sid][-1]['court_ref'], rep, None, rng.choice(PLACES), (t - D(days=1)).date(), t,
                          'Demo station officer', uid[TEAM] if sid == baobab and stage != 'closed' and rng.random() < .6 else uid[OTHERS[0]] if sid == marula and rng.random() < .5 else None,
                          acted, acted, told, stage, court, closed, rng.choice(OUTCOMES) if closed else None))
            animals.append((cid, sp, rng.choice(['Brown', 'Black', 'White patch', 'Mixed colours']), size, got, back, sid if got else None, t + D(days=min(age, 3)) if got else None, t + D(days=min(age, 9)) if back else None))
            logs.append((cid, 'Report received', f'{size} {sp}', 'Demo station officer', t))
            if acted:
                logs.append((cid, 'Action recorded', 'Scene visited and statement taken', 'Demo station officer', acted))
            if closed:
                logs.append((cid, 'Case closed', cases[-1][-1], 'Demo station officer', closed))
    c.executemany("""INSERT INTO zrp_cases (id, client_key, station_id, kind, rrb_no, cr_no, court_ref, reporter, reporter_phone, place, happened_on, received_at, receiver, assigned_to,
                       acted_at, reviewed_at, told_at, stage, court_at, closed_at, outcome) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", cases)
    c.executemany("""INSERT INTO zrp_case_animals (case_id, species, description, head, secured, returned, secured_station_id, secured_at, returned_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", animals)
    c.executemany("INSERT INTO zrp_log (case_id, action, detail, actor, at) VALUES (%s,%s,%s,%s,%s)", logs)

    # ── month-end lists: Marula still has to sign last month, Mwenezi has not either ──
    signed, last = [], dvs.months_back(this, 1)
    unsigned = {marula} | {sid for (d, _), sid in st.items() if d == 'Mwenezi'}
    for sid in st.values():
        for i in range(1, MONTHS):
            m = dvs.months_back(this, i)
            if m == last and sid in unsigned:
                continue
            a, b = (datetime.datetime.combine(x, datetime.time()) - dvs.ZW for x in dvs.month_span(m))
            here = [k for k in kept.get(sid, []) if k['kind'] != 'found' and k['received_at'] < b and (not k['closed_at'] or k['closed_at'] >= b)]
            view = lambda k: dvs.clean({x: k[x] for x in ('id', 'rrb_no', 'cr_no', 'court_ref', 'received_at', 'court_at', 'head', 'species')})
            court = [k for k in here if k['court_at'] and k['court_at'] < b]
            data = {'investigating': [view(k) for k in here if k not in court], 'court': [view(k) for k in court],
                    'new_ids': [k['id'] for k in kept.get(sid, []) if k['kind'] != 'found' and a <= k['received_at'] < b]}
            data['new'] = len(data['new_ids'])
            data['reported'] = {}
            for k in kept.get(sid, []):
                if k['id'] in data['new_ids']:
                    data['reported'][k['species']] = data['reported'].get(k['species'], 0) + k['head']
            signed.append((sid, m, json.dumps(data), 'Demo Officer in Charge', min(now, b + D(days=rng.randint(1, 5), hours=9))))
    c.executemany("INSERT INTO zrp_month_ends (station_id, month, data, signer, signed_at) VALUES (%s,%s,%s,%s,%s)", signed)

    # ── the story: three cattle, one tag changed, papers for five and eight on the truck ──
    def farm(ph):
        c.execute("SELECT id, full_name, phone FROM users WHERE phone=%s AND avatar_seed=%s", (ph, DEMO_MARKER))
        u = c.fetchone()
        if not u:
            sys.exit('Run seed_dvs_demo.py first: the Chiredzi demo farms are missing')
        c.execute("""SELECT id, name, tag_id, species FROM animals a WHERE owner_id=%s AND species='Cattle' AND NOT EXISTS (SELECT 1 FROM movement_permits m WHERE m.animal_id=a.id)
                        AND NOT EXISTS (SELECT 1 FROM sale_clearances s WHERE s.animal_id=a.id) ORDER BY id""", (u['id'],))
        return u, c.fetchall()

    def stolen(u, a, when):
        c.execute("""INSERT INTO theft_reports (animal_id, farmer_id, last_seen_at, last_seen_place, details, reported_utc, reported_at)
                     VALUES (%s,%s,%s,'Grazing area near the river',%s,%s, NOW() - INTERVAL %s SECOND)""", (a['id'], u['id'], when - D(hours=14), NOTE, when, int((now - when).total_seconds())))
        return c.lastrowid

    owner, herd = farm('0782220901')
    when = now - D(days=4, hours=3)
    c.execute("""INSERT INTO zrp_cases (client_key, station_id, kind, rrb_no, farmer_id, reporter, reporter_phone, place, happened_on, received_at, received_by, receiver, assigned_to)
                 VALUES ('seed-zrp-story',%s,'theft','44712',%s,%s,%s,'Grazing area near the river',%s,%s,%s,%s,%s)""",
              (marula, owner['id'], owner['full_name'], owner['phone'], when.date(), when, uid[OTHERS[0]], label[OTHERS[0]], uid[OTHERS[0]]))
    story = c.lastrowid
    for a, tag in zip(herd[2:5], TAGS):
        if tag == TAGS[2]:
            c.execute("INSERT INTO animal_eids (animal_id, code, fitted_on, ended_on, end_reason) VALUES (%s,'DEMO-RF-0103',%s,%s,'Tag lost')", (a['id'], today - D(days=400), today - D(days=54)))
        c.execute("INSERT INTO animal_eids (animal_id, code, active_code, fitted_on) VALUES (%s,%s,%s,%s)", (a['id'], tag, tag, today - D(days=54 if tag == TAGS[2] else 400)))
        rid = stolen(owner, a, when)
        c.execute("UPDATE theft_reports SET handled_by=%s WHERE id=%s", (uid[OTHERS[0]], rid))
        c.execute("INSERT INTO zrp_case_animals (case_id, theft_report_id, animal_id, species, name, tag) VALUES (%s,%s,%s,%s,%s,%s)", (story, rid, a['id'], a['species'], a['name'], a['tag_id']))
    c.execute("INSERT INTO zrp_log (case_id, action, detail, user_id, actor, at) VALUES (%s,'Report received','3 animals, RRB 44712',%s,%s,%s)", (story, uid[OTHERS[0]], label[OTHERS[0]], when))

    c.execute("""INSERT INTO zrp_cases (client_key, station_id, kind, rrb_no, reporter, place, happened_on, received_at, receiver, assigned_to)
                 VALUES ('seed-zrp-goats',%s,'missing','42907','Rudo Gumbo (demo)','Near the business centre',%s,%s,%s,%s)""", (baobab, today, now - D(hours=6), label[OTHERS[2]], uid[TEAM]))
    goats = c.lastrowid
    c.execute("INSERT INTO zrp_case_animals (case_id, species, description, head) VALUES (%s,'Goat','White, notched left ear',4)", (goats,))
    c.execute("INSERT INTO zrp_log (case_id, action, detail, user_id, actor, at) VALUES (%s,'Report received','4 animals, RRB 42907',%s,%s,%s)", (goats, uid[OTHERS[2]], label[OTHERS[2]], now - D(hours=6)))

    other, more = farm('0782220902')             # a farmer's report that no station has taken yet
    stolen(other, more[-1], now - D(hours=20))

    seller, stock = farm('0782220906')
    for a in stock[4:9]:
        c.execute("""INSERT INTO sale_clearances (animal_id, seller_id, status, notes, officer_id, station_id, clearance_register_no, movement_permit_number, leader_clearance, leader_type, leader_name,
                       dip_tank_name, buyer_name, buyer_destination, transport_mode, transport_reference, not_stolen_certified, resolved_at)
                     VALUES (%s,%s,'cleared',%s,%s,%s,%s,%s,'attested','Sabuku','Demo Sabuku','Marula','Demo buyer','Masvingo','vehicle','Demo truck',TRUE,NOW() - INTERVAL 1 DAY)""",
                  (a['id'], seller['id'], NOTE, uid[OTHERS[1]], marula, CLEARANCE, PERMIT))
    c.execute("""INSERT INTO movement_permits (animal_id, owner_id, status, permit_number, cows, oxen, from_district, to_district, period_days, special_instructions, vet_rank, vet_name_block, vet_station,
                   issued_at, expires_at) VALUES (%s,%s,'issued',%s,3,2,'Chiredzi','Masvingo',30,%s,'GVO','Demo vet','Chiredzi district',NOW() - INTERVAL 1 DAY, NOW() + INTERVAL 29 DAY)""",
              (stock[4]['id'], seller['id'], PERMIT, NOTE))
    c.execute("""INSERT INTO zrp_queries (from_unit_id, to_unit_id, asker, subject, message, asked_at) VALUES (%s,%s,%s,'Cases without action','Several of your reports have no action recorded. What help do you need?',%s)""",
              (dist['Chiredzi'], sisal, label[DISTRICT], now - D(days=1)))
    return len(cases)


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
        purge(c)
        if not args.purge:
            print(f'{seed(c, random.Random(20261227))} demo cases')
        db.commit()
    finally:
        db.close()
    if args.purge:
        return print('ZRP demo data removed')
    print('\nPassword: ' + ('from PFUMA_ZRP_DEMO_PASSWORD or PFUMA_DVS_DEMO_PASSWORD; the station team member keeps the shared one'
                            if os.environ.get('PFUMA_ZRP_DEMO_PASSWORD') or os.environ.get('PFUMA_DVS_DEMO_PASSWORD') else DEMO_PASSWORD))
    for who, ph in (('Station team (Baobab, Masvingo)', TEAM), ('Officer in Charge (Marula, Chiredzi)', LEAD), ('District coordinator (Chiredzi)', DISTRICT),
                    ('Provincial coordinator (Masvingo)', PROVINCE), ('National coordinator', NATIONAL)):
        print(f'  {who:<38}{ph}')
    print(f"\nRoadblock story: clearance {CLEARANCE}, permit {PERMIT}, 8 on the truck, tags {', '.join(TAGS)}")


if __name__ == '__main__':
    main()
