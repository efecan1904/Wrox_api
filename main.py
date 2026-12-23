import os, re, sqlite3, json, zipfile, threading, time, requests, io, hashlib, ssl, socket
from flask import Flask, jsonify, request
from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS

app = Flask(__name__)
DB_PATH = "wrox_api.db"

PLAKA_FILE = "Newton_Plaka_Data.txt"
TC_FILE = "150k data tc ad soyad adres.txt"
TELEKOM_FILE = "Turk_Telekom_Data_NewtonCheck.txt"
MERNS_ZIP = "2015mernisdata.zip"
TURKNET_ZIP = "Türknetdata.zip"

TELEGRAM_USERNAME = "exercan"
BOT_TOKEN = "9065024240:AAHJX2JFAC27GWYSlllJyk8c3q7JVUmvIys"
ADMIN_CHAT_ID = 9018995687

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
threading.Thread(target=keep_alive, daemon=True).start()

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
    odd_sum = sum(digits[0:9:2]); even_sum = sum(digits[1:8:2])
    if (odd_sum * 7 - even_sum) % 10 != digits[9]: return False
    if sum(digits[0:10]) % 10 != digits[10]: return False
    return True

def iban_valid(iban):
    iban = re.sub(r"\s+", "", iban).upper()
    if len(iban) != 26 or not iban.startswith("TR"): return False
    rearranged = iban[4:] + iban[:4]
    numeric = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    try: return int(numeric) % 97 == 1
    except: return False

def ip_info(ip):
    try:
        r = requests.get(f"http://ip-api.com/json/{ip}?fields=status,country,regionName,city,isp,org,as,query,lat,lon,timezone,proxy,hosting,mobile", timeout=10)
        return r.json()
    except Exception as e: return {"hata": str(e)}

def dns_lookup(domain, rtype="A"):
    try:
        r = requests.get(f"https://dns.google/resolve?name={domain}&type={rtype}", timeout=10)
        j = r.json()
        return {"domain": domain, "type": rtype, "answers": [a.get("data") for a in j.get("Answer", [])]}
    except Exception as e: return {"hata": str(e)}

def dns_full(domain):
    out = {}
    for rtype in ("A", "AAAA", "MX", "TXT", "NS", "SOA"):
        out[rtype] = dns_lookup(domain, rtype).get("answers", [])
    return {"domain": domain, "dns": out}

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
                from datetime import datetime
                dt = datetime.fromisoformat(date.replace("Z", "+00:00"))
                return {"domain": domain, "kayit": date, "yas_yil": (datetime.now(dt.tzinfo) - dt).days // 365}
            except: return {"domain": domain, "kayit": date}
    return {"domain": domain, "kayit": "bulunamadı"}

def email_breach(email):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breachedaccount/{email}?truncateResponse=false",
                         headers={"User-Agent": "WROX-OSINT"}, timeout=10)
        if r.status_code == 200: return r.json()
        if r.status_code == 404: return {"durum": "temiz", "email": email, "breach": []}
        if r.status_code == 429: return {"hata": "Rate limit (HIBP)"}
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
        if r.status_code != 200: return {"hata": f"HTTP {r.status_code}"}
        return {"domain": domain, "robots": r.text[:2000]}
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
        t = r.text.lower(); teknolojiler = []
        if "wp-content" in t or "wp-includes" in t: teknolojiler.append("WordPress")
        if "shopify" in t: teknolojiler.append("Shopify")
        if "cloudflare" in t or "cf-ray" in str(r.headers).lower(): teknolojiler.append("Cloudflare")
        if "jquery" in t: teknolojiler.append("jQuery")
        if "bootstrap" in t: teknolojiler.append("Bootstrap")
        if "react" in t: teknolojiler.append("React")
        if "next.js" in t or "__next_data__" in t: teknolojiler.append("Next.js")
        if "laravel" in t: teknolojiler.append("Laravel")
        if "nginx" in r.headers.get("Server", "").lower(): teknolojiler.append("Nginx")
        if "apache" in r.headers.get("Server", "").lower(): teknolojiler.append("Apache")
        return {"domain": domain, "server": r.headers.get("Server", ""), "teknolojiler": teknolojiler}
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
        r = requests.get(f"http://web.archive.org/cdx/search/cdx?url={domain}/*&output=json&limit=5&collapse=urlkey", timeout=20)
        j = r.json()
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
    if len(g) != 10: return {"hata": "GSM 10 haneli olmalı (5xx...)"}
    p3 = g[:3]
    turkcell = {"530","531","532","533","534","535","536","537","538","539","561"}
    vodafone = {"540","541","542","543","544","545","546","547","548","549"}
    tt = {"500","501","502","503","504","505","506","507","508","509","550","551","552","553","554","555","556","559"}
    if p3 in turkcell: op = "Turkcell"
    elif p3 in vodafone: op = "Vodafone"
    elif p3 in tt: op = "Türk Telekom"
    else: op = "Bilinmiyor"
    return {"gsm": g, "operator": op, "onek": p3}

