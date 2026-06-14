#!/usr/bin/env python3
"""
Import a Notion "Home Inventory" database export (.zip) into Homebox.

Notion exports a database as a ZIP (sometimes a ZIP-within-a-ZIP) containing one
or more CSVs plus a per-row folder of HTML/markdown we don't need. This script
finds the inventory CSV, maps its columns to Homebox's native bulk-import format,
and uploads it via /entities/import — which auto-creates missing Locations/Tags.

Column mapping (auto-detected; English and Portuguese headers supported):
    Name / Item             -> HB.name          (required)
    Location / Selecionar   -> HB.location      (required; created if missing)
    Brand / Marca           -> HB.manufacturer  ("-", "nd", etc. treated as empty)
    Owner / Proprietário    -> HB.tags as "Owner: <value>"  (tag created if missing)

Multiple owners in one cell (comma-separated) become multiple "Owner: X" tags.
Override detection with --name-col/--brand-col/--owner-col/--location-col.

Usage:
    python3 notion_to_homebox.py --zip export.zip --dry-run
    python3 notion_to_homebox.py --zip export.zip \
        --url http://localhost:3100 --username you@example.com --password 'secret'

Standard library only (no pip installs).
"""

import argparse
import csv
import io
import json
import os
import sys
import uuid
import zipfile
from urllib import request, error

HB_HEADERS = ["HB.import_ref", "HB.name", "HB.location", "HB.manufacturer", "HB.tags", "HB.quantity"]

# internal key -> accepted header names (matched case-insensitively, exact or prefix)
FIELD_ALIASES = {
    "name": ["name", "item", "nome", "titulo", "título"],
    "brand": ["brand", "marca", "manufacturer", "fabricante"],
    "owner": ["owner", "proprietário", "proprietario", "dono", "responsável", "responsavel"],
    "location": ["location", "localização", "localizacao", "local", "selecionar", "room", "divisão", "divisao"],
}

# Brand cell values that mean "no brand".
BRAND_EMPTY = {"", "-", "–", "—", "nd", "n/d", "na", "n/a", "none", "sem marca", "."}


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def iter_csvs(zip_bytes, prefix=""):
    """Recursively yield (member_name, csv_bytes) from a zip, descending into nested zips."""
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    for n in zf.namelist():
        low = n.lower()
        if low.endswith(".csv"):
            yield prefix + n, zf.read(n)
        elif low.endswith(".zip"):
            yield from iter_csvs(zf.read(n), prefix + n + "::")


def find_inventory_csv(zip_path, prefer="inventory", csv_name=None):
    """Return (csv_bytes, member_name), preferring the inventory CSV."""
    with open(zip_path, "rb") as f:
        all_csvs = list(iter_csvs(f.read()))
    if not all_csvs:
        raise SystemExit(f"No .csv found inside {zip_path} (even after unwrapping nested zips).")

    if csv_name:  # explicit substring filter wins
        matches = [c for c in all_csvs if csv_name.lower() in c[0].lower()]
        if not matches:
            raise SystemExit(f"No CSV matching --csv-name '{csv_name}'. Found: {[c[0] for c in all_csvs]}")
        all_csvs = matches

    def rank(item):
        name = item[0].lower()
        return (
            0 if prefer in name else 1,          # prefer e.g. "inventory"
            0 if name.endswith("_all.csv") else 1,
            name.count("/"),
        )
    all_csvs.sort(key=rank)
    chosen = all_csvs[0]
    if len(all_csvs) > 1:
        log(f"Multiple CSVs present; using '{chosen[0]}'.")
        for c in all_csvs[1:]:
            log(f"  (ignored: {c[0]})")
    return chosen[1], chosen[0]


