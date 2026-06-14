#!/usr/bin/env python3
"""
Import a Notion "Home Inventory" database export (.zip) into Homebox.

Notion exports a database as a ZIP containing a CSV (plus a per-row folder of
markdown files we don't need). This script reads that CSV, maps its columns to
Homebox's native bulk-import format, and uploads it via the /entities/import
endpoint — which auto-creates any missing Locations and Tags.

Column mapping (Notion -> Homebox):
    Name     -> HB.name          (required)
    Location -> HB.location      (required; created if missing)
    Brand    -> HB.manufacturer
    Owner    -> HB.tags as "Owner: <value>"  (tag created if missing)

Multiple owners in one cell (comma-separated) become multiple "Owner: X" tags.

Usage:
    python3 notion_to_homebox.py --zip /path/to/export.zip \
        --url http://localhost:3100 --username you@example.com --password 'secret'

    # Preview the generated Homebox TSV without uploading:
    python3 notion_to_homebox.py --zip export.zip --dry-run

Only the Python standard library is used (no pip installs required).
"""

import argparse
import csv
import io
import json
import os
import sys
import tempfile
import uuid
import zipfile
from urllib import request, error

# Homebox bulk-import columns we emit. Order is cosmetic.
HB_HEADERS = ["HB.import_ref", "HB.name", "HB.location", "HB.manufacturer", "HB.tags", "HB.quantity"]

# Notion column -> our internal key. Matching is case-insensitive and trims spaces.
NOTION_FIELDS = {
    "name": "name",
    "owner": "owner",
    "brand": "brand",
    "location": "location",
}


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def find_csv_in_zip(zip_path):
    """Return (csv_bytes, member_name). Picks the most plausible database CSV."""
    with zipfile.ZipFile(zip_path) as zf:
        csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csvs:
            raise SystemExit(f"No .csv found inside {zip_path}")
        # Notion may include an "_all.csv" (full export) — prefer it; otherwise the
        # shallowest CSV (fewest path separators), then the largest.
        def rank(n):
            return (0 if n.lower().endswith("_all.csv") else 1, n.count("/"))
        csvs.sort(key=rank)
        chosen = csvs[0]
        if len(csvs) > 1:
            log(f"Multiple CSVs found; using '{chosen}'. Others: {csvs[1:]}")
        return zf.read(chosen), chosen


def normalize_headers(fieldnames):
    """Map the Notion CSV's real headers to our internal keys.

    Notion headers can carry emoji/extra words (e.g. 'Owner ', 'Brand'). We match
    by case-insensitive substring on the known field names.
    """
    mapping = {}
    for raw in fieldnames or []:
        key = raw.strip().lower()
        for needle, internal in NOTION_FIELDS.items():
            if key == needle or key.startswith(needle):
                mapping[internal] = raw
                break
    missing = [f for f in ("name", "location") if f not in mapping]
    if missing:
        raise SystemExit(
            f"Could not find required column(s) {missing} in CSV headers: {fieldnames}"
        )
    return mapping


def build_tsv(csv_bytes, default_location="Unsorted"):
    """Transform Notion CSV bytes into Homebox TSV text. Returns (tsv, row_count)."""
    text = csv_bytes.decode("utf-8-sig")  # strip BOM if present
    reader = csv.DictReader(io.StringIO(text))
    cols = normalize_headers(reader.fieldnames)

    out = io.StringIO()
    # TSV avoids escaping commas inside tag values like "Owner: Alexandre".
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(HB_HEADERS)

    count = 0
    skipped = 0
    for row in reader:
        name = (row.get(cols["name"], "") or "").strip()
        if not name:
            skipped += 1
            continue
        location = (row.get(cols.get("location", ""), "") or "").strip() or default_location
        brand = (row.get(cols.get("brand", ""), "") or "").strip()

        tags = ""
        owner_raw = (row.get(cols.get("owner", ""), "") or "").strip()
        if owner_raw:
            owners = [o.strip() for o in owner_raw.split(",") if o.strip()]
            tags = "; ".join(f"Owner: {o}" for o in owners)

        writer.writerow([uuid.uuid4().hex[:12], name, location, brand, tags, "1"])
        count += 1

    if skipped:
        log(f"Skipped {skipped} row(s) with no Name.")
    return out.getvalue(), count


def login(base_url, username, password):
    body = json.dumps({"username": username, "password": password, "stayLoggedIn": True}).encode()
    req = request.Request(
        f"{base_url}/api/v1/users/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except error.HTTPError as e:
        raise SystemExit(f"Login failed ({e.code}): {e.read().decode(errors='replace')}")
    token = data.get("token")
    if not token:
        raise SystemExit(f"Login response had no token: {data}")
    return token  # Homebox uses this verbatim as the Authorization header.


def upload_import(base_url, token, tsv_text):
    boundary = "----homeboximport" + uuid.uuid4().hex
    payload = io.BytesIO()

    def w(s):
        payload.write(s.encode() if isinstance(s, str) else s)

    w(f"--{boundary}\r\n")
    w('Content-Disposition: form-data; name="csv"; filename="import.tsv"\r\n')
    w("Content-Type: text/tab-separated-values\r\n\r\n")
    w(tsv_text)
    w(f"\r\n--{boundary}--\r\n")

    req = request.Request(
        f"{base_url}/api/v1/entities/import",
        data=payload.getvalue(),
        headers={
            "Authorization": token,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=300) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def main():
    p = argparse.ArgumentParser(description="Import a Notion home-inventory export into Homebox.")
    p.add_argument("--zip", required=True, help="Path to the Notion export .zip")
    p.add_argument("--url", default=os.environ.get("HOMEBOX_URL", "http://localhost:3100"),
                   help="Homebox base URL (default: http://localhost:3100)")
    p.add_argument("--username", default=os.environ.get("HOMEBOX_USER"),
                   help="Homebox login email (or env HOMEBOX_USER)")
    p.add_argument("--password", default=os.environ.get("HOMEBOX_PASS"),
                   help="Homebox login password (or env HOMEBOX_PASS)")
    p.add_argument("--default-location", default="Unsorted",
                   help="Location to use when a row has no Location (default: Unsorted)")
    p.add_argument("--dry-run", action="store_true",
                   help="Print the generated Homebox TSV and exit (no upload)")
    p.add_argument("--save-tsv", help="Also write the generated TSV to this path")
    args = p.parse_args()

    csv_bytes, member = find_csv_in_zip(args.zip)
    log(f"Reading '{member}' from {args.zip}")
    tsv_text, count = build_tsv(csv_bytes, args.default_location)
    log(f"Prepared {count} item(s) for import.")

    if args.save_tsv:
        with open(args.save_tsv, "w") as f:
            f.write(tsv_text)
        log(f"Wrote TSV to {args.save_tsv}")

    if args.dry_run:
        print(tsv_text)
        return

    if not args.username or not args.password:
        raise SystemExit("Login required: pass --username/--password (or HOMEBOX_USER/HOMEBOX_PASS).")

    base = args.url.rstrip("/")
    log(f"Logging in to {base} as {args.username} ...")
    token = login(base, args.username, args.password)
    log("Uploading to Homebox bulk importer ...")
    status, resp = upload_import(base, token, tsv_text)
    if 200 <= status < 300:
        log(f"✅ Import accepted (HTTP {status}). {count} item(s) sent.")
        if resp.strip():
            log(resp)
    else:
        raise SystemExit(f"❌ Import failed (HTTP {status}): {resp}")


if __name__ == "__main__":
    main()
