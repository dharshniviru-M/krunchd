-- Order-to-Audit schema (SQLite).
-- Conventions:
--   * Quantities are INTEGERS in the item's base unit: g, ml, pcs or pkt.
--     (10.5 L of oil is stored as 10500 ml) -> no float drift.
--   * Money is INTEGER paise. Rates are paise per *stock unit* (per kg, per L, per pc, per pkt).
--   * Stock balances are never stored: they are SUM()s over stock_moves.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  full_name     TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('salesman','admin','production','accountant','owner')),
  active        INTEGER NOT NULL DEFAULT 1,
  monthly_target_paise INTEGER NOT NULL DEFAULT 0   -- salesman sales target (taxable value)
);

CREATE TABLE IF NOT EXISTS items (
  id               INTEGER PRIMARY KEY,
  code             TEXT NOT NULL UNIQUE,
  name             TEXT NOT NULL,
  kind             TEXT NOT NULL CHECK (kind IN ('RAW','PACK','FG')),
  base_unit        TEXT NOT NULL CHECK (base_unit IN ('g','ml','pcs','pkt')),
  stock_unit       TEXT NOT NULL,              -- kg, L, pcs, pkt (display + rate unit)
  hsn              TEXT,
  gst_rate_bp      INTEGER NOT NULL DEFAULT 0, -- basis points, 500 = 5%
  sale_price_paise INTEGER,                    -- FG: list price per packet, before tax
  pack_weight_g    INTEGER,                    -- FG: net weight per packet
  carton_qty       INTEGER,                    -- FG: packets per carton (UoM conversion)
  shelf_life_days  INTEGER,                    -- FG: for expiry date of batches
  reorder_level    INTEGER NOT NULL DEFAULT 0, -- base units
  active           INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS customers (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,
  ctype       TEXT NOT NULL CHECK (ctype IN ('RETAILER','DISTRIBUTOR')),
  gstin       TEXT,
  state_code  TEXT NOT NULL,    -- GST state code, e.g. 33 = Tamil Nadu, 29 = Karnataka
  state_name  TEXT NOT NULL,
  address     TEXT,
  phone       TEXT,
  salesman_id INTEGER REFERENCES users(id),
  credit_limit_paise INTEGER NOT NULL DEFAULT 0   -- 0 = no limit
);

-- Optional customer-specific price (overrides item list price).
CREATE TABLE IF NOT EXISTS customer_prices (
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  item_id     INTEGER NOT NULL REFERENCES items(id),
  price_paise INTEGER NOT NULL,
  PRIMARY KEY (customer_id, item_id)
);

CREATE TABLE IF NOT EXISTS suppliers (
  id         INTEGER PRIMARY KEY,
  name       TEXT NOT NULL,
  gstin      TEXT,
  state_code TEXT,
  phone      TEXT
);

-- Bill of Materials: one active version per product.
CREATE TABLE IF NOT EXISTS boms (
  id               INTEGER PRIMARY KEY,
  product_id       INTEGER NOT NULL REFERENCES items(id),
  version          INTEGER NOT NULL DEFAULT 1,
  batch_output_qty INTEGER NOT NULL,            -- expected good packets per batch
  active           INTEGER NOT NULL DEFAULT 1,
  notes            TEXT
);

CREATE TABLE IF NOT EXISTS bom_lines (
  id      INTEGER PRIMARY KEY,
  bom_id  INTEGER NOT NULL REFERENCES boms(id),
  item_id INTEGER NOT NULL REFERENCES items(id),
  qty_base INTEGER NOT NULL,                    -- standard qty per batch, base units
  -- ISSUE      : actual qty is what the floor issues (flour, oil, cartons)
  -- PER_OUTPUT : actual = std per packet x good output + damaged (pouches)
  basis   TEXT NOT NULL DEFAULT 'ISSUE' CHECK (basis IN ('ISSUE','PER_OUTPUT')),
  UNIQUE (bom_id, item_id)
);

CREATE TABLE IF NOT EXISTS sequences (
  prefix TEXT NOT NULL,
  fy     TEXT NOT NULL,
  last   INTEGER NOT NULL,
  PRIMARY KEY (prefix, fy)
);

CREATE TABLE IF NOT EXISTS purchases (
  id                  INTEGER PRIMARY KEY,
  number              TEXT NOT NULL UNIQUE,
  supplier_id         INTEGER NOT NULL REFERENCES suppliers(id),
  date                TEXT NOT NULL,
  supplier_invoice_no TEXT,
  taxable_paise       INTEGER NOT NULL DEFAULT 0,
  tax_paise           INTEGER NOT NULL DEFAULT 0,
  total_paise         INTEGER NOT NULL DEFAULT 0,
  created_by          INTEGER REFERENCES users(id),
  created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_lines (
  id            INTEGER PRIMARY KEY,
  purchase_id   INTEGER NOT NULL REFERENCES purchases(id),
  item_id       INTEGER NOT NULL REFERENCES items(id),
  qty_base      INTEGER NOT NULL CHECK (qty_base > 0),
  rate_paise    INTEGER NOT NULL,   -- per stock unit
  amount_paise  INTEGER NOT NULL,
  gst_rate_bp   INTEGER NOT NULL DEFAULT 0,
  tax_paise     INTEGER NOT NULL DEFAULT 0,
  batch_no      TEXT,
  expiry_date   TEXT
);

CREATE TABLE IF NOT EXISTS production_runs (
  id                  INTEGER PRIMARY KEY,
  number              TEXT NOT NULL UNIQUE,
  date                TEXT NOT NULL,
  product_id          INTEGER NOT NULL REFERENCES items(id),
  bom_id              INTEGER NOT NULL REFERENCES boms(id),
  batch_milli         INTEGER NOT NULL,     -- 1000 = 1 batch, 1500 = 1.5 batches
  planned_output      INTEGER NOT NULL,     -- packets, from BOM
  actual_output       INTEGER NOT NULL,     -- good packets
  scrap_g             INTEGER NOT NULL DEFAULT 0, -- broken / burnt product, grams
  batch_no            TEXT NOT NULL,
  expiry_date         TEXT,
  material_cost_paise INTEGER NOT NULL DEFAULT 0,
  yield_variance_bp   INTEGER NOT NULL DEFAULT 0,
  yield_flagged       INTEGER NOT NULL DEFAULT 0,
  tolerance_bp        INTEGER NOT NULL,
  status              TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED','REVERSED')),
  notes               TEXT,
  created_by          INTEGER REFERENCES users(id),
  created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_lines (
  id                 INTEGER PRIMARY KEY,
  run_id             INTEGER NOT NULL REFERENCES production_runs(id),
  item_id            INTEGER NOT NULL REFERENCES items(id),
  planned_qty_base   INTEGER NOT NULL,
  actual_qty_base    INTEGER NOT NULL,
  wastage_qty_base   INTEGER NOT NULL DEFAULT 0,
  value_paise        INTEGER NOT NULL,
  variance_bp        INTEGER NOT NULL,
  flagged            INTEGER NOT NULL DEFAULT 0
);

-- Labour, power, gas... either for a specific run (run_id) or for a month (allocated).
CREATE TABLE IF NOT EXISTS overheads (
  id           INTEGER PRIMARY KEY,
  date         TEXT NOT NULL,
  month        TEXT NOT NULL,              -- YYYY-MM
  run_id       INTEGER REFERENCES production_runs(id),
  category     TEXT NOT NULL CHECK (category IN ('LABOUR','POWER_GAS','OTHER')),
  amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
  notes        TEXT,
  created_by   INTEGER REFERENCES users(id),
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
  id           INTEGER PRIMARY KEY,
  number       TEXT NOT NULL UNIQUE,
  client_uuid  TEXT UNIQUE,                 -- idempotency key for offline sync
  date         TEXT NOT NULL,
  salesman_id  INTEGER NOT NULL REFERENCES users(id),
  customer_id  INTEGER NOT NULL REFERENCES customers(id),
  status       TEXT NOT NULL CHECK (status IN
               ('SUBMITTED','ON_HOLD','APPROVED','REJECTED','INVOICED','DISPATCHED','CANCELLED')),
  remarks      TEXT,
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_lines (
  id          INTEGER PRIMARY KEY,
  order_id    INTEGER NOT NULL REFERENCES orders(id),
  item_id     INTEGER NOT NULL REFERENCES items(id),
  qty         INTEGER NOT NULL CHECK (qty > 0),   -- packets
  rate_paise  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS invoices (
  id               INTEGER PRIMARY KEY,
  number           TEXT NOT NULL UNIQUE,         -- INV/2026-27/0001
  fy               TEXT NOT NULL,
  date             TEXT NOT NULL,
  order_id         INTEGER NOT NULL UNIQUE REFERENCES orders(id),
  customer_id      INTEGER NOT NULL REFERENCES customers(id),
  place_of_supply  TEXT NOT NULL,                -- state code
  intra_state      INTEGER NOT NULL,
  taxable_paise    INTEGER NOT NULL,
  cgst_paise       INTEGER NOT NULL,
  sgst_paise       INTEGER NOT NULL,
  igst_paise       INTEGER NOT NULL,
  total_paise      INTEGER NOT NULL,
  status           TEXT NOT NULL DEFAULT 'POSTED' CHECK (status IN ('POSTED','CANCELLED')),
  dispatched_on    TEXT,
  vehicle_no       TEXT,
  created_by       INTEGER REFERENCES users(id),
  created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_lines (
  id            INTEGER PRIMARY KEY,
  invoice_id    INTEGER NOT NULL REFERENCES invoices(id),
  item_id       INTEGER NOT NULL REFERENCES items(id),
  hsn           TEXT,
  qty           INTEGER NOT NULL,
  rate_paise    INTEGER NOT NULL,
  taxable_paise INTEGER NOT NULL,
  gst_rate_bp   INTEGER NOT NULL,
  cgst_paise    INTEGER NOT NULL,
  sgst_paise    INTEGER NOT NULL,
  igst_paise    INTEGER NOT NULL
);

-- Posted invoices are never deleted: they are cancelled by a credit note.
CREATE TABLE IF NOT EXISTS credit_notes (
  id            INTEGER PRIMARY KEY,
  number        TEXT NOT NULL UNIQUE,
  date          TEXT NOT NULL,
  invoice_id    INTEGER NOT NULL REFERENCES invoices(id),
  reason        TEXT NOT NULL,
  taxable_paise INTEGER NOT NULL,
  cgst_paise    INTEGER NOT NULL,
  sgst_paise    INTEGER NOT NULL,
  igst_paise    INTEGER NOT NULL,
  total_paise   INTEGER NOT NULL,
  created_by    INTEGER REFERENCES users(id),
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
  id           INTEGER PRIMARY KEY,
  number       TEXT NOT NULL UNIQUE,
  date         TEXT NOT NULL,
  customer_id  INTEGER NOT NULL REFERENCES customers(id),
  invoice_id   INTEGER REFERENCES invoices(id),
  amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
  mode         TEXT NOT NULL,          -- CASH, UPI, NEFT, CHEQUE
  reference    TEXT,
  created_by   INTEGER REFERENCES users(id),
  created_at   TEXT NOT NULL
);

-- THE stock ledger. Every row points to its source document.
CREATE TABLE IF NOT EXISTS stock_moves (
  id          INTEGER PRIMARY KEY,
  date        TEXT NOT NULL,
  item_id     INTEGER NOT NULL REFERENCES items(id),
  qty_base    INTEGER NOT NULL,      -- + in, - out
  value_paise INTEGER NOT NULL,      -- + in, - out (weighted-average cost)
  move_type   TEXT NOT NULL CHECK (move_type IN
              ('OPENING','PURCHASE','PROD_ISSUE','PROD_OUTPUT','OVERHEAD_ABSORB',
               'SALE_DISPATCH','SALE_RETURN','ADJUSTMENT','REVERSAL')),
  source_type TEXT NOT NULL CHECK (source_type IN
              ('OPENING','PURCHASE','RUN','OVERHEAD','INVOICE','CREDIT_NOTE','ADJUSTMENT')),
  source_id   INTEGER,
  source_ref  TEXT,                  -- human readable document number
  batch_no    TEXT,
  expiry_date TEXT,
  note        TEXT,
  created_by  INTEGER REFERENCES users(id),
  created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_moves_item_date ON stock_moves(item_id, date, id);

CREATE TABLE IF NOT EXISTS audit_log (
  id        INTEGER PRIMARY KEY,
  ts        TEXT NOT NULL,
  user_id   INTEGER REFERENCES users(id),
  action    TEXT NOT NULL,
  entity    TEXT NOT NULL,
  entity_id INTEGER,
  details   TEXT
);