def resolve_columns(fieldnames, overrides):
    """Map internal keys -> actual CSV header. overrides: dict key->header (exact)."""
    mapping = {}
    headers = fieldnames or []
    lower = {h.strip().lower(): h for h in headers}
    for key, aliases in FIELD_ALIASES.items():
        if overrides.get(key):
            if overrides[key] not in headers:
                raise SystemExit(f"--{key}-col '{overrides[key]}' not in headers: {headers}")
            mapping[key] = overrides[key]
            continue
        for h_low, h_real in lower.items():
            if any(h_low == a or h_low.startswith(a) for a in aliases):
                mapping[key] = h_real
                break
    missing = [k for k in ("name", "location") if k not in mapping]
    if missing:
        raise SystemExit(
            f"Could not auto-detect required column(s) {missing}.\n"
            f"Headers found: {headers}\n"
            f"Use --name-col/--location-col to set them explicitly."
        )
    return mapping


def build_tsv(csv_bytes, cols, default_location="Unsorted"):
    text = csv_bytes.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    out = io.StringIO()
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(HB_HEADERS)

    count = skipped = 0
    for row in reader:
        name = (row.get(cols["name"], "") or "").strip()
        if not name:
            skipped += 1
            continue
        location = (row.get(cols.get("location", ""), "") or "").strip() or default_location

        brand = (row.get(cols.get("brand", ""), "") or "").strip()
        if brand.lower() in BRAND_EMPTY:
            brand = ""

        tags = ""
        owner_raw = (row.get(cols.get("owner", ""), "") or "").strip()
        if owner_raw:
            owners = [o.strip() for o in owner_raw.split(",") if o.strip()]
            tags = "; ".join(f"Owner: {o}" for o in owners)

        writer.writerow([uuid.uuid4().hex[:12], name, location, brand, tags, "1"])
        count += 1

    if skipped:
        log(f"Skipped {skipped} row(s) with no name.")
    return out.getvalue(), count


def login(base_url, username, password):
    body = json.dumps({"username": username, "password": password, "stayLoggedIn": True}).encode()
    req = request.Request(f"{base_url}/api/v1/users/login", data=body,
                          headers={"Content-Type": "application/json"}, method="POST")
    try:
        with request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except error.HTTPError as e:
        raise SystemExit(f"Login failed ({e.code}): {e.read().decode(errors='replace')}")
    token = data.get("token")
    if not token:
        raise SystemExit(f"Login response had no token: {data}")
    return token  # used verbatim as the Authorization header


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

    req = request.Request(f"{base_url}/api/v1/entities/import", data=payload.getvalue(),
                          headers={"Authorization": token,
                                   "Content-Type": f"multipart/form-data; boundary={boundary}"},
                          method="POST")
    try:
        with request.urlopen(req, timeout=300) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def main():
    p = argparse.ArgumentParser(description="Import a Notion home-inventory export into Homebox.")
    p.add_argument("--zip", required=True, help="Path to the Notion export .zip")
    p.add_argument("--url", default=os.environ.get("HOMEBOX_URL", "http://localhost:3100"))
    p.add_argument("--username", default=os.environ.get("HOMEBOX_USER"))
    p.add_argument("--password", default=os.environ.get("HOMEBOX_PASS"))
    p.add_argument("--default-location", default="Unsorted")
    p.add_argument("--csv-name", help="Substring to pick a specific CSV when several exist")
    p.add_argument("--prefer", default="inventory", help="Preferred CSV name substring (default: inventory)")
    p.add_argument("--name-col"); p.add_argument("--brand-col")
    p.add_argument("--owner-col"); p.add_argument("--location-col")
    p.add_argument("--dry-run", action="store_true", help="Print the generated TSV and exit")
    p.add_argument("--save-tsv", help="Also write the generated TSV to this path")
    args = p.parse_args()

    csv_bytes, member = find_inventory_csv(args.zip, prefer=args.prefer.lower(), csv_name=args.csv_name)
    log(f"Using CSV: {member}")

    reader_headers = csv.DictReader(io.StringIO(csv_bytes.decode("utf-8-sig"))).fieldnames
    cols = resolve_columns(reader_headers, {
        "name": args.name_col, "brand": args.brand_col,
        "owner": args.owner_col, "location": args.location_col,
    })
    log("Column mapping: " + ", ".join(f"{k}='{v}'" for k, v in cols.items()))

    tsv_text, count = build_tsv(csv_bytes, cols, args.default_location)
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