def url_info(url):
    try:
        if not url.startswith(("http://", "https://")): url = "https://" + url
        r = requests.get(url, timeout=15, headers={"User-Agent": "WROX-OSINT/1.0"})
        m = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.I | re.S)
        desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', r.text, re.I)
        favicon = re.search(r'<link[^>]+rel=["\'][^"\']*icon[^"\']*["\'][^>]+href=["\'](.*?)["\']', r.text, re.I)
        fav_url = ""
        if favicon:
            fav_url = favicon.group(1)
            if fav_url.startswith("//"): fav_url = "https:" + fav_url
            elif fav_url.startswith("/"): fav_url = url.rstrip("/") + fav_url
        return {"url": url, "status": r.status_code, "title": m.group(1).strip() if m else "",
                "description": desc.group(1).strip() if desc else "", "favicon": fav_url}
    except Exception as e: return {"hata": str(e)}

def subdomains_crtsh(domain):
    try:
        r = requests.get(f"https://crt.sh/?q=%25.{domain}&output=json", timeout=25)
        if r.status_code != 200: return {"hata": f"crt.sh {r.status_code}"}
        data = r.json(); subs = set()
        for item in data:
            for name in item.get("name_value", "").split("\n"):
                name = name.strip().lower()
                if name.endswith(domain) and "*" not in name: subs.add(name)
        return {"domain": domain, "toplam": len(subs), "subdomain": sorted(list(subs))[:100]}
    except Exception as e: return {"hata": str(e)}

def domain_breach(domain):
    try:
        r = requests.get(f"https://haveibeenpwned.com/api/v3/breaches?domain={domain}",
                         headers={"User-Agent": "WROX-OSINT"}, timeout=15)
        if r.status_code == 200: return {"durum": "ok", "domain": domain, "sizinti": r.json()}
        return {"hata": f"HIBP {r.status_code}"}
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
        out["exif"] = data or "yok"
        out["gps"] = gps or "yok"
        out["ters_arama_linkleri"] = {"google_lens": "https://lens.google.com/",
                                      "yandex": "https://yandex.com/images/search?rpt=imageview",
                                      "tineye": "https://tineye.com/"}
        return out
    except Exception as e: return {"hata": str(e)}

def abuse_check(ip):
    try:
        r = requests.get(f"https://api.abuseipdb.com/api/v2/check?ipAddress={ip}",
                         headers={"Accept": "application/json"}, timeout=10)
        if r.status_code == 401: return {"hata": "AbuseIPDB API key gerekli"}
        return r.json()
    except Exception as e: return {"hata": str(e)}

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
    g = norm_gsm(gsm); tc = find_tc_by_gsm(g)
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
    tc = re.sub(r"\D", "", tc); gsms = find_gsms_by_tc(tc)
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

    sql_m = "SELECT * FROM mernis WHERE 1=1"; pm = []
    if ad: sql_m += " AND UPPER(ad) LIKE ?"; pm.append(f"%{ad}%")
    if soyad: sql_m += " AND UPPER(soyad) LIKE ?"; pm.append(f"%{soyad}%")
    if il: sql_m += " AND UPPER(il) LIKE ?"; pm.append(f"%{il}%")
    if ilce: sql_m += " AND UPPER(ilce) LIKE ?"; pm.append(f"%{ilce}%")
    if mahalle: sql_m += " AND UPPER(mahalle) LIKE ?"; pm.append(f"%{mahalle}%")
    if cadde: sql_m += " AND UPPER(cadde) LIKE ?"; pm.append(f"%{cadde}%")
    if cinsiyet: sql_m += " AND UPPER(cinsiyet) = ?"; pm.append(cinsiyet)
    sql_m += f" LIMIT {limit} OFFSET {offset}"
    m_res = query_db(sql_m, pm)

    base = f"%{ad or soyad}%"; ptc = [base]
    sql_tc = "SELECT * FROM tc WHERE UPPER(adsoyad) LIKE ?"
    if soyad: sql_tc += " AND UPPER(adsoyad) LIKE ?"; ptc.append(f"%{soyad}%")
    if il: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{il}%")
    if ilce: sql_tc += " AND UPPER(adres) LIKE ?"; ptc.append(f"%{ilce}%")
    sql_tc += f" LIMIT {limit} OFFSET {offset}"
    tc_res = query_db(sql_tc, ptc)

    sql_tn = "SELECT * FROM turknet WHERE UPPER(ad) LIKE ?"; ptn = [f"%{ad or soyad}%"]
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
    sql = "SELECT * FROM turknet WHERE 1=1"; params = []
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
    sql = "SELECT * FROM telekom WHERE UPPER(adsoyad) LIKE ?"; params = [f"%{ad}%"]
    if il: sql += " AND UPPER(adres) LIKE ?"; params.append(f"%{il}%")
    sql += f" LIMIT {limit}"
    res = query_db(sql, params)
    if res: return jsonify({"durum": "ok", "kaynak": "telekom", "toplam": len(res), "sonuc": res})
    return jsonify({"hata": "Kayıt yok"}), 404

