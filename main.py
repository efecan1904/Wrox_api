import os, re, sqlite3, requests
from flask import Flask, jsonify, request

app = Flask(__name__)
DATA_DIR = "."
DB_PATH = "wrox_api.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS plaka (plaka TEXT PRIMARY KEY, isim TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS tc (tc TEXT PRIMARY KEY, adsoyad TEXT, adres TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS gsm_tc (gsm TEXT PRIMARY KEY, tc TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_gsm_tc ON gsm_tc(tc)")
    c.execute("CREATE TABLE IF NOT EXISTS telekom (id INTEGER PRIMARY KEY, adsoyad TEXT, telefon TEXT, adres TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_telekom_ad ON telekom(adsoyad)")
    conn.commit()

    # 1. PLAKA
    p_path = os.path.join(DATA_DIR, "plaka.txt")
    if os.path.exists(p_path) and c.execute("SELECT count(*) FROM plaka").fetchone()[0] == 0:
        pat = re.compile(r"VALUES\s*\(\s*\d+\s*,\s*'([^']*)'\s*,\s*'([^']*)'")
        rows = []
        with open(p_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = pat.search(line)
                if m: rows.append((m.group(1).strip().upper(), m.group(2).strip()))
        c.executemany("INSERT OR IGNORE INTO plaka VALUES (?,?)", rows)
        conn.commit()
        print(f"[API] Plaka: {len(rows)}")

    # 2. TC BİLGİ
    t_path = os.path.join(DATA_DIR, "tc_bilgi.txt")
    if os.path.exists(t_path) and c.execute("SELECT count(*) FROM tc").fetchone()[0] == 0:
        tc_rows, gsm_rows = [], []
        with open(t_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or not line[0].isdigit(): continue
                tc = line[:11]
                if not tc.isdigit(): continue
                rest = line[11:].strip()
                nums = re.findall(r"\b5\d{9}\b", rest)
                first_idx = rest.find(nums[0]) if nums else len(rest)
                adsoyad = rest[:first_idx].strip()
                adres = rest[first_idx:].strip()
                for n in nums: adres = adres.replace(n, "", 1).strip()
                adres = re.sub(r"\s+", " ", adres)
                tc_rows.append((tc, adsoyad, adres))
                for n in nums: gsm_rows.append((n, tc))
        c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
        c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
        conn.commit()
        print(f"[API] TC: {len(tc_rows)}")

    # 3. GSM-TC
    g_path = os.path.join(DATA_DIR, "gsm_tc.txt")
    if os.path.exists(g_path) and c.execute("SELECT count(*) FROM gsm_tc").fetchone()[0] == 0:
        gsm_rows = []
        with open(g_path, encoding="utf-8", errors="ignore") as f:
            for i, line in enumerate(f):
                if i == 0 and line.startswith("TCid"): continue
                p = line.strip().split(",")
                if len(p) >= 2 and len(p[0]) == 11:
                    gsm_rows.append((p[1].strip(), p[0].strip()))
                if len(gsm_rows) >= 100000:
                    c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
                    gsm_rows = []
        if gsm_rows: c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
        conn.commit()
        print("[API] GSM-TC tamam")

    # 4. TELEKOM
    tt_path = os.path.join(DATA_DIR, "telekom.txt")
    if os.path.exists(tt_path) and c.execute("SELECT count(*) FROM telekom").fetchone()[0] == 0:
        tt_rows = []
        with open(tt_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("Türk Telekom"): continue
                nums = re.findall(r"\b(?:0?5\d{9}|[2-4]\d{9})\b", line)
                if not nums: continue
                idx = line.find(nums[0])
                adsoyad = line[:idx].strip()
                adres = line[idx+len(nums[0]):].strip()
                for n in nums[1:]: adres = adres.replace(n, "", 1).strip()
                adres = re.sub(r"\s+", " ", adres)
                tt_rows.append((adsoyad, ",".join(nums), adres))
        c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows)
        conn.commit()
        print(f"[API] Telekom: {len(tt_rows)}")
    conn.close()

if not os.path.exists(DB_PATH):
    init_db()

def query_db(sql, params=()):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(sql, params)
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows

def norm_gsm(g):
    g = re.sub(r"\D", "", g)
    if len(g) == 11 and g.startswith("05"): return g[1:]
    if len(g) == 12 and g.startswith("905"): return g[2:]
    return g

# ---------- YARDIMCI: KENDİNE REQUEST ATAN FONKSİYON ----------
def test_requests():
    url = "https://wrox-api.onrender.com"
    for path in ["/plaka/26AA155", "/adsoyad?ad=AHMET&il=İSTANBUL"]:
        try:
            r = requests.get(url + path, timeout=10)
            print(f"[TEST] {path} -> {r.status_code}: {r.text[:120]}")
        except Exception as e:
            print(f"[TEST] {path} hata: {e}")

# ---------- ENDPOINTLER ----------
@app.route("/plaka/<plaka>")
def ep_plaka(plaka):
    p = plaka.strip().upper()
    res = query_db("SELECT * FROM plaka WHERE plaka=?", (p,))
    if res: return jsonify({"durum": "ok", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/tc/<tc>")
def ep_tc(tc):
    tc = re.sub(r"\D", "", tc)
    res = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    if not res: return jsonify({"hata": "Kayıt yok"}), 404
    gsm = [r["gsm"] for r in query_db("SELECT gsm FROM gsm_tc WHERE tc=?", (tc,))]
    return jsonify({"durum": "ok", "sonuc": {**res[0], "gsm": list(set(gsm))}})

@app.route("/gsmtc/<gsm>")
def ep_gsmtc(gsm):
    g = norm_gsm(gsm)
    res = query_db("SELECT tc FROM gsm_tc WHERE gsm=?", (g,))
    if res:
        tc = res[0]["tc"]
        tc_info = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
        return jsonify({"durum": "ok", "sonuc": {"gsm": g, "tc": tc, **(tc_info[0] if tc_info else {})}})
    tt = query_db("SELECT * FROM telekom WHERE telefon LIKE ?", (f"%{g}%",))
    if tt: return jsonify({"durum": "ok", "sonuc": {"gsm": g, **tt[0]}})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/tcgsm/<tc>")
def ep_tcgsm(tc):
    tc = re.sub(r"\D", "", tc)
    res = query_db("SELECT gsm FROM gsm_tc WHERE tc=?", (tc,))
    if res: return jsonify({"durum": "ok", "sonuc": {"tc": tc, "gsm": [r["gsm"] for r in res]}})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/adsoyad")
def ep_adsoyad():
    ad = request.args.get("ad", "").strip().upper()
    soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper()
    ilce = request.args.get("ilce", "").strip().upper()
    if not ad: return jsonify({"hata": "ad eksik"}), 400

    base = f"%{ad}%"
    params = [base]
    sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    sql_tt = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"
    params_tt = [base]

    if soyad:
        sql_tc += " AND UPPER(adsoyad) LIKE ?"; params.append(f"%{soyad}%")
        sql_tt += " AND UPPER(adsoyad) LIKE ?"; params_tt.append(f"%{soyad}%")
    if il:
        sql_tc += " AND UPPER(adres) LIKE ?"; params.append(f"%{il}%")
        sql_tt += " AND UPPER(adres) LIKE ?"; params_tt.append(f"%{il}%")
    if ilce:
        sql_tc += " AND UPPER(adres) LIKE ?"; params.append(f"%{ilce}%")
        sql_tt += " AND UPPER(adres) LIKE ?"; params_tt.append(f"%{ilce}%")

    tc_res = query_db(sql_tc + " LIMIT 20", params)
    tt_res = query_db(sql_tt + " LIMIT 20", params_tt)
    sonuc = [{"kaynak": "tc", **r} for r in tc_res] + [{"kaynak": "telekom", **r} for r in tt_res]

    if sonuc: return jsonify({"durum": "ok", "toplam": len(sonuc), "sonuc": sonuc})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/telekom")
def ep_telekom():
    ad = request.args.get("ad", "").strip().upper()
    soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper()
    ilce = request.args.get("ilce", "").strip().upper()
    if not ad: return jsonify({"hata": "ad eksik"}), 400

    sql = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"
    params = [f"%{ad}%"]
    if soyad: sql += " AND UPPER(adsoyad) LIKE ?"; params.append(f"%{soyad}%")
    if il: sql += " AND UPPER(adres) LIKE ?"; params.append(f"%{il}%")
    if ilce: sql += " AND UPPER(adres) LIKE ?"; params.append(f"%{ilce}%")

    res = query_db(sql + " LIMIT 30", params)
    if res: return jsonify({"durum": "ok", "sonuc": res})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom"]}
    conn.close()
    return jsonify(stats)

@app.route("/")
def home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p>Plaka, TC, GSM, Telekom aktif.</p></body>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
