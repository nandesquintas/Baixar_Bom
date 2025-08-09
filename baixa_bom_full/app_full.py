import os
from datetime import date
import sqlite3
import tempfile
import subprocess
import shutil
from flask import Flask, render_template, request, redirect, url_for, session, send_file, flash, g, jsonify
from authlib.integrations.flask_client import OAuth
import requests
from threading import Thread

# Config via env vars
DATABASE = os.path.join(os.path.dirname(__file__), "baixa_bom.db")
DOWNLOAD_ROOT = os.path.join(os.path.dirname(__file__), "downloads")
os.makedirs(DOWNLOAD_ROOT, exist_ok=True)

PAYPAL_CLIENT_ID = os.environ.get("PAYPAL_CLIENT_ID", "")
PAYPAL_CLIENT_SECRET = os.environ.get("PAYPAL_CLIENT_SECRET", "")
PAYPAL_SANDBOX = os.environ.get("PAYPAL_SANDBOX", "1") == "1"

PAYPAL_API_BASE = "https://api-m.sandbox.paypal.com" if PAYPAL_SANDBOX else "https://api-m.paypal.com"

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "change-this-secret")

oauth = OAuth(app)
google = oauth.register(
    name="google",
    client_id=os.environ.get("GOOGLE_CLIENT_ID", ""),
    client_secret=os.environ.get("GOOGLE_CLIENT_SECRET", ""),
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)

def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()

