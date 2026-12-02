# AGENTS.md

## Project Overview
Minimalist inventory API for electronics parts (SMD reels, cut tape, ICs, etc.) with a FastAPI backend.
It uses a single SQLite file. The goal is a system you can drive almost entirely by scanning barcodes:
scan a label, and the server tells you what it is, where it lives, and where it should go back.

## Commands
- Python 3.11+ is required (standard-library `StrEnum`).
- Install: `pip install -r requirements-dev.txt` (runtime only: `requirements.txt`).
- Run: `uvicorn app:app --reload`
- Deploy: `docker compose up -d --build` (SQLite lives in the `inventory-data` volume at `/data`;
  `.env` is passed via `env_file`, never baked into the image).
- Initialize explicitly: `python -m core.db`. Startup also initializes automatically and preserves existing data.
- Test: `pytest tests/`
- The SQLite file path is set in `core/db.py`. Tests must use a temporary/in-memory DB, never the real file.
- Set `INVENTORY_DB` in the environment or `.env` to override the default `inventory.sqlite3`.
  The parent directory must already exist. Imports do not initialize or open the database.
- Initialization uses schema version 3 (`PRAGMA user_version`; v2 added `part_lot.raw_scan`, v3 added `part.no_enrich`).
  v2 databases migrate in place (`ALTER TABLE`); other unsupported or incompatible databases fail
  explicitly — they are never reset or silently migrated. Back up existing data before a future migration.
- `GET /health` returns `status` and `database` (`initialized`, `schema_version`, `missing_tables`).
  It returns 200 only for an initialized, supported schema, otherwise 503; checking health does not initialize tables.