@app.route("/tc-dogrula/<tc>")
def ep_tc_dogrula(tc): return jsonify({"tc": re.sub(r"\D", "", tc), "gecerli": tc_valid(tc)})

@app.route("/iban-dogrula/<iban>")
def ep_iban_dogrula(iban): return jsonify({"iban": re.sub(r"\s+", "", iban).upper(), "gecerli": iban_valid(iban)})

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
    for r in query_db("SELECT DISTINCT ilce FROM mernis WHERE UPPER(il) = ?", (il,)):
        if r["ilce"]: ilceler.add(r["ilce"])
    for r in query_db("SELECT DISTINCT ilce FROM turknet WHERE UPPER(il) = ?", (il,)):
        if r["ilce"]: ilceler.add(r["ilce"])
    return jsonify({"il": il, "ilce_sayisi": len(ilceler), "ilceler": sorted(list(ilceler))})

@app.route("/adres-coz")
def ep_adres_coz():
    metin = request.args.get("metin", "").strip()
    if not metin: return jsonify({"hata": "metin gerekli"}), 400
    il_list = ["ADANA","ADIYAMAN","AFYON","AĞRI","AMASYA","ANKARA","ANTALYA","ARTVİN","AYDIN","BALIKESİR","BİLECİK","BİNGÖL","BİTLİS","BOLU","BURDUR","BURSA","ÇANAKKALE","ÇANKIRI","ÇORUM","DENİZLİ","DİYARBAKIR","EDİRNE","ELAZIĞ","ERZİNCAN","ERZURUM","ESKİŞEHİR","GAZİANTEP","GİRESUN","GÜMÜŞHANE","HAKKARİ","HATAY","ISPARTA","MERSİN","İSTANBUL","İZMİR","KARS","KASTAMONU","KAYSERİ","KIRKLARELİ","KIRŞEHİR","KOCAELİ","KONYA","KÜTAHYA","MALATYA","MANİSA","KAHRAMANMARAŞ","MARDİN","MUĞLA","MUŞ","NEVŞEHİR","NİĞDE","ORDU","RİZE","SAKARYA","SAMSUN","SİİRT","SİNOP","SİVAS","TEKİRDAĞ","TOKAT","TRABZON","TUNCELİ","ŞANLIURFA","UŞAK","VAN","YOZGAT","ZONGULDAK","AKSARAY","BAYBURT","KARAMAN","KIRIKKALE","BATMAN","ŞIRNAK","BARTIN","ARDAHAN","IĞDIR","YALOVA","KARABÜK","KİLİS","OSMANİYE","DÜZCE"]
    ust = metin.upper()
    bulunan_il = next((i for i in il_list if i in ust), None)
    ilce = ""
    if bulunan_il:
        for m in re.finditer(r"([A-ZÇĞİÖŞÜa-zçğıöşü ]+?)\s*/\s*" + re.escape(bulunan_il), ust):
            ilce = m.group(1).strip().split()[-1]; break
    return jsonify({"metin": metin, "il": bulunan_il, "ilce": ilce})

@app.route("/osint/ip/<ip>")
def ep_osint_ip(ip): return jsonify({"durum": "ok", "sonuc": ip_info(ip)})

@app.route("/osint/dns/<domain>")
def ep_osint_dns(domain):
    rtype = request.args.get("type", "A").upper()
    if rtype not in ("A", "AAAA", "MX", "TXT", "NS", "CNAME", "SOA"): rtype = "A"
    return jsonify({"durum": "ok", "sonuc": dns_lookup(domain, rtype)})

@app.route("/osint/dns-full/<domain>")
def ep_osint_dns_full(domain): return jsonify({"durum": "ok", "sonuc": dns_full(domain)})

