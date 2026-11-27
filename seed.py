"""Load the section-5 master data and opening stock.

    python seed.py            # creates ota.db if missing
    python seed.py --reset    # wipes and reloads
    python seed.py --reset --demo   # + 7 weeks of made-up history (for the dashboard)

Users (password = <username>123):
    salesman_a, salesman_b, admin, production, accountant, owner
"""
import os
import sys

from werkzeug.security import generate_password_hash

from ota.db import connect, init_schema, tx
from ota import services as S

OPENING_DATE = "2026-11-01"

ITEMS = [
    # code, name, kind, base, stock_unit, hsn, gst_bp, price, pack_g, carton, shelf, reorder
    ("FLOUR", "Flour (rice/urad blend)", "RAW", "g", "kg", "1102", 0, None, None, None, None, 50_000),
    ("OIL", "Cooking oil", "RAW", "ml", "L", "1512", 500, None, None, None, None, 15_000),
    ("SPICE", "Salt and spice mix", "RAW", "g", "kg", "0910", 500, None, None, None, None, 2_000),
    ("POUCH200", "200 g pouch", "PACK", "pcs", "pcs", "3923", 1800, None, None, None, None, 300),
    ("CARTON20", "Carton (holds 20 packets)", "PACK", "pcs", "pcs", "4819", 1200, None, None, None, None, 15),
    ("MUR200", "Murukku 200 g", "FG", "pkt", "pkt", "2106", 500, 5000, 200, 20, 90, 0),
]

# code, qty_base, rate_paise per stock unit
OPENING = [
    ("FLOUR", 100_000, 4200),   # 100 kg @ 42
    ("OIL", 30_000, 14000),     # 30 L @ 140
    ("SPICE", 5_000, 20000),    # 5 kg @ 200
    ("POUCH200", 500, 250),     # 500 @ 2.50
    ("CARTON20", 30, 1500),     # 30 @ 15
    ("MUR200", 50, 3000),       # 50 pkt - opening cost not given; ASSUMED Rs 30/pkt (see README)
]

BOM_MUR200 = [  # per batch of 200 packets
    ("FLOUR", 40_000, "ISSUE"),
    ("OIL", 10_000, "ISSUE"),
    ("SPICE", 1_200, "ISSUE"),
    ("POUCH200", 200, "PER_OUTPUT"),
    ("CARTON20", 10, "ISSUE"),
]

USERS = [
    ("salesman_a", "Salesman A", "salesman"),
    ("salesman_b", "Salesman B", "salesman"),
    ("admin", "Factory Admin", "admin"),
    ("production", "Production Supervisor", "production"),
    ("accountant", "Accountant / Auditor", "accountant"),
    ("owner", "Owner", "owner"),
]


def seed(conn):
    init_schema(conn)
    with tx(conn):
        for k, v in {
            "company_name": "Krunchd Snacks Pvt. Ltd.",
            "company_gstin": "33AAKCK2026R1Z8",
            "company_state_code": "33",
            "company_state": "Tamil Nadu",
            "company_address": "Plot 12, SIPCOT Industrial Park, Tiruchirappalli 620015",
            "company_phone": "+91 90000 12345", "company_email": "hello@krunchd.example",
            "bank_details": "Bank: Example Bank, A/c 0000 0000 0000, IFSC EXMP0000123",
            "invoice_footer": "Thank you for crunching with us!",
            "upi_id": "krunchd@examplebank",
            "variance_tolerance_bp": "300",
        }.items():
            conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)", (k, v))
        ids = {}
        for u, name, role in USERS:
            cur = conn.execute("INSERT INTO users(username,password_hash,full_name,role) VALUES (?,?,?,?)",
                               (u, generate_password_hash(u + "123"), name, role))
            ids[u] = cur.lastrowid
        for row in ITEMS:
            conn.execute(
                """INSERT INTO items(code,name,kind,base_unit,stock_unit,hsn,gst_rate_bp,sale_price_paise,pack_weight_g,
                       carton_qty,shelf_life_days,reorder_level) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", row)
        conn.executemany(
            "INSERT INTO customers(name,ctype,gstin,state_code,state_name,address,phone,salesman_id) VALUES (?,?,?,?,?,?,?,?)",
            [
                ("Retailer A", "RETAILER", "33AAAPR1111A1Z1", "33", "Tamil Nadu", "Main Bazaar, Srirangam", "9000000001", ids["salesman_a"]),
                ("Distributor B", "DISTRIBUTOR", "29AAAPD2222B1Z2", "29", "Karnataka", "KR Market, Bengaluru", "9000000002", ids["salesman_b"]),
                ("Retailer C (unregistered)", "RETAILER", None, "33", "Tamil Nadu", "Thillai Nagar, Trichy", "9000000003", ids["salesman_a"]),
            ])
        conn.execute("UPDATE users SET monthly_target_paise=? WHERE role='salesman'", (10_000_000,))   # Rs 1,00,000 / month
        conn.execute("UPDATE customers SET credit_limit_paise=? WHERE ctype='RETAILER'", (2_500_000,))  # Rs 25,000
        conn.execute("UPDATE customers SET credit_limit_paise=? WHERE ctype='DISTRIBUTOR'", (10_000_000,))  # Rs 1,00,000
        conn.execute("INSERT INTO suppliers(name,gstin,state_code,phone) VALUES (?,?,?,?)",
                     ("Sri Lakshmi Flour Mills", "33AAACL3333C1Z3", "33", "9000000010"))
        conn.execute("INSERT INTO suppliers(name,gstin,state_code,phone) VALUES (?,?,?,?)",
                     ("Kaveri Oils & Packaging", "33AAACK4444D1Z4", "33", "9000000011"))
    item = {r["code"]: r["id"] for r in conn.execute("SELECT id, code FROM items")}
    admin = ids["admin"]
    S.save_bom(conn, admin, item["MUR200"], 200,
               [{"item_id": item[c], "qty_base": q, "basis": b} for c, q, b in BOM_MUR200],
               notes="Section 5 benchmark BOM")
    for code, q, rate in OPENING:
        exp = "2027-01-15" if code == "MUR200" else None
        S.post_opening(conn, admin, OPENING_DATE, item[code], q, rate, expiry_date=exp)
    return ids, item


def main():
    path = os.environ.get("OTA_DB", "ota.db")
    if "--reset" in sys.argv and os.path.exists(path):
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(path + suffix):
                os.remove(path + suffix)
    elif os.path.exists(path):
        print(f"{path} already exists (use --reset to reload)")
        return
    conn = connect(path)
    if "--demo" in sys.argv:
        # a month of history + the section-5 benchmark on top, for a lively dashboard
        import benchmark
        from demo_history import add_history
        benchmark.run(conn, verbose=False, after_seed=lambda c, u, i: add_history(c, u, i, benchmark.DAY))
        print("Loaded 7 weeks of demo history + benchmark day (balances differ from section 5).")
    else:
        seed(conn)
    print(f"Seeded {path}. Logins: " + ", ".join(f"{u}/{u}123" for u, _, _ in USERS))


if __name__ == "__main__":
    main()
