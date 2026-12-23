import os, re, sqlite3, json, zipfile, threading, time, requests, io, hashlib, ssl, socket, logging
from datetime import datetime
from flask import Flask, jsonify, request
from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatMember
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes, ConversationHandler
)

logging.basicConfig(level=logging.INFO)
app = Flask(__name__)

DB_PATH = "wrox_api.db"
BOT_DB_PATH = "bot.db"
PLAKA_FILE = "Newton_Plaka_Data.txt"
TC_FILE = "150k data tc ad soyad adres.txt"
TELEKOM_FILE = "Turk_Telekom_Data_NewtonCheck.txt"
MERNS_ZIP = "2015mernisdata.zip"
TURKNET_ZIP = "Türknetdata.zip"

TELEGRAM_USERNAME = "exercan"
BOT_TOKEN = "9082687657:AAE_2U4Qj8ZDOnSmsZ4BwaFhciPnMIMM7oQ"
ADMIN_IDS = {9018995687}
API_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEB_URL", "https://wrox-api.onrender.com")

# ---------- VERİTABANI ----------
def read_file_smart(path):
    with open(path, "rb") as f: raw = f.read()
    for enc in ("utf-8", "utf-8-sig", "iso-8859-9", "latin-1", "utf-16"):
        try: return raw.decode(enc)
        except: continue
    return raw.decode("utf-8", errors="ignore")

