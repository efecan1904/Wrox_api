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

# ---------- ENDPOINTLER (KEY KORUMASI YOK) ----------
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
    mahalle = request.args.get("mahalle", "").strip().upper()
    cadde = request.args.get("cadde", "").strip().upper()
    cinsiyet = request.args.get("cinsiyet", "").strip().upper()
    limit = min(int(request.args.get("limit", 20)), 100)
    offset = int(request.args.get("offset", 0))
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400

    sql_m = "SELECT * FROM mernis WHERE 1=1"
    pm = []
    if ad: sql_m += " AND UPPER(ad) LIKE ?"; pm.append(f"%{ad}%")
    if soyad: sql_m += " AND UPPER(soyad) LIKE ?"; pm.append(f"%{soyad}%")
    if il: sql_m += " AND UPPER(il) LIKE ?"; pm.append(f"%{il}%")
    if ilce: sql_m += " AND UPPER(ilce) LIKE ?"; pm.append(f"%{ilce}%")
    if mahalle: sql_m += " AND UPPER(mahalle) LIKE ?"; pm.append(f"%{mahalle}%")
    if cadde: sql_m += " AND UPPER(cadde) LIKE ?"; pm.append(f"%{cadde}%")
    if cinsiyet: sql_m += " AND UPPER(cinsiyet) = ?"; pm.append(cinsiyet)
    sql_m += f" LIMIT {limit} OFFSET {offset}"
    m_res = query_db(sql_m, pm)

    base = f"%{ad or soyad}%"
    ptc = [base]
    sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: sql_tc += " AND UPPER(adsoyad) LIKE ?"; ptc.append(f"%{soyad}%")
    if il: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{il}%")
    if ilce: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{ilce}%")
    sql_tc += f" LIMIT {limit} OFFSET {offset}"
    tc_res = query_db(sql_tc, ptc)

    sql_tn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    ptn = [f"%{ad or soyad}%"]
    if soyad: sql_tn += " AND UPPER(soyad) LIKE ?"; ptn.append(f"%{soyad}%")
    if il: sql_tn += " AND UPPER(il) LIKE ?"; ptn.append(f"%{il}%")
    if ilce: sql_tn += " AND UPPER(ilce) LIKE ?"; ptn.append(f"%{ilce}%")
    sql_tn += f" LIMIT {limit} OFFSET {offset}"
    tn_res = query_db(sql_tn, ptn)

    sonuc = [{"kaynak": "2015mernis", **r} for r in m_res] + \
            [{"kaynak": "turknet", **r} for r in tn_res] + \
            [{"kaynak": "tc", **r} for r in tc_res]

    if sonuc: return jsonify({"durum": "ok", "toplam": len(sonuc), "limit": limit, "offset": offset, "sonuc": sonuc})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/turknet/adsoyad")
def ep_turknet_adsoyad():
    ad = request.args.get("ad", "").strip().upper()
    soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper()
    ilce = request.args.get("ilce", "").strip().upper()
    limit = min(int(request.args.get("limit", 20)), 100)
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400
    sql = "SELECT * FROM turknet WHERE 1=1"
    params = []
    if ad: sql += " AND UPPER(ad) LIKE ?"; params.append(f"%{ad}%")
    if soyad: sql += " AND UPPER(soyad) LIKE ?"; params.append(f"%{soyad}%")
    if il: sql += " AND UPPER(il) LIKE ?"; params.append(f"%{il}%")
    if ilce: sql += " AND UPPER(ilce) LIKE ?"; params.append(f"%{ilce}%")
    sql += f" LIMIT {limit}"
    res = query_db(sql, params)
    if res: return jsonify({"durum": "ok", "kaynak": "turknet", "toplam": len(res), "sonuc": res})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/telekom/adsoyad")
def ep_telekom_adsoyad():
    ad = request.args.get("ad", "").strip().upper()
    il = request.args.get("il", "").strip().upper()
    limit = min(int(request.args.get("limit", 20)), 100)
    if not ad: return jsonify({"hata": "ad gerekli"}), 400
    sql = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"
    params = [f"%{ad}%"]
    if il: sql += " AND UPPER(adres) LIKE ?"; params.append(f"%{il}%")
    sql += f" LIMIT {limit}"
    res = query_db(sql, params)
    if res: return jsonify({"durum": "ok", "kaynak": "telekom", "toplam": len(res), "sonuc": res})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    conn.close()
    return jsonify(stats)

