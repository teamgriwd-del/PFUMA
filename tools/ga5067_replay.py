#!/usr/bin/env python3
"""Replay a GA5067 track to PFUMA's collar uplink endpoint.

Examples (run from the repository root)::

    py tools/ga5067_replay.py --token TOKEN --track track.csv --base http://127.0.0.1:5000
    py tools/ga5067_replay.py --token TOKEN --track path.geojson --transport hex --interval 0.5
    py tools/ga5067_replay.py --token TOKEN --walk paddock.geojson --buffer-m 15 --dry-run
    py tools/ga5067_replay.py --token TOKEN --walk '[[lat,lon], ...]' --base http://127.0.0.1:5000

CSV files need ``timestamp,lat,lon`` columns. Timestamps may be Unix seconds,
Unix milliseconds, or ISO-8601 (a timezone-free ISO value is treated as UTC).
GeoJSON accepts a LineString, Feature, or FeatureCollection with LineString
geometries. Coordinates follow GeoJSON order: [longitude, latitude]. Optional
``coordTimes``/``timestamps`` arrays in feature properties provide timestamps;
otherwise points are stamped from the current UTC time at one-second intervals.

``--walk`` accepts a GeoJSON Polygon file or JSON ``[[lat, lon], ...]`` ring.
It makes a short path from just inside the paddock, to two points beyond the
configured/default buffer, and back inside. The latter is suitable for a local
breach/return demonstration. The polygon is used only to generate coordinates;
the replay endpoint processes them like ordinary collar messages.

Only the Python standard library is used here, plus the repository's
``backend/ga5067.py`` codec. ``--dry-run`` prints every encoded frame and does
not make HTTP requests or wait between frames.
"""

import argparse
import csv
import datetime as dt
import json
import math
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
import ga5067  # noqa: E402


def parse_timestamp(value):
    value = str(value).strip()
    try:
        number = float(value)
    except ValueError:
        text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        stamp = dt.datetime.fromisoformat(text)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=dt.timezone.utc)
        return int(stamp.timestamp())
    if number > 100_000_000_000:  # common Unix milliseconds
        number /= 1000
    return int(number)


def check_point(ts, lat, lon):
    ts, lat, lon = int(ts), float(lat), float(lon)
    if not 0 <= ts <= 0xFFFFFFFF:
        raise ValueError(f"Timestamp is outside the GA5067 U32 range: {ts}")
    if not math.isfinite(lat) or not -90 <= lat <= 90:
        raise ValueError(f"Invalid latitude: {lat}")
    if not math.isfinite(lon) or not -180 <= lon <= 180:
        raise ValueError(f"Invalid longitude: {lon}")
    return ts, lat, lon


def read_csv_track(path):
    points = []
    with open(path, "r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError("CSV needs a header row: timestamp,lat,lon")
        fields = {name.strip().lower(): name for name in reader.fieldnames if name}
        missing = {"timestamp", "lat", "lon"} - fields.keys()
        if missing:
            raise ValueError("CSV is missing columns: " + ", ".join(sorted(missing)))
        for line, row in enumerate(reader, start=2):
            try:
                points.append(check_point(parse_timestamp(row[fields["timestamp"]]),
                                          row[fields["lat"]], row[fields["lon"]]))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"CSV line {line}: {exc}") from exc
    if not points:
        raise ValueError("CSV has no track points")
    return points


def _geojson_lines(obj):
    kind = obj.get("type") if isinstance(obj, dict) else None
    if kind == "FeatureCollection":
        for feature in obj.get("features", []):
            yield from _geojson_lines(feature)
    elif kind == "Feature":
        geometry = obj.get("geometry") or {}
        if geometry.get("type") == "LineString":
            yield geometry.get("coordinates", []), obj.get("properties") or {}
    elif kind == "LineString":
        yield obj.get("coordinates", []), obj.get("properties") or {}


