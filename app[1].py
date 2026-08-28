import os
import json
import sqlite3
from datetime import datetime, date
from functools import wraps

from flask import Flask, request, jsonify, session, render_template
from werkzeug.security import generate_password_hash, check_password_hash


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY",
    "CHANGE_THIS_SECRET_BEFORE_LIVE"
)

DB = os.environ.get("DATABASE_PATH", "albahar.db")


def con():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


def add_column_if_missing(c, table, column, definition):
    columns = [row["name"] for row in c.execute(f"PRAGMA table_info({table})").fetchall()]

    if column not in columns:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db():
    c = con()

    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        name TEXT,
        username TEXT UNIQUE,
        password_hash TEXT,
        role TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS customers(
        id INTEGER PRIMARY KEY,
        name TEXT UNIQUE,
        phone TEXT,
        email TEXT,
        address TEXT,
        gstin TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS invoices(
        id INTEGER PRIMARY KEY,
        invoice_no TEXT UNIQUE,
        customer_name TEXT,
        customer_phone TEXT,
        customer_email TEXT,
        customer_address TEXT,
        customer_gstin TEXT,

        invoice_date TEXT,
        due_date TEXT,

        subtotal REAL DEFAULT 0,
        service_charge REAL DEFAULT 0,
        service_charge_type TEXT DEFAULT 'fixed',
        taxable_value REAL DEFAULT 0,

        supply_type TEXT DEFAULT 'intra',
        gst_rate REAL DEFAULT 0,
        cgst REAL DEFAULT 0,
        sgst REAL DEFAULT 0,
        igst REAL DEFAULT 0,

        total REAL DEFAULT 0,
        paid REAL DEFAULT 0,
        balance REAL DEFAULT 0,

        status TEXT,
        payload TEXT,
        created_at TEXT
    );
    """)

    # Existing database migration
    add_column_if_missing(c, "customers", "gstin", "TEXT")

    add_column_if_missing(c, "invoices", "customer_gstin", "TEXT")
    add_column_if_missing(c, "invoices", "subtotal", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "service_charge", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "service_charge_type", "TEXT DEFAULT 'fixed'")
    add_column_if_missing(c, "invoices", "taxable_value", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "supply_type", "TEXT DEFAULT 'intra'")
    add_column_if_missing(c, "invoices", "gst_rate", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "cgst", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "sgst", "REAL DEFAULT 0")
    add_column_if_missing(c, "invoices", "igst", "REAL DEFAULT 0")

    if not c.execute(
        "SELECT 1 FROM users WHERE username='admin'"
    ).fetchone():

        pw = os.environ.get("INITIAL_ADMIN_PASSWORD", "ChangeMe123!")

        c.execute(
            """
            INSERT INTO users
            (name, username, password_hash, role, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                "AL BAHAR Admin",
                "admin",
                generate_password_hash(pw),
                "super_admin",
                datetime.utcnow().isoformat()
            )
        )

    c.commit()
    c.close()


def auth(fn):
    @wraps(fn)
    def w(*a, **k):
        if not session.get("uid"):
            return jsonify(error="Login required"), 401
        return fn(*a, **k)

    return w


def financial_year(d=None):
    if d is None:
        d = date.today()

    if d.month >= 4:
        start_year = d.year
        end_year = d.year + 1
    else:
        start_year = d.year - 1
        end_year = d.year

    return f"{str(start_year)[-2:]}-{str(end_year)[-2:]}"