@app.route("/osint/whois/<domain>")
def ep_osint_whois(domain): return jsonify({"durum": "ok", "sonuc": whois_rdap(domain)})

@app.route("/osint/domain-yas/<domain>")
def ep_osint_domain_yas(domain): return jsonify({"durum": "ok", "sonuc": domain_yas(domain)})

@app.route("/osint/email/<email>")
def ep_osint_email(email): return jsonify({"durum": "ok", "sonuc": email_breach(email)})

@app.route("/osint/email-format/<email>")
def ep_osint_email_format(email): return jsonify({"durum": "ok", "sonuc": email_format(email)})

@app.route("/osint/photo", methods=["POST"])
def ep_osint_photo():
    if "file" not in request.files: return jsonify({"hata": "Dosya yok"}), 400
    f = request.files["file"]
    if f.filename == "": return jsonify({"hata": "Boş dosya"}), 400
    return jsonify({"durum": "ok", "sonuc": photo_osint(f.read(), f.filename)})

@app.route("/osint/gsm-tasiyici/<gsm>")
def ep_osint_gsm(gsm): return jsonify({"durum": "ok", "sonuc": gsm_operator(gsm)})

@app.route("/osint/url")
def ep_osint_url():
    u = request.args.get("u", "").strip()
    if not u: return jsonify({"hata": "u gerekli"}), 400
    return jsonify({"durum": "ok", "sonuc": url_info(u)})

@app.route("/osint/cert/<domain>")
def ep_osint_cert(domain): return jsonify({"durum": "ok", "sonuc": ssl_zincir(domain)})

@app.route("/osint/subdomain/<domain>")
def ep_osint_sub(domain): return jsonify({"durum": "ok", "sonuc": subdomains_crtsh(domain)})

@app.route("/osint/domain-breach/<domain>")
def ep_osint_dbreach(domain): return jsonify({"durum": "ok", "sonuc": domain_breach(domain)})

@app.route("/osint/abuse/<ip>")
def ep_osint_abuse(ip): return jsonify({"durum": "ok", "sonuc": abuse_check(ip)})

@app.route("/osint/http-metot/<path:url>")
def ep_osint_http(url): return jsonify({"durum": "ok", "sonuc": http_metot(url)})

@app.route("/osint/robots/<domain>")
def ep_osint_robots(domain): return jsonify({"durum": "ok", "sonuc": robots_txt(domain)})

@app.route("/osint/sitemap/<domain>")
def ep_osint_sitemap(domain): return jsonify({"durum": "ok", "sonuc": sitemap_xml(domain)})

@app.route("/osint/technology/<domain>")
def ep_osint_tech(domain): return jsonify({"durum": "ok", "sonuc": technology(domain)})

@app.route("/osint/social-meta")
def ep_osint_social_meta():
    u = request.args.get("url", "").strip()
    if not u: return jsonify({"hata": "url gerekli"}), 400
    return jsonify({"durum": "ok", "sonuc": social_meta(u)})

@app.route("/osint/wayback/<domain>")
def ep_osint_wayback(domain): return jsonify({"durum": "ok", "sonuc": wayback(domain)})

@app.route("/osint/reverse-whois/<email>")
def ep_osint_rwhois(email): return jsonify({"durum": "ok", "sonuc": reverse_whois(email)})

@app.route("/osint/ip-bulk", methods=["POST"])
def ep_osint_ip_bulk():
    data = request.json or {}
    ipler = data.get("ipler", [])
    if not isinstance(ipler, list) or not ipler: return jsonify({"hata": "ipler listesi gerekli"}), 400
    return jsonify({"durum": "ok", "toplam": len(ipler[:50]), "sonuc": {ip: ip_info(ip) for ip in ipler[:50]}})

