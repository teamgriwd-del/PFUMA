"""Agriseen GA5067 LTE Cat-1 / LTE-M livestock collar: frame codec.

Source of truth: "GA5067 LTE Cat1 & LTE-M Payload V1.0" (Agriseen, 2023-07-06)
and "GA5067 additional AT commands V1.0" (2023-08-27), both kept in
PFUMA_INOTHO/PHYSICAL_TRACKERHARDWARE DOCUMENTS/.

Frame = Header(1) | Function ID(1) | Payload(n) | CK(1), big-endian.
  Header bit 7: 1 = uplink (device -> server), 0 = downlink.
  Header bits 0-6: fragmentation (0 = whole frame).
  CK = sum of every byte before it, & 0xFF.

Pure functions only: no database, no Flask. Tested in tests/test_ga5067.py
against the worked examples printed in the PDF.

Things the PDF does NOT say, which only a captured uplink from a real
collar can settle (the server stores every raw request so we can check):
  * how the HTTP body carries the frame (raw bytes, hex text or JSON); we
    accept all three and remember which one the collar used;
  * how the collar identifies itself (no IMEI in the frame). PFUMA gives
    every collar its own secret URL path at provisioning instead, so it
    never matters;
  * the downlink response format (we answer in the collar's own format).
"""

import base64
import binascii
import json
import re
import struct
from datetime import datetime, timezone

UPLINK = 0x80
DOWNLINK = 0x00

# Alarm status byte (payload doc §2.3, §2.5 bit list).
ALARM_BITS = {
    0: 'sos',
    1: 'low_battery',
    2: 'removed',
    3: 'powered_off',
    4: 'no_gps_fix',
    5: 'resend_enabled',   # informational: store-and-resend is on
    6: 'relay_enabled',    # informational: relay mode is on
}
# NOTE: the PDF's 0x04 example says 0x40 = "removal alarm", but its own bit
# list puts removal on bit 2 (0x04) and relay on bit 6 (0x40). We decode by
# the bit list and keep the raw byte, so a real removal test settles it.


class FrameError(ValueError):
    pass


def checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def _coord(raw: int) -> float:
    """Latitude/longitude field.

    The PDF says bit 31 marks the hemisphere (1 = south / west) with the
    rest as millionths of a degree (sign-magnitude). The field is also
    labelled Int32, which would mean two's complement. For Zimbabwe these
    give wildly different answers, so try sign-magnitude first and fall back
    to two's complement if it isn't a possible coordinate.
    """
    mag = (raw & 0x7FFFFFFF) / 1_000_000
    if mag <= 180:
        return -mag if raw & 0x80000000 else mag
    signed = raw - 0x100000000 if raw & 0x80000000 else raw
    return signed / 1_000_000


def decode_alarm(byte: int) -> list:
    return [name for bit, name in ALARM_BITS.items() if byte & (1 << bit)]


