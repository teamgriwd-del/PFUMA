"""ZRP workspace rules, through the real API and a real database.

Needs a throwaway copy of a seeded database (seed_demo_data.py, seed_dvs_demo.py, then
seed_zrp_demo.py). Skipped unless PFUMA_DB_NAME ends in _test."""
import datetime
import json
import os
import random
import re
import sys
import threading
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
READY = os.environ.get('PFUMA_DB_NAME', '').endswith('_test')
if READY:
    import app as pfuma
    import dvs
    import officers
    import seed_zrp_demo as demo
    import zrp

PHONES = {'team': '0782300801', 'lead': '0782310801', 'district': '0782310802', 'province': '0782310803', 'national': '0782319901', 'marula': '0782310811',
          'baobab_lead': '0782310813', 'sisal': '0782310814', 'plain': '0782300101', 'farmer': '0782220901', 'other_farmer': '0782220902', 'vet': '0782210802'}


def k():
    return uuid.uuid4().hex


@unittest.skipUnless(READY, 'set PFUMA_DB_NAME to a seeded copy ending in _test')
class Zrp(unittest.TestCase):
    def setUp(self):
        import random
        db = demo.connect(); c = db.cursor()          # every test starts from the same story
        demo.MONTHS, demo.VOLUME = 15, .25
        demo.purge(c); demo.seed(c, random.Random(1)); db.commit(); db.close()
        self.db = pfuma.get_db(); self.db.autocommit(True); self.c = self.db.cursor()
        self.u = {w: self.one("SELECT * FROM users WHERE phone=%s", p) for w, p in PHONES.items()}
        self.tok = {w: pfuma.issue_token(u) for w, u in self.u.items()}
        self.story = self.one("SELECT id FROM zrp_cases WHERE client_key='seed-zrp-story'")['id']

    def tearDown(self):
        self.db.close()

    def all(self, sql, *a):
        self.c.execute(sql, a); return self.c.fetchall()

    def one(self, sql, *a):
        self.c.execute(sql, a); return self.c.fetchone()

    def raw(self, who, method, path, data=None):
        return pfuma.app.test_client().open(path, method=method, json=data, headers={'Authorization': f'Bearer {self.tok[who]}'})

    def call(self, who, method, path, data=None, expect=200):
        r = self.raw(who, method, path, data)
        self.assertEqual(r.status_code, expect, f'{who} {method} {path}: {r.get_json(silent=True)}')
        return r.get_json(silent=True)

    def check(self, who='team', expect=201, **over):
        return self.call(who, 'POST', '/zrp/checks', {'client_key': k(), 'clearance_no': demo.CLEARANCE, 'permit_no': demo.PERMIT, 'paper_count': '8', 'counted': '8',
                                                      'tags': demo.TAGS, 'place': 'Masvingo road', **over}, expect)

    def case(self, who='lead', i=None):
        return self.call(who, 'GET', f'/zrp/cases/{i or self.story}')

    def do(self, what, data=None, expect=200, who='lead', i=None):
        return self.call(who, 'POST', f'/zrp/cases/{i or self.story}/{what}', data or {}, expect)

    def secured(self):
        r = self.check(); self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS})
        return self.case()['animals']

    def total(self, who, key):
        return self.call(who, 'GET', '/zrp/overview')['total'][key]

    # ── the whole story ──
    def test_one_complaint_from_roadblock_to_handover(self):
        before = {w: self.total(w, 'open') for w in ('district', 'province', 'national')}
        r = self.check()
        self.assertEqual(r['result'], 'differs')
        state = {x['label']: x['state'] for x in r['data']['lines']}
        self.assertEqual(state.pop('Do the papers belong together'), 'ok')
        self.assertEqual(set(state.values()), {'bad'})
        self.assertEqual(r['data']['cover'], {'counted': 8, 'known': 3, 'unchecked': 5})
        self.assertIn('covers 5', r['data']['lines'][0]['detail'])
        self.assertEqual([t['state'] for t in r['data']['tags']], ['wanted'] * 3)
        self.assertIn('old one was DEMO-RF-0103', r['data']['tags'][2]['detail'])
        self.assertEqual(r['issuing'], 'Marula')
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS})
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS}, 409)      # a second tap
        d = self.case()
        self.assertEqual((d['case']['head'], d['case']['secured'], d['case']['returned']), (3, 3, 0))
        self.assertEqual(self.call('lead', 'GET', '/zrp/overview')['attention'][0]['go']['id'], self.story)
        # counted once, though two districts are involved
        self.assertEqual({w: self.total(w, 'open') for w in before}, before)
        self.assertEqual(self.case('team')['case']['station'], 'Marula')
        self.call('lead', 'POST', f"/zrp/checks/{r['id']}/follow", {'note': 'Register says 5'})
        self.call('lead', 'POST', f"/zrp/checks/{r['id']}/follow", {'note': 'again'}, 409)
        # the farmer hears only what the Officer in Charge approved
        self.do('draft', {'message': 'Three cattle were found. Please come to the station.'}, who='marula')
        mine = lambda: [x for x in self.call('farmer', 'GET', '/theft-reports') if x['station_case']]
        self.assertEqual(mine()[0]['station_case']['updates'], [])
        u = self.case()['updates'][0]['id']
        self.do('send', {'update_id': u, 'how': 'app'}, 403, who='marula')
        self.do('send', {'update_id': u, 'how': 'app'}); self.do('send', {'update_id': u, 'how': 'app'}, 409)
        self.assertIn('Three cattle', mine()[0]['station_case']['updates'][0]['message'])
        self.assertFalse(self.case()['updates'][0]['seen'])
        # handover closes the farmer's own report for that animal, and only that one
        a = d['animals']; give = lambda rows: {'animals': [{'id': x['id'], 'n': 1} for x in rows], 'received_by': 'H. Baloyi', 'reference': 'PR 12'}
        self.do('closed'.replace('closed', 'stage'), {'stage': 'closed', 'note': 'x'}, 409)
        self.do('handover', give(a[:2])); self.do('handover', give(a[:1]), 409)
        self.assertEqual([x['status'] for x in self.all("SELECT status FROM theft_reports WHERE id IN (%s,%s,%s) ORDER BY id", *[x['theft_report_id'] for x in a])], ['recovered', 'recovered', 'open'])
        self.do('handover', give(a[2:]))
        self.assertEqual(self.case('national')['case']['returned'], 3)
        self.assertEqual({w: self.total(w, 'open') for w in before}, before, 'the investigation is still open')

    def test_agreeing_missing_and_unknown_are_different_answers(self):
        good = [x['tag_id'] for x in self.all("SELECT a.tag_id FROM sale_clearances s JOIN animals a ON a.id=s.animal_id WHERE s.clearance_register_no=%s", demo.CLEARANCE)]
        self.assertEqual(self.check(paper_count=5, counted=5, tags=good)['result'], 'agrees')
        self.assertEqual(self.check(clearance_no='NOPE-1', permit_no='', paper_count='', counted=5, tags=[])['result'], 'not_found')
        r = self.check(paper_count=5, counted=5, tags=['UNHEARD-OF'])
        self.assertEqual((r['result'], r['data']['tags'][0]['state']), ('not_found', 'unknown'))
        loose = self.one("SELECT tag_id FROM animals WHERE owner_id=%s AND id NOT IN (SELECT animal_id FROM theft_reports) LIMIT 1", self.u['farmer']['id'])['tag_id']
        self.assertEqual(self.check(paper_count=5, counted=5, tags=[loose])['data']['tags'][0]['state'], 'extra')
        self.c.execute("UPDATE movement_permits SET expires_at=NOW() - INTERVAL 1 DAY WHERE permit_number=%s", (demo.PERMIT,))
        r = self.check(paper_count=5, counted=5, tags=[])
        self.assertIn('ran out', r['data']['lines'][1]['detail']); self.assertEqual(r['result'], 'differs')
        self.check(counted='', expect=400); self.check(clearance_no='', permit_no='', tags=[], expect=400)

    def test_a_check_sent_twice_is_one_check(self):
        key = k(); a, b = self.check(client_key=key), self.check(client_key=key, expect=200)
        self.assertEqual(a['id'], b['id'])
        self.check(who='lead', client_key=key, expect=409)

    # ── who may see and do what ──
    def test_access_follows_the_posting(self):
        for w in ('plain', 'vet', 'farmer'):
            self.call(w, 'GET', '/zrp/overview', expect=403)
        self.assertIsNone(self.call('plain', 'GET', '/zrp/me')['posting'])
        self.call('team', 'GET', f'/zrp/cases/{self.story}', expect=404)             # another station's case
        self.call('sisal', 'GET', f'/zrp/cases/{self.story}', expect=404)
        for w in ('district', 'province', 'national'):
            self.do('note', {'note': 'x'}, 403, who=w)
            self.call(w, 'POST', '/zrp/month-end', {'month': '2026-01'}, 403)
        for w in ('province', 'national'):
            x = self.case(w)['case']
            self.assertEqual((x['reporter'], x['reporter_phone']), (None, None))
            self.assertTrue(all(r['farmer'] is None and r['phone'] is None for r in self.call(w, 'GET', '/zrp/cases')['loose']))
            self.assertTrue(all(r['reporter'] is None for r in self.call(w, 'GET', '/zrp/cases')['cases']))
        for what in ('assign', 'review', 'stage', 'handover'):
            self.do(what, {}, 403, who='marula')
        self.c.execute("UPDATE zrp_postings SET ends_on=%s WHERE user_id=%s", (dvs.today() - datetime.timedelta(1), self.u['lead']['id']))
        self.call('lead', 'GET', '/zrp/overview', expect=403)

    def test_a_former_officer_keeps_only_a_private_persons_pages(self):
        plain = {'vet': pfuma.app.test_client(), 'lead': pfuma.app.test_client()}
        closed = lambda r: isinstance(r.get_json(silent=True), dict) and r.get_json().get('error') in (officers.ENDED, officers.WAITING)
        def every_route(who, words):
            """Tries every page there is. Returns the ones still open to `who`."""
            still = set()
            for rule in pfuma.app.url_map.iter_rules():
                path = re.sub(r'<[^>]*>', '999999', rule.rule)
                for m in rule.methods - {'HEAD', 'OPTIONS'}:
                    if rule.endpoint == 'static' or plain[who].open(path, method=m).status_code != 401:      # needs no login
                        continue
                    r = self.raw(who, m, path, None if m == 'GET' else {})
                    if closed(r):
                        self.assertEqual((r.status_code, r.get_json()['error']), (403, words), rule.rule)
                    else:
                        still.add(rule.rule)
            return still
        far = self.one("""SELECT s.id FROM sale_clearances s JOIN users u ON u.id=s.seller_id JOIN animals a ON a.id=s.animal_id AND a.owner_id=u.id
                           WHERE s.status='pending' AND u.avatar_seed=%s AND u.district<>'Chiredzi' LIMIT 1""", dvs.DEMO_MARKER)['id']
        permit = self.one("""SELECT mp.id FROM movement_permits mp JOIN users u ON u.id=mp.owner_id WHERE mp.status='pending' AND u.avatar_seed=%s
                              AND u.province=%s AND mp.from_district<>'Chiredzi' LIMIT 1""", dvs.DEMO_MARKER, self.u['vet']['province'])['id']
        listing = self.one("SELECT id FROM marketplace_listings ORDER BY id LIMIT 1")['id']
        refuse = {'vet': lambda: self.raw('vet', 'PATCH', f'/movement-permits/{permit}/reject', {'reason': 'x'}).status_code, 'lead': lambda: self.clear('lead', far)}
        chats = {'lead': self.u['farmer']['id'], 'vet': self.one("SELECT id FROM users WHERE phone='0782200101'")['id']}      # each may read these people's full record while serving
        def contact(who):
            i = self.raw(who, 'POST', '/conversations', {'other_user_id': chats[who]}).get_json()
            return self.call(who, 'GET', f"/conversations/{i.get('id') or i['conversation_id']}/contact")
        serving = {w: refuse[w]() for w in refuse}; self.assertEqual(serving, {'vet': 403, 'lead': 403})      # outside their area
        yesterday, tomorrow = (dvs.today() + datetime.timedelta(d) for d in (-1, 1))
        for who, table in (('lead', 'zrp_postings'), ('vet', 'dvs_postings')):
            u = self.u[who]['id']; p = self.one(f"SELECT starts_on FROM {table} WHERE user_id=%s", u)
            self.assertFalse(closed(self.raw(who, 'GET', '/users'))); self.assertIn('next_of_kin_name', contact(who))
            try:
                for i, (col, v) in enumerate((('revoked_at', yesterday), ('ends_on', yesterday), ('starts_on', tomorrow))):
                    self.c.execute(f"UPDATE {table} SET {col}=%s WHERE user_id=%s", (v, u))
                    self.assertEqual(refuse[who](), 403, col)
                    for path in ('/clearances', '/movement-permits', '/compliance/cases', '/users', '/theft-reports', '/verifications', f'/listings/{listing}/bids'):
                        self.assertTrue(closed(self.raw(who, 'GET', path)), path)
                    for path in ('/auth/me', '/notifications', '/conversations', '/listings'):
                        self.call(who, 'GET', path)
                    self.assertTrue(closed(self.raw(who, 'GET', '/transfers')))
                    self.assertNotIn('next_of_kin_name', contact(who))
                    if not i:      # the full walk once per officer
                        still = every_route(who, officers.ENDED)
                        self.assertTrue(still and all(r.startswith(officers.PERSONAL) for r in still), still)
                    self.c.execute(f"UPDATE {table} SET revoked_at=NULL, ends_on=NULL, starts_on=%s WHERE user_id=%s", (p['starts_on'], u))
                self.c.execute("UPDATE users SET verification_status='pending' WHERE id=%s", (u,))
                self.assertEqual(self.call(who, 'GET', '/clearances', expect=403)['error'], officers.WAITING)
                self.c.execute("UPDATE users SET verification_status='verified' WHERE id=%s", (u,))
            finally:
                self.c.execute(f"UPDATE {table} SET revoked_at=NULL, ends_on=NULL, starts_on=%s WHERE user_id=%s", (p['starts_on'], u))
                self.c.execute("UPDATE users SET verification_status='verified' WHERE id=%s", (u,))
            self.call(who, 'GET', '/clearances')                                       # posted again
        self.assertEqual(self.one("SELECT status FROM sale_clearances WHERE id=%s", far)['status'], 'pending')
        self.assertEqual(self.one("SELECT status FROM movement_permits WHERE id=%s", permit)['status'], 'pending')
        self.c.execute("DELETE FROM zrp_postings WHERE user_id=%s", (self.u['plain']['id'],))
        for path in ('/clearances', '/theft-reports', '/verifications'):               # never posted: as before
            self.call('plain', 'GET', path)

    def test_holding_station_sees_but_does_not_run_the_case(self):
        self.secured()
        self.assertEqual(self.case('team')['case']['own'], False)
        self.do('note', {'note': 'x'}, 403, who='team'); self.do('handover', {}, 403, who='baobab_lead')

    # ── farmers' own reports ──
    def test_a_farmers_report_is_taken_by_one_station(self):
        loose = self.call('lead', 'GET', '/zrp/cases')['loose']
        self.assertEqual(len(loose), 1)
        self.assertEqual(self.call('team', 'GET', '/zrp/cases')['loose'], [], 'another district')
        new = {'client_key': k(), 'kind': 'theft', 'rrb_no': '50001', 'report_ids': [loose[0]['id']]}
        i = self.call('lead', 'POST', '/zrp/cases', new, 201)['id']
        self.assertEqual(self.call('lead', 'POST', '/zrp/cases', new)['id'], i)                     # retry
        self.call('sisal', 'POST', '/zrp/cases', {**new, 'client_key': k()}, 409)
        self.assertEqual(self.call('other_farmer', 'GET', '/theft-reports')[0]['station_case']['rrb_no'], '50001')
        self.call('other_farmer', 'PATCH', f"/theft-reports/{loose[0]['id']}", {'status': 'withdrawn'})
        d = self.case(i=i); a = d['animals'][0]                                      # the farmer spoke; the station still decides
        self.assertEqual((a['farmer_says'], a['withdrawn'], d['case']['head']), ('withdrawn', 0, 1))
        self.assertIn('Confirm', [x['tag'] for x in self.call('lead', 'GET', '/zrp/overview')['attention']])
        self.do('release', {'row_id': a['id'], 'note': 'x'}, 403, who='marula', i=i); self.do('release', {'row_id': a['id']}, 400, i=i)
        self.do('release', {'row_id': a['id'], 'note': 'Came to the station'}, i=i); self.do('release', {'row_id': a['id'], 'note': 'again'}, 400, i=i)
        self.assertEqual(self.case(i=i)['case']['head'], 0)

    def test_farmer_marking_it_back_updates_the_case(self):
        rid = self.case()['animals'][0]['theft_report_id']
        self.call('farmer', 'PATCH', f'/theft-reports/{rid}', {'status': 'recovered'})
        d = self.case(); self.assertEqual((d['animals'][0]['farmer_says'], d['animals'][0]['farmer_has']), ('recovered', 0))
        self.do('release', {'row_id': d['animals'][1]['id'], 'note': 'x'}, 400)
        self.do('release', {'row_id': d['animals'][0]['id'], 'note': 'Seen at the kraal'})
        d = self.case()
        self.assertEqual((d['case']['head'], d['case']['secured'], d['case']['returned'], d['animals'][0]['farmer_has']), (3, 0, 0, 1), 'police never had it')
        self.call('farmer', 'PATCH', f'/theft-reports/{rid}', {'status': 'recovered'}, 409)
        self.do('secure', {'place': 'Bush', 'animals': [{'id': d['animals'][0]['id'], 'n': 1}]}, 400)

    # ── what the second review found ──
    def test_a_farmer_cannot_undo_a_stations_own_hold(self):
        for first in ('station', 'farmer'):
            a, accept = self.on_sale(); mine = f"/animals/{a['id']}/report-stolen"
            if first == 'farmer': self.call('farmer', 'POST', mine, {}, 201)
            i = self.report(a['tag_id'])['id']
            if first == 'station': self.call('farmer', 'POST', mine, {}, 201)
            for status in ('withdrawn', 'recovered'):
                rep = self.one("SELECT id FROM theft_reports WHERE animal_id=%s AND status='open'", a['id'])['id']
                self.call('farmer', 'PATCH', f'/theft-reports/{rep}', {'status': status})
                self.assertIn('ask them to confirm', self.call('farmer', 'PATCH', accept, None, 409)['error'], (first, status))
                self.call('farmer', 'POST', f"/animals/{a['id']}/transfer", {}, 409)
                self.assertEqual(self.case(i=i)['case']['head'], 1)
                if status == 'withdrawn':
                    self.call('farmer', 'POST', mine, {}, 201)                                # reported again: still one case
                    self.assertIsNone(self.case(i=i)['animals'][0]['farmer_says'])
                    self.assertNotIn(a['id'], [x['animal_id'] for x in self.call('lead', 'GET', '/zrp/cases')['loose']])
            r = self.check(clearance_no='', permit_no='', paper_count='', counted=1, tags=[a['tag_id']])
            self.assertEqual(r['data']['tags'][0]['state'], 'wanted', 'still looked for')
            row = self.case(i=i)['animals'][0]['id']
            self.do('release', {'row_id': row, 'note': 'Seen at home'}, i=i)
            self.assertEqual(self.case(i=i)['case']['secured'], 0)
            self.call('farmer', 'PATCH', accept, None, 200)
            self.doCleanups()

    def test_custody_after_the_farmer_withdrew_is_still_a_handover(self):
        a, _ = self.on_sale(); i = self.report(a['tag_id'])['id']
        self.call('farmer', 'POST', f"/animals/{a['id']}/report-stolen", {}, 201)
        r = self.check(clearance_no='', permit_no='', paper_count='', counted=1, tags=[a['tag_id']])
        rep = self.one("SELECT id FROM theft_reports WHERE animal_id=%s AND status='open'", a['id'])['id']
        self.call('farmer', 'PATCH', f'/theft-reports/{rep}', {'status': 'withdrawn'})
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': [a['tag_id']]})
        row = self.case(i=i)['animals'][0]
        self.do('release', {'row_id': row['id'], 'note': 'x'}, 409, i=i)
        self.do('handover', {'animals': [{'id': row['id'], 'n': 1}], 'received_by': 'H', 'reference': 'PR'}, i=i)
        self.assertEqual(self.case(i=i)['case']['returned'], 1)

    def test_one_odd_line_on_a_clearance_is_not_green(self):
        row = self.one("SELECT id, movement_permit_number, buyer_destination FROM sale_clearances WHERE clearance_register_no=%s ORDER BY id LIMIT 1 OFFSET 2", demo.CLEARANCE)
        def result(where, a, **sets):
            before = self.all("SELECT id, movement_permit_number, buyer_destination FROM sale_clearances WHERE clearance_register_no=%s", demo.CLEARANCE)
            for f, v in sets.items():
                self.c.execute(f"UPDATE sale_clearances SET {f}=%s WHERE {where}", (v, a))
            r = self.good()
            for b in before:
                self.c.execute("UPDATE sale_clearances SET movement_permit_number=%s, buyer_destination=%s WHERE id=%s", (b['movement_permit_number'], b['buyer_destination'], b['id']))
            return r['result'], next(x['state'] for x in r['data']['lines'] if 'together' in x['label'])
        one, every = ('id=%s', row['id']), ('clearance_register_no=%s', demo.CLEARANCE)
        self.assertEqual(result(*one, movement_permit_number='V27-OTHER'), ('differs', 'bad'))
        self.assertEqual(result(*one, buyer_destination='Gutu'), ('partial', 'review'))
        self.assertEqual(result(*one, movement_permit_number=None), ('partial', 'review'))
        self.assertEqual(result(*one, buyer_destination=''), ('partial', 'review'))
        self.assertEqual(result(*every, movement_permit_number=None, buyer_destination=None), ('partial', 'review'))
        self.assertEqual(self.good()['result'], 'agrees')

    def test_papers_must_name_the_same_district(self):
        sale = self.all("SELECT id, buyer_destination FROM sale_clearances WHERE clearance_register_no=%s ORDER BY id", demo.CLEARANCE)
        permit = self.one("SELECT to_district, from_district FROM movement_permits WHERE permit_number=%s", demo.PERMIT)
        def result(to, line, start='Chiredzi'):      # one of the five animals goes to `line`, the rest to `to`
            self.c.execute("UPDATE movement_permits SET to_district=%s, from_district=%s WHERE permit_number=%s", (to, start, demo.PERMIT))
            for x in sale: self.c.execute("UPDATE sale_clearances SET buyer_destination=%s WHERE id=%s", (line if x is sale[2] else to, x['id']))
            r = self.good(); return r['result'], next(x['detail'] for x in r['data']['lines'] if 'together' in x['label'])
        try:
            for to, line in (('Masvingo', 'Gutu, Masvingo Province'), ('Masvingo', 'Gutu, Masvingo'), ('Gutu', 'Masvingo'), ('Harare North', 'Harare South'), ('Harare', 'Harare North'),
                             ('Gokwe North', 'Gokwe South'), ('Masvingo', 'Masvingo Province'), ('Masvingo Province', 'Masvingo Province'), ('Mutoko', 'Mashonaland East'),
                             ('Masvingo', 'Rest Farm'), ('Masvingo', 'Gutu or Zaka'), ('Gutu', 'Gutu or Masvingo District'), ('Gutu', 'Gutu, Midlands Province'),
                             ('Gutu', 'Gutu, Midlands'), ('Gutu', 'Gutu, Masvingo'), ('Gutu', 'Gutu/Rest Farm'), ('Gutu', 'Gutu or Rest Farm'), ('Gutu', 'Gutu, Midland Province'),
                             ('Mutare Rural District', 'Mutare Urban District'), ('Chiredzi Rural', 'Chiredzi Urban'), ('Mutare', 'Mutare City'), ('Mutare', 'Mutare Rural'),
                             ('Harare', 'Harare Rural'), ('Makoni', 'Rusape'), ('Makoni', 'Rusape, Makoni'), ('Gutu', 'Gutu Urban'), ('Gutu', 'Gutu Town'), ('Mutare', 'Mutare, Urban'),
                             ('Mutare Rural', 'Mutare Rural, Urban'), ('Mutare Rural', 'Mutare peri-urban'), ('Gutu, Mash East', 'Gutu, Mash East'), ('Gutu', 'Gutu District, Rest District'), ('Gutu', 'not Gutu')):
                self.assertEqual(result(to, line)[0], 'partial', (to, line))
            for to, line in (('Masvingo', 'MASVINGO district'), ('Gutu', 'Gutu, Masvingo Province'), ('Gutu', 'Gutu District, Masvingo Province'), ('Masvingo', 'Masvingo District, Masvingo Province'), ('Gutu', 'Sale pens, Gutu Rural'), ('Harare North', 'Harare (North)'),
                             ('Mount Darwin', 'Mt. Darwin, Mashonaland Central'), ('Gokwe South', 'Gokwe South, Midlands'), ('Mutare Urban', 'Mutare City, Manicaland'),
                             ('Mutare Rural', 'MUTARE (Rural) District'), ('Harare', 'Harare City'), ('Rusape', 'Rusape Town'), ('Shurugwi Urban', 'Shurugwi Town')):
                self.assertEqual(result(to, line), ('agrees', 'Same person, same start and same destination'), (to, line))
            r = result('Masvingo', 'Masvingo', 'Zaka'); self.assertEqual(r[0], 'partial'); self.assertIn("starts in a different district", r[1])
            for start in ('Chiredzi Urban', 'Chiredzi Rural', 'Home', 'Gokwe', 'Chiredzi or Zaka', 'Chiredzi, Midlands', ''):
                r = result('Masvingo', 'Masvingo', start); self.assertEqual(r[0], 'partial', start); self.assertIn("couldn't be compared", r[1])
        finally:
            self.c.execute("UPDATE movement_permits SET to_district=%s, from_district=%s WHERE permit_number=%s", (*permit.values(), demo.PERMIT))
            for x in sale: self.c.execute("UPDATE sale_clearances SET buyer_destination=%s WHERE id=%s", (x['buyer_destination'], x['id']))

    def test_road_checks_read_districts_without_the_office_list(self):
        import zrp
        def read():
            find = zrp.district_finder()
            return [find(x) for x in ('Harare', 'Bulawayo Urban', 'Chitungwiza', 'Epworth', 'Gutu', 'Centenary', 'Wedza', 'UMP district', 'Harare, Bulawayo', 'Bulawayo, Midlands', 'Bulawayo Rural')]
        want = [('harare',), ('bulawayo',), ('chitungwiza',), ('epworth',), ('gutu',), ('muzarabani',), ('hwedza',), ('uzumba maramba pfungwe',), None, None, None]
        self.assertEqual(read(), want)
        self.c.execute("UPDATE dvs_units SET kind=CONCAT('x', kind)")      # as if the office list were empty
        try: self.assertEqual(read(), want)
        finally: self.c.execute("UPDATE dvs_units SET kind=SUBSTRING(kind, 2)")

    def test_a_police_posting_that_is_not_linked_says_so(self):
        import dvs
        s = self.one("SELECT u.id, u.parent_id FROM zrp_units u JOIN zrp_postings p ON p.unit_id=u.id WHERE p.user_id=%s", self.u['lead']['id'])
        self.c.execute("UPDATE zrp_units SET parent_id=NULL WHERE id=%s", (s['id'],))
        try:
            for path in ('/zrp/me', '/zrp/overview', '/clearances'):
                self.assertEqual(self.call('lead', 'GET', path, expect=409)['error'], dvs.NOT_LINKED)
            self.c.execute("UPDATE zrp_units SET parent_id=%s WHERE id=%s", (s['parent_id'], s['id']))
            me = self.u['lead']['id']; bad = lambda: self.assertEqual(self.call('lead', 'GET', '/zrp/me', expect=409)['error'], dvs.NOT_LINKED)
            self.c.execute("UPDATE zrp_postings SET unit_id=99999999 WHERE user_id=%s", (me,)); bad()
            self.c.execute("UPDATE zrp_postings SET unit_id=%s WHERE user_id=%s", (s['id'], me))
            self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (me,)); bad()      # a real officer in a demo post
        finally:
            self.c.execute("UPDATE zrp_units SET parent_id=%s WHERE id=%s", (s['parent_id'], s['id']))
            self.c.execute("UPDATE zrp_postings SET unit_id=%s WHERE user_id=%s", (s['id'], self.u['lead']['id']))
            self.c.execute("UPDATE users SET avatar_seed=%s WHERE id=%s", (dvs.DEMO_MARKER, self.u['lead']['id']))

    def test_an_officer_who_is_shut_out_gets_no_notices(self):
        x, lead = self.u['plain'], self.u['lead']; home = self.one("SELECT u.id, u.parent_id FROM zrp_units u JOIN zrp_postings p ON p.unit_id=u.id WHERE p.user_id=%s", lead['id'])
        other = self.one("SELECT id FROM zrp_units WHERE name='Baobab' AND is_demo")['id']
        old = self.all("SELECT * FROM zrp_postings WHERE user_id=%s", x['id'])
        def user(**v): self.c.execute(f"UPDATE users SET {', '.join(f'{f}=%s' for f in v)} WHERE id=%s", (*v.values(), x['id']))
        def clear(): self.c.execute("DELETE FROM zrp_postings WHERE user_id=%s", (x['id'],))
        def add(v): self.c.execute(f"INSERT INTO zrp_postings ({', '.join(v)}) VALUES ({dvs.marks(v)})", (*v.values(),))
        def post(unit=home['id'], demo=True, start=1, lead=True):
            add({'user_id': x['id'], 'unit_id': unit, 'post': 'Test', 'line': 'command', 'in_charge': lead, 'starts_on': dvs.today() - datetime.timedelta(days=start), 'is_demo': demo})
        top = lambda: self.one("SELECT COALESCE(MAX(id),0) i FROM notifications")['i']
        def told(who='marula'):      # a new report at Marula: rows for (the officer under test, the Officer in Charge)
            t = top(); self.report('', who)
            return [self.one("SELECT COUNT(*) n FROM notifications WHERE id>%s AND user_id=%s AND title='New livestock report'", t, i)['n'] for i in (x['id'], lead['id'])]
        def named(): return x['id'] in {s['id'] for s in self.case()['staff']}, x['full_name'] in {p['name'] for p in self.call('lead', 'GET', '/zrp/posts')['posts']}
        fine = {'avatar_seed': dvs.DEMO_MARKER, 'verification_status': 'verified', 'account_status': 'active', 'role': 'Police'}
        first = top()
        try:
            clear(); user(**fine); post(); self.assertEqual((told(), named()), ([1, 1], (True, True)))
            for wrong in ({'avatar_seed': None}, {'verification_status': 'pending'}, {'account_status': 'suspended'}, {'role': 'Farmer'}):
                user(**wrong); self.assertEqual((told(), named()), ([0, 1], (False, False)), wrong); user(**fine)
            self.assertEqual(officers.reachable(self.c, [x['id'], lead['id']]), [x['id'], lead['id']])
            clear(); post(demo=False); self.assertEqual((told(), named()), ([0, 1], (False, False)))      # a real posting in a demo station
            self.assertEqual(officers.reachable(self.c, [x['id'], lead['id']]), [lead['id']])
            user(avatar_seed=None); self.assertEqual((told(), named()), ([0, 1], (False, False)))         # and with a real account
            user(**fine); clear(); post(start=30); post(other); self.assertEqual((told(), named()), ([0, 1], (False, False)))      # has since moved
            clear(); post(start=30); post(lead=False); self.assertEqual((told(), named()), ([0, 1], (True, True)))                  # no longer in charge
            # the older pages: an outbreak to verify, and a farmer's theft report
            user(officer_tier='national')
            beast = self.one("""SELECT a.id FROM animals a WHERE a.owner_id=%s AND NOT EXISTS (SELECT 1 FROM theft_reports r WHERE r.animal_id=a.id)
                                 AND NOT EXISTS (SELECT 1 FROM zrp_case_animals z WHERE z.animal_id=a.id) LIMIT 1""", self.u['other_farmer']['id'])['id']
            def older():
                t = top()
                self.call('vet', 'POST', '/outbreaks', {'disease_name': 'Test', 'province': 'Masvingo'})
                self.call('other_farmer', 'POST', f'/animals/{beast}/report-stolen', {}, 201)
                n = {r['type'] for r in self.all("SELECT type FROM notifications WHERE id>%s AND user_id=%s", t, x['id'])}
                self.c.execute("DELETE FROM theft_reports WHERE animal_id=%s", (beast,)); self.c.execute("DELETE FROM outbreaks WHERE disease_name='Test'")
                return n
            clear(); post(); self.assertEqual(older(), {'outbreak_pending_review', 'stock_theft'})
            clear(); post(demo=False); self.assertEqual(older(), set())
            clear(); post()
            for parent in (None, 99999999):      # a station that has lost its district
                self.c.execute("UPDATE zrp_units SET parent_id=%s WHERE id=%s", (parent, home['id']))
                self.assertEqual(zrp.users_at(self.c, home['id']), set()); t = top()
                self.call('team', 'POST', '/zrp/queries', {'unit_id': home['id'], 'subject': 'x', 'message': 'y'}, 403)
                self.assertEqual(top(), t)
        finally:
            self.c.execute("UPDATE zrp_units SET parent_id=%s WHERE id=%s", (home['parent_id'], home['id']))
            clear(); user(officer_tier=x['officer_tier'], **{f: x[f] for f in fine}); [add(r) for r in old]
            self.c.execute("DELETE FROM notifications WHERE id>%s", (first,))

    def test_a_shared_surname_is_not_enough_to_pick_an_account(self):
        f = self.u['farmer']; last = f['full_name'].split()[-1]
        to = lambda i: self.one("SELECT farmer_id FROM zrp_cases WHERE id=%s", i)['farmer_id']
        rep = lambda name, expect=201, **kw: self.report('', expect=expect, reporter=name, reporter_phone=f['phone'], **kw)
        one = k(); asked = rep(f'Tendekai {last}', 409, client_key=one); yes = asked['confirm']
        self.assertNotIn(f['full_name'], asked['error']); self.assertIn(last, asked['error']); self.assertIn('Is it the same person?', asked['error'])
        self.assertIsNone(to(rep(f'Tendekai {last}', link_account=False)['id']))
        rep(f'Tendekai {last}', 409, link_account=True)                      # a yes to no question
        rep(f'Tendekai {last}', 409, link_account=yes)                       # another report's yes
        self.assertNotEqual(rep(f'Rudo {last}', 409, client_key=one, link_account=yes)['confirm'], yes)      # another reporter's yes
        self.assertEqual(to(rep(f'Tendekai {last}', client_key=one, link_account=yes)['id']), f['id'])
        self.assertNotIn('confirm', rep('Someone Else', 409, link_account=yes))                          # no word in common can't be confirmed
        self.assertEqual(to(rep(f['full_name'].upper())['id']), f['id'])
        self.assertEqual(to(rep(' '.join(reversed(f['full_name'].split())))['id']), f['id'])

    def test_two_shared_names_still_ask_and_tell_nobody(self):
        f = self.u['farmer']; mark = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
        told = lambda: [x['user_id'] for x in self.all("SELECT user_id FROM notifications WHERE id>%s AND title LIKE '%%has your report'", mark)]
        rep = lambda name, expect=201, **kw: self.report('', expect=expect, reporter=name, reporter_phone=f['phone'], **kw)
        try:
            self.c.execute("UPDATE users SET full_name='Rudo Nyasha Moyo' WHERE id=%s", (f['id'],))
            for name in ('Tendai Nyasha Moyo', 'Nyasha Moyo', 'Rudo Nyasha Moyo Ncube', 'R Nyasha Moyo'):
                said = rep(name, 409)['error']; self.assertIn('R••• Nyasha Moyo', said) if name[:2] != 'Ru' else self.assertIn('Rudo', said)
            i = rep('Tendai Nyasha Moyo', link_account=False)['id']
            self.assertIsNone(self.one("SELECT farmer_id FROM zrp_cases WHERE id=%s", i)['farmer_id']); self.assertEqual(told(), [])
            rep('Rudo Nyasha Moyo'); self.assertEqual(told(), [f['id']])
            self.c.execute("UPDATE users SET full_name='Moyo' WHERE id=%s", (f['id'],)); rep('Moyo', 409)      # one name is never enough
        finally:
            self.c.execute("UPDATE users SET full_name=%s WHERE id=%s", (f['full_name'], f['id']))

    def test_the_order_tags_are_read_in_changes_nothing(self):
        tags = self.good_tags(); a = self.one("SELECT id FROM animals WHERE tag_id=%s", tags[0])['id']
        self.c.execute("INSERT INTO animal_eids (animal_id, code, fitted_on, ended_on) VALUES (%s,'DEMO-OLD-2','2026-01-01',CURDATE())", (a,))
        try:
            for order in (['DEMO-OLD-2', *tags], [*tags, 'DEMO-OLD-2'], [tags[0], 'DEMO-OLD-2', *tags[1:]]):
                r = self.good(tags=order)
                self.assertEqual((r['result'], r['data']['cover']), ('partial', {'counted': 5, 'known': 5, 'unchecked': 0}))
        finally: self.c.execute("DELETE FROM animal_eids WHERE code='DEMO-OLD-2'")

    def test_a_corrected_match_stops_custody_from_an_older_check(self):
        a, accept = self.on_sale(); i = self.report(a['tag_id'])['id']
        only = dict(clearance_no='', permit_no='', paper_count='', counted=1, tags=[a['tag_id']])
        old = self.check(**only); self.assertEqual(old['data']['tags'][0]['state'], 'wanted')
        row = self.case(i=i)['animals'][0]['id']
        self.do('unmatch', {'row_id': row, 'note': 'Brand is different'}, i=i)
        self.assertIn('different one', self.call('team', 'POST', f"/zrp/checks/{old['id']}/secure", {'codes': [a['tag_id']]}, 409)['error'])
        self.assertEqual(self.call('team', 'GET', f"/zrp/checks/{old['id']}")['data']['tags'][0]['state'], 'wanted', 'the check stays as it was')
        self.c.execute("INSERT INTO animal_eids (animal_id, code, fitted_on, active_code) VALUES (%s,'DEMO-NEW-3','2026-01-01','DEMO-NEW-3')", (a['id'],))
        try:
            for tags in ([a['tag_id']], ['DEMO-NEW-3', a['tag_id']], [a['tag_id'], 'DEMO-NEW-3']):
                r = self.check(**{**only, 'tags': tags}); t = next(x for x in r['data']['tags'] if x['code'] == a['tag_id'])
                self.assertEqual((t['state'], t['row_id'], r['data']['cover']['known']), ('unsure', None, 0)); self.assertNotEqual(r['result'], 'agrees')
                self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': tags}, 400)
        finally: self.c.execute("DELETE FROM animal_eids WHERE code='DEMO-NEW-3'")
        self.assertEqual(self.case(i=i)['case']['secured'], 0)
        self.call('farmer', 'PATCH', accept, None, 200)

    def test_messages_only_go_to_the_farmer_on_the_case(self):
        f, o = self.u['farmer'], self.u['other_farmer']; loose = self.call('lead', 'GET', '/zrp/cases')['loose'][0]
        mark = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
        to = lambda i: self.one("SELECT farmer_id FROM zrp_cases WHERE id=%s", i)['farmer_id']
        self.assertIn('different PFUMA farmer', self.report(loose['tag_id'], expect=409, reporter=f['full_name'], reporter_phone=f['phone'])['error'])
        i = self.report(loose['tag_id'], reporter='Neighbour', reporter_phone=f['phone'], link_account=False)['id']
        self.assertEqual(to(i), o['id']); self.assertEqual(self.case(i=i)['case']['messages_to'], o['full_name'])
        a, _ = self.on_sale()                                                                   # the first farmer's animal, the second farmer's phone
        self.report(a['tag_id'], expect=409, reporter=o['full_name'], reporter_phone=o['phone'])
        self.assertIn('another name', self.report('', expect=409, reporter='Someone Else', reporter_phone=f['phone'])['error'])
        self.assertIsNone(to(self.report('', reporter='Someone Else', reporter_phone=f['phone'], link_account=False)['id']))
        self.assertEqual(to(self.report('', reporter=f['full_name'], reporter_phone=f['phone'])['id']), f['id'])
        self.assertIsNone(to(self.report('', kind='found', reporter=f['full_name'], reporter_phone=f['phone'])['id']))
        self.assertEqual([x['user_id'] for x in self.all("SELECT user_id FROM notifications WHERE id>%s AND title LIKE '%%has your report' ORDER BY id", mark)], [o['id'], f['id']])

    def held_up(self, module, name, when, first, second):
        """Runs `first`, stops it just after it locked the animal, starts `second`, and checks that it waits."""
        real, locked, go, got, out = getattr(module, name), threading.Event(), threading.Event(), [], {}
        def slow(*a, **kw):
            if threading.current_thread().name == 'first' and when(a) and not locked.is_set():
                locked.set(); go.wait(10)
            return real(*a, **kw)
        run = lambda n, f: threading.Thread(target=lambda: out.__setitem__(n, f().status_code), name=n)
        setattr(module, name, slow)
        try:
            one, two = run('first', first), run('second', second)
            one.start(); self.assertTrue(locked.wait(10)); two.start(); two.join(.7); self.assertTrue(two.is_alive(), 'the second must wait')
            go.set(); one.join(15); two.join(15)
        finally: go.set(); setattr(module, name, real)
        return out['first'], out['second']

    def test_whichever_locks_the_animal_first_decides(self):
        import zrp
        state = lambda a: (self.one("SELECT owner_id FROM animals WHERE id=%s", a['id'])['owner_id'], self.one("SELECT status FROM bids WHERE id=%s", bid)['status'],
                           self.one("SELECT status FROM marketplace_listings WHERE animal_id=%s ORDER BY id DESC LIMIT 1", a['id'])['status'])
        a, accept = self.on_sale(); bid = accept.split('/')[4]; mark = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
        sell = lambda: self.raw('farmer', 'PATCH', accept)
        case = lambda: self.raw('lead', 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'reporter': 'X', 'animals': [{'species': 'Cattle', 'tag': a['tag_id']}]})
        self.assertEqual(self.held_up(zrp, 'on_case', lambda x: len(x) > 2, case, sell), (201, 409))
        self.assertEqual(state(a), (self.u['farmer']['id'], 'pending', 'available'))
        self.assertFalse(self.all("SELECT 1 FROM notifications WHERE id>%s AND type='bid_accepted'", mark))
        self.assertIn('offers are closed', self.call('other_farmer', 'POST', accept.split('/bids/')[0] + '/bid', {'amount': 460}, 409)['error'])
        self.c.execute("UPDATE zrp_cases SET stage='closed' WHERE id=(SELECT case_id FROM zrp_case_animals WHERE animal_id=%s ORDER BY id DESC LIMIT 1)", (a['id'],)); self.doCleanups()
        a, accept = self.on_sale(); bid = accept.split('/')[4]
        self.assertEqual(self.held_up(pfuma, 'animal_trade_block', lambda x: True, sell, case), (200, 201))
        self.assertEqual(state(a), (self.u['other_farmer']['id'], 'accepted', 'sold'))
        self.assertEqual(self.one("SELECT animal_id FROM zrp_case_animals ORDER BY id DESC LIMIT 1")['animal_id'], a['id'])

    def test_a_withdrawal_does_not_move_the_signed_number_of_animals(self):
        month = self.call('lead', 'GET', '/zrp/month-end')['month']; marula = self.one("SELECT id, parent_id FROM zrp_units WHERE name='Marula' AND is_demo")
        rid = self.call('lead', 'GET', '/zrp/cases')['loose'][0]['id']
        self.c.execute("UPDATE theft_reports SET reported_utc=%s WHERE id=%s", (f'{month}-10 08:00:00', rid))
        i = self.call('lead', 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'report_ids': [rid]}, 201)['id']
        self.call('lead', 'POST', '/zrp/month-end', {'month': month}, 201)
        look = lambda: self.call('national', 'GET', f"/zrp/compare?months=1&unit={marula['id']}")
        was = look(); self.assertEqual(was['total']['corrected'], 0)
        self.call('other_farmer', 'PATCH', f'/theft-reports/{rid}', {'status': 'withdrawn'})
        self.do('release', {'row_id': self.case(i=i)['animals'][0]['id'], 'note': 'By mistake'}, i=i)
        now = look()
        self.assertEqual([(x['total']['now'], x['total']['head'], sum(s['head'] for s in x['species'])) for x in (was, now)], [(was['total']['now'], was['total']['head'], was['total']['head'])] * 2)
        self.assertEqual(now['total']['corrected'], -1)
        old = self.call('national', 'GET', f"/zrp/cases?show=period&months=1&last_year=1&unit={marula['id']}")
        self.assertEqual((old['signed'], sum(not r['late'] for r in old['cases'])), (now['total']['before'],) * 2)

    def test_months_signed_before_case_numbers_were_kept_still_open(self):
        sisal = self.one("SELECT id, parent_id FROM zrp_units WHERE name='Sisal' AND is_demo"); month = self.call('lead', 'GET', '/zrp/month-end')['month']
        row = self.one("SELECT id, data FROM zrp_month_ends WHERE station_id=%s AND month=%s", sisal['id'], month); data = json.loads(row['data'])
        was = self.call('national', 'GET', '/zrp/compare?months=1')['total']
        for gone in (('reported',), ('reported', 'new_ids')):
            for f in gone: data.pop(f, None)
            self.c.execute("UPDATE zrp_month_ends SET data=%s WHERE id=%s", (json.dumps(data), row['id']))
            now = self.call('national', 'GET', '/zrp/compare?months=1')['total']
            self.assertEqual((now['now'], now['before'], now['old']), (was['now'], was['before'], 1))
            place = next(x for x in self.call('national', 'GET', f"/zrp/compare?months=1&unit={sisal['parent_id']}")['places'] if x['id'] == sisal['id'])
            self.assertEqual((place['now'], 'head' in place), (data['new'], False))
            end = self.call('sisal', 'GET', f'/zrp/month-end?month={month}'); rows = self.call('national', 'GET', f"/zrp/cases?show=period&months=1&unit={sisal['id']}")
            self.assertEqual((end['unlisted'], end['added'], rows['unlisted'], rows['signed']), (len(gone) == 2, [], len(gone) == 2, data['new']))

    SKIP = {'/market-rates', '/weather'}      # pages that ask another website

    def every_page(self, who):
        """The full answer of every page that needs no record number."""
        for r in pfuma.app.url_map.iter_rules():
            if 'GET' in r.methods and not r.arguments and r.rule not in self.SKIP and not r.rule.startswith(('/download', '/pfuma')):
                for q in ('', '?verified_status=pending&status=active') if r.rule == '/outbreaks' else ('',):
                    x = self.raw(who, 'GET', r.rule + q); yield r.rule, x.status_code, x.get_data(as_text=True)

    def test_no_page_mixes_demo_officers_with_real_people(self):
        f = self.u['other_farmer']; a, _ = self.on_sale(); mark = 'Zz' + ''.join(random.choices('bcdfghjklm', k=9))
        pick = lambda n: self.all("SELECT id FROM animals WHERE owner_id=%s ORDER BY id LIMIT %s", f['id'], n)
        real = [x['id'] for x in pick(4)]
        self.tok['dvs_national'] = pfuma.issue_token(self.one("SELECT * FROM users WHERE phone='0782219901'"))
        self.c.execute("UPDATE users SET avatar_seed=NULL, full_name=%s, phone='0779990001', org_name=%s WHERE id=%s", (f'{mark} Person', f'{mark} Farm', f['id']))
        made = []
        def add(table, **v):
            self.c.execute(f"INSERT INTO {table} ({', '.join(v)}) VALUES ({', '.join(['%s'] * len(v))})", tuple(v.values())); made.append((table, self.c.lastrowid))
        add('marketplace_listings', user_id=f['id'], animal_id=real[0], product_name=f'{mark} cow', category='livestock', price=1, unit='head', quantity=1, status='available')
        add('outbreaks', disease_name='Anthrax', district='Chiredzi', province='Masvingo', details=f'{mark} herd', reported_by=f['id'])
        add('movement_permits', animal_id=real[1], owner_id=f['id'], period_days=7, from_district=mark, to_district='Gutu', status='pending')
        add('sale_clearances', animal_id=real[2], seller_id=f['id'], status='pending', notes=mark)
        add('health_events', animal_id=real[3], event_type=f'{mark} check', event_date='2026-12-01')
        add('vet_cases', farmer_id=f['id'], subject=f'{mark} cough')
        add('cooperatives', name='Group A', province='Masvingo', district='Chiredzi', created_by=f['id'])
        add('cooperative_vet_requests', cooperative_id=made[-1][1], requested_by=f['id'], reason=f'{mark} request')
        request = made[-1][1]
        # one transfer each way between the demo farmer and this person, and one code nobody used yet
        me, codes = self.u['farmer']['id'], [uuid.uuid4().hex[:10].upper() for _ in range(3)]
        for code, seller, buyer in zip(codes, (me, f['id'], me), (f['id'], me, None)):
            add('animal_transfers', animal_id=real[0], from_owner_id=seller, transfer_code=code, status='claimed' if buyer else 'pending', claimed_by=buyer, expires_at='2030-01-01')
        try:
            self.call('vet', 'PATCH', f'/vet-requests/{request}/claim', {}, 404)
            for w in ('plain', 'team', 'lead', 'district', 'province', 'national'):
                ids = {x['id'] for x in self.call(w, 'GET', '/transfers')}
                self.assertEqual([i in ids for t, i in made if t == 'animal_transfers'], [False, False, True], w)
            for w in ('plain', 'team', 'lead', 'district', 'province', 'national', 'vet', 'dvs_national'):
                for page, code, text in self.every_page(w):
                    self.assertLess(code, 500, f'{w} {page}'); self.assertFalse(mark in text or '0779990001' in text, f'{w} {page}')
            # and the other way: a real officer never meets the demo farmers
            demo_names = [x['full_name'] for x in self.all("SELECT full_name FROM users WHERE role='Farmer' AND district='Chiredzi' AND avatar_seed=%s", dvs.DEMO_MARKER)]
            self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (self.u['plain']['id'],))
            ids = {x['id'] for x in self.call('plain', 'GET', '/transfers')}
            self.assertFalse([i for t, i in made if t == 'animal_transfers' and i in ids])
            for page, code, text in self.every_page('plain'):
                self.assertEqual([n for n in demo_names if n in text], [], page)
        finally:
            for t, i in reversed(made): self.c.execute(f"DELETE FROM {t} WHERE id=%s", (i,))
            self.c.execute("UPDATE users SET avatar_seed=%s, full_name=%s, phone=%s, org_name=%s WHERE id=%s", (dvs.DEMO_MARKER, f['full_name'], f['phone'], f['org_name'], f['id']))
            self.c.execute("UPDATE users SET avatar_seed=%s WHERE id=%s", (dvs.DEMO_MARKER, self.u['plain']['id']))

    def test_a_name_typed_anywhere_stays_below_province(self):
        n = 'Zz' + ''.join(random.choices('bcdfghjklm', k=9)); self.secured()
        i = self.report('', reporter=n, place=n, details=n, animals=[{'species': 'Cattle', 'tag': '', 'description': n}])['id']
        self.do('note', {'note': n}, i=i); self.do('review', {'note': n}, i=i); self.do('draft', {'message': n}, i=i)
        self.call('lead', 'POST', '/zrp/queries', {'unit_id': self.one("SELECT id FROM zrp_units WHERE name='Sisal' AND is_demo")['id'], 'case_id': i, 'subject': n, 'message': n}, 201)
        chk = self.check(place=n)['id']; self.call('lead', 'POST', f'/zrp/checks/{chk}/follow', {'note': n})
        old = self.check()['id']; data = json.loads(self.one("SELECT data FROM zrp_checks WHERE id=%s", old)['data']); data.pop('v'); data.pop('cover')
        for x in data['lines']: x.pop('who'); x['detail'] = f'{n}, Chiredzi. The record covers 5'
        self.c.execute("UPDATE zrp_checks SET data=%s WHERE id=%s", (json.dumps(data), old))
        mine = [x['id'] for x in self.all("SELECT id FROM theft_reports WHERE details=%s", demo.NOTE)]      # the seeder finds its rows by this text
        self.addCleanup(lambda: [self.tidy("UPDATE theft_reports SET details=%s WHERE id=%s", demo.NOTE, x) for x in mine])
        self.c.execute("UPDATE theft_reports SET last_seen_place=%s, details=%s", (n, n))
        for x in self.all("SELECT id, buyer_destination, leader_village, notes FROM sale_clearances WHERE status='pending'"):
            self.addCleanup(self.tidy, "UPDATE sale_clearances SET buyer_destination=%s, leader_village=%s, notes=%s WHERE id=%s", x['buyer_destination'], x['leader_village'], x['notes'], x['id'])
        self.c.execute("UPDATE sale_clearances SET buyer_destination=%s, leader_village=%s, notes=%s WHERE status='pending'", (n, n, n))
        pages = [f'/zrp/cases/{i}', f'/zrp/checks/{chk}', f'/zrp/checks/{old}', '/zrp/cases?show=held', '/zrp/checks?show=differs', '/zrp/cases?show=period&months=1']
        self.assertIn(n, self.raw('lead', 'GET', pages[0]).get_data(as_text=True)); self.assertIn(n, self.raw('lead', 'GET', pages[2]).get_data(as_text=True))
        for w in ('province', 'national'):
            for p in pages:
                r = self.raw(w, 'GET', p); self.assertEqual(r.status_code, 200, p); self.assertNotIn(n, r.get_data(as_text=True), f'{w} {p}')
            for page, code, text in self.every_page(w):
                self.assertNotIn(n, text, f'{w} {page}')

    # ── what the first review found ──
    def clear(self, who, i, status='rejected'):
        r = pfuma.app.test_client().open(f'/clearances/{i}', method='PATCH', data={'status': status}, headers={'Authorization': f'Bearer {self.tok[who]}'})
        return r.status_code

    def good_tags(self):
        return [x['tag_id'] for x in self.all("SELECT a.tag_id FROM sale_clearances s JOIN animals a ON a.id=s.animal_id WHERE s.clearance_register_no=%s ORDER BY a.id", demo.CLEARANCE)]

    def good(self, **kw):
        return self.check(**{'paper_count': 5, 'counted': 5, 'tags': self.good_tags(), **kw})

    def test_held_animals_stay_held_until_the_station_hands_them_back(self):
        a = self.secured()
        for x in a:
            for body in ({'status': 'withdrawn'}, {'status': 'recovered'}):
                self.assertIn('holding this animal at Baobab', self.call('farmer', 'PATCH', f"/theft-reports/{x['theft_report_id']}", body, 409)['error'])
            for w in ('team', 'plain'):
                self.call(w, 'PATCH', f"/theft-reports/{x['theft_report_id']}", {'status': 'recovered'}, 409)
                self.call(w, 'PATCH', f"/theft-reports/{x['theft_report_id']}", {'police_case_no': 'X'}, 409)
        k = self.case()['case']; self.assertEqual((k['head'], k['secured'], k['returned']), (3, 3, 0))
        self.do('stage', {'stage': 'closed', 'note': 'x'}, 409)
        seen = [x for x in self.call('farmer', 'GET', '/theft-reports') if x['station_case']]
        self.assertEqual({x['station_case']['held_at'] for x in seen}, {'Baobab Police Station'})

    def test_a_second_scan_finds_the_hold_and_adds_nothing(self):
        self.secured(); r = self.check()
        self.assertEqual(({t['state'] for t in r['data']['tags']}, r['result']), ({'held'}, 'differs'))
        self.assertIn('Already secured at Baobab', r['data']['tags'][0]['detail'])
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS}, 400)
        self.assertEqual(self.case()['case']['secured'], 3)

    def test_custody_needs_a_place(self):
        r = self.check(place='')
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS}, 400)
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS, 'place': 'Ngundu'})

    def test_green_means_every_animal_and_both_papers(self):
        tags = self.good_tags(); self.assertEqual(self.good()['result'], 'agrees')
        r = self.good(tags=tags[:1]); self.assertEqual((r['result'], r['data']['cover']), ('partial', {'counted': 5, 'known': 1, 'unchecked': 4}))
        self.assertEqual(self.good(tags=[])['result'], 'partial')
        a = self.one("SELECT id FROM animals WHERE tag_id=%s", tags[0])['id']
        self.c.execute("INSERT INTO animal_eids (animal_id, code, fitted_on, ended_on) VALUES (%s,'DEMO-OLD-1','2026-01-01',CURDATE())", (a,))
        self.c.execute("INSERT INTO animal_eids (animal_id, code, fitted_on, active_code) VALUES (%s,'DEMO-NEW-1','2026-01-01','DEMO-NEW-1')", (a,))
        try:
            r = self.good(tags=['DEMO-OLD-1', *tags[1:]]); self.assertEqual((r['result'], r['data']['tags'][0]['state']), ('partial', 'retired'))
            r = self.good(tags=[tags[0], 'DEMO-NEW-1', *tags[1:4]])            # printed and electronic tag of one animal
            self.assertEqual((r['result'], r['data']['tags'][1]['state'], r['data']['cover']['known']), ('partial', 'again', 4))
        finally: self.c.execute("DELETE FROM animal_eids WHERE code LIKE 'DEMO-OLD-1' OR code='DEMO-NEW-1'")

    def test_papers_from_different_loads_do_not_agree(self):
        def together(want, sql, *a):
            keep = self.one("SELECT owner_id, to_district, animal_id FROM movement_permits WHERE permit_number=%s", demo.PERMIT)
            self.c.execute(sql, a); r = self.good()
            self.assertEqual((r['result'], next(x['state'] for x in r['data']['lines'] if 'together' in x['label'])), want)
            self.c.execute("UPDATE movement_permits SET owner_id=%s, to_district=%s, animal_id=%s WHERE permit_number=%s", (*keep.values(), demo.PERMIT))
            self.c.execute("UPDATE sale_clearances SET movement_permit_number=%s WHERE clearance_register_no=%s", (demo.PERMIT, demo.CLEARANCE)); return r
        together(('differs', 'bad'), "UPDATE movement_permits SET owner_id=%s WHERE permit_number=%s", self.u['farmer']['id'], demo.PERMIT)
        together(('partial', 'review'), "UPDATE movement_permits SET to_district='Beitbridge' WHERE permit_number=%s", demo.PERMIT)
        together(('differs', 'bad'), "UPDATE sale_clearances SET movement_permit_number='V27-OTHER' WHERE clearance_register_no=%s", demo.CLEARANCE)
        self.assertEqual(self.good()['result'], 'agrees')

    def test_a_decided_clearance_is_not_decided_again(self):
        i = self.one("SELECT id FROM sale_clearances WHERE clearance_register_no=%s LIMIT 1", demo.CLEARANCE)['id']
        for w in ('team', 'sisal', 'lead', 'plain'):
            self.assertIn(self.clear(w, i), (403, 409))
        r = self.one("SELECT s.status, u.name FROM sale_clearances s JOIN zrp_units u ON u.id=s.station_id WHERE s.id=%s", i)
        self.assertEqual((r['status'], r['name']), ('cleared', 'Marula'))

    def test_clearances_are_decided_by_a_station_in_the_sellers_district(self):
        i = self.one("SELECT s.id FROM sale_clearances s JOIN users u ON u.id=s.seller_id WHERE s.status='pending' AND u.district='Chiredzi' AND u.avatar_seed=%s LIMIT 1", dvs.DEMO_MARKER)['id']
        for w in ('team', 'district', 'province', 'national'):
            self.assertEqual(self.clear(w, i), 403, w)
        try: self.assertEqual(self.clear('lead', i), 200); self.assertEqual(self.clear('lead', i), 409)
        finally: self.c.execute("UPDATE sale_clearances SET status='pending', officer_id=NULL, station_id=NULL, resolved_at=NULL WHERE id=%s", (i,))
        for w in ('team', 'lead', 'district', 'province', 'national'):
            self.assertEqual(len(self.call(w, 'GET', '/clearances?status=pending')), self.call(w, 'GET', '/zrp/overview')['clearances']['n'], w)

    def on_sale(self):
        """A live, cleared listing with an offer, for one of the farmer's cattle no one has reported."""
        a = self.one("SELECT id, tag_id FROM animals a WHERE owner_id=%s AND species='Cattle' AND id NOT IN (SELECT animal_id FROM theft_reports) AND id NOT IN (SELECT animal_id FROM compliance_cases WHERE trade_locked) LIMIT 1", self.u['farmer']['id'])
        self.c.execute("INSERT INTO marketplace_listings (user_id, animal_id, product_name, category, price, unit, quantity, status) VALUES (%s,%s,'Demo cow','livestock',500,'head',1,'available')", (self.u['farmer']['id'], a['id']))
        l = self.c.lastrowid
        self.c.execute("INSERT INTO bids (listing_id, bidder_id, amount) VALUES (%s,%s,450)", (l, self.u['other_farmer']['id']))
        self.addCleanup(self.undo, a['id'], l)
        return a, f'/listings/{l}/bids/{self.c.lastrowid}/accept'

    def tidy(self, sql, *a):
        db = demo.connect(); db.cursor().execute(sql, a); db.commit(); db.close()

    def undo(self, animal, listing):
        db = demo.connect(); c = db.cursor()
        for sql, x in (("DELETE FROM bids WHERE listing_id=%s", listing), ("DELETE FROM marketplace_listings WHERE id=%s", listing), ("DELETE FROM animal_transfers WHERE animal_id=%s", animal), ("DELETE FROM theft_reports WHERE animal_id=%s", animal)):
            c.execute(sql, (x,))
        c.execute("UPDATE animals SET owner_id=%s WHERE id=%s", (self.u['farmer']['id'], animal)); db.commit(); db.close()

    def report(self, tag, who='lead', expect=201, **kw):
        return self.call(who, 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'reporter': 'A Farmer', 'animals': [{'species': 'Cattle', 'tag': tag}], **kw}, expect)

    def test_an_animal_on_a_station_case_cannot_be_sold(self):
        a, accept = self.on_sale()
        i = self.report(a['tag_id'])['id']
        self.assertIn('open police case at Marula', self.call('farmer', 'PATCH', accept, None, 409)['error'])
        self.call('farmer', 'POST', f"/animals/{a['id']}/transfer", {}, 409)
        self.assertEqual(self.check(clearance_no='', permit_no='', paper_count='', counted=1, tags=[a['tag_id']])['data']['tags'][0]['state'], 'wanted')
        self.assertEqual(self.report(a['tag_id'], 'sisal', 409)['error'].count('Marula'), 1)
        row = self.case(i=i)['animals'][0]
        self.assertTrue(row['name'])
        self.do('unmatch', {'row_id': row['id']}, 400, i=i)
        self.do('unmatch', {'row_id': row['id'], 'note': 'Brand is different'}, i=i)
        self.call('farmer', 'PATCH', accept, None, 200)

    def test_a_sale_and_a_station_case_at_the_same_moment(self):
        a, accept = self.on_sale()
        self.both(lambda: self.raw('farmer', 'PATCH', accept), lambda: self.raw('lead', 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'reporter': 'X', 'animals': [{'species': 'Cattle', 'tag': a['tag_id']}]}))
        sold = self.one("SELECT owner_id FROM animals WHERE id=%s", a['id'])['owner_id'] != self.u['farmer']['id']
        first = self.one("SELECT (SELECT sold_at FROM marketplace_listings WHERE animal_id=%s AND status='sold' ORDER BY id DESC LIMIT 1) AS sale", a['id'])
        self.assertEqual(sold, bool(first['sale']))

    def test_the_farmers_report_and_the_stations_case_become_one(self):
        a, _ = self.on_sale()
        i = self.report(a['tag_id'])['id']                                              # station first, then the farmer
        self.call('farmer', 'POST', f"/animals/{a['id']}/report-stolen", {}, 201)
        self.assertTrue(self.case(i=i)['animals'][0]['theft_report_id'])
        self.assertNotIn(a['id'], [r['animal_id'] for r in self.call('lead', 'GET', '/zrp/cases')['loose']])
        loose = self.call('lead', 'GET', '/zrp/cases')['loose'][0]                      # farmer first, then typed in at the station
        i = self.report(loose['tag_id'])['id']
        self.assertEqual(self.case(i=i)['animals'][0]['theft_report_id'], loose['id'])

    def test_one_animal_is_not_counted_twice_on_a_report(self):
        two = lambda *tags: {'animals': [{'species': 'Cattle', 'tag': t} for t in tags]}
        self.report('', expect=400, **two('paper 9', 'PAPER9'))
        self.c.execute("UPDATE zrp_cases SET stage='closed' WHERE id=%s", (self.story,))
        tag = self.one("SELECT a.tag_id FROM animals a JOIN animal_eids e ON e.animal_id=a.id WHERE e.code=%s", demo.TAGS[0])['tag_id']
        self.assertIn('same animal', self.report('', expect=400, **two(tag, demo.TAGS[0]))['error'])

    def test_search_finds_every_tag_the_animal_has_had(self):
        for tag in ('DEMO-RF-0103', 'DEMO-RF-0977', self.one("SELECT a.tag_id FROM animals a JOIN animal_eids e ON e.animal_id=a.id WHERE e.code='DEMO-RF-0977'")['tag_id']):
            self.assertEqual([x['id'] for x in self.call('lead', 'GET', f'/zrp/cases?q={tag}')['cases']], [self.story], tag)

    def test_oversight_posts_never_receive_names(self):
        self.good(); self.secured(); a = self.case()['animals']
        self.do('note', {'note': 'Spoke to Hlengani Baloyi'}); self.do('handover', {'animals': [{'id': a[0]['id'], 'n': 1}], 'received_by': 'Hlengani Baloyi', 'reference': 'PR 1'})
        self.do('draft', {'message': 'Dear Hlengani Baloyi'})
        chk = self.call('lead', 'GET', '/zrp/checks')['checks'][0]['id']
        hidden = {x[f] for x in self.all("SELECT u.full_name, u.phone, u.national_id_number, u.address FROM users u WHERE u.role IN ('Farmer','Buyer') AND u.avatar_seed=%s", dvs.DEMO_MARKER) for f in x if x[f] and len(x[f]) > 5}
        paths = ['/zrp/overview', '/zrp/cases', f'/zrp/cases/{self.story}', '/zrp/checks', f'/zrp/checks/{chk}', '/zrp/month-end', '/zrp/compare', '/zrp/queries', '/zrp/posts',
                 '/clearances', '/verifications?status=pending', '/transfers', '/theft-reports', '/cases']
        self.assertIn('Baloyi', str(self.call('lead', 'GET', f'/zrp/cases/{self.story}')))      # the station still sees who
        for w in ('province', 'national'):
            for p in paths:
                body = self.raw(w, 'GET', p); self.assertEqual(body.status_code, 200, p); body = body.get_data(as_text=True)
                self.assertEqual([n for n in hidden if n in body], [], f'{w} {p}')
            f = self.u['farmer']['id']; an = a[0]['animal_id']
            self.assertNotIn('phone', self.call(w, 'GET', f'/users/{f}'))
            for p in (f'/animals/{an}/timeline', f'/animals/{an}/health', f'/dashboard/{f}', f'/documents/{f}/id', f"/theft-reports/{a[1]['theft_report_id']}/trail"):
                self.call(w, 'GET', p, expect=403)
            self.call(w, 'PATCH', f'/verifications/{f}', {'verification_status': 'rejected'}, 403)

    def test_demo_officers_cannot_touch_anyone_real_on_the_old_pages(self):
        f = self.u['other_farmer']['id']; an = self.one("SELECT id FROM animals WHERE owner_id=%s AND id NOT IN (SELECT animal_id FROM theft_reports) LIMIT 1", f)['id']
        rep = self.one("SELECT id FROM theft_reports WHERE farmer_id=%s AND status='open' LIMIT 1", f)['id']
        self.c.execute("INSERT INTO sale_clearances (animal_id, seller_id, status) VALUES (%s,%s,'pending')", (an, f)); cl = self.c.lastrowid
        self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (f,))
        try:
            for w in ('plain', 'lead', 'team', 'national'):
                self.assertNotIn(f, [r['farmer_id'] for r in self.all("SELECT farmer_id FROM theft_reports WHERE id IN (%s)" % ','.join(str(x['id']) for x in self.call(w, 'GET', '/theft-reports')))])
                self.assertNotIn(cl, [x['id'] for x in self.call(w, 'GET', '/clearances')])
                self.assertNotIn(f, [x['id'] for x in self.call(w, 'GET', '/users')])
                self.assertNotIn(an, [x['id'] for x in self.call(w, 'GET', '/animals')])
                for m, p, d in (('PATCH', f'/theft-reports/{rep}', {'status': 'recovered'}), ('POST', f'/theft-reports/{rep}/track', {}), ('GET', f'/theft-reports/{rep}/trail', None),
                                ('PATCH', f'/verifications/{f}', {'verification_status': 'rejected'}), ('GET', f'/animals/{an}/timeline', None), ('GET', f'/users/{f}', None), ('GET', f'/documents/{f}/id', None),
                                ('PATCH', f'/admin/users/{f}/next-of-kin-verify', {})):
                    self.call(w, m, p, d, 404)
                self.assertEqual(self.clear(w, cl), 404)
            self.call('vet', 'POST', '/health-events', {'animal_id': an, 'event_type': 'Check'}, 404)
            self.call('plain', 'POST', '/users', {'full_name': 'X'}, 403)
            mark = self.one("SELECT COALESCE(MAX(id),0) n FROM notifications")['n']
            self.call('national', 'POST', '/broadcasts', {'message': 'Demo', 'province': 'Masvingo'})
            self.c.execute("DELETE FROM theft_reports WHERE id=%s", (rep,))
            self.call('other_farmer', 'POST', f'/animals/{an}/report-stolen', {}, 201)
            got = {x['user_id'] for x in self.all("SELECT user_id FROM notifications WHERE id>%s", mark)}
            self.assertNotIn(f, got)
            told = {x['user_id'] for x in self.all("SELECT user_id FROM notifications WHERE id>%s AND type='stock_theft'", mark)}
            self.assertFalse(told & {u['id'] for u in self.all("SELECT id FROM users WHERE avatar_seed=%s", dvs.DEMO_MARKER)}, 'a real report never reaches demo police')
            # and a real officer doesn't meet demo records
            self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (self.u['plain']['id'],))
            self.assertEqual(self.clear('plain', self.one("SELECT id FROM sale_clearances WHERE clearance_register_no=%s LIMIT 1", demo.CLEARANCE)['id']), 404)
        finally:
            self.c.execute("UPDATE users SET avatar_seed=%s WHERE id IN (%s,%s)", (dvs.DEMO_MARKER, f, self.u['plain']['id']))
            self.c.execute("DELETE FROM sale_clearances WHERE id=%s", (cl,)); self.c.execute("DELETE FROM theft_reports WHERE animal_id=%s", (an,))

    def test_a_late_report_does_not_move_a_signed_figure(self):
        month = self.call('lead', 'GET', '/zrp/month-end')['month']
        self.call('lead', 'POST', '/zrp/month-end', {'month': month}, 201)
        marula = self.one("SELECT id FROM zrp_units WHERE name='Marula' AND is_demo")['id']
        look = lambda: next(x for x in self.call('national', 'GET', f"/zrp/compare?months=1&unit={self.one('SELECT parent_id FROM zrp_units WHERE id=%s', marula)['parent_id']}")['places'] if x['id'] == marula)
        was = look(); self.assertEqual(was['late'], 0)
        rid = self.call('lead', 'GET', '/zrp/cases')['loose'][0]['id']
        self.c.execute("UPDATE theft_reports SET reported_utc=%s WHERE id=%s", (f'{month}-10 08:00:00', rid))
        i = self.call('lead', 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'report_ids': [rid]}, 201)['id']
        now = look(); self.assertEqual((now['now'], now['late'], now['head']), (was['now'], 1, was['head']))
        d = self.call('lead', 'GET', f'/zrp/month-end?month={month}')
        self.assertEqual((d['lists']['new'], [x['id'] for x in d['added']]), (was['now'], [i]))
        rows = self.call('national', 'GET', f'/zrp/cases?show=period&months=1&unit={marula}')['cases']
        self.assertEqual((sum(not r['late'] for r in rows), [r['id'] for r in rows if r['late']]), (now['now'], [i]), 'the figure opens exactly its own cases')

    def test_road_checks_come_from_the_same_stations(self):
        last = self.call('lead', 'GET', '/zrp/month-end')['month']; one = lambda: sum(self.call('province', 'GET', '/zrp/compare?months=1')['checks'].values())
        was = one()
        self.check(who='lead', saved_at=f'{last}-12T08:00:00Z'); self.assertEqual(one(), was, 'Marula has not signed')
        self.check(who='sisal', saved_at=f'{last}-12T08:00:00Z'); self.assertEqual(one(), was + 1)

    def test_lists_match_the_figures_on_the_first_screen(self):
        self.secured()
        for w in ('team', 'lead', 'district'):
            t = self.call(w, 'GET', '/zrp/overview')['total']
            for show in ('open', 'waiting', 'untold'):
                self.assertEqual(len(self.call(w, 'GET', f'/zrp/cases?show={show}')['cases']), t[show], f'{w} {show}')
        held = self.call('team', 'GET', '/zrp/cases?show=held')['cases']
        self.assertIn(self.story, [x['id'] for x in held])
        self.assertNotIn(self.story, [x['id'] for x in self.call('team', 'GET', '/zrp/cases')['cases']])

    def test_a_check_belongs_to_the_post_held_when_it_was_made(self):
        me = self.u['team']['id']; baobab, marula = (self.one("SELECT id FROM zrp_units WHERE name=%s AND is_demo", n)['id'] for n in ('Baobab', 'Marula'))
        old = self.one("SELECT id FROM zrp_postings WHERE user_id=%s", me)['id']; day = dvs.today()
        self.c.execute("UPDATE zrp_postings SET ends_on=%s WHERE id=%s", (day - datetime.timedelta(1), old))
        self.c.execute("INSERT INTO zrp_postings (user_id, unit_id, post, line, starts_on, is_demo) VALUES (%s,%s,'Anti-stock theft team member','stock_theft',%s,TRUE)", (me, marula, day))
        key = k(); at = (day - datetime.timedelta(2)).isoformat() + 'T08:00:00Z'
        self.assertEqual(self.check(client_key=key, unit_id=baobab, saved_at=at)['station'], 'Baobab')
        self.assertEqual(self.call('team', 'GET', f'/zrp/checks?key={key}')['checks'][0]['client_key'], key)
        self.check(expect=409, unit_id=baobab)                                       # today they are at Marula
        self.assertEqual(self.check()['station'], 'Marula')

    def test_separate_incidents_are_not_merged(self):
        f = self.u['other_farmer']['id']; more = self.all("SELECT id, tag_id FROM animals WHERE owner_id=%s AND id NOT IN (SELECT animal_id FROM theft_reports) LIMIT 1", f)[0]
        self.c.execute("INSERT INTO theft_reports (animal_id, farmer_id, details, reported_utc) VALUES (%s,%s,%s,UTC_TIMESTAMP() - INTERVAL 9 DAY)", (more['id'], f, demo.NOTE))
        loose = self.call('lead', 'GET', '/zrp/cases')['loose']
        self.assertEqual((len(loose), len({x['incident'] for x in loose})), (2, 2))
        r = self.check(clearance_no='', permit_no='', paper_count='', counted=2, tags=[x['tag_id'] for x in loose])
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': [x['tag_id'] for x in loose]})
        self.assertEqual(self.one("SELECT COUNT(DISTINCT case_id) n FROM zrp_case_animals WHERE theft_report_id IN (%s,%s)", *[x['id'] for x in loose])['n'], 2)

    def test_a_report_with_no_station_gets_a_case_when_secured(self):
        rep = self.one("SELECT r.id, a.tag_id FROM theft_reports r JOIN animals a ON a.id=r.animal_id WHERE r.details=%s AND r.farmer_id=%s", demo.NOTE, self.u['other_farmer']['id'])
        r = self.check(clearance_no='', permit_no='', paper_count='', counted=1, tags=[rep['tag_id']])
        self.assertEqual(r['data']['tags'][0]['state'], 'wanted')
        self.call('team', 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': [rep['tag_id']]})
        x = self.one("SELECT k.station_id, a.secured FROM zrp_case_animals a JOIN zrp_cases k ON k.id=a.case_id WHERE a.theft_report_id=%s", rep['id'])
        self.assertEqual(x['secured'], 1)

    def test_a_farmer_who_is_not_on_pfuma(self):
        i = self.call('lead', 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'missing', 'rrb_no': '50002', 'reporter': 'A Farmer', 'reporter_phone': '0770000000',
                      'animals': [{'species': 'Goat', 'head': '4', 'description': 'White'}, {'species': 'Cattle', 'tag': 'paper 77'}]}, 201)['id']
        self.assertEqual(self.check(clearance_no='', permit_no='', paper_count='', counted=1, tags=['PAPER77'])['data']['tags'][0]['state'], 'wanted')
        goats = self.case(i=i)['animals'][0]['id']
        self.do('secure', {'place': 'Bush', 'animals': [{'id': goats, 'n': 3}]}, i=i); self.do('secure', {'place': 'Bush', 'animals': [{'id': goats, 'n': 2}]}, 409, i=i)
        self.do('handover', {'received_by': 'A', 'reference': 'B', 'animals': [{'id': goats, 'n': 4}]}, 409, i=i)
        self.do('draft', {'message': 'Found'}, i=i); u = self.case(i=i)['updates'][0]['id']
        self.do('send', {'update_id': u, 'how': 'app'}, 400, i=i); self.do('send', {'update_id': u, 'how': 'phone'}, i=i)

    def test_reports_are_checked_before_saving(self):
        good = {'kind': 'theft', 'reporter': 'X', 'animals': [{'species': 'Cattle', 'head': 1}]}
        for bad in ({'kind': 'x'}, {'reporter': ''}, {'animals': []}, {'animals': [{'species': 'Cattle', 'head': 0.5}]}, {'animals': [{'species': 'Cattle', 'head': 2, 'tag': 'A'}]},
                    {'happened_on': (dvs.today() + datetime.timedelta(1)).isoformat()}):
            self.call('lead', 'POST', '/zrp/cases', {**good, **bad, 'client_key': k()}, 400)
        self.call('lead', 'POST', '/zrp/cases', {**good, 'rrb_no': '44712', 'client_key': k()}, 409)

    # ── figures ──
    def test_only_signed_stations_are_compared_and_signing_adds_them(self):
        d = self.call('province', 'GET', '/zrp/compare?months=1')
        p = {x['name']: x for x in d['places']}
        self.assertNotIn('now', p['Mwenezi'])
        self.assertEqual((p['Chiredzi']['signed'], p['Chiredzi']['stations']), (3, 4))
        month = d['to']
        a = self.call('lead', 'GET', '/zrp/month-end')
        self.assertTrue(a['can_sign'])
        self.call('marula', 'POST', '/zrp/month-end', {'month': month}, 403)
        self.call('lead', 'POST', '/zrp/month-end', {'month': dvs.month_of(dvs.today())}, 400)
        self.call('lead', 'POST', '/zrp/month-end', {'month': month}, 201); self.call('lead', 'POST', '/zrp/month-end', {'month': month}, 409)
        e = self.call('province', 'GET', '/zrp/compare?months=1')
        self.assertEqual({x['name']: x for x in e['places']}['Chiredzi']['signed'], 4)
        marula = self.one("SELECT id FROM zrp_units WHERE name='Marula' AND is_demo")['id']
        lo, hi = dvs.month_span(month)
        n = self.one("SELECT COUNT(*) n FROM zrp_cases WHERE station_id=%s AND kind<>'found' AND DATE(received_at + INTERVAL 2 HOUR)>=%s AND DATE(received_at + INTERVAL 2 HOUR)<%s", marula, lo, hi)['n']
        self.assertEqual(e['total']['now'] - d['total']['now'], n)
        for x in (d, e):
            self.assertEqual(sum(s['head'] for s in x['species']), x['total']['head'])
            self.assertTrue(x['total']['returned'] <= x['total']['secured'] <= x['total']['head'])
        national = self.call('national', 'GET', '/zrp/compare?months=1')
        self.assertEqual({x['name']: x for x in national['places']}['Masvingo']['now'], e['total']['now'])
        self.call('district', 'GET', f"/zrp/compare?unit={self.one('SELECT id FROM zrp_units WHERE name=%s AND is_demo', 'Midlands')['id']}", expect=404)

    def test_a_signed_month_does_not_change(self):
        month = self.call('lead', 'GET', '/zrp/month-end')['month']; i = self.story
        self.c.execute("UPDATE zrp_cases SET received_at=%s WHERE id=%s", (f'{month}-10 08:00:00', i))      # open last month, whatever day the test runs
        self.call('lead', 'POST', '/zrp/month-end', {'month': month}, 201)
        was = self.call('lead', 'GET', f'/zrp/month-end?month={month}')['lists']
        self.assertIn(i, [r['id'] for r in was['investigating']])
        self.c.execute("UPDATE zrp_case_animals SET returned=secured WHERE case_id=%s", (i,))
        self.do('stage', {'stage': 'closed', 'note': 'Found strayed'}, i=i)
        self.assertEqual(self.call('lead', 'GET', f'/zrp/month-end?month={month}')['lists'], was)

    # ── two at once ──
    def both(self, a, b):
        out = []; ts = [threading.Thread(target=lambda f=f: out.append(f().status_code)) for f in (a, b)]
        [t.start() for t in ts]; [t.join(20) for t in ts]
        return sorted(out)

    def test_two_people_at_once(self):
        r1, r2 = self.check(), self.check(who='baobab_lead')
        sec = lambda w, r: lambda: self.raw(w, 'POST', f"/zrp/checks/{r['id']}/secure", {'codes': demo.TAGS})
        self.assertEqual(self.both(sec('team', r1), sec('baobab_lead', r2)), [200, 409])
        a = self.case()['animals'][0]
        self.assertEqual(a['secured'], 1)
        back = lambda: self.raw('lead', 'POST', f'/zrp/cases/{self.story}/handover', {'animals': [{'id': a['id'], 'n': 1}], 'received_by': 'A', 'reference': 'B'})
        self.assertEqual(self.both(back, back), [200, 409])
        b = self.case()['animals'][1]
        farmer = lambda: self.raw('farmer', 'PATCH', f"/theft-reports/{b['theft_report_id']}", {'status': 'recovered'})
        hand = lambda: self.raw('lead', 'POST', f'/zrp/cases/{self.story}/handover', {'animals': [{'id': b['id'], 'n': 1}], 'received_by': 'A', 'reference': 'B'})
        self.assertEqual(self.both(farmer, hand), [200, 409])
        self.assertEqual(self.case()['case']['returned'], 2)

    def test_two_stations_take_the_same_report(self):
        rid = self.call('lead', 'GET', '/zrp/cases')['loose'][0]['id']
        take = lambda w: lambda: self.raw(w, 'POST', '/zrp/cases', {'client_key': k(), 'kind': 'theft', 'report_ids': [rid]})
        self.assertEqual(self.both(take('lead'), take('sisal')), [201, 409])

    # ── offices ──
    def test_questions_between_offices(self):
        baobab = self.one("SELECT id FROM zrp_units WHERE name='Baobab' AND is_demo")['id']
        midlands = self.one("SELECT s.id FROM zrp_units s JOIN zrp_units d ON d.id=s.parent_id WHERE d.name='Gweru' AND s.is_demo LIMIT 1")['id']
        q = {'unit_id': baobab, 'case_id': self.story, 'subject': 'Compare', 'message': 'Same animals?'}
        self.call('lead', 'POST', '/zrp/queries', q, 201); self.call('lead', 'POST', '/zrp/queries', {**q, 'unit_id': midlands}, 403)
        i = next(x['id'] for x in self.call('team', 'GET', '/zrp/queries')['queries'] if x['to_me'])
        self.call('sisal', 'POST', f'/zrp/queries/{i}/reply', {'reply': 'x'}, 404)
        self.call('team', 'POST', f'/zrp/queries/{i}/reply', {'reply': 'Yes'}); self.call('team', 'POST', f'/zrp/queries/{i}/reply', {'reply': 'No'}, 409)
        self.assertEqual(self.case()['questions'][0]['reply'], 'Yes')

    def test_command_and_stock_theft_posts_stay_separate(self):
        for w in ('team', 'lead', 'district', 'province', 'national'):
            self.assertEqual({p['line'] for p in self.call(w, 'GET', '/zrp/posts')['posts']}, {'command', 'stock_theft'})
        self.assertEqual(self.call('lead', 'GET', '/zrp/me')['posting']['line'], 'command')
        self.assertEqual(self.call('district', 'GET', '/zrp/me')['posting']['line'], 'stock_theft')

    def test_demo_and_real_never_mix(self):
        self.c.execute("UPDATE users SET avatar_seed=NULL WHERE id=%s", (self.u['other_farmer']['id'],))
        try: self.assertEqual(self.call('lead', 'GET', '/zrp/cases')['loose'], [])
        finally: self.c.execute("UPDATE users SET avatar_seed=%s WHERE id=%s", (dvs.DEMO_MARKER, self.u['other_farmer']['id']))


if __name__ == '__main__':
    unittest.main()
