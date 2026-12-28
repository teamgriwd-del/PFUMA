"""DVS workspace rules, through the real API and a real database.

Needs a throwaway copy of a seeded database (seed_demo_data.py, then seed_dvs_demo.py).
Skipped unless PFUMA_DB_NAME ends in _test, so it can never write to a working database.
"""
import datetime
import io
import os
import re
import sys
import unittest
import unittest.mock
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
READY = os.environ.get('PFUMA_DB_NAME', '').endswith('_test')
if READY:
    import seed_demo_data
    _db = seed_demo_data.connect()
    _c = _db.cursor()
    _c.execute("INSERT INTO market_rate_scan_log (success, details, triggered_by) VALUES (1,'test','test')")  # no web scan during tests
    _db.commit(); _db.close()
    import app as pfuma
    import collars
    import dvs
    import officers

PHONES = {'field': '0782210801', 'district': '0782210802', 'province': '0782200801', 'national': '0782219901',
          'private': '0782200101', 'farmer': '0782100801', 'police': '0782300801'}


def k():
    return uuid.uuid4().hex


def ago(n):
    return (dvs.today() - datetime.timedelta(days=n)).isoformat()


@unittest.skipUnless(READY, 'set PFUMA_DB_NAME to a seeded copy ending in _test')
class Dvs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = pfuma.get_db(); cls.db.autocommit(True); cls.c = cls.db.cursor()
        cls.http = pfuma.app.test_client()
        cls.tok, cls.uid = {}, {}
        for who, ph in PHONES.items():
            u = cls.one("SELECT * FROM users WHERE phone=%s", ph)
            cls.tok[who], cls.uid[who] = pfuma.issue_token(u), u['id']
        cls.tank = {r['name']: r['id'] for r in cls.all("SELECT t.id, t.name FROM dvs_tanks t JOIN dvs_units a ON a.id=t.ahmc_id WHERE a.name LIKE 'Chiredzi%%'")}
        cls.far = cls.one("SELECT t.id FROM dvs_tanks t JOIN dvs_units a ON a.id=t.ahmc_id WHERE a.name LIKE 'Binga%%' LIMIT 1")['id']

    @classmethod
    def all(cls, sql, *a):
        cls.c.execute(sql, a); return cls.c.fetchall()

    @classmethod
    def one(cls, sql, *a):
        cls.c.execute(sql, a); return cls.c.fetchone()

    def call(self, who, method, path, data=None, expect=200, **kw):
        r = self.http.open(path, method=method, json=data, headers={'Authorization': f'Bearer {self.tok[who]}'}, **kw)
        self.assertEqual(r.status_code, expect, f'{who} {method} {path}: {r.get_json(silent=True)}')
        return r.get_json(silent=True)

    def session(self, tank, day, n=None, **over):
        cards = self.all("SELECT * FROM dvs_cards WHERE tank_id=%s ORDER BY card_no", self.tank[tank])
        rows, left = [], 10**6 if n is None else n
        for x in cards:
            take = min(left, x['cattle']); left -= take
            rows.append({'card_id': x['id'], 'brought': take, 'dipped': take})
        return {'client_key': k(), 'tank_id': self.tank[tank], 'held_on': day, 'status': 'complete', 'rows': rows, 'litres_used': 0.1, **over}

    # ── who sees what ──
    def test_no_posting_no_entry(self):
        self.assertIsNone(self.call('private', 'GET', '/dvs/me')['posting'])
        for who in ('private', 'farmer', 'police'):
            self.call(who, 'GET', '/dvs/overview', expect=403)

    def test_expired_and_revoked_postings_stop_working(self):
        for col, val in (('ends_on', ago(1)), ('revoked_at', ago(1))):
            self.c.execute(f"UPDATE dvs_postings SET {col}=%s WHERE user_id=%s", (val, self.uid['district']))
            try:
                self.call('district', 'GET', '/dvs/overview', expect=403)
            finally:
                self.c.execute(f"UPDATE dvs_postings SET {col}=NULL WHERE user_id=%s", (self.uid['district'],))
        self.call('district', 'GET', '/dvs/overview')

    def test_each_level_sees_only_its_area(self):
        n = {w: self.call(w, 'GET', '/dvs/overview')['totals']['tanks'] for w in ('field', 'district', 'province', 'national')}
        self.assertEqual(n, {'field': 5, 'district': 6, 'province': 42, 'national': 360})
        for who in ('field', 'district', 'province'):
            self.call(who, 'GET', f'/dvs/tanks/{self.far}', expect=404)
        self.call('field', 'GET', f"/dvs/tanks/{self.tank['Muhacha']}", expect=404)      # not one of this officer's tanks
        binga = self.one("SELECT id FROM dvs_units WHERE name='Binga'")['id']
        self.call('province', 'GET', f'/dvs/area?unit={binga}', expect=404)
        self.call('national', 'GET', f'/dvs/area?unit={binga}')

    def test_owner_names_stay_in_the_district(self):
        sid = self.one("SELECT session_id s FROM dvs_session_rows LIMIT 1")['s']
        for who, seen in (('field', True), ('district', True), ('province', False), ('national', False)):
            tid = self.one("SELECT tank_id t FROM dvs_sessions WHERE id=%s", sid)['t']
            if who == 'field' and tid == self.tank['Muhacha']:
                continue
            self.assertEqual('owner_name' in self.call(who, 'GET', f'/dvs/sessions/{sid}')['rows'][0], seen, who)
            self.assertEqual(bool(self.call(who, 'GET', f'/dvs/tanks/{tid}')['cards']), seen, who)

    def test_quiet_area_shows_empty_lists(self):
        zaka = self.one("SELECT id FROM dvs_units WHERE name='Zaka' AND kind='district'")['id']
        self.c.execute("UPDATE dvs_postings SET unit_id=%s WHERE user_id=%s", (zaka, self.uid['district']))
        self.c.execute("DELETE FROM dvs_incidents WHERE tank_id IN (SELECT t.id FROM dvs_tanks t JOIN dvs_units a ON a.id=t.ahmc_id WHERE a.parent_id=%s)", (zaka,))
        try:
            for path in ('orders', 'incidents'):
                self.assertEqual(self.call('district', 'GET', f'/dvs/{path}'), [])
            for path in ('overview', 'report', 'permits', 'vaccination', 'queries', 'returns'):
                self.call('district', 'GET', f'/dvs/{path}')
        finally:
            self.c.execute("UPDATE dvs_postings SET unit_id=(SELECT id FROM dvs_units WHERE name='Chiredzi' AND kind='district') WHERE user_id=%s", (self.uid['district'],))

    # ── totals agree at every level ──
    def test_totals_add_up_from_tank_to_nation(self):
        nat = self.call('national', 'GET', '/dvs/overview')
        for key in ('dipped', 'census', 'sick', 'tanks', 'returns_in'):
            self.assertEqual(sum(p[key] for p in nat['children']), nat['totals'][key], key)
        mas = next(p for p in nat['children'] if p['name'] == 'Masvingo')
        prov = self.call('province', 'GET', '/dvs/overview')
        self.assertEqual({x: mas[x] for x in ('dipped', 'sick', 'census')}, {x: prov['totals'][x] for x in ('dipped', 'sick', 'census')})
        month = dvs.month_of(dvs.today())
        a, b = dvs.month_span(month)
        self.assertEqual(nat['totals']['dipped'], int(self.one("SELECT COALESCE(SUM(cattle_dipped),0) n FROM dvs_sessions WHERE status<>'cancelled' AND held_on>=%s AND held_on<%s", a, b)['n']))
        self.assertEqual(nat['trend'][-1]['dipped'], nat['totals']['dipped'])
        self.assertEqual(sum(d['sick'] for d in nat['diseases']), nat['totals']['sick'])

    def test_register_matches_the_stock_cards(self):
        for name, tid in self.tank.items():
            t = self.call('district', 'GET', f'/dvs/tanks/{tid}')
            self.assertEqual(t['tank']['census'], sum(x['cattle'] for x in t['cards']), name)

    def test_return_boxes_add_up(self):
        for month in (dvs.month_of(dvs.today()), dvs.months_back(dvs.month_of(dvs.today()), 1)):
            r = self.call('field', 'GET', f"/dvs/returns/{self.tank['Marula']}/{month}")['data']
            x, ch = r['cattle'], r['chemical']
            self.assertEqual(x['census'], x['previous'] + x['birth'] + x['moved_in'] - x['moved_out'] - x['death_disease'] - x['death_starvation'] - x['slaughter'])
            self.assertAlmostEqual(ch['balance'], ch['brought_forward'] + ch['received'] - ch['used'], 2)
            self.assertEqual(x['dipped'], sum(s['cattle_dipped'] for s in r['sessions'] if s['status'] != 'cancelled'))

    # ── recording ──
    def test_retry_counts_once_and_bad_sessions_are_refused(self):
        s = self.session('Musasa', ago(0), 40)
        before = self.call('field', 'GET', f"/dvs/tanks/{self.tank['Musasa']}")['tank']['dipped']
        a = self.call('field', 'POST', '/dvs/sessions', s, 201)
        b = self.call('field', 'POST', '/dvs/sessions', s)
        self.assertEqual((a['id'], b['duplicate']), (b['id'], True))
        self.assertEqual(self.call('field', 'GET', f"/dvs/tanks/{self.tank['Musasa']}")['tank']['dipped'], before + 40)
        bad = [({}, 409), ({'held_on': ago(-1)}, 400), ({'held_on': ago(60)}, 400), ({'litres_used': 999, 'tank_id': self.tank['Mutondo'], 'rows': [], 'status': 'stopped', 'reason': 'x'}, 400), ({'tank_id': self.far}, 404), ({'status': 'cancelled'}, 400)]
        for over, code in bad:
            self.call('field', 'POST', '/dvs/sessions', {**self.session('Musasa', ago(0), 5), **over}, code)
        s = self.session('Mutondo', ago(0), 5)
        s['rows'][0]['dipped'] = s['rows'][0]['brought'] + 1
        self.call('field', 'POST', '/dvs/sessions', s, 400)
        s = self.session('Mutondo', ago(0), 5); s['rows'].append(s['rows'][0])
        self.call('field', 'POST', '/dvs/sessions', s, 400)
        for who in ('district', 'province', 'national'):
            self.call(who, 'POST', '/dvs/sessions', self.session('Mutondo', ago(0), 5), 403)

    def test_herd_change_moves_card_and_census_together(self):
        card = self.one("SELECT * FROM dvs_cards WHERE tank_id=%s AND cattle>3 LIMIT 1", self.tank['Mutondo'])
        before = self.call('field', 'GET', f"/dvs/tanks/{self.tank['Mutondo']}")['tank']['census']
        d = {'client_key': k(), 'kind': 'moved_out', 'head': 2, 'moved_on': ago(0)}
        self.call('field', 'POST', f"/dvs/cards/{card['id']}/moves", d, 201)
        self.call('field', 'POST', f"/dvs/cards/{card['id']}/moves", d)
        t = self.call('field', 'GET', f"/dvs/tanks/{self.tank['Mutondo']}")
        self.assertEqual(t['tank']['census'], before - 2)
        self.assertEqual(t['tank']['census'], sum(x['cattle'] for x in t['cards']))
        self.call('field', 'POST', f"/dvs/cards/{card['id']}/moves", {'client_key': k(), 'kind': 'slaughter', 'head': 1999, 'moved_on': ago(0)}, 400)

    # ── returns ──
    def test_return_signing_correction_and_validation(self):
        last, tid = dvs.months_back(dvs.month_of(dvs.today()), 1), self.tank['Baobab']
        url = f'/dvs/returns/{tid}/{last}'
        self.call('field', 'POST', f'/dvs/returns/{tid}/{dvs.month_of(dvs.today())}/submit', expect=400)   # month not over
        self.assertEqual(self.call('field', 'GET', url)['status'], 'returned')
        self.assertEqual(self.call('field', 'POST', url + '/submit')['revision'], 2)
        self.call('field', 'POST', url + '/submit', expect=409)
        self.call('field', 'POST', url + '/check', {'action': 'validate', 'revision': 2}, 403)
        self.call('province', 'POST', url + '/check', {'action': 'validate', 'revision': 2}, 403)
        self.call('district', 'POST', url + '/check', {'action': 'validate', 'revision': 1}, 409)              # stale
        self.call('district', 'POST', url + '/check', {'action': 'send_back', 'revision': 2}, 400)             # no reason
        self.call('district', 'POST', url + '/check', {'action': 'validate', 'revision': 2})
        self.assertEqual(len(self.all("SELECT 1 FROM dvs_revisions r JOIN dvs_returns x ON x.id=r.entity_id WHERE r.entity='return' AND x.tank_id=%s AND x.month=%s", tid, last)), 2)

    def test_changed_records_block_validation(self):
        last, tid = dvs.months_back(dvs.month_of(dvs.today()), 1), self.tank['Mopani']
        self.c.execute("INSERT INTO dvs_chemical (tank_id, on_date, kind, litres) VALUES (%s,%s,'received',3)", (tid, last + '-15'))
        got = self.call('district', 'GET', f'/dvs/returns/{tid}/{last}')
        self.assertIn('chemical.received', [d['field'] for d in got['differences']])
        self.call('district', 'POST', f'/dvs/returns/{tid}/{last}/check', {'action': 'validate', 'revision': 1}, 409)

    # ── the demonstration story, start to end ──
    def test_story_suspected_fmd(self):
        tid = self.tank['Marula']
        card = self.one("SELECT * FROM dvs_cards WHERE tank_id=%s AND card_no='012'", tid)
        now = datetime.datetime.now(datetime.timezone.utc)
        case = {'client_key': k(), 'disease': dvs.FMD, 'species': 'Cattle', 'sick': 2, 'deaths': 0, 'signs': 'Lame, drooling', 'card_id': card['id'],
                'saved_at': (now - datetime.timedelta(minutes=22)).isoformat(), 'phoned_at': (now - datetime.timedelta(minutes=14)).isoformat()}
        nat = self.call('national', 'GET', '/dvs/overview')['totals']
        dist = self.call('district', 'GET', '/dvs/overview')['totals']
        p = self.one("SELECT mp.* FROM movement_permits mp JOIN dvs_permit_reviews r ON r.permit_id=mp.id WHERE r.origin_tank_id=%s", tid)
        self.assertEqual({x['label']: x['state'] for x in self.permit(p['id'])['checks']}['Orders at origin'], 'ok')

        self.call('field', 'POST', '/dvs/sessions', self.session('Marula', ago(0), 46, incident=case), 400)      # FMD: can't be "complete"
        s = self.session('Marula', ago(0), 46, status='stopped', reason='Suspected foot-and-mouth', incident=case)
        got = self.call('field', 'POST', '/dvs/sessions', s, 201)
        self.assertTrue(self.call('field', 'POST', '/dvs/sessions', s)['duplicate'])
        iid = self.one("SELECT id FROM dvs_incidents WHERE ref=%s", got['incident_ref'])['id']
        nat2 = self.call('national', 'GET', '/dvs/overview')['totals']
        self.assertEqual((nat2['dipped'], nat2['sick'], nat2['awaiting']), (nat['dipped'] + 46, nat['sick'] + 2, nat['awaiting'] + 1))
        self.assertEqual(nat2['quarantined'], nat['quarantined'])                        # nothing is quarantined before an order
        self.assertEqual(self.call('district', 'GET', '/dvs/overview')['totals']['dipped'], dist['dipped'] + 46)
        d = self.call('field', 'GET', f'/dvs/returns/{tid}/{dvs.month_of(dvs.today())}')['data']['cattle']
        if dvs.today().day > 14:
            self.assertEqual((d['dipped'], d['sessions'], d['average'], d['census']), (250, 3, 83.3, 120))
        self.call('field', 'POST', '/dvs/sessions', {**self.session('Marula', ago(1), 5)}, 409)                  # dipping stopped

        # Acknowledging isn't the form; the form isn't validation.
        self.call('field', 'POST', f'/dvs/incidents/{iid}/ack', {}, 403)
        self.call('district', 'POST', f'/dvs/incidents/{iid}/ack', {})
        self.call('district', 'POST', f'/dvs/incidents/{iid}/ack', {}, 409)
        self.assertEqual(self.call('national', 'GET', f'/dvs/incidents/{iid}')['case']['form_status'], 'due')
        form = {'sick': 2, 'deaths': 0, 'census': 120, 'signs': 'Lame, drooling', 'diagnosis': dvs.FMD, 'basis': ['Clinical signs'], 'sample_count': 10,
                'first_case_on': ago(0), 'investigated_on': ago(0), 'narrative': 'Two lame cattle on card 012.'}
        for miss in ('narrative', 'basis', 'diagnosis'):
            self.call('field', 'POST', f'/dvs/incidents/{iid}/form', {**form, miss: None}, 400)
        self.call('field', 'POST', f'/dvs/incidents/{iid}/form', {**form, 'sick': 121}, 400)
        self.call('field', 'POST', f'/dvs/incidents/{iid}/form', form)
        self.call('district', 'POST', f'/dvs/incidents/{iid}/check', {'action': 'send_back', 'revision': 1, 'reason': 'Add the sample count'})
        self.call('field', 'POST', f'/dvs/incidents/{iid}/form', {**form, 'sick': 3})
        self.call('district', 'POST', f'/dvs/incidents/{iid}/check', {'action': 'validate', 'revision': 1}, 409)
        self.call('district', 'POST', f'/dvs/incidents/{iid}/check', {'action': 'validate', 'revision': 2})
        after = self.call('national', 'GET', '/dvs/overview')['totals']
        self.assertEqual((after['sick'], after['reports']), (nat['sick'] + 3, nat['reports'] + 1))      # 2 → 3 is one more, not three more

        # Order: only with authority, all fields, and it then stops the permit.
        o = {'incident_id': iid, 'tank_id': tid, 'property_name': 'Marula communal dip tank', 'responsible': 'Dip committee', 'land': 'Marula grazing', 'animals': 120,
             'problem': 'Suspected FMD', 'conditions': 'No movement', 'starts_on': ago(0), 'confirm': True}
        self.call('field', 'POST', '/dvs/orders', o, 403)
        self.call('national', 'POST', '/dvs/orders', o, 403)
        for miss in ('conditions', 'animals', 'confirm', 'property_name'):
            self.call('district', 'POST', '/dvs/orders', {**o, miss: None}, 400)
        self.c.execute("UPDATE dvs_postings SET can_sign_orders=0 WHERE user_id=%s", (self.uid['district'],))
        self.call('district', 'POST', '/dvs/orders', o, 403)
        self.c.execute("UPDATE dvs_postings SET can_sign_orders=1 WHERE user_id=%s", (self.uid['district'],))
        oid = self.call('district', 'POST', '/dvs/orders', o, 201)['id']
        self.call('district', 'POST', '/dvs/orders', o, 409)
        self.assertEqual(self.call('national', 'GET', '/dvs/overview')['totals']['quarantined'], nat['quarantined'] + 120)
        checks = {x['label']: x['state'] for x in self.permit(p['id'])['checks']}
        self.assertEqual((checks['Orders at origin'], checks['Breeding animals']), ('stop', 'stop'))
        for who in ('district', 'province', 'private'):
            self.issue(who, p['id'], 409)
        self.assertEqual(self.one("SELECT status FROM movement_permits WHERE id=%s", p['id'])['status'], 'pending')     # stopped, not refused
        self.call('province', 'POST', f"/dvs/permits/{p['id']}/review", {'action': 'hold', 'reason': 'Order in force at origin'})
        self.assertEqual(self.permit(p['id'])['state'], 'held')
        self.assertTrue(self.one("SELECT id FROM notifications WHERE type='permit_held' AND user_id=%s", p['owner_id']))

        self.call('district', 'POST', f'/dvs/incidents/{iid}/close', {'outcome': 'x'}, 400)               # order still in force
        self.call('district', 'POST', f'/dvs/orders/{oid}/lift', {}, 400)
        self.call('district', 'POST', f'/dvs/orders/{oid}/lift', {'reason': 'Laboratory negative'})
        self.call('district', 'POST', f'/dvs/incidents/{iid}/close', {'outcome': 'Negative'})
        self.assertIsNone(self.call('field', 'GET', f'/dvs/tanks/{tid}')['stopped_reason'])

    def permit(self, pid, who='province'):
        return next(p for p in self.call(who, 'GET', '/dvs/permits')['permits'] if p['id'] == pid)

    def issue(self, who, pid, expect, rank='POSTING'):
        png = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x9a\xa0\xa0\x00\x00\x00\x00IEND\xaeB`\x82'
        r = self.http.post(f'/movement-permits/{pid}/issue', headers={'Authorization': f'Bearer {self.tok[who]}'},
                           data={'signature': (io.BytesIO(png), 's.png'), 'vet_rank': rank, 'vet_name_block': 'Someone Else', 'vet_station': 'Elsewhere'})
        self.assertEqual(r.status_code, expect, r.get_json(silent=True))
        return r.get_json(silent=True)

    def test_permit_needs_checks_then_takes_signer_from_posting(self):
        p = self.one("SELECT * FROM movement_permits WHERE special_instructions='Demo data (DVS)' AND steers=6")
        self.assertEqual(self.permit(p['id'])['state'], 'checks')
        self.issue('province', p['id'], 409)
        self.call('district', 'POST', f"/dvs/permits/{p['id']}/review", {'action': 'inspect', 'inspected_on': ago(0), 'result': 'pass'}, 404)      # Zaka, not Chiredzi
        self.issue('district', p['id'], 409)
        self.call('province', 'POST', f"/dvs/permits/{p['id']}/review", {'action': 'inspect', 'inspected_on': ago(0), 'result': 'pass'})
        self.assertEqual(self.permit(p['id'])['state'], 'ready')
        self.issue('province', p['id'], 200)
        got = self.one("SELECT * FROM movement_permits WHERE id=%s", p['id'])
        self.assertEqual((got['status'], got['vet_rank'], got['vet_station']), ('issued', 'GVO', 'Masvingo province'))
        self.assertNotEqual(got['vet_name_block'], 'Someone Else')

    def test_cull_cow_and_switching_a_rule(self):
        p = self.one("SELECT * FROM movement_permits WHERE special_instructions='Demo data (DVS)' AND cows=1")
        state = lambda: {x['label']: x['state'] for x in self.permit(p['id'])['checks']}['Breeding animals']
        self.assertEqual(state(), 'pending')
        rule = next(r for r in self.call('national', 'GET', '/dvs/rules') if r['code'] == 'breeding_stop')
        self.call('province', 'POST', f"/dvs/rules/{rule['id']}", {'active': False, 'reason': 'x'}, 403)
        self.call('national', 'POST', f"/dvs/rules/{rule['id']}", {'active': False}, 400)
        self.call('national', 'POST', f"/dvs/rules/{rule['id']}", {'active': False, 'reason': 'New directive'})
        self.assertEqual(state(), 'ok')
        self.call('national', 'POST', f"/dvs/rules/{rule['id']}", {'active': True, 'reason': 'Put back'})
        self.call('province', 'POST', f"/dvs/permits/{p['id']}/review", {'action': 'inspect', 'inspected_on': ago(0), 'result': 'pass', 'cull_confirmed': True})
        self.assertEqual(state(), 'ok')

    def test_ordinary_vets_keep_signing_ordinary_permits(self):
        """No DVS posting and no order or rule against it: the permit works exactly as before."""
        a = self.one("SELECT a.id, a.owner_id FROM animals a JOIN users u ON u.id=a.owner_id WHERE u.phone='0782100101' AND a.species='Cattle' LIMIT 1")
        self.c.execute("INSERT INTO movement_permits (animal_id, owner_id, steers, from_district, to_district, period_days) VALUES (%s,%s,1,'Zvimba','Chegutu',7)", (a['id'], a['owner_id']))
        pid = self.c.lastrowid
        self.issue('private', pid, 400)                       # 'POSTING' is only for officers with one
        self.issue('private', pid, 200, 'GVO')

    # ── vaccination, questions, report ──
    def test_vaccination(self):
        camp = self.one("SELECT id FROM dvs_campaigns WHERE disease=%s", dvs.FMD)['id']
        d = {'client_key': k(), 'tank_id': self.tank['Mutondo'], 'done_on': ago(0), 'vaccinated': 30, 'doses_used': 30, 'doses_wasted': 2, 'batch': 'B1',
             'expiry': ago(-30), 'team_supervisor': 'S'}
        for over in ({'vaccinated': 9999}, {'doses_used': 10}, {'expiry': ago(5)}):
            self.call('field', 'POST', f'/dvs/vaccination/{camp}', {**d, **over}, 400)
        before = next(x for x in self.call('national', 'GET', '/dvs/vaccination') if x['id'] == camp)['done']
        self.call('field', 'POST', f'/dvs/vaccination/{camp}', d, 201)
        self.call('field', 'POST', f'/dvs/vaccination/{camp}', d)
        self.assertEqual(next(x for x in self.call('national', 'GET', '/dvs/vaccination') if x['id'] == camp)['done'], before + 30)
        vid = self.one("SELECT id FROM dvs_vaccinations WHERE client_key=%s", d['client_key'])['id']
        self.call('field', 'POST', f'/dvs/vaccination/records/{vid}/validate', expect=403)
        self.call('district', 'POST', f'/dvs/vaccination/records/{vid}/validate')

    def test_questions_go_down_one_office_and_come_back(self):
        chiredzi = self.one("SELECT id FROM dvs_units WHERE name='Chiredzi' AND kind='district'")['id']
        q = {'unit_id': chiredzi, 'subject': 'Chemical', 'message': 'How much is left?'}
        self.call('field', 'POST', '/dvs/queries', q, 403)
        self.call('district', 'POST', '/dvs/queries', q, 400)
        self.call('national', 'POST', '/dvs/queries', q, 201)
        qid = self.one("SELECT MAX(id) i FROM dvs_queries")['i']
        self.call('province', 'POST', f'/dvs/queries/{qid}/reply', {'reply': 'x'}, 404)
        self.call('district', 'POST', f'/dvs/queries/{qid}/reply', {'reply': 'Two weeks'})
        self.assertEqual(next(x for x in self.call('national', 'GET', '/dvs/queries')['queries'] if x['id'] == qid)['reply'], 'Two weeks')

    def test_report_matches_records_and_hides_people(self):
        r = self.http.get('/dvs/report?days=30', headers={'Authorization': f"Bearer {self.tok['national']}"})
        d = r.get_json()
        start = dvs.today() - datetime.timedelta(days=29)
        self.assertEqual(sum(p['dipped'] for p in d['places']), int(self.one("SELECT SUM(cattle_dipped) n FROM dvs_sessions WHERE status<>'cancelled' AND held_on>=%s AND held_on<=%s", start, dvs.today())['n']))
        self.assertEqual(sum(x['reports'] for x in d['diseases']), self.one("SELECT COUNT(*) n FROM dvs_incidents WHERE received_at + INTERVAL 2 HOUR >= %s", start)['n'])
        for o in self.all("SELECT owner_name FROM dvs_cards"):
            self.assertNotIn(o['owner_name'], r.get_data(as_text=True))
        self.call('national', 'GET', '/dvs/report?days=abc', expect=400)
        self.call('national', 'GET', '/dvs/area?month=2026-13', expect=400)

    # ── registered farms on the overview ──
    def test_farms_follow_the_posting(self):
        f, d, p, n = (self.call(w, 'GET', '/dvs/farms') for w in ('field', 'district', 'province', 'national'))
        self.assertEqual({x['district'] for x in d['farms']}, {'Chiredzi'})
        self.assertEqual([x['id'] for x in f['farms']], [x['id'] for x in d['farms']])
        self.assertEqual({x['province'] for x in p['farms']}, {'Masvingo'})
        self.assertGreater(len(p['farms']), len(d['farms']))
        self.assertEqual(n['totals']['farms'], self.one("SELECT COUNT(*) n FROM users WHERE role='Farmer' AND account_status='active' AND avatar_seed='pfuma-demo-2026'")['n'])
        self.assertEqual({x['from_district'] for x in d['permits']}, {'Chiredzi'})
        self.assertEqual(sum(g['farms'] for g in n['groups']), n['totals']['farms'])
        for who in ('private', 'farmer', 'police'):
            self.call(who, 'GET', '/dvs/farms', expect=403)

    def test_national_farm_view_has_no_owner_details(self):
        n = self.call('national', 'GET', '/dvs/farms')
        for rows, keys in ((n['farms'], ('owner', 'phone')), (n['permits'], ('owner', 'phone', 'owner_id')), (n['clearances'], ('seller', 'phone', 'seller_id')), (n['visits'], ('requester', 'requested_by'))):
            self.assertTrue(rows)
            self.assertTrue(all(r[k_] is None for r in rows for k_ in keys))
        one = self.call('national', 'GET', f"/dvs/farms/{n['farms'][0]['id']}")
        self.assertIsNone(one['farm']['owner']); self.assertIsNone(one['farm']['phone'])

    def test_one_farm_only_inside_the_area(self):
        near = self.one("SELECT id FROM users WHERE org_name='Baloyi Homestead'")['id']
        gutu = self.one("SELECT id FROM users WHERE role='Farmer' AND district='Gutu' LIMIT 1")['id']
        d = self.call('district', 'GET', f'/dvs/farms/{near}')
        self.assertEqual(len(d['animals']), d['farm']['animals'])
        self.assertTrue(any(a['due'] for a in d['animals']))
        self.call('district', 'GET', f'/dvs/farms/{gutu}', expect=404)
        self.call('field', 'GET', f'/dvs/farms/{gutu}', expect=404)
        self.call('province', 'GET', f'/dvs/farms/{gutu}')

    def test_witness_only_inside_the_area(self):
        def sign(who, cid, expect):
            png = b'\x89PNG\r\n\x1a\n' + b'0' * 64
            r = self.http.post(f'/clearances/{cid}/signature', headers={'Authorization': f'Bearer {self.tok[who]}'}, content_type='multipart/form-data',
                               data={'role': 'vet', 'signature': (io.BytesIO(png), 'signature.png')})
            self.assertEqual(r.status_code, expect, r.get_json(silent=True))
        sql = "SELECT s.id FROM sale_clearances s JOIN users u ON u.id=s.seller_id WHERE s.status='pending' AND s.vet_officer_signed_at IS NULL AND u.district=%s LIMIT 1"
        near, zaka = self.one(sql, 'Chiredzi')['id'], self.one(sql, 'Zaka')['id']
        sign('district', zaka, 403)       # same province, another district
        sign('national', near, 403)
        with unittest.mock.patch.object(pfuma, 'save_photo', return_value='signatures/test.png'):
            sign('district', near, 200)
            sign('province', zaka, 200)
        self.assertNotIn(near, [x['id'] for x in self.call('district', 'GET', '/dvs/farms')['clearances']])
        note = self.one("SELECT message FROM notifications WHERE type='clearance_witnessed' ORDER BY id DESC LIMIT 1")['message']
        self.assertNotIn('Dr. Dr', note)

    def test_the_demo_never_touches_real_farmers(self):
        self.c.execute("""INSERT IGNORE INTO users (full_name, phone, role, province, district, password_hash, verification_status)
                          VALUES ('Real Farmer (test)','0782999001','Farmer','Masvingo','Chiredzi','x','verified')""")
        real = self.one("SELECT id, province FROM users WHERE phone='0782999001'")
        animal = self.one("SELECT id FROM animals LIMIT 1")['id']
        self.c.execute("INSERT INTO movement_permits (animal_id, owner_id, from_district, to_district, period_days, cows) VALUES (%s,%s,'Chiredzi','Gutu',7,2)", (animal, real['id']))
        p = self.one("SELECT * FROM movement_permits WHERE id=%s", self.c.lastrowid)
        self.assertFalse([x for x in dvs.permit_checks(self.c, p)[0] if x['state'] == 'stop'])      # demo breeding rule is on
        self.assertIsNone(dvs.issue_block(self.c, p['id'], self.one("SELECT * FROM users WHERE id=%s", self.uid['private']))[0])
        self.assertNotIn(p['id'], [x['id'] for x in self.call('district', 'GET', '/dvs/permits')['permits']])
        self.call('district', 'POST', f"/dvs/permits/{p['id']}/review", {'action': 'hold', 'reason': 'x'}, expect=404)
        self.call('national', 'GET', f"/dvs/farms/{real['id']}", expect=404)
        mark = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
        self.call('national', 'POST', '/dvs/broadcast', {'message': 'Demo'})
        self.call('national', 'POST', '/broadcasts', {'message': 'Demo', 'province': 'Masvingo'})
        oid = self.call('district', 'POST', '/outbreaks', {'disease_name': 'Demo disease', 'province': 'Masvingo'})['id']
        self.call('national', 'PATCH', f'/outbreaks/{oid}/verify', {'action': 'verify'})
        got = {r['user_id'] for r in self.all("SELECT user_id FROM notifications WHERE id>%s AND type IN ('broadcast','outbreak_alert')", mark)}
        self.assertTrue(got); self.assertNotIn(real['id'], got)
        self.assertFalse(self.one("SELECT COUNT(*) n FROM users WHERE id IN (" + ','.join(map(str, got)) + ") AND (avatar_seed IS NULL OR avatar_seed<>'pfuma-demo-2026')")['n'])
        tok = pfuma.issue_token(self.one("SELECT * FROM users WHERE id=%s", real['id']))
        seen = self.http.get('/outbreaks', headers={'Authorization': f'Bearer {tok}'}).get_json()
        self.assertNotIn(oid, [o['id'] for o in seen])
        self.c.execute("INSERT INTO outbreaks (disease_name, province, reported_by) VALUES ('Real disease','Masvingo',%s)", (self.uid['police'],))
        rid = self.c.lastrowid
        self.c.execute("UPDATE outbreaks SET reported_by=%s WHERE id=%s", (real['id'], rid))
        self.call('national', 'PATCH', f'/outbreaks/{rid}/verify', {'action': 'verify'}, expect=403)

    def test_refusing_a_permit(self):
        gutu = self.one("SELECT id FROM movement_permits WHERE from_district='Gutu' AND status='pending' LIMIT 1")['id']
        self.call('district', 'PATCH', f'/movement-permits/{gutu}/reject', {'reason': 'x'}, expect=403)
        self.call('province', 'PATCH', f'/movement-permits/{gutu}/reject', {'reason': 'Under quarantine'})
        self.assertEqual(self.one("SELECT status FROM movement_permits WHERE id=%s", gutu)['status'], 'rejected')

    def test_message_reaches_only_the_area(self):
        before = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
        r = self.call('district', 'POST', '/dvs/broadcast', {'title': 'Dip day', 'message': 'Marula dips on Friday.'})
        got = self.all("SELECT u.district FROM notifications n JOIN users u ON u.id=n.user_id WHERE n.type='broadcast' AND n.id>%s", before)
        self.assertEqual(r['sent'], len(got)); self.assertEqual({x['district'] for x in got}, {'Chiredzi'})
        self.call('district', 'POST', '/dvs/broadcast', {'message': 'x', 'part': 'Gutu'}, expect=400)
        self.call('province', 'POST', '/dvs/broadcast', {'message': ' '}, expect=400)

    # ── the district list, and real offices beside demo ones ──
    def real_offices(self):
        """Loads the checked list, and takes it out again after the test."""
        import load_districts
        self.addCleanup(self.c.execute, 'DELETE FROM dvs_units WHERE NOT is_demo')
        return load_districts, load_districts.load(self.c)

    def test_the_district_list_loads_once_and_is_checked(self):
        import districts
        import zrp
        self.assertEqual({p: len(d) for p, d in districts.DISTRICTS.items()}, {'Manicaland': 7, 'Mashonaland Central': 8, 'Mashonaland East': 9, 'Mashonaland West': 7,
                         'Matabeleland North': 7, 'Matabeleland South': 7, 'Midlands': 8, 'Masvingo': 7})
        self.assertEqual(len({x for g in (districts.DISTRICTS, districts.CITIES, districts.TOWNS) for d in g.values() for x in d.values()}), 91)
        ld, added = self.real_offices()
        self.assertEqual((added, ld.load(self.c), ld.problems(self.c)), (69, 0, []))
        demo = self.one("SELECT COUNT(*) n FROM dvs_units WHERE is_demo")['n']
        self.assertGreater(demo, 69)
        self.c.execute("UPDATE dvs_units SET parent_id=NULL WHERE NOT is_demo AND name='Gutu'")
        self.assertEqual(len([x for x in ld.problems(self.c) if 'Gutu' in x]), 2)
        for parent in ("name='Masvingo' AND kind='district' AND NOT is_demo", "name='Masvingo' AND kind='province' AND is_demo"):      # right name, wrong office
            self.c.execute("UPDATE dvs_units SET parent_id=%s WHERE NOT is_demo AND name='Gutu'", (self.one(f"SELECT id FROM dvs_units WHERE {parent}")['id'],))
            self.assertEqual(len([x for x in ld.problems(self.c) if 'Gutu' in x]), 2, parent)
        self.c.execute("UPDATE dvs_units SET parent_id=99999999 WHERE NOT is_demo AND kind='national'")
        self.assertTrue([x for x in ld.problems(self.c) if x.startswith('Not on') and 'Zimbabwe' in x])
        self.c.execute("INSERT INTO dvs_units (kind, name, parent_id, is_demo) VALUES ('district','Atlantis',NULL,FALSE)")
        self.assertTrue([x for x in ld.problems(self.c) if 'Atlantis' in x])
        # the sign-up form offers the same districts, each under its own province
        page = open(os.path.join(os.path.dirname(pfuma.__file__), '..', 'src', 'components', 'IntelAI', 'AuthPortal.jsx'), encoding='utf-8').read()
        block = page[page.index('const DISTRICTS = {'):]; block = block[:block.index('};')]
        form = {p: re.findall(r"'([^']+)'", names) for p, names in re.findall(r"'([^']+)':\s*\[(.*?)\]", block)}
        find = zrp.district_finder()
        self.assertEqual({p: {find(d)[0] for d in ds} for p, ds in form.items()},
                         {p: {find(d)[0] for d in ds} for g in (districts.DISTRICTS, districts.CITIES) for p, ds in g.items()})
        self.assertEqual({d for p in districts.DISTRICTS for d in form[p]}, {d for ds in districts.DISTRICTS.values() for d in ds})

    def test_a_real_vet_and_a_demo_vet_never_share_records(self):
        ld, _ = self.real_offices()
        demo_farm, uid = self.uid['farmer'], self.uid['private']
        user = self.one("SELECT avatar_seed, province, district FROM users WHERE id=%s", uid); farmer = self.one("SELECT avatar_seed, province, district FROM users WHERE id=%s", demo_farm)
        def put(i, u): self.c.execute("UPDATE users SET avatar_seed=%s, province=%s, district=%s WHERE id=%s", (u['avatar_seed'], u['province'], u['district'], i))
        self.addCleanup(put, uid, user); self.addCleanup(put, demo_farm, farmer)
        self.addCleanup(self.c.execute, "DELETE FROM dvs_postings WHERE NOT is_demo")
        put(uid, {'avatar_seed': None, 'province': 'Masvingo', 'district': 'Chiredzi'})
        self.addCleanup(self.c.execute, "UPDATE users SET officer_tier=%s WHERE id=%s", (self.one("SELECT officer_tier t FROM users WHERE id=%s", uid)['t'], uid))
        self.c.execute("UPDATE users SET officer_tier='national' WHERE id=%s", (uid,))
        demo_people = {r['id'] for r in self.all("SELECT id FROM users WHERE avatar_seed=%s", dvs.DEMO_MARKER)}
        demo_permit = self.one("SELECT mp.id FROM movement_permits mp JOIN users u ON u.id=mp.owner_id WHERE mp.status='pending' AND u.avatar_seed=%s AND u.province='Masvingo' LIMIT 1", dvs.DEMO_MARKER)['id']
        def old_pages():      # the pages from before the DVS workspace
            for path, who in (('/movement-permits?status=', 'owner_id'), ('/compliance/cases', 'owner_id'), ('/users', 'id'), ('/animals', 'owner_id'), ('/verifications', 'id'),
                              ('/vet-requests', 'requested_by'), ('/vet/farm-registry', 'id'), ('/cases', 'farmer_id')):
                r = self.http.get(path, headers={'Authorization': f"Bearer {self.tok['private']}"})
                self.assertEqual(r.status_code, 200, path); rows = r.get_json(); rows = rows if isinstance(rows, list) else next(v for v in rows.values() if isinstance(v, list))
                self.assertFalse({x[who] for x in rows} & demo_people - {uid}, path)
            self.call('private', 'PATCH', f'/movement-permits/{demo_permit}/reject', {'reason': 'x'}, 404)
            self.assertFalse(any(f['farmer']['id'] in demo_people for f in self.call('private', 'GET', '/vet/shared-collars')))
        old_pages()
        put(demo_farm, {'avatar_seed': dvs.DEMO_MARKER, 'province': 'Masvingo', 'district': 'Chiredzi'})
        unit = lambda kind, name: self.one("SELECT id FROM dvs_units WHERE kind=%s AND name=%s AND NOT is_demo", kind, name)['id']
        def post(kind, name):
            self.c.execute("DELETE FROM dvs_postings WHERE user_id=%s", (uid,))
            self.c.execute("INSERT INTO dvs_postings (user_id, unit_id, post, permit_rank, starts_on, is_demo) VALUES (%s,%s,'Vet','GVO',%s,FALSE)", (uid, unit(kind, name), ago(1)))
        farms = lambda who: {f['id'] for f in self.call(who, 'GET', '/dvs/farms')['farms']}
        post('district', 'Chiredzi'); old_pages()
        self.assertIn(demo_farm, farms('district')); self.assertNotIn(demo_farm, farms('private'))
        self.assertEqual((self.call('private', 'GET', '/dvs/orders'), self.call('private', 'GET', '/dvs/permits')['permits']), ([], []))
        self.call('private', 'GET', f"/dvs/tanks/{self.tank['Marula']}", expect=404)
        put(demo_farm, {'avatar_seed': None, 'province': 'Masvingo', 'district': 'Chiredzi'})      # now a real farmer
        self.assertNotIn(demo_farm, farms('district')); self.assertIn(demo_farm, farms('private'))
        put(demo_farm, {'avatar_seed': dvs.DEMO_MARKER, 'province': 'Masvingo', 'district': 'Chiredzi'})
        post('national', 'Zimbabwe'); old_pages()
        self.call('private', 'GET', '/dvs/overview'); self.assertNotIn(demo_farm, farms('private'))
        offices = {w: {u['id'] for u in self.call(w, 'GET', '/dvs/queries')['units']} for w in ('private', 'national')}
        self.assertEqual((len(offices['private']), len(offices['national'])), (68, 68)); self.assertFalse(offices['private'] & offices['national'])
        self.call('private', 'POST', '/dvs/queries', {'unit_id': min(offices['national']), 'subject': 'x', 'message': 'y'}, 400)
        # loading the real list changes nothing for a demo permit: it still meets the demo district's orders
        c = self.db.cursor(); demo_d = self.one("SELECT id FROM dvs_units WHERE kind='district' AND name='Chiredzi' AND is_demo")['id']
        seen = []
        class Spy:
            def execute(s, sql, a=()): seen.append((sql, a)); return c.execute(sql, a)
            def __getattr__(s, n): return getattr(c, n)
        p = self.one("SELECT mp.* FROM movement_permits mp JOIN users u ON u.id=mp.owner_id WHERE mp.from_district='Chiredzi' AND u.avatar_seed=%s LIMIT 1", dvs.DEMO_MARKER)
        dvs.permit_checks(Spy(), p)
        self.assertTrue([1 for s, a in seen if 'dvs_orders' in s and demo_d in a])

    def test_a_posting_that_is_not_linked_says_so(self):
        d = self.one("SELECT id, parent_id FROM dvs_units WHERE kind='district' AND name='Chiredzi' AND is_demo")
        self.addCleanup(self.c.execute, "UPDATE dvs_units SET parent_id=%s, is_demo=TRUE WHERE id=%s", (d['parent_id'], d['id']))
        vet = {'Authorization': f"Bearer {self.tok['district']}"}
        for change in ("parent_id=NULL", "parent_id=99999999", f"parent_id={d['parent_id']}, is_demo=FALSE"):
            self.c.execute(f"UPDATE dvs_units SET {change} WHERE id=%s", (d['id'],))
            for path in ('/dvs/me', '/dvs/overview', '/dvs/farms', '/compliance/cases'):
                r = self.http.get(path, headers=vet)
                self.assertEqual((r.status_code, r.get_json()['error']), (409, dvs.NOT_LINKED), path)
            r = self.http.post('/broadcasts', json={'title': 'x', 'message': 'y', 'target_role': 'Farmer'}, headers=vet)
            self.assertEqual(r.status_code, 409)
        import load_districts
        flagged = lambda: [x for x in load_districts.problems(self.c) if x.startswith('DVS posting')]
        self.assertTrue(flagged())
        self.c.execute("UPDATE dvs_units SET parent_id=%s, is_demo=TRUE WHERE id=%s", (d['parent_id'], d['id']))
        self.assertFalse(flagged())
        me = self.uid['district']
        self.addCleanup(self.c.execute, "UPDATE users SET avatar_seed=%s WHERE id=%s", (dvs.DEMO_MARKER, me))
        self.addCleanup(self.c.execute, "UPDATE dvs_postings SET unit_id=%s, is_demo=TRUE WHERE user_id=%s", (d['id'], me))
        def bad():
            self.assertEqual(self.call('district', 'GET', '/dvs/me', expect=409)['error'], dvs.NOT_LINKED); self.assertEqual(len(flagged()), 1)
        self.c.execute("UPDATE dvs_postings SET unit_id=99999999 WHERE user_id=%s", (me,)); bad()      # the office itself is missing
        self.c.execute("UPDATE dvs_postings SET unit_id=%s WHERE user_id=%s", (d['id'], me))
        self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (me,)); bad()                  # a real vet in a demo post
        self.c.execute("UPDATE users SET avatar_seed=%s WHERE id=%s", (dvs.DEMO_MARKER, me))
        self.real_offices()
        real = self.one("SELECT id FROM dvs_units WHERE kind='district' AND name='Chiredzi' AND NOT is_demo")['id']
        self.c.execute("UPDATE dvs_postings SET unit_id=%s, is_demo=FALSE WHERE user_id=%s", (real, me)); bad()      # a demo vet in a real post

    def test_an_officer_who_is_shut_out_gets_no_notices(self):
        self.real_offices()
        unit = lambda demo, kind='district': self.one(f"SELECT id FROM dvs_units WHERE kind='{kind}' AND name=%s AND is_demo=%s", 'Chiredzi' if kind == 'district' else 'Masvingo', demo)['id']
        demo_d, real_d, vet, good = unit(True), unit(False), self.uid['private'], self.uid['district']
        was = self.one("SELECT avatar_seed, verification_status, account_status, role, officer_tier FROM users WHERE id=%s", vet)
        def user(**v): self.c.execute(f"UPDATE users SET {', '.join(f'{x}=%s' for x in v)} WHERE id=%s", (*v.values(), vet))
        self.addCleanup(user, **was)
        self.addCleanup(self.c.execute, "DELETE FROM dvs_postings WHERE user_id=%s", (vet,))
        home = self.one("SELECT parent_id FROM dvs_units WHERE id=%s", demo_d)['parent_id']
        self.addCleanup(self.c.execute, "UPDATE dvs_units SET parent_id=%s WHERE id=%s", (home, demo_d))
        mark = self.one("SELECT COALESCE(MAX(id),0) i FROM notifications")['i']
        self.addCleanup(self.c.execute, "DELETE FROM notifications WHERE id>%s", (mark,))
        def post(u, demo, start=1, **v):
            v = {'user_id': vet, 'unit_id': u, 'post': 'Vet', 'starts_on': ago(start), 'is_demo': demo, **v}
            self.c.execute(f"INSERT INTO dvs_postings ({', '.join(v)}) VALUES ({dvs.marks(v)})", (*v.values(),))
        def told(n=1):      # one question to the demo district: rows for (the vet under test, the district vet)
            top = self.one("SELECT COALESCE(MAX(id),0) i FROM notifications")['i']
            self.call('national', 'POST', '/dvs/queries', {'unit_id': demo_d, 'subject': 'x', 'message': 'y'}, 201)
            return [self.one("SELECT COUNT(*) n FROM notifications WHERE id>%s AND user_id=%s AND type='dvs_query'", top, i)['n'] for i in (vet, good)]
        demo, clear = dvs.DEMO_MARKER, lambda: self.c.execute("DELETE FROM dvs_postings WHERE user_id=%s", (vet,))
        user(avatar_seed=demo, verification_status='verified', account_status='active'); post(demo_d, True)
        self.assertEqual(told(), [1, 1])                                                       # posted correctly
        for wrong in ({'avatar_seed': None}, {'verification_status': 'pending'}, {'account_status': 'suspended'}, {'role': 'Farmer'}):
            user(**wrong); self.assertEqual(told(), [0, 1], wrong); user(**{x: was[x] for x in wrong} | {'avatar_seed': demo, 'verification_status': 'verified', 'account_status': 'active'})
        clear(); post(demo_d, False); self.assertEqual(told(), [0, 1])                         # a real posting in a demo office
        user(avatar_seed=None); self.assertEqual(told(), [0, 1])                               # and with a real account
        user(avatar_seed=demo); clear(); post(demo_d, True, 30); post(unit(True, 'province'), True)
        self.assertEqual(told(), [0, 1])                                                       # has since moved to the province
        self.assertIn(vet, dvs.staff_at(self.c, [unit(True, 'province')]))
        clear(); post(demo_d, True, -1); self.assertEqual(told(), [0, 1])                      # starts tomorrow
        clear(); post(demo_d, True, 9, ends_on=ago(1)); self.assertEqual(told(), [0, 1])       # ended yesterday
        # a demo vet in a real office, beside a real vet: only the real one is staff there
        clear(); post(real_d, True); self.assertEqual(dvs.staff_at(self.c, [real_d]), set())
        clear(); post(real_d, False); self.assertEqual(dvs.staff_at(self.c, [real_d]), set())
        user(avatar_seed=None); self.assertEqual(dvs.staff_at(self.c, [real_d]), {vet})
        user(avatar_seed=demo); clear(); post(demo_d, True)
        for parent in (None, 99999999, unit(False, 'province')):                               # the office has lost its province
            self.c.execute("UPDATE dvs_units SET parent_id=%s WHERE id=%s", (parent, demo_d))
            self.assertEqual(told(), [0, 0], parent)                                           # and the question is still saved
        self.c.execute("UPDATE dvs_units SET parent_id=%s WHERE id=%s", (home, demo_d))
        # a tank reaches its field officer, until they move on
        tank, field = self.tank['Marula'], self.uid['field']
        self.assertIn(field, dvs.staff_at(self.c, [], tank))
        self.c.execute("INSERT INTO dvs_postings (user_id, unit_id, post, starts_on, is_demo) VALUES (%s,%s,'Vet',%s,TRUE)", (field, demo_d, ago(0)))
        self.addCleanup(self.c.execute, "DELETE FROM dvs_postings WHERE id=%s", (self.c.lastrowid,))
        self.assertNotIn(field, dvs.staff_at(self.c, [], tank))
        # the older pages use the same test, and keep vets who have no posting
        clear(); self.assertEqual(officers.reachable(self.c, [vet, good]), [vet, good])
        heard = []; warn = lambda: (heard.clear(), collars.notify_shared_vets(self.c, lambda c, i, *a, **kw: heard.append(i), self.uid['farmer'], 'x', 'y'))
        place = self.one("SELECT province, jurisdiction_province FROM users WHERE id=%s", vet); self.addCleanup(user, **place)
        user(jurisdiction_province=self.one("SELECT province p FROM users WHERE id=%s", self.uid['farmer'])['p'], officer_tier='field')
        warn(); self.assertIn(vet, heard)
        post(real_d, True); self.assertEqual(officers.reachable(self.c, [vet, good]), [good])
        warn(); self.assertNotIn(vet, heard); self.assertTrue(heard)

    def test_a_demo_rule_and_a_real_rule_with_one_code(self):
        put = lambda demo: self.c.execute("INSERT INTO dvs_rules (code, title, active, is_demo) VALUES ('test_both','x',TRUE,%s)", (demo,))
        self.addCleanup(self.c.execute, "DELETE FROM dvs_rules WHERE code='test_both'")
        put(False)
        self.assertIsNone(dvs.rule_on(self.c, 'test_both', True)); self.assertFalse(dvs.rule_on(self.c, 'test_both', False)['is_demo'])
        put(True)
        self.assertTrue(dvs.rule_on(self.c, 'test_both', True)['is_demo']); self.assertFalse(dvs.rule_on(self.c, 'test_both', False)['is_demo'])
        with self.assertRaises(pfuma.pymysql.err.IntegrityError):
            put(True)
        # a database made before 2026-12-28 has one copy per code
        self.c.execute("DELETE FROM dvs_rules WHERE code='test_both' AND is_demo")
        self.c.execute("ALTER TABLE dvs_rules DROP INDEX uq_dvs_rule, ADD UNIQUE KEY code (code)")
        dvs.ensure_schema(self.c); dvs.ensure_schema(self.c); put(True)


if __name__ == '__main__':
    unittest.main()
