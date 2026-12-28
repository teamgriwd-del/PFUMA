"""A vet's block on selling an animal, tested through real sales, transfers and
vaccination records. Needs a throwaway seeded copy; skipped unless PFUMA_DB_NAME ends in _test."""
import datetime
import io
import os
import sys
import threading
import time
import unittest
import uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
READY = os.environ.get('PFUMA_DB_NAME', '').endswith('_test')
if READY:
    import app as pfuma
    import herd

FMD = 'FMD Vaccine'


@unittest.skipUnless(READY, 'set PFUMA_DB_NAME to a seeded copy ending in _test')
class TradeLock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = pfuma.get_db(); cls.db.autocommit(True); cls.c = cls.db.cursor()
        # farmer and buyer are both in the district vet's area
        cls.me, cls.buyer, cls.field, cls.vet, cls.plain_vet = (
            cls.q("SELECT * FROM users WHERE phone=%s", p)[0]
            for p in ('0782220901', '0782220902', '0782210801', '0782210802', '0782200101'))
        cls.police = cls.q("SELECT * FROM users WHERE role='Police' AND verification_status='verified' LIMIT 1")[0]

    @classmethod
    def q(cls, sql, *a):
        cls.c.execute(sql, a); return cls.c.fetchall()

    def call(self, u, method, path, data=None, expect=200):
        r = pfuma.app.test_client().open(path, method=method, json=data, headers={'Authorization': f'Bearer {pfuma.issue_token(u)}'})
        self.assertEqual(r.status_code, expect, r.get_json(silent=True))
        return r.get_json()

    # ── setting up ──
    def animal(self):
        tag = 'K' + uuid.uuid4().hex[:9].upper()
        self.call(self.me, 'POST', '/herd/import', {'client_key': uuid.uuid4().hex, 'save': True,
                  'text': f'Name\tEar tag\tBirth date\nT{tag}\t{tag}\t01/01/2022'}, 201)
        a = self.q("SELECT id FROM animals WHERE tag_id=%s", tag)[0]['id']
        for v in pfuma.protocols.enforceable_vaccines('Cattle'):      # leave FMD as the only open case
            if v['name'] != FMD:
                self.shot(a, event_type=v['name'])
        self.call(self.me, 'GET', '/compliance/cases')
        return a, self.q("SELECT id FROM compliance_cases WHERE animal_id=%s AND vaccine_name=%s", a, FMD)[0]['id']

    def on_sale(self, a, cleared=True, status='available'):
        """a police-cleared live listing with one offer on it"""
        self.c.execute("""INSERT INTO marketplace_listings (user_id, animal_id, product_name, category, price, unit, quantity, status)
                          VALUES (%s,%s,'Demo cow','livestock',500,'head',1,%s)""", (self.me['id'], a, status))
        listing = self.c.lastrowid
        self.c.execute("INSERT INTO sale_clearances (animal_id, listing_id, seller_id, status, leader_clearance) VALUES (%s,%s,%s,%s,'attested')",
                       (a, listing, self.me['id'], 'cleared' if cleared else 'pending'))
        self.c.execute("INSERT INTO bids (listing_id, bidder_id, amount) VALUES (%s,%s,450)", (listing, self.buyer['id']))
        return listing, self.c.lastrowid

    def lock(self, case):
        self.c.execute("UPDATE compliance_cases SET stage='notice', stage_due=NULL WHERE id=%s", (case,))
        self.act(case, 'apply_lockout', notes='No answer after two visits')

    # ── doing things ──
    def shot(self, a, expect=200, user=None, event_type=FMD, **kw):
        return self.call(user or self.me, 'POST', '/health-events', {'animal_id': a, 'event_type': event_type, **kw}, expect)

    def act(self, case, action, expect=200, user=None, **kw):
        if action == 'conditional_clearance':
            kw.setdefault('until', (herd.today() + datetime.timedelta(6)).isoformat())      # inside the seven-day limit if it is on
        return self.call(user or self.vet, 'PATCH', f'/compliance/cases/{case}', {'action': action, **kw}, expect)

    def certify(self, case, expect=200):
        return self.act(case, 'certify', expect, notes='Batch F-12, seen', event_id=self.case(case)['vaccinated_event_id'])

    def accept(self, listing, bid, expect=200):
        return self.call(self.me, 'PATCH', f'/listings/{listing}/bids/{bid}/accept', None, expect)

    def case(self, i): return self.q("SELECT * FROM compliance_cases WHERE id=%s", i)[0]
    def listing(self, i): return self.q("SELECT status FROM marketplace_listings WHERE id=%s", i)[0]['status']
    def owner(self, a): return self.q("SELECT owner_id FROM animals WHERE id=%s", a)[0]['owner_id']

    def not_sold(self, a, listing, bid):
        self.assertEqual(self.owner(a), self.me['id'])
        self.assertNotEqual(self.listing(listing), 'sold')
        self.assertEqual(self.q("SELECT status FROM bids WHERE id=%s", bid)[0]['status'], 'pending')
        self.assertFalse(self.q("SELECT 1 FROM notifications WHERE listing_id=%s AND type='bid_accepted'", listing))

    # ── sales ──
    def test_an_offer_made_before_the_block_cannot_complete(self):
        a, case = self.animal(); l, b = self.on_sale(a)
        self.lock(case); self.assertEqual(self.listing(l), 'pending_clearance')
        self.assertIn('lockout', self.accept(l, b, 409)['error']); self.not_sold(a, l, b)
        # even if the listing is somehow live again
        self.c.execute("UPDATE marketplace_listings SET status='available' WHERE id=%s", (l,))
        self.accept(l, b, 409); self.not_sold(a, l, b)
        self.c.execute("UPDATE marketplace_listings SET status='pending_clearance' WHERE id=%s", (l,))
        self.shot(a)
        self.assertIn('must certify', self.accept(l, b, 409)['error']); self.not_sold(a, l, b)
        self.act(case, 'refuse_record', notes='No batch number', event_id=self.case(case)['vaccinated_event_id'])
        self.accept(l, b, 409); self.not_sold(a, l, b)
        self.shot(a); self.certify(case)
        self.assertEqual(self.listing(l), 'available', 'police had cleared this listing already')
        self.accept(l, b)
        self.assertEqual((self.owner(a), self.listing(l)), (self.buyer['id'], 'sold'))

    def test_certifying_does_not_replace_police_clearance(self):
        a, case = self.animal(); l, b = self.on_sale(a, cleared=False, status='pending_clearance')
        self.lock(case); self.shot(a); self.certify(case)
        self.assertEqual(self.listing(l), 'pending_clearance')
        self.assertIn("isn't live", self.accept(l, b, 409)['error']); self.not_sold(a, l, b)

    def test_only_the_current_owner_can_sell(self):
        a, _ = self.animal(); l, b = self.on_sale(a)
        self.c.execute("UPDATE animals SET owner_id=%s WHERE id=%s", (self.plain_vet['id'], a))
        self.accept(l, b, 409); self.assertEqual(self.owner(a), self.plain_vet['id'])

    def test_a_clearance_cannot_point_at_another_animals_listing(self):
        a, _ = self.animal(); other, _ = self.animal(); l, _ = self.on_sale(other, cleared=False, status='pending_clearance')
        self.assertIn("isn't for this animal", self.call(self.me, 'POST', '/clearances', {'animal_id': a, 'listing_id': l}, 400)['error'])

    # ── transfers ──
    def test_a_transfer_code_made_before_the_block_cannot_be_used(self):
        a, case = self.animal()
        code = {'transfer_code': self.call(self.me, 'POST', f'/animals/{a}/transfer', {}, 201)['transfer_code']}
        def refused(word):
            self.assertIn(word, self.call(self.buyer, 'POST', '/transfers/claim', code, 409)['error'])
            self.assertEqual(self.owner(a), self.me['id'])
            self.assertEqual(self.q("SELECT status FROM animal_transfers WHERE animal_id=%s", a)[0]['status'], 'pending')
            self.assertFalse(self.q("SELECT 1 FROM notifications WHERE animal_id=%s AND type='transfer_claimed'", a))
        self.lock(case); refused('lockout')
        self.shot(a); refused('must certify')
        self.act(case, 'refuse_record', notes='No batch number', event_id=self.case(case)['vaccinated_event_id']); refused('lockout')
        self.shot(a); self.certify(case)
        self.call(self.buyer, 'POST', '/transfers/claim', code); self.assertEqual(self.owner(a), self.buyer['id'])
        self.call(self.buyer, 'POST', '/transfers/claim', code, 404)
        self.c.execute("DELETE FROM animal_transfers WHERE animal_id=%s", (a,))      # later tests change who this buyer is

    def test_open_cases_follow_the_animal_and_old_codes_die(self):
        a, case = self.animal()
        code = self.call(self.me, 'POST', f'/animals/{a}/transfer', {}, 201)['transfer_code']
        l, b = self.on_sale(a); self.accept(l, b)
        self.assertEqual(self.case(case)['owner_id'], self.buyer['id'])
        self.call(self.plain_vet, 'POST', '/transfers/claim', {'transfer_code': code}, 404)
        self.assertEqual(self.owner(a), self.buyer['id'])

    # ── two things at once ──
    def race(self, a, case, go):
        """Someone else holds the animal while `go` starts, then a block is saved. `go` must see it."""
        db = pfuma.get_db(); c = db.cursor(); out = []
        c.execute("SELECT id FROM animals WHERE id=%s FOR UPDATE", (a,))
        t = threading.Thread(target=lambda: out.append(go())); t.start(); time.sleep(.6)
        self.assertFalse(out, 'it should be waiting for the lock')
        c.execute("UPDATE compliance_cases SET stage='penalty', trade_locked=TRUE WHERE id=%s", (case,))
        db.commit(); db.close(); t.join(10)
        return out[0]

    def send(self, u, method, path, data=None):
        return pfuma.app.test_client().open(path, method=method, json=data, headers={'Authorization': f'Bearer {pfuma.issue_token(u)}'}).status_code

    def test_a_block_saved_while_a_sale_is_waiting_stops_it(self):
        a, case = self.animal(); l, b = self.on_sale(a)
        self.assertEqual(self.race(a, case, lambda: self.send(self.me, 'PATCH', f'/listings/{l}/bids/{b}/accept')), 409)
        self.not_sold(a, l, b)

    def test_a_block_saved_while_a_transfer_is_waiting_stops_it(self):
        a, case = self.animal()
        code = self.call(self.me, 'POST', f'/animals/{a}/transfer', {}, 201)['transfer_code']
        self.assertEqual(self.race(a, case, lambda: self.send(self.buyer, 'POST', '/transfers/claim', {'transfer_code': code})), 409)
        self.assertEqual(self.owner(a), self.me['id'])

    # ── which dose the vet sees ──
    def test_an_old_dose_never_replaces_the_one_waiting(self):
        a, case = self.animal(); self.lock(case)
        now = self.shot(a)['id']
        r = self.shot(a, event_date='2023-05-01')
        self.assertEqual((r['awaiting_vet'], self.case(case)['vaccinated_event_id']), ([], now))
        self.shot(a, user=self.vet, event_date='2023-06-01')            # nor when the vet enters the history
        self.assertEqual((self.case(case)['vaccinated_event_id'], self.case(case)['trade_locked']), (now, 1))
        shown = [x for x in self.call(self.vet, 'GET', '/compliance/cases') if x['id'] == case][0]
        self.assertEqual(shown['vaccinated_event_id'], now)
        self.certify(case); self.assertEqual(self.case(case)['resolved_event_id'], now)

    def test_a_refused_record_stops_counting(self):
        a, case = self.animal(); self.lock(case)
        first = self.shot(a)['id']
        self.act(case, 'refuse_record', notes='Wrong animal', event_id=first)
        self.shot(a, event_date='2023-05-01')
        self.assertIsNone(self.case(case)['vaccinated_event_id'], 'a 2023 dose is history')
        self.act(case, 'certify', 409, notes='x', event_id=first)
        yesterday = (herd.today() - datetime.timedelta(1)).isoformat()
        real = self.shot(a, event_date=yesterday)['id']                 # dated before the refused one, still counts
        self.assertEqual(self.case(case)['vaccinated_event_id'], real)

    def test_notes_and_impossible_dates_are_not_doses(self):
        a, case = self.animal(); self.lock(case)
        for text in ('FMD Vaccine not given', 'FMD Vaccine (missed)', 'FMD Vaccine - out of stock', 'fmd vaccinex'):
            self.assertEqual(self.shot(a, event_type=text)['awaiting_vet'], [], text)
        self.assertEqual(self.shot(a, event_type='fmd vaccine (Annual)')['awaiting_vet'], [FMD])
        b, case = self.animal(); self.lock(case)
        day = lambda n: (herd.today() + datetime.timedelta(n)).isoformat()
        for bad in ({'event_date': day(1)}, {'event_date': '2021-06-01'}, {'event_date': 'soon'}, {'next_due_date': day(0)}):
            self.shot(b, 400, **bad)
        self.c.execute("INSERT INTO health_events (animal_id, event_type, event_date) VALUES (%s,%s,%s)", (b, FMD, day(30)))   # saved before this rule
        self.assertIn((b, FMD), pfuma._still_due(self.c, [b])[0])
        self.assertIsNone(self.case(case)['vaccinated_event_id'])

    # ── the other ways a block can be lifted: always a vet, always with a reason ──
    def test_exceptions_are_a_vets_written_decision(self):
        for action in ('conditional_clearance', 'waive'):
            a, case = self.animal(); l, b = self.on_sale(a); self.lock(case)
            self.act(case, action, 400)                                 # no reason
            self.act(case, action, 403, user=self.field, notes='let it go')
            self.shot(a); self.act(case, action, 409, notes='let it go')   # a record is waiting: certify or refuse it
            self.act(case, 'refuse_record', notes='Not seen', event_id=self.case(case)['vaccinated_event_id'])
            self.accept(l, b, 409)
            self.act(case, action, notes='Vet will vaccinate at the sale'); self.accept(l, b)
        a, case = self.animal(); self.lock(case)
        self.call(self.me, 'POST', f'/compliance/cases/{case}/defer', {'reason': 'vaccine_unavailable'})
        self.act(case, 'accept_deferral', 400)
        self.act(case, 'accept_deferral', notes='No stock in the district'); self.assertFalse(self.case(case)['trade_locked'])

    def test_exceptions_need_a_vet_before_a_block_too(self):
        a, case = self.animal()
        self.act(case, 'waive', 403, user=self.field, notes='x'); self.act(case, 'waive', 400)
        self.act(case, 'conditional_clearance', 409, notes='nothing to allow yet')
        self.call(self.me, 'POST', f'/compliance/cases/{case}/defer', {'reason': 'vaccine_unavailable'})
        self.act(case, 'accept_deferral', 403, user=self.field, notes='x'); self.act(case, 'accept_deferral', 400)
        self.act(case, 'accept_deferral', notes='No stock')

    def test_permission_to_sell_ends_with_a_new_block(self):
        a, case = self.animal()
        code = {'transfer_code': self.call(self.me, 'POST', f'/animals/{a}/transfer', {}, 201)['transfer_code']}
        l, b = self.on_sale(a); self.lock(case)
        self.act(case, 'conditional_clearance', notes='Vaccinate at the sale')
        self.call(self.me, 'POST', f'/compliance/cases/{case}/defer', {'reason': 'vaccine_unavailable'})
        self.act(case, 'accept_deferral', notes='No stock'); self.act(case, 'reject_deferral', notes='Stock arrived')
        self.act(case, 'issue_notice', notes='Still not done')
        self.c.execute("UPDATE compliance_cases SET stage_due=CURDATE() - INTERVAL 1 DAY WHERE id=%s", (case,))
        self.act(case, 'apply_lockout', notes='Second block', blocker_reviewed=True)
        self.assertEqual((self.case(case)['trade_locked'], self.case(case)['conditional_clearance']), (1, 0))
        self.accept(l, b, 409); self.not_sold(a, l, b)
        self.c.execute("UPDATE marketplace_listings SET status='withdrawn' WHERE id=%s", (l,))
        self.call(self.buyer, 'POST', '/transfers/claim', code, 409); self.assertEqual(self.owner(a), self.me['id'])

    def test_permission_to_sell_covers_one_marketplace_sale(self):
        a, case = self.animal()
        code = {'transfer_code': self.call(self.me, 'POST', f'/animals/{a}/transfer', {}, 201)['transfer_code']}
        self.lock(case); self.act(case, 'conditional_clearance', notes='Vaccinate at the sale')
        self.assertIn('one Marketplace sale', self.call(self.buyer, 'POST', '/transfers/claim', code, 409)['error'])
        l, b = self.on_sale(a); self.accept(l, b)
        self.assertEqual((self.owner(a), self.case(case)['trade_locked'], self.case(case)['conditional_clearance']), (self.buyer['id'], 1, 0))
        self.call(self.buyer, 'POST', f'/animals/{a}/transfer', {}, 409)                # the buyer can't pass it on unvaccinated

    def test_permission_to_sell_ends_when_a_record_proves_wrong(self):
        a, case = self.animal(); l, b = self.on_sale(a); self.lock(case)
        self.act(case, 'conditional_clearance', notes='Vaccinate at the sale'); self.assertEqual(self.listing(l), 'available')
        self.shot(a); self.act(case, 'refuse_record', notes='No batch number', event_id=self.case(case)['vaccinated_event_id'])
        self.accept(l, b, 409); self.not_sold(a, l, b)

    def test_permission_to_sell_needs_a_review_date_and_ends_on_it(self):
        a, case = self.animal(); l, b = self.on_sale(a); self.lock(case); day = lambda n: (herd.today() + datetime.timedelta(n)).isoformat()
        for bad in ('', 'soon', day(-1)):
            self.act(case, 'conditional_clearance', 400, notes='x', until=bad)
        self.act(case, 'conditional_clearance', notes='x', until=day(0)); self.assertEqual(self.listing(l), 'available')
        for ended in (day(-1), None):                                                  # reached, or given before dates were asked for
            self.c.execute("UPDATE compliance_cases SET conditional_until=%s WHERE id=%s", (ended, case))
            self.assertIn('review date', self.accept(l, b, 409)['error']); self.not_sold(a, l, b)
            self.assertIn('offers are closed', self.call(self.buyer, 'POST', f'/listings/{l}/bid', {'amount': 460}, 409)['error'])
        self.act(case, 'conditional_clearance', notes='Looked again', until=day(3)); self.accept(l, b)

    def test_a_refused_listing_leaves_nothing_behind(self):
        a, case = self.animal(); self.lock(case); self.act(case, 'conditional_clearance', notes='x')
        new = {'animal_id': a, 'category': 'livestock', 'product_name': 'Cow', 'price': 500, 'leader_clearance': 'attested', 'leader_type': 'Sabuku'}
        nothing = lambda: self.assertEqual((self.q("SELECT id FROM marketplace_listings WHERE animal_id=%s", a), self.q("SELECT id FROM sale_clearances WHERE animal_id=%s", a),
                                            self.case(case)['conditional_listing_id']), ((), (), None))
        self.assertIn('Name of the Sabuku', self.call(self.me, 'POST', '/listings', new, 400)['error']); nothing()
        new['leader_name'] = 'Demo Leader'
        self.call(self.me, 'POST', '/listings', {**new, 'transport_mode': 'plane'}, 400); nothing()
        self.call(self.me, 'POST', '/listings', {**new, 'product_name': ''}, 400); nothing()
        r = pfuma.app.test_client().post('/listings', data={**new, 'photo': (io.BytesIO(b'not a photo'), 'cow.exe')}, headers={'Authorization': f'Bearer {pfuma.issue_token(self.me)}'})
        self.assertEqual(r.status_code, 400, r.get_json()); nothing()
        i = self.call(self.me, 'POST', '/listings', new)['id']
        self.assertEqual((self.case(case)['conditional_listing_id'], self.listing(i)), (i, 'pending_clearance'))
        self.assertEqual(len(self.q("SELECT id FROM sale_clearances WHERE listing_id=%s AND status='pending'", i)), 1)
        self.call(self.me, 'POST', '/listings', new, 409)

    def test_the_longest_permission_can_be_set(self):
        a, case = self.animal(); self.lock(case); day = lambda n: (herd.today() + datetime.timedelta(n)).isoformat()
        with mock.patch.dict(os.environ, PFUMA_SALE_PERMISSION_DAYS='0'):            # 0 switches the limit off
            self.act(case, 'conditional_clearance', notes='x', until=day(400))
        for days in ('7', '', 'seven'):      # seven is also the rule when nothing usable is set; today is day one
            with mock.patch.dict(os.environ, PFUMA_SALE_PERMISSION_DAYS=days):
                self.assertIn("can't be later", self.act(case, 'conditional_clearance', 400, notes='x', until=day(7))['error'])
                self.act(case, 'conditional_clearance', notes='x', until=day(6))
            row = next(x for x in self.call(self.vet, 'GET', '/compliance/cases') if x['id'] == case) if len(self.call(self.vet, 'GET', '/compliance/cases')) < 300 else None
            if row: self.assertEqual(row['permission_latest'], day(6))

    def test_a_vet_can_take_the_permission_back(self):
        a, case = self.animal(); l, b = self.on_sale(a); self.lock(case)
        self.act(case, 'revoke_clearance', 409, notes='x')
        self.act(case, 'conditional_clearance', notes='x')
        self.act(case, 'revoke_clearance', 400); self.act(case, 'revoke_clearance', 403, user=self.field, notes='x')
        self.act(case, 'revoke_clearance', notes='Outbreak nearby')
        self.assertEqual((self.listing(l), self.case(case)['conditional_clearance'], self.case(case)['trade_locked']), ('pending_clearance', 0, 1))
        self.accept(l, b, 409); self.not_sold(a, l, b)
        self.assertEqual(self.q("SELECT action FROM compliance_actions WHERE case_id=%s ORDER BY id DESC LIMIT 1", case)[0]['action'], 'clearance_revoked')

    def test_permission_to_sell_does_not_move_to_another_listing(self):
        a, case = self.animal(); l, b = self.on_sale(a); self.lock(case); self.act(case, 'conditional_clearance', notes='x')
        self.c.execute("UPDATE marketplace_listings SET status='withdrawn' WHERE id=%s", (l,))
        new = {'animal_id': a, 'category': 'livestock', 'product_name': 'Cow', 'price': 500}
        self.assertIn('earlier listing', self.call(self.me, 'POST', '/listings', new, 409)['error'])
        l2, b2 = self.on_sale(a); self.assertIn('earlier listing', self.accept(l2, b2, 409)['error'])
        self.c.execute("UPDATE marketplace_listings SET status='withdrawn' WHERE id=%s", (l2,))
        self.act(case, 'conditional_clearance', notes='Confirmed again')               # no listing yet: the next one takes it
        i = self.call(self.me, 'POST', '/listings', new)['id']
        self.assertEqual(self.case(case)['conditional_listing_id'], i)
        l3, b3 = self.on_sale(a); self.accept(l3, b3, 409)

    def test_a_vet_whose_posting_ended_has_no_powers(self):
        a, case = self.animal(); self.lock(case); self.shot(a)
        self.c.execute("UPDATE dvs_postings SET ends_on=%s WHERE user_id=%s", (herd.today() - datetime.timedelta(1), self.vet['id']))
        try: self.certify(case, 403)
        finally: self.c.execute("UPDATE dvs_postings SET ends_on=NULL WHERE user_id=%s", (self.vet['id'],))
        self.certify(case)


if __name__ == '__main__':
    unittest.main()
