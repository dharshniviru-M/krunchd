<p align="center"><img src="ota/static/favicon.svg" width="72" alt=""></p>

# krunchd — from order to audit, no crumbs lost

A small snack factory's whole loop in one app: the salesman's order on the road → approval → GST invoice → dispatch,
the production floor's BOM and batch → stock, cost per packet → the accountant's monthly reports.

Working prototype for the NIT Trichy CDI internship problem ("Order-to-Audit"). One system where every
transaction is entered once at its source and flows into stock, production, costing and
accounts. The **production loop (BOM, planned vs actual, variance, cost per packet)** is
built first and tested hardest, because it carries the most weight.

## Run it

```bash
# Option A – Docker (one command)
docker compose up --build          # http://localhost:8000

# Option B – plain Python 3.11+
pip install -r requirements.txt
python run.py                      # creates + seeds ota.db on first start, http://localhost:8000

# Reset to the clean section-5 master data (before recording the demo)
python seed.py --reset

# Run the whole section-5 benchmark as a script and print every checked number
python benchmark.py

# Tests (stock maths, GST maths, units, full benchmark via the UI, role access, search, Tally, e-invoice)
pytest
```

### Windows: no commands needed

| Double-click | What it does |
| --- | --- |
| `start.bat` | installs packages (first time), starts the app, opens the browser |
| `reset_clean_data.bat` | wipes data and loads the clean section-5 master data (use before the demo video) |
| `load_demo_data.bat` | wipes data and loads 7 weeks of made-up history + the benchmark day, so the dashboard charts are full |

### Test logins (password = username + `123`)

| Role | Username | Lands on |
| --- | --- | --- |
| Salesman | `salesman_a`, `salesman_b` | Mobile order screen |
| Factory admin | `admin` / `admin123` | Orders inbox |
| Production supervisor | `production` | Production runs |
| Accountant / auditor (read-only) | `accountant` | Reports |
| Owner | `owner` | Dashboard |

## Stack and why

**Python 3 + Flask + SQLite, server-rendered HTML, with a small service-worker/localStorage layer for the salesman screen.**
A factory with 5–15 users does not need a SPA or a database server: one process and one
file-based database run on a ₹500/month VPS or the office PC and are trivial to back up.
All business rules live in one plain-Python module (`ota/services.py`) that the web layer,
the seed script, the benchmark script and the tests all call — so the numbers in the demo,
the tests and the README come from the same code. SQLite can be swapped for PostgreSQL
later; the SQL is standard.

## Project layout

```
ota/schema.sql     tables (read this first – every column is commented)
ota/money.py       integer-paise money, GST split, variance in basis points
ota/units.py       kg/g, L/ml, pcs, pkt, carton conversion to integer base units
ota/services.py    all business logic (stock ledger, purchase, BOM, production, sales, GST, payments, costing)
ota/reports.py     monthly audit reports (one object -> HTML / CSV / Excel / PDF)
ota/exporters.py   CSV, Excel, PDF writers + GST invoice PDF
ota/web.py         Flask routes, role checks, search, settings
ota/dashboard.py   data for the interactive dashboard
ota/integrations.py Tally XML + GST e-invoice JSON
ota/i18n.py        English -> Tamil labels
ota/help.py        ? help tips per page (English / Tamil)
ota/db.py          connection, transactions, small column migrations for older databases
ota/templates/     screens;  ota/static/sales.js + sw.js = offline order capture
seed.py            section-5 master data + opening stock
benchmark.py       runs section 5 end to end and prints results
tests/             pytest: units & money, benchmark numbers, full UI flow + role access
DESIGN.md          design note (data model, stock & BOM computation, costing)
```

## Features against the section 6 tiers

**Must have — all done**

- [x] Login with 5 roles (salesman, admin, production, accountant, owner); every route checks the role; accountant is read-only
- [x] Product, customer, raw-material/packaging, supplier and BOM masters (BOM is versioned)
- [x] Mobile-friendly order entry (big +/− buttons, "+1 carton", running total) and admin approval with edit of qty/price
- [x] GST tax invoice as PDF: GSTIN, HSN, taxable value, CGST+SGST or IGST by place of supply, `INV/2026-27/0001` numbering per financial year, amount in words
- [x] Production run that issues raw/packaging stock and adds finished goods automatically
- [x] Planned vs actual consumption and yield, with variance %
- [x] Stock summary and stock ledger (every movement with its source document)
- [x] Sales register and stock report exportable to CSV / Excel (and PDF)