@app.route("/telegram")
def page_telegram():
    html = """<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WROX - Telegram</title>
<style>
*{margin:0;padding:0;box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif}
body{background:#000;color:#fff;min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px}
.box{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:20px;padding:32px;max-width:420px;width:100%;text-align:center}
.logo{font-size:28px;font-weight:900;letter-spacing:5px;background:linear-gradient(90deg,#00d4ff,#a855f7,#ec4899);-webkit-background-clip:text;-webkit-text-fill-color:transparent;margin-bottom:6px}
.sub{font-size:11px;color:#555;letter-spacing:2px;margin-bottom:26px}
.tg-btn{display:flex;align-items:center;justify-content:center;gap:10px;width:100%;padding:16px;border-radius:14px;background:linear-gradient(135deg,#229ED9,#1c7fb0);color:#fff;text-decoration:none;font-weight:800;font-size:15px;margin-bottom:12px;border:none;cursor:pointer}
textarea,input{width:100%;padding:12px;border-radius:10px;border:1px solid #222;background:#000;color:#fff;font-size:14px;outline:none;margin-bottom:10px}
.send-btn{width:100%;padding:14px;border-radius:12px;border:none;background:#fff;color:#000;font-weight:800;font-size:14px;cursor:pointer}
.msg{margin-top:12px;font-size:13px;color:#4ade80;min-height:18px}
</style>
</head>
<body>
<div class="box">
  <div class="logo">WROX</div>
  <div class="sub">TELEGRAM İLETİŞİM</div>
  <a class="tg-btn" href="https://t.me/TELEGRAM_USERNAME_BURAYA" target="_blank">✈️ DM Aç</a>
  <div style="margin-top:18px;text-align:left">
    <textarea id="mesaj" rows="3" placeholder="Mesajını yaz..."></textarea>
    <input id="isim" placeholder="Adın (opsiyonel)">
    <button class="send-btn" onclick="gonder()">Mesajı Gönder ➤</button>
    <div class="msg" id="msg"></div>
  </div>
</div>
<script>
async function gonder() {
  const mesaj = document.getElementById("mesaj").value.trim();
  const isim = document.getElementById("isim").value.trim();
  const m = document.getElementById("msg");
  if (!mesaj) { m.textContent = "Mesaj boş"; return; }
  m.textContent = "⏳ Gönderiliyor...";
  const r = await fetch("/api/telegram-gonder", {
    method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({mesaj, isim})
  });
  const d = await r.json();
  m.textContent = d.durum === "ok" ? "✅ Gönderildi!" : "❌ " + d.hata;
}
</script>
</body>
</html>"""
    return html.replace("TELEGRAM_USERNAME_BURAYA", TELEGRAM_USERNAME)

@app.route("/api/telegram-gonder", methods=["POST"])
def ep_tg_gonder():
    data = request.json or {}
    mesaj = data.get("mesaj", "").strip()
    isim = data.get("isim", "").strip()
    if not mesaj: return jsonify({"hata": "mesaj gerekli"}), 400
    ip = request.headers.get("X-Forwarded-For", request.remote_addr).split(",")[0].strip()
    text = f"📩 <b>Yeni Mesaj</b>\n\n👤 <b>İsim:</b> {isim or 'Bilinmiyor'}\n🌐 <b>IP:</b> <code>{ip}</code>\n\n💬 {mesaj}"
    try:
        r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                          json={"chat_id": ADMIN_CHAT_ID, "text": text, "parse_mode": "HTML"}, timeout=15)
        j = r.json()
        if j.get("ok"): return jsonify({"durum": "ok", "mesaj": "Telegram'a gönderildi"})
        return jsonify({"hata": j.get("description", "Telegram hatası")}), 500
    except Exception as e: return jsonify({"hata": str(e)}), 500

