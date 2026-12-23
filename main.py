import os, re, sqlite3, json, zipfile, threading, time, requests
from flask import Flask, jsonify, request

app = Flask(__name__)
DB_PATH = "wrox_api.db"

PLAKA_FILE = "Newton_Plaka_Data.txt"
TC_FILE = "150k data tc ad soyad adres.txt"
TELEKOM_FILE = "Turk_Telekom_Data_NewtonCheck.txt"
MERNS_ZIP = "2015mernisdata.zip"
TURKNET_ZIP = "Türknetdata.zip"

# ---------- 5 DAKİKA KEEP-ALIVE ----------
def keep_alive():
    time.sleep(15)
    while True:
        try:
            url = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEB_URL")
            if url:
                r = requests.get(url.rstrip("/"), timeout=15)
                print(f"[KEEP-ALIVE] {url} -> {r.status_code}")
        except Exception as e:
            print(f"[KEEP-ALIVE] Hata: {e}")
        time.sleep(300)

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS plaka (plaka TEXT PRIMARY KEY, isim TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS tc (tc TEXT PRIMARY KEY, adsoyad TEXT, adres TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS gsm_tc (gsm TEXT PRIMARY KEY, tc TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_gsm_tc ON gsm_tc(tc)")
    c.execute("CREATE TABLE IF NOT EXISTS telekom (id INTEGER PRIMARY KEY, adsoyad TEXT, telefon TEXT, adres TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_telekom_ad ON telekom(adsoyad)")
    c.execute("""CREATE TABLE IF NOT EXISTS mernis (
        tc TEXT PRIMARY KEY, ad TEXT, soyad TEXT, anne TEXT, baba TEXT,
        dogum_yeri TEXT, dogum_tarihi TEXT, cinsiyet TEXT,
        il TEXT, ilce TEXT, mahalle TEXT, cadde TEXT, kapi TEXT, daire TEXT
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_ad ON mernis(ad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_soyad ON mernis(soyad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_il ON mernis(il)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_ilce ON mernis(ilce)")
    c.execute("""CREATE TABLE IF NOT EXISTS turknet (
        tc TEXT PRIMARY KEY, ad TEXT, soyad TEXT, unvan TEXT, anne TEXT, baba TEXT,
        dogum_yeri TEXT, dogum_tarihi TEXT, il TEXT, ilce TEXT, mahalle TEXT, cadde TEXT,
        gsm TEXT, email TEXT, tarife TEXT, enlem TEXT, boylam TEXT, hizmet_no TEXT, aktif TEXT
    )""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_ad ON turknet(ad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_soyad ON turknet(soyad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_il ON turknet(il)")
    conn.commit()

    # 1. PLAKA
    if os.path.exists(PLAKA_FILE) and c.execute("SELECT count(*) FROM plaka").fetchone()[0] == 0:
        pat = re.compile(r"VALUES\s*\(\s*\d+\s*,\s*'([^']*)'\s*,\s*'([^']*)'")
        rows = []
        with open(PLAKA_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = pat.search(line)
                if m: rows.append((m.group(1).strip().upper(), m.group(2).strip()))
        c.executemany("INSERT OR IGNORE INTO plaka VALUES (?,?)", rows)
        conn.commit()

    # 2. TC BİLGİ
    if os.path.exists(TC_FILE) and c.execute("SELECT count(*) FROM tc").fetchone()[0] == 0:
        tc_rows, gsm_rows = [], []
        with open(TC_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or not line[0].isdigit(): continue
                tc = line[:11]
                if not tc.isdigit(): continue
                rest = line[11:].strip()
                nums = re.findall(r"\b5\d{9}\b", rest)
                first_idx = rest.find(nums[0]) if nums else len(rest)
                adsoyad = rest[:first_idx].strip()
                adres = rest[first_idx:]
                for n in nums: adres = adres.replace(n, "", 1)
                adres = re.sub(r"\s+", " ", adres).strip()
                tc_rows.append((tc, adsoyad, adres))
                for n in nums: gsm_rows.append((n, tc))
        c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
        c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
        conn.commit()

    # 3. TELEKOM
    if os.path.exists(TELEKOM_FILE) and c.execute("SELECT count(*) FROM telekom").fetchone()[0] == 0:
        tt_rows = []
        with open(TELEKOM_FILE, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("Türk Telekom"): continue
                nums = re.findall(r"\b(?:0?5\d{9})\b", line)
                if not nums: continue
                idx = line.find(nums[0])
                adsoyad = line[:idx].strip()
                adres = line[idx+len(nums[0]):].strip()
                for n in nums[1:]: adres = adres.replace(n, "", 1).strip()
                adres = re.sub(r"\s+", " ", adres)
                tt_rows.append((adsoyad, ",".join(nums), adres))
        c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows)
        conn.commit()

    # 4. 2015 MERNIS (ZIP içinden)
    if os.path.exists(MERNS_ZIP) and c.execute("SELECT count(*) FROM mernis").fetchone()[0] == 0:
        pat_m = re.compile(
            r"\(\s*\d+\s*,\s*'(\d{11})'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'[^']*'\s*,\s*'[^']*'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'",
            re.DOTALL
        )
        m_rows = []
        with zipfile.ZipFile(MERNS_ZIP) as z:
            for name in z.namelist():
                if not name.lower().endswith(".txt"): continue
                data = z.read(name).decode("utf-8", errors="ignore")
                for m in pat_m.finditer(data):
                    m_rows.append(m.groups())
                    if len(m_rows) >= 50000:
                        c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
                        m_rows = []
        if m_rows: c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
        conn.commit()

    # 5. TURKNET (ZIP içinden)
    if os.path.exists(TURKNET_ZIP) and c.execute("SELECT count(*) FROM turknet").fetchone()[0] == 0:
        tn_rows = []
        with zipfile.ZipFile(TURKNET_ZIP) as z:
            for name in z.namelist():
                if not name.endswith(".json"): continue
                try:
                    data = json.loads(z.read(name).decode("utf-8", errors="ignore"))
                    tc = str(data.get("TC_KIMLIK", "")).strip()
                    if not tc or tc in ("NULL", "<blank>"): continue
                    tn_rows.append((
                        tc, data.get("AD", ""), data.get("SOYAD", ""), data.get("UNVAN", ""),
                        data.get("ABONE_ANA_ADI", ""), data.get("ABONE_BABA_ADI", ""),
                        data.get("ABONE_DOGUM_YERI", ""), data.get("ABONE_DOGUM_TARIHI", ""),
                        data.get("ABONE_ADRES_TESIS_IL", ""), data.get("ABONE_ADRES_TESIS_ILCE", ""),
                        data.get("ABONE_ADRES_TESIS_MAHALLE", ""), data.get("ABONE_ADRES_TESIS_CADDE", ""),
                        data.get("HAT_NO", ""), data.get("KULLANICI_ADI", ""), data.get("ABONE_TARIFE", ""),
                        data.get("ENLEM", ""), data.get("BOYLAM", ""), data.get("HIZMET_NO", ""),
                        str(data.get("IsActive", ""))
                    ))
                except Exception:
                    continue
        c.executemany("INSERT OR IGNORE INTO turknet VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tn_rows)
        conn.commit()
    conn.close()

if os.path.exists(DB_PATH): os.remove(DB_PATH)
init_db()
threading.Thread(target=keep_alive, daemon=True).start()

def query_db(sql, params=()):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(sql, params)
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows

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
    m_res = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    tc_res = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    tn_res = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    gsm = [r["gsm"] for r in query_db("SELECT gsm FROM gsm_tc WHERE tc=?", (tc,))]
    if m_res or tc_res or tn_res:
        return jsonify({
            "durum": "ok",
            "kaynak": "2015mernis" if m_res else ("turknet" if tn_res else "tc"),
            "sonuc": {
                "tc": tc,
                "mernis": m_res[0] if m_res else None,
                "turknet": tn_res[0] if tn_res else None,
                "tc_bilgi": tc_res[0] if tc_res else None,
                "gsm": list(set(gsm))
            }
        })
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/2015mernis/tc/<tc>")
def ep_mernis_tc(tc):
    tc = re.sub(r"\D", "", tc)
    res = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    if res: return jsonify({"durum": "ok", "kaynak": "2015mernis", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/turknet/tc/<tc>")
def ep_turknet_tc(tc):
    tc = re.sub(r"\D", "", tc)
    res = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    if res: return jsonify({"durum": "ok", "kaynak": "turknet", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/turknet/adsoyad")
def ep_turknet_adsoyad():
    ad = request.args.get("ad", "").strip().upper()
    soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper()
    ilce = request.args.get("ilce", "").strip().upper()
    if not ad: return jsonify({"hata": "ad eksik"}), 400
    sql = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    params = [f"%{ad}%"]
    if soyad: sql += " AND UPPER(soyad) LIKE ?"; params.append(f"%{soyad}%")
    if il: sql += " AND UPPER(il) LIKE ?"; params.append(f"%{il}%")
    if ilce: sql += " AND UPPER(ilce) LIKE ?"; params.append(f"%{ilce}%")
    res = query_db(sql + " LIMIT 20", params)
    if res: return jsonify({"durum": "ok", "kaynak": "turknet", "toplam": len(res), "sonuc": res})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/gsmtc/<gsm>")
def ep_gsmtc(gsm):
    g = re.sub(r"\D", "", gsm)
    if len(g) == 11 and g.startswith("05"): g = g[1:]
    if len(g) == 12 and g.startswith("905"): g = g[2:]
    res = query_db("SELECT tc FROM gsm_tc WHERE gsm=?", (g,))
    if res:
        tc = res[0]["tc"]
        m_res = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
        tn_res = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
        tc_res = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
        return jsonify({"durum": "ok", "kaynak": "2015mernis" if m_res else ("turknet" if tn_res else "tc"),
                        "sonuc": {"gsm": g, "tc": tc, "mernis": m_res[0] if m_res else None,
                                  "turknet": tn_res[0] if tn_res else None, "tc_bilgi": tc_res[0] if tc_res else None}})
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

    sql_m = "SELECT * FROM mernis WHERE UPPER(ad) LIKE ?"
    params_m = [f"%{ad}%"]
    if soyad: sql_m += " AND UPPER(soyad) LIKE ?"; params_m.append(f"%{soyad}%")
    if il: sql_m += " AND UPPER(il) LIKE ?"; params_m.append(f"%{il}%")
    if ilce: sql_m += " AND UPPER(ilce) LIKE ?"; params_m.append(f"%{ilce}%")
    m_res = query_db(sql_m + " LIMIT 20", params_m)

    base = f"%{ad}%"
    params = [base]
    sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: sql_tc += " AND UPPER(adsoyad) LIKE ?"; params.append(f"%{soyad}%")
    if il: sql_tc += " AND UPPER(adres) LIKE ?"; params.append(f"%{il}%")
    if ilce: sql_tc += " AND UPPER(adres) LIKE ?"; params.append(f"%{ilce}%")
    tc_res = query_db(sql_tc + " LIMIT 20", params)

    sql_tn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    params_tn = [f"%{ad}%"]
    if soyad: sql_tn += " AND UPPER(soyad) LIKE ?"; params_tn.append(f"%{soyad}%")
    if il: sql_tn += " AND UPPER(il) LIKE ?"; params_tn.append(f"%{il}%")
    if ilce: sql_tn += " AND UPPER(ilce) LIKE ?"; params_tn.append(f"%{ilce}%")
    tn_res = query_db(sql_tn + " LIMIT 20", params_tn)

    sonuc = [{"kaynak": "2015mernis", **r} for r in m_res] + \
            [{"kaynak": "turknet", **r} for r in tn_res] + \
            [{"kaynak": "tc", **r} for r in tc_res]

    if sonuc: return jsonify({"durum": "ok", "toplam": len(sonuc), "sonuc": sonuc})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    conn.close()
    return jsonify(stats)

# ---------- DOKÜMANTASYON PANELİ (/docs) ----------
@app.route("/docs")
def api_docs():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    try:
        stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    except:
        stats = {}
    conn.close()

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WROX API - Dokümantasyon</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}}
body{{background:#000;color:#fff;line-height:1.6}}
.top{{position:sticky;top:0;background:#0a0a0a;border-bottom:1px solid #1a1a1a;padding:16px 20px;display:flex;justify-content:space-between;align-items:center;z-index:10}}
.top h1{{font-size:18px;letter-spacing:3px;font-weight:800}}
.top span{{font-size:11px;color:#666;background:#111;padding:4px 10px;border-radius:6px;border:1px solid #222}}
.wrap{{max-width:900px;margin:0 auto;padding:24px 16px 60px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:28px}}
.stat{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:12px;padding:14px;text-align:center}}
.stat b{{display:block;font-size:20px;color:#fff}}
.stat small{{font-size:10px;color:#555;letter-spacing:1px;text-transform:uppercase}}
.card{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:14px;padding:20px;margin-bottom:16px}}
.card h2{{font-size:15px;margin-bottom:6px;color:#fff}}
.desc{{font-size:13px;color:#888;margin-bottom:12px}}
.ep{{display:inline-block;background:#111;border:1px solid #222;color:#4ade80;font-family:monospace;font-size:12px;padding:5px 10px;border-radius:6px;margin-bottom:12px}}
.test-box{{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}}
.test-box input{{flex:1;min-width:160px;padding:10px 12px;border-radius:8px;border:1px solid #222;background:#000;color:#fff;font-size:13px;outline:none}}
.test-box input:focus{{border-color:#444}}
.test-box button{{padding:10px 16px;border-radius:8px;border:none;background:#fff;color:#000;font-weight:700;font-size:13px;cursor:pointer}}
.test-box button:active{{transform:scale(.97)}}
.res-box{{margin-top:10px;padding:12px;border-radius:8px;background:#000;border:1px solid #1a1a1a;font-family:monospace;font-size:11px;color:#aaa;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto;display:none}}
.res-box.show{{display:block}}
pre{{background:#000;border:1px solid #1a1a1a;border-radius:10px;padding:14px;font-family:monospace;font-size:11px;color:#bbb;overflow-x:auto;margin-top:10px;position:relative}}
.copy-btn{{position:absolute;top:8px;right:8px;background:#161616;border:1px solid #2a2a2a;color:#888;font-size:10px;padding:3px 8px;border-radius:5px;cursor:pointer}}
details{{margin-top:16px;background:#0a0a0a;border:1px solid #1a1a1a;border-radius:12px;padding:16px}}
summary{{cursor:pointer;font-weight:700;font-size:14px;color:#fff}}
</style>
</head>
<body>
<div class="top"><h1>WROX API</h1><span>DOKÜMANTASYON & TEST</span></div>
<div class="wrap">

  <div class="stats">
    <div class="stat"><b>{stats.get("plaka",0):,}</b><small>Plaka</small></div>
    <div class="stat"><b>{stats.get("tc",0):,}</b><small>TC Bilgi</small></div>
    <div class="stat"><b>{stats.get("gsm_tc",0):,}</b><small>GSM → TC</small></div>
    <div class="stat"><b>{stats.get("mernis",0):,}</b><small>2015 Mernis</small></div>
    <div class="stat"><b>{stats.get("turknet",0):,}</b><small>TürkNet</small></div>
    <div class="stat"><b>{stats.get("telekom",0):,}</b><small>Telekom</small></div>
  </div>

  <div class="card">
    <h2>🔍 TC Sorgu (Birleşik)</h2>
    <div class="desc">TC ile Mernis, TürkNet, TC Bilgi ve GSM bilgilerini tek seferde getirir.</div>
    <div class="ep">GET /tc/&lt;TC&gt;</div>
    <div class="test-box">
      <input id="tcIn" placeholder="TC" value="18445070762">
      <button onclick="test('/tc/'+tcIn.value)">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>👤 Ad Soyad + İl / İlçe Sorgu</h2>
    <div class="desc">2015mernis, tc ve turknet kaynaklarında ad, soyad, il ve ilçe filtreli arama yapar.</div>
    <div class="ep">GET /adsoyad?ad=&amp;soyad=&amp;il=&amp;ilce=</div>
    <div class="test-box">
      <input id="adIn" placeholder="Ad" value="ahmet">
      <input id="soyadIn" placeholder="Soyad" value="aydoğdu">
      <input id="ilIn" placeholder="İl" value="adana">
      <button onclick="test('/adsoyad?ad='+encodeURIComponent(adIn.value)+'&soyad='+encodeURIComponent(soyadIn.value)+'&il='+encodeURIComponent(ilIn.value))">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>🚗 Plaka Sorgu</h2>
    <div class="desc">Plaka kodundan araç/kişi bilgisini getirir.</div>
    <div class="ep">GET /plaka/&lt;PLAKA&gt;</div>
    <div class="test-box">
      <input id="plakaIn" placeholder="Plaka" value="34KG4978">
      <button onclick="test('/plaka/'+plakaIn.value)">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📱 GSM → TC Sorgu</h2>
    <div class="desc">Telefon numarasından TC kimlik numarasını bulur.</div>
    <div class="ep">GET /gsmtc/&lt;GSM&gt;</div>
    <div class="test-box">
      <input id="gsmIn" placeholder="GSM" value="5327151653">
      <button onclick="test('/gsmtc/'+gsmIn.value)">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📂 2015 Mernis (TC)</h2>
    <div class="desc">Sadece 2015 Mernis kaydını döner (anne, baba, doğum tarihi, cinsiyet, adres).</div>
    <div class="ep">GET /2015mernis/tc/&lt;TC&gt;</div>
    <div class="test-box">
      <input id="mIn" placeholder="TC" value="18445070762">
      <button onclick="test('/2015mernis/tc/'+mIn.value)">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>🌐 TürkNet (TC)</h2>
    <div class="desc">TürkNet abonelik kaydını döner (adres, tarife, koordinat, iletişim).</div>
    <div class="ep">GET /turknet/tc/&lt;TC&gt;</div>
    <div class="test-box">
      <input id="tnIn" placeholder="TC" value="10003416746">
      <button onclick="test('/turknet/tc/'+tnIn.value)">Test Et</button>
    </div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📊 İstatistik</h2>
    <div class="desc">Veritabanındaki kayıt sayılarını döner.</div>
    <div class="ep">GET /stats</div>
    <div class="test-box"><button onclick="test('/stats')">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <details open>
    <summary>🐍 Python requests Örneği</summary>
    <pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>import requests

BASE = "https://wrox-api.onrender.com"

# TC Sorgu
r = requests.get(f"{{BASE}}/tc/18445070762", timeout=20)
print(r.json())

# Ad Soyad + İl + İlçe
r = requests.get(f"{{BASE}}/adsoyad", params={{"ad": "ahmet", "soyad": "aydoğdu", "il": "adana"}}, timeout=20)
print(r.json())

# Plaka
r = requests.get(f"{{BASE}}/plaka/34KG4978", timeout=20)
print(r.json())

# GSM -> TC
r = requests.get(f"{{BASE}}/gsmtc/5327151653", timeout=20)
print(r.json())</pre>
  </details>

  <details>
    <summary>🤖 Telegram Botuna Bağlama</summary>
    <pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>import requests
from telegram import Update
from telegram.ext import ContextTypes

API = "https://wrox-api.onrender.com"

async def tc_sorgu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tc = update.message.text.strip()
    try:
        r = requests.get(f"{{API}}/tc/{{tc}}", timeout=20).json()
        if r.get("durum") == "ok":
            s = r["sonuc"]
            mesaj = f"👤 TC: {{s['tc']}}\\n📂 Kaynak: {{r['kaynak']}}"
            if s.get("mernis"):
                m = s["mernis"]
                mesaj += f"\\nAd Soyad: {{m['ad']}} {{m['soyad']}}\\nİl/İlçe: {{m['il']}} / {{m['ilce']}}"
            await update.message.reply_text(mesaj)
        else:
            await update.message.reply_text("❌ Kayıt bulunamadı.")
    except Exception as e:
        await update.message.reply_text(f"Hata: {{e}}")</pre>
  </details>

</div>

<script>
async function test(path) {{
  const btn = event.target;
  const card = btn.closest(".card");
  const box = card.querySelector(".res-box");
  if (!box) return;
  box.classList.add("show");
  box.textContent = "⏳ Sorgulanıyor...";
  try {{
    const res = await fetch(path);
    const data = await res.json();
    box.textContent = JSON.stringify(data, null, 2);
  }} catch (e) {{
    box.textContent = "❌ Hata: " + e.message;
  }}
}}

function copyCode(btn) {{
  const pre = btn.parentElement;
  const text = pre.innerText.replace("Kopyala", "");
  navigator.clipboard.writeText(text).then(() => {{
    btn.textContent = "Kopyalandı ✓";
    setTimeout(() => btn.textContent = "Kopyala", 1500);
  }});
}}
</script>
</body>
</html>"""

@app.route("/")
def home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p>Aktif. Dokümantasyon için <a href='/docs' style='color:#4ade80'>/docs</a></p></body>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