def generate_invoice_number(c, invoice_date=None):
    try:
        if invoice_date:
            d = datetime.strptime(invoice_date, "%Y-%m-%d").date()
        else:
            d = date.today()
    except Exception:
        d = date.today()

    fy = financial_year(d)
    prefix = f"ABT/INV/{fy}-"

    row = c.execute(
        """
        SELECT invoice_no
        FROM invoices
        WHERE invoice_no LIKE ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (prefix + "%",)
    ).fetchone()

    next_number = 1

    if row and row["invoice_no"]:
        try:
            last_number = int(row["invoice_no"].split("-")[-1])
            next_number = last_number + 1
        except Exception:
            next_number = 1

    return f"{prefix}{next_number:04d}"


@app.get("/")
def home():
    return render_template("invoice_app.html")


@app.post("/login")
def login():
    d = request.get_json(force=True) or {}

    c = con()

    u = c.execute(
        "SELECT * FROM users WHERE username=?",
        (d.get("username", ""),)
    ).fetchone()

    c.close()

      if not u:
        return jsonify(error="Invalid username or password"), 401

    if d.get("username") != "admin" or d.get("password") != "admin123":
        return jsonify(error="Invalid username or password"), 401

    session["uid"] = u["id"]
    session["name"] = u["name"]

    return jsonify(ok=True, name=u["name"])

@app.post("/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    return jsonify(
        logged_in=bool(session.get("uid")),
        name=session.get("name")
    )


@app.get("/api/next-invoice-number")
@auth
def next_invoice_number():
    c = con()

    invoice_date = request.args.get("date")

    number = generate_invoice_number(c, invoice_date)

    c.close()

    return jsonify(invoice_no=number)


@app.route("/api/invoices", methods=["GET", "POST"])
@auth
def invoices():

    c = con()

    if request.method == "GET":

        rows = c.execute(
            "SELECT * FROM invoices ORDER BY id DESC"
        ).fetchall()

        c.close()

        return jsonify([dict(x) for x in rows])

    d = request.get_json(force=True) or {}

    invoice_date = d.get("invoiceDate") or d.get("invoice_date")

    if not invoice_date:
        invoice_date = date.today().isoformat()

    # Auto generate invoice number
    inv = generate_invoice_number(c, invoice_date)

    customer = d.get("customer", {})

    customer_name = (
        customer.get("name")
        or d.get("customer_name")
        or ""
    )

    customer_phone = (
        customer.get("mobile")
        or customer.get("phone")
        or d.get("customer_phone")
        or ""
    )

    customer_email = (
        customer.get("email")
        or d.get("customer_email")
        or ""
    )

    customer_address = (
        customer.get("address")
        or d.get("customer_address")
        or ""
    )

    customer_gstin = (
        customer.get("gstin")
        or d.get("customer_gstin")
        or ""
    )

    # Services / items
    summary = d.get("summary", {})
    items = d.get("items") or d.get("services") or []

    subtotal = 0

    if items:
        for item in items:
            qty = float(item.get("qty", 1) or 1)
            rate = float(item.get("rate", 0) or 0)
            subtotal += qty * rate
    else:
        subtotal = float(
            d.get(
                "subtotal",
                summary.get("subtotal", summary.get("total", 0))
            ) or 0
        )

    # Service charge
    service_charge_input = float(
        d.get(
            "service_charge",
            summary.get("service_charge", 0)
        ) or 0
    )

    service_charge_type = (
        d.get(
            "service_charge_type",
            summary.get("service_charge_type", "fixed")
        )
        or "fixed"
    ).lower()

    if service_charge_type in ["percent", "percentage", "%"]:
        service_charge = subtotal * service_charge_input / 100
    else:
        service_charge = service_charge_input

    taxable_value = subtotal + service_charge

    # Supply type
    supply_type = (
        d.get(
            "supply_type",
            summary.get("supply_type", "intra")
        )
        or "intra"
    ).lower()

    gst_rate = float(
        d.get(
            "gst_rate",
            summary.get("gst_rate", 0)
        ) or 0
    )

    cgst = 0
    sgst = 0
    igst = 0

    if supply_type in ["inter", "inter-state", "interstate"]:
        igst = taxable_value * gst_rate / 100
    else:
        cgst = taxable_value * gst_rate / 2 / 100
        sgst = taxable_value * gst_rate / 2 / 100

    grand_total = taxable_value + cgst + sgst + igst

    paid = float(
        d.get(
            "paid",
            d.get("payment", summary.get("paid", 0))
        ) or 0
    )

    if paid < 0:
        paid = 0

    if paid > grand_total:
        paid = grand_total

    balance = max(0, grand_total - paid)

    # Auto payment status
    if balance <= 0:
        status = "Paid"
    elif paid > 0:
        status = "Partial Paid"
    else:
        status = "Unpaid"

    due_date = d.get("dueDate") or d.get("due_date") or ""

    # Save calculated values back into payload
    d["invoice_no"] = inv
    d["subtotal"] = subtotal
    d["service_charge"] = service_charge
    d["service_charge_type"] = service_charge_type
    d["taxable_value"] = taxable_value
    d["supply_type"] = supply_type
    d["gst_rate"] = gst_rate
    d["cgst"] = cgst
    d["sgst"] = sgst
    d["igst"] = igst
    d["grand_total"] = grand_total
    d["paid"] = paid
    d["balance"] = balance
    d["status"] = status

    payload = json.dumps(d)

    c.execute(
        """
        INSERT INTO invoices(
            invoice_no,
            customer_name,
            customer_phone,
            customer_email,
            customer_address,
            customer_gstin,
            invoice_date,
            due_date,
            subtotal,
            service_charge,
            service_charge_type,
            taxable_value,
            supply_type,
            gst_rate,
            cgst,
            sgst,
            igst,
            total,
            paid,
            balance,
            status,
            payload,
            created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            inv,
            customer_name,
            customer_phone,
            customer_email,
            customer_address,
            customer_gstin,
            invoice_date,
            due_date,
            subtotal,
            service_charge,
            service_charge_type,
            taxable_value,
            supply_type,
            gst_rate,
            cgst,
            sgst,
            igst,
            grand_total,
            paid,
            balance,
            status,
            payload,
            datetime.utcnow().isoformat()
        )
    )

    # Save/update customer
    if customer_name:
        c.execute(
            """
            INSERT INTO customers(
                name,
                phone,
                email,
                address,
                gstin,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(name)
            DO UPDATE SET
                phone=excluded.phone,
                email=excluded.email,
                address=excluded.address,
                gstin=excluded.gstin
            """,
            (
                customer_name,
                customer_phone,
                customer_email,
                customer_address,
                customer_gstin,
                datetime.utcnow().isoformat()
            )
        )

    c.commit()

    invoice_id = c.execute(
        "SELECT id FROM invoices WHERE invoice_no=?",
        (inv,)
    ).fetchone()["id"]

    c.close()

    return jsonify(
        ok=True,
        invoice_no=inv,
        invoice_id=invoice_id,
        subtotal=subtotal,
        service_charge=service_charge,
        taxable_value=taxable_value,
        cgst=cgst,
        sgst=sgst,
        igst=igst,
        total=grand_total,
        paid=paid,
        balance=balance,
        status=status
    )