@app.route("/health")
def ep_health():
    return jsonify({"durum": "ok", "mesaj": "WROX API çalışıyor"})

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

    def stat_card(name, count):
        return f'<div class="stat"><b>{count:,}</b><small>{name}</small></div>'

    def card(title, desc, endpoint, full_url, inputs, btn_call):
        inp_html = "".join([f'<input id="{i[0]}" placeholder="{i[1]}" value="{i[2]}">' for i in inputs])
        return f'''
        <div class="card">
          <h2>{title}</h2>
          <div class="desc">{desc}</div>
          <div class="url-box">
            <span class="ep">{endpoint}</span>
            <a class="full-url" href="{full_url}" target="_blank">{full_url}</a>
          </div>
          <div class="test-box">{inp_html}<button onclick="{btn_call}">Test Et</button></div>
          <div class="res-box"></div>
        </div>'''

    cards = ""
    cards += card("🔍 TC Sorgu (Birleşik)", "TC ile Mernis, TürkNet, TC Bilgi ve GSM bilgilerini getirir.", "GET /tc/&lt;TC&gt;", "https://wrox-api.onrender.com/tc/18445070762", [("tcIn","TC","18445070762")], "test('/tc/'+tcIn.value)")
    cards += card("👤 Ad Soyad + İl / İlçe Sorgu", "Tüm kaynaklarda ad, soyad, il, ilçe, mahalle, cadde, cinsiyet filtresi ve limit/offset destekli arama.", "GET /adsoyad?ad=&amp;soyad=&amp;il=&amp;ilce=&amp;mahalle=&amp;cadde=&amp;cinsiyet=&amp;limit=&amp;offset=", "https://wrox-api.onrender.com/adsoyad?ad=ahmet&soyad=aydoğdu&il=adana", [("adIn","Ad","ahmet"),("soyadIn","Soyad","aydoğdu"),("ilIn","İl","adana")], "test('/adsoyad?ad='+encodeURIComponent(adIn.value)+'&soyad='+encodeURIComponent(soyadIn.value)+'&il='+encodeURIComponent(ilIn.value))")
    cards += card("🚗 Plaka Sorgu", "Plaka kodundan araç/kişi bilgisini getirir.", "GET /plaka/&lt;PLAKA&gt;", "https://wrox-api.onrender.com/plaka/34KG4978", [("plakaIn","Plaka","34KG4978")], "test('/plaka/'+plakaIn.value)")
    cards += card("📱 GSM → TC Sorgu", "Telefon numarasından TC kimlik numarasını bulur.", "GET /gsmtc/&lt;GSM&gt;", "https://wrox-api.onrender.com/gsmtc/5327151653", [("gsmIn","GSM","5327151653")], "test('/gsmtc/'+gsmIn.value)")
    cards += card("📞 TC → GSM Sorgu", "TC'den kayıtlı tüm GSM numaralarını getirir.", "GET /tcgsm/&lt;TC&gt;", "https://wrox-api.onrender.com/tcgsm/18445070762", [("tcgsmIn","TC","18445070762")], "test('/tcgsm/'+tcgsmIn.value)")
    cards += card("📂 2015 Mernis (TC)", "Sadece 2015 Mernis kaydını döner.", "GET /2015mernis/tc/&lt;TC&gt;", "https://wrox-api.onrender.com/2015mernis/tc/18445070762", [("mIn","TC","18445070762")], "test('/2015mernis/tc/'+mIn.value)")
    cards += card("🌐 TürkNet (TC)", "TürkNet abonelik kaydını döner.", "GET /turknet/tc/&lt;TC&gt;", "https://wrox-api.onrender.com/turknet/tc/10003416746", [("tnIn","TC","10003416746")], "test('/turknet/tc/'+tnIn.value)")
    cards += card("📞 Telekom (Ad Soyad)", "Telekom kayıtlarında isimle arama.", "GET /telekom/adsoyad?ad=&amp;il=", "https://wrox-api.onrender.com/telekom/adsoyad?ad=cem", [("telIn","Ad","cem")], "test('/telekom/adsoyad?ad='+encodeURIComponent(telIn.value))")
    cards += card("📍 IP Sorgu", "İsteği yapanın dış IP adresini döner.", "GET /ip", "https://wrox-api.onrender.com/ip", [], "test('/ip')")
    cards += card("📊 İstatistik", "Veritabanındaki kayıt sayılarını döner.", "GET /stats", "https://wrox-api.onrender.com/stats", [], "test('/stats')")
    cards += card("❤️ Sağlık Kontrolü", "API'nin çalışıp çalışmadığını kontrol eder.", "GET /health", "https://wrox-api.onrender.com/health", [], "test('/health')")

    codes = f'''
    <div class="code-card">
      <div class="code-head"><h3>🐍 Python requests Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>import requests
BASE = "https://wrox-api.onrender.com"

print(requests.get(f"{{BASE}}/tc/18445070762").json())
print(requests.get(f"{{BASE}}/adsoyad", params={{"ad":"ahmet","il":"adana"}}).json())
print(requests.get(f"{{BASE}}/plaka/34KG4978").json())
print(requests.get(f"{{BASE}}/gsmtc/5327151653").json())
print(requests.get(f"{{BASE}}/tcgsm/18445070762").json())
print(requests.get(f"{{BASE}}/stats").json())</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>💻 cURL Örnekleri</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>curl "https://wrox-api.onrender.com/tc/18445070762"
curl "https://wrox-api.onrender.com/adsoyad?ad=ahmet&il=adana"
curl "https://wrox-api.onrender.com/plaka/34KG4978"
curl "https://wrox-api.onrender.com/gsmtc/5327151653"
curl "https://wrox-api.onrender.com/tcgsm/18445070762"
curl "https://wrox-api.onrender.com/stats"</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>⚡ JavaScript (fetch) Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>const BASE = "https://wrox-api.onrender.com";

async function tcSorgu(tc) {{
  const r = await fetch(`${{BASE}}/tc/${{tc}}`);
  console.log(await r.json());
}}

async function plaka(plaka) {{
  const r = await fetch(`${{BASE}}/plaka/${{plaka}}`);
  console.log(await r.json());
}}</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>🌐 HTML Form Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>&lt;!DOCTYPE html&gt;
&lt;html&gt;
&lt;body&gt;
  &lt;input id="tc" placeholder="TC"&gt;
  &lt;button onclick="sorgula()"&gt;Sorgula&lt;/button&gt;
  &lt;pre id="sonuc"&gt;&lt;/pre&gt;
  &lt;script&gt;
    async function sorgula() {{
      const tc = document.getElementById("tc").value;
      const res = await fetch("https://wrox-api.onrender.com/tc/" + tc);
      document.getElementById("sonuc").textContent = JSON.stringify(await res.json(), null, 2);
    }}
  &lt;/script&gt;
&lt;/body&gt;
&lt;/html&gt;</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>🤖 Telegram Bot Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>import requests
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
        text = f"TC: {{tc}} | Kaynak: {{r['kaynak']}}"
        if m: text += f"\\n{{m['ad']}} {{m['soyad']}} - {{m['il']}}/{{m['ilce']}}"
        await update.message.reply_text(text)
    else:
        await update.message.reply_text("Kayıt yok")

app = Application.builder().token(TOKEN).build()
app.add_handler(CommandHandler("tc", tc_sorgu))
app.run_polling()</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>📱 Flutter (Dart) Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>import 'dart:convert';
import 'package:http/http.dart' as http;

Future&lt;void&gt; tcSorgu(String tc) async {{
  final url = Uri.parse('https://wrox-api.onrender.com/tc/$tc');
  final res = await http.get(url);
  print(jsonDecode(res.body));
}}</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>🐘 PHP Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>&lt;?php
$tc = "18445070762";
$res = file_get_contents("https://wrox-api.onrender.com/tc/$tc");
echo $res;
?&gt;</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>🟢 Node.js Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>const fetch = require('node-fetch');
const BASE = "https://wrox-api.onrender.com";

(async () => {{
  const r = await fetch(`${{BASE}}/tc/18445070762`);
  console.log(await r.json());
}})();</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>🐹 Go Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>package main
import (
  "fmt"
  "io"
  "net/http"
)
func main() {{
  res, _ := http.Get("https://wrox-api.onrender.com/tc/18445070762")
  body, _ := io.ReadAll(res.Body)
  fmt.Println(string(body))
}}</pre>
    </div>

    <div class="code-card">
      <div class="code-head"><h3>☕ Java Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>import java.net.http.*;
import java.net.URI;

public class Main {{
  public static void main(String[] args) throws Exception {{
    var client = HttpClient.newHttpClient();
    var req = HttpRequest.newBuilder()
      .uri(URI.create("https://wrox-api.onrender.com/tc/18445070762"))
      .build();
    var res = client.send(req, HttpResponse.BodyHandlers.ofString());
    System.out.println(res.body());
  }}
}}</pre>
    </div>
    '''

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
.url-box{{display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap}}
.ep{{display:inline-block;background:#111;border:1px solid #222;color:#4ade80;font-family:monospace;font-size:12px;padding:6px 10px;border-radius:6px;word-break:break-all}}
.full-url{{display:block;color:#60a5fa;font-family:monospace;font-size:11px;text-decoration:none;margin-top:4px;word-break:break-all}}
.full-url:hover{{text-decoration:underline}}
.test-box{{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}}
.test-box input{{flex:1;min-width:160px;padding:10px 12px;border-radius:8px;border:1px solid #222;background:#000;color:#fff;font-size:13px;outline:none}}
.test-box input:focus{{border-color:#444}}
.test-box button{{padding:10px 16px;border-radius:8px;border:none;background:#fff;color:#000;font-weight:700;font-size:13px;cursor:pointer}}
.test-box button:active{{transform:scale(.97)}}
.res-box{{margin-top:10px;padding:12px;border-radius:8px;background:#000;border:1px solid #1a1a1a;font-family:monospace;font-size:11px;color:#aaa;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto;display:none}}
.res-box.show{{display:block}}
.code-card{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:14px;padding:16px;margin-bottom:14px}}
.code-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}}
.code-head h3{{font-size:14px;font-weight:700}}
.copy-btn{{background:#161616;border:1px solid #2a2a2a;color:#aaa;font-size:11px;padding:5px 12px;border-radius:6px;cursor:pointer}}
.copy-btn:active{{color:#fff}}
pre{{background:#000;border:1px solid #1a1a1a;border-radius:10px;padding:14px;font-family:monospace;font-size:11px;color:#bbb;overflow-x:auto;white-space:pre-wrap;word-break:break-word;max-height:300px}}
</style>
</head>
<body>
<div class="top"><h1>WROX API</h1><span>DOKÜMANTASYON & TEST</span></div>
<div class="wrap">
  <div class="stats">
    {stat_card("Plaka", stats.get("plaka",0))}
    {stat_card("TC Bilgi", stats.get("tc",0))}
    {stat_card("GSM → TC", stats.get("gsm_tc",0))}
    {stat_card("2015 Mernis", stats.get("mernis",0))}
    {stat_card("TürkNet", stats.get("turknet",0))}
    {stat_card("Telekom", stats.get("telekom",0))}
  </div>
  {cards}
  {codes}
</div>
<script>
async function test(path) {{
  const box = event.target.closest(".card").querySelector(".res-box");
  box.classList.add("show");
  box.textContent = "⏳ Sorgulanıyor...";
  try {{
    const res = await fetch(path);
    box.textContent = JSON.stringify(await res.json(), null, 2);
  }} catch (e) {{
    box.textContent = "❌ " + e.message;
  }}
}}

function copyCode(btn) {{
  const pre = btn.closest(".code-card").querySelector("pre");
  navigator.clipboard.writeText(pre.innerText).then(() => {{
    btn.textContent = "Kopyalandı ✓";
    setTimeout(() => btn.textContent = "Kopyala", 1500);
  }});
}}
</script>
</body>
</html>"""

@app.route("/")
def home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p><a href='/docs' style='color:#4ade80'>/docs</a></p></body>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
