"""Paddock boundary maths and the breach-alert rules for GA5067 collars.

Pure functions, no database. Tested in tests/test_geofence.py.

Why the rules look like this:
  * GA5067 GPS is about +-10 m (CEP). A cow grazing along a fence would
    "cross" it every few readings if we alerted on the raw line, and a
    farmer who gets three false alarms stops reading alarms.
  * So a reading only counts as OUTSIDE when it is more than `buffer_m`
    (default 15 m) beyond the boundary, and we need `confirm` (default 2)
    such readings in a row before alerting.
  * After an alert we stay quiet until the animal is clearly back in
    (>= RETURN_MARGIN_M inside), then say so. No alert spam.
"""

import math

EARTH_M_PER_DEG_LAT = 110_540.0
EARTH_M_PER_DEG_LON = 111_320.0
RETURN_MARGIN_M = 5.0
DEFAULT_BUFFER_M = 15
DEFAULT_CONFIRM = 2


def _projector(polygon):
    """Flat x/y in metres around the polygon's centre. A paddock is at most a
    few km across, where this is accurate to well under a metre."""
    lat0 = sum(p[0] for p in polygon) / len(polygon)
    lon0 = sum(p[1] for p in polygon) / len(polygon)
    k = math.cos(math.radians(lat0))

    def to_xy(lat, lon):
        return ((lon - lon0) * EARTH_M_PER_DEG_LON * k, (lat - lat0) * EARTH_M_PER_DEG_LAT)
    return to_xy


def distance_m(lat1, lon1, lat2, lon2):
    """Ground distance between two nearby points, in metres (same flat-earth
    model as the rest of this module: accurate to centimetres over a farm)."""
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * EARTH_M_PER_DEG_LON * k, (lat2 - lat1) * EARTH_M_PER_DEG_LAT)


def validate_polygon(polygon):
    """polygon: list of [lat, lon]. Returns a cleaned list or raises ValueError."""
    if not isinstance(polygon, list) or len(polygon) < 3:
        raise ValueError('A paddock needs at least 3 corners')
    if len(polygon) > 200:
        raise ValueError('Too many corners (200 max)')
    pts = []
    for p in polygon:
        lat, lon = float(p[0]), float(p[1])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('A corner is not a valid map position')
        pts.append([round(lat, 7), round(lon, 7)])
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    if len(pts) < 3:
        raise ValueError('A paddock needs at least 3 corners')
    if area_m2(pts) < 25:
        raise ValueError('That paddock is too small. Check the corners are in the right places')
    xs = [_projector(pts)(*p) for p in pts]
    if max(math.dist(a, b) for a in xs for b in xs) > 50_000:
        raise ValueError('That paddock is more than 50 km across. Check the corners')
    return pts


def area_m2(polygon):
    to_xy = _projector(polygon)
    xy = [to_xy(*p) for p in polygon]
    s = 0.0
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def _inside(x, y, xy):
    inside = False
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def signed_distance_m(lat, lon, polygon):
    """Distance from the point to the boundary in metres: positive = inside
    the paddock, negative = outside."""
    to_xy = _projector(polygon)
    xy = [to_xy(*p) for p in polygon]
    px, py = to_xy(lat, lon)
    d = min(_seg_dist(px, py, *a, *b) for a, b in zip(xy, xy[1:] + xy[:1]))
    return d if _inside(px, py, xy) else -d


def classify(dist_m, buffer_m=DEFAULT_BUFFER_M):
    """'inside', 'edge' (within the GPS-error buffer outside) or 'outside'."""
    if dist_m >= 0:
        return 'inside'
    return 'edge' if -dist_m < buffer_m else 'outside'


def evaluate(state, dist_m, buffer_m=DEFAULT_BUFFER_M, confirm=DEFAULT_CONFIRM):
    """One new reading for one collar.

    state: {'zone_state': 'in' | 'out' | None, 'out_streak': int}
    Returns (new_state, event) where event is None, 'breach' or 'returned'.
    """
    zone = state.get('zone_state')
    streak = int(state.get('out_streak') or 0)
    where = classify(dist_m, buffer_m)
    event = None

    if where == 'outside':
        streak += 1
        if streak >= confirm and zone != 'out':
            zone, event = 'out', 'breach'
    elif where == 'inside':
        streak = 0
        if zone == 'out':
            if dist_m >= RETURN_MARGIN_M:
                zone, event = 'in', 'returned'
        else:
            zone = 'in'
    # 'edge': too close to call. Keep the streak (out, edge, out still adds
    # up to two clear readings outside) but don't change anything.
    return {'zone_state': zone, 'out_streak': streak}, event


def describe_distance(dist_m):
    d = abs(dist_m)
    return f'{d / 1000:.1f} km' if d >= 1000 else f'{round(d)} m'