@app.route("/docs")
def api_docs():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    try:
        stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    except: stats = {}
    conn.close()

    def stat_card(name, count):
        return f'<div class="stat"><b>{count:,}</b><small>{name}</small></div>'

    def card(title, desc, endpoint, full_url, inputs, btn_call, is_file=False):
        if is_file:
            inp_html = '<input type="file" id="fileIn" accept="image/*">'
            btn_call = "testPhoto()"
        else:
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
    cards += card("🔍 TC Sorgu", "TC ile birleşik tüm kayıtlar.", "GET /tc/&lt;TC&gt;", "https://wrox-api.onrender.com/tc/18445070762", [("tcIn","TC","18445070762")], "test('/tc/'+tcIn.value)")
    cards += card("👤 Ad Soyad + İl/İlçe", "Filtreli arama.", "GET /adsoyad?ad=&amp;il=", "https://wrox-api.onrender.com/adsoyad?ad=ahmet&il=adana", [("adIn","Ad","ahmet"),("soyadIn","Soyad","aydoğdu"),("ilIn","İl","adana")], "test('/adsoyad?ad='+encodeURIComponent(adIn.value)+'&soyad='+encodeURIComponent(soyadIn.value)+'&il='+encodeURIComponent(ilIn.value))")
    cards += card("🚗 Plaka", "Plaka sorgu.", "GET /plaka/&lt;PLAKA&gt;", "https://wrox-api.onrender.com/plaka/34KG4978", [("plakaIn","Plaka","34KG4978")], "test('/plaka/'+plakaIn.value)")
    cards += card("📱 GSM → TC", "Telefondan TC.", "GET /gsmtc/&lt;GSM&gt;", "https://wrox-api.onrender.com/gsmtc/5327151653", [("gsmIn","GSM","5327151653")], "test('/gsmtc/'+gsmIn.value)")
    cards += card("📞 TC → GSM", "TC'den GSM.", "GET /tcgsm/&lt;TC&gt;", "https://wrox-api.onrender.com/tcgsm/18445070762", [("tcgsmIn","TC","18445070762")], "test('/tcgsm/'+tcgsmIn.value)")
    cards += card("📂 2015 Mernis", "Mernis kaydı.", "GET /2015mernis/tc/&lt;TC&gt;", "https://wrox-api.onrender.com/2015mernis/tc/18445070762", [("mIn","TC","18445070762")], "test('/2015mernis/tc/'+mIn.value)")
    cards += card("🌐 TürkNet", "TürkNet kaydı.", "GET /turknet/tc/&lt;TC&gt;", "https://wrox-api.onrender.com/turknet/tc/10003416746", [("tnIn","TC","10003416746")], "test('/turknet/tc/'+tnIn.value)")
    cards += card("✅ TC Doğrula", "TC doğrulama.", "GET /tc-dogrula/&lt;TC&gt;", "https://wrox-api.onrender.com/tc-dogrula/18445070762", [("tcdIn","TC","18445070762")], "test('/tc-dogrula/'+tcdIn.value)")
    cards += card("✅ IBAN Doğrula", "IBAN doğrulama.", "GET /iban-dogrula/&lt;IBAN&gt;", "https://wrox-api.onrender.com/iban-dogrula/TR330006100519786457841326", [("ibanIn","IBAN","TR330006100519786457841326")], "test('/iban-dogrula/'+ibanIn.value)")
    cards += card("🚗 Plaka İl", "İl koduna göre plakalar.", "GET /plaka-il/&lt;il&gt;", "https://wrox-api.onrender.com/plaka-il/34", [("ilIn2","İl Kodu","34")], "test('/plaka-il/'+ilIn2.value)")
    cards += card("📍 İl-İlçe", "İldeki ilçeler.", "GET /il-ilce/&lt;il&gt;", "https://wrox-api.onrender.com/il-ilce/ADANA", [("ilceIn","İl","ADANA")], "test('/il-ilce/'+ilceIn.value)")
    cards += card("🔎 Adres Çöz", "Serbest adresten il/ilçe.", "GET /adres-coz?metin=", "https://wrox-api.onrender.com/adres-coz?metin=Kadıköy/İSTANBUL", [("adresIn","Adres","Kadıköy/İSTANBUL")], "test('/adres-coz?metin='+encodeURIComponent(adresIn.value))")
    cards += card("🌍 OSINT IP", "IP konum/sağlayıcı.", "GET /osint/ip/&lt;IP&gt;", "https://wrox-api.onrender.com/osint/ip/8.8.8.8", [("ipIn","IP","8.8.8.8")], "test('/osint/ip/'+ipIn.value)")
    cards += card("🔎 OSINT DNS", "DNS kaydı.", "GET /osint/dns/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/dns/google.com", [("dIn","Domain","google.com")], "test('/osint/dns/'+dIn.value)")
    cards += card("🔎 OSINT DNS Full", "A/AAAA/MX/TXT/NS/SOA.", "GET /osint/dns-full/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/dns-full/google.com", [("dfIn","Domain","google.com")], "test('/osint/dns-full/'+dfIn.value)")
    cards += card("📄 OSINT Whois", "Domain kayıt bilgisi.", "GET /osint/whois/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/whois/google.com", [("wIn","Domain","google.com")], "test('/osint/whois/'+wIn.value)")
    cards += card("⏳ Domain Yaşı", "Domain yaşı (RDAP).", "GET /osint/domain-yas/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/domain-yas/google.com", [("dyIn","Domain","google.com")], "test('/osint/domain-yas/'+dyIn.value)")
    cards += card("📧 E-posta Sızıntı", "HIBP breach.", "GET /osint/email/&lt;email&gt;", "https://wrox-api.onrender.com/osint/email/test@example.com", [("eIn","E-posta","test@example.com")], "test('/osint/email/'+eIn.value)")
    cards += card("📧 E-posta Format", "Format + MX kontrol.", "GET /osint/email-format/&lt;email&gt;", "https://wrox-api.onrender.com/osint/email-format/test@example.com", [("efIn","E-posta","test@example.com")], "test('/osint/email-format/'+efIn.value)")
    cards += card("📸 Fotoğraf OSINT", "EXIF + GPS + ters arama linkleri.", "POST /osint/photo", "https://wrox-api.onrender.com/osint/photo", [], "testPhoto()", is_file=True)
    cards += card("📞 GSM Operatör", "Numara operatörü.", "GET /osint/gsm-tasiyici/&lt;GSM&gt;", "https://wrox-api.onrender.com/osint/gsm-tasiyici/5327151653", [("gsmOpIn","GSM","5327151653")], "test('/osint/gsm-tasiyici/'+gsmOpIn.value)")
    cards += card("🌐 URL Bilgi", "Title/desc/favicon.", "GET /osint/url?u=", "https://wrox-api.onrender.com/osint/url?u=google.com", [("urlIn","URL","google.com")], "test('/osint/url?u='+encodeURIComponent(urlIn.value))")
    cards += card("🔐 SSL Zincir", "SSL sertifika detayları.", "GET /osint/cert/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/cert/google.com", [("certIn","Domain","google.com")], "test('/osint/cert/'+certIn.value)")
    cards += card("🧭 Subdomain", "CRT.sh subdomain.", "GET /osint/subdomain/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/subdomain/google.com", [("subIn","Domain","google.com")], "test('/osint/subdomain/'+subIn.value)")
    cards += card("📧 Domain Breach", "HIBP domain sızıntı.", "GET /osint/domain-breach/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/domain-breach/adobe.com", [("dbIn","Domain","adobe.com")], "test('/osint/domain-breach/'+dbIn.value)")
    cards += card("🛡 AbuseIPDB", "IP abuse (key gerekir).", "GET /osint/abuse/&lt;ip&gt;", "https://wrox-api.onrender.com/osint/abuse/8.8.8.8", [("abIn","IP","8.8.8.8")], "test('/osint/abuse/'+abIn.value)")
    cards += card("🛠 HTTP Metot", "OPTIONS metotları.", "GET /osint/http-metot/&lt;url&gt;", "https://wrox-api.onrender.com/osint/http-metot/google.com", [("hmIn","URL","google.com")], "test('/osint/http-metot/'+hmIn.value)")
    cards += card("🤖 Robots.txt", "robots.txt içeriği.", "GET /osint/robots/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/robots/google.com", [("robIn","Domain","google.com")], "test('/osint/robots/'+robIn.value)")
    cards += card("🗺 Sitemap.xml", "Sitemap URL listesi.", "GET /osint/sitemap/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/sitemap/google.com", [("smIn","Domain","google.com")], "test('/osint/sitemap/'+smIn.value)")
    cards += card("🧠 Teknoloji Tespiti", "WordPress/Shopify/Cloudflare.", "GET /osint/technology/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/technology/google.com", [("techIn","Domain","google.com")], "test('/osint/technology/'+techIn.value)")
    cards += card("🔗 Social Meta", "OpenGraph / Twitter Card.", "GET /osint/social-meta?url=", "https://wrox-api.onrender.com/osint/social-meta?url=google.com", [("socialIn","URL","google.com")], "test('/osint/social-meta?url='+encodeURIComponent(socialIn.value))")
    cards += card("🕰 Wayback", "Wayback Machine snapshot.", "GET /osint/wayback/&lt;domain&gt;", "https://wrox-api.onrender.com/osint/wayback/google.com", [("wbIn","Domain","google.com")], "test('/osint/wayback/'+wbIn.value)")
    cards += card("🔁 Reverse Whois", "E-posta ile domain arama.", "GET /osint/reverse-whois/&lt;email&gt;", "https://wrox-api.onrender.com/osint/reverse-whois/test@example.com", [("rwIn","E-posta","test@example.com")], "test('/osint/reverse-whois/'+rwIn.value)")
    cards += card("✈️ Telegram DM", "Mesaj gönder veya @exercan'a DM aç.", "GET /telegram", "https://wrox-api.onrender.com/telegram", [], "location.href='/telegram'")
    cards += card("📊 Stats", "Kayıt sayıları.", "GET /stats", "https://wrox-api.onrender.com/stats", [], "test('/stats')")
    cards += card("❤️ Health", "API sağlık.", "GET /health", "https://wrox-api.onrender.com/health", [], "test('/health')")

    codes = '''
    <div class="code-card">
      <div class="code-head"><h3>🐍 Python requests Örneği</h3><button class="copy-btn" onclick="copyCode(this)">Kopyala</button></div>
<pre>import requests
BASE = "https://wrox-api.onrender.com"

print(requests.get(f"{BASE}/tc/18445070762").json())
print(requests.get(f"{BASE}/adsoyad", params={"ad":"ahmet","il":"adana"}).json())
print(requests.get(f"{BASE}/plaka/34KG4978").json())
print(requests.get(f"{BASE}/gsmtc/5327151653").json())
print(requests.get(f"{BASE}/tcgsm/18445070762").json())
print(requests.get(f"{BASE}/2015mernis/tc/18445070762").json())
print(requests.get(f"{BASE}/turknet/tc/10003416746").json())
print(requests.get(f"{BASE}/stats").json())</pre>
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

async function tcSorgu(tc) {
  const r = await fetch(`${BASE}/tc/${tc}`);
  console.log(await r.json());
}

async function plaka(plaka) {
  const r = await fetch(`${BASE}/plaka/${plaka}`);
  console.log(await r.json());
}

tcSorgu("18445070762");</pre>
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
    async function sorgula() {
      const tc = document.getElementById("tc").value;
      const res = await fetch("https://wrox-api.onrender.com/tc/" + tc);
      const data = await res.json();
      document.getElementById("sonuc").textContent = JSON.stringify(data, null, 2);
    }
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
    r = requests.get(f"{API}/tc/{tc}", timeout=20).json()
    if r.get("durum") == "ok":
        await update.message.reply_text(str(r)[:4000])
    else:
        await update.message.reply_text("Kayıt yok")

app = Application.builder().token(TOKEN).build()
app.add_handler(CommandHandler("tc", tc_sorgu))
app.run_polling()</pre>
    </div>'''

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>WROX API - Dokümantasyon & OSINT</title>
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
.test-box input[type=file]{{padding:8px}}
.test-box button{{padding:10px 16px;border-radius:8px;border:none;background:#fff;color:#000;font-weight:700;font-size:13px;cursor:pointer}}
.test-box button:active{{transform:scale(.97)}}
.res-box{{margin-top:10px;padding:12px;border-radius:8px;background:#000;border:1px solid #1a1a1a;font-family:monospace;font-size:11px;color:#aaa;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow:auto;display:none}}
.res-box.show{{display:block}}
.code-card{{background:#0a0a0a;border:1px solid #1a1a1a;border-radius:14px;padding:16px;margin-bottom:14px}}
.code-head{{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}}
.code-head h3{{font-size:14px;font-weight:700}}
.copy-btn{{background:#161616;border:1px solid #2a2a2a;color:#aaa;font-size:11px;padding:5px 12px;border-radius:6px;cursor:pointer}}
pre{{background:#000;border:1px solid #1a1a1a;border-radius:10px;padding:14px;font-family:monospace;font-size:11px;color:#bbb;overflow-x:auto;white-space:pre-wrap;word-break:break-word;max-height:300px}}
</style>
</head>
<body>
<div class="top"><h1>WROX API</h1><span>DOKÜMANTASYON & OSINT</span></div>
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
  }} catch (e) {{ box.textContent = "❌ " + e.message; }}
}}

async function testPhoto() {{
  const card = event.target.closest(".card");
  const box = card.querySelector(".res-box");
  const fileIn = document.getElementById("fileIn");
  if (!fileIn || !fileIn.files.length) return alert("Fotoğraf seç");
  box.classList.add("show");
  box.textContent = "⏳ Analiz ediliyor...";
  const fd = new FormData();
  fd.append("file", fileIn.files[0]);
  try {{
    const res = await fetch("/osint/photo", {{ method: "POST", body: fd }});
    box.textContent = JSON.stringify(await res.json(), null, 2);
  }} catch (e) {{ box.textContent = "❌ " + e.message; }}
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

@app.route("/stats")
def ep_stats():
    conn = sqlite3.connect(DB_PATH); c = conn.cursor()
    stats = {tbl: c.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0] for tbl in ["plaka", "tc", "gsm_tc", "telekom", "mernis", "turknet"]}
    conn.close(); return jsonify(stats)

@app.route("/health")
def ep_health(): return jsonify({"durum": "ok", "mesaj": "WROX API çalışıyor"})

@app.route("/ip")
def ep_ip():
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    if "," in ip: ip = ip.split(",")[0].strip()
    return jsonify({"durum": "ok", "ip": ip, "user_agent": request.headers.get("User-Agent", "")})

@app.route("/")
def home():
    return "<body style='background:#000;color:#fff;font-family:sans-serif;padding:40px'><h1>WROX API</h1><p><a href='/docs' style='color:#4ade80'>/docs</a> | <a href='/telegram' style='color:#229ED9'>/telegram</a> | <a href='/stats' style='color:#4ade80'>/stats</a></p></body>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
