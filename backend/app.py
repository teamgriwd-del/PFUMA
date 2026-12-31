import os
import re
import csv
import io
import json
import glob
import math
import random
import secrets
import functools
import datetime
import threading
import time as time_mod

from flask import Flask, jsonify, request, g, send_from_directory
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.utils import secure_filename
import pymysql
import bcrypt
import jwt
import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

import officers
import protocols

app = Flask(__name__)

# ── CONFIG ───────────────────────────────────────────────────────
# PFUMA_ENV gates every production-only hardening default below. Anything
# reachable from the internet MUST run with PFUMA_ENV=production set —
# treat "forgot to set this" as the expected failure mode and default
# every check to the safe (locked-down) behaviour, not the convenient one.
IS_PRODUCTION = os.environ.get('PFUMA_ENV', 'development').lower() == 'production'

# Per-kg live-weight seed values for the `market_rates` table (see
# ensure_schema and scan_livestock_market_rates below) — only used to seed
# the table on first run and as an absolute last-resort fallback if the DB
# read itself fails. The live values in `market_rates` are what every
# valuation actually uses, and get refreshed by scan_livestock_market_rates()
# from AMA Zimbabwe's real weekly market bulletin (ama.co.zw/bulletins/).
#
# These particular numbers replace an earlier pass that used Selina
# Wamucii's aggregator-published "wholesale" ranges (Cattle $3.40/kg etc) —
# cross-checking against AMA's actual weekly auction/producer-price data
# (Bulletin 21 of 2025) showed that source's numbers were roughly double
# real live-weight prices, most likely because it was reporting a dressed/
# retail meat price rather than a true live-animal price. Corrected here to:
#   Cattle: straight average of live grades at the Mount Hampden cattle
#            auction (breeding cow, feeder/weaner steer & heifer, etc.) —
#            a direct live-weight figure, no conversion needed.
#   Goat/Sheep/Pig: AMA only publishes a carcass/producer price for these
#            (graded Super/Choice/Standard/Inferior) — converted to a live-
#            weight estimate via standard dressing percentages (~47% for
#            goat/sheep, ~72% for pig), so these three carry more estimation
#            uncertainty than the cattle figure.
DEFAULT_LIVESTOCK_PRICE_PER_KG_USD = {'Cattle': 1.79, 'Goat': 1.02, 'Sheep': 1.25, 'Pig': 1.66}

# Standard live-to-carcass dressing percentages, used only to convert AMA's
# carcass/producer prices into a live-weight estimate for species that don't
# have a live-auction table of their own (see scan_livestock_market_rates).
DRESSING_PERCENTAGE = {'Goat': 0.47, 'Sheep': 0.47, 'Pig': 0.72}

SECRET_KEY = os.environ.get('PFUMA_SECRET_KEY')
if not SECRET_KEY:
    if IS_PRODUCTION:
        raise RuntimeError(
            "PFUMA_SECRET_KEY is not set. Refusing to start in production without it — "
            "this key signs every login session; a guessable or shared default lets "
            "anyone forge a session for any account, including Admin."
        )
    # Local dev only: a fresh random secret per process. Unlike a hardcoded
    # string, this is never the same value twice and is never sitting in
    # the (public) repo, so it can't be used to forge tokens — the only
    # cost is that restarting the dev server invalidates existing sessions.
    SECRET_KEY = secrets.token_hex(32)
    print("[WARNING] PFUMA_SECRET_KEY not set — using a random one-time dev secret. "
          "Sessions won't survive a restart. Set PFUMA_SECRET_KEY before deploying.")

TOKEN_TTL_HOURS = 24 * 7  # 1 week

# CORS: restrict to known frontend origins in production; permissive for
# local dev across the usual Vite/Expo ports so nothing here blocks testing.
_default_dev_origins = (
    "http://localhost:5173,http://127.0.0.1:5173,"
    "http://localhost:5174,http://127.0.0.1:5174,"
    "http://localhost:5175,http://127.0.0.1:5175,"
    "http://localhost:8081,http://localhost:19006"
)
_allowed_origins = os.environ.get('PFUMA_ALLOWED_ORIGINS', _default_dev_origins).split(',')
CORS(app, resources={r"/*": {"origins": [o.strip() for o in _allowed_origins if o.strip()]}})

# Cap request/upload size so a huge file can't fill the disk or exhaust
# memory — one animal/listing photo or ID document, generously sized.
app.config['MAX_CONTENT_LENGTH'] = 15 * 1024 * 1024  # 15 MB

limiter = Limiter(get_remote_address, app=app, storage_uri="memory://", default_limits=[])

UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_DOC_EXT = {'.pdf', '.jpg', '.jpeg', '.png'}
ALLOWED_IMG_EXT = {'.jpg', '.jpeg', '.png', '.webp'}
# Messenger attachments — images plus common documents (a health passport
# scan, a movement permit) since a chat attachment isn't always a photo.
ALLOWED_ATTACHMENT_EXT = ALLOWED_IMG_EXT | {'.pdf', '.doc', '.docx'}

# Roles that are not self-service — provisioned by an existing Police officer.
ADMIN_PROVISIONED_ROLES = {'Police'}

# Self-signup only ever creates these roles. Anything else (Police — see
# above — or the hidden Admin oversight role) is rejected with the same
# generic message, so probing the API with an unexpected role value never
# confirms whether that role even exists.
ALLOWED_SELF_SIGNUP_ROLES = {'Farmer', 'Veterinarian', 'Supplier', 'Buyer'}

# Roles removed from the platform. Their rows are deliberately left in the
# database (no destructive migration), but they can't log in, and they're
# kept out of every directory, queue and admin count.
RETIRED_ROLES = ('Institution',)
RETIRED_ROLES_SQL = "('" + "','".join(RETIRED_ROLES) + "')"

# Stock photo used only when a Farmer skips the photo-upload step — mirrors
# src/App.jsx's IMAGE_BY_SPECIES so web/mobile show the same fallback.
SPECIES_STOCK_IMAGES = {
    'Cattle': 'https://images.unsplash.com/photo-1546445317-29f4545e9d53?auto=format&fit=crop&q=80&w=800',
    'Goat':   'https://images.unsplash.com/photo-1524024973431-2ad916746881?auto=format&fit=crop&q=80&w=800',
    'Sheep':  'https://images.unsplash.com/photo-1484557985045-edf25e08da73?auto=format&fit=crop&q=80&w=800',
    'Pig':    'https://images.unsplash.com/photo-1516467508483-a7212febe31a?auto=format&fit=crop&q=80&w=800',
}

# ── ZIMBABWE-SPECIFIC FORMAT VALIDATION ─────────────────────────────
# Mobile prefixes per POTRAZ's national numbering plan: Econet 077/078,
# NetOne 071, Telecel 073. Accepts local (077...) or international
# (+263 77... / 26377...) form and normalises to the local 0-prefixed form.
ZW_MOBILE_PREFIXES = ('071', '073', '077', '078')


def normalize_zw_phone(raw):
    """Returns the normalized '0XXXXXXXXX' form of a Zimbabwean mobile
    number, or None if it isn't a recognized Zimbabwean mobile format.
    Landlines (province area codes, not 07x-mobile) are out of scope —
    PFUMA/INOTHO accounts are expected to be reachable by SMS/call for
    verification, same as the rest of the signup flow."""
    digits = re.sub(r'\D', '', raw or '')
    if digits.startswith('263'):
        digits = '0' + digits[3:]
    elif digits.startswith('0'):
        pass
    elif len(digits) == 9:
        digits = '0' + digits
    if len(digits) != 10 or not digits.startswith(ZW_MOBILE_PREFIXES):
        return None
    return digits


# Zimbabwe national ID format: NN-NNNNNNN L NN (district code - serial -
# check letter - citizenship code), e.g. "63-1234567A00". Serial length
# varies 4-7 digits across older/newer IDs. This checks STRUCTURE only —
# the check-letter's underlying computation isn't publicly documented
# anywhere we could verify, so we deliberately don't pretend to validate
# it mathematically; format-checking still catches typos and made-up
# numbers, and Police/Vet reviewers cross-check the uploaded ID photo
# against the typed number during verification.
ZW_ID_RE = re.compile(r'^(\d{2})[\s-]?(\d{4,7})[\s-]?([A-Za-z])[\s-]?(\d{2})$')


def normalize_zw_national_id(raw):
    """Returns the canonical 'NN-NNNNNNNL NN' form, or None if the input
    doesn't match the Zimbabwe national ID structure."""
    if not raw:
        return None
    m = ZW_ID_RE.match(raw.strip())
    if not m:
        return None
    district, serial, letter, citizenship = m.groups()
    return f"{district}-{serial}{letter.upper()}{citizenship}"


_DB_HOST = os.environ.get('PFUMA_DB_HOST', 'localhost')
# PyMySQL 2.x tries TLS on every connection unless told not to, building a
# fresh certificate context each time (~0.3 s of CPU on Windows, holding the
# GIL, so concurrent requests queue behind it). TLS to a database on this
# same machine protects nothing, so skip it for local hosts only.
_DB_LOCAL = _DB_HOST in ('localhost', '127.0.0.1', '::1')


def get_db():
    return pymysql.connect(
        host=_DB_HOST,
        port=int(os.environ.get('PFUMA_DB_PORT', '3306')),
        user=os.environ.get('PFUMA_DB_USER', 'root'),
        password=os.environ.get('PFUMA_DB_PASSWORD', ''),
        database=os.environ.get('PFUMA_DB_NAME', 'pfuma'),
        charset='utf8mb4',
        cursorclass=pymysql.cursors.DictCursor,
        **({'ssl_disabled': True} if _DB_LOCAL else {}),
    )


