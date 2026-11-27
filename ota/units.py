"""Units of measure.

Every item stores quantities as integers in a base unit:
    mass   -> g      (kg = 1000 g)
    volume -> ml     (L  = 1000 ml)
    count  -> pcs
    goods  -> pkt    (carton = item.carton_qty pkt, e.g. 20)

Input in any compatible unit is converted to base; a quantity that is not a
whole number of base units (e.g. 0.0005 kg) is rejected instead of rounded.
"""
from decimal import Decimal, InvalidOperation

# unit -> (base unit, factor)
FIXED = {
    "g": ("g", 1),
    "kg": ("g", 1000),
    "ml": ("ml", 1),
    "L": ("ml", 1000),
    "pcs": ("pcs", 1),
    "pkt": ("pkt", 1),
}


class UnitError(ValueError):
    pass


def factor(unit: str, item=None) -> tuple[str, int]:
    if unit == "carton":
        if not item or not item["carton_qty"]:
            raise UnitError("This item has no carton size defined")
        return "pkt", int(item["carton_qty"])
    if unit not in FIXED:
        raise UnitError(f"Unknown unit {unit!r}")
    return FIXED[unit]


def units_for(item) -> list[str]:
    base = item["base_unit"]
    opts = [u for u, (b, _) in FIXED.items() if b == base]
    if base == "pkt" and item["carton_qty"]:
        opts.append("carton")
    # put the stock unit first
    opts.sort(key=lambda u: u != item["stock_unit"])
    return opts


def to_base(qty, unit: str, item) -> int:
    try:
        d = Decimal(str(qty).strip())
    except InvalidOperation:
        raise UnitError(f"Not a number: {qty!r}")
    base, f = factor(unit, item)
    if base != item["base_unit"]:
        raise UnitError(f"{item['name']} is measured in {item['stock_unit']}, not {unit}")
    v = d * f
    if v != v.to_integral_value():
        raise UnitError(f"{qty} {unit} is finer than 1 {base}")
    return int(v)


def from_base(qty_base: int, unit: str, item=None) -> Decimal:
    _, f = factor(unit, item)
    return (Decimal(qty_base) / f).normalize() if qty_base else Decimal(0)


def fmt_qty(qty_base: int, item) -> str:
    unit = item["stock_unit"]
    d = from_base(qty_base, unit, item)
    s = f"{d:f}"
    out = f"{s} {unit}"
    if item["base_unit"] == "pkt" and item["carton_qty"] and abs(qty_base) >= item["carton_qty"]:
        c, r = divmod(abs(qty_base), item["carton_qty"])
        out += f" ({c} ctn + {r})"
    return out
