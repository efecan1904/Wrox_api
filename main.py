import os, re, io, ssl, json, time, math, socket, sqlite3, hashlib, logging, zipfile, threading
from datetime import datetime, timedelta
from flask import Flask, jsonify, request, send_file
import requests
from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.units import cm

logging.basicConfig(level=logging.INFO)
app = Flask(__name__)

DB_PATH = "wrox_api.db"
SICIL_DB = "sicil.db"
PLAKA_FILE = "Newton_Plaka_Data.txt"
TC_FILE = "150k data tc ad soyad adres.txt"
TELEKOM_FILE = "Turk_Telekom_Data_NewtonCheck.txt"
MERNS_ZIP = "2015mernisdata.zip"
TURKNET_ZIP = "Türknetdata.zip"
SICIL_ZIP = "sicil.zip"

TELEGRAM_USERNAME = "exercan"
API_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("WEB_URL", "https://wrox-api.onrender.com")

REQ_COUNTER, REQ_LOGS = {}, []

def read_file_smart(path):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8", "utf-8-sig", "iso-8859-9", "latin-1", "utf-16"):
        try: return raw.decode(enc)
        except Exception: continue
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
        rows = [(m.group(1).strip().upper(), m.group(2).strip())
                for line in read_file_smart(PLAKA_FILE).splitlines() if (m := pat.search(line))]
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
            idx = rest.find(nums[0]) if nums else len(rest)
            adsoyad, adres = rest[:idx].strip(), rest[idx:]
            for n in nums: adres = adres.replace(n, "", 1)
            adres = re.sub(r"\s+", " ", adres).strip()
            tc_rows.append((tc, adsoyad, adres))
            for n in clean:
                if len(n) == 10 and n.startswith("5"): gsm_rows.append((n, tc))
            if len(tc_rows) >= 10000:
                c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
                c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
                tc_rows, gsm_rows = [], []
        if tc_rows:
            c.executemany("INSERT OR IGNORE INTO tc VALUES (?,?,?)", tc_rows)
            c.executemany("INSERT OR IGNORE INTO gsm_tc VALUES (?,?)", gsm_rows)
        conn.commit()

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
            if len(tt_rows) >= 10000:
                c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows)
                tt_rows = []
        if tt_rows:
            c.executemany("INSERT INTO telekom (adsoyad, telefon, adres) VALUES (?,?,?)", tt_rows)
        conn.commit()

    if os.path.exists(MERNS_ZIP) and c.execute("SELECT count(*) FROM mernis").fetchone()[0] == 0:
        m_rows = []
        with zipfile.ZipFile(MERNS_ZIP) as z:
            for name in z.namelist():
                if name.endswith("/"): continue
                with z.open(name) as f:
                    raw = f.read(); data = None
                    for enc in ("utf-8", "utf-16", "iso-8859-9", "latin-1"):
                        try: data = raw.decode(enc); break
                        except Exception: continue
                    if not data: continue
                    for block in re.findall(r"\((.*?)\)", data, re.DOTALL):
                        nums = re.findall(r"\b(\d{11})\b", block)
                        if not nums: continue
                        tc = nums[0]; strs = re.findall(r"'([^']*)'", block)
                        if len(strs) < 12: continue
                        m_rows.append((tc, strs[0].strip(), strs[1].strip(), strs[2].strip(), strs[3].strip(),
                                       strs[4].strip(), strs[5].strip(), strs[6].strip(),
                                       strs[7].strip(), strs[8].strip(),
                                       strs[11].strip() if len(strs) > 11 else "",
                                       strs[12].strip() if len(strs) > 12 else "",
                                       strs[13].strip() if len(strs) > 13 else "",
                                       strs[14].strip() if len(strs) > 14 else ""))
                        if len(m_rows) >= 10000:
                            c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
                            m_rows = []
        if m_rows:
            c.executemany("INSERT OR IGNORE INTO mernis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", m_rows)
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
                    if len(tn_rows) >= 1000:
                        c.executemany("INSERT OR IGNORE INTO turknet VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tn_rows)
                        tn_rows = []
                except Exception: continue
        if tn_rows:
            c.executemany("INSERT OR IGNORE INTO turknet VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", tn_rows)
        conn.commit()
    conn.close()

def init_sicil():
    conn = sqlite3.connect(SICIL_DB); c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS sicil (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kisi_adi TEXT, kisi_soyad TEXT, kisi_suc_adi TEXT,
        kisi_tip_adi TEXT, dosya_no TEXT, kurum_adi TEXT,
        kurum_turu TEXT, avukat_adi TEXT, avukat_soyadi TEXT,
        avukat_tc TEXT, avukat_sicil_no TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sicil_ad ON sicil(kisi_adi)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sicil_soyad ON sicil(kisi_soyad)")
    conn.commit()
    if os.path.exists(SICIL_ZIP) and c.execute("SELECT count(*) FROM sicil").fetchone()[0] == 0:
        try:
            with zipfile.ZipFile(SICIL_ZIP) as z:
                for name in z.namelist():
                    if not name.lower().endswith(".txt"): continue
                    with z.open(name) as f:
                        buffer = ""; sayi = 0
                        for line in f:
                            buffer += line.decode("utf-8", errors="ignore")
                            while True:
                                start = buffer.find("{")
                                if start == -1: break
                                depth, end = 0, -1
                                for i in range(start, len(buffer)):
                                    if buffer[i] == "{": depth += 1
                                    elif buffer[i] == "}":
                                        depth -= 1
                                        if depth == 0: end = i; break
                                if end == -1: break
                                obj_str = buffer[start:end+1]; buffer = buffer[end+1:]
                                try: k = json.loads(obj_str)
                                except Exception: continue
                                if "KISI_ADI" not in k and "KISI_SUC_ADI" not in k: continue
                                c.execute("""INSERT INTO sicil (
                                    kisi_adi, kisi_soyad, kisi_suc_adi, kisi_tip_adi,
                                    dosya_no, kurum_adi, kurum_turu, avukat_adi,
                                    avukat_soyadi, avukat_tc, avukat_sicil_no
                                ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (
                                    k.get("KISI_ADI",""), k.get("KISI_SOYAD",""),
                                    k.get("KISI_SUC_ADI",""), k.get("KISI_TIP_ADI",""),
                                    k.get("DOSYA_NO",""), k.get("KURUM_ADI",""),
                                    k.get("KURUM_TURU_ADI",""), k.get("AVUKAT_ADI",""),
                                    k.get("AVUKAT_SOYADI",""), str(k.get("AVUKAT_TC_KIMLIK_NO","")),
                                    k.get("AVUKAT_SICIL_NO","")))
                                sayi += 1
                                if sayi % 2000 == 0: conn.commit()
                        conn.commit()
                        print(f"[SICIL] Yüklendi: {sayi}")
        except Exception as e:
            print(f"[SICIL] Hata: {e}")
    conn.close()

init_db()
if not os.path.exists(SICIL_DB):
    init_sicil()

def query_db(sql, params=()):
    conn = sqlite3.connect(DB_PATH); conn.row_factory = sqlite3.Row
    c = conn.cursor(); c.execute(sql, params)
    rows = [dict(r) for r in c.fetchall()]; conn.close(); return rows

def sicil_query(sql, params=()):
    conn = sqlite3.connect(SICIL_DB); conn.row_factory = sqlite3.Row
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
    except Exception: return False

@app.before_request
def _before():
    try:
        REQ_COUNTER[request.path] = REQ_COUNTER.get(request.path, 0) + 1
        REQ_LOGS.append({"ts": datetime.now().isoformat(), "path": request.path, "ip": request.remote_addr})
        if len(REQ_LOGS) > 200: REQ_LOGS.pop(0)
    except Exception: pass

# OSINT ve veri fonksiyonları (önceki kod ile aynı)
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
            except Exception: return {"domain": domain, "kayit": date}
    return {"domain": domain, "kayit": "bulunamadı"}

def email_breach(email):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breachedaccount/{email}?truncateResponse=false", headers={"User-Agent":"WROX-OSINT"}, timeout=10)
        if r.status_code == 200: return r.json()
        if r.status_code == 404: return {"durum": "temiz", "email": email, "breach": []}
        return {"hata": f"HIBP {r.status_code}"}
    except Exception as e: return {"hata": str(e)}

def email_format(email):
    ok = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email))
    domain = email.split("@")[-1] if ok else ""
    return {"email": email, "format_gecerli": ok, "domain": domain, "mx": dns_lookup(domain, "MX") if ok else {"hata": "geçersiz"}}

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
        if not url.startswith(("http://", "https://")): url = "https://" + url
        r = requests.options(url, timeout=10)
        return {"url": url, "allow": r.headers.get("Allow", ""), "status": r.status_code}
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
        r = requests.get(f"https://{domain}", timeout=15, headers={"User-Agent": "WROX-OSINT/1.0"})
        t = r.text.lower(); tek = []
        if "wp-content" in t or "wp-includes" in t: tek.append("WordPress")
        if "shopify" in t: tek.append("Shopify")
        if "cloudflare" in t or "cf-ray" in str(r.headers).lower(): tek.append("Cloudflare")
        if "jquery" in t: tek.append("jQuery")
        if "bootstrap" in t: tek.append("Bootstrap")
        if "react" in t: tek.append("React")
        if "next.js" in t or "__next_data__" in t: tek.append("Next.js")
        if "laravel" in t: tek.append("Laravel")
        if "nginx" in r.headers.get("Server", "").lower(): tek.append("Nginx")
        if "apache" in r.headers.get("Server", "").lower(): tek.append("Apache")
        return {"domain": domain, "server": r.headers.get("Server", ""), "teknolojiler": tek}
    except Exception as e: return {"hata": str(e)}

def social_meta(url):
    try:
        if not url.startswith(("http://", "https://")): url = "https://" + url
        r = requests.get(url, timeout=15, headers={"User-Agent": "WROX-OSINT/1.0"})
        def meta(prop):
            m = re.search(r'<meta[^>]+(?:property|name)=["\']' + prop + r'["\'][^>]+content=["\'](.*?)["\']', r.text, re.I)
            return m.group(1) if m else ""
        return {"url": url, "og_title": meta("og:title"), "og_description": meta("og:description"),
                "og_image": meta("og:image"), "og_url": meta("og:url"),
                "twitter_card": meta("twitter:card"), "twitter_title": meta("twitter:title"),
                "twitter_description": meta("twitter:description")}
    except Exception as e: return {"hata": str(e)}

def wayback(domain):
    try:
        j = requests.get(f"http://web.archive.org/cdx/search/cdx?url={domain}/*&output=json&limit=5&collapse=urlkey", timeout=20).json()
        return {"domain": domain, "snapshot_ornek": j[1:6] if len(j) > 1 else [], "bulunan": len(j) - 1 if len(j) > 0 else 0}
    except Exception as e: return {"hata": str(e)}

def reverse_whois(email):
    try:
        r = requests.get(f"https://rdap.org/entity/{email}", timeout=10)
        if r.status_code != 200: return {"hata": "RDAP entity bulunamadı"}
        j = r.json()
        return {"email": email, "entities": j.get("entities", []), "vcard": j.get("vcardArray", [])}
    except Exception as e: return {"hata": str(e)}

def gsm_operator(gsm):
    g = norm_gsm(gsm)
    if len(g) != 10: return {"hata": "GSM 10 haneli olmalı"}
    p3 = g[:3]
    turkcell = {"530","531","532","533","534","535","536","537","538","539","561"}
    vodafone = {"540","541","542","543","544","545","546","547","548","549"}
    tt = {"500","501","502","503","504","505","506","507","508","509","550","551","552","553","554","555","556","559"}
    op = "Turkcell" if p3 in turkcell else "Vodafone" if p3 in vodafone else "Türk Telekom" if p3 in tt else "Bilinmiyor"
    return {"gsm": g, "operator": op, "onek": p3}

def url_info(url):
    try:
        if not url.startswith(("http://", "https://")): url = "https://" + url
        r = requests.get(url, timeout=15, headers={"User-Agent": "WROX-OSINT/1.0"})
        m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.I | re.S)
        desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', r.text, re.I)
        fav = re.search(r'<link[^>]+rel=["\'][^"\']*icon[^"\']*["\'][^>]+href=["\'](.*?)["\']', r.text, re.I)
        fav_url = ""
        if fav:
            fav_url = fav.group(1)
            if fav_url.startswith("//"): fav_url = "https:" + fav_url
            elif fav_url.startswith("/"): fav_url = url.rstrip("/") + fav_url
        return {"url": url, "status": r.status_code, "title": m.group(1).strip() if m else "",
                "description": desc.group(1).strip() if desc else "", "favicon": fav_url}
    except Exception as e: return {"hata": str(e)}

def subdomains_crtsh(domain):
    try:
        r = requests.get(f"https://crt.sh/?q=%25.{domain}&output=json", timeout=25)
        if r.status_code != 200: return {"hata": f"crt.sh {r.status_code}"}
        subs = set()
        for item in r.json():
            for name in item.get("name_value", "").split("\n"):
                name = name.strip().lower()
                if name.endswith(domain) and "*" not in name: subs.add(name)
        return {"domain": domain, "toplam": len(subs), "subdomain": sorted(list(subs))[:100]}
    except Exception as e: return {"hata": str(e)}

def domain_breach(domain):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breaches?domain={domain}", headers={"User-Agent": "WROX-OSINT"}, timeout=15)
        return {"durum": "ok", "domain": domain, "sizinti": r.json()} if r.status_code == 200 else {"hata": f"HIBP {r.status_code}"}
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
                        if isinstance(value, (bytes, bytearray)): value = value.decode("utf-8", "ignore")
                        data[str(tag)] = str(value)
                    except Exception: pass
        if gps:
            lat, lat_ref = gps.get("GPSLatitude"), gps.get("GPSLatitudeRef")
            lon, lon_ref = gps.get("GPSLongitude"), gps.get("GPSLongitudeRef")
            if lat and lon:
                def to_dec(dms): return float(dms[0]) + float(dms[1]) / 60.0 + float(dms[2]) / 3600.0
                lat_v = to_dec(lat) * (-1 if lat_ref == "S" else 1)
                lon_v = to_dec(lon) * (-1 if lon_ref == "W" else 1)
                gps["lat"], gps["lon"] = round(lat_v, 6), round(lon_v, 6)
                gps["maps"] = f"https://www.google.com/maps?q={lat_v},{lon_v}"
        out["exif"] = data or "yok"; out["gps"] = gps or "yok"
        out["ters_arama_linkleri"] = {"google_lens": "https://lens.google.com/", "yandex": "https://yandex.com/images/search?rpt=imageview", "tineye": "https://tineye.com/"}
        return out
    except Exception as e: return {"hata": str(e)}

def abuse_check(ip):
    try:
        r = requests.get(f"https://api.abuseipdb.com/api/v2/check?ipAddress={ip}", headers={"Accept": "application/json"}, timeout=10)
        if r.status_code == 401: return {"hata": "AbuseIPDB API key gerekli"}
        return r.json()
    except Exception as e: return {"hata": str(e)}

# ============================================================
# VERİ ROUTE'LARI
# ============================================================
@app.route("/plaka/<plaka>")
def ep_plaka(plaka):
    res = query_db("SELECT * FROM plaka WHERE plaka=?", (plaka.strip().upper(),))
    return jsonify({"durum": "ok", "sonuc": res[0]}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/tc/<tc>")
def ep_tc(tc):
    tc = re.sub(r"\D", "", tc)
    m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    t = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    tn = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    gsm = find_gsms_by_tc(tc)
    if m or t or tn:
        return jsonify({"durum": "ok", "kaynak": "2015mernis" if m else ("turknet" if tn else "tc"),
                        "sonuc": {"tc": tc, "mernis": m[0] if m else None, "turknet": tn[0] if tn else None, "tc_bilgi": t[0] if t else None, "gsm": gsm}})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/2015mernis/tc/<tc>")
def ep_mernis(tc):
    res = query_db("SELECT * FROM mernis WHERE tc=?", (re.sub(r"\D", "", tc),))
    return jsonify({"durum": "ok", "kaynak": "2015mernis", "sonuc": res[0]}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/turknet/tc/<tc>")
def ep_tn(tc):
    res = query_db("SELECT * FROM turknet WHERE tc=?", (re.sub(r"\D", "", tc),))
    return jsonify({"durum": "ok", "kaynak": "turknet", "sonuc": res[0]}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/gsmtc/<gsm>")
def ep_gsmtc(gsm):
    g = norm_gsm(gsm); tc = find_tc_by_gsm(g)
    if tc:
        m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
        tn = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
        t = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
        return jsonify({"durum": "ok", "sonuc": {"gsm": g, "tc": tc, "mernis": m[0] if m else None, "turknet": tn[0] if tn else None, "tc_bilgi": t[0] if t else None}})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/tcgsm/<tc>")
def ep_tcgsm(tc):
    gsms = find_gsms_by_tc(tc)
    return jsonify({"durum": "ok", "sonuc": {"tc": tc, "gsm": gsms}}) if gsms else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/adsoyad")
def ep_adsoyad():
    ad = request.args.get("ad", "").strip().upper(); soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper(); ilce = request.args.get("ilce", "").strip().upper()
    limit = min(int(request.args.get("limit", 20)), 100); offset = int(request.args.get("offset", 0))
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400
    sql_m = "SELECT * FROM mernis WHERE 1=1"; pm = []
    if ad: sql_m += " AND UPPER(ad) LIKE ?"; pm.append(f"%{ad}%")
    if soyad: sql_m += " AND UPPER(soyad) LIKE ?"; pm.append(f"%{soyad}%")
    if il: sql_m += " AND UPPER(il) LIKE ?"; pm.append(f"%{il}%")
    if ilce: sql_m += " AND UPPER(ilce) LIKE ?"; pm.append(f"%{ilce}%")
    m_res = query_db(sql_m + f" LIMIT {limit} OFFSET {offset}", pm)
    ptc = [f"%{ad or soyad}%"]; sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: sql_tc += " AND UPPER(adsoyad) LIKE ?"; ptc.append(f"%{soyad}%")
    if il: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{il}%")
    t_res = query_db(sql_tc + f" LIMIT {limit} OFFSET {offset}", ptc)
    ptn = [f"%{ad or soyad}%"]; sql_tn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    if soyad: sql_tn += " AND UPPER(soyad) LIKE ?"; ptn.append(f"%{soyad}%")
    if il: sql_tn += " AND UPPER(il) LIKE ?"; ptn.append(f"%{il}%")
    tn_res = query_db(sql_tn + f" LIMIT {limit} OFFSET {offset}", ptn)
    sonuc = [{"kaynak": "2015mernis", **r} for r in m_res] + [{"kaynak": "turknet", **r} for r in tn_res] + [{"kaynak": "tc", **r} for r in t_res]
    return jsonify({"durum": "ok", "toplam": len(sonuc), "sonuc": sonuc}) if sonuc else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/turknet/adsoyad")
def ep_tn_ad():
    ad = request.args.get("ad", "").strip().upper(); soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper(); ilce = request.args.get("ilce", "").strip().upper()
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400
    sql = "SELECT * FROM turknet WHERE 1=1"; p = []
    if ad: sql += " AND UPPER(ad) LIKE ?"; p.append(f"%{ad}%")
    if soyad: sql += " AND UPPER(soyad) LIKE ?"; p.append(f"%{soyad}%")
    if il: sql += " AND UPPER(il) LIKE ?"; p.append(f"%{il}%")
    if ilce: sql += " AND UPPER(ilce) LIKE ?"; p.append(f"%{ilce}%")
    res = query_db(sql + " LIMIT 20", p)
    return jsonify({"durum": "ok", "kaynak": "turknet", "toplam": len(res), "sonuc": res}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/telekom/adsoyad")
def ep_telekom_ad():
    ad = request.args.get("ad", "").strip().upper(); il = request.args.get("il", "").strip().upper()
    if not ad: return jsonify({"hata": "ad gerekli"}), 400
    sql = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"; p = [f"%{ad}%"]
    if il: sql += " AND UPPER(adres) LIKE ?"; p.append(f"%{il}%")
    res = query_db(sql + " LIMIT 20", p)
    return jsonify({"durum": "ok", "kaynak": "telekom", "toplam": len(res), "sonuc": res}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/tc-dogrula/<tc>")
def ep_tcd(tc): return jsonify({"tc": re.sub(r"\D", "", tc), "gecerli": tc_valid(tc)})

@app.route("/iban-dogrula/<iban>")
def ep_iband(iban): return jsonify({"iban": re.sub(r"\s+", "", iban).upper(), "gecerli": iban_valid(iban)})

@app.route("/plaka-il/<il>")
def ep_plaka_il(il):
    il = re.sub(r"\D", "", il)
    if len(il) == 1: il = "0" + il
    if len(il) != 2: return jsonify({"hata": "İl kodu 1-81"}), 400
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

# ---------- SİCİL ENDPOINTLERİ (Ayrı DB) ----------
@app.route("/sicil/adsoyad")
def ep_sicil_ad():
    ad = request.args.get("ad", "").strip().upper(); soyad = request.args.get("soyad", "").strip().upper()
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400
    sql = "SELECT * FROM sicil WHERE 1=1"; p = []
    if ad: sql += " AND UPPER(kisi_adi) LIKE ?"; p.append(f"%{ad}%")
    if soyad: sql += " AND UPPER(kisi_soyad) LIKE ?"; p.append(f"%{soyad}%")
    sql += " LIMIT 50"
    res = sicil_query(sql, p)
    return jsonify({"durum": "ok", "toplam": len(res), "sonuc": res}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

@app.route("/sicil/tc/<tc>")
def ep_sicil_tc(tc):
    tc = re.sub(r"\D", "", tc)
    res = sicil_query("SELECT * FROM sicil WHERE avukat_tc=? LIMIT 50", (tc,))
    return jsonify({"durum": "ok", "toplam": len(res), "sonuc": res}) if res else (jsonify({"hata": "Kayıt yok"}), 404)

# ---------- SEVGİ / AYAK / TOPLU ----------
@app.route("/sevgi/<isim1>/<isim2>")
def ep_sevgi(isim1, isim2):
    isim1 = isim1.strip().title(); isim2 = isim2.strip().title()
    if not isim1 or not isim2: return jsonify({"hata": "İki isim gerekli"}), 400
    s = "|".join(sorted([isim1.lower(), isim2.lower()]))
    oran = int(hashlib.md5(s.encode()).hexdigest(), 16) % 101
    yorum = "Ruh ikizleri! 💞" if oran >= 90 else "Çok uyumlular 💖" if oran >= 75 else "Seviyorlar 😍" if oran >= 60 else "İdare eder 💛" if oran >= 45 else "Biraz zor 🧡" if oran >= 30 else "Pek uyumlu değil 😕" if oran >= 15 else "Hiç uyumlu değiller 💔"
    return jsonify({"durum": "ok", "sonuc": {"isim1": isim1, "isim2": isim2, "sevgi_yuzdesi": oran, "yorum": yorum}})

@app.route("/sevgi/<isim>")
def ep_sevgi_tek(isim):
    isim = isim.strip().title()
    return jsonify({"durum": "ok", "sonuc": {"isim": isim, "sevgi_puani": int(hashlib.md5(isim.lower().encode()).hexdigest(), 16) % 101}})

@app.route("/ayak/<tc>")
def ep_ayak(tc):
    tc = re.sub(r"\D", "", tc)
    if len(tc) != 11: return jsonify({"hata": "TC 11 haneli olmalı"}), 400
    m = query_db("SELECT dogum_tarihi, cinsiyet FROM mernis WHERE tc=?", (tc,))
    yas, cinsiyet = None, "?"
    if m:
        dt = m[0].get("dogum_tarihi", ""); cinsiyet = m[0].get("cinsiyet", "?")
        try: yas = datetime.now().year - int(dt[:4])
        except Exception: pass
    if yas is None: yas = 25
    if yas < 5: numara = 20
    elif yas < 10: numara = 28
    elif yas < 15: numara = 35
    elif yas < 20: numara = 40
    elif yas < 30: numara = 42
    elif yas < 40: numara = 43
    elif yas < 50: numara = 43
    elif yas < 60: numara = 42
    else: numara = 41
    if cinsiyet == "K": numara -= 3
    return jsonify({"durum": "ok", "sonuc": {"tc": tc, "yas": yas, "cinsiyet": cinsiyet, "ayak_numarasi": numara}})

@app.route("/toplu")
def ep_toplu():
    ad = request.args.get("ad", "").strip().upper(); soyad = request.args.get("soyad", "").strip().upper()
    il = request.args.get("il", "").strip().upper(); ilce = request.args.get("ilce", "").strip().upper()
    if not ad and not soyad: return jsonify({"hata": "ad veya soyad gerekli"}), 400
    sonuc = {}
    q = "SELECT * FROM mernis WHERE 1=1"; p = []
    if ad: q += " AND UPPER(ad) LIKE ?"; p.append(f"%{ad}%")
    if soyad: q += " AND UPPER(soyad) LIKE ?"; p.append(f"%{soyad}%")
    if il: q += " AND UPPER(il) LIKE ?"; p.append(f"%{il}%")
    if ilce: q += " AND UPPER(ilce) LIKE ?"; p.append(f"%{ilce}%")
    sonuc["2015mernis"] = query_db(q + " LIMIT 20", p)
    ptc = [f"%{ad or soyad}%"]; qt = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: qt += " AND UPPER(adsoyad) LIKE ?"; ptc.append(f"%{soyad}%")
    if il: qt += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{il}%")
    sonuc["tc"] = query_db(qt + " LIMIT 20", ptc)
    ptn = [f"%{ad or soyad}%"]; qn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"
    if soyad: qn += " AND UPPER(soyad) LIKE ?"; ptn.append(f"%{soyad}%")
    if il: qn += " AND UPPER(il) LIKE ?"; ptn.append(f"%{il}%")
    sonuc["turknet"] = query_db(qn + " LIMIT 20", ptn)
    ps = [f"%{ad or soyad}%"]; qs = "SELECT * FROM sicil WHERE UPPER(kisi_adi) LIKE ?"
    if soyad: qs += " AND UPPER(kisi_soyad) LIKE ?"; ps.append(f"%{soyad}%")
    sonuc["sicil"] = sicil_query(qs + " LIMIT 20", ps)
    toplam = sum(len(v) for v in sonuc.values())
    return jsonify({"durum": "ok", "toplam": toplam, "sonuc": sonuc}) if toplam else (jsonify({"hata": "Kayıt yok"}), 404)

# ---------- RAPOR / KARNE ----------
def _pdf_section(story, styles, baslik, rows):
    story.append(Paragraph(f"<b>{baslik}</b>", styles["Heading2"]))
    if rows:
        t = Table([[str(k), str(v)] for k, v in rows], colWidths=[5 * cm, 12 * cm])
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1a1a1a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f0f0f0")),
        ]))
        story.append(t)
    else:
        story.append(Paragraph("Kayıt yok.", styles["Normal"]))
    story.append(Spacer(1, 0.4 * cm))

@app.route("/rapor/<tc>")
def ep_rapor(tc):
    tc = re.sub(r"\D", "", tc)
    m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    t = query_db("SELECT * FROM tc WHERE tc=?", (tc,))
    tn = query_db("SELECT * FROM turknet WHERE tc=?", (tc,))
    if not (m or t or tn): return jsonify({"hata": "Kayıt yok"}), 404
    sic = sicil_query("SELECT * FROM sicil WHERE UPPER(kisi_adi)=? AND UPPER(kisi_soyad)=? LIMIT 20",
                      (m[0]["ad"].upper(), m[0]["soyad"].upper())) if m else []
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=1.5 * cm, leftMargin=1.5 * cm)
    styles = getSampleStyleSheet(); story = []
    story.append(Paragraph(f"<b>WROX RAPOR — TC: {tc}</b>", styles["Title"]))
    story.append(Spacer(1, 0.4 * cm))
    if m:
        mm = m[0]
        _pdf_section(story, styles, "2015 Mernis", [
            ("Ad Soyad", f"{mm.get('ad','')} {mm.get('soyad','')}"),
            ("Anne / Baba", f"{mm.get('anne','')} / {mm.get('baba','')}"),
            ("Doğum Yeri", mm.get("dogum_yeri", "")),
            ("Doğum Tarihi", mm.get("dogum_tarihi", "")),
            ("Cinsiyet", mm.get("cinsiyet", "")),
            ("İl / İlçe", f"{mm.get('il','')} / {mm.get('ilce','')}"),
            ("Mahalle / Cadde", f"{mm.get('mahalle','')} / {mm.get('cadde','')}"),
            ("Kapı / Daire", f"{mm.get('kapi','')} / {mm.get('daire','')}")])
    if t:
        _pdf_section(story, styles, "TC Bilgi", [("Ad Soyad", t[0].get("adsoyad", "")), ("Adres", t[0].get("adres", "")), ("GSM", ", ".join(find_gsms_by_tc(tc)))])
    if tn:
        nn = tn[0]
        _pdf_section(story, styles, "TürkNet", [("Ad Soyad", f"{nn.get('ad','')} {nn.get('soyad','')}"), ("İl / İlçe", f"{nn.get('il','')} / {nn.get('ilce','')}"), ("Mahalle / Cadde", f"{nn.get('mahalle','')} / {nn.get('cadde','')}"), ("GSM", nn.get("gsm", "")), ("E-posta", nn.get("email", "")), ("Tarife", nn.get("tarife", "")), ("Hizmet No", nn.get("hizmet_no", ""))])
    if sic:
        _pdf_section(story, styles, "Sicil Kayıtları", [("Dosya", f"{s.get('dosya_no','')} | Suç: {s.get('kisi_suc_adi','')} | Kurum: {s.get('kurum_adi','')}") for s in sic])
    doc.build(story); buf.seek(0)
    return send_file(buf, mimetype="application/pdf", download_name=f"wrox_rapor_{tc}.pdf", as_attachment=True)

@app.route("/karne/<tc>")
def ep_karne(tc):
    tc = re.sub(r"\D", "", tc)
    m = query_db("SELECT * FROM mernis WHERE tc=?", (tc,))
    if not m: return jsonify({"hata": "Mernis kaydı yok"}), 404
    mm = m[0]; ad = (mm.get("ad") or "").strip().title(); soyad = (mm.get("soyad") or "").strip().title()
    dt = mm.get("dogum_tarihi") or ""
    yas = None
    try: yas = datetime.now().year - int(dt[:4])
    except Exception: pass
    cinsiyet = mm.get("cinsiyet") or "?"; il = (mm.get("il") or "").title(); ilce = (mm.get("ilce") or "").title()
    h = int(hashlib.md5(tc.encode()).hexdigest(), 16)
    puanlar = {"zeka": 60 + (h % 41), "liderlik": 50 + ((h >> 4) % 51), "empati": 55 + ((h >> 8) % 46), "şans": 40 + ((h >> 12) % 61), "karizma": 50 + ((h >> 16) % 51), "sabır": 45 + ((h >> 20) % 56)}
    burc = ""
    try:
        gun, ay = int(dt[8:10]), int(dt[5:7])
        burclar = [(1,20,"Oğlak"),(2,19,"Kova"),(3,20,"Balık"),(4,20,"Koç"),(5,21,"Boğa"),(6,21,"İkizler"),(7,22,"Yengeç"),(8,22,"Aslan"),(9,22,"Başak"),(10,22,"Terazi"),(11,21,"Akrep"),(12,21,"Yay")]
        burc = "Oğlak"
        for a, g, b in burclar:
            if ay == a: burc = b if gun <= g else burclar[a % 12][2]; break
    except Exception: pass
    return jsonify({"durum": "ok", "sonuc": {"ad_soyad": f"{ad} {soyad}", "yas": yas, "cinsiyet": cinsiyet, "il_ilce": f"{il} / {ilce}", "burc": burc, "puanlar": puanlar, "guclu_yon": max(puanlar, key=puanlar.get), "zayif_yon": min(puanlar, key=puanlar.get)}})

# ---------- OSINT ROUTE'LARI ----------
@app.route("/osint/ip/<ip>")
def ep_o_ip(ip): return jsonify({"durum": "ok", "sonuc": ip_info(ip)})
@app.route("/osint/dns/<domain>")
def ep_o_dns(domain):
    rt = request.args.get("type", "A").upper()
    return jsonify({"durum": "ok", "sonuc": dns_lookup(domain, rt if rt in ("A","AAAA","MX","TXT","NS","CNAME","SOA") else "A")})
@app.route("/osint/dns-full/<domain>")
def ep_o_dnsf(domain): return jsonify({"durum": "ok", "sonuc": dns_full(domain)})
@app.route("/osint/whois/<domain>")
def ep_o_whois(domain): return jsonify({"durum": "ok", "sonuc": whois_rdap(domain)})
@app.route("/osint/domain-yas/<domain>")
def ep_o_dyas(domain): return jsonify({"durum": "ok", "sonuc": domain_yas(domain)})
@app.route("/osint/email/<email>")
def ep_o_email(email): return jsonify({"durum": "ok", "sonuc": email_breach(email)})
@app.route("/osint/email-format/<email>")
def ep_o_efmt(email): return jsonify({"durum": "ok", "sonuc": email_format(email)})
@app.route("/osint/photo", methods=["POST"])
def ep_o_photo():
    if "file" not in request.files: return jsonify({"hata": "Dosya yok"}), 400
    f = request.files["file"]
    if f.filename == "": return jsonify({"hata": "Boş dosya"}), 400
    return jsonify({"durum": "ok", "sonuc": photo_osint(f.read(), f.filename)})
@app.route("/osint/gsm-tasiyici/<gsm>")
def ep_o_gsm(gsm): return jsonify({"durum": "ok", "sonuc": gsm_operator(gsm)})
@app.route("/osint/url")
def ep_o_url():
    u = request.args.get("u", "").strip()
    return jsonify({"durum": "ok", "sonuc": url_info(u)}) if u else (jsonify({"hata": "u gerekli"}), 400)
@app.route("/osint/cert/<domain>")
def ep_o_cert(domain): return jsonify({"durum": "ok", "sonuc": ssl_zincir(domain)})
@app.route("/osint/subdomain/<domain>")
def ep_o_sub(domain): return jsonify({"durum": "ok", "sonuc": subdomains_crtsh(domain)})
@app.route("/osint/domain-breach/<domain>")
def ep_o_dbr(domain): return jsonify({"durum": "ok", "sonuc": domain_breach(domain)})
@app.route("/osint/abuse/<ip>")
def ep_o_abuse(ip): return jsonify({"durum": "ok", "sonuc": abuse_check(ip)})
@app.route("/osint/http-metot/<path:url>")
def ep_o_http(url): return jsonify({"durum": "ok", "sonuc": http_metot(url)})
@app.route("/osint/robots/<domain>")
def ep_o_rob(domain): return jsonify({"durum": "ok", "sonuc": robots_txt(domain)})
@app.route("/osint/sitemap/<domain>")
def ep_o_sm(domain): return jsonify({"durum": "ok", "sonuc": sitemap_xml(domain)})
@app.route("/osint/technology/<domain>")
def ep_o_tech(domain): return jsonify({"durum": "ok", "sonuc": technology(domain)})
@app.route("/osint/social-meta")
def ep_o_soc():
    u = request.args.get("url", "").strip()
    return jsonify({"durum": "ok", "sonuc": social_meta(u)}) if u else (jsonify({"hata": "url gerekli"}), 400)
@app.route("/osint/wayback/<domain>")
def ep_o_wb(domain): return jsonify({"durum": "ok", "sonuc": wayback(domain)})
@app.route("/osint/reverse-whois/<email>")
def ep_o_rwho(email): return jsonify({"durum": "ok", "sonuc": reverse_whois(email)})
@app.route("/osint/ip-bulk", methods=["POST"])
def ep_o_ipb():
    ipler = (request.json or {}).get("ipler", [])
    if not isinstance(ipler, list) or not ipler: return jsonify({"hata": "ipler gerekli"}), 400
    return jsonify({"durum": "ok", "toplam": len(ipler[:50]), "sonuc": {ip: ip_info(ip) for ip in ipler[:50]}})

# ---------- İSTATİSTİK / METRİCS / ADMIN ----------
@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ["plaka","tc","gsm_tc","telekom","mernis","turknet"]}
    conn.close()
    try:
        sconn = sqlite3.connect(SICIL_DB); sc = sconn.cursor()
        stats["sicil"] = sc.execute("SELECT count(*) FROM sicil").fetchone()[0]; sconn.close()
    except Exception:
        stats["sicil"] = 0
    return jsonify(stats)

@app.route("/metrics")
def ep_metrics(): return jsonify({"durum": "ok", "endpoint_sayaclari": REQ_COUNTER})

@app.route("/uptime")
def ep_uptime(): return jsonify({"durum": "ok", "mesaj": "WROX API çalışıyor"})

@app.route("/admin/logs")
def ep_logs(): return jsonify({"durum": "ok", "son_istekler": REQ_LOGS[-100:]})

@app.route("/admin/backup")
def ep_backup():
    return send_file(DB_PATH, as_attachment=True, download_name="wrox_api.db") if os.path.exists(DB_PATH) else (jsonify({"hata": "DB yok"}), 404)

# ---------- DOCS / TELEGRAM / HOME ----------
@app.route("/telegram")
def ep_tg():
    html = """<!DOCTYPE html><html><head><meta charset="UTF-8"><title>WROX Telegram</title>
<style>*{margin:0;padding:0;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}
body{background:#000;color:#fff;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px}
.box{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:20px;padding:32px;max-width:420px;width:100%;text-align:center}
.logo{font-size:28px;font-weight:900;letter-spacing:5px;background:linear-gradient(90deg,#00d4ff,#a855f7,#ec4899);-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.tg-btn{display:flex;align-items:center;justify-content:center;gap:10px;width:100%;padding:16px;border-radius:14px;background:linear-gradient(135deg,#229ED9,#1c7fb0);color:#fff;text-decoration:none;font-weight:800;font-size:15px;margin-top:20px}
</style></head><body><div class="box"><div class="logo">WROX</div>
<a class="tg-btn" href="https://t.me/TELEGRAM_USERNAME_BURAYA" target="_blank">✈️ @TELEGRAM_USERNAME_BURAYA ile DM Aç</a></div></body></html>"""
    return html.replace("TELEGRAM_USERNAME_BURAYA", TELEGRAM_USERNAME)

@app.route("/docs")
def ep_docs():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    try:
        stats = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ["plaka","tc","gsm_tc","telekom","mernis","turknet"]}
    except Exception: stats = {}
    conn.close()
    try:
        sconn = sqlite3.connect(SICIL_DB); sc = sconn.cursor()
        stats["sicil"] = sc.execute("SELECT count(*) FROM sicil").fetchone()[0]; sconn.close()
    except Exception: stats["sicil"] = 0

    cards = [
        ("🔍 TC Sorgu", "TC ile birleşik tüm kayıtlar.", "/tc/18445070762"),
        ("👤 Ad Soyad + İl/İlçe", "Filtreli arama.", "/adsoyad?ad=ahmet&il=adana"),
        ("🚗 Plaka", "Plaka sorgu.", "/plaka/34KG4978"),
        ("📱 GSM → TC", "Telefondan TC.", "/gsmtc/5327151653"),
        ("📞 TC → GSM", "TC'den GSM.", "/tcgsm/18445070762"),
        ("📂 2015 Mernis", "Mernis kaydı.", "/2015mernis/tc/18445070762"),
        ("🌐 TürkNet", "TürkNet kaydı.", "/turknet/tc/10003416746"),
        ("⚖️ Sicil (Ad Soyad)", "Ad soyad ile sicil.", "/sicil/adsoyad?ad=berkay&soyad=gencturk"),
        ("⚖️ Sicil (TC)", "Avukat TC ile sicil.", "/sicil/tc/19402658634"),
        ("❤️ Sevgi (2 İsim)", "İki isim arası sevgi.", "/sevgi/Ahmet/Ayşe"),
        ("❤️ Sevgi (1 İsim)", "İsmin sevgi puanı.", "/sevgi/Ahmet"),
        ("🦶 Ayak Numarası", "TC'den ayak numarası.", "/ayak/18445070762"),
        ("🔎 Toplu Sorgu", "Tüm kaynaklardan birleşik.", "/toplu?ad=ahmet"),
        ("📄 Rapor (TC)", "TC için PDF rapor.", "/rapor/18445070762"),
        ("📄 Rapor (Ad Soyad)", "Ad soyad PDF raporu.", "/rapor/adsoyad?ad=ahmet&soyad=aydogdu"),
        ("🎓 Karne (TC)", "Eğlenceli kişi karnesi.", "/karne/18445070762"),
        ("✅ TC Doğrula", "TC doğrulama.", "/tc-dogrula/18445070762"),
        ("✅ IBAN Doğrula", "IBAN doğrulama.", "/iban-dogrula/TR330006100519786457841326"),
        ("🌍 OSINT IP", "IP bilgisi.", "/osint/ip/8.8.8.8"),
        ("🔎 OSINT DNS", "DNS kaydı.", "/osint/dns/google.com"),
        ("📄 OSINT Whois", "Whois/RDAP.", "/osint/whois/google.com"),
        ("🔐 SSL", "SSL sertifika.", "/osint/cert/google.com"),
        ("🧭 Subdomain", "CRT.sh subdomain.", "/osint/subdomain/google.com"),
        ("🧠 Teknoloji", "Teknoloji tespiti.", "/osint/technology/google.com"),
        ("🕰 Wayback", "Wayback snapshot.", "/osint/wayback/google.com"),
        ("📊 Stats", "Kayıt sayıları.", "/stats"),
        ("📈 Metrics", "Endpoint sayaçları.", "/metrics"),
    ]
    card_html = "".join(f"""<div class="card"><h2>{t}</h2><div class="desc">{d}</div>
    <a class="full-url" href="https://wrox-api.onrender.com{u}" target="_blank">https://wrox-api.onrender.com{u}</a>
    <div class="test-box"><button onclick="test('{u}')">Test Et</button></div><div class="res-box"></div></div>""" for t, d, u in cards)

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
.full-url{{display:block;color:#60a5fa;font-family:monospace;font-size:11px;margin:6px 0;word-break:break-all;text-decoration:none}}
.test-box button{{padding:10px 16px;border-radius:8px;border:none;background:#fff;color:#000;font-weight:700;font-size:13px;cursor:pointer}}
.res-box{{margin-top:10px;padding:12px;border-radius:8px;background:#000;border:1px solid #1a1a1a;font-family:monospace;font-size:11px;color:#aaa;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto;display:none}}
.res-box.show{{display:block}}
</style></head><body>
<div class="top"><h1>WROX API</h1><span>DOKÜMANTASYON</span></div>
<div class="wrap"><div class="stats">
<div class="stat"><b>{stats.get("plaka",0):,}</b><small>Plaka</small></div>
<div class="stat"><b>{stats.get("tc",0):,}</b><small>TC Bilgi</small></div>
<div class="stat"><b>{stats.get("gsm_tc",0):,}</b><small>GSM → TC</small></div>
<div class="stat"><b>{stats.get("mernis",0):,}</b><small>2015 Mernis</small></div>
<div class="stat"><b>{stats.get("turknet",0):,}</b><small>TürkNet</small></div>
<div class="stat"><b>{stats.get("telekom",0):,}</b><small>Telekom</small></div>
<div class="stat"><b>{stats.get("sicil",0):,}</b><small>Sicil</small></div>
</div>{card_html}</div>
<script>async function test(path){{const box=event.target.closest(".card").querySelector(".res-box");box.classList.add("show");box.textContent="⏳ Sorgulanıyor...";try{{const res=await fetch(path);box.textContent=JSON.stringify(await res.json(),null,2);}}catch(e){{box.textContent="❌ "+e.message;}}}}</script></body></html>"""

@app.route("/")
def ep_home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p><a href='/docs' style='color:#4ade80'>/docs</a> | <a href='/telegram' style='color:#229ED9'>/telegram</a></p></body>"

def keep_alive():
    time.sleep(15)
    while True:
        try:
            if API_URL: requests.get(API_URL.rstrip("/"), timeout=15)
        except Exception: pass
        time.sleep(300)

threading.Thread(target=keep_alive, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
