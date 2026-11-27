import pytest

from ota.money import mul_div, gst_split, parse_rupees, fmt_money, change_bp
from ota.units import to_base, fmt_qty, UnitError
from ota.services import fy_of

OIL = {"name": "Oil", "base_unit": "ml", "stock_unit": "L", "carton_qty": None}
FG = {"name": "Murukku", "base_unit": "pkt", "stock_unit": "pkt", "carton_qty": 20}
FLOUR = {"name": "Flour", "base_unit": "g", "stock_unit": "kg", "carton_qty": None}


def test_unit_conversion():
    assert to_base("10.5", "L", OIL) == 10_500
    assert to_base("500", "ml", OIL) == 500
    assert to_base("1.2", "kg", FLOUR) == 1_200
    assert to_base("3", "carton", FG) == 60
    assert fmt_qty(19_500, OIL) == "19.5 L"
    assert fmt_qty(238, FG) == "238 pkt (11 ctn + 18)"


def test_unit_mismatch_and_precision():
    with pytest.raises(UnitError):
        to_base("1", "kg", OIL)
    with pytest.raises(UnitError):
        to_base("0.0005", "kg", FLOUR)


def test_money():
    assert parse_rupees("7,875.50") == 787_550
    assert fmt_money(12_345_678) == "₹1,23,456.78"
    assert mul_div(40_000, 690_000, 160_000) == 172_500


def test_gst_intra_vs_inter():
    assert gst_split(750_000, 500, True) == (18_750, 18_750, 0)
    assert gst_split(600_000, 500, False) == (0, 0, 30_000)
    # odd paise: each half rounds on its own, as printed on the invoice
    assert gst_split(101, 500, True) == (3, 3, 0)


def test_variance_bp():
    assert change_bp(188, 200) == -600
    assert change_bp(10_500, 10_000) == 500


def test_financial_year():
    assert fy_of("2026-11-27") == "2026-27"
    assert fy_of("2027-03-31") == "2026-27"
    assert fy_of("2027-04-01") == "2027-28"
