"""Puts the real country, 8 provinces and 60 districts (districts.py) into the DVS office list, beside any demo rows.

    python load_districts.py           # only check and report; changes nothing
    python load_districts.py --load    # add what is missing, then check

Uses the same PFUMA_DB_* variables as the backend. It never renames, moves or deletes a row, and
never touches a demo row. The report gives counts and record numbers, no names or phone numbers.
Exit code 1 means something still needs a person.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import districts  # noqa: E402
import dvs  # noqa: E402
import zrp  # noqa: E402


def real_units(c):
    c.execute("SELECT id, kind, name, parent_id FROM dvs_units WHERE NOT is_demo AND kind IN ('national','province','district') ORDER BY id")
    return c.fetchall()


def load(c):
    """Adds the missing rows. Returns how many were added."""
    have = {(u['kind'], u['name'], u['parent_id']): u['id'] for u in reversed(real_units(c))}
    added = 0

    def unit(kind, name, parent):
        nonlocal added
        if (kind, name, parent) not in have:
            c.execute("INSERT INTO dvs_units (kind, name, parent_id, is_demo) VALUES (%s,%s,%s,FALSE)", (kind, name, parent))
            have[(kind, name, parent)] = c.lastrowid
            added += 1
        return have[(kind, name, parent)]

    top = unit('national', 'Zimbabwe', None)
    for p, names in districts.DISTRICTS.items():
        pid = unit('province', p, top)
        for d in names:
            unit('district', d, pid)
    return added


def problems(c):
    """What a person has to fix before real vets are posted."""
    out, rows = [], real_units(c)
    by_id = {u['id']: u for u in rows}
    def above(u):
        up = by_id.get(u['parent_id'])      # not there: a missing, demo or field office
        return None if u['parent_id'] is None else (up['kind'], up['name']) if up else ('unknown', u['parent_id'])
    found = [(u['kind'], u['name'], above(u)) for u in rows]
    wanted = {('national', 'Zimbabwe', None)} | {('province', p, ('national', 'Zimbabwe')) for p in districts.DISTRICTS} \
        | {('district', d, ('province', p)) for p, names in districts.DISTRICTS.items() for d in names}
    out += [f'Missing: {k} {n}' for k, n, _ in sorted(wanted - set(found), key=str)]
    out += [f"Not on the checked list, or under the wrong office: {k} {n} (row {u['id']})" for (k, n, p), u in zip(found, rows) if (k, n, p) not in wanted]
    out += [f'Entered twice: {k} {n}' for k, n, p in sorted({x for x in found if found.count(x) > 1}, key=str)]
    for label, module, table in (('DVS', dvs, 'dvs'), ('ZRP', zrp, 'zrp')):
        c.execute(f"SELECT p.*, u.kind, u.is_demo AS unit_demo, u.parent_id FROM {table}_postings p LEFT JOIN {table}_units u ON u.id=p.unit_id WHERE p.revoked_at IS NULL")
        for p in c.fetchall():
            if module.broken_posting(c, p):
                out.append(f"{label} posting {p['id']} isn't linked to its district, province and country, or mixes demo and real")
    return out


def notes(c):
    """Things to look at that don't stop the rollout."""
    find, out = zrp.district_finder(), []
    c.execute("SELECT id, district, province FROM users WHERE role='Farmer' AND (avatar_seed IS NULL OR avatar_seed<>%s)", (dvs.DEMO_MARKER,))
    farmers = c.fetchall()
    covered = lambda f: f['province'] in districts.DISTRICTS and (f['district'] or '').strip() in districts.DISTRICTS[f['province']]
    alone = [str(f['id']) for f in farmers if not covered(f)]
    read = sum(1 for f in farmers if find(f['district']))
    out.append(f'Real farmer accounts: {len(farmers)}. With a DVS district office: {len(farmers) - len(alone)}. Readable by a road check: {read}.')
    if alone:
        out.append(f"No district vet sees these accounts (a city, a town, or a district written differently): {', '.join(alone)}. "
                   'Check each one with the farmer. DVS still has to say who covers the cities and towns.')
    c.execute("""SELECT cc.id FROM compliance_cases cc JOIN users u ON u.id=cc.owner_id WHERE cc.conditional_clearance AND cc.conditional_until > %s
                    AND cc.stage NOT IN ('resolved','waived') ORDER BY cc.id""", (dvs.today() + dvs.datetime.timedelta(days=6),))
    long = [str(r['id']) for r in c.fetchall()]
    out.append(f"One-sale permissions that run past seven days: {len(long)}" + (f". A vet should review cases {', '.join(long)}." if long else '.'))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--load', action='store_true')
    args = ap.parse_args()
    from seed_demo_data import connect
    db = connect()
    try:
        c = db.cursor()
        if args.load:
            print(f'Added {load(c)} rows.')
            db.commit()
        wrong, look = problems(c), notes(c)
    finally:
        db.close()
    print('\n'.join(look + (['TO FIX:'] + wrong if wrong else ['The district list is complete and every posting is linked.'])))
    return 1 if wrong else 0


if __name__ == '__main__':
    sys.exit(main())