**Should have — all done**

- [x] Purchases with supplier records (purchase register)
- [x] Payments against invoices or on account; outstanding and ageing (0-30/31-60/61-90/90+)
- [x] Cost per packet with labour, power/gas and other overheads; margin vs selling price
- [x] GST summary shaped like GSTR-1 (4A B2B, 7 B2CS, 9B CDNR, 12 HSN) with a GSTR-3B 3.1(a) total
- [x] Variance alerts beyond tolerance (3 %, configurable in `settings`) on run screen and owner dashboard
- [x] **Interactive owner dashboard** (`/dashboard`, owner and admin): time-range switch (today / 7 days / 30 days / this month) with change vs the previous period; KPI tiles with sparklines that link to the underlying report; sales-vs-collections chart with crosshair tooltip and keyboard reading; clickable order pipeline; **production run explorer** (cost build-up of one packet up to the selling price, cost-per-packet by run — click a bar to switch run — and a planned-vs-actual variance chart with the tolerance band); stock health with reorder ticks and status labels; receivables ageing; "what to make next"; live activity feed; table view for charts; auto-refresh every minute. Plain SVG + JS, no chart library, works offline. Colours follow a colour-blind-safe validated palette, and every status carries an icon + label, not colour alone

**Stretch goals done**

- [x] Offline order capture with sync — orders are queued on the phone and resent when the network returns; a client UUID makes re-sends idempotent (tested)
- [x] Batch and expiry tracking: every run creates a batch number + expiry (shelf life); dispatch picks batches **first-expiry-first-out**
- [x] Reorder levels and low-stock alerts for raw materials
- [x] Production planning from pending orders ("Distributor B: make 1 batch")

**More features**

- [x] **Ctrl + K global search** — orders, invoices, runs/batches, items and customers, filtered by role (a salesman only finds his own customers)
- [x] **Tamil / English toggle** (தமிழ்) for menus and the floor-staff screens: production run entry, purchases, stock, salesman order
- [x] **Repeat last order** for salesmen: one tap fills the shop's previous order
- [x] **Tally XML export** of sales vouchers (party Dr, sales Cr, CGST/SGST/IGST Cr; debits = credits, tested)
- [x] **GST e-invoice JSON** (INV-01 v1.1 shape) per invoice, ready for a GSP/IRP
- [x] **Settings page**: company name, GSTIN, address, bank details & footer printed on the invoice, variance tolerance %; every change audit-logged
- [x] **Change password** for every user
- [x] **Notifications bell** with role-specific alerts: orders waiting for approval, on-hold orders that can now be approved, overdue (>30 days) invoices, customers over credit limit, undispatched invoices, low raw stock, batches to make, batches expiring within 30 days, flagged yields, and for salesmen their target progress and held/rejected orders
- [x] **Customer credit limits**: approval is blocked when unpaid invoices + approved orders + this order (with GST) exceed the limit; admin can override with a reason (audit-logged as CREDIT_OVERRIDE)
- [x] **WhatsApp payment reminders**: one tap opens WhatsApp with a polite message listing each unpaid invoice
- [x] **Batch trace & recall** (`/trace`): for any batch, the run and latest material purchases it came from, every customer/invoice it went to (with a WhatsApp recall message), returns, and a timeline of all its movements
- [x] **Salesman monthly targets & leaderboard**: targets set in Settings; progress card on the salesman's phone; 🥇🥈 leaderboard on the owner dashboard
- [x] **Today page** (home for admin and production): greeting, quick-action buttons, live counts (to approve / invoice / dispatch, packets made, collected), a tick-off to-do list, smart reorder and today's summary
- [x] **Customer 360**: card grid with what each shop bought, owes and credit used; customer page with running-balance **statement** (PDF + WhatsApp), monthly purchases, recent orders, special prices and a **pay-by-UPI QR**; salesmen see only their own shops
- [x] **Smart reorder**: average daily use over the last 30 days (min. 7-day base) → days of stock left → quantity to buy to cover 15 days + reorder level, with last rate and supplier; one click pre-fills the purchase form
- [x] **Delivery challan / packing slip PDF**: full cartons + loose packets, batch numbers and expiry packed (FEFO), sign-off lines
- [x] **UPI QR** on the invoice page, invoice PDF and customer statement (UPI ID set in Settings)
- [x] **Special prices per customer** (e.g. distributor rate); new orders pick them up automatically; changes audit-logged
- [x] **Daily summary for WhatsApp**: orders, sales, collections, outstanding, runs with yield and cost/packet, low stock — one tap from Today or the dashboard
- [x] **One-click backup** of the whole database (Settings), logged in the audit trail
- [x] **? Help drawer** on every main page, in English and Tamil for floor/salesman screens
- [x] **Dark mode** 🌙 (its own validated dark palette for charts, not an automatic invert), remembered per browser
- [x] Redesigned UI: sidebar with icons, toasts, mobile drawer, installable as a phone app (PWA manifest + service worker)