def ensure_schema():
    """Creates tables added after the first release, if they don't already
    exist. CREATE TABLE IF NOT EXISTS is a no-op against an up-to-date
    database, so this is safe to run on every startup — it exists so a
    production database doesn't need a manual schema.sql re-import (and the
    credentials that would require) just to pick up a new feature's tables.
    Mirrors the full DDL in schema.sql; keep both in sync."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
          id              INT AUTO_INCREMENT PRIMARY KEY,
          user_id         INT NOT NULL,
          type            VARCHAR(40) NOT NULL,
          title           VARCHAR(150) NOT NULL,
          message         VARCHAR(300) NOT NULL,
          related_user_id INT NULL,
          listing_id      INT NULL,
          animal_id       INT NULL,
          read_at         TIMESTAMP NULL,
          created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (user_id)         REFERENCES users(id)                 ON DELETE CASCADE,
          FOREIGN KEY (related_user_id) REFERENCES users(id)                 ON DELETE SET NULL,
          FOREIGN KEY (listing_id)      REFERENCES marketplace_listings(id)  ON DELETE SET NULL,
          FOREIGN KEY (animal_id)       REFERENCES animals(id)               ON DELETE SET NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS animal_photos (
          id         INT AUTO_INCREMENT PRIMARY KEY,
          animal_id  INT NOT NULL,
          image_url  VARCHAR(300) NOT NULL,
          sort_order INT DEFAULT 0,
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (animal_id) REFERENCES animals(id) ON DELETE CASCADE
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS geofences (
          id          INT AUTO_INCREMENT PRIMARY KEY,
          owner_id    INT NOT NULL,
          name        VARCHAR(120) NOT NULL,
          center_lat  DECIMAL(9,6) NOT NULL,
          center_lon  DECIMAL(9,6) NOT NULL,
          radius_m    INT NOT NULL,
          created_by  INT NULL,
          created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (owner_id)   REFERENCES users(id) ON DELETE CASCADE,
          FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS medication_recommendations (
          id             INT AUTO_INCREMENT PRIMARY KEY,
          animal_id      INT NOT NULL,
          farmer_id      INT NOT NULL,
          vet_id         INT NOT NULL,
          medicine_name  VARCHAR(120) NOT NULL,
          dose_ml        DECIMAL(8,2) NOT NULL,
          frequency      VARCHAR(100),
          notes          TEXT,
          status         ENUM('pending','administered','declined') DEFAULT 'pending',
          created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          administered_at TIMESTAMP NULL,
          FOREIGN KEY (animal_id) REFERENCES animals(id) ON DELETE CASCADE,
          FOREIGN KEY (farmer_id) REFERENCES users(id)   ON DELETE CASCADE,
          FOREIGN KEY (vet_id)    REFERENCES users(id)   ON DELETE CASCADE
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS valuation_certificates (
          id                 INT AUTO_INCREMENT PRIMARY KEY,
          animal_id          INT NOT NULL,
          owner_id_at_issue  INT NOT NULL,
          estimated_value    DECIMAL(10,2) NOT NULL,
          issued_by          INT NOT NULL,
          verification_code  VARCHAR(20) NOT NULL UNIQUE,
          created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (animal_id)         REFERENCES animals(id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id_at_issue) REFERENCES users(id)   ON DELETE CASCADE,
          FOREIGN KEY (issued_by)         REFERENCES users(id)   ON DELETE CASCADE
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS movement_permits (
          id                 INT AUTO_INCREMENT PRIMARY KEY,
          permit_number      VARCHAR(20) UNIQUE,
          animal_id          INT NOT NULL,
          owner_id           INT NOT NULL,
          vet_id             INT NULL,
          status             ENUM('pending','issued','rejected') NOT NULL DEFAULT 'pending',
          bulls INT DEFAULT 0, calves INT DEFAULT 0, cows INT DEFAULT 0, oxen INT DEFAULT 0, steers INT DEFAULT 0,
          pigs  INT DEFAULT 0, sheep  INT DEFAULT 0, goats INT DEFAULT 0,
          other_count INT DEFAULT 0, other_description VARCHAR(120),
          from_district      VARCHAR(80) NOT NULL,
          to_district        VARCHAR(80) NOT NULL,
          period_days        INT NOT NULL,
          route_method       VARCHAR(300),
          fee_amount         DECIMAL(10,2),
          fee_words          VARCHAR(200),
          special_instructions VARCHAR(300),
          vet_rank           ENUM('VEA','AHI','GVO') NULL,
          vet_name_block     VARCHAR(120),
          vet_station        VARCHAR(120),
          vet_signature_path VARCHAR(300),
          rejection_reason   VARCHAR(300),
          issued_at          TIMESTAMP NULL,
          expires_at         TIMESTAMP NULL,
          created_at         TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (animal_id) REFERENCES animals(id) ON DELETE CASCADE,
          FOREIGN KEY (owner_id)  REFERENCES users(id)   ON DELETE CASCADE,
          FOREIGN KEY (vet_id)    REFERENCES users(id)   ON DELETE SET NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS animal_transfers (
          id              INT AUTO_INCREMENT PRIMARY KEY,
          animal_id       INT NOT NULL,
          from_owner_id   INT NOT NULL,
          transfer_code   VARCHAR(12) NOT NULL UNIQUE,
          status          ENUM('pending','claimed','cancelled') NOT NULL DEFAULT 'pending',
          claimed_by      INT NULL,
          created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          expires_at      TIMESTAMP NOT NULL,
          claimed_at      TIMESTAMP NULL,
          FOREIGN KEY (animal_id)     REFERENCES animals(id) ON DELETE CASCADE,
          FOREIGN KEY (from_owner_id) REFERENCES users(id)   ON DELETE CASCADE,
          FOREIGN KEY (claimed_by)    REFERENCES users(id)   ON DELETE SET NULL
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS import_logs (
          id             INT AUTO_INCREMENT PRIMARY KEY,
          admin_id       INT NOT NULL,
          source_label   VARCHAR(80) NOT NULL,
          filename       VARCHAR(200),
          row_count      INT NOT NULL DEFAULT 0,
          matched_count  INT NOT NULL DEFAULT 0,
          created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY (admin_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)

    # Column-level upgrades for tables that already existed on some deployed
    # database (CREATE TABLE IF NOT EXISTS is a no-op against those, so a
    # column added after first release never lands without this).
    #
    # `ADD COLUMN IF NOT EXISTS` is a MariaDB-only extension — plain MySQL
    # (which is what's actually running here) rejects it outright with a
    # syntax error, which silently no-opped every one of these on every
    # startup until this was caught. Checking information_schema first and
    # only running a plain ALTER when the column is truly missing works on
    # both engines.
    def add_column_if_missing(table, column, ddl):
        c.execute("""
            SELECT COUNT(*) AS n FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = %s AND column_name = %s
        """, (table, column))
        if c.fetchone()['n'] == 0:
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
            except Exception as e:
                print(f"[WARNING] could not add {table}.{column}: {e}")

    add_column_if_missing('sale_clearances', 'leader_clearance', "leader_clearance ENUM('attested','not_applicable') NULL")
    add_column_if_missing('sale_clearances', 'leader_type', "leader_type ENUM('Sabuku','Mambo') NULL")
    add_column_if_missing('sale_clearances', 'leader_name', "leader_name VARCHAR(120)")
    add_column_if_missing('sale_clearances', 'leader_village', "leader_village VARCHAR(120)")
    add_column_if_missing('sale_clearances', 'leader_cleared_on', "leader_cleared_on DATE")
    add_column_if_missing('sale_clearances', 'leader_reference', "leader_reference VARCHAR(80)")
    add_column_if_missing('sale_clearances', 'leader_document_path', "leader_document_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'leader_na_reason', "leader_na_reason VARCHAR(200)")
    add_column_if_missing('sale_clearances', 'officer_photo_path', "officer_photo_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'livestock_register_no', "livestock_register_no VARCHAR(60)")
    add_column_if_missing('sale_clearances', 'dip_tank_name', "dip_tank_name VARCHAR(120)")
    add_column_if_missing('sale_clearances', 'buyer_name', "buyer_name VARCHAR(120)")
    add_column_if_missing('sale_clearances', 'buyer_national_id', "buyer_national_id VARCHAR(20)")
    add_column_if_missing('sale_clearances', 'buyer_address', "buyer_address VARCHAR(200)")
    add_column_if_missing('sale_clearances', 'buyer_destination', "buyer_destination VARCHAR(200)")
    add_column_if_missing('sale_clearances', 'transport_mode', "transport_mode ENUM('drover','vehicle') NULL")
    add_column_if_missing('sale_clearances', 'transport_reference', "transport_reference VARCHAR(200)")
    add_column_if_missing('sale_clearances', 'animal_description_note', "animal_description_note VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'clearance_register_no', "clearance_register_no VARCHAR(60)")
    add_column_if_missing('sale_clearances', 'vet_officer_id', "vet_officer_id INT NULL")
    add_column_if_missing('sale_clearances', 'vet_officer_signature_path', "vet_officer_signature_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'vet_officer_signed_at', "vet_officer_signed_at TIMESTAMP NULL")
    add_column_if_missing('sale_clearances', 'seller_signature_path', "seller_signature_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'seller_signed_at', "seller_signed_at TIMESTAMP NULL")
    add_column_if_missing('sale_clearances', 'buyer_signature_path', "buyer_signature_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'buyer_signed_at', "buyer_signed_at TIMESTAMP NULL")
    add_column_if_missing('sale_clearances', 'not_stolen_certified', "not_stolen_certified BOOLEAN NOT NULL DEFAULT FALSE")
    add_column_if_missing('sale_clearances', 'officer_signature_path', "officer_signature_path VARCHAR(300)")
    add_column_if_missing('sale_clearances', 'officer_signed_at', "officer_signed_at TIMESTAMP NULL")

    add_column_if_missing('users', 'account_status', "account_status ENUM('active','suspended') NOT NULL DEFAULT 'active'")
    add_column_if_missing('users', 'suspension_reason', "suspension_reason VARCHAR(300)")
    add_column_if_missing('users', 'avatar_url', "avatar_url VARCHAR(300)")
    add_column_if_missing('users', 'requested_by', "requested_by INT NULL")
    add_column_if_missing('users', 'next_of_kin_name', "next_of_kin_name VARCHAR(120)")
    add_column_if_missing('users', 'next_of_kin_phone', "next_of_kin_phone VARCHAR(20)")
    add_column_if_missing('users', 'next_of_kin_national_id', "next_of_kin_national_id VARCHAR(20)")
    add_column_if_missing('users', 'next_of_kin_relationship', "next_of_kin_relationship VARCHAR(60)")
    add_column_if_missing('users', 'next_of_kin_verification_status', "next_of_kin_verification_status ENUM('pending','verified') NOT NULL DEFAULT 'pending'")
    # Senior/chief-tier Vet or Police account (Provincial Veterinary
    # Officer, DVS head, regional ZRP command, etc.) — sees nationwide
    # instead of being scoped to one region, and is who verifies an
    # outbreak report before it broadcasts to farmers. Admin-assigned only.
    add_column_if_missing('users', 'officer_tier', "officer_tier ENUM('field','national') NOT NULL DEFAULT 'field'")

    add_column_if_missing('outbreaks', 'verified_status', "verified_status ENUM('pending','verified','rejected') NOT NULL DEFAULT 'pending'")
    add_column_if_missing('outbreaks', 'verified_by', "verified_by INT NULL")
    add_column_if_missing('outbreaks', 'verified_at', "verified_at TIMESTAMP NULL")

    add_column_if_missing('marketplace_listings', 'photo_url', "photo_url VARCHAR(300)")
    add_column_if_missing('marketplace_listings', 'sold_at', "sold_at TIMESTAMP NULL")

    add_column_if_missing('health_events', 'next_due_date', "next_due_date DATE")

    add_column_if_missing('conversation_messages', 'attachment_url', "attachment_url VARCHAR(300)")
    add_column_if_missing('conversation_messages', 'attachment_name', "attachment_name VARCHAR(150)")

    # Per-device shared secret for telemetry auth (see _store_iot_reading).
    # Nullable at the column level because existing production rows predate
    # it — backfilled with a fresh secret below so every already-paired
    # device gets one too, not just newly-paired ones. A device that gets
    # backfilled here will need its owner to re-pair it (or be told the new
    # secret some other way) since the old value was never exposed to anyone.
    add_column_if_missing('iot_devices', 'device_secret', "device_secret VARCHAR(64) NULL")
    c.execute("SELECT id FROM iot_devices WHERE device_secret IS NULL")
    for row in c.fetchall():
        c.execute("UPDATE iot_devices SET device_secret=%s WHERE id=%s", (secrets.token_hex(20), row['id']))

    # The 'Retailer' role was renamed to 'Buyer' — an ENUM value rename, not a
    # new column, so add_column_if_missing above doesn't cover it. Changing a
    # MySQL ENUM's allowed values directly would silently blank out any row
    # still holding the old value (rows outside the new list become '', not
    # an error), so this widens the ENUM to include both values first, moves
    # every existing row over, then narrows it back down once none are left —
    # safe to re-run: once 'Retailer' is gone from the column definition,
    # this whole block is skipped on every later startup.
    try:
        c.execute("""
            SELECT COLUMN_TYPE AS t FROM information_schema.columns
            WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = 'role'
        """)
        role_col = c.fetchone()
        if role_col and 'Retailer' in role_col['t']:
            c.execute("ALTER TABLE users MODIFY COLUMN role ENUM('Farmer','Veterinarian','Supplier','Retailer','Buyer','Police','Admin') NOT NULL")
            c.execute("UPDATE users SET role='Buyer' WHERE role='Retailer'")
            c.execute("ALTER TABLE users MODIFY COLUMN role ENUM('Farmer','Veterinarian','Supplier','Buyer','Police','Admin') NOT NULL")
    except Exception as e:
        print(f"[WARNING] could not migrate role 'Retailer' -> 'Buyer': {e}")

    # The Institution role (banks/insurers) was removed from the platform on
    # 2026-12-04. Existing databases keep the ENUM value, the institution_type
    # column and the certificate_lookups table untouched (no destructive
    # migration); the code no longer creates or uses any of them.

    c.execute("""
        CREATE TABLE IF NOT EXISTS market_rates (
          species          VARCHAR(20) PRIMARY KEY,
          price_per_kg_usd DECIMAL(6,2) NOT NULL,
          source           VARCHAR(300),
          updated_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
          updated_by       VARCHAR(40) NOT NULL DEFAULT 'seed'
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS market_rate_scan_log (
          id           INT AUTO_INCREMENT PRIMARY KEY,
          scanned_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          success      BOOLEAN NOT NULL,
          source_url   VARCHAR(300),
          details      TEXT,
          triggered_by VARCHAR(20) NOT NULL DEFAULT 'scheduler'
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS user_ratings (
          id           INT AUTO_INCREMENT PRIMARY KEY,
          rater_id     INT NOT NULL,
          ratee_id     INT NOT NULL,
          context_type ENUM('sale','order','vet_request','transfer') NOT NULL,
          context_id   INT NOT NULL,
          stars        TINYINT NOT NULL,
          comment      VARCHAR(500),
          reply        VARCHAR(500),
          replied_at   TIMESTAMP NULL,
          status       ENUM('visible','hidden') NOT NULL DEFAULT 'visible',
          hidden_reason VARCHAR(200),
          created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
          UNIQUE KEY uniq_rating_per_deal (rater_id, context_type, context_id),
          KEY idx_ratings_ratee (ratee_id, status),
          FOREIGN KEY (rater_id) REFERENCES users(id) ON DELETE CASCADE,
          FOREIGN KEY (ratee_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    c.execute("SELECT COUNT(*) AS n FROM market_rates")
    if c.fetchone()['n'] == 0:
        for species, price in DEFAULT_LIVESTOCK_PRICE_PER_KG_USD.items():
            c.execute(
                "INSERT INTO market_rates (species, price_per_kg_usd, source, updated_by) VALUES (%s,%s,%s,'seed')",
                (species, price, "Seed value — AMA Zimbabwe Weekly Commodity Market Bulletin 21/2025 (cattle: live auction; goat/sheep/pig: producer price converted from carcass to live weight)")
            )

    # GA5067 collars, paddocks and breach alerts (backend/collars.py).
    import collars as _collars
    _collars.ensure_schema(c)
    # Stock-theft reports: the police's only window onto collar locations (backend/theft.py).
    import theft as _theft
    _theft.ensure_schema(c)
    # DVS workspace: postings, dip sessions, forms 001/002/005/009 (backend/dvs.py).
    import dvs as _dvs
    _dvs.ensure_schema(c)
    import herd as _herd
    _herd.ensure_schema(c, add_column_if_missing)
    # ZRP workspace: postings, livestock complaints, paper checks, month-end lists (backend/zrp.py).
    import zrp as _zrp
    _zrp.ensure_schema(c, add_column_if_missing)
    # A vaccination recorded on a locked animal, waiting for a vet to certify it.
    add_column_if_missing('compliance_cases', 'vaccinated_event_id', "vaccinated_event_id INT NULL")
    add_column_if_missing('compliance_cases', 'conditional_until', "conditional_until DATE NULL")          # the vet's review date
    add_column_if_missing('compliance_cases', 'conditional_listing_id', "conditional_listing_id INT NULL")  # the one listing it covers
    # A vet would not certify this record, so it no longer counts as a dose.
    add_column_if_missing('health_events', 'refused_at', "refused_at TIMESTAMP NULL DEFAULT NULL")
    c.execute("""SELECT COLUMN_TYPE AS t FROM information_schema.columns
                  WHERE table_schema = DATABASE() AND table_name = 'compliance_actions' AND column_name = 'action'""")
    col = c.fetchone()
    if col and 'clearance_revoked' not in col['t']:
        try:
            c.execute("""ALTER TABLE compliance_actions MODIFY COLUMN action
                         ENUM('opened','reminded','escalated','notice_issued','deferred','defer_accepted','defer_rejected',
                              'locked','unlocked','conditional_clearance','resolved','waived',
                              'vaccinated','certified','not_certified','clearance_revoked') NOT NULL""")
        except Exception as e:
            print(f"[WARNING] could not extend compliance_actions.action: {e}")
    import listing_photos as _lp
    _lp.ensure_schema(c)

    db.commit()
    db.close()


try:
    ensure_schema()
except Exception as e:
    # Don't crash the whole API over a schema bootstrap failure — the app is
    # still useful for everything that doesn't touch these two new tables,
    # and this is loud in the logs either way.
    print(f"[WARNING] ensure_schema() failed: {e}")


# ── LIVESTOCK MARKET RATE SCANNER ────────────────────────────────────
# Refreshes market_rates from AMA Zimbabwe's real weekly market bulletin
# (ama.co.zw/bulletins/) instead of a number nobody ever looks at again.
# Runs automatically twice a month (see the scheduler thread below) and can
# also be triggered on demand from the Admin panel.
AMA_BULLETINS_URL = "https://ama.co.zw/bulletins/"


def get_market_rates():
    """Current per-kg live-weight rate for every species, read from the DB
    (falls back to the hardcoded defaults if the table is somehow empty or
    unreachable — should only happen before the first ensure_schema() run
    or during a DB outage)."""
    try:
        db = get_db(); c = db.cursor()
        c.execute("SELECT species, price_per_kg_usd FROM market_rates")
        rows = {r['species']: float(r['price_per_kg_usd']) for r in c.fetchall()}
        db.close()
        if rows:
            return rows
    except Exception as e:
        print(f"[WARNING] get_market_rates() DB read failed, using defaults: {e}")
    return dict(DEFAULT_LIVESTOCK_PRICE_PER_KG_USD)


def _pdf_text(pdf_bytes):
    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def _find_latest_bulletin_url():
    """Scrapes the bulletins listing page rather than guessing a URL — the
    PDF's upload-date path segment (e.g. /2025/07/) doesn't reliably match
    its actual date-of-issue, so there's no way to predict next week's URL
    without reading the listing page itself."""
    resp = requests.get(AMA_BULLETINS_URL, timeout=20, headers={'User-Agent': 'Mozilla/5.0'})
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, 'html.parser')
    links = [a['href'] for a in soup.find_all('a', href=True)
             if 'bulletin-number-' in a['href'].lower() and a['href'].lower().endswith('.pdf')]
    if not links:
        return None

    def bulletin_key(url):
        m = re.search(r'[Bb]ulletin-number-(\d+)-of-(\d+)', url)
        return (int(m.group(2)), int(m.group(1))) if m else (0, 0)

    links.sort(key=bulletin_key, reverse=True)
    return links[0]


def _section(text, start_marker, end_marker=None):
    """Slices out the text between one table's heading and the next one's —
    several grade labels (Commercial, Economy, Manufacturing...) are reused
    across unrelated tables in the same bulletin (a carcass-price table and
    the live-auction table both use 'Commercial'/'Economy'), so parsing
    without first scoping to one table's own section silently blends prices
    from different tables into the same average. Caught this for real while
    building this scanner — Table 7's carcass prices and Table 12's live
    auction prices were merging under the shared 'Commercial' label until
    this scoping was added."""
    i = text.lower().find(start_marker.lower())
    if i == -1:
        return ""
    j = text.lower().find(end_marker.lower(), i) if end_marker else -1
    return text[i: j if j != -1 else len(text)]


def _parse_table_rows(text, known_labels):
    """Scans extracted PDF text line by line for any line starting with one
    of known_labels, and pulls out the decimal numbers on that line. Tolerant
    of the exact table layout/column-count shifting between bulletin issues
    (a blank '-' cell just yields one fewer number) — only breaks if AMA
    renames the row labels themselves, which is rare and self-evident in the
    scan log when it happens. Always call this on one table's own section
    (see _section above), never the whole document."""
    rows = {}
    for line in text.split('\n'):
        line = line.strip()
        if not line:
            continue
        for label in known_labels:
            if line.lower().startswith(label.lower()):
                nums = re.findall(r'\d+\.\d+', line[len(label):])
                if nums:
                    rows.setdefault(label, []).extend(float(n) for n in nums)
                break
    return rows


def _avg(values, lo=0.1, hi=20.0):
    """Average of values that look like plausible USD/kg livestock prices —
    filters out obvious parsing noise (a stray year, a page number) rather
    than trusting every number a regex happens to find."""
    plausible = [v for v in values if lo <= v <= hi]
    return round(sum(plausible) / len(plausible), 2) if plausible else None


def scan_livestock_market_rates(triggered_by='scheduler'):
    """Fetches AMA's latest bulletin and refreshes market_rates from it.
    Cattle comes from the Mount Hampden live-cattle auction table (Table 12
    — already a live-weight price). Goat/Sheep/Pig only have a carcass/
    producer-price table in the bulletin, so those are converted to a
    live-weight estimate via DRESSING_PERCENTAGE — flagged in the stored
    `source` note so that extra estimation step is never hidden.

    Never applies a parsed price outside a plausible USD/kg band, or more
    than 3x the currently-stored rate — those get logged as skipped instead
    of silently overwriting a number that backs loan-collateral
    certificates. A parse failure of any kind leaves market_rates completely
    untouched and just logs the failure."""
    db = get_db()
    c = db.cursor()
    details = []
    source_url = None
    success = False
    try:
        bulletin_url = _find_latest_bulletin_url()
        if not bulletin_url:
            raise RuntimeError("no bulletin PDF link found on ama.co.zw/bulletins/")
        source_url = bulletin_url

        pdf_resp = requests.get(bulletin_url, timeout=30, headers={'User-Agent': 'Mozilla/5.0'})
        pdf_resp.raise_for_status()
        text = _pdf_text(pdf_resp.content)

        c.execute("SELECT species, price_per_kg_usd FROM market_rates")
        current = {r['species']: float(r['price_per_kg_usd']) for r in c.fetchall()}

        # Cattle — live auction table (Table 12), already a live-weight
        # price. Scoped to that table's own section: several of these grade
        # labels (Commercial, Economy, Manufacturing) are reused in Table
        # 7's unrelated carcass-price table, so parsing the whole document
        # would blend two different tables' prices under the same label.
        cattle_section = _section(text, "Table 12:", None)
        cattle_labels = ['Breeding cow', 'Cow & calf', 'Bulling heifer', 'Commercial',
                          'Economy', 'Feeder Steer', 'Manufacturing', 'Weaner Heifer', 'Weaner Steer']
        cattle_rows = _parse_table_rows(cattle_section, cattle_labels)
        cattle_rate = _avg([v for vals in cattle_rows.values() for v in vals])

        # Goat/Sheep — Table 8's carcass producer-price table, grade rows
        # shaped like "<Grade> goatMC goatSurrey lambMC lambSurrey muttonMC
        # muttonSurrey". Scoped to end before Table 9 so 'Super'/'Choice'
        # don't also pick up Table 9's "Super Pork" row.
        goat_sheep_section = _section(text, "Table 8:", "Table 9:")
        grade_rows = _parse_table_rows(goat_sheep_section, ['Super', 'Choice', 'Standard', 'Inferior'])
        goat_values, sheep_values = [], []
        for vals in grade_rows.values():
            if len(vals) >= 2:
                goat_values += vals[0:2]
            if len(vals) >= 6:
                sheep_values += vals[2:6]
        goat_carcass = _avg(goat_values)
        sheep_carcass = _avg(sheep_values)

        # Pig — Table 9's producer price, both published grades averaged
        # (same approach as the other species) then converted from carcass
        # to live weight, same as goat/sheep.
        pork_section = _section(text, "Table 9:", "Table 10:")
        pork_rows = _parse_table_rows(pork_section, ['Super Pork', 'Manufacturing'])
        pork_carcass = _avg([v for vals in pork_rows.values() for v in vals])

        candidates = {}
        if cattle_rate:
            candidates['Cattle'] = cattle_rate
        if goat_carcass:
            candidates['Goat'] = round(goat_carcass * DRESSING_PERCENTAGE['Goat'], 2)
        if sheep_carcass:
            candidates['Sheep'] = round(sheep_carcass * DRESSING_PERCENTAGE['Sheep'], 2)
        if pork_carcass:
            candidates['Pig'] = round(pork_carcass * DRESSING_PERCENTAGE['Pig'], 2)

        if not candidates:
            raise RuntimeError("parsed the bulletin but found no usable livestock prices in it")

        applied = []
        for species, new_rate in candidates.items():
            old_rate = current.get(species)
            if old_rate and not (old_rate / 3 <= new_rate <= old_rate * 3):
                details.append(f"{species}: parsed {new_rate}/kg but that's >3x the current {old_rate}/kg — skipped, needs a manual look")
                continue
            note = ("Live cattle auction average, AMA Weekly Bulletin" if species == 'Cattle'
                    else f"AMA producer price x {DRESSING_PERCENTAGE[species]} dressing % (carcass->live estimate)")
            c.execute("""
                INSERT INTO market_rates (species, price_per_kg_usd, source, updated_by)
                VALUES (%s,%s,%s,%s)
                ON DUPLICATE KEY UPDATE price_per_kg_usd=%s, source=%s, updated_by=%s
            """, (species, new_rate, f"{note} — {bulletin_url}", triggered_by,
                  new_rate, f"{note} — {bulletin_url}", triggered_by))
            applied.append(f"{species}: {old_rate} -> {new_rate}")

        success = bool(applied)
        details.insert(0, f"Applied: {', '.join(applied) if applied else 'none'}")
        db.commit()
    except Exception as e:
        details.append(f"Scan failed: {e}")
    finally:
        try:
            c.execute(
                "INSERT INTO market_rate_scan_log (success, source_url, details, triggered_by) VALUES (%s,%s,%s,%s)",
                (success, source_url, "; ".join(details)[:60000], triggered_by)
            )
            db.commit()
        finally:
            db.close()
    return {"success": success, "source_url": source_url, "details": details}


def _market_rate_scheduler():
    """Background loop inside the same process as the API (waitress runs
    this as a single process on the VPS, so this only ever starts once) —
    checks once a day whether >=14 days have passed since the last scan
    attempt, and if so, runs one. Restart-safe (reads the real last-scan
    timestamp from the DB rather than an in-memory counter) and gives a
    twice-a-month cadence without needing a separate Windows Scheduled Task."""
    while True:
        try:
            db = get_db(); c = db.cursor()
            c.execute("SELECT MAX(scanned_at) AS last FROM market_rate_scan_log")
            last = c.fetchone()['last']
            db.close()
            due = last is None or (datetime.datetime.utcnow() - last) >= datetime.timedelta(days=14)
            if due:
                scan_livestock_market_rates(triggered_by='scheduler')
        except Exception as e:
            print(f"[WARNING] market rate scheduler tick failed: {e}")
        time_mod.sleep(24 * 60 * 60)


threading.Thread(target=_market_rate_scheduler, daemon=True).start()


# ── AUTH HELPERS ─────────────────────────────────────────────────
def issue_token(user):
    payload = {
        'user_id': user['id'],
        'role': user['role'],
        'exp': datetime.datetime.utcnow() + datetime.timedelta(hours=TOKEN_TTL_HOURS),
    }
    return jwt.encode(payload, SECRET_KEY, algorithm='HS256')


def require_auth(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({"error": "Missing or malformed Authorization header"}), 401
        token = auth_header[len('Bearer '):]
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=['HS256'])
        except jwt.ExpiredSignatureError:
            return jsonify({"error": "Session expired — please log in again"}), 401
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid session token"}), 401

        db = get_db()
        c = db.cursor()
        c.execute("SELECT * FROM users WHERE id = %s", (payload['user_id'],))
        user = c.fetchone()
        g.current_user = user or {}
        no = officers.refuse(c) if user and user['account_status'] != 'suspended' else None
        db.close()
        if not user:
            return jsonify({"error": "User no longer exists"}), 401
        if user['role'] in RETIRED_ROLES:
            return jsonify({"error": "This account type is no longer supported on PFUMA/INOTHO."}), 403
        if user['account_status'] == 'suspended':
            return jsonify({"error": "This account has been suspended.", "reason": user.get('suspension_reason')}), 403
        if no:
            return jsonify({"error": no[0]}), no[1]
        return fn(*args, **kwargs)
    return wrapper


def require_role(*roles):
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            if g.current_user['role'] not in roles:
                return jsonify({"error": f"This action requires one of: {', '.join(roles)}"}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def require_admin(fn):
    """Like require_role('Admin'), but returns a generic 404 instead of a
    403 — the whole point of the hidden Admin role is that a non-admin (or
    someone probing the API) can't tell /admin/* exists at all, let alone
    that it's gated behind a role called Admin."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if g.current_user['role'] != 'Admin':
            return jsonify({"error": "Not found"}), 404
        return fn(*args, **kwargs)
    return wrapper


def require_verified(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if g.current_user['verification_status'] != 'verified':
            return jsonify({"error": "Your account is still pending verification. This action is unlocked once Police/DVS review is complete."}), 403
        return fn(*args, **kwargs)
    return wrapper


def officer_region(user):
    """A Veterinarian/Police officer's own allocated region, for scoping
    their read access to other farmers' private data (health records,
    medicine cabinet, live geofence) to the area they were actually
    assigned — not nationwide just because their role is Vet or Police.
    Police carry a distinct jurisdiction_province (their assigned area,
    which can differ from their personal address province); Vet only
    has the one province field. Investigative workflows that are
    legitimately cross-province by nature (stock-theft tracking,
    sale-clearance queues, outbreak broadcasts) are NOT scoped by this —
    only casual/browse access to another farmer's private records is."""
    return user.get('jurisdiction_province') or user.get('province')


def is_national_officer(user):
    """A senior/chief-tier Vet or Police account — sees nationwide like
    Admin does, instead of being scoped to officer_region(). Kept as its
    own check rather than folded into officer_region() returning None,
    because a missing/unset region must still DENY access, not grant it —
    conflating the two would silently promote any officer with no
    province on file to de-facto national access."""
    return user.get('role') in ('Veterinarian', 'Police') and user.get('officer_tier') == 'national'


def public_user_view(user, requester):
    """Redacts a user row to what `requester` is allowed to see about `user`."""
    is_self = requester and requester['id'] == user['id']
    is_police = requester and requester['role'] == 'Police' and officers.meets(requester, user) and not officers.oversees() and not officers.private_person()
    is_reviewing_vet = (
        requester and requester['role'] == 'Veterinarian'
        and requester['verification_status'] == 'verified'
        and user['role'] == 'Veterinarian'
        and not officers.private_person()
    )
    full_access = is_self or is_police or is_reviewing_vet

    base = {
        'id': user['id'], 'full_name': user['full_name'], 'role': user['role'],
        'org_name': user['org_name'], 'province': user['province'], 'district': user['district'],
        'avatar_url': user.get('avatar_url'),
    }
    if user['role'] in ('Veterinarian', 'Police'):
        base['officer_tier'] = user.get('officer_tier', 'field')
    # Business-facing roles publish contact info as part of their function on the
    # platform; Farmers and Police do not (contact happens via listings/messenger).
    if user['role'] in ('Veterinarian', 'Supplier', 'Buyer'):
        base['phone'] = user['phone']
        base['speciality'] = user.get('speciality')
        base['supply_categories'] = user.get('supply_categories')
        base['trading_areas'] = user.get('trading_areas')

    if full_access:
        base.update({
            'phone': user['phone'], 'email': user['email'], 'address': user['address'],
            'farm_size_ha': user.get('farm_size_ha'), 'species_farmed': user.get('species_farmed'),
            'license_number': user.get('license_number'), 'business_reg': user.get('business_reg'),
            'badge_number': user.get('badge_number'), 'station': user.get('station'),
            'jurisdiction_province': user.get('jurisdiction_province'),
            'verification_status': user.get('verification_status'),
            'verification_notes': user.get('verification_notes'),
            'created_at': str(user.get('created_at')),
            'next_of_kin_name': user.get('next_of_kin_name'),
            'next_of_kin_phone': user.get('next_of_kin_phone'),
            'next_of_kin_national_id': user.get('next_of_kin_national_id'),
            'next_of_kin_relationship': user.get('next_of_kin_relationship'),
            'next_of_kin_verification_status': user.get('next_of_kin_verification_status'),
        })
    return base


def save_upload(file_storage, user_id, doctype):
    """Saves an uploaded document under uploads/<user_id>/<doctype><ext> and
    returns the relative path stored in the DB."""
    if not file_storage or not file_storage.filename:
        return None
    ext = os.path.splitext(secure_filename(file_storage.filename))[1].lower()
    if ext not in ALLOWED_DOC_EXT:
        raise ValueError(f"Unsupported file type '{ext}' — use PDF, JPG, or PNG")
    user_dir = os.path.join(UPLOAD_DIR, str(user_id))
    os.makedirs(user_dir, exist_ok=True)
    filename = f"{doctype}{ext}"
    file_storage.save(os.path.join(user_dir, filename))
    return f"{user_id}/{filename}"


def save_photo(file_storage, category, entity_id, allowed_ext=None, suffix=None):
    """Saves an uploaded animal/listing/attachment/avatar photo under
    uploads/<category>/<entity_id><ext> (or <entity_id>_<suffix><ext> when a
    suffix is given, so one animal can carry more than one photo without
    each new upload overwriting the last) and returns the relative path
    stored in the DB (served publicly, unlike save_upload's private
    id/credential documents). allowed_ext defaults to images only; pass a
    wider set (e.g. ALLOWED_ATTACHMENT_EXT) for callers that accept
    documents too."""
    if not file_storage or not file_storage.filename:
        return None
    allowed_ext = allowed_ext or ALLOWED_IMG_EXT
    ext = os.path.splitext(secure_filename(file_storage.filename))[1].lower()
    if ext not in allowed_ext:
        raise ValueError(f"Unsupported file type '{ext}' — use {', '.join(sorted(e.lstrip('.').upper() for e in allowed_ext))}")
    category_dir = os.path.join(UPLOAD_DIR, category)
    os.makedirs(category_dir, exist_ok=True)
    filename = f"{entity_id}_{suffix}{ext}" if suffix else f"{entity_id}{ext}"
    file_storage.save(os.path.join(category_dir, filename))
    return f"{category}/{filename}"


def animal_photos(c, animal_id):
    """Every extra photo for one animal, in display order."""
    c.execute("SELECT id, image_url FROM animal_photos WHERE animal_id=%s ORDER BY sort_order, id", (animal_id,))
    return c.fetchall()


def animal_photo_urls(c, animal, animal_id=None):
    """The full gallery for one animal: animal_photos rows, falling back to
    the cover image_url alone when no extra photos have been added yet —
    never an empty gallery for an animal that does have a cover photo."""
    urls = [p['image_url'] for p in animal_photos(c, animal_id or animal['id'])]
    if not urls and animal.get('image_url'):
        urls = [animal['image_url']]
    return urls


def create_notification(c, user_id, ntype, title, message, related_user_id=None, listing_id=None, animal_id=None):
    """Writes one real notification row. Call with the same cursor/connection
    as the triggering write so it commits in the same transaction — a
    notification that outlives the event it describes (or vanishes with it
    on rollback) would be worse than not having one."""
    c.execute("""
        INSERT INTO notifications (user_id, type, title, message, related_user_id, listing_id, animal_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
    """, (user_id, ntype, title, message, related_user_id, listing_id, animal_id))


# ── HEALTH CHECK ──────────────────────────────────────────────
@app.route('/')
def home():
    return jsonify({"message": "PFUMA/INOTHO API is running ✅", "version": "3.0"})


# ── AUTHENTICATION ───────────────────────────────────────────────
@app.route('/auth/register', methods=['POST'])
@limiter.limit("10 per hour")
def register():
    d = request.form
    role = d.get('role', 'Farmer')
    if role not in ALLOWED_SELF_SIGNUP_ROLES:
        return jsonify({"error": "Police accounts are provisioned by an existing verified officer, not self-service. Contact ZRP/DVS liaison."}), 403

    full_name = d.get('full_name', '').strip()
    phone_raw = d.get('phone', '').strip()
    national_id_raw = d.get('national_id_number', '').strip()
    password = d.get('password', '')
    if not full_name or not phone_raw or len(password) < 8:
        return jsonify({"error": "full_name, phone, and a password of at least 8 characters are required"}), 400

    phone = normalize_zw_phone(phone_raw)
    if not phone:
        return jsonify({"error": "Enter a valid Zimbabwean mobile number (Econet 077/078, NetOne 071, or Telecel 073), e.g. 077 123 4567 or +263 77 123 4567."}), 400

    national_id = None
    if national_id_raw:
        national_id = normalize_zw_national_id(national_id_raw)
        if not national_id:
            return jsonify({"error": "National ID number doesn't match the Zimbabwe format, e.g. 63-1234567A00 (district-serial-checkletter-citizenship code)."}), 400
    elif role not in ADMIN_PROVISIONED_ROLES:
        return jsonify({"error": "National ID number is required for signup verification."}), 400

    db = get_db()
    c = db.cursor()
    # One phone number can hold a separate account per role — a real person
    # is often a Farmer *and* a Supplier, say — each with its own password,
    # since a phone number identifies a person, not a single account. What's
    # not allowed is two accounts with the *same* phone and the *same* role,
    # which would just be an ambiguous duplicate at login time.
    c.execute("SELECT id FROM users WHERE phone = %s AND role = %s", (phone, role))
    if c.fetchone():
        db.close()
        return jsonify({"error": f"You already have a {role} account with this phone number. Log in, or sign up with a different role."}), 409

    password_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    c.execute("""
        INSERT INTO users (full_name, phone, national_id_number, email, role, org_name, province, district, address,
            farm_size_ha, species_farmed, license_number, speciality, business_reg, supply_categories,
            trading_areas, password_hash, verification_status,
            next_of_kin_name, next_of_kin_phone, next_of_kin_national_id, next_of_kin_relationship)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s,%s,%s)
    """, (
        full_name, phone, national_id, d.get('email', ''), role,
        d.get('org_name', ''), d.get('province', ''), d.get('district', ''), d.get('address', ''),
        d.get('farm_size_ha') or None, d.get('species_farmed', ''),
        d.get('license_number', ''), d.get('speciality', ''),
        d.get('business_reg', ''), d.get('supply_categories', ''), d.get('trading_areas', ''),
        password_hash,
        d.get('next_of_kin_name', ''), d.get('next_of_kin_phone', ''),
        d.get('next_of_kin_national_id', ''), d.get('next_of_kin_relationship', ''),
    ))
    user_id = c.lastrowid

    try:
        id_path = save_upload(request.files.get('id_document'), user_id, 'id')
        cred_path = save_upload(request.files.get('credential_document'), user_id, 'credential')
        if id_path or cred_path:
            c.execute("UPDATE users SET id_document_path=%s, credential_document_path=%s WHERE id=%s",
                      (id_path, cred_path, user_id))
    except ValueError as e:
        db.rollback(); db.close()
        return jsonify({"error": str(e)}), 400

    db.commit()
    c.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    user = c.fetchone()
    db.close()
    return jsonify({
        "token": issue_token(user),
        "user": public_user_view(user, user),
        "message": "Account created — pending verification review before you get full access."
    }), 201


@app.route('/auth/login', methods=['POST'])
@limiter.limit("15 per 5 minutes")
def login():
    d = request.json or {}
    phone = normalize_zw_phone(d.get('phone', '')) or d.get('phone', '').strip()
    password = d.get('password', '')
    db = get_db()
    c = db.cursor()
    # A phone number can hold one account per role (see register()), so more
    # than one row can share this phone — the password is what picks which
    # role account to log into, not the phone alone.
    c.execute("SELECT * FROM users WHERE phone = %s", (phone,))
    candidates = c.fetchall()
    db.close()
    user = next(
        (u for u in candidates if u['role'] not in RETIRED_ROLES
         and u['password_hash'] and bcrypt.checkpw(password.encode(), u['password_hash'].encode())),
        None
    )
    if not user:
        return jsonify({"error": "Invalid phone number or password"}), 401
    if user['account_status'] == 'suspended':
        return jsonify({"error": "This account has been suspended.", "reason": user.get('suspension_reason')}), 403
    return jsonify({"token": issue_token(user), "user": public_user_view(user, user)})


@app.route('/auth/me', methods=['GET'])
@require_auth
def me():
    return jsonify(public_user_view(g.current_user, g.current_user))


# ── SIGNUP VERIFICATION QUEUE ─────────────────────────────────────
@app.route('/verifications', methods=['GET'])
@require_auth
def get_verifications():
    requester = g.current_user
    status = request.args.get('status', 'pending')
    db = get_db()
    c = db.cursor()
    if requester['role'] == 'Police' and requester['verification_status'] == 'verified':
        # Police-role applicants are excluded — only Admin can resolve those
        # (see resolve_verification), so listing them here would show a
        # pending officer with no action this viewer is allowed to take.
        # Full row (minus password) — an officer needs to see everything
        # Admin sees before deciding, not just name/org/province.
        (w, wa), (a, aa) = officers.world(requester), officers.area(c)
        c.execute(f"SELECT u.* FROM users u WHERE u.verification_status=%s AND u.role NOT IN ('Veterinarian','Admin','Police','Institution') AND {w} AND {a} ORDER BY u.created_at ASC", (status, *wa, *aa))
    elif requester['role'] == 'Veterinarian' and requester['verification_status'] == 'verified':
        w, wa = officers.world(requester)
        c.execute(f"SELECT u.* FROM users u WHERE u.verification_status=%s AND u.role='Veterinarian' AND u.id != %s AND {w} ORDER BY u.created_at ASC",
                  (status, requester['id'], *wa))
    else:
        db.close()
        return jsonify({"error": "Only Police (or a verified Veterinarian reviewing peers) can view this queue"}), 403
    rows = c.fetchall()
    for r in rows:
        r.pop('password_hash', None)
    if officers.oversees():      # counts and places only
        rows = [{**{k: r[k] for k in ('id', 'role', 'province', 'district', 'created_at', 'verification_status')}, 'full_name': 'Name hidden', 'read_only': True} for r in rows]
    db.close()
    return jsonify(rows)


@app.route('/admin/users/<int:user_id>/id-check', methods=['GET'])
@require_auth
def check_duplicate_national_id(user_id):
    """Whether this applicant's national ID already belongs to another
    account — a real person's ID reused across accounts (or someone else's ID
    used to fake a new one) is exactly the kind of thing a reviewer should
    see before verifying, not discover afterward."""
    if g.current_user['role'] not in ('Admin', 'Police'):
        return jsonify({"error": "Not authorized"}), 403
    db = get_db()
    c = db.cursor()
    c.execute("SELECT national_id_number FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404
    nid = target['national_id_number']
    if not nid:
        db.close(); return jsonify({"matches": []})
    w, wa = officers.world(g.current_user)
    c.execute(f"""
        SELECT u.id, u.full_name, u.role, u.phone, u.verification_status, u.created_at
        FROM users u WHERE u.national_id_number=%s AND u.id!=%s AND {w}
    """, (nid, user_id, *wa))
    matches = c.fetchall()
    db.close()
    return jsonify({"matches": matches})


@app.route('/verifications/<int:user_id>', methods=['PATCH'])
@require_auth
def resolve_verification(user_id):
    requester = g.current_user
    d = request.json or {}
    verification_status = d.get('verification_status')
    if verification_status not in ('verified', 'rejected'):
        return jsonify({"error": "verification_status must be 'verified' or 'rejected'"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT role FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404

    # A Police applicant can only be resolved by Admin — a fellow officer
    # approving their own peer is exactly the unilateral-fraud path this is
    # meant to close, so it's carved out of the general Police branch below
    # even though Police otherwise reviews every other role's signups.
    authorized = (
        requester['role'] == 'Admin' or
        (requester['role'] == 'Police' and requester['verification_status'] == 'verified'
         and target['role'] not in ('Veterinarian', 'Police')) or
        (requester['role'] == 'Veterinarian' and requester['verification_status'] == 'verified' and target['role'] == 'Veterinarian')
    )
    if not authorized:
        db.close(); return jsonify({"error": "You are not authorized to review this applicant"}), 403
    if requester['role'] == 'Police' and not officers.in_area(c, user_id):
        db.close(); return jsonify({"error": "This applicant is outside your area"}), 403

    c.execute("UPDATE users SET verification_status=%s, verified_by=%s, verification_notes=%s WHERE id=%s",
              (verification_status, requester['id'], d.get('verification_notes'), user_id))
    db.commit()
    db.close()
    return jsonify({"verification_status": verification_status, "message": f"Applicant {verification_status} ✅"})


@app.route('/documents/<int:user_id>/<doctype>', methods=['GET'])
@require_auth
def get_document(user_id, doctype):
    if doctype not in ('id', 'credential'):
        return jsonify({"error": "doctype must be 'id' or 'credential'"}), 400
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    c.execute("SELECT role, id_document_path, credential_document_path FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    db.close()
    if not target:
        return jsonify({"error": "User not found"}), 404

    allowed = (
        requester['id'] == user_id or
        requester['role'] in ('Police', 'Admin') or
        (requester['role'] == 'Veterinarian' and requester['verification_status'] == 'verified' and target['role'] == 'Veterinarian')
    )
    if not allowed:
        return jsonify({"error": "Not authorized to view this document"}), 403

    path = target['id_document_path'] if doctype == 'id' else target['credential_document_path']
    if not path:
        return jsonify({"error": "No document on file"}), 404
    # path is stored as "<user_id>/<filename>" — serve relative to UPLOAD_DIR only.
    directory, filename = os.path.split(path)
    return send_from_directory(os.path.join(UPLOAD_DIR, directory), filename)


# Animal/listing photos — publicly viewable, same as a stock product photo
# would be on any marketplace. 'clearances' (officer's inspection photo) and
# 'signatures' (seller/buyer/vet/officer signatures) are NOT public — those
# are evidentiary documents tied to a specific sale/permit, so this checks
# for a valid session and restricts them to the roles that actually review
# clearances in the app today (Police, Admin).
PUBLIC_PHOTO_CATEGORIES = ('animals', 'listings', 'avatars')
PRIVATE_PHOTO_CATEGORIES = ('clearances', 'signatures')


@app.route('/uploads/<category>/<path:filename>', methods=['GET'])
def get_photo(category, filename):
    if category in PRIVATE_PHOTO_CATEGORIES:
        auth_header = request.headers.get('Authorization', '')
        if not auth_header.startswith('Bearer '):
            return jsonify({"error": "Missing or malformed Authorization header"}), 401
        try:
            payload = jwt.decode(auth_header[len('Bearer '):], SECRET_KEY, algorithms=['HS256'])
        except jwt.InvalidTokenError:
            return jsonify({"error": "Invalid or expired session token"}), 401
        db = get_db()
        c = db.cursor()
        c.execute("SELECT * FROM users WHERE id=%s", (payload['user_id'],))
        user = c.fetchone()
        mine = bool(user) and officers.may_open_upload(c, user, category, filename)
        db.close()
        if not user or user['account_status'] == 'suspended':
            return jsonify({"error": "Not authorized"}), 401
        if user['role'] not in ('Police', 'Admin') or not mine:
            return jsonify({"error": "Not authorized to view this document"}), 403
    elif category not in PUBLIC_PHOTO_CATEGORIES:
        return jsonify({"error": "Not found"}), 404
    return send_from_directory(os.path.join(UPLOAD_DIR, category), filename)


# Message attachments are private conversation content (not a public
# marketplace photo) and their filenames are just <message_id><ext> —
# trivially guessable sequential ids — so unlike get_photo above, this
# requires auth and checks the requester actually took part in the
# conversation that message belongs to.
@app.route('/attachments/<int:msg_id>', methods=['GET'])
@require_auth
def get_attachment(msg_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT conversation_id, attachment_url FROM conversation_messages WHERE id=%s", (msg_id,))
    msg = c.fetchone()
    if not msg or not msg['attachment_url']:
        db.close(); return jsonify({"error": "Not found"}), 404
    conv = _conversation_participant_or_404(c, msg['conversation_id'], g.current_user['id'])
    db.close()
    if not conv:
        return jsonify({"error": "Not found"}), 404
    # Saved as "<msg_id><ext>" by save_photo(); attachment_url is the stable
    # /attachments/<id> route, not the filename, so the real extension is
    # looked up on disk rather than assumed.
    matches = glob.glob(os.path.join(UPLOAD_DIR, 'attachments', f'{msg_id}.*'))
    if not matches:
        return jsonify({"error": "Not found"}), 404
    directory, filename = os.path.split(matches[0])
    return send_from_directory(directory, filename)


# ── USERS ─────────────────────────────────────────────────────
@app.route('/users', methods=['GET'])
@require_auth
def get_users():
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    role = request.args.get('role')
    province = request.args.get('province')
    q = request.args.get('q', '')
    sql = "SELECT * FROM users WHERE 1=1"
    params = []
    if role:
        sql += " AND role = %s"; params.append(role)
    if province:
        sql += " AND province = %s"; params.append(province)
    if q:
        # Matches name, business/farm name, province, or phone — phone match
        # uses the same digit-normalization as signup so "077 123 4567",
        # "+263771234567" etc. all find the same account.
        q_digits = re.sub(r'\D', '', q)
        sql += " AND (full_name LIKE %s OR org_name LIKE %s OR province LIKE %s"
        params += [f'%{q}%', f'%{q}%', f'%{q}%']
        if q_digits:
            sql += " OR phone LIKE %s"
            params.append(f'%{q_digits}%')
        sql += ")"
    # Police officers aren't listed in the general directory — they're reached
    # only through the clearance/verification workflow, not public search.
    if requester['role'] != 'Police':
        sql += " AND role != 'Police'"
    w, wa = officers.world(requester, 'users')      # demo officers and vets only see demo accounts
    sql += f" AND {w}"; params += wa
    # Retired roles (Institution) are never listed.
    sql += f" AND role NOT IN {RETIRED_ROLES_SQL}"
    # Admin is never listed here for anyone, including other admins — the
    # hidden oversight role has its own dedicated /admin/* endpoints.
    sql += " AND role != 'Admin'"
    c.execute(sql, params)
    users = c.fetchall()
    db.close()
    return jsonify([public_user_view(u, requester) for u in users])


@app.route('/users', methods=['POST'])
@require_auth
@require_role('Police')
@require_verified
def create_user():
    """An existing officer nominates a new Police account (Police signups
    are not self-service). This does NOT verify the account — a single
    officer being able to unilaterally mint other verified officer accounts
    is exactly the fraud risk this closes. The account sits pending, with
    requested_by recording who nominated them, until PFUMA/INOTHO Admin reviews
    and approves it via PATCH /verifications/<id> (see resolve_verification,
    which only allows Admin to resolve a Police applicant, not another
    officer)."""
    if officers.is_demo(g.current_user):
        return jsonify({"error": "A demo account can't nominate a real officer"}), 403
    d = request.json or {}
    full_name = (d.get('full_name') or '').strip()
    if not full_name:
        return jsonify({"error": "full_name is required"}), 400

    phone = normalize_zw_phone(d.get('phone', ''))
    if not phone:
        return jsonify({"error": "Enter a valid Zimbabwean mobile number (Econet 077/078, NetOne 071, or Telecel 073), e.g. 077 123 4567."}), 400

    national_id = normalize_zw_national_id(d.get('national_id_number', ''))
    if not national_id:
        return jsonify({"error": "National ID number doesn't match the Zimbabwe format, e.g. 63-1234567A00."}), 400

    if not (d.get('badge_number') or '').strip():
        return jsonify({"error": "badge_number is required for a Police account"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM users WHERE phone = %s", (phone,))
    if c.fetchone():
        db.close()
        return jsonify({"error": "An account with this phone number already exists"}), 409

    password_hash = bcrypt.hashpw((d.get('password') or os.urandom(8).hex()).encode(), bcrypt.gensalt()).decode()
    c.execute("""
        INSERT INTO users (full_name, phone, national_id_number, email, role, org_name, province, district, address,
            badge_number, station, jurisdiction_province, password_hash, verification_status, requested_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s)
    """, (
        full_name, phone, national_id, d.get('email', ''), d.get('role', 'Police'),
        d.get('org_name', ''), d.get('province', ''), d.get('district', ''), d.get('address', ''),
        d.get('badge_number', ''), d.get('station', ''), d.get('jurisdiction_province', ''),
        password_hash, g.current_user['id'],
    ))
    db.commit()
    user_id = c.lastrowid
    db.close()
    return jsonify({"id": user_id, "message": "Officer nomination submitted — pending PFUMA/INOTHO Admin approval before this account can log in."})


@app.route('/users/<int:user_id>', methods=['GET'])
@require_auth
def get_user(user_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    user = c.fetchone()
    db.close()
    if not user:
        return jsonify({"error": "User not found"}), 404
    if user['role'] == 'Police' and g.current_user['role'] != 'Police' and g.current_user['id'] != user_id:
        return jsonify({"error": "User not found"}), 404
    return jsonify(public_user_view(user, g.current_user))


@app.route('/users/me/avatar', methods=['POST'])
@require_auth
def upload_avatar():
    photo = request.files.get('photo')
    if not photo or not photo.filename:
        return jsonify({"error": "No photo uploaded"}), 400
    try:
        rel_path = save_photo(photo, 'avatars', g.current_user['id'])
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    db = get_db()
    c = db.cursor()
    c.execute("UPDATE users SET avatar_url=%s WHERE id=%s", (f"/uploads/{rel_path}", g.current_user['id']))
    db.commit()
    db.close()
    return jsonify({"avatar_url": f"/uploads/{rel_path}", "message": "Profile picture updated ✅"})


@app.route('/users/me', methods=['PATCH'])
@require_auth
def update_own_profile():
    """A user's registered name is exactly what Police/DVS checked against
    their ID document to grant verification — changing it invalidates that
    check, so it forces the account back to 'pending' and re-locks anything
    gated by @require_verified (listing on the marketplace, etc.) until an
    officer reviews it again under the new name. org_name (farm/business/
    branch name) carries no such identity weight — a typo fix there doesn't
    need re-verification, so it's updated independently of that logic."""
    d = request.json or {}
    new_name = (d.get('full_name') or '').strip()
    if not new_name:
        return jsonify({"error": "full_name is required"}), 400
    new_org_name = d.get('org_name')
    if new_org_name is not None:
        new_org_name = new_org_name.strip()

    db = get_db()
    c = db.cursor()
    c.execute("SELECT full_name, verification_status FROM users WHERE id=%s", (g.current_user['id'],))
    current = c.fetchone()
    name_changed = new_name != current['full_name']
    if name_changed and current['verification_status'] == 'verified':
        c.execute("UPDATE users SET full_name=%s, verification_status='pending' WHERE id=%s", (new_name, g.current_user['id']))
    else:
        c.execute("UPDATE users SET full_name=%s WHERE id=%s", (new_name, g.current_user['id']))
    if new_org_name:
        c.execute("UPDATE users SET org_name=%s WHERE id=%s", (new_org_name, g.current_user['id']))
    db.commit()
    c.execute("SELECT * FROM users WHERE id=%s", (g.current_user['id'],))
    user = c.fetchone()
    db.close()
    return jsonify({
        "user": public_user_view(user, user),
        "message": "Name updated — your account needs to be re-verified before this change is trusted." if name_changed and current['verification_status'] == 'verified' else "Name updated ✅"
    })


@app.route('/users/me/next-of-kin', methods=['PATCH'])
@require_auth
def update_next_of_kin():
    """A next-of-kin change always resets its own verification flag — an
    officer needs to re-check the new person before they can act on a
    handover — but never touches the account's own verification_status,
    which is a separate concept (see update_own_profile above)."""
    d = request.json or {}
    name = (d.get('next_of_kin_name') or '').strip()
    phone = (d.get('next_of_kin_phone') or '').strip()
    if not name or not phone:
        return jsonify({"error": "next_of_kin_name and next_of_kin_phone are required"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("""
        UPDATE users SET next_of_kin_name=%s, next_of_kin_phone=%s,
            next_of_kin_national_id=%s, next_of_kin_relationship=%s,
            next_of_kin_verification_status='pending'
        WHERE id=%s
    """, (
        name, phone, (d.get('next_of_kin_national_id') or '').strip(),
        (d.get('next_of_kin_relationship') or '').strip(), g.current_user['id'],
    ))
    db.commit()
    c.execute("SELECT * FROM users WHERE id=%s", (g.current_user['id'],))
    user = c.fetchone()
    db.close()
    return jsonify({
        "user": public_user_view(user, user),
        "message": "Next of kin updated — pending verification by Police/Admin before an account handover can use it."
    })


@app.route('/admin/users/<int:user_id>/next-of-kin-verify', methods=['PATCH'])
@require_auth
@require_role('Admin', 'Police')
def verify_next_of_kin(user_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT next_of_kin_name FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404
    if not target['next_of_kin_name']:
        db.close(); return jsonify({"error": "This account has no next-of-kin details on file yet"}), 400
    c.execute("UPDATE users SET next_of_kin_verification_status='verified' WHERE id=%s", (user_id,))
    db.commit()
    db.close()
    return jsonify({"message": "Next of kin verified ✅"})


# ── MESSENGER (real conversations, any verified user to any other) ──────
def _conversation_participant_or_404(c, conversation_id, requester_id):
    c.execute("SELECT * FROM conversations WHERE id=%s", (conversation_id,))
    conv = c.fetchone()
    if not conv or requester_id not in (conv['user_a_id'], conv['user_b_id']):
        return None
    return conv


@app.route('/conversations', methods=['GET'])
@require_auth
def get_conversations():
    me = g.current_user['id']
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT * FROM conversations WHERE user_a_id=%s OR user_b_id=%s
        ORDER BY last_message_at DESC
    """, (me, me))
    convs = c.fetchall()
    result = []
    for conv in convs:
        other_id = conv['user_b_id'] if conv['user_a_id'] == me else conv['user_a_id']
        c.execute("SELECT * FROM users WHERE id=%s", (other_id,))
        other = c.fetchone()
        if not other:
            continue
        c.execute("""
            SELECT message, sender_id, sent_at FROM conversation_messages
            WHERE conversation_id=%s ORDER BY sent_at DESC LIMIT 1
        """, (conv['id'],))
        last = c.fetchone()
        c.execute("""
            SELECT COUNT(*) as n FROM conversation_messages
            WHERE conversation_id=%s AND sender_id!=%s AND read_at IS NULL
        """, (conv['id'], me))
        unread = c.fetchone()['n']
        result.append({
            **conv,
            "other_user": public_user_view(other, g.current_user),
            "last_message": last['message'] if last else None,
            "last_message_is_own": bool(last and last['sender_id'] == me),
            "unread_count": unread,
        })
    db.close()
    return jsonify(result)


@app.route('/conversations/<int:conversation_id>/contact', methods=['GET'])
@require_auth
def get_conversation_contact(conversation_id):
    """The other participant's contact details — phone included, even for a
    Farmer talking to a Farmer, which public_user_view() otherwise redacts.
    Scoped narrowly: only visible to someone who is actually a participant
    in THIS conversation with them, i.e. they're already directly connected
    and arranging something (a sale, a consult) that needs a phone number —
    not a general directory lookup."""
    me = g.current_user['id']
    db = get_db()
    c = db.cursor()
    conv = _conversation_participant_or_404(c, conversation_id, me)
    if not conv:
        db.close(); return jsonify({"error": "Conversation not found"}), 404
    other_id = conv['user_b_id'] if conv['user_a_id'] == me else conv['user_a_id']
    c.execute("SELECT * FROM users WHERE id=%s", (other_id,))
    other = c.fetchone()
    db.close()
    if not other:
        return jsonify({"error": "User not found"}), 404
    view = public_user_view(other, g.current_user)
    view['phone'] = other['phone']
    view['email'] = other['email']
    view['address'] = other['address']
    return jsonify(view)


@app.route('/conversations', methods=['POST'])
@require_auth
def create_conversation():
    """Starts (or, for a plain General chat, reuses) a conversation with
    another verified user. Any verified user can message any other verified
    user directly — PFUMA/INOTHO's roles work together, this isn't role-gated."""
    d = request.json or {}
    me = g.current_user['id']
    other_id = d.get('other_user_id')
    if not other_id or int(other_id) == me:
        return jsonify({"error": "other_user_id is required and must not be yourself"}), 400

    subject = (d.get('subject') or '').strip() or None
    category = d.get('category') or 'General'
    animal_id = d.get('animal_id') or None

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, verification_status FROM users WHERE id=%s", (other_id,))
    other = c.fetchone()
    if not other:
        db.close(); return jsonify({"error": "User not found"}), 404
    if other['verification_status'] != 'verified':
        db.close(); return jsonify({"error": "That account isn't verified yet — you can message them once they're verified."}), 403

    if category == 'General':
        c.execute("""
            SELECT * FROM conversations
            WHERE category='General' AND ((user_a_id=%s AND user_b_id=%s) OR (user_a_id=%s AND user_b_id=%s))
            LIMIT 1
        """, (me, other_id, other_id, me))
        existing = c.fetchone()
        if existing:
            db.close()
            return jsonify({"id": existing['id'], "reused": True})

    c.execute("""
        INSERT INTO conversations (user_a_id, user_b_id, subject, category, animal_id)
        VALUES (%s,%s,%s,%s,%s)
    """, (me, other_id, subject, category, animal_id))
    conv_id = c.lastrowid
    db.commit()
    db.close()
    return jsonify({"id": conv_id, "reused": False}), 201


@app.route('/conversations/<int:conversation_id>/messages', methods=['GET'])
@require_auth
def get_conversation_messages(conversation_id):
    me = g.current_user['id']
    db = get_db()
    c = db.cursor()
    conv = _conversation_participant_or_404(c, conversation_id, me)
    if not conv:
        db.close(); return jsonify({"error": "Conversation not found"}), 404

    c.execute("""
        SELECT * FROM conversation_messages WHERE conversation_id=%s ORDER BY sent_at ASC
    """, (conversation_id,))
    msgs = c.fetchall()
    c.execute("""
        UPDATE conversation_messages SET read_at=NOW()
        WHERE conversation_id=%s AND sender_id!=%s AND read_at IS NULL
    """, (conversation_id, me))
    db.commit()
    db.close()
    return jsonify(msgs)


@app.route('/conversations/<int:conversation_id>/messages', methods=['POST'])
@require_auth
def send_conversation_message(conversation_id):
    me = g.current_user['id']
    # multipart (attachment) and plain JSON bodies are both accepted — a
    # message can be text-only, attachment-only (like WhatsApp), or both.
    d = request.form if request.form else (request.json or {})
    attachment = request.files.get('attachment')
    text = (d.get('message') or '').strip()[:2000]
    if not text and not (attachment and attachment.filename):
        return jsonify({"error": "message or an attachment is required"}), 400

    db = get_db()
    c = db.cursor()
    conv = _conversation_participant_or_404(c, conversation_id, me)
    if not conv:
        db.close(); return jsonify({"error": "Conversation not found"}), 404

    c.execute("""
        INSERT INTO conversation_messages (conversation_id, sender_id, message) VALUES (%s,%s,%s)
    """, (conversation_id, me, text))
    msg_id = c.lastrowid

    if attachment and attachment.filename:
        try:
            save_photo(attachment, 'attachments', msg_id, allowed_ext=ALLOWED_ATTACHMENT_EXT)
            c.execute("UPDATE conversation_messages SET attachment_url=%s, attachment_name=%s WHERE id=%s",
                      (f"/attachments/{msg_id}", secure_filename(attachment.filename), msg_id))
        except ValueError as e:
            db.commit(); db.close()
            return jsonify({"error": str(e)}), 400

    c.execute("UPDATE conversations SET last_message_at=NOW() WHERE id=%s", (conversation_id,))
    db.commit()
    c.execute("SELECT * FROM conversation_messages WHERE id=%s", (msg_id,))
    msg = c.fetchone()
    db.close()
    return jsonify(msg), 201


# ── ANIMALS ───────────────────────────────────────────────────
@app.route('/animals', methods=['GET'])
@require_auth
def get_animals():
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    for_sale = request.args.get('for_sale')
    sql = """
        SELECT a.*, u.full_name as owner_name, u.phone as owner_phone, u.province as owner_province
        FROM animals a JOIN users u ON a.owner_id = u.id WHERE 1=1
    """
    params = []
    # Oversight roles (Vet, Police) can browse across farms, but only
    # within their own allocated region — not nationwide, unless they're
    # national-tier (a chief/senior officer). Cross-province access for an
    # actual investigation goes through /clearances and the theft-report
    # workflow, which are legitimately cross-province and scoped
    # separately. Everyone else only ever sees their own herd.
    if requester['role'] in ('Veterinarian', 'Police'):
        if not is_national_officer(requester):
            region = officer_region(requester)
            if region:
                sql += " AND u.province = %s"; params.append(region)
        w, wa = officers.world(requester)
        sql += f" AND {w}"; params += wa
    else:
        sql += " AND a.owner_id = %s"; params.append(requester['id'])
    if for_sale is not None:
        sql += " AND a.for_sale = %s"; params.append(1 if for_sale == 'true' else 0)
    sql += " ORDER BY a.created_at DESC, a.id"   # an imported herd shares one created_at
    c.execute(sql, params)
    animals = officers.hide_names(c.fetchall(), 'owner_name', 'owner_phone')
    # One query per table for the whole herd, not several per animal.
    ids = [a['id'] for a in animals]
    weights, photos, market, eids = {}, {}, {}, {}
    if ids:
        c.execute("SELECT animal_id, active_code FROM animal_eids WHERE animal_id IN %s AND active_code IS NOT NULL", (ids,))
        eids = {r['animal_id']: r['active_code'] for r in c.fetchall()}
        c.execute("SELECT animal_id, month_label, weight_kg FROM weight_history WHERE animal_id IN %s ORDER BY id", (ids,))
        for w in c.fetchall():
            weights.setdefault(w.pop('animal_id'), []).append(w)
        c.execute("SELECT animal_id, image_url FROM animal_photos WHERE animal_id IN %s ORDER BY sort_order, id", (ids,))
        for p in c.fetchall():
            photos.setdefault(p['animal_id'], []).append(p['image_url'])
        # Marketplace status of each animal's most recent listing (if any) —
        # lets the UI show a clear SOLD / pending-clearance badge and block
        # re-listing an animal that's already sold or already active.
        c.execute("""SELECT animal_id, status FROM marketplace_listings
                      WHERE animal_id IN %s AND status IN ('pending_clearance','available','sold')
                      ORDER BY created_at, id""", (ids,))
        market = {r['animal_id']: r['status'] for r in c.fetchall()}
    for a in animals:
        a['rfid'] = eids.get(a['id'])
        a['weight_history'] = weights.get(a['id'], [])
        a['photos'] = photos.get(a['id']) or ([a['image_url']] if a.get('image_url') else [])
        a['marketplace_status'] = market.get(a['id'])
    # A farmer's own herd: the collar each animal wears, with its battery, so
    # the herd list can show it without opening Collars.
    if requester['role'] == 'Farmer' and animals:
        import collars as _col
        c.execute("""SELECT id, animal_id, serial, is_demo, preset, battery_pct, battery_v, alarm_byte,
                            TIMESTAMPDIFF(SECOND, last_seen_at, NOW()) AS seen_s
                       FROM collars WHERE owner_id=%s AND animal_id IS NOT NULL""", (requester['id'],))
        by_animal = {}
        for r in c.fetchall():
            by_animal[r['animal_id']] = {
                'id': r['id'], 'serial': r['serial'], 'is_demo': bool(r['is_demo']),
                'paused': r['preset'] == _col.PAUSED,
                'battery_pct': r['battery_pct'],
                'battery_v': float(r['battery_v']) if r['battery_v'] is not None else None,
                'battery_level': _col.battery_level(r['battery_pct'], r['battery_v']),
                'switched_off': bool((r['alarm_byte'] or 0) & 0x08),
                'seen_ago': _col._ago(r['seen_s']) if r['seen_s'] is not None else None,
            }
        for a in animals:
            a['collar'] = by_animal.get(a['id'])
        c.execute("""SELECT id, animal_id, reported_at FROM theft_reports
                      WHERE farmer_id=%s AND status='open'""", (requester['id'],))
        stolen = {r['animal_id']: {'id': r['id'], 'reported_at': r['reported_at'].strftime('%Y-%m-%d %H:%M:%S')}
                  for r in c.fetchall()}
        for a in animals:
            a['theft_report'] = stolen.get(a['id'])
    db.close()
    return jsonify(animals)


@app.route('/animals', methods=['POST'])
@require_auth
@require_role('Farmer')
@require_verified
def add_animal():
    # multipart (photo upload) and plain JSON (no photo) bodies are both
    # accepted — request.form is empty for a JSON body, so fall back to it.
    d = request.form if request.form else (request.json or {})
    photo = request.files.get('photo')
    extra_photos = request.files.getlist('photos')
    db = get_db()
    c = db.cursor()
    species = d['species']
    fallback_image = SPECIES_STOCK_IMAGES.get(species, SPECIES_STOCK_IMAGES['Cattle'])
    c.execute("""
        INSERT INTO animals (owner_id, name, species, breed, birth_date, tag_id, brand_id,
            sire_id, dam_id, birth_weight, current_weight, image_url, for_sale)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        g.current_user['id'], d['name'], species, d.get('breed', ''),
        d.get('birth_date') or d.get('birthDate'), d.get('tag_id') or d.get('tagId', ''),
        d.get('brand_id') or d.get('brandId', ''), d.get('sire_id') or d.get('sireId', ''),
        d.get('dam_id') or d.get('damId', ''),
        d.get('birth_weight') or d.get('birthWeight', 0),
        d.get('current_weight') or d.get('currentWeight', 0),
        fallback_image, d.get('for_sale', False)
    ))
    animal_id = c.lastrowid

    if photo and photo.filename:
        try:
            rel_path = save_photo(photo, 'animals', animal_id)
            cover_url = f"/uploads/{rel_path}"
            c.execute("UPDATE animals SET image_url=%s WHERE id=%s", (cover_url, animal_id))
            c.execute("INSERT INTO animal_photos (animal_id, image_url, sort_order) VALUES (%s,%s,0)", (animal_id, cover_url))
        except ValueError as e:
            db.commit(); db.close()
            return jsonify({"error": str(e)}), 400

    # Extra photos beyond the cover — same "register with several pictures
    # already attached" flow the marketplace gallery needs, available from
    # first registration rather than only as a later add-on.
    for i, f in enumerate(extra_photos, start=1):
        if not f or not f.filename:
            continue
        try:
            rel_path = save_photo(f, 'animals', animal_id, suffix=f"{i}_{secrets.token_hex(3)}")
        except ValueError as e:
            db.commit(); db.close()
            return jsonify({"error": str(e)}), 400
        c.execute("INSERT INTO animal_photos (animal_id, image_url, sort_order) VALUES (%s,%s,%s)",
                   (animal_id, f"/uploads/{rel_path}", i))

    bw = d.get('birth_weight') or d.get('birthWeight', 0)
    if bw:
        c.execute("INSERT INTO weight_history (animal_id, month_label, weight_kg) VALUES (%s,'Initial',%s)", (animal_id, bw))
    db.commit()
    db.close()
    return jsonify({"id": animal_id, "message": "Animal registered ✅"})


@app.route('/animals/<int:animal_id>/sale', methods=['PATCH'])
@require_auth
def toggle_sale(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id = %s", (animal_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if row['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only list your own animals"}), 403
    c.execute("""SELECT status FROM marketplace_listings
                  WHERE animal_id=%s AND status IN ('pending_clearance','available','sold')
                  ORDER BY created_at DESC LIMIT 1""", (animal_id,))
    existing = c.fetchone()
    if existing and existing['status'] == 'sold':
        db.close(); return jsonify({"error": "This animal has already been sold."}), 409
    c.execute("UPDATE animals SET for_sale = NOT for_sale WHERE id = %s", (animal_id,))
    db.commit()
    c.execute("SELECT for_sale FROM animals WHERE id = %s", (animal_id,))
    row = c.fetchone()
    db.close()
    return jsonify({"for_sale": bool(row['for_sale']), "message": "Listing status updated ✅"})


@app.route('/animals/<int:animal_id>/photos', methods=['GET'])
@require_auth
def get_animal_photos_route(animal_id):
    db = get_db(); c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if animal['owner_id'] != g.current_user['id'] and g.current_user['role'] not in ('Veterinarian', 'Police'):
        db.close(); return jsonify({"error": "Not authorized"}), 403
    photos = animal_photos(c, animal_id)
    db.close()
    return jsonify(photos)


@app.route('/animals/<int:animal_id>/photos', methods=['POST'])
@require_auth
@require_role('Farmer')
def add_animal_photos_route(animal_id):
    db = get_db(); c = db.cursor()
    c.execute("SELECT owner_id, image_url FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only add photos to your own animals"}), 403

    files = request.files.getlist('photos')
    if not files and 'photo' in request.files:
        files = [request.files['photo']]
    files = [f for f in files if f and f.filename]
    if not files:
        db.close(); return jsonify({"error": "No photos provided"}), 400

    c.execute("SELECT COUNT(*) AS n FROM animal_photos WHERE animal_id=%s", (animal_id,))
    next_order = c.fetchone()['n']
    saved = []
    for i, f in enumerate(files):
        try:
            rel_path = save_photo(f, 'animals', animal_id, suffix=f"{next_order + i}_{secrets.token_hex(3)}")
        except ValueError as e:
            db.commit(); db.close()
            return jsonify({"error": str(e)}), 400
        url = f"/uploads/{rel_path}"
        c.execute("INSERT INTO animal_photos (animal_id, image_url, sort_order) VALUES (%s,%s,%s)",
                   (animal_id, url, next_order + i))
        saved.append({"id": c.lastrowid, "image_url": url})
        if not animal['image_url']:
            c.execute("UPDATE animals SET image_url=%s WHERE id=%s", (url, animal_id))
            animal['image_url'] = url
    # New photos of the animal keep its marketplace listing fresh (listing_photos.py).
    import listing_photos as _lp
    _lp.touch_animal(c, animal_id, saved[0]['image_url'] if saved else None)
    db.commit()
    db.close()
    return jsonify({"photos": saved, "message": f"{len(saved)} photo(s) added ✅"})


@app.route('/animals/<int:animal_id>/photos/<int:photo_id>', methods=['DELETE'])
@require_auth
@require_role('Farmer')
def delete_animal_photo_route(animal_id, photo_id):
    db = get_db(); c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal or animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Not authorized"}), 403
    c.execute("DELETE FROM animal_photos WHERE id=%s AND animal_id=%s", (photo_id, animal_id))
    db.commit()
    db.close()
    return jsonify({"message": "Photo removed ✅"})


# ── IOT DEVICES ───────────────────────────────────────────────
# Pairing bookkeeping for physical collars/base stations — see DOCUMENTATION/hardware/IOT_HARDWARE_GUIDE.md
# for how a farmer physically sets up the hardware and finds their device's serial.
@app.route('/iot-devices', methods=['GET'])
@require_auth
def get_iot_devices():
    db = get_db()
    c = db.cursor()
    # device_secret is intentionally excluded — it's only ever shown once, at
    # pairing time, never again (this listing endpoint included).
    c.execute("""
        SELECT d.id, d.device_serial, d.device_type, d.animal_id, d.owner_id, d.paired_at,
               a.name AS animal_name, a.species
        FROM iot_devices d LEFT JOIN animals a ON d.animal_id = a.id
        WHERE d.owner_id = %s ORDER BY d.paired_at DESC
    """, (g.current_user['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/iot-devices/pair', methods=['POST'])
@require_auth
@require_role('Farmer')
def pair_iot_device():
    d = request.json
    serial = (d.get('device_serial') or '').strip()
    if not serial:
        return jsonify({"error": "device_serial is required"}), 400
    device_type = d.get('device_type', 'collar')
    if device_type not in ('collar', 'base_station'):
        return jsonify({"error": "device_type must be 'collar' or 'base_station'"}), 400
    # A base station sits at the farmhouse, not on an animal — animal_id
    # never applies to it regardless of what the client sends.
    animal_id = d.get('animal_id') if device_type == 'collar' else None

    db = get_db()
    c = db.cursor()
    if animal_id:
        c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
        animal = c.fetchone()
        if not animal or animal['owner_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "You can only pair a device to your own animal"}), 403

    c.execute("SELECT owner_id FROM iot_devices WHERE device_serial=%s", (serial,))
    existing = c.fetchone()
    if existing:
        db.close()
        if existing['owner_id'] == g.current_user['id']:
            return jsonify({"error": "You've already paired this device"}), 409
        return jsonify({"error": "This device serial is already claimed by another account"}), 409

    # Telemetry from this device is only trusted once it's presented alongside
    # this secret (X-Station-Secret header) — otherwise anyone who learns/
    # guesses a paired serial could inject fake readings. Shown to the farmer
    # exactly once, in this response, so it can be flashed into the device's
    # secrets.h / app config; never returned by any GET.
    device_secret = secrets.token_hex(20)
    c.execute("INSERT INTO iot_devices (device_serial, device_type, animal_id, owner_id, device_secret) VALUES (%s,%s,%s,%s,%s)",
              (serial, device_type, animal_id, g.current_user['id'], device_secret))
    device_id = c.lastrowid
    db.commit()
    db.close()
    return jsonify({
        "id": device_id, "device_type": device_type, "message": "Device paired ✅",
        "device_secret": device_secret,
    })


@app.route('/iot-devices/<int:device_id>', methods=['PATCH'])
@require_auth
def update_iot_device(device_id):
    d = request.json
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id, device_type FROM iot_devices WHERE id=%s", (device_id,))
    device = c.fetchone()
    if not device:
        db.close(); return jsonify({"error": "Device not found"}), 404
    if device['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only manage your own devices"}), 403
    if device['device_type'] == 'base_station':
        db.close(); return jsonify({"error": "A base station isn't attached to an animal"}), 400

    animal_id = d.get('animal_id')
    if animal_id:
        c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
        animal = c.fetchone()
        if not animal or animal['owner_id'] != g.current_user['id']:
            db.close(); return jsonify({"error": "You can only pair a device to your own animal"}), 403

    c.execute("UPDATE iot_devices SET animal_id=%s WHERE id=%s", (animal_id, device_id))
    db.commit()
    db.close()
    return jsonify({"message": "Device updated ✅"})


# Telemetry intake for real base-station hardware (see base_station.ino).
# Authenticated by device serial + secret rather than a user JWT, since
# firmware can't hold a farmer's login session. The base station's own serial
# (X-Station-ID header) must be paired AND present its device_secret
# (X-Station-Secret header, issued once at pairing time) — without that,
# anyone who learns/guesses a serial could forge location/fever/theft
# readings. The collar's serial (JSON "id" field) must separately be paired,
# and must belong to the *same* farmer account as the station, so a valid
# station can't be used to inject readings onto a collar it doesn't own.
def _store_iot_reading():
    d = request.json or {}
    station_id = request.headers.get('X-Station-ID') or d.get('station_id')
    station_secret = request.headers.get('X-Station-Secret') or d.get('station_secret')
    collar_id = d.get('id')
    if not collar_id:
        return jsonify({"error": "Missing collar id"}), 400
    if not station_secret:
        return jsonify({"error": "Missing station secret"}), 401

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, owner_id, device_secret FROM iot_devices WHERE device_serial=%s", (station_id,))
    station = c.fetchone()
    if not station:
        db.close()
        return jsonify({"error": "Unrecognized base station — pair this device serial in the app first"}), 404
    if not station['device_secret'] or not secrets.compare_digest(station['device_secret'], station_secret):
        db.close()
        return jsonify({"error": "Invalid station secret"}), 401

    c.execute("SELECT id, owner_id FROM iot_devices WHERE device_serial=%s", (collar_id,))
    collar = c.fetchone()
    if not collar:
        db.close()
        return jsonify({"error": "Unrecognized collar — pair this device serial in the app first"}), 404
    if collar['owner_id'] != station['owner_id']:
        db.close()
        return jsonify({"error": "This collar isn't paired to the same account as this base station"}), 403

    c.execute("""
        INSERT INTO iot_readings
            (device_id, temp_c, heart_rate, latitude, longitude, gps_accuracy,
             activity, move_mag, in_zone, battery_pct, fever_alert, theft_alert,
             packet_no, rssi)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        collar['id'], d.get('temp'), d.get('hr'), d.get('lat'), d.get('lon'), d.get('gpsAcc'),
        d.get('activity'), d.get('move'), bool(d.get('inZone')), d.get('batt'),
        bool(d.get('fever')), bool(d.get('theft')), d.get('pkt'), d.get('rssi'),
    ))
    db.commit()
    db.close()
    return jsonify({"received": True})


# The reverse proxy in front of this app strips the /api prefix before
# forwarding, so a station POSTing to https://host/api/iot/telemetry arrives
# here as /iot/telemetry - which is also the convention every other route in
# this file follows. Both paths are registered so the endpoint works through
# the proxy and when the app is hit directly on its own port.
@app.route('/iot/telemetry', methods=['POST'])
@app.route('/api/iot/telemetry', methods=['POST'])
@limiter.limit("60 per minute")
def ingest_telemetry():
    return _store_iot_reading()


@app.route('/iot/alert', methods=['POST'])
@app.route('/api/iot/alert', methods=['POST'])
@limiter.limit("60 per minute")
def ingest_alert():
    return _store_iot_reading()


# Real reading history for the app's IoT Monitor tab. Falls back to the
# built-in demo simulator (HardwareSimulation.jsx) on the frontend when an
# animal has no paired device or no recent readings.
@app.route('/animals/<int:animal_id>/iot-readings', methods=['GET'])
@require_auth
def get_iot_readings(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if g.current_user['role'] not in ('Veterinarian', 'Police', 'Admin') and animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Not authorized to view this animal's readings"}), 403

    limit = min(int(request.args.get('limit', 20)), 100)
    c.execute("""
        SELECT r.* FROM iot_readings r
        JOIN iot_devices d ON r.device_id = d.id
        WHERE d.animal_id = %s
        ORDER BY r.received_at DESC LIMIT %s
    """, (animal_id, limit))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


# Default fallback zone (Zimbabwe Agricultural Show grounds, Harare) used
# only when a farmer has no geofence configured yet.
DEFAULT_GEOFENCE = {"name": "Demo Safe Zone", "center_lat": -17.8216, "center_lon": 31.0233, "radius_m": 500}


def _latest_geofence(owner_id):
    db = get_db(); c = db.cursor()
    c.execute("SELECT * FROM geofences WHERE owner_id=%s ORDER BY created_at DESC LIMIT 1", (owner_id,))
    row = c.fetchone()
    db.close()
    return row


@app.route('/animals/<int:animal_id>/geofence', methods=['GET'])
@require_auth
def get_animal_geofence(animal_id):
    db = get_db(); c = db.cursor()
    c.execute("SELECT a.owner_id, u.province AS owner_province FROM animals a JOIN users u ON a.owner_id = u.id WHERE a.id=%s", (animal_id,))
    animal = c.fetchone()
    db.close()
    if not animal:
        return jsonify({"error": "Animal not found"}), 404
    requester = g.current_user
    is_own_animal = animal['owner_id'] == requester['id']
    is_in_region = requester['role'] in ('Veterinarian', 'Police') and (
        is_national_officer(requester) or animal['owner_province'] == officer_region(requester)
    )
    if not (is_own_animal or is_in_region or requester['role'] == 'Admin'):
        return jsonify({"error": "Not authorized to view this animal's geofence"}), 403

    zone = _latest_geofence(animal['owner_id'])
    if not zone:
        return jsonify({**DEFAULT_GEOFENCE, "is_default": True})
    return jsonify({
        "id": zone['id'], "name": zone['name'],
        "center_lat": float(zone['center_lat']), "center_lon": float(zone['center_lon']),
        "radius_m": zone['radius_m'], "is_default": False,
    })


# ── HEALTH EVENTS ─────────────────────────────────────────────
@app.route('/animals/<int:animal_id>/health', methods=['GET'])
@require_auth
def get_health(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT a.owner_id, u.province AS owner_province FROM animals a JOIN users u ON a.owner_id = u.id WHERE a.id = %s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    requester = g.current_user
    is_own_animal = animal['owner_id'] == requester['id']
    is_in_region = requester['role'] in ('Veterinarian', 'Police') and (
        is_national_officer(requester) or animal['owner_province'] == officer_region(requester)
    )
    if not (is_own_animal or is_in_region):
        db.close(); return jsonify({"error": "Not authorized to view this animal's health records"}), 403
    c.execute("SELECT * FROM health_events WHERE animal_id = %s ORDER BY event_date DESC", (animal_id,))
    events = c.fetchall()
    db.close()
    return jsonify(events)


@app.route('/health-events', methods=['GET'])
@require_auth
def list_health_events():
    """The farmer's (or vet's) real, persisted health/compliance audit log —
    what the dashboard's 'Recent Activity' should read from, instead of
    client-only state that resets on every refresh."""
    db = get_db()
    c = db.cursor()
    if g.current_user['role'] == 'Veterinarian':
        c.execute("""
            SELECT he.* FROM health_events he
            WHERE he.performed_by = %s
            ORDER BY he.event_date DESC LIMIT 200
        """, (g.current_user['id'],))
    else:
        c.execute("""
            SELECT he.* FROM health_events he
            JOIN animals a ON he.animal_id = a.id
            WHERE a.owner_id = %s
            ORDER BY he.event_date DESC LIMIT 200
        """, (g.current_user['id'],))
        recent = c.fetchall()
        # Plus the latest record of each kind for every animal. One group job on
        # a big herd fills those 200 rows by itself, and the schedule would then
        # show every other animal as never dipped or vaccinated.
        c.execute("""
            SELECT he.* FROM health_events he
            JOIN (SELECT h.animal_id, h.event_type, MAX(h.event_date) AS latest
                    FROM health_events h JOIN animals a ON a.id = h.animal_id
                   WHERE a.owner_id = %s GROUP BY h.animal_id, h.event_type) x
              ON x.animal_id = he.animal_id AND x.event_type = he.event_type AND x.latest = he.event_date
        """, (g.current_user['id'],))
        rows = {r['id']: r for r in [*recent, *c.fetchall()]}.values()
        rows = sorted(rows, key=lambda r: (r['event_date'], r['id']), reverse=True)
        db.close()
        return jsonify(rows)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


def _close_cases(c, events, event_type, user):
    """Closes the open vaccination cases a new record satisfies.
    `events` maps animal id to the health_events id that proves it.

    Logging the shot closes an ordinary case. If a vet has locked the animal
    out of trade, the record only asks for the lock to be lifted: a vet has to
    certify it (Arnold's rule, 2026-12-27). A vet who may certify does that by
    recording the shot themselves. Matching is on the protocol name the case
    was opened under, the same prefix rule the schedule UI uses.

    Returns (vaccines closed, vaccines waiting for a vet), one entry per case."""
    if not events:
        return [], []
    resolved, waiting, may, to_tell, certifies = [], [], {}, {}, {}

    def can_certify(vet_id, owner_id):
        """The vet who placed the block may since have moved, or stopped being a vet."""
        if (vet_id, owner_id) not in certifies:
            ok = officers.reachable(c, [vet_id], 'Veterinarian')
            if ok:
                c.execute("SELECT * FROM users WHERE id=%s", (vet_id,))
                ok = _vet_scope(c, c.fetchone(), owner_id)[1]
            certifies[vet_id, owner_id] = bool(ok)
        return certifies[vet_id, owner_id]

    c.execute("""SELECT id, animal_id, owner_id, vet_id, vaccine_name, trade_locked FROM compliance_cases
                  WHERE animal_id IN %s AND stage NOT IN ('resolved','waived') FOR UPDATE""", (list(events),))
    cases = [k for k in c.fetchall() if protocols.is_dose(event_type, k['vaccine_name'])]
    if not cases:
        return [], []
    # An old dose entered as history doesn't make today's dose any less due, and
    # must not take the place of the newer dose that does satisfy the case.
    due, latest = _still_due(c, [k['animal_id'] for k in cases])
    for case in cases:
        which = (case['animal_id'], case['vaccine_name'])
        if which in due or latest.get(which) != events[case['animal_id']]:
            continue
        if case['trade_locked']:
            if case['owner_id'] not in may:
                may[case['owner_id']] = _vet_scope(c, user, case['owner_id'])[1]
            if not may[case['owner_id']]:
                c.execute("UPDATE compliance_cases SET vaccinated_event_id=%s WHERE id=%s", (events[case['animal_id']], case['id']))
                _log_action(c, case['id'], 'vaccinated', user['id'], user['role'],
                            f"{event_type} logged. Still locked until a vet certifies it.")
                waiting.append(case['vaccine_name'])
                if case['vet_id'] and case['vet_id'] != user['id'] and can_certify(case['vet_id'], case['owner_id']):
                    to_tell[case['vet_id']] = to_tell.get(case['vet_id'], 0) + 1
                continue
        c.execute("""UPDATE compliance_cases
                        SET stage='resolved', trade_locked=FALSE, stage_due=NULL,
                            deferred_until=NULL, resolved_at=NOW(), resolved_event_id=%s,
                            vaccinated_event_id=NULL
                      WHERE id=%s""", (events[case['animal_id']], case['id']))
        _log_action(c, case['id'], 'resolved', user['id'], user['role'],
                    f"{event_type} logged — requirement met.")
        if case['trade_locked']:
            _log_action(c, case['id'], 'unlocked', user['id'], user['role'],
                        'Trade lockout lifted: a vet recorded the vaccination.')
            _relist_after_unlock(c, case['animal_id'])
        resolved.append(case['vaccine_name'])
    for vet_id, n in to_tell.items():
        create_notification(c, vet_id, 'compliance', 'Vaccination to certify',
                            f"{n} locked animal{'' if n == 1 else 's'} recorded as vaccinated. Check and certify in Follow-Ups.")
    return resolved, waiting


def _vet_scope(c, user, owner_id):
    """(may work on this farmer's cases, may lift a trade lock on them).
    Same area rule as a clearance signature. An extension officer in the field
    records and follows up, but isn't a vet, so can't lift a lock."""
    if user['role'] != 'Veterinarian' or user['verification_status'] != 'verified':
        return False, False
    import dvs as _dvs
    posting = _dvs.posting_of(c, user)
    if posting:
        mine = posting['level'] != 'national' and _dvs.in_farm_area(c, posting, owner_id)
        return mine, mine and posting['level'] != 'field'
    if officers.without_post(c, user):   # a DVS officer whose posting has ended keeps no powers from it
        return False, False
    c.execute("SELECT province, avatar_seed FROM users WHERE id=%s", (owner_id,))
    owner = c.fetchone() or {}
    mine = bool(user.get('province')) and owner.get('province') == user['province'] and officers.meets(user, owner)
    return mine, mine


@app.route('/health-events', methods=['POST'])
@require_auth
@require_role('Farmer', 'Veterinarian')
def add_health_event():
    d = request.json
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id, name, birth_date FROM animals WHERE id = %s", (d['animal_id'],))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if g.current_user['role'] == 'Farmer' and animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only log events for your own animals"}), 403

    # event_date lets a farmer backdate "when it actually happened". Same rules as a group record.
    import herd as _herd
    try:
        event_date, day = _herd.when(d.get('event_date'))
        next_due_date = _herd.when(d.get('next_due_date'))[1]
        if day and day > _herd.today():
            raise _herd.Bad('The date is in the future.')
        if day and animal['birth_date'] and day < animal['birth_date']:
            raise _herd.Bad('That date is before the animal was born.')
        if next_due_date and next_due_date <= (day or _herd.today()):
            raise _herd.Bad('The next date must be after the day it was done.')
    except _herd.Bad as e:
        db.close(); return jsonify({"error": str(e)}), 400

    if event_date:
        c.execute("""
            INSERT INTO health_events (animal_id, animal_name, event_type, notes, performed_by, event_date, next_due_date)
            VALUES (%s,%s,%s,%s,%s,%s,%s)
        """, (d['animal_id'], animal['name'], d['event_type'], d.get('notes', ''), g.current_user['id'], event_date, next_due_date))
    else:
        c.execute("""
            INSERT INTO health_events (animal_id, animal_name, event_type, notes, performed_by, next_due_date)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, (d['animal_id'], animal['name'], d['event_type'], d.get('notes', ''), g.current_user['id'], next_due_date))
    event_id = c.lastrowid

    resolved, waiting = _close_cases(c, {d['animal_id']: event_id}, d['event_type'], g.current_user)

    db.commit()
    c.execute("SELECT * FROM health_events WHERE id = %s", (event_id,))
    event = c.fetchone()
    db.close()
    msg = "Health event logged ✅"
    if resolved:
        msg += f" — compliance case closed for {', '.join(resolved)}."
    if waiting:
        msg += f" This animal stays blocked from sale until a vet certifies the {', '.join(waiting)}."
    return jsonify({"id": event_id, "message": msg, "event": event, "resolved_cases": resolved, "awaiting_vet": waiting})


# ── VACCINATION COMPLIANCE ────────────────────────────────────
# Missing a mandatory shot opens a case that a vet follows up on, rather than
# just colouring a dashboard card red. See backend/protocols.py for the ladder
# and schema.sql for why the penalty is a per-animal trade lockout and not a
# fine. The short version: a smallholder who cannot get the vaccine has not
# committed an offence, so the escape hatch (declaring a blocker) is one tap
# away at every stage and costs nothing.

def _log_action(c, case_id, action, actor_id=None, actor_role=None, notes=''):
    c.execute("""
        INSERT INTO compliance_actions (case_id, action, actor_id, actor_role, notes)
        VALUES (%s,%s,%s,%s,%s)
    """, (case_id, action, actor_id, actor_role, (notes or '')[:400]))


def _latest_dose(events, vaccine_name, today):
    """The newest record of this vaccine that counts: not dated in the future
    and not one a vet has refused to certify."""
    doses = [e for e in events if e['event_date'] and e['event_date'].date() <= today
             and not e['refused_at'] and protocols.is_dose(e['event_type'], vaccine_name)]
    return max(doses, key=lambda e: (e['event_date'], e['id']), default=None)


def _due_occurrences(animal, events, today):
    """Every enforceable dose that is past due for one animal, with the date
    it fell due.

    A dose counts as due when either:
      - it has never been logged and the animal is old enough for it, or
      - the last logged dose carried a next_due_date that has now passed.

    Age alone is deliberately not enough — that would flag an animal that was
    vaccinated on time, forever.
    """
    out = []
    birth = animal.get('birth_date')
    if not birth:
        return out  # no birth date, no schedule to measure against
    if isinstance(birth, datetime.datetime):
        birth = birth.date()

    for v in protocols.enforceable_vaccines(animal['species']):
        first_due = birth + datetime.timedelta(days=v['age'])
        last = _latest_dose(events, v['name'], today)
        if not last:
            if today > first_due:
                out.append((v['name'], first_due))
            continue

        nxt = last.get('next_due_date')
        if not nxt and v['interval_days']:
            # Logged without a next date — fall back to the protocol interval
            # so an annual booster doesn't silently stop being tracked.
            last_date = last['event_date']
            if isinstance(last_date, datetime.datetime):
                last_date = last_date.date()
            nxt = last_date + datetime.timedelta(days=v['interval_days'])
        if isinstance(nxt, datetime.datetime):
            nxt = nxt.date()
        if nxt and today > nxt:
            out.append((v['name'], nxt))
    return out


def _still_due(c, animal_ids):
    """({(animal id, vaccine)} overdue today, {(animal id, vaccine): id of its newest dose}),
    going by everything recorded so far."""
    c.execute("SELECT id, species, birth_date FROM animals WHERE id IN %s", (animal_ids,))
    animals = c.fetchall()
    c.execute("SELECT id, animal_id, event_type, event_date, next_due_date, refused_at FROM health_events WHERE animal_id IN %s", (animal_ids,))
    events = {}
    for e in c.fetchall():
        events.setdefault(e['animal_id'], []).append(e)
    import herd as _herd
    today = _herd.today()
    due = {(a['id'], v) for a in animals for v, _ in _due_occurrences(a, events.get(a['id'], []), today)}
    latest = {}
    for a in animals:
        for v in protocols.enforceable_vaccines(a['species']):
            dose = _latest_dose(events.get(a['id'], []), v['name'], today)
            if dose:
                latest[(a['id'], v['name'])] = dose['id']
    return due, latest


def sync_compliance(db, owner_id=None, province=None):
    """Open cases for newly-overdue doses and auto-advance stale ones.

    This runs on read (whenever a farmer or vet opens their compliance view)
    rather than on a scheduler, because this deployment has no job runner. It
    is idempotent — uniq_case_occurrence stops duplicate cases, and each stage
    only advances once its grace period has actually elapsed.
    """
    import herd as _herd
    today = _herd.today()
    c = db.cursor()

    sql = """SELECT a.id, a.name, a.species, a.birth_date, a.owner_id,
                    u.province, u.district
             FROM animals a JOIN users u ON a.owner_id = u.id
             WHERE u.role = 'Farmer'"""
    params = []
    if owner_id:
        sql += " AND a.owner_id = %s"; params.append(owner_id)
    if province:
        sql += " AND u.province = %s"; params.append(province)
    c.execute(sql, params)
    animals = c.fetchall()

    ids = [a['id'] for a in animals]
    events, known = {}, set()
    if ids:
        c.execute("""SELECT id, animal_id, event_type, event_date, next_due_date, refused_at
                     FROM health_events WHERE animal_id IN %s""", (ids,))
        for e in c.fetchall():
            events.setdefault(e['animal_id'], []).append(e)
        c.execute("SELECT animal_id, vaccine_name, due_date, stage FROM compliance_cases WHERE animal_id IN %s", (ids,))
        for k in c.fetchall():
            known.add((k['animal_id'], k['vaccine_name'], k['due_date']))
            if k['stage'] not in ('resolved', 'waived'):
                known.add((k['animal_id'], k['vaccine_name']))   # one open case per vaccine

    for a in animals:
        for vaccine_name, due_date in _due_occurrences(a, events.get(a['id'], []), today):
            if (a['id'], vaccine_name, due_date) in known or (a['id'], vaccine_name) in known:
                continue
            c.execute("""
                INSERT IGNORE INTO compliance_cases
                    (animal_id, owner_id, vaccine_name, species, due_date,
                     stage, stage_due, province, district)
                VALUES (%s,%s,%s,%s,%s,'reminder',%s,%s,%s)
            """, (a['id'], a['owner_id'], vaccine_name, a['species'], due_date,
                  today + datetime.timedelta(days=protocols.GRACE_DAYS['reminder']),
                  a['province'], a['district']))
            if c.rowcount:
                _log_action(c, c.lastrowid, 'opened',
                            notes=f"{vaccine_name} fell due {due_date} and has not been logged.")

    # A deferral that has run its course comes back as a live case — at the
    # stage it was paused from, never straight to a penalty.
    c.execute("""
        UPDATE compliance_cases
           SET stage = 'vet_followup', deferred_until = NULL,
               stage_due = DATE_ADD(CURDATE(), INTERVAL %s DAY)
         WHERE stage = 'deferred' AND deferred_until IS NOT NULL AND deferred_until < CURDATE()
    """, (protocols.GRACE_DAYS['vet_followup'],))

    # Auto-advance is capped at pulling a vet in. Everything past that
    # (notice, lockout) needs a human decision — see PATCH /compliance/cases.
    for stage, nxt in protocols.AUTO_ADVANCE.items():
        c.execute("""SELECT id FROM compliance_cases
                     WHERE stage = %s AND stage_due IS NOT NULL AND stage_due < CURDATE()""", (stage,))
        for row in c.fetchall():
            c.execute("""UPDATE compliance_cases
                            SET stage = %s, stage_due = DATE_ADD(CURDATE(), INTERVAL %s DAY)
                          WHERE id = %s""",
                      (nxt, protocols.GRACE_DAYS.get(nxt, 14), row['id']))
            _log_action(c, row['id'], 'escalated',
                        notes=f"No response within the {stage} grace period — raised to {nxt}.")
    db.commit()


def _case_row_sql():
    return """
        SELECT cc.*, a.name AS animal_name, a.tag_id, a.image_url,
               u.full_name AS owner_name, u.phone AS owner_phone,
               v.full_name AS vet_name,
               he.event_type AS vaccinated_with, he.event_date AS vaccinated_on, he.notes AS vaccinated_notes,
               hb.full_name AS vaccinated_by
        FROM compliance_cases cc
        JOIN animals a ON cc.animal_id = a.id
        JOIN users u   ON cc.owner_id  = u.id
        LEFT JOIN users v ON cc.vet_id = v.id
        LEFT JOIN health_events he ON he.id = cc.vaccinated_event_id
        LEFT JOIN users hb ON hb.id = he.performed_by
    """


def latest_permission_day():
    """The last review date a vet may give for a one-sale permission, or None for no limit.
    Seven days, counting today as day one: PFUMA's own pilot rule (Arnold, 2026-12-28) until DVS confirms a
    number. PFUMA_SALE_PERMISSION_DAYS changes it, and 0 means no limit."""
    import herd as _herd
    days = os.environ.get('PFUMA_SALE_PERMISSION_DAYS', '').strip()
    days = days if days.isdigit() else '7'
    return _herd.today() + datetime.timedelta(int(days) - 1) if int(days) else None


def lock_animal(db, c, animal_id):
    """Locks one animal until commit and returns its current row, or None.

    Sales, transfers, theft reports and trade lockouts all take this lock, so
    one of them waits for the other. MySQL shows a transaction the data as it
    was at its first read, so that transaction is ended first: everything read
    after this call is current. Don't call it with unsaved changes."""
    db.rollback()
    c.execute("SELECT * FROM animals WHERE id=%s FOR UPDATE", (animal_id,))
    return c.fetchone()


def move_animal(c, animal_id, new_owner_id):
    """Changes the owner. Open vaccination cases go with the animal."""
    c.execute("UPDATE animals SET owner_id=%s WHERE id=%s", (new_owner_id, animal_id))
    c.execute("""UPDATE compliance_cases cc JOIN users u ON u.id=%s
                    SET cc.owner_id=u.id, cc.province=u.province, cc.district=u.district, cc.conditional_clearance=FALSE
                  WHERE cc.animal_id=%s AND cc.stage NOT IN ('resolved','waived')""", (new_owner_id, animal_id))
    c.execute("UPDATE animal_transfers SET status='cancelled' WHERE animal_id=%s AND status='pending'", (animal_id,))


def _relist_after_unlock(c, animal_id):
    """A lockout takes a live listing off the market. Once nothing blocks the
    animal it goes back, but only if police cleared that same listing."""
    if animal_trade_block(c, animal_id):
        return
    c.execute("""UPDATE marketplace_listings m JOIN animals a ON a.id=m.animal_id AND a.owner_id=m.user_id
                    SET m.status='available'
                  WHERE m.animal_id=%s AND m.status='pending_clearance'
                    AND (SELECT sc.status FROM sale_clearances sc WHERE sc.listing_id=m.id AND sc.animal_id=m.animal_id
                          ORDER BY sc.id DESC LIMIT 1)='cleared'""", (animal_id,))


def animal_trade_block(c, animal_id, transfer=False, listing_id=None):
    """Why this animal can't be traded right now, or None if it can.

    Called by the listing and clearance paths — a locked animal must not
    reach the marketplace, but a vet's conditional clearance overrides the
    lock so a farmer who needs the cash can still sell. That covers one
    Marketplace sale, which the police clear. It doesn't cover a transfer code.
    It ends with the sale, a refused vaccination record, a new lock, the vet's
    review date, or when a vet takes it back. It belongs to one listing: give
    `listing_id` to check that one, or 0 for a listing about to be made.
    A stolen animal is blocked outright (no override).
    """
    import theft as _theft
    stolen = _theft.stolen(c, animal_id)
    if stolen:
        return stolen
    c.execute("""
        SELECT vaccine_name, vaccinated_event_id, conditional_clearance, conditional_until, conditional_listing_id FROM compliance_cases
         WHERE animal_id = %s AND stage NOT IN ('resolved','waived') AND trade_locked = TRUE
    """, (animal_id,))
    import herd as _herd
    today = _herd.today()
    dated = lambda r: r['conditional_until'] and r['conditional_until'] >= today
    same = lambda r: listing_id is None or r['conditional_listing_id'] in (None, listing_id)
    rows = [r for r in c.fetchall() if not (r['conditional_clearance'] and not transfer and dated(r) and same(r))]
    if not rows:
        return None
    if all(r['conditional_clearance'] for r in rows):
        if not all(dated(r) for r in rows):
            return "The vet's permission to sell this animal has reached its review date. Ask the vet to review it."
        if transfer:
            return "A vet allowed one Marketplace sale of this animal. That doesn't cover a transfer code."
        return "The vet's permission was for an earlier listing of this animal. Ask the vet to confirm it for a new one."
    names = ', '.join(r['vaccine_name'] for r in rows)
    if all(r['vaccinated_event_id'] for r in rows):
        return (f"This animal is under a vaccination trade lockout ({names}). "
                f"The vaccination is recorded. A vet must certify it before the animal can be sold.")
    return (f"This animal is under a vaccination trade lockout ({names}). "
            f"Record the outstanding vaccination and a vet will certify it, "
            f"or ask your vet for a conditional clearance.")


@app.route('/compliance/cases', methods=['GET'])
@require_auth
def list_compliance_cases():
    """Farmer: my own open cases. Vet: the follow-up queue for my province."""
    role = g.current_user['role']
    db = get_db()
    try:
        if role == 'Farmer':
            sync_compliance(db, owner_id=g.current_user['id'])
            where, params = " WHERE cc.owner_id = %s", [g.current_user['id']]
        elif role in ('Veterinarian', 'Police', 'Admin'):
            province = g.current_user.get('province')
            sync_compliance(db, province=province)
            where, params = " WHERE cc.province = %s", [province]
            import dvs as _dvs
            posting = _dvs.posting_of(db.cursor(), g.current_user)
            if posting and posting['level'] != 'national':
                area, params = _dvs.farm_area(db.cursor(), posting)
                where = f" WHERE {area}"
            w, wa = officers.world(g.current_user)
            where += f" AND {w}"; params = [*params, *wa]
        else:
            return jsonify({"error": "Not authorized to view compliance cases"}), 403

        stage = request.args.get('stage')
        if stage:
            where += " AND cc.stage = %s"; params.append(stage)
        elif request.args.get('include_resolved') != 'true':
            where += " AND cc.stage NOT IN ('resolved','waived')"
        animal_id = request.args.get('animal_id')
        if animal_id:
            where += " AND cc.animal_id = %s"; params.append(animal_id)

        c = db.cursor()
        c.execute(_case_row_sql() + where + """
            ORDER BY (cc.trade_locked AND cc.vaccinated_event_id IS NOT NULL) DESC,
                     FIELD(cc.stage,'penalty','notice','vet_followup','reminder','deferred','resolved','waived'),
                     cc.due_date ASC
            LIMIT 300
        """, params)
        cases = c.fetchall()
        may, latest = {}, latest_permission_day()
        for case in cases:
            if role == 'Veterinarian':
                if case['owner_id'] not in may:
                    may[case['owner_id']] = _vet_scope(c, g.current_user, case['owner_id'])
                case['can_act'], case['can_unlock'] = may[case['owner_id']]
                case['permission_latest'] = latest and latest.isoformat()
            c.execute("""SELECT ca.*, u.full_name AS actor_name
                           FROM compliance_actions ca
                           LEFT JOIN users u ON ca.actor_id = u.id
                          WHERE ca.case_id = %s ORDER BY ca.created_at""", (case['id'],))
            case['actions'] = c.fetchall()
        return jsonify(cases)
    finally:
        db.close()


@app.route('/compliance/cases/<int:case_id>/defer', methods=['POST'])
@require_auth
@require_role('Farmer')
def defer_compliance_case(case_id):
    """The 'I can't comply' path.

    Declaring a real blocker pauses the case, carries no penalty, and routes
    it to whoever can clear the obstruction. This is not an admission — it is
    how a farmer reports that the system, not they, is the thing that failed.
    """
    d = request.json or {}
    reason = d.get('reason')
    if reason not in protocols.BLOCKER_ROUTING:
        return jsonify({"error": "Choose a reason you cannot vaccinate right now"}), 400

    db = get_db()
    try:
        c = db.cursor()
        c.execute("SELECT * FROM compliance_cases WHERE id = %s", (case_id,))
        case = c.fetchone()
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case['owner_id'] != g.current_user['id']:
            return jsonify({"error": "Not your case"}), 403
        if case['stage'] in ('resolved', 'waived'):
            return jsonify({"error": "This case is already closed"}), 400

        routed_to = protocols.BLOCKER_ROUTING[reason]
        notes = (d.get('notes') or '').strip()[:300]

        # Past the self-service allowance the blocker still stands and still
        # blocks a penalty — but a vet has to agree to the next pause.
        auto_pause = case['defer_count'] < protocols.MAX_SELF_DEFERRALS and case['stage'] != 'penalty'
        if auto_pause:
            until = datetime.date.today() + datetime.timedelta(days=protocols.DEFER_DAYS[reason])
            c.execute("""
                UPDATE compliance_cases
                   SET stage='deferred', blocker_reason=%s, blocker_notes=%s,
                       deferred_until=%s, stage_due=NULL, defer_count=defer_count+1,
                       routed_to=%s
                 WHERE id=%s
            """, (reason, notes, until, routed_to, case_id))
        else:
            c.execute("""
                UPDATE compliance_cases
                   SET blocker_reason=%s, blocker_notes=%s, routed_to=%s,
                       defer_count=defer_count+1
                 WHERE id=%s
            """, (reason, notes, routed_to, case_id))
        _log_action(c, case_id, 'deferred', g.current_user['id'], 'Farmer',
                    f"Blocker declared: {reason}. {notes}")

        # Route it. A blocker nobody acts on is just a delay with extra steps,
        # so each reason lands in a queue that already exists in the app.
        if routed_to == 'vet_dispatch':
            c.execute("""SELECT cm.cooperative_id FROM cooperative_members cm
                          WHERE cm.user_id = %s LIMIT 1""", (g.current_user['id'],))
            coop = c.fetchone()
            if coop:
                c.execute("""
                    INSERT INTO cooperative_vet_requests (cooperative_id, requested_by, reason, status)
                    VALUES (%s,%s,%s,'open')
                """, (coop['cooperative_id'], g.current_user['id'],
                      f"Vaccination visit needed — {case['vaccine_name']} outstanding "
                      f"(no vet access reported). {notes}"))

        db.commit()
        c.execute(_case_row_sql() + " WHERE cc.id = %s", (case_id,))
        return jsonify({
            "case": c.fetchone(),
            "paused": bool(auto_pause),
            "routed_to": routed_to,
            "message": ("Recorded. The clock is paused and this has been sent on to be unblocked — "
                        "no penalty applies."
                        if auto_pause else
                        "Recorded and sent to your vet. This is your third blocker on this case, "
                        "so a vet needs to approve the next pause — no penalty applies meanwhile."),
        })
    finally:
        db.close()


@app.route('/compliance/cases/<int:case_id>', methods=['PATCH'])
@require_auth
@require_role('Veterinarian')
def act_on_compliance_case(case_id):
    """The vet's decisions on a case.

    Every stage past 'vet_followup' happens here and only here — the system
    proposes, a vet disposes. A lockout is never applied by a timer, and
    never lifted by the farmer's own record: 'certify' does that.
    """
    d = request.json or {}
    action = d.get('action')
    notes = (d.get('notes') or '').strip()[:400]
    valid = ('claim', 'issue_notice', 'apply_lockout', 'accept_deferral',
             'reject_deferral', 'conditional_clearance', 'revoke_clearance', 'waive', 'certify', 'refuse_record')
    if action not in valid:
        return jsonify({"error": f"action must be one of {', '.join(valid)}"}), 400

    db = get_db()
    try:
        c = db.cursor()
        c.execute("SELECT animal_id FROM compliance_cases WHERE id = %s", (case_id,))
        case = c.fetchone()
        if not case:
            return jsonify({"error": "Case not found"}), 404
        lock_animal(db, c, case['animal_id'])
        c.execute("SELECT * FROM compliance_cases WHERE id = %s FOR UPDATE", (case_id,))
        case = c.fetchone()
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case['stage'] in ('resolved', 'waived'):
            return jsonify({"error": "This case is already closed"}), 400
        can_act, can_unlock = _vet_scope(c, g.current_user, case['owner_id'])
        if not can_act:
            return jsonify({"error": "This farm is outside your area"}), 403
        lifts = action in ('certify', 'refuse_record', 'conditional_clearance', 'revoke_clearance', 'waive', 'accept_deferral')
        if lifts and not can_unlock:
            return jsonify({"error": "Only a district or provincial vet can decide this"}), 403
        reported = case['trade_locked'] and case['vaccinated_event_id']
        if action in ('certify', 'refuse_record'):
            if not reported:
                return jsonify({"error": "No vaccination is waiting to be certified on this case"}), 409
            if d.get('event_id') != case['vaccinated_event_id']:
                return jsonify({"error": "A newer vaccination was recorded. Reload and check it first."}), 409
        elif reported and action in ('accept_deferral', 'reject_deferral', 'conditional_clearance', 'waive'):
            return jsonify({"error": "A vaccination is recorded on this case. Certify it, or say why not."}), 409

        vet_id = g.current_user['id']
        today = datetime.date.today()

        if action == 'claim':
            c.execute("UPDATE compliance_cases SET vet_id=%s WHERE id=%s", (vet_id, case_id))
            _log_action(c, case_id, 'escalated', vet_id, 'Veterinarian', notes or 'Vet took over follow-up.')

        elif action == 'certify':
            if not notes:
                return jsonify({"error": "Write how you checked the vaccination, e.g. the batch number or a farm visit"}), 400
            due, latest = _still_due(c, [case['animal_id']])
            which = (case['animal_id'], case['vaccine_name'])
            if latest.get(which) != case['vaccinated_event_id']:
                return jsonify({"error": "This is no longer the animal's newest record for this vaccine. The vaccination needs recording again."}), 409
            if which in due:
                return jsonify({"error": "The next dose is now overdue too, so this can't be certified. The animal needs vaccinating again."}), 409
            c.execute("""UPDATE compliance_cases
                            SET stage='resolved', trade_locked=FALSE, vet_id=%s, stage_due=NULL, deferred_until=NULL,
                                resolved_at=NOW(), resolved_event_id=vaccinated_event_id, vaccinated_event_id=NULL
                          WHERE id=%s""", (vet_id, case_id))
            _log_action(c, case_id, 'certified', vet_id, 'Veterinarian', notes)
            _log_action(c, case_id, 'unlocked', vet_id, 'Veterinarian', 'Trade lockout lifted: a vet certified the vaccination.')
            create_notification(c, case['owner_id'], 'compliance', 'Vaccination certified',
                                f"A vet certified the {case['vaccine_name']}. This block on selling the animal is lifted.",
                                related_user_id=vet_id, animal_id=case['animal_id'])

        elif action == 'refuse_record':
            if not notes:
                return jsonify({"error": "Say why the vaccination can't be certified. The farmer will see it."}), 400
            c.execute("UPDATE health_events SET refused_at=NOW() WHERE id=%s", (case['vaccinated_event_id'],))
            # A record that proved wrong also ends an earlier permission to sell.
            c.execute("UPDATE compliance_cases SET vaccinated_event_id=NULL, conditional_clearance=FALSE, vet_id=%s WHERE id=%s", (vet_id, case_id))
            c.execute("UPDATE marketplace_listings SET status='pending_clearance' WHERE animal_id=%s AND status='available'", (case['animal_id'],))
            _log_action(c, case_id, 'not_certified', vet_id, 'Veterinarian', notes)
            create_notification(c, case['owner_id'], 'compliance', 'Vaccination not certified',
                                f"{case['vaccine_name']}: {notes}"[:400], related_user_id=vet_id, animal_id=case['animal_id'])

        elif action == 'issue_notice':
            if case['stage'] not in ('reminder', 'vet_followup', 'deferred'):
                return jsonify({"error": "A notice only applies to a case still awaiting compliance"}), 400
            if not notes:
                return jsonify({"error": "A formal notice must say what was found on follow-up"}), 400
            c.execute("""UPDATE compliance_cases
                            SET stage='notice', vet_id=%s,
                                stage_due=DATE_ADD(CURDATE(), INTERVAL %s DAY)
                          WHERE id=%s""", (vet_id, protocols.GRACE_DAYS['notice'], case_id))
            _log_action(c, case_id, 'notice_issued', vet_id, 'Veterinarian', notes)

        elif action == 'apply_lockout':
            # Guardrails, in order: only after a notice, only after that
            # notice's grace period has actually run, and never over an
            # unresolved blocker. A supply failure is not non-compliance.
            if case['stage'] != 'notice':
                return jsonify({"error": "A lockout can only follow a formal notice the farmer did not act on"}), 400
            if case['stage_due'] and case['stage_due'] > today:
                return jsonify({"error": f"The notice grace period runs until {case['stage_due']}. "
                                         f"The farmer still has time to comply."}), 400
            if case['blocker_reason'] and not d.get('blocker_reviewed'):
                return jsonify({"error": "This farmer reported a blocker that is still open. "
                                         "Resolve or reject it before locking the animal out of trade."}), 400
            if not notes:
                return jsonify({"error": "Record why the lockout is justified — the farmer can dispute it"}), 400
            c.execute("""UPDATE compliance_cases
                            SET stage='penalty', trade_locked=TRUE, conditional_clearance=FALSE, vet_id=%s, stage_due=NULL
                          WHERE id=%s""", (vet_id, case_id))
            _log_action(c, case_id, 'locked', vet_id, 'Veterinarian', notes)
            # Pull any live listing for this animal back off the market.
            c.execute("""UPDATE marketplace_listings SET status='pending_clearance'
                          WHERE animal_id=%s AND status='available'""", (case['animal_id'],))

        elif action == 'accept_deferral':
            if not case['blocker_reason']:
                return jsonify({"error": "No blocker has been reported on this case"}), 400
            if not notes:
                return jsonify({"error": "Record why this pause is accepted"}), 400
            days = int(d.get('days') or protocols.DEFER_DAYS.get(case['blocker_reason'], 30))
            c.execute("""UPDATE compliance_cases
                            SET stage='deferred', trade_locked=FALSE, conditional_clearance=FALSE, vet_id=%s,
                                deferred_until=DATE_ADD(CURDATE(), INTERVAL %s DAY), stage_due=NULL
                          WHERE id=%s""", (vet_id, days, case_id))
            _log_action(c, case_id, 'defer_accepted', vet_id, 'Veterinarian', notes)
            if case['trade_locked']:
                _log_action(c, case_id, 'unlocked', vet_id, 'Veterinarian', 'Lockout lifted with the deferral.')

        elif action == 'reject_deferral':
            if not notes:
                return jsonify({"error": "Say why the reported blocker was not accepted"}), 400
            c.execute("""UPDATE compliance_cases
                            SET stage=IF(trade_locked, 'penalty', 'vet_followup'), vet_id=%s, blocker_reason=NULL,
                                deferred_until=NULL,
                                stage_due=IF(trade_locked, NULL, DATE_ADD(CURDATE(), INTERVAL %s DAY))
                          WHERE id=%s""", (vet_id, protocols.GRACE_DAYS['vet_followup'], case_id))
            _log_action(c, case_id, 'defer_rejected', vet_id, 'Veterinarian', notes)

        elif action == 'conditional_clearance':
            # Lets a farmer sell a locked animal on condition it is vaccinated
            # at the point of sale — the cash-flow release valve that keeps the
            # lockout from being ruinous for someone with one beast to sell.
            if not notes:
                return jsonify({"error": "Record the condition attached to this clearance"}), 400
            if not case['trade_locked']:
                return jsonify({"error": "This animal isn't blocked from sale"}), 409
            import herd as _herd
            try:
                until = datetime.date.fromisoformat(str(d.get('until') or '')[:10])
            except ValueError:
                return jsonify({"error": "Choose the date this permission must be reviewed"}), 400
            if until < _herd.today():
                return jsonify({"error": "The review date has already passed"}), 400
            latest = latest_permission_day()
            if latest and until > latest:
                return jsonify({"error": f"The review date can't be later than {latest.strftime('%d %b %Y')}. Look at the animal again to give a new permission."}), 400
            c.execute("SELECT id FROM marketplace_listings WHERE animal_id=%s AND status IN ('available','pending_clearance') ORDER BY id DESC LIMIT 1", (case['animal_id'],))
            live = c.fetchone()
            c.execute("""UPDATE compliance_cases SET conditional_clearance=TRUE, conditional_until=%s, conditional_listing_id=%s, vet_id=%s
                          WHERE id=%s""", (until, live and live['id'], vet_id, case_id))
            _log_action(c, case_id, 'conditional_clearance', vet_id, 'Veterinarian', f"Until {until.strftime('%d %b %Y')}. {notes}"[:400])
            create_notification(c, case['owner_id'], 'compliance', 'A vet allowed one sale',
                                f"One Marketplace sale until {until.strftime('%d %b %Y')}. {notes}"[:400], related_user_id=vet_id, animal_id=case['animal_id'])

        elif action == 'revoke_clearance':
            if not notes:
                return jsonify({"error": "Say why the permission to sell is ending. The farmer will see it."}), 400
            if not case['conditional_clearance']:
                return jsonify({"error": "There is no permission to sell on this case"}), 409
            c.execute("UPDATE compliance_cases SET conditional_clearance=FALSE, vet_id=%s WHERE id=%s", (vet_id, case_id))
            c.execute("UPDATE marketplace_listings SET status='pending_clearance' WHERE animal_id=%s AND status='available'", (case['animal_id'],))
            _log_action(c, case_id, 'clearance_revoked', vet_id, 'Veterinarian', notes)
            create_notification(c, case['owner_id'], 'compliance', 'Permission to sell ended', notes[:400], related_user_id=vet_id, animal_id=case['animal_id'])

        elif action == 'waive':
            if not notes:
                return jsonify({"error": "Record why this requirement does not apply"}), 400
            c.execute("""UPDATE compliance_cases
                            SET stage='waived', trade_locked=FALSE, vet_id=%s,
                                resolved_at=NOW(), stage_due=NULL, vaccinated_event_id=NULL
                          WHERE id=%s""", (vet_id, case_id))
            _log_action(c, case_id, 'waived', vet_id, 'Veterinarian', notes)

        if lifts and action not in ('refuse_record', 'revoke_clearance'):
            _relist_after_unlock(c, case['animal_id'])
        db.commit()
        c.execute(_case_row_sql() + " WHERE cc.id = %s", (case_id,))
        return jsonify({"case": c.fetchone(), "message": "Case updated ✅"})
    finally:
        db.close()


@app.route('/compliance/summary', methods=['GET'])
@require_auth
def compliance_summary():
    """Counts for the dashboard cards, without shipping every case row."""
    role = g.current_user['role']
    db = get_db()
    try:
        if role == 'Farmer':
            sync_compliance(db, owner_id=g.current_user['id'])
            where, params = "cc.owner_id = %s", [g.current_user['id']]
        elif role in ('Veterinarian', 'Police', 'Admin'):
            sync_compliance(db, province=g.current_user.get('province'))
            where, params = "cc.province = %s", [g.current_user.get('province')]
            if role == 'Police':
                w, wa = officers.world(g.current_user)
                where += f" AND cc.owner_id IN (SELECT u.id FROM users u WHERE {w})"; params += wa
        else:
            return jsonify({"error": "Not authorized"}), 403
        c = db.cursor()
        c.execute(f"""SELECT cc.stage, COUNT(*) AS n FROM compliance_cases cc
                       WHERE {where} GROUP BY cc.stage""", params)
        by_stage = {r['stage']: r['n'] for r in c.fetchall()}
        c.execute(f"""SELECT COUNT(*) AS n FROM compliance_cases cc
                       WHERE {where} AND cc.trade_locked = TRUE
                         AND (cc.conditional_clearance = FALSE OR cc.conditional_until IS NULL OR cc.conditional_until < CURDATE())""", params)
        locked = c.fetchone()['n']
        return jsonify({
            "by_stage": by_stage,
            "open": sum(v for k, v in by_stage.items() if k not in ('resolved', 'waived')),
            "trade_locked": locked,
        })
    finally:
        db.close()


# ── ANIMAL LIFECYCLE TIMELINE ─────────────────────────────────
# One animal's whole recorded life in date order: born, registered here,
# every vaccination and treatment, illnesses picked up by diagnosis or by a
# fever alert on the collar, feed rations planned, weights taken, compliance
# steps, and finally its passage through the market.
#
# The data already existed — it was just scattered across eight tables and
# only ever surfaced as a flat list of health events, so nobody could see an
# animal's history as a history.

def _iso(v):
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.isoformat(sep=' ', timespec='seconds')
    return str(v)


def _classify_health_event(event_type):
    """Sorts a health_events row into a lane the timeline can filter on.

    event_type is free text written by whatever screen logged it, so this
    reads the prefixes those screens actually use rather than assuming a
    clean taxonomy: 'Diagnostic: FMD' from Disease Detection, vaccine names
    straight out of HEALTH_PROTOCOLS, and dosage entries from the calculator.
    """
    t = (event_type or '').lower()
    if t.startswith('diagnostic') or 'illness' in t or 'symptom' in t:
        return 'illness'
    if 'vaccine' in t or 'vaccination' in t or t.startswith(('brucellosis', 'anthrax', 'lumpy',
                                                             'fmd', 'cbpp', 'blue tongue',
                                                             'pulpy kidney', 'pasteurella',
                                                             'foot rot', 'swine fever')):
        return 'vaccine'
    if 'dip' in t or 'tick' in t:
        return 'dipping'
    if 'deworm' in t or 'dose' in t or 'treatment' in t or 'injection' in t:
        return 'treatment'
    if 'birth' in t or 'calv' in t or 'pregnan' in t or 'gestation' in t:
        return 'breeding'
    return 'other'


@app.route('/animals/<int:animal_id>/timeline', methods=['GET'])
@require_auth
def animal_timeline(animal_id):
    db = get_db()
    try:
        c = db.cursor()
        c.execute("""SELECT a.*, u.full_name AS owner_name
                       FROM animals a JOIN users u ON a.owner_id = u.id
                      WHERE a.id = %s""", (animal_id,))
        animal = c.fetchone()
        if not animal:
            return jsonify({"error": "Animal not found"}), 404
        if (g.current_user['role'] not in ('Veterinarian', 'Police', 'Admin')
                and animal['owner_id'] != g.current_user['id']):
            return jsonify({"error": "Not authorized to view this animal's record"}), 403

        ev = []

        def add(at, kind, title, detail='', actor=None, meta=None):
            if not at:
                return
            ev.append({"at": _iso(at), "kind": kind, "title": title,
                       "detail": detail, "actor": actor, "meta": meta or {}})

        # ── Origin ──
        add(animal['birth_date'], 'birth', 'Born',
            f"{animal['breed'] or animal['species']}"
            + (f" · birth weight {animal['birth_weight']}kg" if animal['birth_weight'] else ''))
        add(animal['created_at'], 'registration', 'Registered on PFUMA/INOTHO',
            f"Digital identity created"
            + (f" · ear tag {animal['tag_id']}" if animal['tag_id'] else '')
            + (f" · brand {animal['brand_id']}" if animal['brand_id'] else ''),
            actor=animal['owner_name'])

        # ── Health events (vaccines, treatments, diagnoses) ──
        c.execute("""SELECT he.*, u.full_name AS actor_name, u.role AS actor_role
                       FROM health_events he
                       LEFT JOIN users u ON he.performed_by = u.id
                      WHERE he.animal_id = %s""", (animal_id,))
        for e in c.fetchall():
            kind = _classify_health_event(e['event_type'])
            detail = e['notes'] or ''
            if e['next_due_date']:
                detail = (detail + ' · ' if detail else '') + f"next due {e['next_due_date']}"
            add(e['event_date'], kind, e['event_type'], detail,
                actor=e['actor_name'], meta={"role": e['actor_role'], "event_id": e['id']})

        # ── Weight ──
        c.execute("""SELECT month_label, weight_kg, recorded_at FROM weight_history
                      WHERE animal_id = %s ORDER BY id""", (animal_id,))
        for w in c.fetchall():
            add(w['recorded_at'], 'weight', f"Weight recorded — {w['weight_kg']}kg",
                f"Logged as {w['month_label']}" if w['month_label'] else '')

        # ── Nutrition ──
        c.execute("""SELECT fp.*, u.full_name AS actor_name FROM feeding_plans fp
                       LEFT JOIN users u ON fp.owner_id = u.id
                      WHERE fp.animal_id = %s""", (animal_id,))
        for p in c.fetchall():
            try:
                items = json.loads(p['items']) if isinstance(p['items'], str) else (p['items'] or [])
            except (ValueError, TypeError):
                items = []
            feeds = ', '.join(i.get('name', '') for i in items if i.get('name'))
            add(p['created_at'], 'feed', 'Feed ration planned',
                f"{feeds or 'Ration'} · {p['total_protein_g']}g protein, "
                f"{p['total_energy_mj']}MJ ({p['protein_status']}/{p['energy_status']})"
                + (f" · ${p['total_cost_usd']}" if p['total_cost_usd'] else ''),
                actor=p['actor_name'],
                meta={"protein_status": p['protein_status'], "energy_status": p['energy_status']})

        # ── Sensor alerts — an unexpected illness the collar caught first ──
        c.execute("""SELECT r.temp_c, r.heart_rate, r.fever_alert, r.theft_alert, r.received_at
                       FROM iot_readings r JOIN iot_devices d ON r.device_id = d.id
                      WHERE d.animal_id = %s AND (r.fever_alert = TRUE OR r.theft_alert = TRUE)
                      ORDER BY r.received_at DESC LIMIT 50""", (animal_id,))
        for r in c.fetchall():
            if r['fever_alert']:
                add(r['received_at'], 'illness', 'Fever alert from collar',
                    f"{r['temp_c']}°C, heart rate {r['heart_rate']}bpm — flagged by the IoT sensor")
            if r['theft_alert']:
                add(r['received_at'], 'alert', 'Geofence breach alert',
                    'Collar reported the animal outside its grazing zone')

        # ── Vet consultations ──
        c.execute("""SELECT vc.*, u.full_name AS vet_name FROM vet_cases vc
                       LEFT JOIN users u ON vc.vet_id = u.id
                      WHERE vc.animal_id = %s""", (animal_id,))
        for vcase in c.fetchall():
            add(vcase['created_at'], 'vet',
                f"Vet case opened — {vcase['subject']}",
                f"{vcase['category']} · {vcase['priority']} · {vcase['status']}",
                actor=vcase['vet_name'])

        # ── Compliance ──
        c.execute("""SELECT ca.*, cc.vaccine_name, u.full_name AS actor_name
                       FROM compliance_actions ca
                       JOIN compliance_cases cc ON ca.case_id = cc.id
                       LEFT JOIN users u ON ca.actor_id = u.id
                      WHERE cc.animal_id = %s ORDER BY ca.created_at""", (animal_id,))
        compliance_labels = {
            'opened': 'Vaccination overdue',
            'reminded': 'Reminder sent',
            'escalated': 'Raised for vet follow-up',
            'notice_issued': 'Formal notice issued',
            'deferred': 'Farmer reported a blocker',
            'defer_accepted': 'Blocker accepted — clock paused',
            'defer_rejected': 'Blocker not accepted',
            'locked': 'Trade lockout applied',
            'unlocked': 'Trade lockout lifted',
            'conditional_clearance': 'Conditional sale clearance granted',
            'clearance_revoked': 'Conditional sale clearance ended by the vet',
            'resolved': 'Vaccination logged — case closed',
            'waived': 'Requirement waived',
            'vaccinated': 'Vaccination recorded, waiting for a vet to certify',
            'certified': 'Vaccination certified by a vet',
            'not_certified': 'Vaccination not certified',
        }
        for a in c.fetchall():
            add(a['created_at'], 'compliance',
                f"{compliance_labels.get(a['action'], a['action'])} — {a['vaccine_name']}",
                a['notes'] or '', actor=a['actor_name'] or 'PFUMA/INOTHO (automatic)')

        # ── Market ──
        c.execute("""SELECT * FROM marketplace_listings WHERE animal_id = %s""", (animal_id,))
        for l in c.fetchall():
            add(l['created_at'], 'trade', 'Listed on the marketplace',
                f"{l['product_name']} · ${l['price']} · {l['status']}")
            add(l['sold_at'], 'trade', 'Sold', f"{l['product_name']} · ${l['price']}")

        c.execute("""SELECT sc.*, u.full_name AS officer_name FROM sale_clearances sc
                       LEFT JOIN users u ON sc.officer_id = u.id
                      WHERE sc.animal_id = %s""", (animal_id,))
        for sc in c.fetchall():
            add(sc['created_at'], 'trade', 'Sale clearance requested',
                'Submitted to police for ownership and brand verification')
            if sc['resolved_at']:
                add(sc['resolved_at'], 'trade',
                    f"Sale clearance {sc['status']}",
                    (sc['notes'] or '') + (f" · permit {sc['movement_permit_number']}"
                                           if sc['movement_permit_number'] else ''),
                    actor=sc['officer_name'])

        ev.sort(key=lambda x: x['at'], reverse=True)
        return jsonify({
            "animal": {
                "id": animal['id'], "name": animal['name'], "species": animal['species'],
                "breed": animal['breed'], "tag_id": animal['tag_id'],
                "birth_date": _iso(animal['birth_date']),
                "registered_at": _iso(animal['created_at']),
                "owner_name": animal['owner_name'],
            },
            "events": ev,
        })
    finally:
        db.close()


# ── MEDICINE INVENTORY ────────────────────────────────────────
@app.route('/inventory/<int:owner_id>', methods=['GET'])
@require_auth
def get_inventory(owner_id):
    requester = g.current_user
    if requester['id'] != owner_id:
        if requester['role'] != 'Veterinarian':
            return jsonify({"error": "Not authorized to view this medicine cabinet"}), 403
        if not is_national_officer(requester):
            db = get_db(); c = db.cursor()
            c.execute("SELECT province FROM users WHERE id=%s", (owner_id,))
            owner = c.fetchone()
            db.close()
            if not owner or owner['province'] != officer_region(requester):
                return jsonify({"error": "Not authorized to view this medicine cabinet"}), 403
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM medicine_inventory WHERE owner_id = %s", (owner_id,))
    items = c.fetchall()
    db.close()
    return jsonify(items)


# ── MEDICATION RECOMMENDATIONS ──────────────────────────────────
# The clinical direction runs vet → farmer: a Veterinarian recommends a
# medicine/dose for a specific animal, and the farmer administers it from
# their own cabinet against that recommendation — replacing the earlier
# calculator where a farmer picked any medicine and dosed themselves with
# no vet involved at all.
@app.route('/medication-recommendations', methods=['POST'])
@require_auth
@require_role('Veterinarian')
@require_verified
def create_medication_recommendation():
    d = request.json or {}
    animal_id = d.get('animal_id')
    medicine_name = (d.get('medicine_name') or '').strip()
    dose_ml = d.get('dose_ml')
    if not animal_id or not medicine_name or dose_ml in (None, ''):
        return jsonify({"error": "animal_id, medicine_name, and dose_ml are required"}), 400
    try:
        dose_ml = float(dose_ml)
    except (TypeError, ValueError):
        return jsonify({"error": "dose_ml must be a number"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404

    c.execute("""
        INSERT INTO medication_recommendations
            (animal_id, farmer_id, vet_id, medicine_name, dose_ml, frequency, notes)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
    """, (animal_id, animal['owner_id'], g.current_user['id'], medicine_name, dose_ml,
          d.get('frequency', ''), d.get('notes', '')))
    rec_id = c.lastrowid

    c.execute("SELECT name FROM animals WHERE id=%s", (animal_id,))
    animal_name = (c.fetchone() or {}).get('name', 'your animal')
    create_notification(
        c, animal['owner_id'], 'med_recommendation',
        f"Vet recommendation for {animal_name}",
        f"{g.current_user['full_name']} recommended {medicine_name} ({dose_ml}ml) for {animal_name}.",
        related_user_id=g.current_user['id'], animal_id=animal_id,
    )

    db.commit()
    db.close()
    return jsonify({"id": rec_id, "message": "Recommendation sent to the farmer ✅"}), 201


@app.route('/medication-recommendations', methods=['GET'])
@require_auth
def get_medication_recommendations():
    """Farmers see recommendations for their own animals (optionally
    filtered to one via ?animal_id=); vets see the ones they personally
    made; Police get none of this — not their concern."""
    requester = g.current_user
    animal_id = request.args.get('animal_id')
    db = get_db()
    c = db.cursor()
    sql = """
        SELECT mr.*, a.name AS animal_name, v.full_name AS vet_name, f.full_name AS farmer_name
        FROM medication_recommendations mr
        JOIN animals a ON mr.animal_id = a.id
        JOIN users v   ON mr.vet_id = v.id
        JOIN users f   ON mr.farmer_id = f.id
        WHERE 1=1
    """
    params = []
    if requester['role'] == 'Veterinarian':
        sql += " AND mr.vet_id = %s"; params.append(requester['id'])
    else:
        sql += " AND mr.farmer_id = %s"; params.append(requester['id'])
    if animal_id:
        sql += " AND mr.animal_id = %s"; params.append(animal_id)
    sql += " ORDER BY mr.created_at DESC"
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/medication-recommendations/<int:rec_id>/administer', methods=['PATCH'])
@require_auth
def administer_medication_recommendation(rec_id):
    """Farmer marks a recommendation administered — deducts the
    recommended dose from their cabinet and logs it to the animal's health
    record, same real effects the old self-serve calculator had, just
    triggered by the vet's dose instead of the farmer's own pick."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM medication_recommendations WHERE id=%s", (rec_id,))
    rec = c.fetchone()
    if not rec:
        db.close(); return jsonify({"error": "Recommendation not found"}), 404
    if rec['farmer_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the farmer this was recommended to can administer it"}), 403
    if rec['status'] != 'pending':
        db.close(); return jsonify({"error": "This recommendation is no longer pending"}), 409

    c.execute("SELECT id, stock FROM medicine_inventory WHERE owner_id=%s AND medicine_name=%s",
               (g.current_user['id'], rec['medicine_name']))
    item = c.fetchone()
    if not item:
        db.close(); return jsonify({"error": f"{rec['medicine_name']} is not in your Medicine Cabinet"}), 409
    if float(item['stock']) < float(rec['dose_ml']):
        db.close(); return jsonify({"error": f"Insufficient stock — only {float(item['stock']):.1f}ml left"}), 409

    c.execute("UPDATE medicine_inventory SET stock = stock - %s WHERE id = %s", (rec['dose_ml'], item['id']))
    c.execute("UPDATE medication_recommendations SET status='administered', administered_at=NOW() WHERE id=%s", (rec_id,))

    c.execute("SELECT name FROM animals WHERE id=%s", (rec['animal_id'],))
    animal_name = (c.fetchone() or {}).get('name', '')
    c.execute("""
        INSERT INTO health_events (animal_id, animal_name, event_type, notes, performed_by)
        VALUES (%s,%s,%s,%s,%s)
    """, (rec['animal_id'], animal_name, f"Treatment: {rec['medicine_name']}",
          f"{rec['dose_ml']}ml administered per vet recommendation #{rec_id}", g.current_user['id']))

    db.commit()
    db.close()
    return jsonify({"message": f"{rec['dose_ml']}ml of {rec['medicine_name']} administered ✅"})


# ── MARKETPLACE ───────────────────────────────────────────────
def _lp_visible():
    import listing_photos as _lp
    return _lp.VISIBLE_SQL


def _lp_annotate(c, listings):
    import listing_photos as _lp
    _lp.annotate(c, listings)


def _attach_listing_photos(c, listings):
    """Fills in `photo_url` (single, for old clients) and `photos` (the
    full gallery, for new ones) on each listing in place.

    A livestock listing's photo used to come only from an optional upload
    made at listing-creation time — decoupled from the animal's own
    registration photo, so a seller who registered their animal with a
    picture (the common case) but skipped the separate listing-photo
    upload (also common, since it was marked optional) ended up with a
    listing that showed no picture at all on the marketplace, even though
    a picture of that exact animal existed in the database the whole time.
    For an animal-linked listing, the animal's photo gallery is now the
    source of truth; an explicitly-uploaded listing photo is prepended
    ahead of it rather than discarded."""
    for l in listings:
        if l.get('animal_id'):
            c.execute("SELECT image_url FROM animals WHERE id=%s", (l['animal_id'],))
            animal = c.fetchone() or {}
            gallery = animal_photo_urls(c, animal, animal_id=l['animal_id'])
            if l.get('photo_url'):
                # The listing's cover leads (for a refreshed listing it's the newest photo).
                gallery = [l['photo_url']] + [u for u in gallery if u != l['photo_url']]
            l['photos'] = gallery
            if not l.get('photo_url') and gallery:
                l['photo_url'] = gallery[0]
        else:
            l['photos'] = [l['photo_url']] if l.get('photo_url') else []


@app.route('/listings', methods=['GET'])
@require_auth
def get_listings():
    db = get_db()
    c = db.cursor()
    category = request.args.get('category')
    q = request.args.get('q', '')
    # No seller phone here — this is the public browse feed, open to every
    # authenticated account regardless of verification status. A direct
    # number only becomes visible once there's a real relationship: to the
    # seller themself (get_my_listings), to a bidder (get_bids), or after a
    # sale (accept_bid's notification / get_my_purchases). Contact before
    # that goes through the in-app Messenger.
    sql = """
        SELECT ml.*, u.full_name as seller_name, u.province as seller_province
        FROM marketplace_listings ml JOIN users u ON ml.user_id = u.id
        WHERE ml.status = 'available' AND """ + _lp_visible() + """
    """
    w, params = officers.world(g.current_user)
    sql += f" AND {w}"
    if category:
        sql += " AND ml.category = %s"; params.append(category)
    if q:
        sql += " AND ml.product_name LIKE %s"; params.append(f'%{q}%')
    sql += " ORDER BY ml.created_at DESC"
    c.execute(sql, params)
    listings = c.fetchall()
    _attach_listing_photos(c, listings)
    _lp_annotate(c, listings)
    ratings = rating_summaries(c, [l['user_id'] for l in listings])
    for l in listings:
        l['seller_rating'] = ratings.get(l['user_id'])
    db.close()
    return jsonify(listings)


@app.route('/listings/mine', methods=['GET'])
@require_auth
def get_my_listings():
    """A seller's own listings at every stage of the lifecycle — pending
    clearance, live, sold, withdrawn — not just the 'available' ones the
    public marketplace shows. Lets a seller manage what they've posted
    without hunting for it inside the public feed."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT ml.*, u.full_name as seller_name, u.phone, u.province as seller_province
        FROM marketplace_listings ml JOIN users u ON ml.user_id = u.id
        WHERE ml.user_id = %s
        ORDER BY ml.created_at DESC
    """, (g.current_user['id'],))
    listings = c.fetchall()
    _attach_listing_photos(c, listings)
    _lp_annotate(c, listings)
    db.close()
    return jsonify(listings)


# ── ANIMAL TRANSFERS (off-platform sales) ───────────────────────
# A sale that happens outside the Marketplace bid/accept flow — cash sale to
# a neighbor, say. Same ownership-transfer mechanics as accept_bid, just
# triggered by a shared code instead of a listing.
TRANSFER_CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # no 0/O/1/I — read aloud/over WhatsApp
TRANSFER_CODE_LENGTH = 6
TRANSFER_EXPIRY_DAYS = 7


def _active_marketplace_listing(c, animal_id):
    c.execute("""SELECT id FROM marketplace_listings
                  WHERE animal_id=%s AND status IN ('pending_clearance','available') LIMIT 1""", (animal_id,))
    return c.fetchone()


@app.route('/animals/<int:animal_id>/transfer', methods=['POST'])
@require_auth
@require_verified
def create_animal_transfer(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only transfer your own animals"}), 403
    block = animal_trade_block(c, animal_id, transfer=True)
    if block:
        db.close(); return jsonify({"error": block, "trade_locked": True}), 409
    if _active_marketplace_listing(c, animal_id):
        db.close(); return jsonify({"error": "This animal has an active Marketplace listing — withdraw it before transferring off-platform."}), 409

    # Reuse an existing pending code instead of stacking duplicates.
    c.execute("SELECT transfer_code, expires_at FROM animal_transfers WHERE animal_id=%s AND status='pending'", (animal_id,))
    existing = c.fetchone()
    if existing:
        db.close(); return jsonify({"transfer_code": existing['transfer_code'], "expires_at": str(existing['expires_at'])})

    code = ''.join(secrets.choice(TRANSFER_CODE_ALPHABET) for _ in range(TRANSFER_CODE_LENGTH))
    c.execute("""
        INSERT INTO animal_transfers (animal_id, from_owner_id, transfer_code, expires_at)
        VALUES (%s,%s,%s, DATE_ADD(NOW(), INTERVAL %s DAY))
    """, (animal_id, g.current_user['id'], code, TRANSFER_EXPIRY_DAYS))
    db.commit()
    c.execute("SELECT expires_at FROM animal_transfers WHERE transfer_code=%s", (code,))
    expires_at = c.fetchone()['expires_at']
    db.close()
    return jsonify({"transfer_code": code, "expires_at": str(expires_at)}), 201


@app.route('/animals/<int:animal_id>/transfer', methods=['GET'])
@require_auth
def get_animal_transfer(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal or animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Not found"}), 404
    c.execute("SELECT transfer_code, expires_at, created_at FROM animal_transfers WHERE animal_id=%s AND status='pending'", (animal_id,))
    row = c.fetchone()
    db.close()
    return jsonify(row or None)


@app.route('/animals/<int:animal_id>/transfer', methods=['DELETE'])
@require_auth
def cancel_animal_transfer(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal or animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Not found"}), 404
    c.execute("UPDATE animal_transfers SET status='cancelled' WHERE animal_id=%s AND status='pending'", (animal_id,))
    db.commit()
    db.close()
    return jsonify({"message": "Transfer code cancelled"})


@app.route('/transfers/claim', methods=['POST'])
@require_auth
@require_verified
def claim_animal_transfer():
    d = request.json or {}
    code = (d.get('transfer_code') or '').strip().upper()
    if not code:
        return jsonify({"error": "transfer_code is required"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT at.id, at.animal_id, at.from_owner_id, at.expires_at, a.name AS animal_name,
               a.species, a.breed, u.full_name AS seller_name
        FROM animal_transfers at
        JOIN animals a ON at.animal_id = a.id
        JOIN users u ON at.from_owner_id = u.id
        WHERE at.transfer_code=%s AND at.status='pending'
    """, (code,))
    transfer = c.fetchone()
    if not transfer:
        db.close(); return jsonify({"error": "Invalid or already-used transfer code"}), 404
    if transfer['expires_at'] < datetime.datetime.utcnow():
        c.execute("UPDATE animal_transfers SET status='cancelled' WHERE id=%s", (transfer['id'],))
        db.commit(); db.close()
        return jsonify({"error": "This transfer code has expired — ask the seller for a new one"}), 410
    if transfer['from_owner_id'] == g.current_user['id']:
        db.close(); return jsonify({"error": "You can't claim your own animal"}), 400
    # The code may be days old: check everything again, with the animal locked.
    animal = lock_animal(db, c, transfer['animal_id'])
    c.execute("SELECT status FROM animal_transfers WHERE id=%s FOR UPDATE", (transfer['id'],))
    if (c.fetchone() or {}).get('status') != 'pending' or not animal or animal['owner_id'] != transfer['from_owner_id']:
        db.close(); return jsonify({"error": "Invalid or already-used transfer code"}), 404
    block = animal_trade_block(c, transfer['animal_id'], transfer=True)
    if block:
        db.close(); return jsonify({"error": block, "trade_locked": True}), 409
    if _active_marketplace_listing(c, transfer['animal_id']):
        db.close(); return jsonify({"error": "The seller has listed this animal on the Marketplace. They must withdraw the listing first."}), 409

    c.execute("UPDATE animal_transfers SET status='claimed', claimed_by=%s, claimed_at=NOW() WHERE id=%s",
              (g.current_user['id'], transfer['id']))
    move_animal(c, transfer['animal_id'], g.current_user['id'])
    create_notification(
        c, transfer['from_owner_id'], 'transfer_claimed',
        f"{transfer['animal_name']} transferred",
        f"{g.current_user['full_name']} claimed {transfer['animal_name']} using your transfer code.",
        related_user_id=g.current_user['id'], animal_id=transfer['animal_id'],
    )
    db.commit()
    db.close()
    return jsonify({
        "message": f"{transfer['animal_name']} is now yours — its full health history transferred with it.",
        "animal_id": transfer['animal_id'], "animal_name": transfer['animal_name'],
        "species": transfer['species'], "breed": transfer['breed'], "seller_name": transfer['seller_name'],
    })


@app.route('/transfers', methods=['GET'])
@require_auth
@require_role('Police')
@require_verified
def list_animal_transfers():
    """Oversight visibility, not a blocking gate — an off-platform transfer
    completes without any police review (there's no listing to clear), so
    this is the only place an officer can see the pattern at all: who's
    generating codes, who's claiming them, how often. Mirrors the
    sale-clearance queue's shape without being a queue to act on."""
    db = get_db()
    c = db.cursor()
    status = request.args.get('status')
    sql = """
        SELECT at.id, at.transfer_code, at.status, at.created_at, at.expires_at, at.claimed_at,
               a.id AS animal_id, a.name AS animal_name, a.species, a.tag_id, a.brand_id,
               seller.id AS seller_id, seller.full_name AS seller_name, seller.phone AS seller_phone, seller.province AS seller_province,
               buyer.id AS buyer_id, buyer.full_name AS buyer_name, buyer.phone AS buyer_phone
        FROM animal_transfers at
        JOIN animals a ON at.animal_id = a.id
        JOIN users seller ON at.from_owner_id = seller.id
        LEFT JOIN users buyer ON at.claimed_by = buyer.id
        WHERE 1=1
    """
    params = []
    if status:
        sql += " AND at.status = %s"; params.append(status)
    # Both sides must be people this officer may meet. An unclaimed code has no buyer yet.
    (w, wa), (b, ba) = officers.world(g.current_user, 'seller'), officers.world(g.current_user, 'buyer')
    sql += f" AND {w} AND (at.claimed_by IS NULL OR {b}) ORDER BY at.created_at DESC LIMIT 200"; params += wa + ba
    c.execute(sql, params)
    rows = officers.hide_names(c.fetchall(), 'seller_id', 'seller_name', 'seller_phone', 'buyer_id', 'buyer_name', 'buyer_phone', 'transfer_code')
    db.close()
    return jsonify(rows)


@app.route('/listings', methods=['POST'])
@require_auth
@require_role('Farmer', 'Supplier')
@require_verified
def add_listing():
    d = request.form if request.form else (request.json or {})
    photo = request.files.get('photo')
    category = d.get('category', 'livestock')
    animal_id = d.get('animal_id') or None

    # Livestock listings exist to carry a verified digital passport — one
    # without a linked, owned animal record would skip police clearance
    # below entirely (needs_clearance is keyed off animal_id being set),
    # so a real animal_id is mandatory here, not just checked when present.
    if category == 'livestock' and not animal_id:
        return jsonify({"error": "A livestock listing must be linked to one of your registered animals"}), 400

    if not (d.get('product_name') or '').strip() or not d.get('price'):
        return jsonify({"error": "A listing needs a name and a price"}), 400

    # Livestock listings tied to a specific animal must clear police review
    # (ownership/brand papers checked) before they're visible on the marketplace.
    needs_clearance = category == 'livestock' and animal_id
    status = 'pending_clearance' if needs_clearance else 'available'
    if needs_clearance:
        try:
            papers = _leader_attestation(d) + _form392_fields(d)
        except ValueError as e:
            return jsonify({"error": str(e)}), 400

    # The listing, its police clearance and the vet's permission are saved
    # together or not at all, so a refused form can be corrected and sent again.
    db = get_db()
    c = db.cursor()
    clearance_id = None
    try:
        if animal_id:
            animal = lock_animal(db, c, animal_id)
            if not animal or animal['owner_id'] != g.current_user['id']:
                return jsonify({"error": "You can only list your own animals"}), 403
            # An animal under a vaccination trade lockout does not reach the
            # market. This is the whole penalty — there is no fine — and it is
            # scoped to the one animal, so the seller's other stock, feed and
            # produce listings are untouched.
            block = animal_trade_block(c, animal_id, listing_id=0)
            if block:
                return jsonify({"error": block, "trade_locked": True}), 409
            # An animal that's already sold, or already has a listing awaiting
            # clearance / live on the marketplace, must not be listed again —
            # otherwise a sold animal could be re-posted and traded a second time.
            c.execute("""SELECT status FROM marketplace_listings
                          WHERE animal_id=%s AND status IN ('pending_clearance','available','sold')
                          ORDER BY created_at DESC LIMIT 1""", (animal_id,))
            existing = c.fetchone()
            if existing and existing['status'] == 'sold':
                return jsonify({"error": "This animal has already been sold and cannot be listed again."}), 409
            if existing:
                return jsonify({"error": "This animal already has an active marketplace listing."}), 409

        c.execute("""
            INSERT INTO marketplace_listings
                (user_id, animal_id, product_name, category, price, unit, quantity, location, description, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            g.current_user['id'], animal_id, d['product_name'],
            category, d['price'], d.get('unit', 'head'),
            d.get('quantity', 1), d.get('location', ''), d.get('description', ''), status
        ))
        listing_id = c.lastrowid
        if animal_id:      # a vet's permission to sell belongs to the first listing made with it
            c.execute("""UPDATE compliance_cases SET conditional_listing_id=%s
                          WHERE animal_id=%s AND conditional_clearance AND conditional_listing_id IS NULL""", (listing_id, animal_id))
        if needs_clearance:
            c.execute("""
                INSERT INTO sale_clearances
                    (animal_id, listing_id, seller_id, status,
                     leader_clearance, leader_type, leader_name, leader_village,
                     leader_cleared_on, leader_reference, leader_na_reason,
                     livestock_register_no, dip_tank_name, buyer_name, buyer_national_id,
                     buyer_address, buyer_destination, transport_mode, transport_reference,
                     animal_description_note)
                VALUES (%s,%s,%s,'pending',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (animal_id, listing_id, g.current_user['id']) + papers)
            clearance_id = c.lastrowid
        if photo and photo.filename:
            try:
                rel_path = save_photo(photo, 'listings', listing_id)
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
            c.execute("UPDATE marketplace_listings SET photo_url=%s WHERE id=%s", (f"/uploads/{rel_path}", listing_id))
        db.commit()
    finally:
        db.rollback()      # does nothing after the commit
        db.close()
    return jsonify({
        "id": listing_id,
        "status": status,
        "clearance_id": clearance_id,
        "message": "Listing submitted for police clearance ✅" if needs_clearance else "Listing added ✅"
    })


def _leader_attestation(d):
    """Reads the traditional-authority attestation off a request payload.

    In communal areas a Sabuku (village head) or Mambo (chief) clears a sale
    before the police do. They hold no account here — the seller records the
    clearance and the officer verifies it, mirroring the paper process.
    A commercial farm on title deed has no traditional authority, so
    'not_applicable' plus a reason is a valid answer, not a missing one.
    """
    mode = (d.get('leader_clearance') or '').strip() or None
    if mode not in (None, 'attested', 'not_applicable'):
        raise ValueError("leader_clearance must be 'attested' or 'not_applicable'")
    if mode == 'attested':
        if not (d.get('leader_name') or '').strip():
            raise ValueError("Name of the Sabuku or Mambo who cleared the sale is required")
        if (d.get('leader_type') or '') not in ('Sabuku', 'Mambo'):
            raise ValueError("leader_type must be 'Sabuku' or 'Mambo'")
    if mode == 'not_applicable' and not (d.get('leader_na_reason') or '').strip():
        raise ValueError("Give a reason why no traditional clearance applies")
    return (
        mode,
        d.get('leader_type') or None,
        (d.get('leader_name') or '').strip() or None,
        (d.get('leader_village') or '').strip() or None,
        d.get('leader_cleared_on') or None,
        (d.get('leader_reference') or '').strip() or None,
        (d.get('leader_na_reason') or '').strip() or None,
    )


def _form392_fields(d):
    """Optional ZRP Form 392 Part A/B/C fields. All nullable — a buyer isn't
    always known yet when a listing goes up on the open Marketplace, so this
    fills in whatever's known now; PATCH /clearances/<id>/details fills in
    the rest once a buyer is arranged, same as a paper form completed in
    stages in practice."""
    mode = (d.get('transport_mode') or '').strip() or None
    if mode not in (None, 'drover', 'vehicle'):
        raise ValueError("transport_mode must be 'drover' or 'vehicle'")
    return (
        (d.get('livestock_register_no') or '').strip() or None,
        (d.get('dip_tank_name') or '').strip() or None,
        (d.get('buyer_name') or '').strip() or None,
        (d.get('buyer_national_id') or '').strip() or None,
        (d.get('buyer_address') or '').strip() or None,
        (d.get('buyer_destination') or '').strip() or None,
        mode,
        (d.get('transport_reference') or '').strip() or None,
        (d.get('animal_description_note') or '').strip() or None,
    )


# ── SALE CLEARANCES ─────────────────────────────────────────────
@app.route('/clearances', methods=['GET'])
@require_auth
@require_role('Police', 'Veterinarian')
@require_verified
def get_clearances():
    """Police keep nationwide visibility (stock-theft/fraud tracking is
    cross-province by nature, and there's no jurisdiction-assignment
    mechanism to scope them by yet). A Veterinarian, like everywhere else
    they get a province-wide queue (list_compliance_cases,
    get_movement_permit_queue), is scoped to their own province — otherwise
    every verified vet nationwide could pull every seller's national ID
    number and home address, not just the ones near enough to plausibly
    witness."""
    db = get_db()
    c = db.cursor()
    status = request.args.get('status')
    sql = """
        SELECT sc.*, a.name AS animal_name, a.species, a.tag_id, a.brand_id, a.image_url AS animal_image_url,
               ml.product_name, u.full_name AS seller_name, u.phone AS seller_phone,
               u.national_id_number AS seller_national_id, u.address AS seller_address, u.district,
               vo.full_name AS vet_officer_name
        FROM sale_clearances sc
        JOIN animals a ON sc.animal_id = a.id
        JOIN users u   ON sc.seller_id = u.id
        LEFT JOIN marketplace_listings ml ON sc.listing_id = ml.id
        LEFT JOIN users vo ON sc.vet_officer_id = vo.id
        WHERE 1=1
    """
    params = []
    if g.current_user['role'] == 'Veterinarian':
        sql += " AND u.province = %s"; params.append(g.current_user.get('province'))
    if status:
        sql += " AND sc.status = %s"; params.append(status)
    for part, args in (officers.world(g.current_user), officers.area(c)):
        sql += f" AND {part}"; params += args
    sql += " ORDER BY sc.created_at ASC"
    c.execute(sql, params)
    rows = officers.hide_names(c.fetchall(), 'seller_id', 'seller_name', 'seller_phone', 'seller_national_id', 'seller_address', 'buyer_name',
                               'buyer_national_id', 'buyer_address', 'leader_name', 'leader_village', 'buyer_destination', 'livestock_register_no', 'leader_reference', 'leader_na_reason', 'notes', 'transport_reference', 'animal_description_note',
                               'leader_document_path', 'seller_signature_path', 'buyer_signature_path', 'vet_officer_signature_path',
                               'officer_signature_path', 'officer_photo_path')
    db.close()
    return jsonify(rows)


@app.route('/clearances', methods=['POST'])
@require_auth
def create_clearance():
    d = request.json
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (d['animal_id'],))
    animal = c.fetchone()
    if not animal or animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only request clearance for your own animals"}), 403
    import theft as _theft
    stolen = _theft.stolen(c, d['animal_id'])
    if stolen:
        db.close(); return jsonify({"error": stolen}), 409
    if d.get('listing_id'):   # clearing one animal must not put another one on sale
        c.execute("SELECT 1 FROM marketplace_listings WHERE id=%s AND user_id=%s AND animal_id=%s",
                  (d['listing_id'], g.current_user['id'], d['animal_id']))
        if not c.fetchone():
            db.close(); return jsonify({"error": "That listing isn't for this animal"}), 400
    try:
        att = _leader_attestation(d)
        form392 = _form392_fields(d)
    except ValueError as e:
        db.close(); return jsonify({"error": str(e)}), 400
    c.execute("""
        INSERT INTO sale_clearances
            (animal_id, listing_id, seller_id, status,
             leader_clearance, leader_type, leader_name, leader_village,
             leader_cleared_on, leader_reference, leader_na_reason,
             livestock_register_no, dip_tank_name, buyer_name, buyer_national_id,
             buyer_address, buyer_destination, transport_mode, transport_reference,
             animal_description_note)
        VALUES (%s,%s,%s,'pending',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (d['animal_id'], d.get('listing_id'), g.current_user['id']) + att + form392)
    clearance_id = c.lastrowid
    db.commit()
    db.close()
    return jsonify({"id": clearance_id, "message": "Clearance requested ✅"})


@app.route('/clearances/<int:clearance_id>', methods=['PATCH'])
@require_auth
@require_role('Police')
@require_verified
def resolve_clearance(clearance_id):
    # Multipart, not JSON — Part E now carries the officer's own signature
    # alongside the certification, the same "sign to act" pattern as the
    # vet's witness line and the V27 permit.
    d = request.form
    status = d.get('status')
    if status not in ('cleared', 'rejected'):
        return jsonify({"error": "status must be 'cleared' or 'rejected'"}), 400

    db = get_db()
    c = db.cursor()

    c.execute("SELECT leader_clearance, animal_id, seller_id FROM sale_clearances WHERE id=%s", (clearance_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Clearance not found"}), 404
    animal = lock_animal(db, c, row['animal_id'])
    if status == 'cleared' and (not animal or animal['owner_id'] != row['seller_id']):
        db.close(); return jsonify({"error": "The seller no longer owns this animal"}), 409
    # The first decision stands, with the officer and station that made it. A road check reads it later.
    c.execute("SELECT status FROM sale_clearances WHERE id=%s FOR UPDATE", (clearance_id,))
    if c.fetchone()['status'] != 'pending':
        db.close(); return jsonify({"error": "This clearance was already decided. The seller must ask for a new one."}), 409
    posting = officers.posting(c)
    if posting and posting['kind'] != 'station':
        db.close(); return jsonify({"error": "A police station signs clearances"}), 403
    if not officers.in_area(c, row['seller_id']):
        db.close(); return jsonify({"error": "This seller is outside your district"}), 403

    # A sale cannot be cleared until the traditional-authority step has been
    # answered — either a Sabuku/Mambo attestation, or an explicit reason why
    # none applies. Rejecting is always allowed; only approval is gated.
    if status == 'cleared':
        if not row['leader_clearance']:
            db.close()
            return jsonify({"error": "No Sabuku or Mambo clearance on record for this sale. "
                                     "Ask the seller to record it, or to state why none applies, "
                                     "before you clear the listing."}), 409
        # Second gate on the same lockout the listing path enforces — a case
        # can reach 'penalty' after a listing was already submitted, and a
        # movement permit for an unvaccinated animal is exactly what the
        # vaccination requirement exists to prevent.
        block = animal_trade_block(c, row['animal_id'], listing_id=row['listing_id'])
        if block:
            db.close()
            return jsonify({"error": block, "trade_locked": True}), 409
        # Part E's whole content is this certification and signature — an
        # officer can't clear a sale without actually making it, mirroring
        # the paper form's own printed statement and signature line rather
        # than treating either as a UI afterthought.
        if not d.get('not_stolen_certified'):
            db.close()
            return jsonify({"error": "You must certify that the livestock had not been reported stolen at the time of clearance."}), 400
        signature = request.files.get('signature')
        if not signature or not signature.filename:
            db.close()
            return jsonify({"error": "Your signature is required to clear a sale."}), 400
        try:
            rel_path = save_photo(signature, 'signatures', clearance_id, suffix='officer')
        except ValueError as e:
            db.close(); return jsonify({"error": str(e)}), 400
        c.execute("""
            UPDATE sale_clearances
            SET status=%s, movement_permit_number=%s, clearance_register_no=%s,
                not_stolen_certified=%s, officer_signature_path=%s, officer_signed_at=NOW(),
                officer_id=%s, notes=%s, resolved_at=NOW()
            WHERE id=%s
        """, (
            status, d.get('movement_permit_number'), d.get('clearance_register_no'),
            True, f"/uploads/{rel_path}", g.current_user['id'], d.get('notes'), clearance_id,
        ))
    else:
        c.execute("""
            UPDATE sale_clearances
            SET status=%s, officer_id=%s, notes=%s, resolved_at=NOW()
            WHERE id=%s
        """, (status, g.current_user['id'], d.get('notes'), clearance_id))

    if posting:   # so a later check on the road can go back to this station
        c.execute("UPDATE sale_clearances SET station_id=%s WHERE id=%s", (posting['unit_id'], clearance_id))
    c.execute("SELECT listing_id, animal_id FROM sale_clearances WHERE id=%s", (clearance_id,))
    listing_row = c.fetchone()
    if listing_row and listing_row['listing_id']:
        new_listing_status = 'available' if status == 'cleared' else 'withdrawn'
        c.execute("UPDATE marketplace_listings SET status=%s WHERE id=%s AND status<>'sold'", (new_listing_status, listing_row['listing_id']))

    # The seller otherwise has no way to know their clearance moved at all —
    # they'd only find out by noticing the listing itself changed status.
    c.execute("SELECT name FROM animals WHERE id=%s", (listing_row['animal_id'],))
    animal_name = (c.fetchone() or {}).get('name', 'Your animal')
    create_notification(
        c, row['seller_id'], 'clearance_resolved',
        f"Sale clearance {status}" if status == 'cleared' else "Sale clearance rejected",
        f"{animal_name}'s Police sale clearance was {status}." + (" It's now live on the Marketplace." if status == 'cleared' else ""),
        related_user_id=g.current_user['id'], animal_id=listing_row['animal_id'],
    )

    db.commit()
    db.close()
    return jsonify({"status": status, "message": f"Sale {status} ✅"})


@app.route('/clearances/<int:clearance_id>/photo', methods=['POST'])
@require_auth
@require_role('Police')
def upload_clearance_photo(clearance_id):
    """A photo the officer takes of the animal itself at the point of
    clearance — physical proof it was actually inspected, distinct from the
    seller's own animal photos and from the traditional-authority's written
    clearance document (leader_document_path)."""
    photo = request.files.get('photo')
    if not photo or not photo.filename:
        return jsonify({"error": "No photo uploaded"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM sale_clearances WHERE id=%s", (clearance_id,))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Clearance not found"}), 404
    try:
        rel_path = save_photo(photo, 'clearances', clearance_id)
    except ValueError as e:
        db.close(); return jsonify({"error": str(e)}), 400
    c.execute("UPDATE sale_clearances SET officer_photo_path=%s WHERE id=%s", (f"/uploads/{rel_path}", clearance_id))
    db.commit()
    db.close()
    return jsonify({"officer_photo_path": f"/uploads/{rel_path}", "message": "Clearance photo uploaded ✅"})


@app.route('/clearances/<int:clearance_id>/details', methods=['PATCH'])
@require_auth
def update_clearance_details(clearance_id):
    """Fills in or amends the ZRP Form 392 Part A/B/C fields after the
    clearance was first requested — a buyer arranged after the listing went
    up, say. Seller-only, and only while still pending; once Police has
    resolved it the record reflects what was actually reviewed."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT seller_id, status FROM sale_clearances WHERE id=%s", (clearance_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Clearance not found"}), 404
    if row['seller_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the seller can update these details"}), 403
    if row['status'] != 'pending':
        db.close(); return jsonify({"error": "This clearance has already been resolved"}), 409
    d = request.json or {}
    try:
        form392 = _form392_fields(d)
    except ValueError as e:
        db.close(); return jsonify({"error": str(e)}), 400
    c.execute("""
        UPDATE sale_clearances
        SET livestock_register_no=%s, dip_tank_name=%s, buyer_name=%s, buyer_national_id=%s,
            buyer_address=%s, buyer_destination=%s, transport_mode=%s, transport_reference=%s,
            animal_description_note=%s
        WHERE id=%s
    """, form392 + (clearance_id,))
    db.commit()
    db.close()
    return jsonify({"message": "Clearance details updated ✅"})


@app.route('/clearances/<int:clearance_id>/signature', methods=['POST'])
@require_auth
def sign_clearance(clearance_id):
    """One shared endpoint for every Part D signature line — role picks which
    column gets written and who's allowed to write it. Buyer signatures are
    seller-uploaded too (a buyer without their own PFUMA/INOTHO account still signs
    in person, on the seller's device, exactly as they would on paper)."""
    role = (request.form.get('role') or '').strip().lower()
    if role not in ('seller', 'vet', 'buyer'):
        return jsonify({"error": "role must be 'seller', 'vet', or 'buyer'"}), 400
    signature = request.files.get('signature')
    if not signature or not signature.filename:
        return jsonify({"error": "No signature image uploaded"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT sc.seller_id, sc.status, sc.animal_id, u.province AS seller_province
        FROM sale_clearances sc JOIN users u ON sc.seller_id = u.id WHERE sc.id=%s
    """, (clearance_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Clearance not found"}), 404
    if row['status'] != 'pending':
        db.close(); return jsonify({"error": "This clearance has already been resolved"}), 409

    if role == 'seller' and row['seller_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the seller can sign the Seller/Owner line"}), 403
    if role == 'buyer' and row['seller_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "The buyer's signature is captured by the seller, in person"}), 403
    if role == 'vet' and not (g.current_user['role'] == 'Veterinarian' and g.current_user['verification_status'] == 'verified'):
        db.close(); return jsonify({"error": "Only a verified Veterinarian can witness this line"}), 403
    # Matches get_clearances' queue scoping — a vet outside the seller's
    # province was never shown this clearance, and shouldn't be able to
    # witness it just by knowing/guessing its id either.
    # An officer with a DVS posting is held to the posting's area instead.
    import dvs as _dvs
    posting = _dvs.posting_of(c, g.current_user) if role == 'vet' else None
    if posting:
        if posting['level'] == 'national' or not _dvs.in_farm_area(c, posting, row['seller_id']):
            db.close(); return jsonify({"error": "This clearance is outside your area"}), 403
    elif role == 'vet' and row['seller_province'] != g.current_user.get('province'):
        db.close(); return jsonify({"error": "This clearance is outside your province"}), 403

    try:
        rel_path = save_photo(signature, 'signatures', clearance_id, suffix=role)
    except ValueError as e:
        db.close(); return jsonify({"error": str(e)}), 400

    column = f"{role}_signature_path" if role != 'vet' else 'vet_officer_signature_path'
    signed_at_column = f"{role}_signed_at" if role != 'vet' else 'vet_officer_signed_at'
    if role == 'vet':
        c.execute(f"UPDATE sale_clearances SET {column}=%s, {signed_at_column}=NOW(), vet_officer_id=%s WHERE id=%s",
                  (f"/uploads/{rel_path}", g.current_user['id'], clearance_id))
        # The seller otherwise has no way to know a vet witnessed their
        # clearance at all — only Police could previously see this.
        c.execute("SELECT name FROM animals WHERE id=%s", (row['animal_id'],))
        animal_name = (c.fetchone() or {}).get('name', 'Your animal')
        create_notification(
            c, row['seller_id'], 'clearance_witnessed',
            f"Vet witnessed {animal_name}'s clearance",
            f"{posting['label'] if posting else 'Dr. ' + g.current_user['full_name']} signed as the vet witness on your sale clearance (ZRP Form 392, Part D).",
            related_user_id=g.current_user['id'], animal_id=row['animal_id'],
        )
    else:
        c.execute(f"UPDATE sale_clearances SET {column}=%s, {signed_at_column}=NOW() WHERE id=%s",
                  (f"/uploads/{rel_path}", clearance_id))
    db.commit()
    db.close()
    return jsonify({column: f"/uploads/{rel_path}", "message": "Signature recorded ✅"})


# ── VET MOVEMENT PERMITS (DVS Form V27) ──────────────────────────
ANIMAL_COUNT_FIELDS = ('bulls', 'calves', 'cows', 'oxen', 'steers', 'pigs', 'sheep', 'goats')


@app.route('/movement-permits', methods=['POST'])
@require_auth
@require_role('Farmer', 'Buyer')
@require_verified
def request_movement_permit():
    d = request.json or {}
    c_ = None
    db = get_db()
    c = db.cursor()
    c.execute("SELECT owner_id FROM animals WHERE id=%s", (d.get('animal_id'),))
    animal = c.fetchone()
    if not animal or animal['owner_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "You can only request a movement permit for your own animals"}), 403
    import theft as _theft
    stolen = _theft.stolen(c, d.get('animal_id'))
    if stolen:
        db.close(); return jsonify({"error": stolen}), 409
    if not (d.get('from_district') or '').strip() or not (d.get('to_district') or '').strip():
        db.close(); return jsonify({"error": "from_district and to_district are required"}), 400
    try:
        period_days = int(d.get('period_days') or 0)
    except (TypeError, ValueError):
        period_days = 0
    if period_days <= 0:
        db.close(); return jsonify({"error": "period_days must be a positive number"}), 400

    counts = [int(d.get(f) or 0) for f in ANIMAL_COUNT_FIELDS]
    c.execute(f"""
        INSERT INTO movement_permits
            (animal_id, owner_id, {', '.join(ANIMAL_COUNT_FIELDS)}, other_count, other_description,
             from_district, to_district, period_days, route_method, fee_amount, fee_words, special_instructions)
        VALUES (%s,%s,{','.join(['%s'] * len(ANIMAL_COUNT_FIELDS))},%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        d['animal_id'], g.current_user['id'], *counts,
        int(d.get('other_count') or 0), (d.get('other_description') or '').strip() or None,
        d['from_district'].strip(), d['to_district'].strip(), period_days,
        (d.get('route_method') or '').strip() or None,
        d.get('fee_amount') or None, (d.get('fee_words') or '').strip() or None,
        (d.get('special_instructions') or '').strip() or None,
    ))
    permit_id = c.lastrowid
    db.commit()
    db.close()
    return jsonify({"id": permit_id, "message": "Movement permit requested — pending a Vet's signature ✅"}), 201


@app.route('/movement-permits/mine', methods=['GET'])
@require_auth
@require_role('Farmer', 'Buyer')
def get_my_movement_permits():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT mp.*, a.name AS animal_name, a.species,
               v.full_name AS vet_name
        FROM movement_permits mp
        JOIN animals a ON mp.animal_id = a.id
        LEFT JOIN users v ON mp.vet_id = v.id
        WHERE mp.owner_id=%s ORDER BY mp.created_at DESC
    """, (g.current_user['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/movement-permits', methods=['GET'])
@require_auth
@require_role('Veterinarian')
@require_verified
def get_movement_permit_queue():
    """Scoped to the requesting vet's own province — same rule the
    compliance-case follow-up queue already applies (list_compliance_cases).
    Without this, every verified vet nationwide saw every farmer's phone
    number, national ID-linked address and movement details, not just the
    ones they could plausibly be asked to sign for."""
    db = get_db()
    c = db.cursor()
    status = request.args.get('status', 'pending')
    province = g.current_user.get('province')
    sql = """
        SELECT mp.*, a.name AS animal_name, a.species, a.tag_id, a.brand_id,
               u.full_name AS owner_name, u.phone AS owner_phone, u.province AS owner_province
        FROM movement_permits mp
        JOIN animals a ON mp.animal_id = a.id
        JOIN users u ON mp.owner_id = u.id
        WHERE u.province = %s
    """
    w, wa = officers.world(g.current_user)
    sql += f" AND {w}"
    params = [province] + wa
    if status:
        sql += " AND mp.status = %s"; params.append(status)
    sql += " ORDER BY mp.created_at ASC"
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/movement-permits/<int:permit_id>/issue', methods=['POST'])
@require_auth
@require_role('Veterinarian')
@require_verified
def issue_movement_permit(permit_id):
    """The vet's digital signature IS the act of issuing the permit — matches
    the paper form, where nothing is authorized until the VEA/AHI/GVO signs
    the 'Authorized person' line."""
    signature = request.files.get('signature')
    if not signature or not signature.filename:
        return jsonify({"error": "A signature is required to issue a permit"}), 400
    vet_rank = (request.form.get('vet_rank') or '').strip()
    if vet_rank not in ('VEA', 'AHI', 'GVO', 'POSTING'):
        return jsonify({"error": "vet_rank must be 'VEA', 'AHI', or 'GVO'"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT mp.status, mp.period_days, mp.owner_id, mp.animal_id, u.province AS owner_province
        FROM movement_permits mp JOIN users u ON mp.owner_id = u.id WHERE mp.id=%s
    """, (permit_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Permit request not found"}), 404
    if row['status'] != 'pending':
        db.close(); return jsonify({"error": "This request has already been resolved"}), 409
    # Quarantine orders, rules in force and holds stop a signature. For an officer with
    # a DVS posting, the area, rank, name and station come from that posting.
    import dvs as _dvs
    blocked, signer = _dvs.issue_block(c, permit_id, g.current_user)
    if blocked:
        db.close(); return jsonify({"error": blocked}), 409
    if not signer and row['owner_province'] != g.current_user.get('province'):
        db.close(); return jsonify({"error": "This permit is outside your province"}), 403
    if signer:
        vet_rank = signer['rank']
    elif vet_rank == 'POSTING':
        db.close(); return jsonify({"error": "vet_rank must be 'VEA', 'AHI', or 'GVO'"}), 400
    import theft as _theft
    lock_animal(db, c, row['animal_id'])
    stolen = _theft.stolen(c, row['animal_id'])
    if stolen:   # asked for before the theft report; it can't be signed while the report is open
        db.close(); return jsonify({"error": stolen}), 409

    try:
        rel_path = save_photo(signature, 'signatures', permit_id, suffix='vet-permit')
    except ValueError as e:
        db.close(); return jsonify({"error": str(e)}), 400

    permit_number = f"V27-{permit_id:06d}"
    c.execute("""
        UPDATE movement_permits
        SET status='issued', vet_id=%s, permit_number=%s, vet_rank=%s,
            vet_name_block=%s, vet_station=%s, vet_signature_path=%s,
            issued_at=NOW(), expires_at=DATE_ADD(NOW(), INTERVAL %s DAY)
        WHERE id=%s
    """, (
        g.current_user['id'], permit_number, vet_rank,
        signer['name'] if signer else request.form.get('vet_name_block') or g.current_user['full_name'],
        signer['station'] if signer else request.form.get('vet_station') or g.current_user.get('org_name'),
        f"/uploads/{rel_path}", row['period_days'], permit_id,
    ))
    if signer:
        _dvs.log(c, signer['posting'], 'permit', permit_id, f"Signed and issued as {permit_number}")
    create_notification(
        c, row['owner_id'], 'permit_issued',
        f"Movement permit {permit_number} issued",
        f"Dr. {g.current_user['full_name']} ({vet_rank}) signed and issued your movement permit — valid for {row['period_days']} day(s).",
        related_user_id=g.current_user['id'], animal_id=row['animal_id'],
    )
    db.commit()
    db.close()
    return jsonify({"permit_number": permit_number, "message": "Movement permit issued ✅"})


@app.route('/movement-permits/<int:permit_id>/reject', methods=['PATCH'])
@require_auth
@require_role('Veterinarian')
@require_verified
def reject_movement_permit(permit_id):
    d = request.json or {}
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT mp.status, mp.owner_id, mp.animal_id, u.province AS owner_province
        FROM movement_permits mp JOIN users u ON mp.owner_id = u.id WHERE mp.id=%s
    """, (permit_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Permit request not found"}), 404
    if row['status'] != 'pending':
        db.close(); return jsonify({"error": "This request has already been resolved"}), 409
    import dvs as _dvs
    posting = _dvs.posting_of(c, g.current_user)
    c.execute("SELECT from_district, owner_id FROM movement_permits WHERE id=%s", (permit_id,))
    if not (_dvs.handles(c, posting, c.fetchone()) if posting else row['owner_province'] == g.current_user.get('province')):
        db.close(); return jsonify({"error": "This permit is outside your area"}), 403
    reason = (d.get('reason') or '').strip() or None
    c.execute("UPDATE movement_permits SET status='rejected', vet_id=%s, rejection_reason=%s WHERE id=%s",
              (g.current_user['id'], reason, permit_id))
    if posting:
        _dvs.log(c, posting, 'permit', permit_id, 'Refused', reason)
    create_notification(
        c, row['owner_id'], 'permit_rejected',
        "Movement permit request rejected",
        f"Dr. {g.current_user['full_name']} rejected your movement permit request." + (f" Reason: {reason}" if reason else ""),
        related_user_id=g.current_user['id'], animal_id=row['animal_id'],
    )
    db.commit()
    db.close()
    return jsonify({"message": "Movement permit request rejected"})


# ── MARKETPLACE BIDS ─────────────────────────────────────────────
@app.route('/listings/<int:listing_id>/bid', methods=['POST'])
@require_auth
@require_verified
def place_bid(listing_id):
    d = request.json or {}
    try:
        amount = float(d.get('amount'))
    except (TypeError, ValueError):
        return jsonify({"error": "amount must be a number"}), 400
    if not (amount > 0):
        return jsonify({"error": "amount must be a positive number"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT status, category, product_name, user_id, animal_id FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    import listing_photos as _lp
    if _lp.is_hidden(c, listing_id):
        db.close(); return jsonify({"error": _lp.HIDDEN_MSG}), 409
    if listing['user_id'] == g.current_user['id']:
        db.close()
        return jsonify({"error": "You can't bid on your own listing"}), 403
    if listing['status'] != 'available':
        db.close()
        reason = "has not been cleared by police yet — bidding is disabled until clearance is granted" if listing['category'] == 'livestock' else "is no longer available"
        return jsonify({"error": f"This listing {reason}."}), 409
    if listing['animal_id'] and animal_trade_block(c, listing['animal_id'], listing_id=listing_id):      # the reason is the seller's business
        db.close(); return jsonify({"error": "This animal can't be sold right now, so offers are closed."}), 409

    c.execute("""
        INSERT INTO bids (listing_id, bidder_id, amount, message)
        VALUES (%s,%s,%s,%s)
    """, (listing_id, g.current_user['id'], amount, d.get('message', '')))
    bid_id = c.lastrowid

    create_notification(
        c, listing['user_id'], 'bid_placed',
        f"New offer on {listing['product_name']}",
        f"{g.current_user['full_name']} offered USD {amount:,.2f}.",
        related_user_id=g.current_user['id'], listing_id=listing_id,
    )

    db.commit()
    db.close()
    return jsonify({"id": bid_id, "message": "Bid submitted ✅"})


@app.route('/listings/<int:listing_id>/bids', methods=['GET'])
@require_auth
def get_bids(listing_id):
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    c.execute("SELECT user_id FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    sql = """
        SELECT b.*, u.full_name AS bidder_name, u.phone AS bidder_phone
        FROM bids b JOIN users u ON b.bidder_id = u.id
        WHERE b.listing_id = %s
    """
    params = [listing_id]
    # Only the listing owner or Police see every bid; a bidder sees just their own.
    if requester['id'] != listing['user_id'] and requester['role'] != 'Police':
        sql += " AND b.bidder_id = %s"; params.append(requester['id'])
    sql += " ORDER BY b.created_at DESC"
    c.execute(sql, params)
    rows = c.fetchall()
    # Seller sees each bidder's trust rating before deciding who to sell to.
    ratings = rating_summaries(c, [r['bidder_id'] for r in rows])
    for r in rows:
        r['bidder_rating'] = ratings.get(r['bidder_id'])
    db.close()
    return jsonify(rows)


@app.route('/bids/mine', methods=['GET'])
@require_auth
def get_my_bids():
    """Real recent-bids feed for the current user (e.g. the Buyer
    Dashboard's "Recent Bids" panel) — bids they've personally placed,
    newest first."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT b.*, l.product_name, l.animal_id, l.user_id AS seller_id, su.full_name AS seller_name
        FROM bids b
        JOIN marketplace_listings l ON b.listing_id = l.id
        JOIN users su ON l.user_id = su.id
        WHERE b.bidder_id = %s
        ORDER BY b.created_at DESC
        LIMIT 10
    """, (g.current_user['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/listings/<int:listing_id>/bids/<int:bid_id>/accept', methods=['PATCH'])
@require_auth
@require_verified
def accept_bid(listing_id, bid_id):
    """Seller accepts a bid: that bid is marked accepted, every other
    pending bid on the listing is declined, and the listing is closed out
    as sold at the accepted price. This is the only place a listing ever
    becomes 'sold' — needed so the price-trend chart reflects real sales."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT user_id, status, product_name, animal_id FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    if listing['user_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the listing owner can accept a bid"}), 403
    # The bid may be days old: check everything again, with the animal locked.
    animal = lock_animal(db, c, listing['animal_id'])
    c.execute("SELECT user_id, status, product_name, animal_id FROM marketplace_listings WHERE id=%s FOR UPDATE", (listing_id,))
    listing = c.fetchone()
    if not listing or listing['status'] == 'sold':
        db.close(); return jsonify({"error": "This listing is already sold"}), 409
    if listing['animal_id']:
        if not animal or animal['owner_id'] != listing['user_id']:
            db.close(); return jsonify({"error": "This animal is no longer yours to sell"}), 409
        block = animal_trade_block(c, listing['animal_id'], listing_id=listing_id)
        if block:
            db.close(); return jsonify({"error": block, "trade_locked": True}), 409
    if listing['status'] != 'available':
        db.close(); return jsonify({"error": "This listing isn't live, so an offer can't be accepted. It may be waiting for police clearance."}), 409

    c.execute("SELECT id, amount, status, bidder_id FROM bids WHERE id=%s AND listing_id=%s FOR UPDATE", (bid_id, listing_id))
    bid = c.fetchone()
    if not bid:
        db.close(); return jsonify({"error": "Bid not found"}), 404
    if bid['status'] != 'pending':
        db.close(); return jsonify({"error": "This bid is no longer pending"}), 409

    c.execute("UPDATE bids SET status='accepted' WHERE id=%s", (bid_id,))
    c.execute("UPDATE bids SET status='declined' WHERE listing_id=%s AND id!=%s AND status='pending'", (listing_id, bid_id))
    c.execute("UPDATE marketplace_listings SET status='sold', price=%s, sold_at=NOW() WHERE id=%s", (bid['amount'], listing_id))

    # Ownership transfer — the whole point of a livestock sale completing.
    # health_events/weight_history/animal_photos are animal_id-keyed, not
    # owner_id-keyed, so the animal's full history follows it to the new
    # owner automatically; only the owner pointer itself needs to move.
    if listing['animal_id']:
        move_animal(c, listing['animal_id'], bid['bidder_id'])

    # Both sides of the sale get a real notification, each carrying the
    # other party's user id so the frontend can drop them straight into a
    # PFUMA/INOTHO Messenger conversation instead of just showing text.
    c.execute("SELECT full_name FROM users WHERE id=%s", (bid['bidder_id'],))
    buyer_name = (c.fetchone() or {}).get('full_name', 'The buyer')
    create_notification(
        c, listing['user_id'], 'bid_accepted',
        f"Sold: {listing['product_name']}",
        f"You accepted {buyer_name}'s offer of USD {float(bid['amount']):,.2f}.",
        related_user_id=bid['bidder_id'], listing_id=listing_id,
    )
    create_notification(
        c, bid['bidder_id'], 'bid_accepted',
        f"Offer accepted: {listing['product_name']}",
        f"Your offer of USD {float(bid['amount']):,.2f} was accepted — message the seller to arrange collection.",
        related_user_id=listing['user_id'], listing_id=listing_id,
    )

    db.commit()
    db.close()
    return jsonify({"message": "Bid accepted — listing marked sold ✅"})


# ── NOTIFICATIONS ─────────────────────────────────────────────────
@app.route('/notifications', methods=['GET'])
@require_auth
def get_notifications():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT * FROM notifications WHERE user_id=%s ORDER BY created_at DESC LIMIT 50
    """, (g.current_user['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/notifications/<int:notif_id>/read', methods=['PATCH'])
@require_auth
def mark_notification_read(notif_id):
    db = get_db()
    c = db.cursor()
    c.execute("UPDATE notifications SET read_at=NOW() WHERE id=%s AND user_id=%s AND read_at IS NULL",
               (notif_id, g.current_user['id']))
    db.commit()
    db.close()
    return jsonify({"message": "Marked read"})


@app.route('/notifications/read-all', methods=['PATCH'])
@require_auth
def mark_all_notifications_read():
    db = get_db()
    c = db.cursor()
    c.execute("UPDATE notifications SET read_at=NOW() WHERE user_id=%s AND read_at IS NULL", (g.current_user['id'],))
    db.commit()
    db.close()
    return jsonify({"message": "All marked read"})


# ── VET / POLICE BROADCASTS ──────────────────────────────────────
@app.route('/broadcasts', methods=['POST'])
@require_auth
@require_role('Veterinarian', 'Police')
def send_broadcast():
    """One-to-many alert — a real notification row per matching farmer, using
    the same create_notification() helper as every other notification. Not a
    persisted broadcast entity: this is a write-only fan-out action, matching
    outbreak alerts below rather than introducing a new messaging concept."""
    d = request.json or {}
    message = (d.get('message') or '').strip()
    title = (d.get('title') or 'Message from your Veterinarian').strip()
    province = (d.get('province') or g.current_user.get('province') or '').strip()
    district = (d.get('district') or '').strip()
    target_role = d.get('target_role') or 'Farmer'
    if not message:
        return jsonify({"error": "message is required"}), 400
    if not province:
        return jsonify({"error": "province is required"}), 400
    # A field-tier officer can broadcast to their own region only — without
    # this, any Vet/Police account could message every farmer in a
    # province they have no actual connection to just by naming it here.
    # National-tier officers (see officer_tier) are exempt, same as
    # everywhere else region-scoping applies.
    if not is_national_officer(g.current_user) and province != officer_region(g.current_user):
        return jsonify({"error": "You can only broadcast within your own allocated region"}), 403

    db = get_db()
    c = db.cursor()
    sql = "SELECT id FROM users WHERE role=%s AND province=%s AND account_status='active'"
    params = [target_role, province]
    if district:
        sql += " AND district=%s"; params.append(district)
    w, wa = officers.world(g.current_user, 'users')
    c.execute(f"{sql} AND {w}", params + wa)
    targets = c.fetchall()
    import dvs as _dvs
    posting = _dvs.posting_of(c, g.current_user)
    if posting:      # an officer with a DVS posting reaches the farmers in that posting's area
        targets = [t for t in targets if _dvs.in_farm_area(c, posting, t['id'])]
    for t in targets:
        create_notification(c, t['id'], 'broadcast', title, message, related_user_id=g.current_user['id'])
    db.commit()
    db.close()
    return jsonify({"message": f"Broadcast sent to {len(targets)} {target_role.lower()}(s)", "notified_count": len(targets)})


# ── VALUATION CERTIFICATES (bank/insurer collateral evidence) ───────
@app.route('/animals/<int:animal_id>/valuation-certificate', methods=['POST'])
@require_auth
def issue_valuation_certificate(animal_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, owner_id, species, current_weight FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404
    if animal['owner_id'] != g.current_user['id'] and g.current_user['role'] != 'Admin':
        db.close(); return jsonify({"error": "Only the animal's owner can issue a valuation certificate"}), 403

    # Same formula as the client-side estimate shown in the Health Passport
    # (AnimalProfile.jsx calculateValue) — computed server-side here because
    # a client-supplied number isn't trustworthy evidence for a bank/insurer.
    c.execute("SELECT COUNT(*) AS n FROM health_events WHERE animal_id=%s", (animal_id,))
    health_bonus = c.fetchone()['n'] * 10
    rates = get_market_rates()
    price_per_kg = rates.get(animal['species'], rates.get('Cattle', DEFAULT_LIVESTOCK_PRICE_PER_KG_USD['Cattle']))
    value = round(float(animal['current_weight'] or 0) * price_per_kg + health_bonus, 2)

    code = secrets.token_hex(6)
    c.execute("""
        INSERT INTO valuation_certificates (animal_id, owner_id_at_issue, estimated_value, issued_by, verification_code)
        VALUES (%s,%s,%s,%s,%s)
    """, (animal_id, animal['owner_id'], value, g.current_user['id'], code))
    db.commit()
    db.close()
    return jsonify({
        "animal_id": animal_id, "estimated_value": value,
        "verification_code": code, "issued_at": datetime.datetime.utcnow().isoformat(),
    })


@app.route('/verify/certificate/<code>', methods=['GET'])
def verify_certificate(code):
    """No-auth by design — a bank/insurer loan officer checks this without
    needing a PFUMA/INOTHO account. Returns only what's needed to independently
    confirm the certificate, not the owner's private account details."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT vc.id AS certificate_id, vc.estimated_value, vc.created_at,
               a.id AS animal_id, a.name, a.species, a.breed, a.tag_id,
               u.full_name AS owner_name
        FROM valuation_certificates vc
        JOIN animals a ON vc.animal_id = a.id
        JOIN users u ON a.owner_id = u.id
        WHERE vc.verification_code = %s
    """, (code,))
    row = c.fetchone()
    if not row:
        db.close()
        return jsonify({"valid": False, "error": "No certificate found for this code"}), 404
    db.close()
    row['valid'] = True
    return jsonify(row)


# ── BUYER "MY PURCHASES" ─────────────────────────────────────────
@app.route('/purchases/mine', methods=['GET'])
@require_auth
@require_role('Buyer')
def get_my_purchases():
    """Read-only — a Buyer-role account gets no animal-management UI (that's
    a Farmer's Herd Registry); this just lists what they've bought so far.
    A Farmer who buys livestock already sees it in their own owner-scoped
    GET /animals, so this endpoint is Buyer-only."""
    db = get_db()
    c = db.cursor()
    # Seller contact + the sale's police-clearance status (ZRP Form 392) ride
    # along so a buyer can see, from the dashboard, whether they're legally
    # clear to move the animal yet — and message the seller if not.
    c.execute("""
        SELECT b.id AS bid_id, b.amount, b.created_at AS purchased_at,
               l.id AS listing_id, l.product_name, a.id AS animal_id, a.name AS animal_name,
               a.species, a.breed, a.current_weight, a.image_url,
               l.user_id AS seller_id, su.full_name AS seller_name, su.phone AS seller_phone,
               sc.status AS clearance_status, sc.movement_permit_number
        FROM bids b
        JOIN marketplace_listings l ON b.listing_id = l.id
        LEFT JOIN animals a ON l.animal_id = a.id
        JOIN users su ON l.user_id = su.id
        LEFT JOIN sale_clearances sc ON sc.listing_id = l.id
        WHERE b.bidder_id = %s AND b.status = 'accepted'
        ORDER BY b.created_at DESC
    """, (g.current_user['id'],))
    rows = c.fetchall()
    # Plus animals claimed via an off-platform transfer code — no bid/listing
    # or police clearance involved, so it's a separate query, not part of the
    # join above.
    c.execute("""
        SELECT at.id AS bid_id, NULL AS amount, at.claimed_at AS purchased_at,
               NULL AS listing_id, a.name AS product_name, a.id AS animal_id, a.name AS animal_name,
               a.species, a.breed, a.current_weight, a.image_url,
               at.from_owner_id AS seller_id, su.full_name AS seller_name, su.phone AS seller_phone,
               NULL AS clearance_status, NULL AS movement_permit_number
        FROM animal_transfers at
        JOIN animals a ON at.animal_id = a.id
        JOIN users su ON at.from_owner_id = su.id
        WHERE at.claimed_by = %s AND at.status = 'claimed'
        ORDER BY at.claimed_at DESC
    """, (g.current_user['id'],))
    rows += c.fetchall()
    db.close()
    return jsonify(rows)


# ── TRADING JOURNAL (Supplier & Buyer) ───────────────────────────
@app.route('/trading-journal/mine', methods=['GET'])
@require_auth
@require_role('Supplier', 'Buyer')
def get_trading_journal():
    db = get_db()
    c = db.cursor()
    if g.current_user['role'] == 'Supplier':
        c.execute("""
            SELECT COUNT(*) AS total_trades, COALESCE(SUM(quantity),0) AS total_quantity
            FROM orders WHERE supplier_id=%s
        """, (g.current_user['id'],))
        totals = c.fetchone()
        c.execute("""
            SELECT o.farmer_id AS counterparty_id, u.full_name AS counterparty_name,
                   COUNT(*) AS trade_count, COALESCE(SUM(o.quantity),0) AS total_quantity
            FROM orders o JOIN users u ON o.farmer_id = u.id
            WHERE o.supplier_id=%s
            GROUP BY o.farmer_id, u.full_name
            ORDER BY trade_count DESC LIMIT 5
        """, (g.current_user['id'],))
    else:  # Buyer
        c.execute("""
            SELECT COUNT(*) AS total_trades, COALESCE(SUM(b.amount),0) AS total_value
            FROM bids b JOIN marketplace_listings l ON b.listing_id = l.id
            WHERE b.bidder_id=%s AND b.status='accepted'
        """, (g.current_user['id'],))
        totals = c.fetchone()
        c.execute("""
            SELECT l.user_id AS counterparty_id, u.full_name AS counterparty_name,
                   COUNT(*) AS trade_count, COALESCE(SUM(b.amount),0) AS total_value
            FROM bids b
            JOIN marketplace_listings l ON b.listing_id = l.id
            JOIN users u ON l.user_id = u.id
            WHERE b.bidder_id=%s AND b.status='accepted'
            GROUP BY l.user_id, u.full_name
            ORDER BY total_value DESC LIMIT 5
        """, (g.current_user['id'],))
    top_counterparties = c.fetchall()
    db.close()
    return jsonify({"totals": totals, "top_counterparties": top_counterparties})


# ── ADMIN: DATA IMPORT & FUSION ──────────────────────────────────
@app.route('/admin/import', methods=['POST'])
@require_auth
@require_admin
def admin_import():
    """Bulk-fuses an external CSV (a DVS vet list, a ZRP roster, ...) into
    existing accounts, matched by national_id_number — the one field every
    role's signup already collects. commit=false (the default) returns a
    dry-run preview with no writes; commit=true applies matched updates and
    logs the import. Every write from a registry integration goes through
    this single audited path — no raw SQL is ever exposed to the admin UI."""
    source_label = (request.form.get('source_label') or '').strip()
    commit_flag = (request.form.get('commit') or 'false').lower() == 'true'
    file = request.files.get('csv_file')
    if not source_label or not file:
        return jsonify({"error": "source_label and csv_file are required"}), 400
    try:
        raw = file.read().decode('utf-8-sig', errors='replace')
    except Exception:
        return jsonify({"error": "Could not read the uploaded file as text/CSV"}), 400

    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or 'national_id_number' not in reader.fieldnames:
        return jsonify({"error": "CSV must include a national_id_number column to match against existing accounts"}), 400
    rows = list(reader)[:2000]  # sane cap on a single import

    db = get_db()
    c = db.cursor()
    matched, unmatched = [], []
    for row in rows:
        nid = normalize_zw_national_id((row.get('national_id_number') or '').strip()) or (row.get('national_id_number') or '').strip()
        if not nid:
            continue
        c.execute("SELECT id, full_name, role FROM users WHERE national_id_number=%s", (nid,))
        user = c.fetchone()
        if not user:
            unmatched.append({"national_id_number": nid})
            continue
        matched.append({"id": user['id'], "full_name": user['full_name'], "role": user['role']})
        if commit_flag:
            updates, params = [], []
            for field in ('license_number', 'badge_number', 'station'):
                if row.get(field, '').strip():
                    updates.append(f"{field}=%s"); params.append(row[field].strip())
            if updates:
                updates.append("verification_status='verified'")
                params.append(user['id'])
                c.execute(f"UPDATE users SET {', '.join(updates)} WHERE id=%s", params)

    if commit_flag:
        c.execute("""
            INSERT INTO import_logs (admin_id, source_label, filename, row_count, matched_count)
            VALUES (%s,%s,%s,%s,%s)
        """, (g.current_user['id'], source_label, file.filename or '', len(rows), len(matched)))
    db.commit()
    db.close()
    return jsonify({
        "row_count": len(rows), "matched_count": len(matched), "unmatched_count": len(unmatched),
        "preview": matched[:10], "committed": commit_flag,
    })


@app.route('/admin/import-logs', methods=['GET'])
@require_auth
@require_admin
def get_import_logs():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT il.*, u.full_name AS admin_name FROM import_logs il
        JOIN users u ON il.admin_id = u.id ORDER BY il.created_at DESC LIMIT 50
    """)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/listings/price-trend', methods=['GET'])
@require_auth
def listings_price_trend():
    """Average sold price per month for livestock, last 6 months — real
    data only (no chart until sales actually happen)."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT DATE_FORMAT(sold_at, '%Y-%m') AS month, AVG(price) AS avg_price, COUNT(*) AS sales
        FROM marketplace_listings
        WHERE category = 'livestock' AND status = 'sold' AND sold_at IS NOT NULL
          AND sold_at >= DATE_SUB(NOW(), INTERVAL 6 MONTH)
        GROUP BY month
        ORDER BY month ASC
    """)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


# ── COOPERATIVES ───────────────────────────────────────────────
# A communal farmer's real shared dip tank / grazing association — a
# Farmer belongs to at most one (mirrors the real "one dip tank" constraint).
@app.route('/cooperatives', methods=['POST'])
@require_auth
@require_role('Farmer')
@require_verified
def create_cooperative():
    d = request.json or {}
    if not (d.get('name') or '').strip():
        return jsonify({"error": "name is required"}), 400
    province = (d.get('province') or g.current_user.get('province') or '').strip()
    if not province:
        return jsonify({"error": "province is required"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM cooperative_members WHERE user_id=%s", (g.current_user['id'],))
    if c.fetchone():
        db.close(); return jsonify({"error": "You're already in a cooperative — leave it first to create or join another"}), 409
    c.execute("""
        INSERT INTO cooperatives (name, description, province, district, dip_tank_location, created_by)
        VALUES (%s,%s,%s,%s,%s,%s)
    """, (d['name'], d.get('description', ''), province, d.get('district', ''), d.get('dip_tank_location', ''), g.current_user['id']))
    coop_id = c.lastrowid
    c.execute("INSERT INTO cooperative_members (cooperative_id, user_id, role) VALUES (%s,%s,'admin')", (coop_id, g.current_user['id']))
    db.commit()
    db.close()
    return jsonify({"id": coop_id, "message": "Cooperative created ✅"})


@app.route('/cooperatives', methods=['GET'])
@require_auth
def list_cooperatives():
    province = request.args.get('province') or g.current_user.get('province')
    district = request.args.get('district')
    db = get_db()
    c = db.cursor()
    sql = """
        SELECT co.*, COUNT(cm.id) AS member_count
        FROM cooperatives co LEFT JOIN cooperative_members cm ON cm.cooperative_id = co.id
        WHERE 1=1
    """
    params = []
    if province:
        sql += " AND co.province = %s"; params.append(province)
    if district:
        sql += " AND co.district = %s"; params.append(district)
    sql += " GROUP BY co.id ORDER BY co.name"
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/cooperatives/<int:coop_id>/join', methods=['POST'])
@require_auth
@require_role('Farmer')
@require_verified
def join_cooperative(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM cooperatives WHERE id=%s", (coop_id,))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Cooperative not found"}), 404
    c.execute("SELECT id FROM cooperative_members WHERE user_id=%s", (g.current_user['id'],))
    if c.fetchone():
        db.close(); return jsonify({"error": "You're already in a cooperative — leave it first to join another"}), 409
    c.execute("INSERT INTO cooperative_members (cooperative_id, user_id) VALUES (%s,%s)", (coop_id, g.current_user['id']))
    db.commit()
    db.close()
    return jsonify({"message": "Joined ✅"})


@app.route('/cooperatives/<int:coop_id>/leave', methods=['POST'])
@require_auth
def leave_cooperative(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("DELETE FROM cooperative_members WHERE cooperative_id=%s AND user_id=%s", (coop_id, g.current_user['id']))
    db.commit()
    changed = c.rowcount
    db.close()
    if not changed:
        return jsonify({"error": "You're not a member of this cooperative"}), 404
    return jsonify({"message": "Left cooperative ✅"})


@app.route('/cooperatives/mine', methods=['GET'])
@require_auth
def my_cooperative():
    db = get_db()
    c = db.cursor()
    c.execute("SELECT cooperative_id FROM cooperative_members WHERE user_id=%s", (g.current_user['id'],))
    membership = c.fetchone()
    if not membership:
        db.close(); return jsonify(None)
    c.execute("SELECT * FROM cooperatives WHERE id=%s", (membership['cooperative_id'],))
    coop = c.fetchone()
    c.execute("""
        SELECT u.id, u.full_name, u.org_name, u.phone, cm.role, cm.joined_at,
               (SELECT COUNT(*) FROM animals a WHERE a.owner_id = u.id) AS animal_count
        FROM cooperative_members cm JOIN users u ON cm.user_id = u.id
        WHERE cm.cooperative_id = %s
        ORDER BY cm.role DESC, u.full_name
    """, (coop['id'],))
    coop['members'] = c.fetchall()
    db.close()
    return jsonify(coop)


@app.route('/cooperatives/<int:coop_id>/dip-schedule', methods=['POST'])
@require_auth
def add_dip_schedule(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT role FROM cooperative_members WHERE cooperative_id=%s AND user_id=%s", (coop_id, g.current_user['id']))
    membership = c.fetchone()
    if not membership or membership['role'] != 'admin':
        db.close(); return jsonify({"error": "Only a cooperative admin can schedule a dip"}), 403
    d = request.json or {}
    if not d.get('scheduled_date'):
        db.close(); return jsonify({"error": "scheduled_date is required"}), 400
    c.execute("""
        INSERT INTO cooperative_dip_schedule (cooperative_id, scheduled_date, notes, created_by)
        VALUES (%s,%s,%s,%s)
    """, (coop_id, d['scheduled_date'], d.get('notes', ''), g.current_user['id']))
    db.commit()
    entry_id = c.lastrowid
    db.close()
    return jsonify({"id": entry_id, "message": "Dip day scheduled ✅"})


@app.route('/cooperatives/<int:coop_id>/dip-schedule', methods=['GET'])
@require_auth
def get_dip_schedule(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM cooperative_members WHERE cooperative_id=%s AND user_id=%s", (coop_id, g.current_user['id']))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Not a member of this cooperative"}), 403
    c.execute("""
        SELECT ds.*, u.full_name AS created_by_name FROM cooperative_dip_schedule ds
        JOIN users u ON ds.created_by = u.id
        WHERE ds.cooperative_id = %s AND ds.scheduled_date >= CURDATE()
        ORDER BY ds.scheduled_date ASC
    """, (coop_id,))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


# ── COOPERATIVE VET REQUESTS ──────────────────────────────────────
@app.route('/cooperatives/<int:coop_id>/vet-requests', methods=['POST'])
@require_auth
def create_vet_request(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM cooperative_members WHERE cooperative_id=%s AND user_id=%s", (coop_id, g.current_user['id']))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Not a member of this cooperative"}), 403
    d = request.json or {}
    if not (d.get('reason') or '').strip():
        db.close(); return jsonify({"error": "reason is required"}), 400
    c.execute("""
        INSERT INTO cooperative_vet_requests (cooperative_id, requested_by, reason, preferred_date)
        VALUES (%s,%s,%s,%s)
    """, (coop_id, g.current_user['id'], d['reason'], d.get('preferred_date') or None))
    db.commit()
    req_id = c.lastrowid
    db.close()
    return jsonify({"id": req_id, "message": "Vet request posted ✅"})


@app.route('/cooperatives/<int:coop_id>/vet-requests', methods=['GET'])
@require_auth
def get_coop_vet_requests(coop_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM cooperative_members WHERE cooperative_id=%s AND user_id=%s", (coop_id, g.current_user['id']))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Not a member of this cooperative"}), 403
    c.execute("""
        SELECT vr.*, u.full_name AS requested_by_name, v.full_name AS vet_name
        FROM cooperative_vet_requests vr
        JOIN users u ON vr.requested_by = u.id
        LEFT JOIN users v ON vr.vet_id = v.id
        WHERE vr.cooperative_id = %s
        ORDER BY vr.created_at DESC
    """, (coop_id,))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/vet-requests', methods=['GET'])
@require_auth
@require_role('Veterinarian')
def list_vet_requests():
    province = request.args.get('province') or g.current_user.get('province')
    status = request.args.get('status', 'open')
    db = get_db()
    c = db.cursor()
    sql = """
        SELECT vr.*, co.name AS cooperative_name, co.province, co.district, co.dip_tank_location,
               u.full_name AS requested_by_name, u.phone AS requested_by_phone
        FROM cooperative_vet_requests vr
        JOIN cooperatives co ON vr.cooperative_id = co.id
        JOIN users u ON vr.requested_by = u.id
        WHERE 1=1
    """
    w, params = officers.world(g.current_user)
    sql += f" AND {w}"
    if province:
        sql += " AND co.province = %s"; params.append(province)
    if status:
        sql += " AND vr.status = %s"; params.append(status)
    sql += " ORDER BY vr.created_at DESC"
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/vet-requests/<int:req_id>/claim', methods=['PATCH'])
@require_auth
@require_role('Veterinarian')
def claim_vet_request(req_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT status FROM cooperative_vet_requests WHERE id=%s", (req_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Request not found"}), 404
    if row['status'] != 'open':
        db.close(); return jsonify({"error": f"This request is already {row['status']}"}), 409
    c.execute("UPDATE cooperative_vet_requests SET status='claimed', vet_id=%s WHERE id=%s", (g.current_user['id'], req_id))
    db.commit()
    db.close()
    return jsonify({"message": "Request claimed ✅"})


@app.route('/vet-requests/<int:req_id>/complete', methods=['PATCH'])
@require_auth
@require_role('Veterinarian')
def complete_vet_request(req_id):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT status, vet_id FROM cooperative_vet_requests WHERE id=%s", (req_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Request not found"}), 404
    if row['vet_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the vet who claimed this can mark it complete"}), 403
    if row['status'] != 'claimed':
        db.close(); return jsonify({"error": f"Request must be claimed first (currently {row['status']})"}), 409
    c.execute("UPDATE cooperative_vet_requests SET status='completed', completed_at=NOW() WHERE id=%s", (req_id,))
    db.commit()
    db.close()
    return jsonify({"message": "Request marked complete ✅"})


# ── OUTBREAKS ──────────────────────────────────────────────────
# A field report from any Vet/Police officer is NOT broadcast on its own —
# it starts verified_status='pending' and only a national-tier officer
# (or Admin) confirming it via /outbreaks/<id>/verify triggers the real
# farmer-facing alert fan-out. Unverified reports would otherwise let one
# officer's mistaken or malicious report cause a province-wide panic
# notification with no review step at all.
@app.route('/outbreaks', methods=['POST'])
@require_auth
@require_role('Veterinarian', 'Police')
def report_outbreak():
    d = request.json or {}
    if not (d.get('disease_name') or '').strip():
        return jsonify({"error": "disease_name is required"}), 400
    province = (d.get('province') or g.current_user.get('province') or '').strip()
    if not province:
        return jsonify({"error": "province is required"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("""
        INSERT INTO outbreaks (disease_name, district, province, details, affected_farms, animals_at_risk, reported_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
    """, (
        d['disease_name'], d.get('district', ''), province, d.get('details', ''),
        d.get('affected_farms', 0), d.get('animals_at_risk', ''), g.current_user['id']
    ))
    outbreak_id = c.lastrowid

    # Notify the national-tier officers who can actually verify this —
    # NOT farmers yet. See /outbreaks/<id>/verify for the fan-out that
    # happens once (if) this is confirmed.
    c.execute("""
        SELECT id FROM users
        WHERE role IN ('Veterinarian','Police') AND officer_tier='national' AND account_status='active' AND (avatar_seed <=> %s) = %s
    """, (officers.DEMO_MARKER, officers.is_demo(g.current_user)))
    reviewers = officers.reachable(c, [r['id'] for r in c.fetchall()])
    review_title = f"Verify outbreak report: {d['disease_name']}"
    review_message = f"{g.current_user['full_name']} reported {d['disease_name']} in {province}. Review and verify before it broadcasts to farmers."
    for r in reviewers:
        create_notification(c, r, 'outbreak_pending_review', review_title, review_message, related_user_id=g.current_user['id'])

    db.commit()
    db.close()
    return jsonify({"id": outbreak_id, "message": "Outbreak report submitted for verification.", "reviewers_notified": len(reviewers)})


@app.route('/outbreaks/<int:outbreak_id>/verify', methods=['PATCH'])
@require_auth
def verify_outbreak(outbreak_id):
    """Confirms or dismisses a pending outbreak report. Only a
    national-tier Vet/Police officer or Admin may do this — the whole
    point is that the person filing a report in the field isn't the one
    who gets to also decide it's true. Confirming is what actually fans
    the alert out to every farmer in the province; rejecting quietly
    closes it out (no alert, no panic) but keeps the record for audit."""
    if not (is_national_officer(g.current_user) or g.current_user['role'] == 'Admin'):
        return jsonify({"error": "Only a national-tier officer or Admin can verify an outbreak report"}), 403
    d = request.json or {}
    action = d.get('action')
    if action not in ('verify', 'reject'):
        return jsonify({"error": "action must be 'verify' or 'reject'"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM outbreaks WHERE id=%s", (outbreak_id,))
    outbreak = c.fetchone()
    if not outbreak:
        db.close(); return jsonify({"error": "Outbreak report not found"}), 404
    if outbreak['verified_status'] != 'pending':
        db.close(); return jsonify({"error": f"This report has already been {outbreak['verified_status']}"}), 409
    # A demo officer only decides demo reports and a real one real reports. Only demo farmers hear about a demo report.
    import dvs as _dvs
    reported_in_demo = _dvs.is_demo_user(c, outbreak['reported_by'])
    demo = officers.is_demo(g.current_user) or reported_in_demo
    if g.current_user['role'] != 'Admin' and officers.is_demo(g.current_user) != reported_in_demo:
        db.close(); return jsonify({"error": "Demo accounts decide demo reports, and real accounts real ones"}), 403

    new_status = 'verified' if action == 'verify' else 'rejected'
    c.execute(
        "UPDATE outbreaks SET verified_status=%s, verified_by=%s, verified_at=NOW() WHERE id=%s",
        (new_status, g.current_user['id'], outbreak_id)
    )

    notified = 0
    if action == 'verify':
        # NOW it's a real safety warning — fan out to every farmer in the
        # affected province, same alert the old unreviewed path used to
        # send immediately on report.
        c.execute("SELECT id FROM users WHERE role='Farmer' AND province=%s AND account_status='active' AND (NOT %s OR avatar_seed=%s)",
                  (outbreak['province'], demo, _dvs.DEMO_MARKER))
        farmers = c.fetchall()
        alert_title = f"{outbreak['disease_name']} outbreak — {outbreak['province']}"
        district = outbreak['district'] or ''
        alert_message = f"{outbreak['disease_name']} confirmed in {district + ', ' if district else ''}{outbreak['province']}. {outbreak['details'] or ''}".strip()
        for f in farmers:
            create_notification(c, f['id'], 'outbreak_alert', alert_title, alert_message)
        notified = len(farmers)
    else:
        create_notification(
            c, outbreak['reported_by'], 'outbreak_rejected',
            f"Outbreak not verified: {outbreak['disease_name']}",
            f"{g.current_user['full_name']} reviewed your {outbreak['disease_name']} report and could not verify it. It was not broadcast.",
            related_user_id=g.current_user['id'],
        )

    db.commit()
    db.close()
    return jsonify({"message": f"Outbreak report {new_status}", "notified_count": notified})


@app.route('/outbreaks', methods=['GET'])
@require_auth
def get_outbreaks():
    requester = g.current_user
    # Disease outbreaks are a national-broadcast concern for oversight
    # roles — a Vet/Police officer scoped to their own region for private
    # farmer data (see officer_region) still needs to see an outbreak
    # crossing in from a neighbouring province, so they default to every
    # province unless they explicitly narrow it down. Everyone else
    # (Farmer etc.) still defaults to their own province.
    if requester['role'] in ('Veterinarian', 'Police'):
        province = request.args.get('province')
    else:
        province = request.args.get('province') or requester.get('province')
    status = request.args.get('status', 'active')
    # Only a verified outbreak is a real, confirmed warning — that's what
    # everyone (Farmer included) sees by default. An officer reviewing the
    # queue explicitly asks for the other states; a Farmer passing the
    # same query param is ignored, not trusted to self-select "pending".
    requested_verified = request.args.get('verified_status')
    if requested_verified and requester['role'] in ('Veterinarian', 'Police', 'Admin'):
        verified_status = requested_verified
    else:
        verified_status = 'verified'
    db = get_db()
    c = db.cursor()
    sql = """
        SELECT o.*, u.full_name AS reported_by_name
        FROM outbreaks o JOIN users u ON o.reported_by = u.id
        WHERE o.verified_status = %s
    """
    params = [verified_status]
    if not officers.is_demo(requester):     # reported or confirmed in a demo: not a real warning
        sql += " AND NOT (u.avatar_seed <=> %s) AND NOT EXISTS (SELECT 1 FROM users dv WHERE dv.id=o.verified_by AND dv.avatar_seed=%s)"
        params += [officers.DEMO_MARKER] * 2
    else:
        w, wa = officers.world(requester)
        sql += f" AND {w}"; params += wa
    if province:
        sql += " AND o.province = %s"; params.append(province)
    if status:
        sql += " AND o.status = %s"; params.append(status)
    sql += " ORDER BY o.created_at DESC"
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/outbreaks/<int:outbreak_id>', methods=['PATCH'])
@require_auth
@require_role('Veterinarian', 'Police')
def update_outbreak(outbreak_id):
    d = request.json or {}
    status = d.get('status')
    if status not in ('active', 'contained', 'resolved'):
        return jsonify({"error": "status must be active, contained, or resolved"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT reported_by FROM outbreaks WHERE id=%s", (outbreak_id,))
    row = c.fetchone()
    if not row:
        db.close(); return jsonify({"error": "Outbreak not found"}), 404
    if row['reported_by'] != g.current_user['id'] and g.current_user['role'] != 'Police':
        db.close(); return jsonify({"error": "Only the reporting officer or Police can update this"}), 403
    c.execute("SELECT avatar_seed FROM users WHERE id=%s", (row['reported_by'],))
    if not officers.meets(g.current_user, c.fetchone() or {}):
        db.close(); return jsonify({"error": "Outbreak not found"}), 404
    resolved_at = "NOW()" if status in ('contained', 'resolved') else "NULL"
    c.execute(f"UPDATE outbreaks SET status=%s, resolved_at={resolved_at} WHERE id=%s", (status, outbreak_id))
    db.commit()
    db.close()
    return jsonify({"message": "Outbreak updated ✅"})


# ── VETERINARIAN OVERSIGHT ───────────────────────────────────────
@app.route('/vet/farm-registry', methods=['GET'])
@require_auth
@require_role('Veterinarian')
def vet_farm_registry():
    province = g.current_user.get('province')
    db = get_db()
    c = db.cursor()
    w, wa = officers.world(g.current_user)
    c.execute(f"""
        SELECT u.id, u.full_name, u.org_name, u.province, u.verification_status,
               COUNT(a.id) AS animal_count
        FROM users u LEFT JOIN animals a ON a.owner_id = u.id
        WHERE u.role = 'Farmer' AND u.province = %s AND {w}
        GROUP BY u.id
        ORDER BY u.full_name
    """, (province, *wa))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


@app.route('/vet/reporting-health', methods=['GET'])
@require_auth
@require_role('Veterinarian')
def vet_reporting_health():
    province = g.current_user.get('province')
    db = get_db()
    c = db.cursor()
    w, wa = officers.world(g.current_user)
    c.execute(f"SELECT COUNT(*) AS total FROM users u WHERE u.role='Farmer' AND u.province=%s AND {w}", (province, *wa))
    total_farmers = c.fetchone()['total']
    rows = []
    for i in range(6, -1, -1):
        c.execute(f"""
            SELECT COUNT(DISTINCT a.owner_id) AS reporting
            FROM health_events he
            JOIN animals a ON he.animal_id = a.id
            JOIN users u ON a.owner_id = u.id
            WHERE u.role = 'Farmer' AND u.province = %s AND {w}
              AND DATE(he.event_date) = DATE(DATE_SUB(NOW(), INTERVAL %s DAY))
        """, (province, *wa, i))
        reporting = c.fetchone()['reporting']
        pct = round((reporting / total_farmers) * 100) if total_farmers else 0
        rows.append({
            "day": (datetime.datetime.now() - datetime.timedelta(days=i)).strftime('%a'),
            "sync": pct,
        })
    db.close()
    return jsonify(rows)


@app.route('/vet/cert-queue', methods=['GET'])
@require_auth
@require_role('Veterinarian')
def vet_cert_queue():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT COUNT(DISTINCT c.id) AS total
        FROM conversations c
        JOIN conversation_messages cm ON cm.conversation_id = c.id
        WHERE c.category = 'Trade Certification'
          AND (c.user_a_id = %s OR c.user_b_id = %s)
          AND cm.sender_id != %s AND cm.read_at IS NULL
    """, (g.current_user['id'], g.current_user['id'], g.current_user['id']))
    total = c.fetchone()['total']
    db.close()
    return jsonify({"pending": total})


# ── ORDERS (Supplier fulfillment) ─────────────────────────────────
@app.route('/orders', methods=['POST'])
@require_auth
@require_role('Farmer')
@require_verified
def place_order():
    d = request.json or {}
    listing_id = d.get('listing_id')
    quantity = d.get('quantity')
    if not listing_id or not quantity or float(quantity) <= 0:
        return jsonify({"error": "listing_id and a positive quantity are required"}), 400
    quantity = float(quantity)
    db = get_db()
    c = db.cursor()
    c.execute("SELECT user_id, category, status, quantity, unit FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    if listing['category'] not in ('medicine', 'equipment'):
        db.close(); return jsonify({"error": "Orders are only for medicine/equipment listings — use a bid for livestock or feed"}), 400
    if listing['status'] != 'available':
        db.close(); return jsonify({"error": "This listing is no longer available"}), 409
    import listing_photos as _lp
    if _lp.is_hidden(c, listing_id):
        db.close(); return jsonify({"error": _lp.HIDDEN_MSG}), 409
    if quantity > float(listing['quantity']):
        db.close(); return jsonify({"error": f"Only {listing['quantity']} {listing['unit']} left in stock"}), 400

    # Decrement stock atomically — the WHERE guard means a second request
    # racing this one can't oversell what a first request already claimed;
    # a 0-row update means someone else took the remaining stock first.
    # MySQL evaluates a multi-column SET left to right, so by the time the
    # `status` expression runs, `quantity` already holds the POST-decrement
    # value — referencing it as `quantity - %s` again here would subtract
    # twice and flip small orders to 'withdrawn' incorrectly.
    c.execute("""
        UPDATE marketplace_listings
        SET quantity = quantity - %s,
            status = IF(quantity <= 0, 'withdrawn', status)
        WHERE id=%s AND quantity >= %s
    """, (quantity, listing_id, quantity))
    if c.rowcount == 0:
        db.close(); return jsonify({"error": "Stock just ran out on this listing — try a smaller quantity"}), 409

    c.execute("""
        INSERT INTO orders (listing_id, farmer_id, supplier_id, quantity)
        VALUES (%s,%s,%s,%s)
    """, (listing_id, g.current_user['id'], listing['user_id'], quantity))
    order_id = c.lastrowid
    db.commit()
    db.close()
    return jsonify({"id": order_id, "message": "Order placed ✅"})


@app.route('/orders/mine', methods=['GET'])
@require_auth
def get_my_orders():
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    if requester['role'] == 'Supplier':
        c.execute("""
            SELECT o.*, l.product_name, u.full_name AS farmer_name
            FROM orders o
            JOIN marketplace_listings l ON o.listing_id = l.id
            JOIN users u ON o.farmer_id = u.id
            WHERE o.supplier_id = %s
            ORDER BY o.created_at DESC
        """, (requester['id'],))
    else:
        c.execute("""
            SELECT o.*, l.product_name, u.full_name AS supplier_name
            FROM orders o
            JOIN marketplace_listings l ON o.listing_id = l.id
            JOIN users u ON o.supplier_id = u.id
            WHERE o.farmer_id = %s
            ORDER BY o.created_at DESC
        """, (requester['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify(rows)


def _advance_order(order_id, from_status, to_status, timestamp_col):
    db = get_db()
    c = db.cursor()
    c.execute("SELECT supplier_id, status FROM orders WHERE id=%s", (order_id,))
    order = c.fetchone()
    if not order:
        db.close(); return jsonify({"error": "Order not found"}), 404
    if order['supplier_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the supplier can update this order"}), 403
    if order['status'] != from_status:
        db.close(); return jsonify({"error": f"Order must be {from_status} first (currently {order['status']})"}), 409
    c.execute(f"UPDATE orders SET status=%s, {timestamp_col}=NOW() WHERE id=%s", (to_status, order_id))
    db.commit()
    db.close()
    return jsonify({"message": f"Order marked {to_status} ✅"})


@app.route('/orders/<int:order_id>/dispatch', methods=['PATCH'])
@require_auth
@require_role('Supplier')
def dispatch_order(order_id):
    return _advance_order(order_id, 'pending', 'dispatched', 'dispatched_at')


@app.route('/orders/<int:order_id>/deliver', methods=['PATCH'])
@require_auth
@require_role('Supplier')
def deliver_order(order_id):
    return _advance_order(order_id, 'dispatched', 'delivered', 'delivered_at')


@app.route('/orders/<int:order_id>/cancel', methods=['PATCH'])
@require_auth
@require_role('Supplier')
def cancel_order(order_id):
    """A supplier who genuinely can't fulfill a pending order (stock turned
    out to be wrong, damaged batch, ...) cancels it — the reserved quantity
    goes back on the shelf so the listing isn't stuck showing stock that was
    never actually going to ship."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT supplier_id, status, listing_id, quantity FROM orders WHERE id=%s", (order_id,))
    order = c.fetchone()
    if not order:
        db.close(); return jsonify({"error": "Order not found"}), 404
    if order['supplier_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the supplier can cancel this order"}), 403
    if order['status'] != 'pending':
        db.close(); return jsonify({"error": f"Order must be pending to cancel (currently {order['status']})"}), 409
    c.execute("UPDATE orders SET status='cancelled' WHERE id=%s", (order_id,))
    c.execute("""
        UPDATE marketplace_listings
        SET quantity = quantity + %s, status = IF(status='withdrawn', 'available', status)
        WHERE id=%s
    """, (order['quantity'], order['listing_id']))
    db.commit()
    db.close()
    return jsonify({"message": "Order cancelled — stock returned to your listing"})


@app.route('/listings/<int:listing_id>/restock', methods=['PATCH'])
@require_auth
def restock_listing(listing_id):
    """Bumps up a listing's remaining quantity — the counterpart to the
    stock that /orders quietly decrements. Restores 'available' status if
    the listing had gone out of stock. Owner-only, and only for the
    per-unit categories stock actually applies to."""
    d = request.json or {}
    try:
        add_quantity = float(d.get('add_quantity') or 0)
    except (TypeError, ValueError):
        add_quantity = 0
    if add_quantity <= 0:
        return jsonify({"error": "add_quantity must be a positive number"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT user_id, category, status FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    if listing['user_id'] != g.current_user['id']:
        db.close(); return jsonify({"error": "Only the listing owner can restock it"}), 403
    if listing['category'] not in ('medicine', 'equipment', 'feed'):
        db.close(); return jsonify({"error": "Restocking only applies to medicine, equipment or feed listings"}), 400
    if listing['status'] == 'sold':
        db.close(); return jsonify({"error": "This listing is already sold"}), 409
    c.execute("""
        UPDATE marketplace_listings
        SET quantity = quantity + %s, status = IF(status='withdrawn', 'available', status)
        WHERE id=%s
    """, (add_quantity, listing_id))
    db.commit()
    db.close()
    return jsonify({"message": "Restocked ✅"})


@app.route('/supplier/demand', methods=['GET'])
@require_auth
@require_role('Supplier')
def supplier_demand():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT YEARWEEK(created_at, 3) AS yw, MIN(DATE(created_at)) AS week_start, COUNT(*) AS orders
        FROM orders
        WHERE supplier_id = %s AND created_at >= DATE_SUB(NOW(), INTERVAL 6 WEEK)
        GROUP BY yw
        ORDER BY yw ASC
    """, (g.current_user['id'],))
    rows = c.fetchall()
    db.close()
    return jsonify([{"week": r['week_start'].strftime('%b %d'), "orders": r['orders']} for r in rows])


@app.route('/supplier/fulfillment-rate', methods=['GET'])
@require_auth
@require_role('Supplier')
def supplier_fulfillment_rate():
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT status, COUNT(*) AS total FROM orders
        WHERE supplier_id = %s AND status IN ('dispatched','delivered','cancelled')
        GROUP BY status
    """, (g.current_user['id'],))
    counts = {r['status']: r['total'] for r in c.fetchall()}
    db.close()
    resolved = counts.get('dispatched', 0) + counts.get('delivered', 0) + counts.get('cancelled', 0)
    if resolved == 0:
        return jsonify({"rate": None, "message": "No resolved orders yet"})
    rate = round((counts.get('delivered', 0) / resolved) * 100)
    return jsonify({"rate": rate})


# ── FEED ANALYZER ─────────────────────────────────────────────
# Nutrition reference data — public, not user-specific, so no auth required.
@app.route('/feed', methods=['GET'])
def get_all_feeds():
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM feed_types")
    feeds = c.fetchall()
    db.close()
    return jsonify(feeds)


@app.route('/feed/search', methods=['GET'])
def search_feed():
    q = request.args.get('q', '')
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM feed_types WHERE name LIKE %s OR suitable_for LIKE %s", (f'%{q}%', f'%{q}%'))
    results = c.fetchall()
    db.close()
    return jsonify(results)


# Ration Builder — this is what makes Feed Analyzer more than a nutrition
# lookup table: it computes what THIS animal actually needs (species +
# live weight + age → daily protein/energy target, standard maintenance
# formulas scaled by growth stage) and prices a chosen ration against real
# PFUMA/INOTHO Marketplace listings, not generic numbers.
RATION_SUPPORTED_SPECIES = {'Cattle', 'Goat'}

# Maintenance requirement coefficients per kg^0.75 of live weight.
# Goats need slightly more CP and less ME per unit metabolic weight than
# cattle — standard small-ruminant vs. large-ruminant maintenance ratios.
_MAINTENANCE = {
    'Cattle': {'energy_mj': 0.50, 'protein_g': 3.5},
    'Goat':   {'energy_mj': 0.45, 'protein_g': 3.8},
}

# Growth-stage multiplier on top of maintenance — young growing stock need
# substantially more energy/protein per kg bodyweight than mature animals.
def _life_stage(birth_date):
    if not birth_date:
        return 'adult', 1.0
    if isinstance(birth_date, str):
        birth_date = datetime.date.fromisoformat(birth_date)
    age_months = (datetime.date.today() - birth_date).days / 30.44
    if age_months < 6:
        return 'young', 1.8
    if age_months < 18:
        return 'growing', 1.4
    return 'adult', 1.0


def _compute_requirement(species, weight_kg):
    coef = _MAINTENANCE.get(species, _MAINTENANCE['Cattle'])
    metabolic_weight = float(weight_kg) ** 0.75
    return coef['energy_mj'] * metabolic_weight, coef['protein_g'] * metabolic_weight


def _nutrient_status(total, target):
    if target <= 0:
        return 'balanced'
    ratio = total / target
    if ratio < 0.9:
        return 'deficient'
    if ratio > 1.15:
        return 'excess'
    return 'balanced'


def _best_market_price(db_cursor, feed_name):
    """Cheapest live 'available' Marketplace listing whose product name
    matches this feed — real local pricing instead of a generic number."""
    db_cursor.execute("""
        SELECT ml.id AS listing_id, ml.price, ml.unit, u.full_name AS supplier_name, u.province
        FROM marketplace_listings ml
        JOIN users u ON u.id = ml.user_id
        WHERE ml.category = 'feed' AND ml.status = 'available' AND ml.product_name LIKE %s
          AND COALESCE(ml.photos_updated_at, ml.created_at) >= NOW() - INTERVAL 45 DAY  -- not hidden for old photos (listing_photos.py)
        ORDER BY ml.price ASC LIMIT 1
    """, (f'%{feed_name}%',))
    return db_cursor.fetchone()


def _load_animal_for_ration(c, animal_id):
    c.execute("SELECT id, owner_id, name, species, current_weight, birth_date FROM animals WHERE id = %s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        return None, (jsonify({"error": "Animal not found"}), 404)
    if g.current_user['role'] not in ('Veterinarian', 'Police', 'Admin') and animal['owner_id'] != g.current_user['id']:
        return None, (jsonify({"error": "You can only build rations for your own animals"}), 403)
    if animal['species'] not in RATION_SUPPORTED_SPECIES:
        return None, (jsonify({"error": f"Ration planning currently supports Cattle and Goat only (this animal is {animal['species']})"}), 400)
    if not animal['current_weight']:
        return None, (jsonify({"error": "This animal has no recorded weight yet — add one in Herd Management first"}), 400)
    return animal, None


@app.route('/feed/requirements', methods=['GET'])
@require_auth
def feed_requirements():
    animal_id = request.args.get('animal_id')
    if not animal_id:
        return jsonify({"error": "animal_id is required"}), 400
    db = get_db()
    c = db.cursor()
    animal, error = _load_animal_for_ration(c, animal_id)
    if error:
        db.close()
        return error

    life_stage, stage_mult = _life_stage(animal['birth_date'])
    energy_mj, protein_g = _compute_requirement(animal['species'], animal['current_weight'])
    db.close()
    return jsonify({
        "animal_id": animal['id'],
        "animal_name": animal['name'],
        "species": animal['species'],
        "weight_kg": float(animal['current_weight']),
        "life_stage": life_stage,
        "stage_multiplier": stage_mult,
        "target_energy_mj": round(energy_mj * stage_mult, 2),
        "target_protein_g": round(protein_g * stage_mult, 2),
    })


@app.route('/feed/prices', methods=['GET'])
def feed_prices():
    """Feed reference data enriched with live Marketplace pricing, so a
    farmer sees what each feed actually costs from real PFUMA/INOTHO suppliers
    right now, not just its nutrient content."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT * FROM feed_types")
    feeds = c.fetchall()
    for feed in feeds:
        listing = _best_market_price(c, feed['name'])
        feed['market_price'] = listing
    db.close()
    return jsonify(feeds)


@app.route('/feed/plan', methods=['POST'])
@require_auth
def create_feed_plan():
    d = request.json or {}
    animal_id = d.get('animal_id')
    items_in = d.get('items') or []
    if not animal_id or not items_in:
        return jsonify({"error": "animal_id and at least one feed item are required"}), 400

    db = get_db()
    c = db.cursor()
    animal, error = _load_animal_for_ration(c, animal_id)
    if error:
        db.close()
        return error

    life_stage, stage_mult = _life_stage(animal['birth_date'])
    energy_mj, protein_g = _compute_requirement(animal['species'], animal['current_weight'])
    target_energy_mj = round(energy_mj * stage_mult, 2)
    target_protein_g = round(protein_g * stage_mult, 2)

    feed_ids = [i['feed_type_id'] for i in items_in if i.get('feed_type_id')]
    if not feed_ids:
        db.close()
        return jsonify({"error": "No valid feed items supplied"}), 400
    placeholders = ','.join(['%s'] * len(feed_ids))
    c.execute(f"SELECT * FROM feed_types WHERE id IN ({placeholders})", feed_ids)
    feed_lookup = {f['id']: f for f in c.fetchall()}

    line_items, total_protein_g, total_energy_mj, total_cost = [], 0.0, 0.0, 0.0
    for i in items_in:
        feed = feed_lookup.get(i.get('feed_type_id'))
        qty_kg = float(i.get('qty_kg') or 0)
        if not feed or qty_kg <= 0:
            continue
        item_protein_g = qty_kg * 1000 * (float(feed['protein_percent'] or 0) / 100)
        item_energy_mj = qty_kg * float(feed['energy_mj'] or 0)
        listing = _best_market_price(c, feed['name'])
        unit_cost = float(listing['price']) if listing else None
        line_cost = round(unit_cost * qty_kg, 2) if unit_cost is not None else 0.0
        total_protein_g += item_protein_g
        total_energy_mj += item_energy_mj
        total_cost += line_cost
        line_items.append({
            "feed_type_id": feed['id'],
            "name": feed['name'],
            "qty_kg": qty_kg,
            "protein_g": round(item_protein_g, 1),
            "energy_mj": round(item_energy_mj, 1),
            "unit_cost_usd": unit_cost,
            "line_cost_usd": line_cost,
            "priced": listing is not None,
            "supplier_name": listing['supplier_name'] if listing else None,
        })

    if not line_items:
        db.close()
        return jsonify({"error": "No valid feed items supplied"}), 400

    protein_status = _nutrient_status(total_protein_g, target_protein_g)
    energy_status = _nutrient_status(total_energy_mj, target_energy_mj)

    c.execute("""
        INSERT INTO feeding_plans
          (animal_id, owner_id, species, weight_kg, life_stage, target_protein_g, target_energy_mj,
           items, total_protein_g, total_energy_mj, total_cost_usd, protein_status, energy_status)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        animal['id'], animal['owner_id'], animal['species'], animal['current_weight'], life_stage,
        target_protein_g, target_energy_mj, json.dumps(line_items),
        round(total_protein_g, 1), round(total_energy_mj, 1), round(total_cost, 2),
        protein_status, energy_status,
    ))
    plan_id = c.lastrowid
    # Feeds the animal's running cost-to-date, which the Herd view already
    # displays but had nothing populating it until now.
    c.execute("UPDATE animals SET cost_to_date = cost_to_date + %s WHERE id = %s", (round(total_cost, 2), animal['id']))
    db.commit()
    db.close()

    return jsonify({
        "id": plan_id,
        "animal_id": animal['id'],
        "animal_name": animal['name'],
        "species": animal['species'],
        "weight_kg": float(animal['current_weight']),
        "life_stage": life_stage,
        "target_protein_g": target_protein_g,
        "target_energy_mj": target_energy_mj,
        "total_protein_g": round(total_protein_g, 1),
        "total_energy_mj": round(total_energy_mj, 1),
        "total_cost_usd": round(total_cost, 2),
        "protein_status": protein_status,
        "energy_status": energy_status,
        "items": line_items,
        "created_at": datetime.datetime.now().isoformat(),
    }), 201


@app.route('/feed/plans', methods=['GET'])
@require_auth
def list_feed_plans():
    animal_id = request.args.get('animal_id')
    db = get_db()
    c = db.cursor()
    if animal_id:
        animal, error = _load_animal_for_ration(c, animal_id)
        if error:
            db.close()
            return error
        c.execute("SELECT * FROM feeding_plans WHERE animal_id = %s ORDER BY created_at DESC", (animal_id,))
    else:
        c.execute("SELECT * FROM feeding_plans WHERE owner_id = %s ORDER BY created_at DESC LIMIT 50", (g.current_user['id'],))
    plans = c.fetchall()
    db.close()
    for p in plans:
        p['items'] = json.loads(p['items'])
    return jsonify(plans)


# ── AUTO-FORMULATE (least-cost ration) ──────────────────────────
# Until now the Ration Builder only told a farmer whether the ration THEY
# guessed was balanced — it never told them what to actually feed. This
# answers that: search every currently live-priced feed and find the
# cheapest combination that hits this animal's real protein+energy target,
# using the same two-feed blending maths ("Pearson Square") an animal
# nutritionist works out by hand — just run across every real priced feed
# instead of two guessed ones, and picking the cheapest feasible result.
def _least_cost_formulate(species, target_protein_g, target_energy_mj, priced_feeds):
    candidates = [f for f in priced_feeds if species in (f['suitable_for'] or '').split(',')]
    best = None

    def consider(items, total_protein, total_energy, cost):
        nonlocal best
        if best is None or cost < best['cost']:
            best = {"items": items, "protein": total_protein, "energy": total_energy, "cost": cost}

    # Single-feed fallback — enough of ONE feed alone to clear whichever
    # nutrient is the binding constraint. Rejected if that overshoots the
    # OTHER nutrient too far past target — a cheap feed that happens to
    # dump 2x the protein an animal needs isn't a real recommendation,
    # it's just wasted feed money dressed up as a low daily total.
    for f in candidates:
        gp = float(f['protein_percent'] or 0) * 10   # g protein / kg
        ge = float(f['energy_mj'] or 0)               # MJ / kg
        if gp <= 0 and ge <= 0:
            continue
        need_kg = 0.0
        if gp > 0:
            need_kg = max(need_kg, target_protein_g / gp)
        if ge > 0:
            need_kg = max(need_kg, target_energy_mj / ge)
        if need_kg <= 0:
            continue
        protein_total, energy_total = gp * need_kg, ge * need_kg
        if target_protein_g > 0 and protein_total / target_protein_g > 1.3:
            continue
        if target_energy_mj > 0 and energy_total / target_energy_mj > 1.3:
            continue
        price = float(f['market_price']['price'])
        consider([{"feed": f, "qty_kg": need_kg}], protein_total, energy_total, price * need_kg)

    # Two-feed blends — exact solve for the quantities of each that hit
    # BOTH targets simultaneously (Cramer's rule on the 2x2 system), kept
    # only when both quantities come out non-negative.
    for i in range(len(candidates)):
        for j in range(i + 1, len(candidates)):
            fa, fb = candidates[i], candidates[j]
            gpa, gea = float(fa['protein_percent'] or 0) * 10, float(fa['energy_mj'] or 0)
            gpb, geb = float(fb['protein_percent'] or 0) * 10, float(fb['energy_mj'] or 0)
            det = gpa * geb - gpb * gea
            if abs(det) < 1e-9:
                continue
            xa = (target_protein_g * geb - target_energy_mj * gpb) / det
            xb = (gpa * target_energy_mj - gea * target_protein_g) / det
            if xa < -1e-6 or xb < -1e-6:
                continue
            xa, xb = max(xa, 0), max(xb, 0)
            items = []
            if xa > 0.01:
                items.append({"feed": fa, "qty_kg": xa})
            if xb > 0.01:
                items.append({"feed": fb, "qty_kg": xb})
            if not items:
                continue
            price_a, price_b = float(fa['market_price']['price']), float(fb['market_price']['price'])
            consider(items, gpa * xa + gpb * xb, gea * xa + geb * xb, price_a * xa + price_b * xb)

    return best


@app.route('/feed/formulate', methods=['GET'])
@require_auth
def feed_formulate():
    animal_id = request.args.get('animal_id')
    if not animal_id:
        return jsonify({"error": "animal_id is required"}), 400
    db = get_db()
    c = db.cursor()
    animal, error = _load_animal_for_ration(c, animal_id)
    if error:
        db.close()
        return error

    life_stage, stage_mult = _life_stage(animal['birth_date'])
    energy_mj, protein_g = _compute_requirement(animal['species'], animal['current_weight'])
    target_energy_mj = round(energy_mj * stage_mult, 2)
    target_protein_g = round(protein_g * stage_mult, 2)

    c.execute("SELECT * FROM feed_types")
    priced = []
    for f in c.fetchall():
        listing = _best_market_price(c, f['name'])
        if listing:
            f['market_price'] = listing
            priced.append(f)
    db.close()

    base = {
        "animal_id": animal['id'], "animal_name": animal['name'], "species": animal['species'],
        "life_stage": life_stage, "target_protein_g": target_protein_g, "target_energy_mj": target_energy_mj,
    }

    if not priced:
        return jsonify({**base, "feasible": False,
            "message": "No feeds have a live PFUMA/INOTHO supplier price right now — ask a Supplier to list one, or build the ration manually below."})

    best = _least_cost_formulate(animal['species'], target_protein_g, target_energy_mj, priced)
    if not best:
        return jsonify({**base, "feasible": False,
            "message": "None of the currently-priced feeds can reach this animal's target together — a higher-protein feed needs listing on the Marketplace, or build the ration manually below."})

    items = [{
        "feed_type_id": it['feed']['id'], "name": it['feed']['name'],
        "qty_kg": round(it['qty_kg'], 2),
        "unit_cost_usd": float(it['feed']['market_price']['price']),
        "line_cost_usd": round(it['qty_kg'] * float(it['feed']['market_price']['price']), 2),
        "supplier_name": it['feed']['market_price']['supplier_name'],
    } for it in best['items']]

    return jsonify({
        **base, "feasible": True, "items": items,
        "total_protein_g": round(best['protein'], 1),
        "total_energy_mj": round(best['energy'], 1),
        "total_cost_usd": round(best['cost'], 2),
        "protein_status": _nutrient_status(best['protein'], target_protein_g),
        "energy_status": _nutrient_status(best['energy'], target_energy_mj),
    })


# ── DRY-SEASON FEED BUDGET ───────────────────────────────────────
# The real, recurring crisis for Zimbabwean farmers — especially communal/
# peasant herders with no purchased ration year-round — isn't "is today's
# feed balanced", it's "will my herd survive the dry season before the
# rains come back". This sizes that: total dry-matter tonnage the whole
# herd needs to get through N months, and what that costs at real
# PFUMA/INOTHO feed listings, so a farmer can start sourcing before the
# veld runs out rather than after animals start losing condition.
# %BW/day dry-matter intake standard for grazing ruminants on
# maintenance rations (small ruminants eat proportionally more per kg
# bodyweight than cattle).
_DRY_SEASON_DMI_PCT = {'Cattle': 0.025, 'Goat': 0.03, 'Sheep': 0.03}


@app.route('/feed/dry-season-budget', methods=['GET'])
@require_auth
def dry_season_budget():
    try:
        months = float(request.args.get('months', 3))
    except ValueError:
        return jsonify({"error": "months must be a number"}), 400
    if months <= 0 or months > 12:
        return jsonify({"error": "months must be between 0 and 12"}), 400
    days = months * 30.44

    db = get_db()
    c = db.cursor()
    # Only the herd this farmer still has to feed — an animal with a
    # 'sold' marketplace listing already belongs to its buyer and doesn't
    # belong in a survival budget for THIS herd.
    c.execute("""
        SELECT species, current_weight FROM animals
        WHERE owner_id = %s AND species IN ('Cattle','Goat','Sheep')
          AND current_weight IS NOT NULL AND current_weight > 0
          AND id NOT IN (SELECT animal_id FROM marketplace_listings WHERE status = 'sold' AND animal_id IS NOT NULL)
    """, (g.current_user['id'],))
    by_species = {}
    for r in c.fetchall():
        by_species.setdefault(r['species'], []).append(float(r['current_weight']))

    breakdown, total_dm_kg, total_cost, any_unpriced = [], 0.0, 0.0, False
    for species, dmi_pct in _DRY_SEASON_DMI_PCT.items():
        weights = by_species.get(species)
        if not weights:
            continue
        species_dm_kg = sum(w * dmi_pct * days for w in weights)
        total_dm_kg += species_dm_kg
        c.execute("""
            SELECT ft.name, ml.price, u.full_name AS supplier_name
            FROM feed_types ft
            JOIN marketplace_listings ml ON ml.category = 'feed' AND ml.status = 'available'
               AND COALESCE(ml.photos_updated_at, ml.created_at) >= NOW() - INTERVAL 45 DAY
               AND ml.product_name LIKE CONCAT('%%', ft.name, '%%')
            JOIN users u ON u.id = ml.user_id
            WHERE ft.category IN ('roughage','energy') AND ft.suitable_for LIKE %s
            ORDER BY ml.price ASC LIMIT 1
        """, (f'%{species}%',))
        cheapest = c.fetchone()
        species_cost = None
        if cheapest:
            species_cost = round(species_dm_kg * float(cheapest['price']), 2)
            total_cost += species_cost
        else:
            any_unpriced = True
        breakdown.append({
            "species": species,
            "animal_count": len(weights),
            "total_dm_kg": round(species_dm_kg, 1),
            "cheapest_feed": {
                "name": cheapest['name'], "price_per_kg_usd": float(cheapest['price']),
                "supplier_name": cheapest['supplier_name'],
            } if cheapest else None,
            "estimated_cost_usd": species_cost,
        })
    db.close()

    return jsonify({
        "months": months,
        "days": round(days),
        "herd_empty": len(breakdown) == 0,
        "species_breakdown": breakdown,
        "total_dm_kg": round(total_dm_kg, 1),
        "total_estimated_cost_usd": round(total_cost, 2),
        "any_species_unpriced": any_unpriced,
    })


# ── DASHBOARD ─────────────────────────────────────────────────
@app.route('/dashboard/<int:user_id>', methods=['GET'])
@require_auth
def get_dashboard(user_id):
    requester = g.current_user
    if user_id != requester['id']:
        if requester['role'] != 'Police':
            return jsonify({"error": "Not authorized to view this dashboard"}), 403
        if not is_national_officer(requester):
            db = get_db(); c = db.cursor()
            c.execute("SELECT province FROM users WHERE id=%s", (user_id,))
            target = c.fetchone()
            db.close()
            if not target or target['province'] != officer_region(requester):
                return jsonify({"error": "Not authorized to view this dashboard"}), 403
    db = get_db()
    c = db.cursor()
    # Herd Value/count means the herd currently owned — an animal with a
    # 'sold' marketplace listing has already changed hands and shouldn't
    # count toward this owner's stats, even if owner_id hasn't caught up.
    c.execute("""
        SELECT COUNT(*) as total FROM animals a WHERE a.owner_id = %s
          AND a.id NOT IN (SELECT animal_id FROM marketplace_listings WHERE status = 'sold' AND animal_id IS NOT NULL)
    """, (user_id,))
    animals_count = c.fetchone()['total']
    c.execute("SELECT COUNT(*) as total FROM marketplace_listings WHERE user_id = %s AND status = 'available'", (user_id,))
    listings_count = c.fetchone()['total']
    c.execute("SELECT COUNT(*) as total FROM messages WHERE case_id IN (SELECT id FROM vet_cases WHERE farmer_id = %s)", (user_id,))
    messages_count = c.fetchone()['total']
    rates = get_market_rates()
    cattle_rate = rates.get('Cattle', DEFAULT_LIVESTOCK_PRICE_PER_KG_USD['Cattle'])
    c.execute(f"""
        SELECT SUM(current_weight * CASE species
            WHEN 'Cattle' THEN {cattle_rate} WHEN 'Goat' THEN {rates.get('Goat', cattle_rate)}
            WHEN 'Sheep'  THEN {rates.get('Sheep', cattle_rate)} WHEN 'Pig'  THEN {rates.get('Pig', cattle_rate)}
            ELSE {cattle_rate} END) as total_value
        FROM animals WHERE owner_id = %s
          AND id NOT IN (SELECT animal_id FROM marketplace_listings WHERE status = 'sold' AND animal_id IS NOT NULL)
    """, (user_id,))
    row = c.fetchone()
    total_value = float(row['total_value'] or 0)
    db.close()
    return jsonify({
        "animals":      animals_count,
        "listings":     listings_count,
        "messages":     messages_count,
        "total_value":  total_value
    })


# ── VET CASES ─────────────────────────────────────────────────
@app.route('/cases', methods=['GET'])
@require_auth
def get_cases():
    requester = g.current_user
    db = get_db()
    c = db.cursor()
    sql = """
        SELECT vc.*, u.full_name as farmer_name, u.phone as farmer_phone,
               a.name as animal_name
        FROM vet_cases vc
        JOIN users u ON vc.farmer_id = u.id
        LEFT JOIN animals a ON vc.animal_id = a.id
        WHERE 1=1
    """
    params = []
    if requester['role'] == 'Farmer':
        sql += " AND vc.farmer_id = %s"; params.append(requester['id'])
    elif requester['role'] == 'Veterinarian':
        sql += " AND (vc.vet_id = %s OR vc.vet_id IS NULL)"; params.append(requester['id'])
    elif requester['role'] != 'Police':
        db.close()
        return jsonify({"error": "Not authorized to view cases"}), 403
    w, wa = officers.world(requester)
    c.execute(f"{sql} AND {w}", params + wa)
    cases = officers.hide_names(c.fetchall(), 'farmer_id', 'farmer_name', 'farmer_phone')
    db.close()
    return jsonify(cases)


# ── USER RATINGS (trust between trading parties) ──────────────────
# A rating can only be left for a real, completed deal the rater was a
# party to — never an open review box — so every star traces back to a
# sale/order/visit/transfer the platform itself recorded. Police and Admin
# are never rated: they're regulators/overseers, and letting
# the people they clear or block rate them would invite revenge ratings.
RATEABLE_ROLES = ('Farmer', 'Buyer', 'Supplier', 'Veterinarian')
RATING_WINDOW_DAYS = 30
# Below this many ratings the average isn't published — one bad (or one
# friendly) review shouldn't define a brand-new account.
MIN_RATINGS_FOR_AVERAGE = 3
LOW_RATING_FLAG = 2.0


def _rateable_deals(c, user_id, context_type=None, context_id=None):
    """Every completed deal `user_id` was a party to, inside the rating
    window, with the other party still rateable and not yet rated by
    `user_id` for that deal. Passing context_type/context_id narrows it to
    one deal — that's how create_rating() checks eligibility, so the list
    the UI offers and the rule the API enforces can't drift apart."""
    window = f"INTERVAL {RATING_WINDOW_DAYS} DAY"
    queries = {
        # Seller rates the buyer, buyer rates the seller.
        'sale': [
            f"""SELECT l.id AS context_id, b.bidder_id AS counterparty_id, l.product_name AS label, l.sold_at AS completed_at
                FROM marketplace_listings l JOIN bids b ON b.listing_id = l.id AND b.status = 'accepted'
                WHERE l.status = 'sold' AND l.user_id = %s AND l.sold_at >= NOW() - {window}""",
            f"""SELECT l.id AS context_id, l.user_id AS counterparty_id, l.product_name AS label, l.sold_at AS completed_at
                FROM marketplace_listings l JOIN bids b ON b.listing_id = l.id AND b.status = 'accepted'
                WHERE l.status = 'sold' AND b.bidder_id = %s AND l.sold_at >= NOW() - {window}""",
        ],
        # Farmer rates the supplier who delivered.
        'order': [
            f"""SELECT o.id AS context_id, o.supplier_id AS counterparty_id, l.product_name AS label, o.delivered_at AS completed_at
                FROM orders o JOIN marketplace_listings l ON o.listing_id = l.id
                WHERE o.status = 'delivered' AND o.farmer_id = %s AND o.delivered_at >= NOW() - {window}""",
        ],
        # The farmer who requested a cooperative vet visit rates the vet.
        'vet_request': [
            f"""SELECT vr.id AS context_id, vr.vet_id AS counterparty_id, LEFT(vr.reason, 80) AS label, vr.completed_at AS completed_at
                FROM cooperative_vet_requests vr
                WHERE vr.status = 'completed' AND vr.vet_id IS NOT NULL AND vr.requested_by = %s
                  AND vr.completed_at >= NOW() - {window}""",
        ],
        # Off-platform transfer: both sides rate each other.
        'transfer': [
            f"""SELECT at.id AS context_id, at.claimed_by AS counterparty_id, a.name AS label, at.claimed_at AS completed_at
                FROM animal_transfers at JOIN animals a ON at.animal_id = a.id
                WHERE at.status = 'claimed' AND at.from_owner_id = %s AND at.claimed_at >= NOW() - {window}""",
            f"""SELECT at.id AS context_id, at.from_owner_id AS counterparty_id, a.name AS label, at.claimed_at AS completed_at
                FROM animal_transfers at JOIN animals a ON at.animal_id = a.id
                WHERE at.status = 'claimed' AND at.claimed_by = %s AND at.claimed_at >= NOW() - {window}""",
        ],
    }
    deals = []
    for ctype, sqls in queries.items():
        if context_type and ctype != context_type:
            continue
        for sql in sqls:
            params = [user_id]
            if context_id is not None:
                sql += " AND " + ("l.id" if ctype == 'sale' else "o.id" if ctype == 'order'
                                  else "vr.id" if ctype == 'vet_request' else "at.id") + " = %s"
                params.append(context_id)
            c.execute(sql, params)
            for row in c.fetchall():
                row['context_type'] = ctype
                deals.append(row)

    result = []
    for d in deals:
        if not d['counterparty_id'] or d['counterparty_id'] == user_id:
            continue
        c.execute("SELECT id, full_name, role FROM users WHERE id=%s", (d['counterparty_id'],))
        cp = c.fetchone()
        if not cp or cp['role'] not in RATEABLE_ROLES:
            continue
        c.execute("SELECT id FROM user_ratings WHERE rater_id=%s AND context_type=%s AND context_id=%s",
                  (user_id, d['context_type'], d['context_id']))
        if c.fetchone():
            continue
        d['counterparty_name'] = cp['full_name']
        d['counterparty_role'] = cp['role']
        d['completed_at'] = str(d['completed_at']) if d['completed_at'] else None
        result.append(d)
    result.sort(key=lambda d: d['completed_at'] or '', reverse=True)
    return result


def rating_summaries(c, user_ids):
    """{user_id: {'count', 'average'}} from visible ratings only — the
    average is None until MIN_RATINGS_FOR_AVERAGE is reached."""
    ids = [i for i in set(user_ids) if i]
    if not ids:
        return {}
    placeholders = ','.join(['%s'] * len(ids))
    c.execute(f"""
        SELECT ratee_id, COUNT(*) AS n, AVG(stars) AS avg_stars
        FROM user_ratings WHERE status='visible' AND ratee_id IN ({placeholders})
        GROUP BY ratee_id
    """, ids)
    out = {i: {'count': 0, 'average': None} for i in ids}
    for r in c.fetchall():
        out[r['ratee_id']] = {
            'count': r['n'],
            'average': round(float(r['avg_stars']), 1) if r['n'] >= MIN_RATINGS_FOR_AVERAGE else None,
        }
    return out


def _completed_trade_count(c, user_id):
    c.execute("""
        SELECT
          (SELECT COUNT(*) FROM marketplace_listings WHERE user_id=%s AND status='sold')
        + (SELECT COUNT(*) FROM bids WHERE bidder_id=%s AND status='accepted')
        + (SELECT COUNT(*) FROM orders WHERE (supplier_id=%s OR farmer_id=%s) AND status='delivered')
        + (SELECT COUNT(*) FROM animal_transfers WHERE (from_owner_id=%s OR claimed_by=%s) AND status='claimed')
        + (SELECT COUNT(*) FROM cooperative_vet_requests WHERE vet_id=%s AND status='completed') AS n
    """, (user_id,) * 7)
    return c.fetchone()['n']


@app.route('/ratings/pending', methods=['GET'])
@require_auth
def get_pending_ratings():
    """Completed deals the current user can still rate — drives the
    "Rate your recent deals" prompt on the dashboard."""
    if g.current_user['role'] not in RATEABLE_ROLES:
        return jsonify([])
    db = get_db()
    c = db.cursor()
    deals = _rateable_deals(c, g.current_user['id'])
    db.close()
    return jsonify(deals)


@app.route('/ratings', methods=['POST'])
@require_auth
@require_verified
def create_rating():
    d = request.json or {}
    context_type = d.get('context_type')
    if context_type not in ('sale', 'order', 'vet_request', 'transfer'):
        return jsonify({"error": "context_type must be sale, order, vet_request or transfer"}), 400
    try:
        context_id = int(d.get('context_id'))
        stars = int(d.get('stars'))
    except (TypeError, ValueError):
        return jsonify({"error": "context_id and stars are required"}), 400
    if not 1 <= stars <= 5:
        return jsonify({"error": "stars must be between 1 and 5"}), 400
    comment = (d.get('comment') or '').strip()[:500] or None

    if g.current_user['role'] not in RATEABLE_ROLES:
        return jsonify({"error": "Your account type doesn't take part in ratings"}), 403

    db = get_db()
    c = db.cursor()
    deals = _rateable_deals(c, g.current_user['id'], context_type, context_id)
    if not deals:
        db.close()
        return jsonify({"error": f"You can only rate a deal you completed in the last {RATING_WINDOW_DAYS} days, once."}), 403
    deal = deals[0]
    try:
        c.execute("""
            INSERT INTO user_ratings (rater_id, ratee_id, context_type, context_id, stars, comment)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, (g.current_user['id'], deal['counterparty_id'], context_type, context_id, stars, comment))
    except pymysql.err.IntegrityError:
        db.close()
        return jsonify({"error": "You've already rated this deal"}), 409
    rating_id = c.lastrowid
    create_notification(
        c, deal['counterparty_id'], 'rating_received',
        f"New {stars}-star rating",
        f"{g.current_user['full_name']} rated your deal ({deal['label']}). You can reply from your profile.",
        related_user_id=g.current_user['id'],
    )
    db.commit()
    db.close()
    return jsonify({"id": rating_id, "message": "Thanks — your rating has been recorded ✅"})


@app.route('/users/<int:user_id>/ratings', methods=['GET'])
@require_auth
def get_user_ratings(user_id):
    """Public trust profile: star rating (once there are enough ratings),
    plus signals the platform verifies itself — verified status, completed
    trades, member-since and, for sellers, the police-clearance record."""
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, role, verification_status, created_at FROM users WHERE id=%s", (user_id,))
    user = c.fetchone()
    # Non-rateable roles 404 exactly like a missing user, so this endpoint
    # can't be used to discover Police/Admin accounts.
    if not user or user['role'] not in RATEABLE_ROLES:
        db.close()
        return jsonify({"error": "Not found"}), 404

    summary = rating_summaries(c, [user_id])[user_id]
    c.execute("""
        SELECT cleared.n AS cleared, rejected.n AS rejected FROM
          (SELECT COUNT(*) AS n FROM sale_clearances WHERE seller_id=%s AND status='cleared') cleared,
          (SELECT COUNT(*) AS n FROM sale_clearances WHERE seller_id=%s AND status='rejected') rejected
    """, (user_id, user_id))
    clr = c.fetchone()
    c.execute("""
        SELECT r.id, r.stars, r.comment, r.reply, r.replied_at, r.created_at, r.context_type,
               u.full_name AS rater_name, u.role AS rater_role
        FROM user_ratings r JOIN users u ON r.rater_id = u.id
        WHERE r.ratee_id=%s AND r.status='visible'
        ORDER BY r.created_at DESC LIMIT 20
    """, (user_id,))
    reviews = c.fetchall()
    trades = _completed_trade_count(c, user_id)
    db.close()
    for r in reviews:
        r['created_at'] = str(r['created_at'])
        r['replied_at'] = str(r['replied_at']) if r['replied_at'] else None
    resolved = clr['cleared'] + clr['rejected']
    return jsonify({
        "user_id": user_id,
        "count": summary['count'],
        "average": summary['average'],
        "min_ratings_for_average": MIN_RATINGS_FOR_AVERAGE,
        "verified": user['verification_status'] == 'verified',
        "completed_trades": trades,
        "member_since": user['created_at'].strftime('%Y-%m') if user['created_at'] else None,
        "clearances_cleared": clr['cleared'],
        "clearance_pass_rate": round(100 * clr['cleared'] / resolved) if resolved else None,
        "reviews": reviews,
    })


@app.route('/ratings/<int:rating_id>/reply', methods=['POST'])
@require_auth
def reply_to_rating(rating_id):
    reply = ((request.json or {}).get('reply') or '').strip()[:500]
    if not reply:
        return jsonify({"error": "reply is required"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT ratee_id, reply, status FROM user_ratings WHERE id=%s", (rating_id,))
    r = c.fetchone()
    if not r or r['ratee_id'] != g.current_user['id'] or r['status'] != 'visible':
        db.close(); return jsonify({"error": "Rating not found"}), 404
    if r['reply']:
        db.close(); return jsonify({"error": "You've already replied to this rating"}), 409
    c.execute("UPDATE user_ratings SET reply=%s, replied_at=NOW() WHERE id=%s", (reply, rating_id))
    db.commit()
    db.close()
    return jsonify({"message": "Reply posted ✅"})


@app.route('/admin/ratings', methods=['GET'])
@require_auth
@require_admin
def admin_list_ratings():
    """Moderation view: recent ratings (optionally one status/user) plus
    users whose visible average has dropped to LOW_RATING_FLAG or below.
    A low average only flags an account for a human to look at — it
    never suspends anyone automatically."""
    status = request.args.get('status')
    user_id = request.args.get('user_id')
    sql = """
        SELECT r.*, rater.full_name AS rater_name, rater.role AS rater_role,
               ratee.full_name AS ratee_name, ratee.role AS ratee_role
        FROM user_ratings r
        JOIN users rater ON r.rater_id = rater.id
        JOIN users ratee ON r.ratee_id = ratee.id
        WHERE 1=1
    """
    params = []
    if status in ('visible', 'hidden'):
        sql += " AND r.status=%s"; params.append(status)
    if user_id:
        sql += " AND (r.ratee_id=%s OR r.rater_id=%s)"; params += [user_id, user_id]
    sql += " ORDER BY r.created_at DESC LIMIT 200"
    db = get_db()
    c = db.cursor()
    c.execute(sql, params)
    ratings = c.fetchall()
    c.execute("""
        SELECT u.id, u.full_name, u.role, u.phone, u.account_status,
               COUNT(*) AS rating_count, ROUND(AVG(r.stars), 1) AS average
        FROM user_ratings r JOIN users u ON r.ratee_id = u.id
        WHERE r.status='visible'
        GROUP BY u.id, u.full_name, u.role, u.phone, u.account_status
        HAVING COUNT(*) >= %s AND AVG(r.stars) <= %s
        ORDER BY average ASC
    """, (MIN_RATINGS_FOR_AVERAGE, LOW_RATING_FLAG))
    flagged = c.fetchall()
    db.close()
    for r in ratings:
        r['created_at'] = str(r['created_at'])
        r['replied_at'] = str(r['replied_at']) if r['replied_at'] else None
    for f in flagged:
        f['average'] = float(f['average'])
    return jsonify({"ratings": ratings, "flagged_users": flagged})


@app.route('/admin/ratings/<int:rating_id>', methods=['PATCH'])
@require_auth
@require_admin
def admin_set_rating_status(rating_id):
    d = request.json or {}
    new_status = d.get('status')
    if new_status not in ('visible', 'hidden'):
        return jsonify({"error": "status must be 'visible' or 'hidden'"}), 400
    reason = (d.get('reason') or '').strip()[:200] or None if new_status == 'hidden' else None
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id FROM user_ratings WHERE id=%s", (rating_id,))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Rating not found"}), 404
    c.execute("UPDATE user_ratings SET status=%s, hidden_reason=%s WHERE id=%s", (new_status, reason, rating_id))
    db.commit()
    db.close()
    return jsonify({"message": f"Rating {new_status}"})


# ── ADMIN (hidden platform oversight — see require_admin above) ─────
@app.route('/admin/users', methods=['GET'])
@require_auth
@require_admin
def admin_list_users():
    role = request.args.get('role')
    province = request.args.get('province')
    verification_status = request.args.get('verification_status')
    q = request.args.get('q', '')
    # requested_by is only ever set for a Police applicant (an existing
    # officer nominating a new one) — surfacing who vouched for them is the
    # whole point of routing officer approval through Admin.
    sql = """
        SELECT u.*, r.full_name AS requested_by_name, r.badge_number AS requested_by_badge
        FROM users u LEFT JOIN users r ON u.requested_by = r.id
        WHERE 1=1
    """
    params = []
    if role:
        sql += " AND u.role = %s"; params.append(role)
    if province:
        sql += " AND u.province = %s"; params.append(province)
    if verification_status:
        sql += " AND u.verification_status = %s"; params.append(verification_status)
    if q:
        q_digits = re.sub(r'\D', '', q)
        sql += " AND (u.full_name LIKE %s OR u.org_name LIKE %s OR u.province LIKE %s"
        params += [f'%{q}%', f'%{q}%', f'%{q}%']
        if q_digits:
            sql += " OR u.phone LIKE %s"
            params.append(f'%{q_digits}%')
        sql += ")"
    sql += " ORDER BY u.created_at DESC"
    db = get_db()
    c = db.cursor()
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    # Full oversight view — deliberately not run through public_user_view(),
    # unlike the client-facing /users directory.
    for r in rows:
        r.pop('password_hash', None)
    return jsonify(rows)


@app.route('/admin/users/<int:user_id>', methods=['GET'])
@require_auth
@require_admin
def admin_get_user(user_id):
    """Single-user lookup for the Activity feed's click-through — a signup
    entry there names a person but the list endpoint above only ever
    returns a page of everyone, not one lookup by id."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT u.*, r.full_name AS requested_by_name, r.badge_number AS requested_by_badge
        FROM users u LEFT JOIN users r ON u.requested_by = r.id
        WHERE u.id=%s
    """, (user_id,))
    row = c.fetchone()
    db.close()
    if not row:
        return jsonify({"error": "User not found"}), 404
    row.pop('password_hash', None)
    return jsonify(row)


@app.route('/admin/listings/<int:listing_id>', methods=['GET'])
@require_auth
@require_admin
def admin_get_listing(listing_id):
    """Full picture of one listing for the admin panel's detail view —
    the listing itself, the seller, the linked animal (if livestock), and
    that animal's sale-clearance record (Form 392 status) if one exists."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT ml.*, u.full_name AS seller_name, u.phone AS seller_phone,
               u.national_id_number AS seller_national_id, u.province AS seller_province,
               u.district AS seller_district, u.verification_status AS seller_verification_status
        FROM marketplace_listings ml JOIN users u ON ml.user_id = u.id
        WHERE ml.id=%s
    """, (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404
    _attach_listing_photos(c, [listing])

    animal = None
    clearance = None
    if listing['animal_id']:
        c.execute("SELECT * FROM animals WHERE id=%s", (listing['animal_id'],))
        animal = c.fetchone()
        c.execute("""
            SELECT sc.*, vo.full_name AS vet_officer_name, officer.full_name AS police_officer_name
            FROM sale_clearances sc
            LEFT JOIN users vo ON sc.vet_officer_id = vo.id
            LEFT JOIN users officer ON sc.officer_id = officer.id
            WHERE sc.listing_id=%s ORDER BY sc.created_at DESC LIMIT 1
        """, (listing_id,))
        clearance = c.fetchone()

    db.close()
    return jsonify({"listing": listing, "animal": animal, "clearance": clearance})


@app.route('/admin/outbreaks/<int:outbreak_id>', methods=['GET'])
@require_auth
@require_admin
def admin_get_outbreak(outbreak_id):
    """Full picture of one outbreak report for the Activity feed's
    click-through — the report itself plus who filed it, so an admin can
    follow up without hunting through the Vet dashboard."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT o.*, u.full_name AS reported_by_name, u.phone AS reported_by_phone,
               u.role AS reported_by_role
        FROM outbreaks o JOIN users u ON o.reported_by = u.id
        WHERE o.id=%s
    """, (outbreak_id,))
    outbreak = c.fetchone()
    db.close()
    if not outbreak:
        return jsonify({"error": "Outbreak not found"}), 404
    return jsonify(outbreak)


@app.route('/admin/cooperatives/<int:coop_id>', methods=['GET'])
@require_auth
@require_admin
def admin_get_cooperative(coop_id):
    """Full picture of one cooperative for the Activity feed's
    click-through — the cooperative itself, who founded it, and its
    member roster."""
    db = get_db()
    c = db.cursor()
    c.execute("""
        SELECT co.*, u.full_name AS created_by_name, u.phone AS created_by_phone
        FROM cooperatives co JOIN users u ON co.created_by = u.id
        WHERE co.id=%s
    """, (coop_id,))
    coop = c.fetchone()
    if not coop:
        db.close(); return jsonify({"error": "Cooperative not found"}), 404
    c.execute("""
        SELECT cm.role, cm.joined_at, u.id AS user_id, u.full_name, u.phone
        FROM cooperative_members cm JOIN users u ON cm.user_id = u.id
        WHERE cm.cooperative_id=%s ORDER BY cm.role, u.full_name
    """, (coop_id,))
    members = c.fetchall()
    db.close()
    return jsonify({"cooperative": coop, "members": members})


@app.route('/admin/users/<int:user_id>/status', methods=['PATCH'])
@require_auth
@require_admin
def admin_set_user_status(user_id):
    d = request.json or {}
    new_status = d.get('status')
    if new_status not in ('active', 'suspended'):
        return jsonify({"error": "status must be 'active' or 'suspended'"}), 400
    if user_id == g.current_user['id']:
        return jsonify({"error": "You can't suspend your own account"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, role FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404
    if target['role'] == 'Admin' and new_status == 'suspended':
        db.close(); return jsonify({"error": "Admin accounts can't be suspended from here"}), 400

    reason = d.get('reason', '').strip() or None if new_status == 'suspended' else None
    c.execute("UPDATE users SET account_status=%s, suspension_reason=%s WHERE id=%s", (new_status, reason, user_id))
    db.commit()
    db.close()
    return jsonify({"message": f"Account {new_status}"})


@app.route('/admin/users/<int:user_id>/password', methods=['PATCH'])
@require_auth
@require_admin
def admin_reset_password(user_id):
    """Locked-out user support — a farmer/vet/etc who forgot their password
    has no self-service reset (no email/SMS sending is wired up yet), so an
    Admin sets a new one here and relays it out of band, exactly like the
    temporary password an existing officer sets when provisioning a new one
    (see provision_officer). Leaving `new_password` out generates a random
    one so an admin never has to invent a "secure enough" password by hand.
    """
    d = request.json or {}
    new_password = (d.get('new_password') or '').strip()
    generated = False
    if not new_password:
        new_password = os.urandom(6).hex()
        generated = True
    elif len(new_password) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, full_name FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404

    password_hash = bcrypt.hashpw(new_password.encode(), bcrypt.gensalt()).decode()
    c.execute("UPDATE users SET password_hash=%s WHERE id=%s", (password_hash, user_id))
    db.commit()
    db.close()
    return jsonify({
        "message": f"Password reset for {target['full_name']}",
        # Only handed back when we generated it — an admin-supplied password
        # is never echoed back, same principle as never storing it in plaintext.
        "new_password": new_password if generated else None,
    })


@app.route('/admin/users/<int:user_id>/officer-tier', methods=['PATCH'])
@require_auth
@require_admin
def admin_set_officer_tier(user_id):
    """Promotes/demotes a Vet or Police account between 'field' (their own
    allocated region only — see officer_region/is_national_officer) and
    'national' (sees every province, and is who's authorized to verify an
    outbreak report before it broadcasts). A real chief/DVS-head/senior
    ZRP command account — deliberately Admin-only, never self-service."""
    d = request.json or {}
    tier = d.get('officer_tier')
    if tier not in ('field', 'national'):
        return jsonify({"error": "officer_tier must be 'field' or 'national'"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, full_name, role FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404
    if target['role'] not in ('Veterinarian', 'Police'):
        db.close(); return jsonify({"error": "officer_tier only applies to Veterinarian and Police accounts"}), 400

    c.execute("UPDATE users SET officer_tier=%s WHERE id=%s", (tier, user_id))
    db.commit()
    db.close()
    return jsonify({"message": f"{target['full_name']} is now {tier}-tier"})


@app.route('/admin/users/<int:user_id>', methods=['DELETE'])
@require_auth
@require_admin
def admin_delete_user(user_id):
    """Permanently removes an account and everything tied to it — animals,
    listings, health records, messages, cooperative membership, IoT devices —
    via the ON DELETE CASCADE relationships already defined in schema.sql.
    This cannot be undone (suspend is the reversible alternative for a
    scammer/abuse case where the record itself still has value); reserve
    this for junk/duplicate/test signups a user asked to be rid of."""
    if user_id == g.current_user['id']:
        return jsonify({"error": "You can't delete your own account"}), 400

    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, role, full_name FROM users WHERE id=%s", (user_id,))
    target = c.fetchone()
    if not target:
        db.close(); return jsonify({"error": "User not found"}), 404
    if target['role'] == 'Admin':
        db.close(); return jsonify({"error": "Admin accounts can't be deleted from here"}), 400

    c.execute("DELETE FROM users WHERE id=%s", (user_id,))
    db.commit()
    db.close()
    return jsonify({"message": f"{target['full_name']}'s account was permanently deleted"})


def _listing_restore_blocker(c, listing):
    """Why a withdrawn listing can't go back on the marketplace, or None.

    Livestock tied to an animal needs a police clearance that was granted
    for THIS listing. The animal must also still belong to the seller, not be
    trade-locked, and not be live or sold under another listing, which are the
    same rules create_listing() applies to a new post."""
    if listing['status'] != 'withdrawn':
        return f"Only a withdrawn listing can be restored (this one is {listing['status']})."
    if listing['category'] == 'livestock' and listing['animal_id']:
        c.execute("""SELECT status FROM sale_clearances WHERE listing_id=%s
                      ORDER BY id DESC LIMIT 1""", (listing['id'],))
        clearance = c.fetchone()
        if not clearance or clearance['status'] != 'cleared':
            return ("This livestock listing was never cleared by police, so it can't be restored. "
                    "The seller needs to post it again and go through clearance.")
    if listing['animal_id']:
        c.execute("SELECT owner_id FROM animals WHERE id=%s", (listing['animal_id'],))
        animal = c.fetchone()
        if not animal or animal['owner_id'] != listing['user_id']:
            return "The seller no longer owns this animal, so the listing can't be restored."
        block = animal_trade_block(c, listing['animal_id'], listing_id=listing['id'])
        if block:
            return block
        c.execute("""SELECT id, status FROM marketplace_listings
                      WHERE animal_id=%s AND id != %s AND status IN ('pending_clearance','available','sold')
                      LIMIT 1""", (listing['animal_id'], listing['id']))
        other = c.fetchone()
        if other:
            return ("This animal has already been sold." if other['status'] == 'sold'
                    else "This animal already has another active listing.")
    return None


@app.route('/admin/listings/<int:listing_id>/status', methods=['PATCH'])
@require_auth
@require_admin
def admin_set_listing_status(listing_id):
    d = request.json or {}
    new_status = d.get('status')
    if new_status not in ('withdrawn', 'available'):
        return jsonify({"error": "status must be 'withdrawn' or 'available'"}), 400
    db = get_db()
    c = db.cursor()
    c.execute("SELECT id, user_id, animal_id, category, status FROM marketplace_listings WHERE id=%s", (listing_id,))
    listing = c.fetchone()
    if not listing:
        db.close(); return jsonify({"error": "Listing not found"}), 404

    if new_status == 'withdrawn':
        # Take-down: only something currently on (or heading to) the market.
        if listing['status'] not in ('available', 'pending_clearance'):
            db.close(); return jsonify({"error": f"A {listing['status']} listing can't be taken down"}), 409
    else:
        # Restore. Must never become a way to put livestock on sale without
        # police clearance, or to resell an animal: a restored listing has to
        # pass the same checks a brand-new listing would.
        blocker = _listing_restore_blocker(c, listing)
        if blocker:
            db.close(); return jsonify({"error": blocker}), 409

    c.execute("UPDATE marketplace_listings SET status=%s WHERE id=%s", (new_status, listing_id))
    db.commit()
    db.close()
    return jsonify({"message": f"Listing {new_status}"})


@app.route('/admin/listings', methods=['GET'])
@require_auth
@require_admin
def admin_list_listings():
    """Moderation view of the marketplace at every lifecycle stage (the
    public GET /listings only returns live ones), with the seller's contact
    details an admin needs to follow up. Filters: status, category, q
    (product or seller name)."""
    status = request.args.get('status')
    category = request.args.get('category')
    q = (request.args.get('q') or '').strip()
    sql = """
        SELECT ml.id, ml.product_name, ml.category, ml.price, ml.unit, ml.quantity,
               ml.location, ml.status, ml.created_at, ml.sold_at, ml.animal_id,
               u.id AS seller_id, u.full_name AS seller_name, u.phone AS seller_phone,
               u.province AS seller_province, u.district AS seller_district,
               a.species AS animal_species, a.breed AS animal_breed
        FROM marketplace_listings ml
        JOIN users u ON ml.user_id = u.id
        LEFT JOIN animals a ON ml.animal_id = a.id
        WHERE 1=1
    """
    params = []
    if status in ('pending_clearance', 'available', 'sold', 'withdrawn'):
        sql += " AND ml.status = %s"; params.append(status)
    if category in ('livestock', 'feed', 'produce', 'medicine', 'equipment'):
        sql += " AND ml.category = %s"; params.append(category)
    if q:
        sql += " AND (ml.product_name LIKE %s OR u.full_name LIKE %s)"; params += [f'%{q}%', f'%{q}%']
    sql += " ORDER BY ml.created_at DESC LIMIT 500"
    db = get_db()
    c = db.cursor()
    c.execute(sql, params)
    rows = c.fetchall()
    db.close()
    for r in rows:
        r['price'] = float(r['price']) if r['price'] is not None else None
        r['quantity'] = float(r['quantity']) if r['quantity'] is not None else None
        r['created_at'] = str(r['created_at']) if r['created_at'] else None
        r['sold_at'] = str(r['sold_at']) if r['sold_at'] else None
    return jsonify(rows)


@app.route('/admin/summary', methods=['GET'])
@require_auth
@require_admin
def admin_summary():
    """Everything the admin Overview page needs in one call: headline KPIs
    plus the "needs attention" work queue. Counts use the same status rules
    as the endpoints each one links to, so a number on the Overview always
    matches what the admin sees after clicking through."""
    db = get_db()
    c = db.cursor()
    hidden_roles = "('Admin'," + RETIRED_ROLES_SQL[1:]   # Admin + retired roles

    def count(sql, params=()):
        c.execute(sql, params)
        return c.fetchone()['n']

    kpis = {
        "active_users": count(f"SELECT COUNT(*) AS n FROM users WHERE role NOT IN {hidden_roles} AND account_status='active'"),
        "total_animals": count("SELECT COUNT(*) AS n FROM animals"),
        "active_listings": count("SELECT COUNT(*) AS n FROM marketplace_listings WHERE status='available'"),
        "open_orders": count("SELECT COUNT(*) AS n FROM orders WHERE status IN ('pending','dispatched')"),
        "active_outbreaks": count("SELECT COUNT(*) AS n FROM outbreaks WHERE status='active' AND verified_status='verified'"),
        "total_cooperatives": count("SELECT COUNT(*) AS n FROM cooperatives"),
    }

    c.execute(f"""
        SELECT role, COUNT(*) AS n FROM users
        WHERE verification_status='pending' AND role NOT IN {hidden_roles}
        GROUP BY role
    """)
    pending_by_role = {r['role']: r['n'] for r in c.fetchall()}

    c.execute("""
        SELECT COUNT(*) AS n FROM (
            SELECT r.ratee_id FROM user_ratings r
            WHERE r.status='visible'
            GROUP BY r.ratee_id
            HAVING COUNT(*) >= %s AND AVG(r.stars) <= %s
        ) flagged
    """, (MIN_RATINGS_FOR_AVERAGE, LOW_RATING_FLAG))
    flagged_users = c.fetchone()['n']

    c.execute("""
        SELECT o.id, o.disease_name, o.district, o.province, o.affected_farms,
               o.animals_at_risk, o.details, o.created_at,
               u.full_name AS reported_by_name, u.role AS reported_by_role
        FROM outbreaks o JOIN users u ON o.reported_by = u.id
        WHERE o.verified_status='pending'
        ORDER BY o.created_at ASC
    """)
    pending_outbreaks = c.fetchall()
    for o in pending_outbreaks:
        o['created_at'] = str(o['created_at'])

    needs_attention = {
        "pending_verifications": sum(pending_by_role.values()),
        "pending_verifications_by_role": pending_by_role,
        # Police nominations can only be resolved by Admin (see resolve_verification).
        "pending_police_nominations": pending_by_role.get('Police', 0),
        "flagged_users": flagged_users,
        "pending_outbreaks": len(pending_outbreaks),
        "pending_outbreaks_list": pending_outbreaks,
        # Information only: clearing a sale is Police's job, not Admin's.
        "listings_awaiting_clearance": count("SELECT COUNT(*) AS n FROM marketplace_listings WHERE status='pending_clearance'"),
        "suspended_users": count(f"SELECT COUNT(*) AS n FROM users WHERE role NOT IN {hidden_roles} AND account_status='suspended'"),
    }
    db.close()
    return jsonify({
        "kpis": kpis,
        "needs_attention": needs_attention,
        "as_of": datetime.datetime.utcnow().isoformat() + 'Z',
    })


@app.route('/admin/trends', methods=['GET'])
@require_auth
@require_admin
def admin_trends():
    db = get_db()
    c = db.cursor()

    c.execute("SELECT role, COUNT(*) AS total FROM users WHERE role NOT IN ('Admin','Institution') GROUP BY role")
    users_by_role = c.fetchall()

    c.execute("SELECT COUNT(*) AS total FROM animals")
    total_animals = c.fetchone()['total']

    c.execute("SELECT category, COUNT(*) AS total FROM marketplace_listings GROUP BY category")
    listings_by_category = c.fetchall()

    c.execute("SELECT status, COUNT(*) AS total FROM orders GROUP BY status")
    orders_by_status = c.fetchall()

    c.execute("SELECT status, COUNT(*) AS total FROM outbreaks GROUP BY status")
    outbreaks_by_status = c.fetchall()

    c.execute("SELECT COUNT(*) AS total FROM cooperatives")
    total_cooperatives = c.fetchone()['total']

    c.execute("""
        SELECT YEARWEEK(created_at, 3) AS yw, MIN(DATE(created_at)) AS week_start, COUNT(*) AS signups
        FROM users WHERE role NOT IN ('Admin','Institution') AND created_at >= DATE_SUB(NOW(), INTERVAL 8 WEEK)
        GROUP BY yw ORDER BY yw ASC
    """)
    signups_per_week = [{"week": r['week_start'].strftime('%b %d'), "signups": r['signups']} for r in c.fetchall()]

    c.execute("""
        SELECT YEARWEEK(created_at, 3) AS yw, MIN(DATE(created_at)) AS week_start, COUNT(*) AS animals
        FROM animals WHERE created_at >= DATE_SUB(NOW(), INTERVAL 8 WEEK)
        GROUP BY yw ORDER BY yw ASC
    """)
    animals_per_week = [{"week": r['week_start'].strftime('%b %d'), "animals": r['animals']} for r in c.fetchall()]

    db.close()
    return jsonify({
        "users_by_role": users_by_role,
        "total_animals": total_animals,
        "listings_by_category": listings_by_category,
        "orders_by_status": orders_by_status,
        "outbreaks_by_status": outbreaks_by_status,
        "total_cooperatives": total_cooperatives,
        "signups_per_week": signups_per_week,
        "animals_per_week": animals_per_week,
    })


@app.route('/admin/activity', methods=['GET'])
@require_auth
@require_admin
def admin_activity():
    db = get_db()
    c = db.cursor()

    c.execute("SELECT id, full_name, role, created_at FROM users WHERE role NOT IN ('Admin','Institution') ORDER BY created_at DESC LIMIT 20")
    signups = [{"type": "signup", "id": r['id'], "at": r['created_at'], "text": f"{r['full_name']} joined as {r['role']}"} for r in c.fetchall()]

    c.execute("""
        SELECT l.id, l.product_name, l.category, u.full_name, l.created_at
        FROM marketplace_listings l JOIN users u ON l.user_id = u.id
        ORDER BY l.created_at DESC LIMIT 20
    """)
    listings = [{"type": "listing", "id": r['id'], "at": r['created_at'], "text": f"{r['full_name']} listed \"{r['product_name']}\" ({r['category']})"} for r in c.fetchall()]

    c.execute("""
        SELECT o.id, o.disease_name, o.province, u.full_name, o.created_at
        FROM outbreaks o JOIN users u ON o.reported_by = u.id
        ORDER BY o.created_at DESC LIMIT 20
    """)
    outbreak_reports = [{"type": "outbreak", "id": r['id'], "at": r['created_at'], "text": f"{r['full_name']} reported {r['disease_name']} in {r['province']}"} for r in c.fetchall()]

    c.execute("""
        SELECT co.id, co.name, co.province, u.full_name, co.created_at
        FROM cooperatives co JOIN users u ON co.created_by = u.id
        ORDER BY co.created_at DESC LIMIT 20
    """)
    cooperatives = [{"type": "cooperative", "id": r['id'], "at": r['created_at'], "text": f"{r['full_name']} started \"{r['name']}\" in {r['province']}"} for r in c.fetchall()]

    db.close()
    feed = signups + listings + outbreak_reports + cooperatives
    feed.sort(key=lambda x: x['at'], reverse=True)
    return jsonify(feed[:50])


# ── ADMIN IOT DEMO CONTROL ────────────────────────────────────────
# Show-floor backup plan: the real CN-01/BS-01 hardware isn't finished, so
# instead of leaving the IoT tab dark for the exhibit, an admin drives it
# by hand from here. Every push lands in the same `iot_readings` table a
# real base station would write to, tagged to a dedicated "SIM-<animal_id>"
# virtual collar (never a farmer's real paired device) — so the ordinary
# Farmer/Vet/Police IoT dashboard picks it up through its normal "live
# reading" path with zero special-casing on that side.
METERS_PER_DEG_LAT = 110540

def _meters_per_deg_lon(lat):
    return 111320 * math.cos(math.radians(lat))

DIRECTION_OFFSETS = {
    'N': (1, 0), 'S': (-1, 0), 'E': (0, 1), 'W': (0, -1),
    'NE': (1, 1), 'NW': (1, -1), 'SE': (-1, 1), 'SW': (-1, -1),
}


@app.route('/admin/iot/targets', methods=['GET'])
@require_auth
@require_admin
def admin_iot_targets():
    db = get_db(); c = db.cursor()
    c.execute("""
        SELECT a.id AS animal_id, a.name AS animal_name, a.species,
               u.id AS owner_id, u.full_name AS owner_name
        FROM animals a JOIN users u ON a.owner_id = u.id
        ORDER BY u.full_name, a.name
    """)
    rows = c.fetchall()
    db.close()
    farmers = {}
    for r in rows:
        f = farmers.setdefault(r['owner_id'], {"owner_id": r['owner_id'], "owner_name": r['owner_name'], "animals": []})
        f['animals'].append({"id": r['animal_id'], "name": r['animal_name'], "species": r['species']})
    return jsonify(list(farmers.values()))


@app.route('/admin/iot/geofence/<int:owner_id>', methods=['GET'])
@require_auth
@require_admin
def admin_get_geofence(owner_id):
    zone = _latest_geofence(owner_id)
    if not zone:
        return jsonify({**DEFAULT_GEOFENCE, "is_default": True})
    return jsonify({
        "id": zone['id'], "name": zone['name'],
        "center_lat": float(zone['center_lat']), "center_lon": float(zone['center_lon']),
        "radius_m": zone['radius_m'], "is_default": False,
    })


@app.route('/admin/iot/geofence', methods=['POST'])
@require_auth
@require_admin
def admin_set_geofence():
    d = request.json or {}
    owner_id = d.get('owner_id')
    name = (d.get('name') or 'Demo Safe Zone').strip()[:120]
    try:
        center_lat = float(d['center_lat']); center_lon = float(d['center_lon']); radius_m = int(d['radius_m'])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "center_lat, center_lon, radius_m are required numbers"}), 400
    if not owner_id or radius_m <= 0:
        return jsonify({"error": "owner_id is required and radius_m must be positive"}), 400

    db = get_db(); c = db.cursor()
    c.execute("SELECT id FROM users WHERE id=%s", (owner_id,))
    if not c.fetchone():
        db.close(); return jsonify({"error": "Farmer not found"}), 404
    c.execute("""
        INSERT INTO geofences (owner_id, name, center_lat, center_lon, radius_m, created_by)
        VALUES (%s,%s,%s,%s,%s,%s)
    """, (owner_id, name, center_lat, center_lon, radius_m, g.current_user['id']))
    zone_id = c.lastrowid
    db.commit(); db.close()
    return jsonify({"id": zone_id, "message": "Geofence saved ✅"})


@app.route('/admin/iot/simulate', methods=['POST'])
@require_auth
@require_admin
def admin_iot_simulate():
    d = request.json or {}
    animal_id = d.get('animal_id')
    if not animal_id:
        return jsonify({"error": "animal_id is required"}), 400

    db = get_db(); c = db.cursor()
    c.execute("SELECT id, owner_id, name FROM animals WHERE id=%s", (animal_id,))
    animal = c.fetchone()
    if not animal:
        db.close(); return jsonify({"error": "Animal not found"}), 404

    sim_serial = f"SIM-{animal_id}"
    c.execute("SELECT id FROM iot_devices WHERE device_serial=%s", (sim_serial,))
    device = c.fetchone()
    if not device:
        c.execute(
            "INSERT INTO iot_devices (device_serial, device_type, animal_id, owner_id) VALUES (%s,'collar',%s,%s)",
            (sim_serial, animal_id, animal['owner_id'])
        )
        device_id = c.lastrowid
    else:
        device_id = device['id']

    zone = _latest_geofence(animal['owner_id'])
    center_lat = float(zone['center_lat']) if zone else DEFAULT_GEOFENCE['center_lat']
    center_lon = float(zone['center_lon']) if zone else DEFAULT_GEOFENCE['center_lon']
    radius_m = zone['radius_m'] if zone else DEFAULT_GEOFENCE['radius_m']

    c.execute("""
        SELECT latitude, longitude, temp_c, heart_rate, battery_pct FROM iot_readings
        WHERE device_id=%s ORDER BY received_at DESC LIMIT 1
    """, (device_id,))
    last = c.fetchone()
    lat = float(last['latitude']) if last and last['latitude'] is not None else center_lat
    lon = float(last['longitude']) if last and last['longitude'] is not None else center_lon
    temp = float(last['temp_c']) if last and last['temp_c'] is not None else 38.5
    hr = int(last['heart_rate']) if last and last['heart_rate'] is not None else 72
    battery = int(last['battery_pct']) if last and last['battery_pct'] is not None else 88

    direction = d.get('direction')
    step_m = float(d.get('step_m', 20))
    if direction == 'reset':
        lat, lon = center_lat, center_lon
    elif direction == 'random':
        lat += (random.uniform(-1, 1) * step_m) / METERS_PER_DEG_LAT
        lon += (random.uniform(-1, 1) * step_m) / _meters_per_deg_lon(center_lat)
    elif direction in DIRECTION_OFFSETS:
        d_lat, d_lon = DIRECTION_OFFSETS[direction]
        lat += (d_lat * step_m) / METERS_PER_DEG_LAT
        lon += (d_lon * step_m) / _meters_per_deg_lon(center_lat)

    if d.get('temp_c') is not None:
        temp = float(d['temp_c'])
    if d.get('heart_rate') is not None:
        hr = int(d['heart_rate'])
    if d.get('battery_pct') is not None:
        battery = int(d['battery_pct'])
    battery = max(0, min(100, battery))

    dx = (lon - center_lon) * _meters_per_deg_lon(center_lat)
    dy = (lat - center_lat) * METERS_PER_DEG_LAT
    distance_m = math.sqrt(dx * dx + dy * dy)
    in_zone = distance_m <= radius_m

    fever_alert = bool(d.get('fever')) or temp > 40.2
    theft_alert = bool(d.get('theft')) or not in_zone
    activity = d.get('activity') or ('Elevated' if hr > 95 else 'Resting' if hr < 65 else 'Normal')

    c.execute("""
        INSERT INTO iot_readings
            (device_id, temp_c, heart_rate, latitude, longitude, gps_accuracy,
             activity, move_mag, in_zone, battery_pct, fever_alert, theft_alert,
             packet_no, rssi)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (
        device_id, round(temp, 1), hr, lat, lon, 4.5,
        activity, int(step_m), in_zone, battery, fever_alert, theft_alert,
        None, random.randint(-85, -55),
    ))
    db.commit(); db.close()

    return jsonify({
        "message": "Reading pushed ✅", "animal_name": animal['name'],
        "latitude": lat, "longitude": lon, "distance_from_center_m": round(distance_m, 1),
        "in_zone": in_zone, "temp_c": round(temp, 1), "heart_rate": hr, "battery_pct": battery,
        "fever_alert": fever_alert, "theft_alert": theft_alert,
    })


# ── MARKET RATES (public read, admin-managed) ────────────────────────
@app.route('/market-rates', methods=['GET'])
def public_market_rates():
    """Read-only, no auth required — every valuation shown anywhere in the
    app (web, mobile, Jinda) reads the live per-kg rate from here instead of
    each client carrying its own hardcoded copy."""
    db = get_db(); c = db.cursor()
    c.execute("SELECT species, price_per_kg_usd, source, updated_at FROM market_rates")
    rates = c.fetchall()
    c.execute("SELECT MAX(scanned_at) AS last_scan FROM market_rate_scan_log WHERE success = TRUE")
    last_scan = c.fetchone()['last_scan']
    db.close()
    return jsonify({
        "rates": {r['species']: float(r['price_per_kg_usd']) for r in rates},
        "details": rates,
        "last_successful_scan": last_scan.isoformat() if last_scan else None,
    })


@app.route('/admin/market-rates', methods=['GET'])
@require_auth
@require_admin
def admin_market_rates():
    db = get_db(); c = db.cursor()
    c.execute("SELECT species, price_per_kg_usd, source, updated_at, updated_by FROM market_rates ORDER BY species")
    rates = c.fetchall()
    c.execute("SELECT id, scanned_at, success, source_url, details, triggered_by FROM market_rate_scan_log ORDER BY scanned_at DESC LIMIT 20")
    log = c.fetchall()
    db.close()
    return jsonify({"rates": rates, "scan_log": log})


@app.route('/admin/market-rates/scan', methods=['POST'])
@require_auth
@require_admin
def admin_market_rates_scan():
    """Manual 'Scan Market Now' trigger from the Admin panel — runs the same
    scan the twice-a-month scheduler runs, synchronously, so the admin sees
    the result immediately instead of polling."""
    result = scan_livestock_market_rates(triggered_by=f"admin:{g.current_user['id']}")
    return jsonify(result), (200 if result['success'] else 502)


@app.route('/admin/market-rates/<species>', methods=['PATCH'])
@require_auth
@require_admin
def admin_market_rates_update(species):
    if species not in DEFAULT_LIVESTOCK_PRICE_PER_KG_USD:
        return jsonify({"error": f"Unknown species '{species}'"}), 404
    d = request.json or {}
    try:
        price = float(d.get('price_per_kg_usd'))
        assert price > 0
    except (TypeError, ValueError, AssertionError):
        return jsonify({"error": "price_per_kg_usd must be a positive number"}), 400
    db = get_db(); c = db.cursor()
    c.execute("""
        INSERT INTO market_rates (species, price_per_kg_usd, source, updated_by)
        VALUES (%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE price_per_kg_usd=%s, source=%s, updated_by=%s
    """, (species, price, "Manual admin override", f"admin:{g.current_user['id']}",
          price, "Manual admin override", f"admin:{g.current_user['id']}"))
    db.commit(); db.close()
    return jsonify({"species": species, "price_per_kg_usd": price})


# ── GA5067 COLLARS, PADDOCKS, BREACH ALERTS ──────────────────────
# Routes live in collars.py (protocol in ga5067.py, boundary rules in geofence.py).
import collars as _collars_routes
_collars_routes.register(app, get_db, require_auth, require_role, require_admin, limiter, create_notification)
import theft as _theft_routes
_theft_routes.register(app, get_db, require_auth, require_role, create_notification)
import dvs as _dvs_routes
_dvs_routes.register(app, get_db, require_auth, require_role, create_notification)
import zrp as _zrp_routes
_zrp_routes.register(app, get_db, require_auth, require_role, create_notification)
import herd as _herd_routes
_herd_routes.register(app, get_db, require_auth, require_role, require_verified, _close_cases, SPECIES_STOCK_IMAGES)
import listing_photos as _listing_photos
_listing_photos.register(app, get_db, require_auth, save_photo, create_notification, jsonify, request, g)
_listing_photos.start_scheduler(get_db, create_notification)


if __name__ == '__main__':
    # Debug mode's interactive Werkzeug debugger allows remote code
    # execution on any unhandled exception — never on in production.
    # In production this file also isn't the entrypoint: run behind a
    # real WSGI server (gunicorn) and a reverse proxy terminating TLS,
    # not Flask's own dev server.
    app.run(host='0.0.0.0', debug=not IS_PRODUCTION, port=int(os.environ.get('PORT', 5000)))
