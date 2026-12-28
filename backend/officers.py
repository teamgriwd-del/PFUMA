"""Which records an officer's account may meet, applied to every page, old and new.

1. Demo police and vets only meet demo records. Real police and vets never meet demo records.
2. A provincial or national ZRP post oversees. It gets counts, places and references,
   not names, phone numbers or documents, and it doesn't take a station's decisions.
3. An officer with a ZRP posting works the signup and clearance queues of their own area.
   Open theft reports stay visible to police in every province (see theft.py).

require_auth calls refuse() for every route, so a new route that names a record in its
address is covered without extra code. Lists add world() or area() to their own query.
"""
from flask import g, request

from dvs import DEMO_MARKER

OWNER = {
    'animal_id': "SELECT owner_id AS o FROM animals WHERE id=%s",
    'clearance_id': "SELECT seller_id AS o FROM sale_clearances WHERE id=%s",
    'permit_id': "SELECT owner_id AS o FROM movement_permits WHERE id=%s",
    'listing_id': "SELECT user_id AS o FROM marketplace_listings WHERE id=%s",
    'report_id': "SELECT farmer_id AS o FROM theft_reports WHERE id=%s",
    'req_id': "SELECT requested_by AS o FROM cooperative_vet_requests WHERE id=%s",
    'user_id': "SELECT id AS o FROM users WHERE id=%s",
}
OVERSIGHT = 'Your post oversees stations. A station officer opens this record or decides it.'


def is_demo(user):
    return user.get('avatar_seed') == DEMO_MARKER


def world(user, alias='u'):
    """SQL condition on a users row: the people this account may meet."""
    if user['role'] in ('Police', 'Veterinarian'):
        if is_demo(user):
            return f"{alias}.avatar_seed=%s", [DEMO_MARKER]
        return f"({alias}.avatar_seed IS NULL OR {alias}.avatar_seed<>%s)", [DEMO_MARKER]
    return '1=1', []


def meets(user, other):
    """The same rule for a users row that is already loaded."""
    return user['role'] not in ('Police', 'Veterinarian') or is_demo(user) == is_demo(other)


def posting(c):
    """The signed-in officer's ZRP posting, looked up once per request."""
    if not hasattr(g, 'zrp_posting'):
        import zrp
        g.zrp_posting = zrp.posting_of(c, g.current_user)
    return g.zrp_posting


def oversees():
    p = getattr(g, 'zrp_posting', None)
    return bool(p) and p['level'] in ('province', 'national')


def reachable(c, ids, role=None):
    """The accounts in `ids` that may still get an officer's notice: active, verified, still in that
    role, and not shut out by a faulty posting. Someone who never held a post still uses the older
    pages, so they stay. A former officer, whose posts have all ended, doesn't."""
    import dvs
    import zrp
    out = []
    for i in ids:
        c.execute("SELECT * FROM users WHERE id=%s", (i,))
        u = c.fetchone()
        if (not u or u['account_status'] == 'suspended' or u['verification_status'] != 'verified'
                or u['role'] not in ((role,) if role else ('Police', 'Veterinarian'))):
            continue
        module, table = (zrp, 'zrp_postings') if u['role'] == 'Police' else (dvs, 'dvs_postings')
        try:
            now = module.posting_of(c, u)
        except dvs.Stop:
            continue
        if not now:
            c.execute(f"SELECT 1 FROM {table} WHERE user_id=%s LIMIT 1", (i,))
            if c.fetchone():
                continue
        out.append(i)
    return out


def area(c, alias='u'):
    """SQL condition: the sellers and applicants in a posted officer's area."""
    p = posting(c) if g.current_user['role'] == 'Police' else None
    if not p or p['level'] == 'national':
        return '1=1', []
    if p['level'] == 'province':
        return f"{alias}.province=%s", [p['at']['province']['name']]
    return f"{alias}.province=%s AND TRIM({alias}.district)=%s", [p['at']['province']['name'], p['at']['district']['name']]


def in_area(c, user_id):
    sql, args = area(c)
    c.execute(f"SELECT 1 FROM users u WHERE u.id=%s AND {sql}", (user_id, *args))
    return bool(c.fetchone())


def refuse(c):
    """(message, code) when this officer may not use the record named in the address, else None."""
    me, rule, args = g.current_user, request.url_rule.rule, dict(request.view_args or {})
    if me['role'] not in ('Police', 'Veterinarian'):
        return None
    if me['role'] == 'Police':
        posting(c)
    if rule.startswith(('/zrp/', '/dvs/')):      # these pages apply their own posting
        return None
    data = request.get_json(silent=True) if request.is_json else None
    if isinstance(data, dict) and data.get('animal_id') and 'animal_id' not in args:
        args['animal_id'] = data['animal_id']
    named = [(OWNER[k], v) for k, v in args.items() if k in OWNER]
    if 'case_id' in args:
        named.append(("SELECT owner_id AS o FROM compliance_cases WHERE id=%s" if rule.startswith('/compliance/') else "SELECT farmer_id AS o FROM vet_cases WHERE id=%s", args['case_id']))
    for sql, value in named:
        c.execute(sql, (value,))
        row = c.fetchone()
        if not row or not row['o'] or row['o'] == me['id']:
            continue
        c.execute("SELECT avatar_seed FROM users WHERE id=%s", (row['o'],))
        if not meets(me, c.fetchone() or {}):
            return 'Not found', 404
    if oversees() and args.get('user_id') != me['id'] and not rule.endswith('/photos') and (
            {'animal_id', 'clearance_id', 'permit_id', 'report_id', 'case_id'} & set(args) or rule.endswith('/bids')
            or rule.startswith(('/documents/', '/verifications/', '/admin/', '/dashboard/'))):
        return OVERSIGHT, 403
    return None


def hide_names(rows, *fields):
    """Oversight posts keep the row and lose who it is about."""
    if oversees():
        for r in rows:
            r.update({f: None for f in fields if f in r}, read_only=True)
    return rows


def may_open_upload(c, me, category, filename):
    """Signatures and inspection photos follow the record they belong to."""
    if me['role'] != 'Police':
        return True
    import re
    import zrp
    g.current_user = me
    g.zrp_posting = zrp.posting_of(c, me)
    n = re.match(r'(\d+)', filename)
    if oversees() or not n:
        return False
    sql = OWNER['permit_id' if category == 'signatures' and 'vet-permit' in filename else 'clearance_id']
    c.execute(f"SELECT u.avatar_seed FROM users u WHERE u.id=({sql.replace(' AS o', '')})", (n.group(1),))
    owner = c.fetchone()
    return bool(owner) and meets(me, owner)