def init_db():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS plaka (plaka TEXT PRIMARY KEY, isim TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS tc (tc TEXT PRIMARY KEY, adsoyad TEXT, adres TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS gsm_tc (gsm TEXT PRIMARY KEY, tc TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_gsm_tc ON gsm_tc(tc)")
    c.execute("CREATE TABLE IF NOT EXISTS telekom (id INTEGER PRIMARY KEY, adsoyad TEXT, telefon TEXT, adres TEXT)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_telekom_ad ON telekom(adsoyad)")
    c.execute("""CREATE TABLE IF NOT EXISTS mernis (
        tc TEXT PRIMARY KEY, ad TEXT, soyad TEXT, anne TEXT, baba TEXT,
        dogum_yeri TEXT, dogum_tarihi TEXT, cinsiyet TEXT,
        il TEXT, ilce TEXT, mahalle TEXT, cadde TEXT, kapi TEXT, daire TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_ad ON mernis(ad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_soyad ON mernis(soyad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_mernis_il ON mernis(il)")
    c.execute("""CREATE TABLE IF NOT EXISTS turknet (
        tc TEXT PRIMARY KEY, ad TEXT, soyad TEXT, unvan TEXT, anne TEXT, baba TEXT,
        dogum_yeri TEXT, dogum_tarihi TEXT, il TEXT, ilce TEXT, mahalle TEXT, cadde TEXT,
        gsm TEXT, email TEXT, tarife TEXT, enlem TEXT, boylam TEXT, hizmet_no TEXT, aktif TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_ad ON turknet(ad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_soyad ON turknet(soyad)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_turknet_il ON turknet(il)")
    conn.commit()

    if os.path.exists(PLAKA_FILE) and c.execute("SELECT count(*) FROM plaka").fetchone()[0] == 0:
        pat = re.compile(r"VALUES\s*\(\s*\d+\s*,\s*'([^']*)'\s*,\s*'([^']*)'")
        rows = [(m.group(1).strip().upper(), m.group(2).strip()) for line in read_file_smart(PLAKA_FILE).splitlines() if (m := pat.search(line))]
        c.executemany("INSERT OR IGNORE INTO plaka VALUES (?,?)", rows); conn.commit()

    if os.path.exists(TC_FILE) and c.execute("SELECT count(*) FROM tc").fetchone()[0] == 0:
        tc_rows, gsm_rows = [], []
        for line in read_file_smart(TC_FILE).splitlines():
            line = line.strip()
            if not line or not line[0].isdigit(): continue
            tc = line[:11]
            if not tc.isdigit(): continue
            rest = line[11:].strip()
            nums = re.findall(r"\b(?:0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2})\b", rest)
            clean = [re.sub(r"\D", "", n) for n in nums]
            first_idx = rest.find(nums[0]) if nums else len(rest)
            adsoyad = rest[:first_idx].strip()
            adres = rest[first_idx:]
            for n in nums: adres = adres.replace(n, "", 1)
            adres = re.sub(r"\s+", " ", adres).strip()
            tc_rows.append((tc, adsoyad, adres))
            for n in clean:
                if len(n) == 10 and n.startswith("5"): gsm_rows.append((n, tc))
        c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
        c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows); conn.commit()

    if os.path.exists(TELEKOM_FILE) and c.execute("SELECT count(*) FROM telekom").fetchone()[0] == 0:
        tt_rows = []
        for line in read_file_smart(TELEKOM_FILE).splitlines():
            line = line.strip()
            if not line or "telekom" in line.lower(): continue
            nums = re.findall(r"\b(?:0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2})\b", line)
            if not nums: continue
            clean = [re.sub(r"\D", "", n) for n in nums]
            idx = line.find(nums[0]); adsoyad = line[:idx].strip()
            if not adsoyad: continue
            adres = line[idx + len(nums[0]):].strip()
            for n in nums[1:]: adres = adres.replace(n, "", 1).strip()
            tt_rows.append((adsoyad, ",".join(clean), re.sub(r"\s+", " ", adres)))
        c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows); conn.commit()

    if os.path.exists(MERNS_ZIP) and c.execute("SELECT count(*) FROM mernis").fetchone()[0] == 0:
        m_rows = []
        with zipfile.ZipFile(MERNS_ZIP) as z:
            for name in z.namelist():
                if name.endswith("/"): continue
                raw = z.read(name); data = None
                for enc in ("utf-8", "utf-16", "iso-8859-9", "latin-1"):
                    try: data = raw.decode(enc); break
                    except: continue
                if not data: continue
                for block in re.findall(r"\((.*?)\)", data, re.DOTALL):
                    nums = re.findall(r"\b(\d{11})\b", block)
                    if not nums: continue
                    tc = nums[0]; strs = re.findall(r"'([^']*)'", block)
                    if len(strs) < 12: continue
                    m_rows.append((tc, strs[0].strip(), strs[1].strip(), strs[2].strip(), strs[3].strip(),
                                   strs[4].strip(), strs[5].strip(), strs[6].strip(), strs[7].strip(), strs[8].strip(),
                                   strs[11].strip() if len(strs) > 11 else "",
                                   strs[12].strip() if len(strs) > 12 else "",
                                   strs[13].strip() if len(strs) > 13 else "",
                                   strs[14].strip() if len(strs) > 14 else ""))
                    if len(m_rows) >= 50000:
                        c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows); m_rows = []
        if m_rows: c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
        conn.commit()

    if os.path.exists(TURKNET_ZIP) and c.execute("SELECT count(*) FROM turknet").fetchone()[0] == 0:
        tn_rows = []
        with zipfile.ZipFile(TURKNET_ZIP) as z:
            for name in z.namelist():
                if not name.lower().endswith(".json"): continue
                try:
                    d = json.loads(z.read(name).decode("utf-8", errors="ignore"))
                    tc = str(d.get("TC_KIMLIK", "")).strip()
                    if not tc or tc in ("NULL", "<blank>"): continue
                    tn_rows.append((tc, d.get("AD",""), d.get("SOYAD",""), d.get("UNVAN",""),
                                    d.get("ABONE_ANA_ADI",""), d.get("ABONE_BABA_ADI",""),
                                    d.get("ABONE_DOGUM_YERI",""), d.get("ABONE_DOGUM_TARIHI",""),
                                    d.get("ABONE_ADRES_TESIS_IL",""), d.get("ABONE_ADRES_TESIS_ILCE",""),
                                    d.get("ABONE_ADRES_TESIS_MAHALLE",""), d.get("ABONE_ADRES_TESIS_CADDE",""),
                                    d.get("HAT_NO",""), d.get("KULLANICI_ADI",""), d.get("ABONE_TARIFE",""),
                                    d.get("ENLEM",""), d.get("BOYLAM",""), d.get("HIZMET_NO",""), str(d.get("IsActive",""))))
                except: continue
        c.executemany("INSERT OR IGNORE INTO turknet VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tn_rows); conn.commit()
    conn.close()

if not os.path.exists(DB_PATH): init_db()

def query_db(sql, params=()):
    conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row
    c = conn.cursor(); c.execute(sql, params)
    rows = [dict(r) for r in c.fetchall()]; conn.close(); return rows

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
    tc = re.sub(r"\D", "", tc); gsms = set()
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

def tc_valid(tc):
    tc = re.sub(r"\D", "", tc)
    if len(tc) != 11 or tc[0] == "0": return False
    digits = [int(d) for d in tc]
    if (sum(digits[0:9:2]) * 7 - sum(digits[1:8:2])) % 10 != digits[9]: return False
    return sum(digits[0:10]) % 10 == digits[10]

def iban_valid(iban):
    iban = re.sub(r"\s+", "", iban).upper()
    if len(iban) != 26 or not iban.startswith("TR"): return False
    r = iban[4:] + iban[:4]
    n = "".join(str(ord(c) - 55) if c.isalpha() else c for c in r)
    try: return int(n) % 97 == 1
    except: return False

# ---------- OSINT ----------
def ip_info(ip):
    try: return requests.get(f"http://ip-api.com/json/{ip}?fields=status,country,regionName,city,isp,org,as,query,lat,lon,timezone,proxy,hosting,mobile", timeout=10).json()
    except Exception as e: return {"hata": str(e)}

def dns_lookup(domain, rtype="A"):
    try:
        j = requests.get(f"https://dns.google/resolve?name={domain}&type={rtype}", timeout=10).json()
        return {"domain": domain, "type": rtype, "answers": [a.get("data") for a in j.get("Answer", [])]}
    except Exception as e: return {"hata": str(e)}

def dns_full(domain):
    return {"domain": domain, "dns": {rt: dns_lookup(domain, rt).get("answers", []) for rt in ("A","AAAA","MX","TXT","NS","SOA")}}

def whois_rdap(domain):
    try:
        r = requests.get(f"https://rdap.org/domain/{domain}", timeout=10)
        if r.status_code != 200: return {"hata": f"RDAP {r.status_code}"}
        j = r.json()
        return {"domain": j.get("ldhName"), "status": j.get("status"), "events": j.get("events", []),
                "nameservers": [ns.get("ldhName") for ns in j.get("nameservers", [])],
                "entities": [e.get("handle") for e in j.get("entities", [])]}
    except Exception as e: return {"hata": str(e)}

def domain_yas(domain):
    j = whois_rdap(domain)
    if "hata" in j: return j
    for ev in j.get("events", []):
        if ev.get("eventAction") == "registration":
            date = ev.get("eventDate", "")
            try:
                dt = datetime.fromisoformat(date.replace("Z", "+00:00"))
                return {"domain": domain, "kayit": date, "yas_yil": (datetime.now(dt.tzinfo) - dt).days // 365}
            except: return {"domain": domain, "kayit": date}
    return {"domain": domain, "kayit": "bulunamadı"}

def email_breach(email):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breachedaccount/{email}?truncateResponse=false", headers={"User-Agent":"WROX-OSINT"}, timeout=10)
        if r.status_code == 200: return r.json()
        if r.status_code == 404: return {"durum":"temiz","email":email,"breach":[]}
        return {"hata": f"HIBP {r.status_code}"}
    except Exception as e: return {"hata": str(e)}

def email_format(email):
    ok = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email))
    domain = email.split("@")[-1] if ok else ""
    return {"email": email, "format_gecerli": ok, "domain": domain, "mx": dns_lookup(domain, "MX") if ok else {"hata":"geçersiz"}}

def ssl_zincir(domain):
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert()
                return {"domain": domain, "subject": cert.get("subject"), "issuer": cert.get("issuer"),
                        "notBefore": cert.get("notBefore"), "notAfter": cert.get("notAfter"),
                        "serialNumber": cert.get("serialNumber"), "version": cert.get("version"),
                        "san": cert.get("subjectAltName")}
    except Exception as e: return {"hata": str(e)}

def http_metot(url):
    try:
        if not url.startswith(("http://","https://")): url = "https://"+url
        r = requests.options(url, timeout=10)
        return {"url": url, "allow": r.headers.get("Allow",""), "status": r.status_code}
    except Exception as e: return {"hata": str(e)}

def robots_txt(domain):
    try:
        r = requests.get(f"https://{domain}/robots.txt", timeout=10)
        return {"domain": domain, "robots": r.text[:2000]} if r.status_code == 200 else {"hata": f"HTTP {r.status_code}"}
    except Exception as e: return {"hata": str(e)}

def sitemap_xml(domain):
    try:
        r = requests.get(f"https://{domain}/sitemap.xml", timeout=10)
        if r.status_code != 200: return {"hata": f"HTTP {r.status_code}"}
        urls = re.findall(r"<loc>(.*?)</loc>", r.text)
        return {"domain": domain, "url_sayisi": len(urls), "url_listesi": urls[:100]}
    except Exception as e: return {"hata": str(e)}

def technology(domain):
    try:
        r = requests.get(f"https://{domain}", timeout=15, headers={"User-Agent":"WROX-OSINT/1.0"})
        t = r.text.lower(); tek = []
        if "wp-content" in t or "wp-includes" in t: tek.append("WordPress")
        if "shopify" in t: tek.append("Shopify")
        if "cloudflare" in t or "cf-ray" in str(r.headers).lower(): tek.append("Cloudflare")
        if "jquery" in t: tek.append("jQuery")
        if "bootstrap" in t: tek.append("Bootstrap")
        if "react" in t: tek.append("React")
        if "next.js" in t or "__next_data__" in t: tek.append("Next.js")
        if "laravel" in t: tek.append("Laravel")
        if "nginx" in r.headers.get("Server","").lower(): tek.append("Nginx")
        if "apache" in r.headers.get("Server","").lower(): tek.append("Apache")
        return {"domain": domain, "server": r.headers.get("Server",""), "teknolojiler": tek}
    except Exception as e: return {"hata": str(e)}

def social_meta(url):
    try:
        if not url.startswith(("http://","https://")): url = "https://"+url
        r = requests.get(url, timeout=15, headers={"User-Agent":"WROX-OSINT/1.0"})
        def meta(prop):
            m = re.search(r'<meta[^>]+(?:property|name)=["\']'+prop+r'["\'][^>]+content=["\'](.*?)["\']', r.text, re.I)
            return m.group(1) if m else ""
        return {"url": url, "og_title": meta("og:title"), "og_description": meta("og:description"),
                "og_image": meta("og:image"), "og_url": meta("og:url"),
                "twitter_card": meta("twitter:card"), "twitter_title": meta("twitter:title"),
                "twitter_description": meta("twitter:description")}
    except Exception as e: return {"hata": str(e)}

def wayback(domain):
    try:
        j = requests.get(f"http://web.archive.org/cdx/search/cdx?url={domain}/*&output=json&limit=5&collapse=urlkey", timeout=20).json()
        return {"domain": domain, "snapshot_ornek": j[1:6] if len(j)>1 else [], "bulunan": len(j)-1 if len(j)>0 else 0}
    except Exception as e: return {"hata": str(e)}

def reverse_whois(email):
    try:
        r = requests.get(f"https://rdap.org/entity/{email}", timeout=10)
        if r.status_code != 200: return {"hata":"RDAP entity bulunamadı"}
        j = r.json()
        return {"email": email, "entities": j.get("entities", []), "vcard": j.get("vcardArray", [])}
    except Exception as e: return {"hata": str(e)}

def gsm_operator(gsm):
    g = norm_gsm(gsm)
    if len(g) != 10: return {"hata":"GSM 10 haneli olmalı"}
    p3 = g[:3]
    turkcell = {"530","531","532","533","534","535","536","537","538","539","561"}
    vodafone = {"540","541","542","543","544","545","546","547","548","549"}
    tt = {"500","501","502","503","504","505","506","507","508","509","550","551","552","553","554","555","556","559"}
    op = "Turkcell" if p3 in turkcell else "Vodafone" if p3 in vodafone else "Türk Telekom" if p3 in tt else "Bilinmiyor"
    return {"gsm": g, "operator": op, "onek": p3}

def url_info(url):
    try:
        if not url.startswith(("http://","https://")): url = "https://"+url
        r = requests.get(url, timeout=15, headers={"User-Agent":"WROX-OSINT/1.0"})
        m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.I|re.S)
        desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', r.text, re.I)
        fav = re.search(r'<link[^>]+rel=["\'][^"\']*icon[^"\']*["\'][^>]+href=["\'](.*?)["\']', r.text, re.I)
        fav_url = ""
        if fav:
            fav_url = fav.group(1)
            if fav_url.startswith("//"): fav_url = "https:"+fav_url
            elif fav_url.startswith("/"): fav_url = url.rstrip("/")+fav_url
        return {"url": url, "status": r.status_code, "title": m.group(1).strip() if m else "",
                "description": desc.group(1).strip() if desc else "", "favicon": fav_url}
    except Exception as e: return {"hata": str(e)}

def subdomains_crtsh(domain):
    try:
        r = requests.get(f"https://crt.sh/?q=%25.{domain}&output=json", timeout=25)
        if r.status_code != 200: return {"hata": f"crt.sh {r.status_code}"}
        subs = set()
        for item in r.json():
            for name in item.get("name_value","").split("\n"):
                name = name.strip().lower()
                if name.endswith(domain) and "*" not in name: subs.add(name)
        return {"domain": domain, "toplam": len(subs), "subdomain": sorted(list(subs))[:100]}
    except Exception as e: return {"hata": str(e)}

def domain_breach(domain):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breaches?domain={domain}", headers={"User-Agent":"WROX-OSINT"}, timeout=15)
        return {"durum":"ok","domain":domain,"sizinti":r.json()} if r.status_code == 200 else {"hata": f"HIBP {r.status_code}"}
    except Exception as e: return {"hata": str(e)}

def photo_osint(file_bytes, filename):
    try:
        sha = hashlib.sha256(file_bytes).hexdigest()
        img = Image.open(io.BytesIO(file_bytes))
        exif = img._getexif()
        out = {"format": img.format, "size": list(img.size), "mode": img.mode, "sha256": sha, "filename": filename}
        data, gps = {}, {}
        if exif:
            for tag_id, value in exif.items():
                tag = TAGS.get(tag_id, tag_id)
                if tag == "GPSInfo":
                    for k, v in value.items(): gps[GPSTAGS.get(k, k)] = v
                else:
                    try:
                        if isinstance(value, (bytes, bytearray)): value = value.decode("utf-8","ignore")
                        data[str(tag)] = str(value)
                    except: pass
        if gps:
            lat, lat_ref = gps.get("GPSLatitude"), gps.get("GPSLatitudeRef")
            lon, lon_ref = gps.get("GPSLongitude"), gps.get("GPSLongitudeRef")
            if lat and lon:
                def to_dec(dms): return float(dms[0]) + float(dms[1])/60.0 + float(dms[2])/3600.0
                lat_v = to_dec(lat) * (-1 if lat_ref == "S" else 1)
                lon_v = to_dec(lon) * (-1 if lon_ref == "W" else 1)
                gps["lat"], gps["lon"] = round(lat_v, 6), round(lon_v, 6)
                gps["maps"] = f"https://www.google.com/maps?q={lat_v},{lon_v}"
        out["exif"] = data or "yok"; out["gps"] = gps or "yok"
        out["ters_arama_linkleri"] = {"google_lens":"https://lens.google.com/","yandex":"https://yandex.com/images/search?rpt=imageview","tineye":"https://tineye.com/"}
        return out
    except Exception as e: return {"hata": str(e)}

def abuse_check(ip):
    try:
        r = requests.get(f"https://api.abuseipdb.com/api/v2/check?ipAddress={ip}", headers={"Accept":"application/json"}, timeout=10)
        if r.status_code == 401: return {"hata":"AbuseIPDB API key gerekli"}
        return r.json()
    except Exception as e: return {"hata": str(e)}

# ---------- API ROUTELARI ----------
@app.route("/plaka/<plaka>")
def ep_plaka(plaka):
    res = query_db("SELECT * FROM plaka WHERE plaka=?", (plaka.strip().upper(),))
    return jsonify({"durum":"ok","sonuc":res[0]}) if res else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/tc/<tc>")
def ep_tc(tc):
    tc = re.sub(r"\D","",tc)
    m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    t = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    tn = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    gsm = find_gsms_by_tc(tc)
    if m or t or tn:
        return jsonify({"durum":"ok","kaynak":"2015mernis" if m else ("turknet" if tn else "tc"),
                        "sonuc":{"tc":tc,"mernis":m[0] if m else None,"turknet":tn[0] if tn else None,"tc_bilgi":t[0] if t else None,"gsm":gsm}})
    return jsonify({"hata":"Kayıt yok"}), 404

@app.route("/2015mernis/tc/<tc>")
def ep_mernis(tc):
    res = query_db("SELECT * FROM mernis WHERE tc=?", (re.sub(r"\D","",tc),))
    return jsonify({"durum":"ok","kaynak":"2015mernis","sonuc":res[0]}) if res else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/turknet/tc/<tc>")
def ep_tn(tc):
    res = query_db("SELECT * FROM turknet WHERE tc=?", (re.sub(r"\D","",tc),))
    return jsonify({"durum":"ok","kaynak":"turknet","sonuc":res[0]}) if res else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/gsmtc/<gsm>")
def ep_gsmtc(gsm):
    g = norm_gsm(gsm); tc = find_tc_by_gsm(g)
    if tc:
        m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
        tn = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
        t = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
        return jsonify({"durum":"ok","sonuc":{"gsm":g,"tc":tc,"mernis":m[0] if m else None,"turknet":tn[0] if tn else None,"tc_bilgi":t[0] if t else None}})
    return jsonify({"hata":"Kayıt yok"}), 404

@app.route("/tcgsm/<tc>")
def ep_tcgsm(tc):
    gsms = find_gsms_by_tc(tc)
    return jsonify({"durum":"ok","sonuc":{"tc":tc,"gsm":gsms}}) if gsms else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/adsoyad")
def ep_adsoyad():
    ad = request.args.get("ad","").strip().upper()
    soyad = request.args.get("soyad","").strip().upper()
    il = request.args.get("il","").strip().upper()
    ilce = request.args.get("ilce","").strip().upper()
    limit = min(int(request.args.get("limit",20)),100); offset = int(request.args.get("offset",0))
    if not ad and not soyad: return jsonify({"hata":"ad veya soyad gerekli"}), 400
    sql_m = "SELECT * FROM mernis WHERE 1=1"; pm = []
    if ad: sql_m += " AND UPPER(ad) LIKE ?"; pm.append(f"%{ad}%")
    if soyad: sql_m += " AND UPPER(soyad) LIKE ?"; pm.append(f"%{soyad}%")
    if il: sql_m += " AND UPPER(il) LIKE ?"; pm.append(f"%{il}%")
    if ilce: sql_m += " AND UPPER(ilce) LIKE ?"; pm.append(f"%{ilce}%")
    m_res = query_db(sql_m+f" LIMIT {limit} OFFSET {offset}", pm)
    ptc = [f"%{ad or soyad}%"]; sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: sql_tc += " AND UPPER(adsoyad) LIKE ?"; ptc.append(f"%{soyad}%")
    if il: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{il}%")
    t_res = query_db(sql_tc+f" LIMIT {limit} OFFSET {offset}", ptc)
    ptn = [f"%{ad or soyad}%"]; sql_tn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    if soyad: sql_tn += " AND UPPER(soyad) LIKE ?"; ptn.append(f"%{soyad}%")
    if il: sql_tn += " AND UPPER(il) LIKE ?"; ptn.append(f"%{il}%")
    tn_res = query_db(sql_tn+f" LIMIT {limit} OFFSET {offset}", ptn)
    sonuc = [{"kaynak":"2015mernis",**r} for r in m_res] + [{"kaynak":"turknet",**r} for r in tn_res] + [{"kaynak":"tc",**r} for r in t_res]
    return jsonify({"durum":"ok","toplam":len(sonuc),"sonuc":sonuc}) if sonuc else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/turknet/adsoyad")
def ep_tn_ad():
    ad = request.args.get("ad","").strip().upper(); soyad = request.args.get("soyad","").strip().upper()
    il = request.args.get("il","").strip().upper(); ilce = request.args.get("ilce","").strip().upper()
    if not ad and not soyad: return jsonify({"hata":"ad veya soyad gerekli"}), 400
    sql = "SELECT * FROM turknet WHERE 1=1"; p = []
    if ad: sql += " AND UPPER(ad) LIKE ?"; p.append(f"%{ad}%")
    if soyad: sql += " AND UPPER(soyad) LIKE ?"; p.append(f"%{soyad}%")
    if il: sql += " AND UPPER(il) LIKE ?"; p.append(f"%{il}%")
    if ilce: sql += " AND UPPER(ilce) LIKE ?"; p.append(f"%{ilce}%")
    res = query_db(sql+" LIMIT 20", p)
    return jsonify({"durum":"ok","kaynak":"turknet","toplam":len(res),"sonuc":res}) if res else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/telekom/adsoyad")
def ep_telekom_ad():
    ad = request.args.get("ad","").strip().upper(); il = request.args.get("il","").strip().upper()
    if not ad: return jsonify({"hata":"ad gerekli"}), 400
    sql = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"; p = [f"%{ad}%"]
    if il: sql += " AND UPPER(adres) LIKE ?"; p.append(f"%{il}%")
    res = query_db(sql+" LIMIT 20", p)
    return jsonify({"durum":"ok","kaynak":"telekom","toplam":len(res),"sonuc":res}) if res else (jsonify({"hata":"Kayıt yok"}), 404)

@app.route("/tc-dogrula/<tc>")
def ep_tcd(tc): return jsonify({"tc": re.sub(r"\D","",tc), "gecerli": tc_valid(tc)})

@app.route("/iban-dogrula/<iban>")
def ep_iband(iban): return jsonify({"iban": re.sub(r"\s+","",iban).upper(), "gecerli": iban_valid(iban)})

@app.route("/plaka-il/<il>")
def ep_plaka_il(il):
    il = re.sub(r"\D","",il)
    if len(il) == 1: il = "0"+il
    if len(il) != 2: return jsonify({"hata":"İl kodu 1-81"}), 400
    res = query_db("SELECT * FROM plaka WHERE plaka LIKE ? LIMIT 200", (f"{il}%",))
    return jsonify({"il_kodu": il, "toplam": len(res), "sonuc": res})

@app.route("/il-ilce/<il>")
def ep_il_ilce(il):
    il = il.strip().upper(); ilceler = set()
    for r in query_db("SELECT DISTINCT ilce FROM mernis WHERE UPPER(il)=?", (il,)):
        if r["ilce"]: ilceler.add(r["ilce"])
    for r in query_db("SELECT DISTINCT ilce FROM turknet WHERE UPPER(il)=?", (il,)):
        if r["ilce"]: ilceler.add(r["ilce"])
    return jsonify({"il": il, "ilce_sayisi": len(ilceler), "ilceler": sorted(list(ilceler))})

@app.route("/osint/ip/<ip>")
def ep_o_ip(ip): return jsonify({"durum":"ok","sonuc":ip_info(ip)})
@app.route("/osint/dns/<domain>")
def ep_o_dns(domain):
    rt = request.args.get("type","A").upper()
    if rt not in ("A","AAAA","MX","TXT","NS","CNAME","SOA"): rt = "A"
    return jsonify({"durum":"ok","sonuc":dns_lookup(domain, rt)})
@app.route("/osint/dns-full/<domain>")
def ep_o_dnsf(domain): return jsonify({"durum":"ok","sonuc":dns_full(domain)})
@app.route("/osint/whois/<domain>")
def ep_o_whois(domain): return jsonify({"durum":"ok","sonuc":whois_rdap(domain)})
@app.route("/osint/domain-yas/<domain>")
def ep_o_dyas(domain): return jsonify({"durum":"ok","sonuc":domain_yas(domain)})
@app.route("/osint/email/<email>")
def ep_o_email(email): return jsonify({"durum":"ok","sonuc":email_breach(email)})
@app.route("/osint/email-format/<email>")
def ep_o_efmt(email): return jsonify({"durum":"ok","sonuc":email_format(email)})
@app.route("/osint/photo", methods=["POST"])
def ep_o_photo():
    if "file" not in request.files: return jsonify({"hata":"Dosya yok"}), 400
    f = request.files["file"]
    if f.filename == "": return jsonify({"hata":"Boş dosya"}), 400
    return jsonify({"durum":"ok","sonuc":photo_osint(f.read(), f.filename)})
@app.route("/osint/gsm-tasiyici/<gsm>")
def ep_o_gsm(gsm): return jsonify({"durum":"ok","sonuc":gsm_operator(gsm)})
@app.route("/osint/url")
def ep_o_url():
    u = request.args.get("u","").strip()
    if not u: return jsonify({"hata":"u gerekli"}), 400
    return jsonify({"durum":"ok","sonuc":url_info(u)})
@app.route("/osint/cert/<domain>")
def ep_o_cert(domain): return jsonify({"durum":"ok","sonuc":ssl_zincir(domain)})
@app.route("/osint/subdomain/<domain>")
def ep_o_sub(domain): return jsonify({"durum":"ok","sonuc":subdomains_crtsh(domain)})
@app.route("/osint/domain-breach/<domain>")
def ep_o_dbr(domain): return jsonify({"durum":"ok","sonuc":domain_breach(domain)})
@app.route("/osint/abuse/<ip>")
def ep_o_abuse(ip): return jsonify({"durum":"ok","sonuc":abuse_check(ip)})
@app.route("/osint/http-metot/<path:url>")
def ep_o_http(url): return jsonify({"durum":"ok","sonuc":http_metot(url)})
@app.route("/osint/robots/<domain>")
def ep_o_rob(domain): return jsonify({"durum":"ok","sonuc":robots_txt(domain)})
@app.route("/osint/sitemap/<domain>")
def ep_o_sm(domain): return jsonify({"durum":"ok","sonuc":sitemap_xml(domain)})
@app.route("/osint/technology/<domain>")
def ep_o_tech(domain): return jsonify({"durum":"ok","sonuc":technology(domain)})
@app.route("/osint/social-meta")
def ep_o_soc():
    u = request.args.get("url","").strip()
    if not u: return jsonify({"hata":"url gerekli"}), 400
    return jsonify({"durum":"ok","sonuc":social_meta(u)})
@app.route("/osint/wayback/<domain>")
def ep_o_wb(domain): return jsonify({"durum":"ok","sonuc":wayback(domain)})
@app.route("/osint/reverse-whois/<email>")
def ep_o_rwho(email): return jsonify({"durum":"ok","sonuc":reverse_whois(email)})
@app.route("/osint/ip-bulk", methods=["POST"])
def ep_o_ipb():
    data = request.json or {}
    ipler = data.get("ipler", [])
    if not isinstance(ipler, list) or not ipler: return jsonify({"hata":"ipler gerekli"}), 400
    return jsonify({"durum":"ok","toplam":len(ipler[:50]),"sonuc":{ip: ip_info(ip) for ip in ipler[:50]}})

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ["plaka","tc","gsm_tc","telekom","mernis","turknet"]}
    conn.close(); return jsonify(stats)

@app.route("/health")
def ep_health(): return jsonify({"durum":"ok","mesaj":"WROX API çalışıyor"})

@app.route("/telegram")
def ep_tg():
    html = """<!DOCTYPE html><html><head><meta charset="UTF-8"><title>WROX Telegram</title>
<style>*{margin:0;padding:0;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}
body{background:#000;color:#fff;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px}
.box{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:20px;padding:32px;max-width:420px;width:100%;text-align:center}
.logo{font-size:28px;font-weight:900;letter-spacing:5px;background:linear-gradient(90deg,#00d4ff,#a855f7,#ec4899);-webkit-background-clip:text;-webkit-text-fill-color:transparent;margin-bottom:6px}
.sub{font-size:11px;color:#555;letter-spacing:2px;margin-bottom:26px}
.tg-btn{display:flex;align-items:center;justify-content:center;gap:10px;width:100%;padding:16px;border-radius:14px;background:linear-gradient(135deg,#229ED9,#1c7fb0);color:#fff;text-decoration:none;font-weight:800;font-size:15px;margin-bottom:12px}
</style></head><body><div class="box"><div class="logo">WROX</div><div class="sub">TELEGRAM İLETİŞİM</div>
<a class="tg-btn" href="https://t.me/TELEGRAM_USERNAME_BURAYA" target="_blank">✈️ @TELEGRAM_USERNAME_BURAYA ile DM Aç</a>
</div></body></html>"""
    return html.replace("TELEGRAM_USERNAME_BURAYA", TELEGRAM_USERNAME)

@app.route("/docs")
def ep_docs():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    try: stats = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ["plaka","tc","gsm_tc","telekom","mernis","turknet"]}
    except: stats = {}
    conn.close()
    cards = [
        ("🔍 TC Sorgu","TC ile birleşik tüm kayıtlar.","GET /tc/&lt;TC&gt;","/tc/18445070762"),
        ("👤 Ad Soyad + İl/İlçe","Filtreli arama.","GET /adsoyad?ad=&amp;il=","/adsoyad?ad=ahmet&il=adana"),
        ("🚗 Plaka","Plaka sorgu.","GET /plaka/&lt;PLAKA&gt;","/plaka/34KG4978"),
        ("📱 GSM → TC","Telefondan TC.","GET /gsmtc/&lt;GSM&gt;","/gsmtc/5327151653"),
        ("📞 TC → GSM","TC'den GSM.","GET /tcgsm/&lt;TC&gt;","/tcgsm/18445070762"),
        ("📂 2015 Mernis","Mernis kaydı.","GET /2015mernis/tc/&lt;TC&gt;","/2015mernis/tc/18445070762"),
        ("🌐 TürkNet","TürkNet kaydı.","GET /turknet/tc/&lt;TC&gt;","/turknet/tc/10003416746"),
        ("✅ TC Doğrula","TC doğrulama.","GET /tc-dogrula/&lt;TC&gt;","/tc-dogrula/18445070762"),
        ("✅ IBAN Doğrula","IBAN doğrulama.","GET /iban-dogrula/&lt;IBAN&gt;","/iban-dogrula/TR330006100519786457841326"),
        ("🌍 OSINT IP","IP bilgisi.","GET /osint/ip/&lt;IP&gt;","/osint/ip/8.8.8.8"),
        ("🔎 OSINT DNS","DNS kaydı.","GET /osint/dns/&lt;domain&gt;","/osint/dns/google.com"),
        ("📄 OSINT Whois","Whois/RDAP.","GET /osint/whois/&lt;domain&gt;","/osint/whois/google.com"),
        ("🔐 SSL","SSL sertifika.","GET /osint/cert/&lt;domain&gt;","/osint/cert/google.com"),
        ("🧭 Subdomain","CRT.sh subdomain.","GET /osint/subdomain/&lt;domain&gt;","/osint/subdomain/google.com"),
        ("🧠 Teknoloji","Teknoloji tespiti.","GET /osint/technology/&lt;domain&gt;","/osint/technology/google.com"),
        ("🕰 Wayback","Wayback snapshot.","GET /osint/wayback/&lt;domain&gt;","/osint/wayback/google.com"),
        ("✈️ Telegram","DM aç.","GET /telegram","/telegram"),
        ("📊 Stats","Kayıt sayıları.","GET /stats","/stats"),
    ]
    card_html = "".join(f"""<div class="card"><h2>{t}</h2><div class="desc">{d}</div>
    <span class="ep">{e}</span><a class="full-url" href="https://wrox-api.onrender.com{u}" target="_blank">https://wrox-api.onrender.com{u}</a>
    <div class="test-box"><button onclick="test('{u}')">Test Et</button></div><div class="res-box"></div></div>""" for t,d,e,u in cards)
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>WROX API</title>
<style>*{{margin:0;padding:0;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}}
body{{background:#000;color:#fff;line-height:1.6}}
.top{{position:sticky;top:0;background:#0a0a0a;border-bottom:1px solid #1a1a1a;padding:16px 20px;display:flex;justify-content:space-between;align-items:center}}
.top h1{{font-size:18px;letter-spacing:3px}} .top span{{font-size:11px;color:#666;background:#111;padding:4px 10px;border-radius:6px;border:1px solid #222}}
.wrap{{max-width:900px;margin:0 auto;padding:24px 16px 60px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:28px}}
.stat{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:12px;padding:14px;text-align:center}}
.stat b{{display:block;font-size:20px}} .stat small{{font-size:10px;color:#555;text-transform:uppercase}}
.card{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:14px;padding:20px;margin-bottom:16px}}
.card h2{{font-size:15px;margin-bottom:6px}} .desc{{font-size:13px;color:#888;margin-bottom:12px}}
.ep{{display:inline-block;background:#111;border:1px solid #222;color:#4ade80;font-family:monospace;font-size:12px;padding:6px 10px;border-radius:6px}}
.full-url{{display:block;color:#60a5fa;font-family:monospace;font-size:11px;margin:6px 0;word-break:break-all;text-decoration:none}}
.test-box{{display:flex;gap:8px;margin-top:10px}}
.test-box button{{padding:10px 16px;border-radius:8px;border:none;background:#fff;color:#000;font-weight:700;font-size:13px;cursor:pointer}}
.res-box{{margin-top:10px;padding:12px;border-radius:8px;background:#000;border:1px solid #1a1a1a;font-family:monospace;font-size:11px;color:#aaa;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto;display:none}}
.res-box.show{{display:block}}
pre{{background:#000;border:1px solid #1a1a1a;border-radius:10px;padding:14px;font-family:monospace;font-size:11px;color:#bbb;overflow-x:auto;white-space:pre-wrap;margin-bottom:14px}}
</style></head><body>
<div class="top"><h1>WROX API</h1><span>DOKÜMANTASYON</span></div>
<div class="wrap">
<div class="stats">
<div class="stat"><b>{stats.get("plaka",0):,}</b><small>Plaka</small></div>
<div class="stat"><b>{stats.get("tc",0):,}</b><small>TC Bilgi</small></div>
<div class="stat"><b>{stats.get("gsm_tc",0):,}</b><small>GSM → TC</small></div>
<div class="stat"><b>{stats.get("mernis",0):,}</b><small>2015 Mernis</small></div>
<div class="stat"><b>{stats.get("turknet",0):,}</b><small>TürkNet</small></div>
<div class="stat"><b>{stats.get("telekom",0):,}</b><small>Telekom</small></div>
</div>
{card_html}
<pre>🐍 Python requests Örneği:
import requests
BASE = "https://wrox-api.onrender.com"

print(requests.get(f"{{BASE}}/tc/18445070762").json())
print(requests.get(f"{{BASE}}/adsoyad", params={{"ad":"ahmet","il":"adana"}}).json())
print(requests.get(f"{{BASE}}/plaka/34KG4978").json())
print(requests.get(f"{{BASE}}/osint/ip/8.8.8.8").json())</pre>

<pre>💻 cURL Örnekleri:
curl "https://wrox-api.onrender.com/tc/18445070762"
curl "https://wrox-api.onrender.com/adsoyad?ad=ahmet&il=adana"
curl "https://wrox-api.onrender.com/plaka/34KG4978"
curl "https://wrox-api.onrender.com/osint/ip/8.8.8.8"</pre>

<pre>⚡ JavaScript (fetch) Örneği:
const BASE = "https://wrox-api.onrender.com";
const r = await fetch(`${{BASE}}/tc/18445070762`);
console.log(await r.json());</pre>

<pre>🌐 HTML Form Örneği:
&lt;!DOCTYPE html&gt;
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

<pre>🤖 Telegram Bot Örneği:
import requests
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

API = "https://wrox-api.onrender.com"
TOKEN = "BOT_TOKEN_BURAYA"

async def tc_sorgu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tc = update.message.text.strip()
    r = requests.get(f"{{API}}/tc/{{tc}}", timeout=20).json()
    if r.get("durum") == "ok":
        await update.message.reply_text(str(r)[:4000])
    else:
        await update.message.reply_text("Kayıt yok")

app = Application.builder().token(TOKEN).build()
app.add_handler(CommandHandler("tc", tc_sorgu))
app.run_polling()</pre>
</div>
<script>
async function test(path) {{
  const box = event.target.closest(".card").querySelector(".res-box");
  box.classList.add("show"); box.textContent = "⏳ Sorgulanıyor...";
  try {{
    const res = await fetch(path);
    box.textContent = JSON.stringify(await res.json(), null, 2);
  }} catch (e) {{ box.textContent = "❌ " + e.message; }}
}}
</script></body></html>"""

@app.route("/")
def ep_home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p><a href='/docs' style='color:#4ade80'>/docs</a> | <a href='/telegram' style='color:#229ED9'>/telegram</a></p></body>"

# ---------- BOT ----------
def bdb():
    conn = sqlite3.connect(BOT_DB_PATH); conn.row_factory = sqlite3.Row; return conn

def init_bot():
    c = bdb().cursor()
    c.execute("CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, username TEXT, first_name TEXT, joined TEXT, banned INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS admins (uid INTEGER PRIMARY KEY)")
    c.execute("CREATE TABLE IF NOT EXISTS channels (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT, title TEXT, link TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS stats (tip TEXT PRIMARY KEY, count INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS history (uid INTEGER, tip TEXT, deger TEXT, ts TEXT)")
    for aid in ADMIN_IDS: c.execute("INSERT OR IGNORE INTO admins VALUES (?)", (aid,))
    c.connection.commit(); c.connection.close()

init_bot()

def b_is_admin(uid):
    c = bdb().cursor(); c.execute("SELECT 1 FROM admins WHERE uid=?", (uid,))
    r = c.fetchone() is not None; c.connection.close(); return r

def b_is_banned(uid):
    c = bdb().cursor(); c.execute("SELECT banned FROM users WHERE uid=?", (uid,))
    r = c.fetchone(); c.connection.close(); return r and r["banned"] == 1

def b_register(u):
    c = bdb().cursor()
    c.execute("INSERT OR IGNORE INTO users (uid, username, first_name, joined) VALUES (?,?,?,?)",
              (u.id, u.username or "", u.first_name or "", datetime.now().isoformat()))
    c.execute("UPDATE users SET username=?, first_name=? WHERE uid=?", (u.username or "", u.first_name or "", u.id))
    c.connection.commit(); c.connection.close()

def b_bump(tip):
    c = bdb().cursor()
    c.execute("INSERT INTO stats (tip, count) VALUES (?,1) ON CONFLICT(tip) DO UPDATE SET count=count+1", (tip,))
    c.connection.commit(); c.connection.close()

def b_history(uid, tip, deger):
    c = bdb().cursor()
    c.execute("INSERT INTO history VALUES (?,?,?,?)", (uid, tip, deger, datetime.now().isoformat()))
    c.connection.commit(); c.connection.close()

def b_stats():
    c = bdb().cursor(); c.execute("SELECT tip, count FROM stats")
    out = {r["tip"]: r["count"] for r in c.fetchall()}; c.connection.close(); return out

def b_count_users():
    c = bdb().cursor(); c.execute("SELECT count(*) FROM users"); n = c.fetchone()[0]; c.connection.close(); return n

def b_count_banned():
    c = bdb().cursor(); c.execute("SELECT count(*) FROM users WHERE banned=1"); n = c.fetchone()[0]; c.connection.close(); return n

def b_channels():
    c = bdb().cursor(); c.execute("SELECT * FROM channels")
    rows = c.fetchall(); c.connection.close(); return rows

def api_get(path, params=None):
    try:
        r = requests.get(f"{API_URL}{path}", params=params or {}, timeout=25)
        if r.status_code == 404: return {"hata": "Kayıt yok"}
        r.raise_for_status(); return r.json()
    except Exception as e: return {"hata": str(e)}

def b_fmt(data):
    if isinstance(data, dict) and "hata" in data: return f"❌ {data['hata']}"
    if not data: return "❌ Kayıt yok"
    lines = []
    def walk(o, p=""):
        if isinstance(o, dict):
            for k, v in o.items(): walk(v, f"{p}{k}: ")
        elif isinstance(o, list):
            for i, x in enumerate(o): walk(x, f"{p}[{i}] ")
        else: lines.append(f"• {p}{o}")
    walk(data); return "\n".join(lines[:60])

async def b_check_channels(ctx, uid):
    chs = b_channels()
    if not chs: return True
    for ch in chs:
        try:
            m = await ctx.bot.get_chat_member(ch["chat_id"], uid)
            if m.status not in (ChatMember.MEMBER, ChatMember.ADMINISTRATOR, ChatMember.OWNER): return False
        except: return False
    return True

async def b_ask_join(update, ctx):
    chs = b_channels()
    kb = [[InlineKeyboardButton(ch["title"], url=ch["link"])] for ch in chs]
    kb.append([InlineKeyboardButton("✅ Katıldım", callback_data="check_join")])
    t = update.callback_query.message if update.callback_query else update.message
    await t.reply_text("⚠️ Kanallara katıl:", reply_markup=InlineKeyboardMarkup(kb))

def b_main_menu(uid):
    kb = [
        [InlineKeyboardButton("🔍 TC Sorgu", callback_data="q_tc"), InlineKeyboardButton("👤 Ad Soyad", callback_data="q_adsoyad")],
        [InlineKeyboardButton("🚗 Plaka", callback_data="q_plaka"), InlineKeyboardButton("📱 GSM → TC", callback_data="q_gsmtc")],
        [InlineKeyboardButton("📞 TC → GSM", callback_data="q_tcgsm"), InlineKeyboardButton("📂 Mernis", callback_data="q_mernis")],
        [InlineKeyboardButton("🌐 TürkNet", callback_data="q_turknet"), InlineKeyboardButton("✅ TC Doğrula", callback_data="q_tcdogrula")],
        [InlineKeyboardButton("🛡 OSINT", callback_data="osint_menu"), InlineKeyboardButton("🕘 Geçmiş", callback_data="history")],
        [InlineKeyboardButton("🌐 Sitem", url=API_URL), InlineKeyboardButton("✈️ İletişim", url=f"https://t.me/{TELEGRAM_USERNAME}")],
    ]
    if b_is_admin(uid): kb.append([InlineKeyboardButton("🛠 Admin Panel", callback_data="admin")])
    return InlineKeyboardMarkup(kb)

def b_admin_menu():
    kb = [
        [InlineKeyboardButton("📊 İstatistik", callback_data="adm_stats"), InlineKeyboardButton("👥 Kullanıcılar", callback_data="adm_users")],
        [InlineKeyboardButton("🚫 Banla", callback_data="adm_ban"), InlineKeyboardButton("✅ Ban Kaldır", callback_data="adm_unban")],
        [InlineKeyboardButton("👑 Admin Ekle", callback_data="adm_addadmin"), InlineKeyboardButton("❌ Admin Çıkar", callback_data="adm_deladmin")],
        [InlineKeyboardButton("📢 Duyuru", callback_data="adm_broadcast"), InlineKeyboardButton("📌 Kanal Ekle", callback_data="adm_addch")],
        [InlineKeyboardButton("🗑 Kanal Sil", callback_data="adm_delch"), InlineKeyboardButton("📋 Kanallar", callback_data="adm_listch")],
        [InlineKeyboardButton("⬅️ Menü", callback_data="menu")],
    ]
    return InlineKeyboardMarkup(kb)

def b_osint_menu():
    kb = [
        [InlineKeyboardButton("🌍 IP", callback_data="os_ip"), InlineKeyboardButton("🔎 DNS", callback_data="os_dns")],
        [InlineKeyboardButton("📄 Whois", callback_data="os_whois"), InlineKeyboardButton("🔐 SSL", callback_data="os_cert")],
        [InlineKeyboardButton("🧭 Subdomain", callback_data="os_sub"), InlineKeyboardButton("🧠 Teknoloji", callback_data="os_tech")],
        [InlineKeyboardButton("📧 Email Format", callback_data="os_email"), InlineKeyboardButton("🕰 Wayback", callback_data="os_wayback")],
        [InlineKeyboardButton("⬅️ Menü", callback_data="menu")],
    ]
    return InlineKeyboardMarkup(kb)

async def b_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user; b_register(u)
    if b_is_banned(u.id): await update.message.reply_text("🚫 Banlısın."); return
    if not await b_check_channels(ctx, u.id): await b_ask_join(update, ctx); return
    await update.message.reply_text(f"👋 Hoş geldin <b>{u.first_name}</b>\n\nMenüden seç:",
                                    reply_markup=b_main_menu(u.id), parse_mode="HTML")

async def b_tc_cmd(update, ctx):
    if not ctx.args: await update.message.reply_text("Kullanım: /tc 12345678901"); return
    res = api_get(f"/tc/{ctx.args[0]}"); b_bump("tc"); b_history(update.effective_user.id, "tc", ctx.args[0])
    await update.message.reply_text(b_fmt(res)[:4000], parse_mode="HTML")

async def b_adsoyad_cmd(update, ctx):
    if len(ctx.args) < 2: await update.message.reply_text("Kullanım: /adsoyad Ahmet Yılmaz"); return
    res = api_get("/adsoyad", {"ad": ctx.args[0], "soyad": " ".join(ctx.args[1:])})
    b_bump("adsoyad"); b_history(update.effective_user.id, "adsoyad", " ".join(ctx.args))
    await update.message.reply_text(b_fmt(res)[:4000], parse_mode="HTML")

async def b_plaka_cmd(update, ctx):
    if not ctx.args: await update.message.reply_text("Kullanım: /plaka 34KG4978"); return
    res = api_get(f"/plaka/{ctx.args[0]}"); b_bump("plaka"); b_history(update.effective_user.id, "plaka", ctx.args[0])
    await update.message.reply_text(b_fmt(res)[:4000], parse_mode="HTML")

async def b_gsm_cmd(update, ctx):
    if not ctx.args: await update.message.reply_text("Kullanım: /gsm 5327151653"); return
    res = api_get(f"/gsmtc/{ctx.args[0]}"); b_bump("gsmtc"); b_history(update.effective_user.id, "gsmtc", ctx.args[0])
    await update.message.reply_text(b_fmt(res)[:4000], parse_mode="HTML")

async def b_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    u = q.from_user; b_register(u)
    if b_is_banned(u.id): await q.edit_message_text("🚫 Banlısın."); return
    d = q.data
    if d == "menu": await q.edit_message_text("📋 Menü:", reply_markup=b_main_menu(u.id)); return
    if d == "check_join":
        if await b_check_channels(ctx, u.id): await q.edit_message_text("✅ Katıldın!", reply_markup=b_main_menu(u.id))
        else: await q.answer("❌ Katılmadın!", show_alert=True)
        return
    if d == "osint_menu": await q.edit_message_text("🛡 OSINT:", reply_markup=b_osint_menu()); return
    if d.startswith("q_"):
        tip = d[2:]; ctx.user_data["tip"] = tip
        prompts = {"tc":"TC (11 hane):","adsoyad":"Ad Soyad:","plaka":"Plaka:","gsmtc":"GSM:","tcgsm":"TC:","mernis":"TC:","turknet":"TC:","tcdogrula":"TC:"}
        await q.edit_message_text(prompts.get(tip,"Değer:")); return 1
    if d.startswith("os_"):
        tip = d[3:]; ctx.user_data["tip"] = tip
        prompts = {"ip":"IP:","dns":"Domain:","whois":"Domain:","cert":"Domain:","sub":"Domain:","tech":"Domain:","email":"E-posta:","wayback":"Domain:"}
        await q.edit_message_text(prompts.get(tip,"Değer:")); return 1
    if d == "admin":
        if not b_is_admin(u.id): await q.answer("Yetkin yok.", show_alert=True); return
        await q.edit_message_text("🛠 <b>Admin Panel</b>", reply_markup=b_admin_menu(), parse_mode="HTML"); return
    if d == "adm_stats":
        if not b_is_admin(u.id): return
        s = b_stats(); s["_kullanici"] = b_count_users(); s["_banli"] = b_count_banned()
        txt = "📊 <b>İstatistik</b>\n\n" + "\n".join(f"• <b>{k}:</b> {v}" for k,v in s.items())
        await q.edit_message_text(txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Admin", callback_data="admin")]]), parse_mode="HTML"); return
    if d == "adm_users":
        if not b_is_admin(u.id): return
        c = bdb().cursor(); c.execute("SELECT uid, username, first_name, banned FROM users LIMIT 30")
        rows = c.fetchall(); c.connection.close()
        txt = "👥 <b>Kullanıcılar</b>\n\n" + "\n".join(f"• <code>{r['uid']}</code> @{r['username'] or '-'} {'🚫' if r['banned'] else ''}" for r in rows)
        await q.edit_message_text(txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Admin", callback_data="admin")]]), parse_mode="HTML"); return
    if d == "adm_ban": ctx.user_data["adm_action"] = "ban"; await q.edit_message_text("Banlanacak ID:"); return 2
    if d == "adm_unban": ctx.user_data["adm_action"] = "unban"; await q.edit_message_text("Ban kaldırılacak ID:"); return 2
    if d == "adm_addadmin": ctx.user_data["adm_action"] = "addadmin"; await q.edit_message_text("Admin yapılacak ID:"); return 2
    if d == "adm_deladmin": ctx.user_data["adm_action"] = "deladmin"; await q.edit_message_text("Adminliği alınacak ID:"); return 2
    if d == "adm_broadcast": ctx.user_data["adm_action"] = "broadcast"; await q.edit_message_text("📢 Duyuru:"); return 2
    if d == "adm_addch": ctx.user_data["adm_action"] = "addch"; await q.edit_message_text("Format: @kanal | Ad | Link"); return 2
    if d == "adm_delch":
        chs = b_channels()
        if not chs: await q.edit_message_text("Kanal yok."); return
        kb = [[InlineKeyboardButton(f"🗑 {ch['title']}", callback_data=f"delch_{ch['id']}")] for ch in chs]
        kb.append([InlineKeyboardButton("⬅️ Admin", callback_data="admin")])
        await q.edit_message_text("Silinecek kanal:", reply_markup=InlineKeyboardMarkup(kb)); return
    if d == "adm_listch":
        chs = b_channels()
        txt = "📋 <b>Kanallar</b>\n\n" + ("\n".join(f"• {ch['title']} ({ch['chat_id']})" for ch in chs) or "Yok")
        await q.edit_message_text(txt, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Admin", callback_data="admin")]]), parse_mode="HTML"); return
    if d.startswith("delch_"):
        cid = int(d.split("_")[1])
        c = bdb().cursor(); c.execute("DELETE FROM channels WHERE id=?", (cid,)); c.connection.commit(); c.connection.close()
        await q.edit_message_text("🗑 Silindi.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Admin", callback_data="admin")]])); return

async def b_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    if b_is_banned(u.id): await update.message.reply_text("🚫 Banlısın."); return
    txt = update.message.text.strip()
    if ctx.user_data.get("adm_action"):
        act = ctx.user_data["adm_action"]; ctx.user_data["adm_action"] = None
        if not b_is_admin(u.id): await update.message.reply_text("Yetkin yok."); return
        if act in ("ban","unban","addadmin","deladmin"):
            try: target = int(txt)
            except: await update.message.reply_text("❌ Geçersiz ID."); return
            c = bdb().cursor()
            if act == "ban":
                c.execute("INSERT OR IGNORE INTO users (uid) VALUES (?)", (target,)); c.execute("UPDATE users SET banned=1 WHERE uid=?", (target,))
            elif act == "unban": c.execute("UPDATE users SET banned=0 WHERE uid=?", (target,))
            elif act == "addadmin": c.execute("INSERT OR IGNORE INTO admins VALUES (?)", (target,))
            elif act == "deladmin": c.execute("DELETE FROM admins WHERE uid=?", (target,))
            c.connection.commit(); c.connection.close()
            await update.message.reply_text(f"✅ {act} ({target})"); return
        if act == "broadcast":
            c = bdb().cursor(); c.execute("SELECT uid FROM users WHERE banned=0"); uids = [r["uid"] for r in c.fetchall()]; c.connection.close()
            ok = 0
            for uid in uids:
                try: await ctx.bot.send_message(uid, f"📢 <b>Duyuru</b>\n\n{txt}", parse_mode="HTML"); ok += 1
                except: pass
            await update.message.reply_text(f"✅ {ok}/{len(uids)} gönderildi."); return
        if act == "addch":
            p = [x.strip() for x in txt.split("|")]
            if len(p) != 3: await update.message.reply_text("❌ Format: @kanal | Ad | Link"); return
            c = bdb().cursor(); c.execute("INSERT INTO channels (chat_id, title, link) VALUES (?,?,?)", p); c.connection.commit(); c.connection.close()
            await update.message.reply_text("✅ Kanal eklendi."); return
    tip = ctx.user_data.get("tip")
    if not tip: return
    await update.message.reply_text("⏳ Sorgulanıyor...")
    if tip == "tc": res = api_get(f"/tc/{txt}")
    elif tip == "plaka": res = api_get(f"/plaka/{txt}")
    elif tip == "gsmtc": res = api_get(f"/gsmtc/{txt}")
    elif tip == "tcgsm": res = api_get(f"/tcgsm/{txt}")
    elif tip == "mernis": res = api_get(f"/2015mernis/tc/{txt}")
    elif tip == "turknet": res = api_get(f"/turknet/tc/{txt}")
    elif tip == "tcdogrula": res = api_get(f"/tc-dogrula/{txt}")
    elif tip == "adsoyad":
        p = txt.split()
        if len(p) < 2: await update.message.reply_text("❌ Ad Soyad ayrı yaz."); return
        res = api_get("/adsoyad", {"ad": p[0], "soyad": " ".join(p[1:])})
    elif tip == "ip": res = api_get(f"/osint/ip/{txt}")
    elif tip == "dns": res = api_get(f"/osint/dns-full/{txt}")
    elif tip == "whois": res = api_get(f"/osint/whois/{txt}")
    elif tip == "cert": res = api_get(f"/osint/cert/{txt}")
    elif tip == "sub": res = api_get(f"/osint/subdomain/{txt}")
    elif tip == "tech": res = api_get(f"/osint/technology/{txt}")
    elif tip == "email": res = api_get(f"/osint/email-format/{txt}")
    elif tip == "wayback": res = api_get(f"/osint/wayback/{txt}")
    else: res = {"hata": "Bilinmeyen tip"}
    b_bump(tip); b_history(u.id, tip, txt)
    await update.message.reply_text(b_fmt(res)[:4000], reply_markup=b_main_menu(u.id), parse_mode="HTML")
    ctx.user_data["tip"] = None

def run_bot():
    print("[BOT] Başlatılıyor...")
    application = Application.builder().token(BOT_TOKEN).build()
    application.add_handler(CommandHandler("start", b_start))
    application.add_handler(CommandHandler("tc", b_tc_cmd))
    application.add_handler(CommandHandler("adsoyad", b_adsoyad_cmd))
    application.add_handler(CommandHandler("plaka", b_plaka_cmd))
    application.add_handler(CommandHandler("gsm", b_gsm_cmd))
    conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(b_button, pattern="^(q_.*|os_.*|admin|adm_.*|delch_.*|menu|check_join|osint_menu|history)$")],
        states={
            1: [MessageHandler(filters.TEXT & ~filters.COMMAND, b_text)],
            2: [MessageHandler(filters.TEXT & ~filters.COMMAND, b_text)],
        },
        fallbacks=[CommandHandler("start", b_start)],
        allow_reentry=True
    )
    application.add_handler(conv)
    print("[BOT] Polling başlıyor...")
    application.run_polling(drop_pending_updates=True, close_loop=False)

def keep_alive():
    time.sleep(15)
    while True:
        try:
            if API_URL: requests.get(API_URL.rstrip("/"), timeout=15)
        except: pass
        time.sleep(300)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port, use_reloader=False), daemon=True).start()
    threading.Thread(target=keep_alive, daemon=True).start()
    run_bot()
