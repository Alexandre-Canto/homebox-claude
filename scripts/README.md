# Scripts

## `notion_to_homebox.py`

Imports a Notion "Home Inventory" database export (`.zip`) into Homebox using
Homebox's native bulk importer (`POST /entities/import`), which auto-creates any
missing **Locations** and **Tags**.

### Column mapping

| Notion column | Homebox field            | Notes                              |
|---------------|--------------------------|------------------------------------|
| `Name`        | item name (required)     | rows without a Name are skipped    |
| `Location`    | location (required)      | created if missing; empty → `Unsorted` |
| `Brand`       | manufacturer             |                                    |
| `Owner`       | tag `Owner: <value>`     | created if missing; multiple owners (comma-separated) → multiple tags |

### Usage

```bash
# Preview the generated Homebox TSV without uploading:
python3 scripts/notion_to_homebox.py --zip /path/to/export.zip --dry-run

# Import into a running Homebox:
python3 scripts/notion_to_homebox.py \
  --zip /path/to/export.zip \
  --url http://localhost:3100 \
  --username you@example.com \
  --password 'your-password'
```

Credentials can also be supplied via `HOMEBOX_URL`, `HOMEBOX_USER`, `HOMEBOX_PASS`
environment variables. Other flags: `--default-location`, `--save-tsv`.

Only the Python standard library is required (no `pip install`). Verified
end-to-end against Homebox's `/entities/import` API: items, locations,
manufacturer, and `Owner:` tags are all created correctly.
