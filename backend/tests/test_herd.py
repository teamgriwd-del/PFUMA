"""Group records and herd import, through the real API and a real database.
Needs a throwaway seeded copy; skipped unless PFUMA_DB_NAME ends in _test."""
import datetime
import os
import sys
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
READY = os.environ.get('PFUMA_DB_NAME', '').endswith('_test')
if READY:
    import app as pfuma
    import herd


def k():
    return uuid.uuid4().hex


@unittest.skipUnless(READY, 'set PFUMA_DB_NAME to a seeded copy ending in _test')
class Herd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = pfuma.get_db(); cls.db.autocommit(True); cls.c = cls.db.cursor()
        cls.http = pfuma.app.test_client()
        cls.c.execute("SELECT * FROM users WHERE role='Farmer' AND verification_status='verified' ORDER BY id LIMIT 2")
        cls.me, cls.other = cls.c.fetchall()
        cls.c.execute("SELECT * FROM users WHERE role='Veterinarian' AND verification_status='verified' LIMIT 1")
        cls.vet = cls.c.fetchone()

    def q(self, sql, *a):
        self.c.execute(sql, a); return self.c.fetchall()

    def call(self, u, method, path, data=None, expect=200):
        r = self.http.open(path, method=method, json=data, headers={'Authorization': f'Bearer {pfuma.issue_token(u)}'})
        self.assertEqual(r.status_code, expect, r.get_json(silent=True))
        return r.get_json()

    def add(self, n, born='', user=None):
        """n fresh cattle; returns their ids"""
        p = k()[:8].upper()
        body = 'Name\tEar tag\tBirth date\n' + '\n'.join(f'A{i}\t{p}-{i}\t{born}' for i in range(n))
        self.call(user or self.me, 'POST', '/herd/import', {'client_key': k(), 'text': body, 'save': True}, 201)
        return [r['id'] for r in self.q("SELECT id FROM animals WHERE tag_id LIKE %s", p + '-%')]

    def job(self, ids, expect=201, user=None, **kw):
        d = {'client_key': k(), 'kind': 'dipping', 'event_date': herd.today().isoformat(), 'animal_ids': ids, **kw}
        return self.call(user or self.me, 'POST', '/herd/jobs', d, expect)

    def events(self, ids):
        return self.q("SELECT * FROM health_events WHERE animal_id IN %s", ids)

    def test_one_job_writes_one_record_per_animal(self):
        ids = self.add(5)
        r = self.job(ids[:4], product='Amitraz', batch='7', next_due_date=(herd.today() + datetime.timedelta(7)).isoformat())
        self.assertEqual(r['animals'], 4)
        ev = self.events(ids)
        self.assertEqual(sorted(e['animal_id'] for e in ev), sorted(ids[:4]))
        self.assertTrue(all(e['event_type'] == herd.DIPPING and e['notes'] == 'Amitraz. Batch 7' and e['next_due_date'] for e in ev))

    def test_retry_does_not_save_twice(self):
        ids, key = self.add(3), k()
        self.job(ids, client_key=key)
        self.assertTrue(self.job(ids, 200, client_key=key)['repeat'])
        self.assertIn('already saved', self.job(ids[:2], 400, client_key=key)['error'])   # same key, other contents
        self.assertEqual(len(self.events(ids)), 3)

    def test_same_key_from_another_farmer_is_separate(self):
        key = k()
        self.job(self.add(1), client_key=key)
        self.job(self.add(1, user=self.other), user=self.other, client_key=key)

    def test_other_peoples_animals_save_nothing(self):
        mine, theirs = self.add(2), self.add(1, user=self.other)
        self.job(mine + theirs, 400)
        self.assertEqual(self.events(mine + theirs), ())
        self.call(self.vet, 'POST', '/herd/jobs', {}, 403)

    def test_bad_input(self):
        ids = self.add(1, '01/06/2024')
        for kw in ({'animal_ids': []}, {'animal_ids': ['1']}, {'animal_ids': [True]}, {'kind': 'x'}, {'client_key': ''}, {'event_date': 'soon'},
                   {'event_date': (herd.today() + datetime.timedelta(1)).isoformat()}, {'event_date': '2024-05-01'},
                   {'kind': 'vaccination', 'event_type': ' '}, {'next_due_date': herd.today().isoformat()}):
            self.job(ids, 400, **kw)
        self.assertEqual(self.events(ids), ())

    def test_stolen_and_sold_are_refused(self):
        a, b, ok = self.add(3)
        self.c.execute("INSERT INTO theft_reports (animal_id, farmer_id) VALUES (%s,%s)", (a, self.me['id']))
        self.assertIn('stolen', self.job([a, ok], 400)['error'])
        self.c.execute("INSERT INTO marketplace_listings (user_id, product_name, category, price, animal_id, status) VALUES (%s,'x','livestock',1,%s,'sold')", (self.me['id'], b))
        self.assertIn('sold', self.job([b, ok], 400)['error'])
        self.assertEqual(self.events([a, b, ok]), ())

    def test_vaccinating_the_group_closes_overdue_cases_only_for_them(self):
        ids = self.add(4, '01/01/2023')
        db = pfuma.get_db(); pfuma.sync_compliance(db, owner_id=self.me['id']); db.close()
        opened = lambda: {r['animal_id'] for r in self.q("SELECT animal_id FROM compliance_cases WHERE vaccine_name='FMD Vaccine' AND stage<>'resolved' AND animal_id IN %s", ids)}
        self.assertEqual(opened(), set(ids))
        r = self.job(ids[:3], kind='vaccination', event_type='FMD Vaccine', batch='F1')
        self.assertEqual(r['cases_closed'], 3)
        self.assertEqual(opened(), {ids[3]})
        db = pfuma.get_db(); pfuma.sync_compliance(db, owner_id=self.me['id']); db.close()
        self.assertEqual(opened(), {ids[3]})
        # the single-animal route still closes its case
        self.assertEqual(self.call(self.me, 'POST', '/health-events', {'animal_id': ids[3], 'event_type': 'FMD Vaccine'})['resolved_cases'], ['FMD Vaccine'])
        self.assertEqual(opened(), set())

    def test_old_doses_and_other_jobs_leave_the_case_open(self):
        ids = self.add(2, '01/01/2023')
        sync = lambda: (lambda db: (pfuma.sync_compliance(db, owner_id=self.me['id']), db.close()))(pfuma.get_db())
        cases = lambda: self.q("SELECT id, animal_id, trade_locked FROM compliance_cases WHERE vaccine_name='FMD Vaccine' AND stage NOT IN ('resolved','waived') AND animal_id IN %s", ids)
        sync(); before = cases(); self.assertEqual(len(before), 2)
        self.c.execute("UPDATE compliance_cases SET stage='penalty', trade_locked=TRUE WHERE id=%s", (before[0]['id'],))
        locked = cases()
        self.assertEqual(self.job(ids, kind='vaccination', event_type='FMD Vaccine', event_date='2023-08-01')['cases_closed'], 0)
        self.assertEqual(self.call(self.me, 'POST', '/health-events', {'animal_id': ids[0], 'event_type': 'FMD Vaccine', 'event_date': '2023-09-01'})['resolved_cases'], [])
        for kind in ('treatment', 'other'):
            self.job(ids, 400, kind=kind, event_type='FMD Vaccine not given')
        self.job(ids)
        sync(); self.assertEqual(cases(), locked, 'same cases, still locked, none added twice')
        r = self.job(ids, kind='vaccination', event_type='FMD Vaccine')
        self.assertEqual((r['cases_closed'], r['awaiting_vet']), (1, 1), 'the locked one waits for a vet')
        sync(); self.assertEqual([x['trade_locked'] for x in cases()], [1])

    def test_a_vet_must_certify_before_a_locked_animal_trades(self):
        def user(phone): return self.q("SELECT * FROM users WHERE phone=%s", phone)[0]
        far = user('0782200101')
        # the demo farmer, in the district vet's area
        me, field, district, chief = (user(p) for p in ('0782220901', '0782210801', '0782210802', '0782219901'))
        def fresh():
            a = self.add(1, '01/01/2023', user=me)[0]
            self.call(me, 'GET', '/compliance/cases')
            case = self.q("SELECT id FROM compliance_cases WHERE animal_id=%s AND vaccine_name='FMD Vaccine'", a)[0]['id']
            self.c.execute("UPDATE compliance_cases SET stage='penalty', trade_locked=TRUE, vet_id=%s WHERE id=%s", (district['id'], case))
            return a, case
        shot = lambda u, a, e=200: self.call(u, 'POST', '/health-events', {'animal_id': a, 'event_type': 'FMD Vaccine'}, e)
        act = lambda u, case, action, expect=200, **kw: self.call(u, 'PATCH', f'/compliance/cases/{case}', {'action': action, **kw}, expect)
        block = lambda a: pfuma.animal_trade_block(self.c, a)
        row = lambda case: self.q("SELECT * FROM compliance_cases WHERE id=%s", case)[0]

        a, case = fresh()
        act(district, case, 'certify', 409, notes='x')                       # nothing recorded yet
        r = shot(me, a)
        self.assertEqual((r['resolved_cases'], r['awaiting_vet']), ([], ['FMD Vaccine']))
        self.assertIn('must certify', block(a))
        self.assertTrue(self.q("SELECT id FROM notifications WHERE user_id=%s AND title='Vaccination to certify'", district['id']))
        ev = row(case)['vaccinated_event_id']
        for who in (field, chief, far):                                        # not a vet, no area, other province
            act(who, case, 'certify', 403, notes='seen', event_id=ev)
        for action in ('waive', 'conditional_clearance'):
            act(field, case, action, 403, notes='let it go')
        self.call(me, 'PATCH', f'/compliance/cases/{case}', {'action': 'certify', 'event_id': ev}, 403)
        self.c.execute("UPDATE users SET verification_status='pending' WHERE id=%s", (district['id'],))
        try: act({**district, 'verification_status': 'pending'}, case, 'certify', 403, notes='seen', event_id=ev)
        finally: self.c.execute("UPDATE users SET verification_status='verified' WHERE id=%s", (district['id'],))
        act(district, case, 'certify', 400, event_id=ev)                      # must say how it was checked
        act(district, case, 'refuse_record', notes='No batch number', event_id=ev)
        self.assertTrue(block(a)); self.assertIsNone(row(case)['vaccinated_event_id'])
        shot(me, a)
        act(district, case, 'certify', 409, notes='seen', event_id=ev)        # looked at the older record
        mine = [x for x in self.call(district, 'GET', '/compliance/cases') if x['id'] == case][0]
        self.assertTrue(mine['can_unlock'])
        seen = [x for x in self.call(field, 'GET', '/compliance/cases') if x['id'] == case][0]
        self.assertEqual((seen['can_act'], seen['can_unlock']), (True, False))
        act(district, case, 'certify', notes='Batch F-12, seen on farm', event_id=mine['vaccinated_event_id'])
        self.assertIsNone(block(a)); self.assertEqual(row(case)['stage'], 'resolved')
        self.assertEqual(row(case)['resolved_event_id'], mine['vaccinated_event_id'])
        self.call(me, 'GET', f'/animals/{a}/timeline')

        a, case = fresh(); shot(field, a); self.assertTrue(block(a), 'an extension officer only records')
        a, case = fresh(); shot(district, a); self.assertIsNone(block(a), 'the vet gave it')
        a, case = fresh()                                                     # refusing a blocker used to open the sale
        self.call(me, 'POST', f'/compliance/cases/{case}/defer', {'reason': 'no_vet_access'})
        act(district, case, 'reject_deferral', notes='Vet was there'); self.assertTrue(block(a)); self.assertEqual(row(case)['stage'], 'penalty')

    def test_ear_tag_and_rfid_are_both_kept(self):
        for swap in (False, True):
            p = k()[:6].upper()
            pairs = [(f'{p}V{i}', f'00{i:04d}{p}') for i in range(1000)]
            head = 'RFID,Ear tag,Name' if swap else 'Ear tag,RFID,Name'
            text = head + '\n' + '\n'.join(','.join((r, v) if swap else (v, r)) + f',N{v}' for v, r in pairs)
            self.assertEqual(self.check(text)['rfid'], 1000)
            self.call(self.me, 'POST', '/herd/import', {'client_key': k(), 'text': text, 'save': True}, 201)
            got = self.q("SELECT a.tag_id, a.name, e.code FROM animals a JOIN animal_eids e ON e.animal_id=a.id WHERE a.tag_id LIKE %s", p + 'V%')
            self.assertEqual({(r['tag_id'], r['code']) for r in got}, set(pairs))
            self.assertTrue(all(r['name'] == 'N' + r['tag_id'] for r in got))
        one = pairs[0][1]
        self.assertIn('already on an animal', self.check(f'RFID\n{one}')['problems'][0]['error'])
        r = self.call(self.other, 'POST', '/herd/import', {'text': f'RFID\n{one}\nNEW{p}\nnew{p}'})
        self.assertEqual((r['ready'], r['problem_count']), (1, 2))
        self.assertIn('mean the same', self.call(self.me, 'POST', '/herd/import', {'text': 'EID,RFID\n1,2'}, 400)['error'])
        mine = {a['tag_id']: a['rfid'] for a in self.call(self.me, 'GET', '/animals') if a['rfid']}
        self.assertEqual(mine[pairs[5][0]], pairs[5][1])

    def test_same_untagged_list_after_a_lost_answer(self):
        text, n = f'Name\nU{k()}\nU2', lambda: self.q("SELECT COUNT(*) n FROM animals")[0]['n']
        self.call(self.me, 'POST', '/herd/import', {'client_key': k(), 'text': text, 'save': True}, 201)
        b = n()
        self.assertTrue(self.call(self.me, 'POST', '/herd/import', {'client_key': k(), 'text': text, 'save': True})['repeat'])
        self.assertEqual(n(), b)

    def check(self, text, **kw):
        return self.call(self.me, 'POST', '/herd/import', {'text': text, **kw})

    def test_import_checks_every_row(self):
        tag = k()[:10].upper()
        n = self.q("SELECT COUNT(*) n FROM animals")[0]['n']
        r = self.check('\ufeffName;Ear Tag;Species;Date of birth;Weight (kg)\n'
                       f'Bhiza;{tag};cow;25/03/2023;310 kg\nTwin;{tag.lower()};;;\n;;goat;;\nMbudzi;;goat;2024-02-30;\nX;9.82E+14;;;\nY;;dog;;\nZ;;;01/01/2099;\nW;;;;-5\nGogo;;;;\n')
        self.assertEqual((r['ready'], r['problem_count'], r['untagged']), (2, 7, 1))
        self.assertEqual((r['preview'][0]['born'], r['preview'][0]['weight'], r['preview'][0]['species']), ('2023-03-25', 310, 'Cattle'))
        self.assertIn('row 2', r['problems'][0]['error'])
        self.assertEqual(self.q("SELECT COUNT(*) n FROM animals")[0]['n'], n, 'checking must not save')

    def test_import_refuses_nonsense_and_existing_tags(self):
        for t in ('', 'Colour\nred', 'Name\n', None, 5):
            self.call(self.me, 'POST', '/herd/import', {'text': t}, 400)
        tag, key = k()[:10], k()
        d = {'text': f'Name,Tag\nA,{tag}', 'save': True, 'client_key': key}
        self.call(self.me, 'POST', '/herd/import', d, 201)
        self.assertTrue(self.call(self.me, 'POST', '/herd/import', d)['repeat'])
        self.assertIn('already in your herd', self.check(f'Name,Tag\nB,{tag.upper()}')['problems'][0]['error'])
        self.assertTrue(self.call(self.me, "POST", "/herd/import", {**d, "client_key": k()})["repeat"])

    def test_a_thousand_cattle(self):
        ids = self.add(1000, '01/01/2023')
        self.assertEqual(len(ids), 1000)
        t = {}
        for name, fn in (('dip', lambda: self.job(ids)), ('animals', lambda: self.call(self.me, 'GET', '/animals')),
                         ('health', lambda: self.call(self.me, 'GET', '/health-events')),
                         ('cases, first', lambda: self.call(self.me, 'GET', '/compliance/cases')), ('cases, again', lambda: self.call(self.me, 'GET', '/compliance/cases')),
                         ('vaccinate', lambda: self.job(ids, kind='vaccination', event_type='FMD Vaccine'))):
            s = time.time(); t[name] = [fn(), time.time() - s]
        print('\n1,000 cattle: ' + ', '.join(f'{n} {v[1]:.1f}s' for n, v in t.items()))
        dipped = {e['animal_id'] for e in t['health'][0] if e['event_type'] == herd.DIPPING}
        self.assertTrue(set(ids) <= dipped, 'every animal must show its latest dip, not just 200')
        self.assertLess(max(v[1] for v in t.values()), 30)


if __name__ == '__main__':
    unittest.main()