- Interactive API documentation is available at `/docs`.
- Live scanner and intake bench: `python scripts/scan_live.py [camera index | image | video | URL]`.
  The bench is an API client: it talks to the running server (`--api`, default http://127.0.0.1:8000),
  so start `uvicorn app:app` first; printing happens on the server's printer.
  r receives the vendor label in view (and shelves it when a shelf label is in view), a (or R) receives a repeat label,
  e enriches the part in view (a part / lot label or a received vendor label) via `POST /vendors/enrich`,
  p prints the label of what's in view: a lot / shelf / part label, or a received vendor label's
  lot (else the current lot), s saves the frame + payloads to the git-ignored `captures/`, q quits.
  Needs the GUI `opencv-python` and `httpx` (dev requirements).
- Printing: set `BROTHER_QL_PRINTER` — `usb://0x04f9:0x2042` (find it with `brother_ql -b pyusb discover`)
  or `tcp://<host>:9100` for a printer shared over the network (e.g. p910nd); the backend follows the scheme —
  optionally `BROTHER_QL_MODEL` (QL-700) and `BROTHER_QL_LABEL` (62), in the environment or `.env`.
- Import from Part-DB: `python scripts/import_partdb.py <copy of Part-DB app.db> [--db target] [--dry-run]`.
  Keeps Part-DB IDs for categories, locations, parts, vendor parts and lots so printed labels stay valid; the
  target must be empty. Footprints, parameters, attachments, prices, projects and Part-DB's log are not imported.
- Backfill part details from the vendor APIs: `python scripts/enrich_parts.py [--dry-run] [--url base]`.
  An HTTP client of the running server: walks `GET /parts` and posts each to `/vendors/enrich/{id}`.
  One keyword search per configured vendor per part, so a full run costs parts × vendors API calls
  (free Mouser keys are rate-limited).

## Code Style
- Unbelievably small and minimalist codebase. Prefer deleting code to adding it.
- DRY abstractions preferred, but only once something is repeated (rule of three); no speculative abstraction.
- Functions can't be more than 40 lines long; otherwise abstract.
- Plain SQL via `sqlite3` unless a dependency clearly earns its place. No ORM by default.
- `dataclasses` for structured data passed between modules (e.g. scanner output, label payloads).
- Enums (`status`, `lot_type`, `slot_kind`, `reason`, ...) are defined once in `core/db.py` and stored as TEXT
  with a `CHECK` constraint. When you add a value, update the enum, the constraint, and the Tables section below.
- Every write to stock goes through one function that also writes a `stock_movement`. Never update
  `part_lot.quantity`, `location_id` or `status` directly.

## File Structure
```
root/
|- app.py            root of the API; mounts the routers in flows/
|- core/             shared functions; no HTTP concerns in here
|  |- db.py          database connection, schema creation, enums
|  |- stock.py       inventory: what stock exists, how much, and where
|  |- records.py     bounded CRUD helpers; caller owns commit / rollback
|  |- location.py    location / category tree operations and cycle protection
|  |- category.py    category path entry point
|  |- intake.py      vendor label scan -> matched/created part, vendor part and lot
|  |- project.py     projects, BoMs, and shortfall / order planning
|  |- scanner/       label photo / scanned text -> common structured part record
|  |  |- image.py    image -> DataMatrix / QR codes with bounding boxes (OpenCV + zxing-cpp)
|  |  |- ecia.py     shared ECIA (ISO/IEC 15434 format 06) field parser + generic fallback
|  |  |- <vendor>.py one parser per vendor (digikey.py, mouser.py, ...)
|  |- vendor/        vendor API search (Digi-Key, Mouser, ...) -> common Offer record
|  |  |- http.py     shared JSON POST helper (stdlib urllib)
|  |  |- record.py   the Offer dataclass + part_row / vendor_part_row helpers
|  |  |- <vendor>.py one module per vendor (digikey.py, mouser.py, ...)
|  |- label.py       label generation for the Brother QL-700
|- flows/            user flows = API endpoints; thin, call into core/
|- frontend/         throwaway vanilla-JS SPA (hash-routed, no build step) mounted at / in app.py —
|                    a test scaffold for the flows; SvelteKit will replace it. The header omnibox
|                    takes pasted scans (/scan/text) and label photos (/scan/image, the camera button);
|                    the live view (#/live) snapshots the camera to /scan/image twice a second, so
|                    decoding stays server-side — getUserMedia needs localhost or https.
|                    Views: parts (search also matches locations/categories, vendor search-and-select
|                    prefill, edit, enrich, lots with qty/location), categories + locations (path creation,
|                    per-node manage: rename, re-parent, delete, slot editing, print), intake, stocktake
|                    (per-location counts, unlocated shelving, and a lot finder at #/stocktake/find/<query>:
|                    scan a label, type a lot # or search a part -> matching lots with editable counts and
|                    shelve-at combos that write the move at once).
|                    Tree fields are typed combo inputs with as-you-type suggestions; unknown paths get a
|                    "+ create" entry (created via the /path endpoints on use). A scanned vendor label previews intake first: known part -> its page,
|                    new part -> intake with the plan ready. Scanning never writes; the user confirms.
|- scripts/          developer tools: scan_live.py (live scanner bench), import_partdb.py (one-off import),
|                    enrich_parts.py (vendor-API backfill); the bench and backfill are HTTP clients of the API
|- tests/            bring-up and regression tests; one test file per flow at minimum
```

### core/stock.py
- `category`: hierarchical part categories, defined the same way as `location`. The user enters a branch path such as
  `Resistors->Thick Film Resistors` or `Integrated Circuits->Analog ICs->Operational Amplifiers`, and it is parsed
  into category rows. Existing nodes are reused, missing ones are created.
- `part`: the part as a concept. Usually named by MPN, but can be generic (e.g. `10k 0603 1%`).
- `vendor_part`: where a part can be bought. One part can be ordered from several vendors.
- `part_lot`: a physical collection of one part, which is the thing you hold in your hand. Holds the quantity and:
  - `status`: `in_cart | ordered | in_transit | delivered | active | expired`
  - `lot_type`: `cut_tape | reel | tray | tube | bag | boxed | assembled_part | other`
    (keep this list shared and up to date as new types appear)
  - `tape_width_mm`: for `reel` / `cut_tape` (8, 12, 16, 24, ...) so the lot can be matched to a compatible
    storage or PnP slot.
- `stock_movement`: every change to a `part_lot` (quantity, location, status) creates a movement. This makes the
  database traceable and lets you rebuild any lot's history.
- `location`: where a `part_lot` is stored. The user enters a branch path like
  `ARCHIVE->ARCHIVE_L0->ARCHIVE_L0_B1->ARCHIVE_L0_B1_C0` and the tree is created. Names are arbitrary.
  Each location has a `slot_kind` describing what it can hold:
  - `standard`: default general storage (bags, cut tape strips, boxes). Optional `max_lots`.
  - `reel`: reel storage, with `tape_width_mm` (max reel/tape width that fits).
  - `pnp_feeder`: a PnP machine feeder slot, with `pnp_slot` (the slot number the machine is programmed with)
    and `tape_width_mm`. A slot that takes cut tape rather than reels sets `accepts_cut_tape = 1`.
  This compatibility info lets the server suggest a location when a user scans a lot that needs putting away.
- Key questions `stock.py` answers: how much of part X do I have, where is it, and where should this lot go.

### core/project.py
- `project`: an assembly of parts (a PCB / product).
- `project_part`: the BoM of a project. One row per designator (`R1`, `U3`, ...).
- `part_alternative`: links each `project_part` to the `part`s it may be populated with, in priority order. This is
  the project's only access point into the inventory system.
- Key questions `project.py` answers: what does project X need for N boards, what do I have, and what do I need to order.

### core/scanner/
Turns photos of part labels into one structured, ingestible record (a dataclass), regardless of vendor.
- Implemented: DataMatrix / QR / Code 128 detection with bounding boxes and payloads (`decode`), Digi-Key, Mouser
  and LCSC parsers, and a generic ECIA fallback (`vendor = "other"`, requires a part-number DI `1P` or `P`,
  so our own location labels don't parse as parts). Still to add: Avnet, manufacturer reel labels
  (e.g. TI). `scan` also resolves our own labels (`Scan.label`, see core/label.py).
- Decoding uses zxing-cpp's `Plain` text mode so ECIA separators (RS `\x1e`, GS `\x1d`, EOT `\x04`) survive;
  `ecia.fields` also accepts the Unicode control pictures (`␞ ␝ ␄`) that other readers emit.
- Each vendor is one module with `parse(payload) -> ScannedPart | None`, listed in `PARSERS` in
  `core/scanner/__init__.py`. The first match wins, so the generic fallback stays last.
  ECIA vendors call `ecia.fields` (DI -> value) and `ecia.part`, overriding which DIs hold `vendor_pn` / `order_ref`.
- Vendor detection is heuristic: Digi-Key by its internal `11Z`-`20Z` DIs or a `-ND` part number; Mouser by a
  leading `>` or `11K` + `14K`. Verify against real labels and add fixtures when a label misparses.
- Real-label findings: Digi-Key's `P` may be the customer's own reference, so `30P` (Digi-Key PN) wins when present;
  Mouser labels carry no Mouser part number; LCSC uses a QR `{pc:C123,pm:<MPN>,qty:..,on:<order>,...}`.
- Output fields: `vendor`, `mpn`, `manufacturer`, `vendor_pn`, `quantity`, `order_ref` (if present), `raw`.

### core/vendor/
New-part search. Vendors such as Digi-Key and Mouser have APIs that can be queried by search string.
- `vendor.search(query)` fans out to every configured vendor and returns `Offer`s
  (`vendor`, `vendor_pn`, `mpn`, `manufacturer`, `description`, `url`, `raw`). `raw` keeps the vendor's
  own product JSON verbatim so the metadata can be audited against the source later.
- `vendor.enrich_part(conn, part_id, vendor_name=None)` fills a part's missing description /
  manufacturer (existing values are never overwritten) and adds a `vendor_part` per vendor whose
  catalogue has the exact MPN. Parts flagged `no_enrich` (generic parts) are skipped before any API
  call, and `scripts/enrich_parts.py` doesn't even POST them. Enrich returns a note, and API
  problems come back as the note text instead of raising — enriching must never undo
  the write that triggered it.
- `Offer.part_row()` / `Offer.vendor_part_row(part_id)` produce the kwargs for
  `stock.create_part` / `stock.create_vendor_part`, so a picked result fills the row entries directly.
- To add a vendor, write `core/vendor/<vendor>.py` with `configured()` and `search(query, limit)`
  and add it to `VENDORS` in `core/vendor/__init__.py`. Unconfigured vendors are skipped silently.
- API keys come from environment variables, never the repo: `DIGIKEY_CLIENT_ID` +
  `DIGIKEY_CLIENT_SECRET` (production app, OAuth2 client credentials, token cached until expiry)
  and `MOUSER_API_KEY`. HTTP uses stdlib urllib — no new dependency for two JSON APIs.
- Real-API findings: Mouser can emit `MouserPartNumber: "N/A"` (treated as missing);
  Digi-Key's keyword search ignores `RecordCount` (returns its default page size).

### core/label.py
Generates labels for the Brother QL-700 (62 mm tape, 696 dots) with Pillow, zxing-cpp (Code 128 bars) and
`brother_ql`. Every label shows a name and an optional description, then one Code 128 per code with its text,
and on the right a square DataMatrix holding an ECIA (ISO/IEC 15434 format 06) payload: the standard DIs
`1P` (MPN, else the part name), `1V`, `Q`, `K` where they apply, plus the custom DI `21Z` carrying the label's
own code (`11Z`-`20Z` are Digi-Key's internals). Any ECIA reader makes sense of the label outside this system;
`read_label` resolves the `21Z` value back to the record. The DataMatrix is sized to the height the text and
barcodes already need (3-8 dots per module) so it doesn't make labels taller. Our own labels scan as both a
resolved label and a generic ECIA part; consumers prefer the label (the bench does).
- `part_lot` label: two barcodes, the `part_lot` ID and the `part` ID. Used to find, move and query the lot.
- `location` label: the `location` ID. When a user creates or moves a `part_lot`, they scan the location barcode
  to say "it's going in here".
- Barcode payloads are prefixed so a scan is self-describing: `L<id>` = part_lot, `P<id>` = part, `S<id>` = location
  (storage), `B<id>` = build session. Any endpoint that accepts a scan can resolve the prefix.
- New labels print in the Part-DB-era form `L_00000000000012` (`P`/`L` 14 digits, `S`/`B` 12) so all labels
  match; `read_label` accepts that and the short `L12`.
- `try_print` reports printer failures as text, so a print problem never undoes the write that preceded it.

## Tables
Keep this section in sync with the schema in `core/db.py`. Tables have `id INTEGER PRIMARY KEY` except the
two composite-key link tables noted below. Mutable records have `created_at` / `updated_at` (ISO-8601 TEXT, UTC);
append-only movements have `created_at`. Tree roots are unique by name as well as siblings by `(parent_id, name)`.

| Table | Columns | Notes |
|---|---|---|
| `category` | `name`, `parent_id → category` | `UNIQUE(parent_id, name)` |
| `location` | `name`, `parent_id → location`, `slot_kind`, `tape_width_mm?`, `pnp_slot?`, `accepts_cut_tape`, `max_lots?` | `UNIQUE(parent_id, name)`; `slot_kind`: `standard \| reel \| pnp_feeder` |
| `part` | `name`, `mpn?`, `manufacturer?`, `description?`, `category_id → category`, `no_enrich` | `UNIQUE(manufacturer, mpn)`; `no_enrich` (default 0) excludes generic parts from vendor enrichment |
| `vendor_part` | `part_id → part`, `vendor`, `vendor_pn`, `url?` | `UNIQUE(vendor, vendor_pn)` |
| `part_lot` | `part_id → part`, `vendor_part_id? → vendor_part`, `location_id? → location`, `quantity`, `status`, `lot_type`, `tape_width_mm?`, `order_ref?`, `raw_scan?` | `quantity` must equal the sum of its movements; `raw_scan` is the vendor label text, byte for byte |
| `stock_movement` | `part_lot_id → part_lot`, `reason`, `qty_delta`, `from_location_id?`, `to_location_id?`, `from_status?`, `to_status?`, `build_session_id?`, `note?` | append-only; `reason`: `intake \| move \| consume \| adjust \| status` |
| `project` | `name`, `description?` | `UNIQUE(name)` |
| `project_part` | `project_id → project`, `designator`, `note?` | `UNIQUE(project_id, designator)` |
| `part_alternative` | `project_part_id → project_part`, `part_id → part`, `priority` | PK `(project_part_id, part_id)`; lower priority = preferred |
| `build_session` | `project_id → project`, `board_qty`, `kind`, `state`, `closed_at?` | `kind`: `pnp \| hand`; `state`: `picking \| building \| returning \| closed` |
| `build_session_lot` | `build_session_id → build_session`, `part_lot_id → part_lot`, `pnp_slot?`, `qty_out`, `qty_back?` | PK `(build_session_id, part_lot_id)` |

## Usage Principles
- The number of steps is the main cost. Every flow should be doable in as few scans/taps as possible.
  Prefer scan over type, and type over click-through-forms.
- The system suggests, the user confirms. Never make the user work out where something goes.
- Assume people are tired, lazy or stressed and won't always record what they did. Never block on stale data.
  Accept the scan, log the movement, and flag inconsistencies instead of rejecting them.
- Every scan is self-describing (barcode prefixes), so one "scan" input can drive any flow.
- History is never lost: changes are movements, not overwrites.

## User Flow Style
Each flow is one module in `flows/` and is documented here with this template:

```
### <Flow name>
- Trigger:  what the user is doing when they start this
- Input:    what they scan / type
- Steps:    numbered, from the user's point of view
- Output:   what the API returns (and prints, if a label)
- Writes:   tables written; must include stock_movement if stock changes
```

Endpoints are thin: parse input, call `core/`, return output. Business logic lives in `core/`.

## User Flows

### Manage categories and locations (implemented)
- Trigger: set up or reorganize inventory storage and part classification.
- Input: a node name with optional `parent_id`, or an `A->B->C` path.
- Steps: 1. create a node or create/reuse a path; 2. list/read nodes; 3. patch a name, parent, or slot properties;
  4. delete unused leaf nodes.
- Output: nodes with IDs, parent IDs, timestamps, and location slot properties.
- Writes: `category` or `location`. Cycles and duplicate siblings/roots are rejected.
- API: `GET/POST /categories`, `GET/PATCH/DELETE /categories/{id}`, `POST /categories/path`;
  the same routes exist under `/locations`. Path requests use `{"path": "A->B->C"}` and return the leaf.
  Lists use `limit` (1..1000, default 100) and `offset` (default 0), ordered by ID.
  Nodes referenced by children, parts, lots, or history cannot be deleted (409).

### Manage stock records (implemented)
- Trigger: create inventory records or correct a count, status, or storage location.
- Input: part / vendor-part fields, or a lot's part ID, quantity, type, status, and optional location/vendor IDs.
- Steps: 1. create a part (optionally with a category path); 2. add vendor references; 3. receive a lot;
  4. patch the lot as it moves or its quantity/status changes; 5. retire a lot when no longer needed.
- Output: current records and a lot's ordered movement history.
- Writes: `part`, `vendor_part`, `part_lot`, `stock_movement`; optionally `category` for a new part's path.
- API: `GET/POST /parts`, `/vendor-parts`, `/lots`; `GET/PATCH/DELETE /parts/{id}`,
  `/vendor-parts/{id}`, `/lots/{id}`; `GET /lots/{id}/movements`.
  Lists use the same pagination as trees. `GET /parts?q=` matches name, MPN, manufacturer or description
  (case-insensitive substring); `GET /parts?category_id=` covers the category's whole subtree and combines
  with `q`; `GET /lots` filters by `part_id`, `location_id` and/or `status`, and `unlocated=true` lists
  lots never shelved (the putaway queue) — enough for "what's in this box" and a stocktake list. Part creation accepts either `category` (path) or `category_id`.
  PATCH distinguishes omitted fields from explicit `null` for clearing optional values.
  Lot PATCH accepts `reason` (`adjust` by default) and optional `note`. Quantity changes use `adjust` or `consume`;
  `consume` must reduce quantity. `move` cannot change quantity/status; `status` cannot change quantity/location.
  New lots always record `intake`, including zero-quantity planned stock.
  Lot DELETE returns the retained lot with quantity zero, no location, and `expired` status, recording an
  adjustment rather than deleting history. Part/vendor identity links are protected by foreign keys.
  Slot metadata is stored, but compatibility suggestions and capacity checks are not implemented yet.
- Core usage: `db.connect(path)` then `db.init_db(conn)`; call `stock.create_part`, `stock.receive_lot`,
  `stock.write_lot(..., LotChange(...))`, tree helpers, or `records.get/list_records/delete`.
  Commit or roll back explicitly and close the connection. Core helpers do not commit.
  HTTP requests commit on success and roll back on failure. Missing records return 404, invalid input 422,
  and uniqueness/reference conflicts 409. Stock state and its movement are written atomically.

### Scan a label (implemented)
- Trigger: a vendor label (or anything with a DataMatrix / QR code) needs identifying.
- Input: a photo upload, or the text a handheld 2D scanner typed.
- Steps: 1. photograph or scan the label; 2. read the decoded codes and parsed part records.
- Output: `POST /scan/image` (multipart `file`) returns `[{code: {format, payload, box}, part, label}]`;
  `POST /scan/text` (`{"payload": ...}`) returns `{label, part}`. `label` is `{table, id}` for our own labels,
  `part` the parsed vendor label; either is null when it doesn't apply.
  Unreadable images return 422.
- Writes: none. Matching / creating parts and lots from a scan belongs to the intake flow.

### Receive a vendor label (implemented)
- Trigger: an order arrives, or existing stock without a record is found.
- Input: a vendor label (Digi-Key, Mouser, LCSC, other ECIA), optionally a shelf label.
- Steps: 1. scan the label; the preview says what will happen; 2. confirm (bench: `r`); 3. optionally scan a shelf
  label in the same view to shelve it; 4. print the lot label (bench: `p`, API: `print_label`).
- Matching: vendor part by (vendor, vendor PN); else part by MPN (lowest ID; others reported as possible duplicates);
  else a new part named by its MPN with the label's manufacturer. A new vendor part is added when the label has a
  vendor PN; labels without one (Mouser) link the part's only vendor part from that vendor. Lot type comes from the
  Digi-Key PN suffix (`TR`/`-2`/`DKR`/`-6` reel, `CT`/`-1` cut tape), otherwise `bag`. The label's raw text is
  stored; a label already on a lot is refused (409) unless `allow_duplicate` is set.
- Output: `POST /intake/preview` (`{payload}`) returns the plan; `POST /intake` (`{payload, quantity?, lot_type?,
  location_id? | location_label?, category?, allow_duplicate?, print_label?}`) returns
  `{plan, lot, enrichment, print_error}`. `enrichment` is the vendor-API note: new parts, and labels without a
  vendor PN (Mouser), get missing part fields filled and a `vendor_part` added (Mouser scans finally get the
  real Mouser PN). Preview never calls the vendor APIs; a failure there is a note, never a failed receive.
- Writes: `part`, `vendor_part`, `part_lot`, `stock_movement (intake)`, optionally `category`; shelving in the
  same scan goes on the intake movement (`location_id` on `POST /intake`), a later shelf scan is a
  `stock_movement (move)` via `PATCH /lots/{id}`.

### Search vendor catalogues and enrich parts (implemented)
- Trigger: a part needs its details filled (description, manufacturer, vendor PNs) or you want to
  see what a vendor sells before creating a part.
- Input: a search string, or a part ID for enrichment.
- Output: `GET /vendors/search?q=...&limit=` returns `Offer`s including the vendor's raw product
  JSON; `POST /vendors/enrich/{part_id}[?dry_run=true]` fills the part's missing
  description/manufacturer and adds a `vendor_part` per vendor with the exact MPN, returning
  `{note}`. The API is the centre: the bench (`e` key, and intake itself) and
  `scripts/enrich_parts.py` exercise these endpoints rather than calling `core/vendor` directly.
- Writes: none for search; enrich writes `part` and `vendor_part` (no stock movement: no stock
  state changes).

### Print labels (implemented)
- Trigger: a lot, part or location needs a (new) label.
- Output: `GET /labels/{part|part_lot|location}/{id}.png` previews; `POST .../print` prints (503 with the
  reason when the printer is not set up or fails).
- Writes: none.

The remaining flows describe the planned higher-level features; allocation, putaway suggestions,
and build-session behavior are not implemented yet.

### Create a new part
- Trigger: a new part is needed that isn't in the system yet.
- Input: an MPN / search string, or a scanned vendor label. (`GET /vendors/search` is the helper that
  feeds this; the user picks a result, which pre-fills a form.)
- Steps: 1. search vendors (or parse the scan); 2. pick the result — it pre-fills a form; 3. the user edits
  the fields (the user owns the final part entry) and confirms the category path; 4. submit through the
  existing `POST /parts` + `POST /vendor-parts`. No pick-and-create endpoint is planned: the form edits the
  offer first, and the stock endpoints already accept the edited values. What's missing is the UI itself.
- Output: the `part` (and `vendor_part`s), created or matched to an existing one.
- Writes: `part`, `vendor_part`, `category` (if new branches).

### Stock intake from an order (implemented as "Receive a vendor label", except location suggestions)
- Trigger: an order arrives.
- Input: scan each vendor label (photo), then scan a location label (or accept the suggestion).
- Steps: 1. scan label → matched/created part; 2. confirm qty + `lot_type`; 3. print `part_lot` label;
  4. server suggests a compatible location; 5. scan location to confirm.
- Output: the new `part_lot` with its label and location.
- Writes: `part_lot`, `stock_movement (intake)`, possibly `part` / `vendor_part`.

### Plan an order against a project
- Trigger: about to build N boards of a project.
- Input: `project_id`, `board_qty`.
- Steps: 1. expand BoM × N; 2. allocate available `active` stock by alternative priority; 3. list the shortfall.
- Output: per BoM line: needed, available, short, and the cheapest/preferred `vendor_part` to order.
  Optionally creates `part_lot`s with `status = in_cart`.
- Writes: none, or `part_lot (in_cart)` + `stock_movement (status)` if the user accepts.

### Query what parts exist for a project
- Trigger: "can I build this?" / "what's in this project?"
- Input: `project_id`.
- Output: BoM lines with alternatives, matching lots, quantities and locations.
- Writes: none.

### Build session (picking, building, returning)
Lots are claimed for a build rather than tracked per pick, because it's not known exactly which lot gets used and
people won't record every movement. A `build_session` commits lots to a build.
- Trigger: starting a build of N boards (`kind = pnp` or `hand`).
- Steps:
  1. Start session → server generates a picking slip (which lots, from which locations).
     - `pnp`: compare against what's currently loaded in feeders, then list what to keep, what to remove,
       what to load and into which `pnp_slot`, and what to place manually/unprogrammed.
     - `hand`: list part, designators, qty, and location for each line.
  2. Scan each lot as it's picked → added to `build_session_lot`.
  3. Build.
  4. Close session → scan lots back in (see the putaway flow). Remaining qty can be entered or estimated from the
     BoM, and the difference is logged as `consume`.
- Writes: `build_session`, `build_session_lot`, `stock_movement (move, consume)`.

### Scan and put away ("where does this go?")
- Trigger: the user is tired and just wants to put stuff back.
- Input: scan a `part_lot` label.
- Steps: 1. server returns the lot's home location, or suggests the best compatible free location;
  2. user scans the location to confirm (or scans a different one, which is accepted and logged).
- Rules: locations default to `standard` with optional `max_lots`. Reels go to `reel` slots with
  `tape_width_mm` ≥ lot width. Prefer the lot's previous location, then same-category neighbours.
- Writes: `stock_movement (move)`.

## Agent Rules
- Keep the Tables section and the enum lists in this file in sync with `core/db.py` on every schema change.
- Every new flow gets a section above (using the template) and a test in `tests/`.
- Don't add dependencies without saying why in the PR/commit message.
- Don't touch the real SQLite file in tests. Scripts go through the running API rather than opening the
  file themselves (`import_partdb.py` excepted: it takes an explicit `--db` target).

## Open Questions
- PnP slot model: is `slot_kind = pnp_feeder` + `tape_width_mm` + `accepts_cut_tape` enough, or do feeders need
  their own table (feeder type, which machine)?
- Should `part_lot.quantity` be stored (fast) or always derived from `stock_movement` (pure)? Currently stored,
  with the sum of movements as an invariant checked in tests.
- Build session close-out: count remaining qty, weigh it, or estimate from the BoM × boards?
- Does `expired` cover MSL / shelf-life, or does that need its own fields (opened_at, MSL level)?
