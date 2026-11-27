"""Money and percentage helpers. Everything is integer paise / basis points.

No floats anywhere: multiplication/division goes through Decimal and is rounded
half-up to the nearest paisa exactly once.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

ONE = Decimal("1")


def round_half_up(d: Decimal) -> int:
    return int(d.quantize(ONE, rounding=ROUND_HALF_UP))


def mul_div(a, b, c) -> int:
    """round(a * b / c) with half-up rounding, exact for ints."""
    if c == 0:
        return 0
    return round_half_up(Decimal(a) * Decimal(b) / Decimal(c))


def parse_rupees(text) -> int:
    """'1,234.50' -> 123450 paise."""
    try:
        d = Decimal(str(text).replace(",", "").replace("₹", "").strip())
    except InvalidOperation:
        raise ValueError(f"Not a valid amount: {text!r}")
    return round_half_up(d * 100)


def paise_to_rupees(p: int) -> Decimal:
    return (Decimal(p) / 100).quantize(Decimal("0.01"))


def _indian_group(n: int) -> str:
    s = str(n)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def fmt_money(p, symbol="₹") -> str:
    if p is None:
        return ""
    sign = "-" if p < 0 else ""
    r, ps = divmod(abs(int(p)), 100)
    return f"{sign}{symbol}{_indian_group(r)}.{ps:02d}"


def gst_split(taxable_paise: int, rate_bp: int, intra_state: bool):
    """Return (cgst, sgst, igst) in paise.

    Intra-state: CGST and SGST are each half the rate, computed separately
    (that is how they print on the invoice). Inter-state: full IGST.
    """
    if intra_state:
        half = mul_div(taxable_paise, rate_bp, 20000)
        return half, half, 0
    return 0, 0, mul_div(taxable_paise, rate_bp, 10000)


def change_bp(actual: int, planned: int) -> int:
    """Variance of actual vs planned in basis points (+500 = +5.00%)."""
    if planned == 0:
        return 0 if actual == 0 else 10000
    return mul_div(actual - planned, 10000, planned)


def fmt_bp(bp: int, signed=True) -> str:
    d = (Decimal(bp) / 100).quantize(Decimal("0.01"))
    s = f"{d:+}" if signed else f"{d}"
    return s + "%"
