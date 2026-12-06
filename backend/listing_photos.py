"""Fresh marketplace photos, for authenticity and transparency.

Every listing has a photo date: when its photos were last refreshed (new photo on
the listing, or a new photo added to the listed animal from its passport).
  - Day 30: buyers see "Photos are over a month old" and the seller is reminded,
    then weekly after that.
  - Day 45: the listing is hidden from the marketplace and takes no new bids; the
    seller is told. It shows again as soon as a new photo is added. Its status is
    not changed and bids already placed are kept.
Times are server local (NOW()), like marketplace_listings.created_at.
"""
import secrets
import threading
import time

FRESH_DAYS = 30
HIDE_DAYS = 45
REMIND_EVERY_DAYS = 7
LIVE = ('available', 'pending_clearance')

# The date that counts: the last refresh, or the listing date before any refresh.
PHOTO_DATE = "COALESCE(ml.photos_updated_at, ml.created_at)"
VISIBLE_SQL = f"{PHOTO_DATE} >= NOW() - INTERVAL {HIDE_DAYS} DAY"
HIDDEN_MSG = "This listing is hidden until the seller adds new photos."


def ensure_schema(c):
    c.execute("SHOW COLUMNS FROM marketplace_listings LIKE 'photos_updated_at'")
    if not c.fetchone():
        c.execute("ALTER TABLE marketplace_listings ADD COLUMN photos_updated_at DATETIME NULL")
        # Listings already up when this starts: older than 30 days are reminded at
        # once and still get the full 15 days before anything is hidden.
        c.execute(f"""UPDATE marketplace_listings
                         SET photos_updated_at = GREATEST(created_at, NOW() - INTERVAL {FRESH_DAYS} DAY)""")
    c.execute("SHOW COLUMNS FROM marketplace_listings LIKE 'photo_reminded_at'")
    if not c.fetchone():
        c.execute("ALTER TABLE marketplace_listings ADD COLUMN photo_reminded_at DATETIME NULL")


def annotate(c, listings):
    """Adds the photo-age fields buyers and sellers see."""
    ids = [l['id'] for l in listings]
    if not ids:
        return
    c.execute(f"""SELECT ml.id, {PHOTO_DATE} AS photo_date,
                         TIMESTAMPDIFF(DAY, {PHOTO_DATE}, NOW()) AS age
                    FROM marketplace_listings ml WHERE ml.id IN ({','.join(['%s'] * len(ids))})""", ids)
    rows = {r['id']: r for r in c.fetchall()}
    for l in listings:
        r = rows.get(l['id']) or {}
        age = r.get('age') or 0
        d = r.get('photo_date')
        l['photos_updated_at'] = d.strftime('%Y-%m-%d %H:%M:%S') if d else None
        l['photo_age_days'] = age
        l['photos_stale'] = age >= FRESH_DAYS
        l['photos_hidden'] = age >= HIDE_DAYS and l.get('status') in LIVE
        l['photo_days_left'] = max(0, HIDE_DAYS - age)
        l.pop('photo_reminded_at', None)


def is_hidden(c, listing_id):
    c.execute(f"SELECT NOT ({VISIBLE_SQL}) AS hidden FROM marketplace_listings ml WHERE ml.id=%s", (listing_id,))
    r = c.fetchone()
    return bool(r and r['hidden'])


def touch_animal(c, animal_id, first_url=None):
    """New photos of an animal refresh every live listing of it. The newest photo
    becomes the listing's cover so buyers see the current animal first."""
    sets = "photos_updated_at=NOW(), photo_reminded_at=NULL"
    vals = []
    if first_url:
        sets += ", photo_url=%s"; vals.append(first_url)
    c.execute(f"UPDATE marketplace_listings SET {sets} WHERE animal_id=%s AND status IN ('available','pending_clearance')",
              (*vals, animal_id))