def read_geojson_track(path):
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read GeoJSON track: {exc}") from exc
    lines = list(_geojson_lines(obj))
    if not lines:
        raise ValueError("GeoJSON must contain a LineString geometry")
    points = []
    next_ts = int(time.time())
    for coordinates, properties in lines:
        times = properties.get("coordTimes") or properties.get("timestamps") or []
        for index, pair in enumerate(coordinates):
            if len(pair) < 2:
                raise ValueError("Each GeoJSON coordinate must contain longitude and latitude")
            ts = parse_timestamp(times[index]) if index < len(times) else next_ts
            points.append(check_point(ts, pair[1], pair[0]))
            next_ts = max(next_ts + 1, ts + 1)
    if not points:
        raise ValueError("GeoJSON LineString has no coordinates")
    return points


def _load_json_or_file(value):
    value = value.strip()
    if value.startswith(("[", "{")):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid inline JSON: {exc}") from exc
    candidate = Path(value)
    if candidate.is_file():
        try:
            return json.loads(candidate.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read paddock file: {exc}") from exc
    raise ValueError("--walk expects a GeoJSON Polygon file or JSON [[lat,lon], ...]")


def read_polygon(value):
    obj = _load_json_or_file(value)
    if isinstance(obj, dict):
        if obj.get("type") == "Feature":
            obj = obj.get("geometry") or {}
        if obj.get("type") != "Polygon":
            raise ValueError("GeoJSON paddock must be a Polygon")
        rings = obj.get("coordinates") or []
        if not rings:
            raise ValueError("GeoJSON Polygon has no outer ring")
        # GeoJSON order is [longitude, latitude].
        points = [[float(pair[1]), float(pair[0])] for pair in rings[0] if len(pair) >= 2]
    elif isinstance(obj, list):
        # Plain JSON order matches backend/geofence.py: [latitude, longitude].
        points = [[float(pair[0]), float(pair[1])] for pair in obj if len(pair) >= 2]
    else:
        raise ValueError("--walk expects a Polygon or a list of [lat,lon] points")
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(points) < 3:
        raise ValueError("Paddock polygon needs at least three distinct corners")
    for lat, lon in points:
        check_point(0, lat, lon)
    return points


def _xy_polygon(polygon):
    lat0 = sum(p[0] for p in polygon) / len(polygon)
    lon0 = sum(p[1] for p in polygon) / len(polygon)
    k = math.cos(math.radians(lat0))
    xy = [((lon - lon0) * 111320 * k, (lat - lat0) * 110540) for lat, lon in polygon]
    return xy, lat0, lon0, k


def _inside(x, y, xy):
    inside = False
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _distance_to_edges(x, y, xy):
    best = float("inf")
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        dx, dy = x2 - x1, y2 - y1
        length2 = dx * dx + dy * dy
        if length2 == 0:
            d = math.hypot(x - x1, y - y1)
        else:
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / length2))
            d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
        best = min(best, d)
    return best


def _latlon(x, y, lat0, lon0, k):
    if abs(k) < 1e-8:
        raise ValueError("Cannot generate a walk this close to the poles")
    return lat0 + y / 110540, lon0 + x / (111320 * k)


def generate_walk(polygon, buffer_m=15):
    """Return inside, two confirmed-outside, and returned-inside points."""
    xy, lat0, lon0, k = _xy_polygon(polygon)
    twice_area = sum(x1 * y2 - x2 * y1
                     for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]))
    if abs(twice_area) < 50:  # at least 25 m^2, like geofence.validate_polygon
        raise ValueError("Paddock polygon is degenerate or smaller than 25 square metres")
    ccw = twice_area > 0
    edges = sorted(zip(xy, xy[1:] + xy[:1]),
                   key=lambda e: math.dist(e[0], e[1]), reverse=True)
    chosen = None
    for (x1, y1), (x2, y2) in edges:
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length < 2:
            continue
        # For a CCW ring the interior is left of each directed edge.
        inward = (-dy / length, dx / length) if ccw else (dy / length, -dx / length)
        midpoint = ((x1 + x2) / 2, (y1 + y2) / 2)
        for inset in (6, 8, 12, 20, 30):
            ix, iy = midpoint[0] + inward[0] * inset, midpoint[1] + inward[1] * inset
            if not _inside(ix, iy, xy) or _distance_to_edges(ix, iy, xy) < 5.1:
                continue
            for extra in (10, 25, 50, 100, 200, 500):
                d = buffer_m + extra
                ox, oy = midpoint[0] - inward[0] * d, midpoint[1] - inward[1] * d
                if not _inside(ox, oy, xy) and _distance_to_edges(ox, oy, xy) > buffer_m + 1:
                    ox2, oy2 = midpoint[0] - inward[0] * (d + 20), midpoint[1] - inward[1] * (d + 20)
                    if not _inside(ox2, oy2, xy) and _distance_to_edges(ox2, oy2, xy) > buffer_m + 1:
                        chosen = ((ix, iy), (ox, oy), (ox2, oy2))
                        break
            if chosen:
                break
        if chosen:
            break
    if not chosen:
        raise ValueError("Could not find a clear inside-to-outside path for this paddock")

    inside, outside1, outside2 = chosen
    raw = [inside, outside1, outside2, inside]
    now = int(time.time())
    return [check_point(now + i, *_latlon(x, y, lat0, lon0, k)) for i, (x, y) in enumerate(raw)]


