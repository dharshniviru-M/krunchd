"""Section 5 'Results we will check' as executable assertions."""
import pytest

import benchmark
from ota import services as S


@pytest.fixture(scope="module")
def result():
    out, conn = benchmark.run(verbose=False)
    return out, conn


def test_raw_material_closing(result):
    out, _ = result
    assert out["bal"]["FLOUR"] == 120_000      # 120 kg in grams
    assert out["bal"]["OIL"] == 19_500         # 19.5 L in ml
    assert out["bal"]["SPICE"] == 3_800
    assert out["bal"]["POUCH200"] == 306       # 500 - (188 used + 6 damaged)
    assert out["bal"]["CARTON20"] == 21


def test_finished_goods(result):
    out, _ = result
    assert out["fg_after_run"] == 238
    assert out["fg_after_dispatch"] == 88


def test_yield_and_oil_variance_flagged(result):
    out, _ = result
    assert out["run"]["planned_output"] == 200
    assert out["run"]["yield_variance_bp"] == -600 and out["run"]["yield_flagged"] == 1
    oil = next(l for l in out["lines"] if l["code"] == "OIL")
    assert oil["variance_bp"] == 500 and oil["flagged"] == 1
    flour = next(l for l in out["lines"] if l["code"] == "FLOUR")
    assert flour["variance_bp"] == 0 and flour["flagged"] == 0


def test_invoice_tax(result):
    out, _ = result
    inv = out["invoice"]
    assert inv["number"] == "INV/2026-27/0001"
    assert (inv["taxable_paise"], inv["cgst_paise"], inv["sgst_paise"], inv["igst_paise"], inv["total_paise"]) == \
        (750_000, 18_750, 18_750, 0, 787_500)


def test_outstanding(result):
    out, _ = result
    assert out["retailer_a_outstanding"] == 387_500


def test_distributor_b_shortage_and_igst(result):
    out, _ = result
    assert out["dist_b_shortage"] == 32
    assert out["dist_b_batches_needed"] == 1
    assert "short by 32" in out["dist_b_blocked"]
    t = out["dist_b_tax"]
    assert t["intra"] is False and t["igst"] == 30_000 and t["cgst"] == 0


def test_cost_per_packet(result):
    out, _ = result
    c = out["costing"]
    # flour 40 kg at weighted average (100x42 + 60x45)/160 = 43.125 -> 1725.00
    assert c["material"] == 172_500 + 147_000 + 24_000 + 48_500 + 13_500
    assert c["total"] == 585_500
    assert c["per_packet"] == 3114  # 5855 / 188 = 31.1436...


def test_ledger_reconciles_with_documents(result):
    """opening + receipts - issues = closing, and every move has a source."""
    _, conn = result
    assert conn.execute("SELECT COUNT(*) FROM stock_moves WHERE source_type IS NULL").fetchone()[0] == 0
    flour = conn.execute("SELECT id FROM items WHERE code='FLOUR'").fetchone()[0]
    rows = conn.execute("SELECT move_type, SUM(qty_base) q FROM stock_moves WHERE item_id=? GROUP BY move_type",
                        (flour,)).fetchall()
    d = {r[0]: r[1] for r in rows}
    assert d["OPENING"] + d["PURCHASE"] + d["PROD_ISSUE"] == 120_000


def test_cannot_issue_more_than_stock(result):
    _, conn = result
    spice = conn.execute("SELECT id FROM items WHERE code='SPICE'").fetchone()[0]
    with pytest.raises(S.BusinessError):
        S.issue_value(conn, spice, 999_999)
