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
            print(f"[KEEP-ALIVE] {e}")
        time.sleep(300)

def read_file_smart(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8", "utf-8-sig", "iso-8859-9", "latin-1", "utf-16"):
        try: return raw.decode(enc)
        except: continue
    return raw.decode("utf-8", errors="ignore")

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
    c.execute("CREATE TABLE IF NOT EXISTS turknet (tc TEXT PRIMARY KEY, ad TEXT, soyad TEXT, unvan TEXT, anne TEXT, baba TEXT, dogum_yeri TEXT, dogum_tarihi TEXT, il TEXT, ilce TEXT, mahalle TEXT, cadde TEXT, gsm TEXT, email TEXT, tarife TEXT, enlem TEXT, boylam TEXT, hizmet_no TEXT, aktif TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_ad ON turknet(ad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_soyad ON turknet(soyad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_il ON turknet(il)")
    conn.commit()

    # 1. PLAKA
    if os.path.exists(PLAKA_FILE) and c.execute("SELECT count(*) FROM plaka").fetchone()[0] == 0:
        pat = re.compile(r"VALUES\s*\(\s*\d+\s*,\s*'([^']*)'\s*,\s*'([^']*)'")
        rows = [(m.group(1).strip().upper(), m.group(2).strip()) for line in read_file_smart(PLAKA_FILE).splitlines() if (m := pat.search(line))]
        c.executemany("INSERT OR IGNORE INTO plaka VALUES (?,?)", rows)
        conn.commit()

    # 2. TC BİLGİ
    if os.path.exists(TC_FILE) and c.execute("SELECT count(*) FROM tc").fetchone()[0] == 0:
        tc_rows, gsm_rows = [], []
        for line in read_file_smart(TC_FILE).splitlines():
            line = line.strip()
            if not line or not line[0].isdigit(): continue
            tc = line[:11]
            if not tc.isdigit(): continue
            rest = line[11:].strip()
            nums = re.findall(r"\b(?:0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2})\b", rest)
            clean_nums = [re.sub(r"\D", "", n) for n in nums]
            first_idx = rest.find(nums[0]) if nums else len(rest)
            adsoyad = rest[:first_idx].strip()
            adres = rest[first_idx:]
            for n in nums: adres = adres.replace(n, "", 1)
            adres = re.sub(r"\s+", " ", adres).strip()
            tc_rows.append((tc, adsoyad, adres))
            for n in clean_nums:
                if len(n) == 10 and n.startswith("5"):
                    gsm_rows.append((n, tc))
        c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
        c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
        conn.commit()

    # 3. TELEKOM
    if os.path.exists(TELEKOM_FILE) and c.execute("SELECT count(*) FROM telekom").fetchone()[0] == 0:
        tt_rows = []
        for line in read_file_smart(TELEKOM_FILE).splitlines():
            line = line.strip()
            if not line or "telekom" in line.lower(): continue
            nums = re.findall(r"\b(?:0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2})\b", line)
            if not nums: continue
            clean_nums = [re.sub(r"\D", "", n) for n in nums]
            idx = line.find(nums[0])
            adsoyad = line[:idx].strip()
            if not adsoyad: continue
            adres = line[idx + len(nums[0]):].strip()
            for n in nums[1:]: adres = adres.replace(n, "", 1).strip()
            tt_rows.append((adsoyad, ",".join(clean_nums), re.sub(r"\s+", " ", adres)))
        c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows)
        conn.commit()

    # 4. 2015 MERNIS
    if os.path.exists(MERNS_ZIP) and c.execute("SELECT count(*) FROM mernis").fetchone()[0] == 0:
        m_rows = []
        with zipfile.ZipFile(MERNS_ZIP) as z:
            for name in z.namelist():
                if name.endswith("/"): continue
                raw = z.read(name)
                data = None
                for enc in ("utf-8", "utf-16", "iso-8859-9", "latin-1"):
                    try: data = raw.decode(enc); break
                    except: continue
                if not data: continue
                for block in re.findall(r"\((.*?)\)", data, re.DOTALL):
                    nums = re.findall(r"\b(\d{11})\b", block)
                    if not nums: continue
                    tc = nums[0]
                    strs = re.findall(r"'([^']*)'", block)
                    if len(strs) < 12: continue
                    m_rows.append((
                        tc, strs[0].strip(), strs[1].strip(), strs[2].strip(), strs[3].strip(),
                        strs[4].strip(), strs[5].strip(), strs[6].strip(),
                        strs[7].strip(), strs[8].strip(),
                        strs[11].strip() if len(strs) > 11 else "",
                        strs[12].strip() if len(strs) > 12 else "",
                        strs[13].strip() if len(strs) > 13 else "",
                        strs[14].strip() if len(strs) > 14 else ""
                    ))
                    if len(m_rows) >= 50000:
                        c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
                        m_rows = []
        if m_rows: c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
        conn.commit()

    # 5. TURKNET
    if os.path.exists(TURKNET_ZIP) and c.execute("SELECT count(*) FROM turknet").fetchone()[0] == 0:
        tn_rows = []
        with zipfile.ZipFile(TURKNET_ZIP) as z:
            for name in z.namelist():
                if not name.lower().endswith(".json"): continue
                try:
                    d = json.loads(z.read(name).decode("utf-8", errors="ignore"))
                    tc = str(d.get("TC_KIMLIK", "")).strip()
                    if not tc or tc in ("NULL", "<blank>"): continue
                    tn_rows.append((
                        tc, d.get("AD",""), d.get("SOYAD",""), d.get("UNVAN",""),
                        d.get("ABONE_ANA_ADI",""), d.get("ABONE_BABA_ADI",""),
                        d.get("ABONE_DOGUM_YERI",""), d.get("ABONE_DOGUM_TARIHI",""),
                        d.get("ABONE_ADRES_TESIS_IL",""), d.get("ABONE_ADRES_TESIS_ILCE",""),
                        d.get("ABONE_ADRES_TESIS_MAHALLE",""), d.get("ABONE_ADRES_TESIS_CADDE",""),
                        d.get("HAT_NO",""), d.get("KULLANICI_ADI",""), d.get("ABONE_TARIFE",""),
                        d.get("ENLEM",""), d.get("BOYLAM",""), d.get("HIZMET_NO",""), str(d.get("IsActive",""))
                    ))
                except: continue
        c.executemany("INSERT OR IGNORE INTO turknet VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tn_rows)
        conn.commit()
    conn.close()

if not os.path.exists(DB_PATH):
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

def norm_gsm(g):
    g = re.sub(r"\D", "", g)
    if len(g) == 11 and g.startswith("05"): g = g[1:]
    if len(g) == 12 and g.startswith("905"): g = g[2:]
    return g

def find_tc_by_gsm(g):
    g = norm_gsm(g)
    res = query_db("SELECT tc FROM gsm_tc WHERE gsm=?", (g,))
    if res: return res[0]["tc"]
    tn = query_db("SELECT tc FROM turknet WHERE gsm LIKE ? OR gsm=?", (f"%{g}%", g))
    if tn: return tn[0]["tc"]
    return None

def find_gsms_by_tc(tc):
    tc = re.sub(r"\D", "", tc)
    gsms = set()
    for r in query_db("SELECT gsm FROM gsm_tc WHERE tc=?", (tc,)): gsms.add(r["gsm"])
    for r in query_db("SELECT gsm FROM turknet WHERE tc=?", (tc,)):
        if r["gsm"]: gsms.add(norm_gsm(r["gsm"]))
    tc_res = query_db("SELECT adsoyad FROM tc WHERE tc=?", (tc,))
    if tc_res:
        adsoyad = tc_res[0]["adsoyad"].upper()
        for r in query_db("SELECT telefon FROM telekom WHERE UPPER(adsoyad) LIKE ?", (f"%{adsoyad}%",)):
            for n in r["telefon"].split(","):
                if n: gsms.add(norm_gsm(n))
    return list(gsms)

# ---------- ENDPOINTLER ----------
@app.route("/plaka/<plaka>")
def ep_plaka(plaka):
    res = query_db("SELECT * FROM plaka WHERE plaka=?", (plaka.strip().upper(),))
    if res: return jsonify({"durum": "ok", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/tc/<tc>")
def ep_tc(tc):
    tc = re.sub(r"\D", "", tc)
    m_res = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    tc_res = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    tn_res = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    gsm = find_gsms_by_tc(tc)
    if m_res or tc_res or tn_res:
        return jsonify({"durum": "ok", "kaynak": "2015mernis" if m_res else ("turknet" if tn_res else "tc"),
                        "sonuc": {"tc": tc, "mernis": m_res[0] if m_res else None,
                                  "turknet": tn_res[0] if tn_res else None,
                                  "tc_bilgi": tc_res[0] if tc_res else None, "gsm": gsm}})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/2015mernis/tc/<tc>")
def ep_mernis_tc(tc):
    res = query_db("SELECT * FROM mernis WHERE tc=?", (re.sub(r"\D", "", tc),))
    if res: return jsonify({"durum": "ok", "kaynak": "2015mernis", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/turknet/tc/<tc>")
def ep_turknet_tc(tc):
    res = query_db("SELECT * FROM turknet WHERE tc=?", (re.sub(r"\D", "", tc),))
    if res: return jsonify({"durum": "ok", "kaynak": "turknet", "sonuc": res[0]})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/gsmtc/<gsm>")
def ep_gsmtc(gsm):
    g = norm_gsm(gsm)
    tc = find_tc_by_gsm(g)
    if tc:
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
    gsms = find_gsms_by_tc(tc)
    if gsms: return jsonify({"durum": "ok", "sonuc": {"tc": tc, "gsm": gsms}})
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

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    conn.close()
    return jsonify(stats)

@app.route("/ip")
def ep_ip():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    if "," in ip: ip = ip.split(",")[0].strip()
    return jsonify({"durum": "ok", "ip": ip, "user_agent": request.headers.get("User-Agent", "")})

@app.route("/docs")
def api_docs():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    try:
        stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    except: stats = {}
    conn.close()
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WROX API - Dokümantasyon & Test</title>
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
.tabs{{display:flex;gap:8px;margin-bottom:10px;flex-wrap:wrap}}
.tab{{padding:6px 12px;border-radius:8px;border:1px solid #222;background:#111;color:#888;font-size:12px;cursor:pointer}}
.tab.active{{background:#fff;color:#000;font-weight:700}}
pre{{background:#000;border:1px solid #1a1a1a;border-radius:10px;padding:14px;font-family:monospace;font-size:11px;color:#bbb;overflow-x:auto;position:relative;white-space:pre-wrap;word-break:break-word}}
.copy-btn{{position:absolute;top:8px;right:8px;background:#161616;border:1px solid #2a2a2a;color:#888;font-size:10px;padding:3px 8px;border-radius:5px;cursor:pointer}}
.copy-btn:active{{color:#fff}}
details{{margin-top:16px;background:#0a0a0a;border:1px solid #1a1a1a;border-radius:12px;padding:16px}}
summary{{cursor:pointer;font-weight:700;font-size:14px;color:#fff}}
.code-section{{display:none}}
.code-section.active{{display:block}}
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
    <div class="test-box"><input id="tcIn" placeholder="TC" value="18445070762"><button onclick="test('/tc/'+tcIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>👤 Ad Soyad + İl / İlçe Sorgu</h2>
    <div class="desc">Tüm kaynaklarda (2015mernis, tc, turknet) ad, soyad, il ve ilçe filtreli arama yapar.</div>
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
    <div class="test-box"><input id="plakaIn" placeholder="Plaka" value="34KG4978"><button onclick="test('/plaka/'+plakaIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📱 GSM → TC Sorgu</h2>
    <div class="desc">Telefon numarasından TC kimlik numarasını bulur (tüm kaynaklar).</div>
    <div class="ep">GET /gsmtc/&lt;GSM&gt;</div>
    <div class="test-box"><input id="gsmIn" placeholder="GSM" value="5327151653"><button onclick="test('/gsmtc/'+gsmIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📞 TC → GSM Sorgu</h2>
    <div class="desc">TC'den kayıtlı tüm GSM numaralarını getirir (tüm kaynaklar).</div>
    <div class="ep">GET /tcgsm/&lt;TC&gt;</div>
    <div class="test-box"><input id="tcgsmIn" placeholder="TC" value="18445070762"><button onclick="test('/tcgsm/'+tcgsmIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📂 2015 Mernis (TC)</h2>
    <div class="desc">Sadece 2015 Mernis kaydını döner (anne, baba, doğum tarihi, cinsiyet, adres).</div>
    <div class="ep">GET /2015mernis/tc/&lt;TC&gt;</div>
    <div class="test-box"><input id="mIn" placeholder="TC" value="18445070762"><button onclick="test('/2015mernis/tc/'+mIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>🌐 TürkNet (TC)</h2>
    <div class="desc">TürkNet abonelik kaydını döner (adres, tarife, koordinat, iletişim).</div>
    <div class="ep">GET /turknet/tc/&lt;TC&gt;</div>
    <div class="test-box"><input id="tnIn" placeholder="TC" value="10003416746"><button onclick="test('/turknet/tc/'+tnIn.value)">Test Et</button></div>
    <div class="res-box"></div>
  </div>

  <div class="card">
    <h2>📍 IP Sorgu</h2>
    <div class="desc">İsteği yapanın dış IP adresini ve User-Agent bilgisini döner.</div>
    <div class="ep">GET /ip</div>
    <div class="test-box"><button onclick="test('/ip')">Test Et</button></div>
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
    <summary>💻 Örnek Kodlar (Python, cURL, JS, HTML, Bot)</summary>
    <div class="tabs" style="margin-top:12px">
      <button class="tab active" onclick="showTab('py', this)">Python</button>
      <button class="tab" onclick="showTab('curl', this)">cURL</button>
      <button class="tab" onclick="showTab('js', this)">JavaScript</button>
      <button class="tab" onclick="showTab('html', this)">HTML Form</button>
      <button class="tab" onclick="showTab('bot', this)">Telegram Bot</button>
    </div>

    <div id="py" class="code-section active">
<pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>import requests

BASE = "https://wrox-api.onrender.com"

# 1. TC Sorgu
r = requests.get(f"{{BASE}}/tc/18445070762", timeout=20)
print(r.json())

# 2. Ad Soyad + İl + İlçe
r = requests.get(f"{{BASE}}/adsoyad", params={{
    "ad": "ahmet", "soyad": "aydoğdu", "il": "adana", "ilce": "aladağ"
}}, timeout=20)
print(r.json())

# 3. Plaka
r = requests.get(f"{{BASE}}/plaka/34KG4978", timeout=20)
print(r.json())

# 4. GSM -> TC
r = requests.get(f"{{BASE}}/gsmtc/5327151653", timeout=20)
print(r.json())

# 5. TC -> GSM
r = requests.get(f"{{BASE}}/tcgsm/18445070762", timeout=20)
print(r.json())

# 6. 2015 Mernis
r = requests.get(f"{{BASE}}/2015mernis/tc/18445070762", timeout=20)
print(r.json())

# 7. TürkNet
r = requests.get(f"{{BASE}}/turknet/tc/10003416746", timeout=20)
print(r.json())</pre>
    </div>

    <div id="curl" class="code-section">
<pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button># TC Sorgu
curl "https://wrox-api.onrender.com/tc/18445070762"

# Ad Soyad + İl
curl "https://wrox-api.onrender.com/adsoyad?ad=ahmet&il=adana"

# Plaka
curl "https://wrox-api.onrender.com/plaka/34KG4978"

# GSM -> TC
curl "https://wrox-api.onrender.com/gsmtc/5327151653"

# TC -> GSM
curl "https://wrox-api.onrender.com/tcgsm/18445070762"

# TürkNet
curl "https://wrox-api.onrender.com/turknet/tc/10003416746"

# İstatistik
curl "https://wrox-api.onrender.com/stats"</pre>
    </div>

    <div id="js" class="code-section">
<pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>const BASE = "https://wrox-api.onrender.com";

async function tcSorgu(tc) {{
  const res = await fetch(`${{BASE}}/tc/${{tc}}`);
  const data = await res.json();
  console.log(data);
}}

async function adSoyad(ad, soyad = "", il = "", ilce = "") {{
  const params = new URLSearchParams({{ ad, soyad, il, ilce }});
  const res = await fetch(`${{BASE}}/adsoyad?${{params}}`);
  console.log(await res.json());
}}

async function plaka(plaka) {{
  const res = await fetch(`${{BASE}}/plaka/${{plaka}}`);
  console.log(await res.json());
}}

async function gsmToTc(gsm) {{
  const res = await fetch(`${{BASE}}/gsmtc/${{gsm}}`);
  console.log(await res.json());
}}

async function tcToGsm(tc) {{
  const res = await fetch(`${{BASE}}/tcgsm/${{tc}}`);
  console.log(await res.json());
}}

tcSorgu("18445070762");</pre>
    </div>

    <div id="html" class="code-section">
<pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>&lt;!DOCTYPE html&gt;
&lt;html&gt;
&lt;body&gt;
  &lt;input id="tc" placeholder="TC"&gt;
  &lt;button onclick="sorgula()"&gt;Sorgula&lt;/button&gt;
  &lt;pre id="sonuc"&gt;&lt;/pre&gt;

  &lt;script&gt;
    async function sorgula() {{
      const tc = document.getElementById("tc").value;
      const res = await fetch(`https://wrox-api.onrender.com/tc/${{tc}}`);
      const data = await res.json();
      document.getElementById("sonuc").textContent = JSON.stringify(data, null, 2);
    }}
  &lt;/script&gt;
&lt;/body&gt;
&lt;/html&gt;</pre>
    </div>

    <div id="bot" class="code-section">
<pre><button class="copy-btn" onclick="copyCode(this)">Kopyala</button>import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

API = "https://wrox-api.onrender.com"
TOKEN = "BOT_TOKEN_BURAYA"

async def tc_sorgu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tc = update.message.text.strip()
    r = requests.get(f"{{API}}/tc/{{tc}}", timeout=20).json()
    if r.get("durum") == "ok":
        s = r["sonuc"]
        m = s.get("mernis")
        text = f"👤 TC: {{tc}}\\n📂 Kaynak: {{r['kaynak']}}"
        if m:
            text += f"\\nAd Soyad: {{m['ad']}} {{m['soyad']}}\\nİl: {{m['il']}} / {{m['ilce']}}"
        await update.message.reply_text(text)
    else:
        await update.message.reply_text("❌ Kayıt yok")

async def adsoyad_sorgu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    args = ctx.args
    if not args:
        await update.message.reply_text("Kullanım: /adsoyad Ahmet Yılmaz Adana")
        return
    ad = args[0]
    soyad = args[1] if len(args) > 1 else ""
    il = args[2] if len(args) > 2 else ""
    r = requests.get(f"{{API}}/adsoyad", params={{"ad": ad, "soyad": soyad, "il": il}}, timeout=20).json()
    await update.message.reply_text(str(r)[:4000])

app = Application.builder().token(TOKEN).build()
app.add_handler(CommandHandler("tc", tc_sorgu))
app.add_handler(CommandHandler("adsoyad", adsoyad_sorgu))
app.run_polling()</pre>
    </div>
  </details>

</div>

<script>
async function test(path) {{
  const box = event.target.closest(".card").querySelector(".res-box");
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

function showTab(id, btn) {{
  document.querySelectorAll(".code-section").forEach(el => el.classList.remove("active"));
  document.getElementById(id).classList.add("active");
  document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
  btn.classList.add("active");
}}
</script>
</body>
</html>"""

@app.route("/")
def home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p><a href='/docs' style='color:#4ade80'>/docs</a></p></body>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
