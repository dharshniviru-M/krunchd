# Design note — krunchd (Order-to-Audit)

## 1. Data model

```mermaid
erDiagram
  ITEMS ||--o{ BOM_LINES : "used in"
  ITEMS ||--o{ BOMS : "product of"
  BOMS ||--|{ BOM_LINES : has
  ITEMS ||--o{ STOCK_MOVES : "ledger of"
  SUPPLIERS ||--o{ PURCHASES : ""
  PURCHASES ||--|{ PURCHASE_LINES : ""
  BOMS ||--o{ PRODUCTION_RUNS : "version used"
  PRODUCTION_RUNS ||--|{ PRODUCTION_LINES : "planned vs actual"
  PRODUCTION_RUNS ||--o{ OVERHEADS : "labour, gas"
  USERS ||--o{ ORDERS : "salesman"
  CUSTOMERS ||--o{ ORDERS : ""
  ORDERS ||--|{ ORDER_LINES : ""
  ORDERS ||--o| INVOICES : "becomes"
  INVOICES ||--|{ INVOICE_LINES : ""
  INVOICES ||--o{ PAYMENTS : ""
  INVOICES ||--o{ CREDIT_NOTES : "cancelled by"
  PURCHASES ||--o{ STOCK_MOVES : "source"
  PRODUCTION_RUNS ||--o{ STOCK_MOVES : "source"
  INVOICES ||--o{ STOCK_MOVES : "source (dispatch)"
```

Key rules (full commented DDL in `ota/schema.sql`):

- **`stock_moves` is the only place stock lives.** There is no "balance" column anywhere.
  Balance = `SUM(qty_base)`, value = `SUM(value_paise)` for the item. Every row carries
  `move_type`, `source_type` + `source_id` + `source_ref` (purchase, run, invoice, credit note,
  adjustment, opening), user and timestamp, plus `batch_no`/`expiry_date` for finished goods.
  Opening + receipts − issues ± adjustments = closing is therefore true by construction; the
  stock summary report computes each term from the ledger.
- **No floats.** Quantities are integers in a base unit (g, ml, pcs, pkt); money is integer
  paise; percentages are basis points. Any multiply/divide goes through `Decimal` and is
  rounded half-up once (`money.mul_div`). When an issue empties an item, it takes the whole
  remaining value so no rounding residue stays in stock.
- **Documents are immutable once posted.** Invoices → cancelled by credit note (reverses GST,
  receivable and stock). Production runs → reversed by mirror moves. Order edits before
  approval and price-list changes are written to `audit_log` with old/new values.
- Numbers per financial year via `sequences(prefix, fy)`: `INV/2026-27/0001`.

## 2. Units

`items.base_unit` ∈ {g, ml, pcs, pkt}; `items.stock_unit` (kg, L, pcs, pkt) is the display and
rate unit. Input in any compatible unit converts with a fixed factor (kg→1000 g, L→1000 ml)
or, for finished goods, `carton = items.carton_qty` packets. Converting kg into an ml item, or
a quantity finer than 1 g / 1 ml, is rejected rather than silently rounded. 10.5 L oil is
stored as 10 500 ml; 1.2 kg spice as 1 200 g.

## 3. How BOM consumption is computed

A BOM (versioned) states, per batch, the standard quantity of each material and the expected
packets (`batch_output_qty` = 200). Each BOM line has a **consumption basis**:

- `ISSUE` — the floor enters what was actually issued (flour, oil, spice, cartons).
- `PER_OUTPUT` — consumption follows output: `actual = std_per_batch × good_packets / batch_output + damaged`.
  For pouches: 200 × 188/200 + 6 = 194. The supervisor only types "6 damaged".

Posting a run for *b* batches (stored as `batch_milli`, so 1.5 batches is exact), in one DB transaction:

1. `planned = std × b`, `planned_output = batch_output × b`.
2. For every line, issue `actual` from stock at the current weighted-average cost
   (refuses if stock would go negative) → `PROD_ISSUE` move linked to the run.
3. `variance % = (actual − planned) / planned`; flagged when `|variance| > tolerance` (3 % default,
   stored on the run so later tolerance changes do not rewrite history).
4. Yield variance the same way on packets: 188 vs 200 = −6 % → flagged.
5. Finished goods `+actual_output` with a new batch number and expiry (date + shelf life),
   valued at the material cost of the run → `PROD_OUTPUT` move.

Benchmark: flour 160 → 120 kg, oil 30 → 19.5 L, pouches 500 → 306, FG 50 → 238.

## 4. Sales side and the meeting point

Order → stock check shows on hand, *reserved* (approved/invoiced but not dispatched orders)
and available. Approval is blocked when available < ordered (Distributor B: 88 available,
120 ordered → short 32, "make 1 batch"). Invoice computes GST per line: same state as factory
(33) → CGST = SGST = round(taxable × rate/2); else IGST. Dispatch removes FG stock batch by
batch, earliest expiry first, at weighted-average value → `SALE_DISPATCH` moves linked to the
invoice. Production adds to and dispatch takes from the same ledger: that is where the two
loops meet.

## 5. Costing and valuation method

**Valuation: perpetual weighted average.** Every issue is valued at
(value in stock ÷ quantity in stock) at that moment. Why: flour and oil from different purchases
are physically mixed in the same bin, so FIFO layers would be a fiction the floor cannot
follow; last-price would overstate or understate cost when prices move. Weighted average is
accepted under AS-2 and is easy for the auditor to re-compute (flour: (4 200 + 2 700) / 160 kg
= ₹43.125/kg).

**Overheads:**
- Entered against a run (benchmark: labour ₹1 200, gas/power ₹600) → charged 100 % to that run
  and absorbed into its finished-goods value (ledger move with qty 0).
- Entered for a month with no run → shared across that month's posted runs **by output weight**
  (good packets × net grams per packet). Weight is the fairest simple driver for frying/packing
  effort, and it makes a future 500 g pack carry 2.5× the overhead of a 200 g pack.

**Cost per packet** = (materials + run overheads + share of monthly overheads) ÷ good packets.
Losses (damaged pouches, 12 packets short of yield, extra oil) are not written off separately —
they raise the cost of the sellable packets, which is exactly the signal the owner needs.

Benchmark: (₹4 055 materials + ₹1 800 overheads) ÷ 188 = **₹31.14**; selling at ₹50 → margin ₹18.86 (37.7 %).