def init_db():
    db = get_db()
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE,
        name TEXT,
        downloads_today INTEGER DEFAULT 0,
        last_download_date TEXT,
        is_premium INTEGER DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT,
        order_id TEXT,
        status TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    """)
    db.commit()

@app.before_first_request
def setup():
    init_db()

def get_user_by_email(email):
    db = get_db()
    cur = db.execute("SELECT * FROM users WHERE email = ?", (email,))
    return cur.fetchone()

def create_or_update_user(profile):
    db = get_db()
    email = profile.get("email")
    name = profile.get("name") or profile.get("email")
    user = get_user_by_email(email)
    today = date.today().isoformat()
    if user is None:
        db.execute("INSERT INTO users (email, name, downloads_today, last_download_date) VALUES (?, ?, 0, ?)", (email, name, today))
    else:
        if user["last_download_date"] != today:
            db.execute("UPDATE users SET downloads_today = 0, last_download_date = ? WHERE email = ?", (today, email))
    db.commit()
    return get_user_by_email(email)

@app.route("/login")
def login():
    redirect_uri = url_for("auth_callback", _external=True)
    return google.authorize_redirect(redirect_uri)

@app.route("/auth/callback")
def auth_callback():
    token = google.authorize_access_token()
    userinfo = google.parse_id_token(token)
    if not userinfo:
        flash("Erro ao identificar utilizador com Google.", "error")
        return redirect(url_for("index"))
    create_or_update_user(userinfo)
    session["user"] = {"email": userinfo["email"], "name": userinfo.get("name")}
    return redirect(url_for("index"))

@app.route("/logout")
def logout():
    session.pop("user", None)
    return redirect(url_for("index"))

def check_limit(email):
    db = get_db()
    user = get_user_by_email(email)
    if not user:
        return False, "Utilizador não encontrado."
    if user["is_premium"]:
        return True, None
    today = date.today().isoformat()
    if user["last_download_date"] != today:
        db.execute("UPDATE users SET downloads_today = 0, last_download_date = ? WHERE email = ?", (today, email))
        db.commit()
        user = get_user_by_email(email)
    if user["downloads_today"] >= 30:
        return False, "Limite diário (30) atingido. Faça upgrade para Premium."
    return True, None

def increment_download(email):
    db = get_db()
    db.execute("UPDATE users SET downloads_today = downloads_today + 1 WHERE email = ?", (email,))
    db.commit()

def run_yt_dlp(url, fmt, out_dir, result_holder):
    out_template = os.path.join(out_dir, "%(title)s.%(ext)s")
    if fmt == "mp3":
        cmd = ["yt-dlp", "-x", "--audio-format", "mp3", "-o", out_template, url]
    else:
        cmd = ["yt-dlp", "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]", "-o", out_template, url]
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        files = [f for f in os.listdir(out_dir) if not f.startswith(".")]
        if not files:
            result_holder["error"] = "yt-dlp não produziu ficheiro."
            return
        result_holder["file"] = os.path.join(out_dir, files[0])
    except subprocess.CalledProcessError as e:
        result_holder["error"] = e.stderr.decode("utf-8", errors="ignore")[:500]

@app.route("/", methods=["GET", "POST"])
def index():
    user = session.get("user")
    return render_template("index_full.html", user=user, paypal_sandbox=PAYPAL_SANDBOX)

@app.route("/download", methods=["POST"])
def download():
    user = session.get("user")
    if not user:
        flash("Faça login com Google para usar o serviço.", "error")
        return redirect(url_for("index"))
    url = request.form.get("url")
    fmt = request.form.get("format", "mp3")
    if not url:
        flash("Insira um link válido.", "error")
        return redirect(url_for("index"))
    ok, msg = check_limit(user["email"])
    if not ok:
        flash(msg, "error")
        return redirect(url_for("index"))
    temp_dir = tempfile.mkdtemp(dir=DOWNLOAD_ROOT)
    result = {}
    thread = Thread(target=run_yt_dlp, args=(url, fmt, temp_dir, result))
    thread.start()
    thread.join(timeout=120)
    if "error" in result:
        shutil.rmtree(temp_dir, ignore_errors=True)
        flash("Erro ao processar o download: " + result["error"], "error")
        return redirect(url_for("index"))
    if "file" not in result:
        # if still running, try to join fully (blocking) then check
        thread.join()
        if "file" not in result:
            shutil.rmtree(temp_dir, ignore_errors=True)
            flash("Tempo excedido. Tente novamente.", "error")
            return redirect(url_for("index"))
    filepath = result["file"]
    # send file as attachment then clean up
    try:
        increment_download(user["email"])
        return_data = send_file(filepath, as_attachment=True)
        # after sending, schedule cleanup of temp_dir
        Thread(target=shutil.rmtree, args=(temp_dir,), kwargs={"ignore_errors": True}).start()
        return return_data
    except Exception as e:
        shutil.rmtree(temp_dir, ignore_errors=True)
        flash("Erro ao enviar ficheiro: " + str(e), "error")
        return redirect(url_for("index"))

# PayPal helpers (server-side minimal flow)
def paypal_get_token():
    auth = (PAYPAL_CLIENT_ID, PAYPAL_CLIENT_SECRET)
    headers = {"Accept": "application/json", "Accept-Language": "en_US"}
    data = {"grant_type": "client_credentials"}
    resp = requests.post(f"{PAYPAL_API_BASE}/v1/oauth2/token", auth=auth, data=data, headers=headers, timeout=15)
    resp.raise_for_status()
    return resp.json()["access_token"]

@app.route("/create-order", methods=["POST"])
def create_order():
    user = session.get("user")
    if not user:
        return jsonify({"error":"Faça login antes de comprar."}), 401
    amount = "5.00"  # fixed price USD
    token = paypal_get_token()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "intent": "CAPTURE",
        "purchase_units": [{"amount": {"currency_code": "USD", "value": amount}}],
        "application_context": {
            "return_url": url_for("paypal_return", _external=True),
            "cancel_url": url_for("paypal_cancel", _external=True)
        }
    }
    resp = requests.post(f"{PAYPAL_API_BASE}/v2/checkout/orders", headers=headers, json=payload, timeout=20)
    resp.raise_for_status()
    order = resp.json()
    # store order in DB with status CREATED
    db = get_db()
    db.execute("INSERT INTO purchases (email, order_id, status) VALUES (?, ?, ?)", (user["email"], order["id"], "CREATED"))
    db.commit()
    # find approval link
    approve = next((l["href"] for l in order.get("links", []) if l.get("rel") == "approve"), None)
    return jsonify({"approve_url": approve, "order_id": order["id"]})

@app.route("/paypal/return")
def paypal_return():
    token = request.args.get("token")  # token == order_id
    payer_id = request.args.get("PayerID")
    if not token:
        flash("Pagamento não confirmado.", "error")
        return redirect(url_for("index"))
    # capture order
    try:
        access = paypal_get_token()
        headers = {"Authorization": f"Bearer {access}", "Content-Type": "application/json"}
        resp = requests.post(f"{PAYPAL_API_BASE}/v2/checkout/orders/{token}/capture", headers=headers, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        # update DB: mark user as premium if capture completed
        db = get_db()
        db.execute("UPDATE purchases SET status = ? WHERE order_id = ?", ("CAPTURED", token))
        # set user premium (for 365 days - here we store flag only; expiry handling could be added)
        order_row = db.execute("SELECT email FROM purchases WHERE order_id = ?", (token,)).fetchone()
        if order_row:
            db.execute("UPDATE users SET is_premium = 1 WHERE email = ?", (order_row["email"],))
        db.commit()
        flash("Pagamento concluído. Conta Premium ativada.", "success")
    except Exception as e:
        flash("Erro ao capturar pagamento: " + str(e), "error")
    return redirect(url_for("index"))

@app.route("/paypal/cancel")
def paypal_cancel():
    flash("Pagamento cancelado.", "error")
    return redirect(url_for("index"))

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=8080)