def _remind(c, create_notification):
    c.execute(f"""SELECT ml.id, ml.user_id, ml.product_name, ml.animal_id,
                         TIMESTAMPDIFF(DAY, {PHOTO_DATE}, NOW()) AS age
                    FROM marketplace_listings ml
                   WHERE ml.status = 'available'
                     AND {PHOTO_DATE} < NOW() - INTERVAL {FRESH_DAYS} DAY
                     AND (ml.photo_reminded_at IS NULL
                          OR ml.photo_reminded_at < NOW() - INTERVAL {REMIND_EVERY_DAYS} DAY
                          OR ({PHOTO_DATE} < NOW() - INTERVAL {HIDE_DAYS} DAY
                              AND ml.photo_reminded_at < {PHOTO_DATE} + INTERVAL {HIDE_DAYS} DAY))
                   LIMIT 500""")
    sent = 0
    for l in c.fetchall():
        name, age = l['product_name'], l['age']
        if age >= HIDE_DAYS:
            title = f"📷 {name} is hidden from the marketplace"
            msg = (f"Its photos are {age} days old, so buyers can't see it now. Add a new photo "
                   f"(Marketplace → My listings → Update photos) and it shows again straight away.")
        else:
            title = f"📷 Time for new photos of {name}"
            msg = (f"Its photos are {age} days old. Buyers now see that they're over a month old. Add a new photo "
                   f"(Marketplace → My listings → Update photos) within {HIDE_DAYS - age} days, "
                   f"or the listing is hidden until you do.")
        create_notification(c, l['user_id'], 'listing_photos', title[:150], msg[:300],
                            listing_id=l['id'], animal_id=l['animal_id'])
        c.execute("UPDATE marketplace_listings SET photo_reminded_at=NOW() WHERE id=%s", (l['id'],))
        sent += 1
    return sent


def run_reminders(get_db, create_notification):
    db = get_db(); c = db.cursor()
    try:
        n = _remind(c, create_notification)
        db.commit()
        return n
    finally:
        db.close()


def start_scheduler(get_db, create_notification, every_s=6 * 3600):
    def loop():
        time.sleep(60)   # let the app finish starting
        while True:
            try:
                run_reminders(get_db, create_notification)
            except Exception as e:   # never kill the thread
                print(f"[WARNING] listing photo reminders failed: {e}")
            time.sleep(every_s)
    threading.Thread(target=loop, daemon=True).start()


def register(app, get_db, require_auth, save_photo, create_notification, jsonify, request, g):
    @app.route('/listings/<int:listing_id>/photos', methods=['POST'])
    @require_auth
    def update_listing_photos(listing_id):
        """The seller adds fresh photos to a live listing. For an animal, they go
        into its passport gallery too (it's the same animal)."""
        db = get_db(); c = db.cursor()
        c.execute("SELECT id, user_id, animal_id, status FROM marketplace_listings WHERE id=%s", (listing_id,))
        l = c.fetchone()
        if not l or l['user_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "Listing not found"}), 404
        if l['status'] not in LIVE:
            db.close(); return jsonify({"error": "This listing is no longer on sale"}), 409
        files = [f for f in (request.files.getlist('photos') or [request.files.get('photo')]) if f and f.filename]
        if not files:
            db.close(); return jsonify({"error": "Add at least one new photo"}), 400
        urls = []
        try:
            if l['animal_id']:
                c.execute("SELECT COUNT(*) AS n FROM animal_photos WHERE animal_id=%s", (l['animal_id'],))
                n = c.fetchone()['n']
                for i, f in enumerate(files[:6]):
                    rel = save_photo(f, 'animals', l['animal_id'], suffix=f"{n + i}_{secrets.token_hex(3)}")
                    url = f"/uploads/{rel}"
                    c.execute("INSERT INTO animal_photos (animal_id, image_url, sort_order) VALUES (%s,%s,%s)",
                              (l['animal_id'], url, n + i))
                    urls.append(url)
                touch_animal(c, l['animal_id'], urls[0])
            else:
                rel = save_photo(files[0], 'listings', listing_id, suffix=secrets.token_hex(3))
                urls.append(f"/uploads/{rel}")
                c.execute("""UPDATE marketplace_listings SET photo_url=%s, photos_updated_at=NOW(), photo_reminded_at=NULL
                              WHERE id=%s""", (urls[0], listing_id))
        except ValueError as e:
            db.rollback(); db.close()
            return jsonify({"error": str(e)}), 400
        db.commit(); db.close()
        return jsonify({"photos": urls, "message": "New photos added. Your listing is up to date ✅"})