**Also built (requirement §7):** invoices are cancelled only through credit notes (stock comes back, receivable and GST reverse); production runs are corrected by a reversal, never edited; append-only audit log of every create/edit/approve/cancel/reverse with user and time.

## Benchmark results (section 5)

Output of `python benchmark.py` (also asserted in `tests/test_benchmark.py` and, through the
real screens, in `tests/test_web_flow.py`):

| Check | Expected | This system |
| --- | --- | --- |
| Flour closing balance | 120 kg | **120 kg** |
| Oil closing balance | 19.5 L | **19.5 L** |
| Pouches closing balance | 306 | **306** (194 consumed = 188 good + 6 damaged) |
| Finished goods after run | 238 | **238** |
| Finished goods after Retailer A dispatch | 88 | **88** |
| Yield variance | 188 vs 200, −6 %, flagged | **−6.00 %, flagged** |
| Oil consumption variance | +5 %, flagged | **+5.00 %, flagged** |
| Retailer A invoice | ₹7,500 + ₹187.50 + ₹187.50 = ₹7,875 | **₹7,875.00** (INV/2026-27/0001) |
| Retailer A outstanding | ₹3,875 | **₹3,875.00** |
| Distributor B order | shortage 32 flagged; IGST if invoiced | **Shortage 32 pkt, approval blocked; IGST ₹300.00 shown; "make 1 batch"** |
| Cost per packet | your figure | **₹31.14** (margin ₹18.86 = 37.72 %) |

Also: spice mix closes at 3.8 kg, cartons at 21.

**Cost per packet working (weighted-average valuation):**

| Item | Qty | Rate | Value |
| --- | --- | --- | --- |
| Flour | 40 kg | ₹43.125/kg weighted average = (100×42 + 60×45)/160 | ₹1,725.00 |
| Oil | 10.5 L | ₹140 | ₹1,470.00 |
| Spice mix | 1.2 kg | ₹200 | ₹240.00 |
| Pouches | 194 (188 + 6 damaged) | ₹2.50 | ₹485.00 |
| Cartons | 9 | ₹15 | ₹135.00 |
| **Materials** | | | **₹4,055.00** |
| Labour (run) | | | ₹1,200.00 |
| Gas / power (run) | | | ₹600.00 |
| **Total** | | | **₹5,855.00** |
| ÷ 188 good packets | | | **₹31.14 per packet** |

Damaged pouches and the 12 "lost" packets are not written off separately: their cost is
carried by the good packets, which is what makes the true cost per *sellable* packet visible.

### Where my numbers show more than the expected table

- **Cartons are flagged (−10 %)**: BOM says 10 cartons per batch, 9 were used. This is not a
  real saving — it follows from the low yield (188 packets fill 9 cartons + 8 loose). The flag
  is kept honest rather than hidden; in the interview I would suggest switching cartons to the
  same `PER_OUTPUT` basis as pouches so they are measured against actual output.
- **Pouches −3 % is not flagged**: 194 vs 200 is exactly at the 3 % tolerance, and the rule is
  "flag *beyond* tolerance".

## Assumptions