def _ts(u32: int) -> str:
    return datetime.fromtimestamp(u32, tz=timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _status_tail(b: bytes, o: int) -> dict:
    """Steps(2) Voltage(2) Battery%(1) Temp(s16) Humidity(1) Alarm(1)."""
    steps, volt, pct, temp, hum, alarm = struct.unpack_from('>HHBhBB', b, o)
    return {
        'steps': steps,
        'battery_v': volt / 100,
        'battery_pct': pct,
        'temp_c': temp / 100,
        'humidity_pct': hum,
        'alarm_byte': alarm,
        'alarms': decode_alarm(alarm),
    }


# Function ID -> fixed total frame length (header..CK) for fixed-size uplinks.
_FIXED_LEN = {0x01: 29, 0x03: 16, 0x04: 7, 0x09: 8}
# Command responses: 0x80 <id> <request id> <status> CK.
_ACK_IDS = {0x00, 0xB0, 0xB1, 0xB2, 0xB5, 0xC0, 0xC1, 0xC2, 0xD0}


def _frame_length(b: bytes, o: int) -> int:
    fid = b[o + 1]
    if fid in _FIXED_LEN:
        return _FIXED_LEN[fid]
    if fid in (0x02, 0x05):   # beacons: 5 bytes each after a count
        return 2 + 4 + 1 + b[o + 6] * 5 + 9 + 1
    if fid == 0x06:           # Eddystone: 7 bytes each
        return 2 + 4 + 1 + b[o + 6] * 7 + 9 + 1
    if fid in _ACK_IDS:
        # Query responses carry data; a plain set-response is 5 bytes. The
        # frame tells us nothing about which, so take the rest of the
        # buffer if the 5-byte reading doesn't checksum.
        if o + 5 <= len(b) and checksum(b[o:o + 4]) == b[o + 4]:
            return 5
        return len(b) - o
    raise FrameError(f'unknown function id 0x{fid:02X}')


def decode_frame(b: bytes) -> dict:
    """Decode one complete uplink frame. Raises FrameError if invalid."""
    if len(b) < 3:
        raise FrameError('frame too short')
    header, fid = b[0], b[1]
    if not header & 0x80:
        raise FrameError('not an uplink frame (header bit 7 is 0)')
    if header & 0x7F:
        raise FrameError(f'fragmented frame (header 0x{header:02X}); not supported yet')
    want = checksum(b[:-1])
    if want != b[-1]:
        raise FrameError(f'bad checksum: got 0x{b[-1]:02X}, expected 0x{want:02X}')

    out = {'function': fid}
    if fid == 0x01:
        ts, lat, lon, speed, heading, alt = struct.unpack_from('>IIIBHH', b, 2)
        out.update(kind='position', fix_time=_ts(ts), lat=_coord(lat), lon=_coord(lon),
                   speed_kmh=speed, heading=heading, altitude_m=alt, **_status_tail(b, 19))
    elif fid == 0x03:
        (ts,) = struct.unpack_from('>I', b, 2)
        out.update(kind='heartbeat', fix_time=_ts(ts), **_status_tail(b, 6))
    elif fid == 0x04:
        status, volt, pct = struct.unpack_from('>BHB', b, 2)
        out.update(kind='alarm', alarm_byte=status, alarms=decode_alarm(status),
                   battery_v=volt / 100, battery_pct=pct)
    elif fid == 0x09:
        hw1, hw2, sw1, sw2, sw3 = b[2:7]
        out.update(kind='version', hardware=f'{hw1}.{hw2}', firmware=f'{sw1}.{sw2}.{sw3}')
    elif fid in (0x02, 0x05, 0x06):
        (ts,) = struct.unpack_from('>I', b, 2)
        size = 7 if fid == 0x06 else 5
        n = b[6]
        beacons = [b[7 + i * size: 7 + (i + 1) * size].hex().upper() for i in range(n)]
        out.update(kind='beacons', fix_time=_ts(ts), beacons=beacons,
                   **_status_tail(b, 7 + n * size))
    elif fid in _ACK_IDS:
        out.update(kind='response', request_id=b[2] if len(b) > 3 else None,
                   ok=(len(b) == 5 and b[3] == 1) or len(b) > 5, data=b[3:-1].hex().upper())
    else:
        raise FrameError(f'unknown function id 0x{fid:02X}')
    return out


def split_frames(b: bytes) -> list:
    """A body may hold several frames back to back (e.g. stored fixes being
    resent after a coverage gap). Returns the list of frame byte strings."""
    frames, o = [], 0
    while o < len(b):
        if len(b) - o < 3:
            raise FrameError(f'{len(b) - o} trailing bytes')
        n = _frame_length(b, o)
        if n < 3 or o + n > len(b):
            raise FrameError('frame runs past the end of the body')
        frames.append(b[o:o + n])
        o += n
    return frames


_HEX = re.compile(r'^(?:[0-9A-Fa-f]{2})+$')


def extract_payload(body: bytes, content_type: str = '') -> tuple:
    """Find the frame bytes in an HTTP body. Returns (bytes, transport)
    where transport is 'binary', 'hex' or 'json:<field>'."""
    if body[:1] == b'\x80':
        return body, 'binary'
    text = body.decode('latin-1').strip()
    compact = re.sub(r'\s+', '', text)
    if compact and _HEX.match(compact) and compact[:2] == '80':
        return binascii.unhexlify(compact), 'hex'
    if text.startswith('{'):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        for key, val in _walk(obj):
            if not isinstance(val, str):
                continue
            v = re.sub(r'\s+', '', val)
            if _HEX.match(v) and v[:2] == '80':
                return binascii.unhexlify(v), f'json:{key}'
            try:
                raw = base64.b64decode(v, validate=True)
                if raw[:1] == b'\x80' and len(raw) >= 3:
                    return raw, f'json-b64:{key}'
            except (binascii.Error, ValueError):
                pass
    raise FrameError('no GA5067 frame found in the request body')


def _walk(obj, prefix=''):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f'{prefix}{k}') if isinstance(v, (dict, list)) else [(f'{prefix}{k}', v)]
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f'{prefix}[{i}]')


def encode_response(frame: bytes, transport: str) -> tuple:
    """Body + content type for a downlink, in the collar's own format."""
    if transport == 'hex':
        return frame.hex().upper(), 'text/plain'
    if transport.startswith('json-b64:'):
        return json.dumps({transport.split(':', 1)[1]: base64.b64encode(frame).decode()}), 'application/json'
    if transport.startswith('json:'):
        return json.dumps({transport.split(':', 1)[1]: frame.hex().upper()}), 'application/json'
    return frame, 'application/octet-stream'


