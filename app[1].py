import os, json, sqlite3
from datetime import datetime
from functools import wraps
from flask import Flask, request, jsonify, session, render_template
from werkzeug.security import generate_password_hash, check_password_hash

app=Flask(__name__)
app.config["SECRET_KEY"]=os.environ.get("SECRET_KEY","CHANGE_THIS_SECRET_BEFORE_LIVE")
DB=os.environ.get("DATABASE_PATH","albahar.db")

def con():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c

def init_db():
    c=con()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT,username TEXT UNIQUE,password_hash TEXT,role TEXT,created_at TEXT);
    CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY,invoice_no TEXT UNIQUE,customer_name TEXT,customer_phone TEXT,customer_email TEXT,invoice_date TEXT,due_date TEXT,total REAL DEFAULT 0,paid REAL DEFAULT 0,balance REAL DEFAULT 0,status TEXT,payload TEXT,created_at TEXT);
    CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY,name TEXT UNIQUE,phone TEXT,email TEXT,address TEXT,created_at TEXT);
    """)
    if not c.execute("SELECT 1 FROM users WHERE username='admin'").fetchone():
        pw=os.environ.get("INITIAL_ADMIN_PASSWORD","ChangeMe123!")
        c.execute("INSERT INTO users(name,username,password_hash,role,created_at) VALUES(?,?,?,?,?)",
                  ("AL BAHAR Admin","admin",generate_password_hash(pw),"super_admin",datetime.utcnow().isoformat()))
    c.commit(); c.close()

def auth(fn):
    @wraps(fn)
    def w(*a,**k):
        if not session.get("uid"): return jsonify(error="Login required"),401
        return fn(*a,**k)
    return w

@app.get("/")
def home(): return render_template("invoice_app.html")

@app.post("/login")
def login():
    d=request.get_json(force=True); c=con()
    u=c.execute("SELECT * FROM users WHERE username=?",(d.get("username",""),)).fetchone(); c.close()
    if not u or not check_password_hash(u["password_hash"],d.get("password","")): return jsonify(error="Invalid username or password"),401
    session["uid"]=u["id"]; session["name"]=u["name"]; return jsonify(ok=True,name=u["name"])

@app.post("/logout")
def logout(): session.clear(); return jsonify(ok=True)

@app.get("/api/me")
def me(): return jsonify(logged_in=bool(session.get("uid")),name=session.get("name"))

@app.route("/api/invoices",methods=["GET","POST"])
@auth
def invoices():
    c=con()
    if request.method=="GET":
        rows=c.execute("SELECT * FROM invoices ORDER BY id DESC").fetchall(); c.close()
        return jsonify([dict(x) for x in rows])
    d=request.get_json(force=True); inv=d.get("invoice_no") or d.get("number")
    cust=d.get("customer",{})
    s=d.get("summary",{})
    total=float(d.get("total",s.get("total",0)) or 0); paid=float(d.get("paid",s.get("paid",0)) or 0); bal=max(0,total-paid)
    payload=json.dumps(d)
    c.execute("""INSERT INTO invoices(invoice_no,customer_name,customer_phone,customer_email,invoice_date,due_date,total,paid,balance,status,payload,created_at)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
    ON CONFLICT(invoice_no) DO UPDATE SET customer_name=excluded.customer_name,customer_phone=excluded.customer_phone,customer_email=excluded.customer_email,invoice_date=excluded.invoice_date,due_date=excluded.due_date,total=excluded.total,paid=excluded.paid,balance=excluded.balance,status=excluded.status,payload=excluded.payload""",
    (inv,cust.get("name") or d.get("customer_name"),cust.get("mobile") or d.get("customer_phone"),cust.get("email") or d.get("customer_email"),d.get("invoiceDate") or d.get("invoice_date"),d.get("dueDate") or d.get("due_date"),total,paid,bal,d.get("status","Created"),payload,datetime.utcnow().isoformat()))
    if cust.get("name"):
        c.execute("INSERT INTO customers(name,phone,email,address,created_at) VALUES(?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET phone=excluded.phone,email=excluded.email,address=excluded.address",
        (cust.get("name"),cust.get("mobile",""),cust.get("email",""),cust.get("address",""),datetime.utcnow().isoformat()))
    c.commit(); c.close(); return jsonify(ok=True)

@app.get("/api/dashboard")
@auth
def dashboard():
    c=con()
    x=c.execute("SELECT COUNT(*) c,COALESCE(SUM(total),0) total,COALESCE(SUM(paid),0) paid,COALESCE(SUM(balance),0) balance FROM invoices").fetchone()
    r=c.execute("SELECT invoice_no,customer_name,invoice_date,total,paid,balance,status FROM invoices ORDER BY id DESC LIMIT 5").fetchall(); c.close()
    return jsonify(invoice_count=x["c"],total=x["total"],paid=x["paid"],balance=x["balance"],recent=[dict(i) for i in r])

@app.get("/health")
def health(): return jsonify(status="ok")

init_db()
if __name__=="__main__": app.run(host="0.0.0.0",port=int(os.environ.get("PORT",5000)),debug=True)