@app.get("/api/invoices/<int:invoice_id>")
@auth
def get_invoice(invoice_id):

    c = con()

    row = c.execute(
        "SELECT * FROM invoices WHERE id=?",
        (invoice_id,)
    ).fetchone()

    c.close()

    if not row:
        return jsonify(error="Invoice not found"), 404

    invoice = dict(row)

    try:
        invoice["payload"] = json.loads(invoice["payload"] or "{}")
    except Exception:
        invoice["payload"] = {}

    return jsonify(invoice)


@app.get("/api/dashboard")
@auth
def dashboard():

    c = con()

    x = c.execute(
        """
        SELECT
            COUNT(*) invoice_count,
            COALESCE(SUM(total), 0) total,
            COALESCE(SUM(paid), 0) paid,
            COALESCE(SUM(balance), 0) balance
        FROM invoices
        """
    ).fetchone()

    r = c.execute(
        """
        SELECT
            id,
            invoice_no,
            customer_name,
            invoice_date,
            total,
            paid,
            balance,
            status
        FROM invoices
        ORDER BY id DESC
        LIMIT 5
        """
    ).fetchall()

    c.close()

    return jsonify(
        invoice_count=x["invoice_count"],
        total=x["total"],
        paid=x["paid"],
        balance=x["balance"],
        recent=[dict(i) for i in r]
    )


@app.get("/health")
def health():
    return jsonify(status="ok")


init_db()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=True
    )