# ── Downlink builders (server -> device) ──────────────────────────────

def _down(fid: int, payload: bytes = b'') -> bytes:
    body = bytes([DOWNLINK, fid]) + payload
    return body + bytes([checksum(body)])


def trigger_fix() -> bytes:
    """§3.7: take a GPS fix now and report it (no request id)."""
    return _down(0x01)


def restart(request_id: int) -> bytes:
    """§3.8: restart the collar (example 00B501B6). The only power-related
    command the GA5067 takes: switching it off and on is done with the magnet."""
    return _down(0xB5, bytes([request_id]))


def set_schedule(request_id: int, periods: list) -> bytes:
    """§3.1. periods: up to 3 dicts {interval_min, start:'HH:MM', end:'HH:MM'}.
    One period 00:00-23:59 means "all day"."""
    if not 1 <= len(periods) <= 3:
        raise ValueError('1 to 3 periods')
    payload = bytes([request_id])
    for i in range(3):
        if i < len(periods):
            p = periods[i]
            sh, sm = map(int, p['start'].split(':'))
            eh, em = map(int, p['end'].split(':'))
            payload += struct.pack('>BHBBBB', 1, int(p['interval_min']), sh, sm, eh, em)
        else:
            payload += bytes(7)
    return _down(0xB0, payload)


def set_step_threshold(request_id: int, steps: int) -> bytes:
    """§3.14: only take a new GPS fix after this many steps (0 = always)."""
    return _down(0xC2, struct.pack('>BH', request_id, steps))


def set_timezone(request_id: int, hours: int) -> bytes:
    """§3.10. Zimbabwe is UTC+2."""
    return _down(0xC0, struct.pack('>Bb', request_id, hours))


def set_position_mode(request_id: int, gps_first=True, store_and_resend=True) -> bytes:
    """§3.3. Store-and-resend keeps fixes taken out of coverage and sends
    them when signal returns (common on farms)."""
    mode = (0x01 if gps_first else 0x02) | (0x80 if store_and_resend else 0)
    return _down(0xB1, bytes([request_id, mode]))


# ── Setup sheet (AT commands for the vendor's BLE tool app) ───────────

def provisioning_commands(base_url: str, token: str, apn: str = 'default') -> list:
    """What GRIWD types into Agriseen's BLE tool once, before a collar ships
    (AT command doc §2.3). After this the collar talks to PFUMA on its own."""
    return [
        f'AT+CAT=CFG,URL,"{base_url}"',
        f'AT+CAT=CFG,UPLINKPATH,"/api/iot/ga5067/{token}/up"',
        f'AT+CAT=CFG,DOWNLINKPATH,"/api/iot/ga5067/{token}/down"',
        f'AT+CAT=CFG,APN,"{apn}"',
        'AT+TIMEZONE=2',
        'AT+TMODE=GPS,ON,0',
        'AT+TPERIOD=ON,30,00:00-23:59,OFF,10,00:00-00:00,OFF,10,00:00-00:00',
        'AT+CAT=TEST,11223344',   # §2.4: sends a test message now; it shows in the admin's setup sheet
    ]


# ── Encoder for uplinks (used by the replay/demo tool and the tests) ──

def _coord_raw(deg: float) -> int:
    mag = round(abs(deg) * 1_000_000)
    return mag | 0x80000000 if deg < 0 else mag


def build_position(ts: int, lat: float, lon: float, *, speed=0, heading=0, altitude=1450,
                   steps=0, battery_v=3.60, battery_pct=95, temp_c=24.0, humidity=50, alarm=0) -> bytes:
    """A 0x01 frame exactly as a collar would send it (sign-magnitude coords)."""
    body = bytes([UPLINK, 0x01]) + struct.pack(
        '>IIIBHHHHBhBB', ts, _coord_raw(lat), _coord_raw(lon), speed, heading, altitude,
        steps, round(battery_v * 100), battery_pct, round(temp_c * 100), humidity, alarm)
    return body + bytes([checksum(body)])


def build_heartbeat(ts: int, *, steps=0, battery_v=3.60, battery_pct=95, temp_c=24.0, humidity=50, alarm=0) -> bytes:
    """A 0x03 frame (report without a GPS fix), as in the PDF's heartbeat example."""
    body = bytes([UPLINK, 0x03]) + struct.pack('>IHHBhBB', ts, steps, round(battery_v * 100), battery_pct,
                                               round(temp_c * 100), humidity, alarm)
    return body + bytes([checksum(body)])


def build_alarm(alarm: int, battery_v=3.60, battery_pct=95) -> bytes:
    body = bytes([UPLINK, 0x04]) + struct.pack('>BHB', alarm, round(battery_v * 100), battery_pct)
    return body + bytes([checksum(body)])