def _parser():
    parser = argparse.ArgumentParser(description="Replay GA5067 positions to PFUMA's local or remote collar endpoint.")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--track", metavar="FILE", help="CSV or GeoJSON track file")
    source.add_argument("--walk", metavar="POLYGON", help="GeoJSON Polygon file or JSON [[lat,lon], ...]")
    parser.add_argument("--base", default="http://127.0.0.1:5000", help="PFUMA base URL (default: %(default)s)")
    parser.add_argument("--token", required=True, help="collar's secret uplink token")
    parser.add_argument("--transport", choices=("binary", "hex"), default="binary",
                        help="HTTP body encoding (default: %(default)s)")
    parser.add_argument("--interval", type=float, default=1.0,
                        help="seconds between POSTs; use 0 for no delay (default: %(default)s)")
    parser.add_argument("--buffer-m", type=float, default=15.0,
                        help="outside distance used by --walk (default: %(default)s)")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout seconds (default: %(default)s)")
    parser.add_argument("--dry-run", action="store_true", help="print frame hex without sending or waiting")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.interval < 0 or not math.isfinite(args.interval):
        raise ValueError("--interval must be a finite non-negative number")
    if args.buffer_m <= 0 or not math.isfinite(args.buffer_m):
        raise ValueError("--buffer-m must be a finite positive number")
    if args.timeout <= 0 or not math.isfinite(args.timeout):
        raise ValueError("--timeout must be a finite positive number")
    if not args.token or "/" in args.token or "\\" in args.token:
        raise ValueError("--token must be a non-empty path token")

    if args.track:
        suffix = Path(args.track).suffix.lower()
        points = read_geojson_track(args.track) if suffix in (".json", ".geojson") else read_csv_track(args.track)
    else:
        points = generate_walk(read_polygon(args.walk), args.buffer_m)

    base = args.base.rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("--base must start with http:// or https://")
    url = f"{base}/api/iot/ga5067/{quote(args.token, safe='')}/up"

    for index, (timestamp, lat, lon) in enumerate(points, start=1):
        frame = ga5067.build_position(timestamp, lat, lon)
        frame_hex = frame.hex().upper()
        print(f"{index}/{len(points)} {timestamp} lat={lat:.7f} lon={lon:.7f} frame={frame_hex}")
        if args.dry_run:
            continue

        if args.transport == "hex":
            body, content_type = frame_hex.encode("ascii"), "text/plain; charset=utf-8"
        else:
            body, content_type = frame, "application/octet-stream"
        request = Request(url, data=body, headers={"Content-Type": content_type}, method="POST")
        try:
            with urlopen(request, timeout=args.timeout) as response:
                result = response.read(512).decode("utf-8", errors="replace").strip()
                print(f"  HTTP {response.status}" + (f": {result}" if result else ""))
        except HTTPError as exc:
            result = exc.read(512).decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"Uplink {index}/{len(points)} failed: HTTP {exc.code} {result}") from exc
        except URLError as exc:
            raise RuntimeError(f"Uplink {index}/{len(points)} could not reach {base}: {exc.reason}") from exc
        if index < len(points) and args.interval:
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, TypeError, IndexError, KeyError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