1. **Opening finished goods (50 packets) valued at ₹30/packet** — the problem gives no cost. It affects only FG stock value, not the run's cost per packet.
2. **GST at 5 % on Murukku, HSN 2106** as the problem says. Purchase rates are taken as *before* GST (input tax credit), so inventory is valued without GST. Flour is set at 0 % GST, oil/spice 5 %, packaging 12–18 % — only used in the purchase register.
3. Factory is in Tamil Nadu (state code 33). Place of supply = customer's state. Same state → CGST + SGST; other state → IGST.
4. **Invoice numbering** restarts per financial year (April–March): `INV/2026-27/0001`. Same for orders (`SO/`), runs (`RUN/`), purchases (`PUR/`), receipts (`RCPT/`), credit notes (`CN/`).
5. **Approval requires stock**: an order cannot be approved if *available* finished goods (on hand minus packets already promised to approved/invoiced but not-yet-dispatched orders) do not cover it. Admin can reduce quantity, hold the order ("awaiting production") or reject. Partial dispatch is not built.
6. Pouches are consumed per good packet plus damaged ones (`PER_OUTPUT` basis), so the supervisor only enters "6 damaged". Flour, oil, spice and cartons are entered as actually issued (`ISSUE` basis).
7. A run's labour / gas entered against that run is charged directly to it; month-level overheads (no run) are shared across that month's runs by output weight (packets × net grams), so a 500 g pack carries 2.5× the overhead of a 200 g pack.
8. Salesmen see their own customers only; prices come from the price list (customer-specific price table exists, optional). Salesmen cannot change price.
9. Shelf life of Murukku = 90 days (for expiry dates). Opening stock batch expiry assumed 2027-01-15.
10. All data is invented dummy data (names, GSTINs, phone numbers).

## Known gaps / what I'd do next

- Overheads entered *after* some of the run's packets are sold are absorbed into the remaining finished-goods stock value (the cost-per-packet report is unaffected). A proper fix posts the sold share to cost of goods sold.
- No partial dispatch or sales returns other than full cancellation by credit note.
- No WIP stage (runs are same-day: issue → output).
- Offline mode covers order capture only (not browsing order status offline). Order dates are the phone's date.
- Tally XML and e-invoice JSON are generated, not pushed (no live Tally / IRP connection).
- SQLite with one gunicorn worker is fine for ~15 users; for more, switch to PostgreSQL.
- Passwords are hashed (werkzeug); no password-change screen, no HTTPS setup (expected behind a reverse proxy).

## Demo script (section 5, in order)

1. `python seed.py --reset`, start the app. Login `production`: **Purchases** → 60 kg flour @ 45.
2. **Production** → Murukku 200 g, 1 batch → flour 40 kg, oil 10.5 L, spice 1.2 kg, cartons 9, damaged pouches 6, good packets 188 → Post. Show −6 % yield and +5 % oil flagged, and the stock moves the run posted.
3. **Stock** → flour 120 kg, oil 19.5 L, pouches 306, Murukku 238.
4. On a phone (or browser mobile view) login `salesman_a` → Retailer A → 150 → Submit.
5. Login `admin` → **Orders** → open it → stock check "Covered" → *Approve & raise GST invoice* → PDF / WhatsApp share → *Record dispatch*. Stock now 88.
6. Login `salesman_b` → Distributor B → 120. As admin, open it: **SHORT by 32 pkt**, approval disabled, IGST shown, "make 1 batch". Hold it.
7. Admin → **Payments** → Retailer A, INV/2026-27/0001, ₹4,000 → outstanding ₹3,875.
8. Login `production` → the run → add Labour ₹1,200 and Gas/power ₹600 → cost ₹31.14/packet.
9. Login `accountant` → **Reports** → each report → CSV/Excel/PDF. Login `owner` → dashboard.

## Screenshots

| Sign in | Salesman on a phone (repeat last order) |
| --- | --- |
| ![](docs/screenshots/login.png) | ![](docs/screenshots/salesman-mobile.png) |
| **Production run: variance & cost** | **Order with shortage (Distributor B)** |
| ![](docs/screenshots/production-run.png) | ![](docs/screenshots/order-shortage.png) |
| **Ctrl + K search** | **Tamil floor screen** |
| ![](docs/screenshots/search.png) | ![](docs/screenshots/tamil-production.png) |

**Interactive owner dashboard (benchmark data)**

![](docs/screenshots/owner-dashboard.png)

![Dashboard with 7 weeks of demo data](docs/screenshots/owner-dashboard-demo-data.png)

| Today (admin home) | Customers |
| --- | --- |
| ![](docs/screenshots/today.png) | ![](docs/screenshots/customers.png) |

| Dark mode | Notifications |
| --- | --- |
| ![](docs/screenshots/dashboard-dark.png) | ![](docs/screenshots/notifications.png) |

![Batch trace & recall](docs/screenshots/batch-trace.png)
