"""Small helpers: dates, rupee amounts, text cleaning, OCR with a file-hash cache."""
import hashlib
import json
import os
import re
import subprocess
from datetime import date, datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.environ.get("CACHE_DIR", os.path.join(APP_DIR, "cache"))
os.makedirs(os.path.join(CACHE_DIR, "ocr"), exist_ok=True)

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
TODAY = date.fromisoformat(os.environ.get("SCENARIO_DATE", "2026-12-18"))

DATE_WORDS = re.compile(r"(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})")
DATE_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
DATE_DMY = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")


def parse_date(s):
    """Return the first date found in s (dd Month yyyy, yyyy-mm-dd or dd/mm/yyyy), else None."""
    if not s:
        return None
    s = str(s)
    m = DATE_WORDS.search(s)
    if m and m.group(2).lower() in MONTHS:
        return date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))
    m = DATE_ISO.search(s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = DATE_DMY.search(s)
    if m:
        y = int(m.group(3))
        y += 2000 if y < 100 else 0
        return date(y, int(m.group(2)), int(m.group(1)))
    return None


def all_dates(s):
    out = []
    for m in DATE_WORDS.finditer(s or ""):
        if m.group(2).lower() in MONTHS:
            out.append(date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1))))
    return out


def fmt_date(d):
    return f"{d.day} {d.strftime('%B %Y')}"


def months_between(start, end):
    """Completed months from start to end."""
    m = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        m -= 1
    return max(m, 0)


def inr(n):
    """Format a number in the Indian digit grouping with a rupee sign."""
    n = int(round(n))
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return f"{sign}\u20b9{s}"


AMT = re.compile(r"(?:\u20b9|Rs\.?|INR|%|\b2)?\s?(\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+)", re.I)


def parse_amount(s):
    """First rupee amount in s, tolerant of the OCR habit of reading the rupee sign as % or 2."""
    for m in re.finditer(r"(?:\u20b9|Rs\.?|INR|%|\b2)?\s?(\d[\d,]*)", s or "", re.I):
        raw = m.group(1)
        lead = m.group(0)
        digits = raw.replace(",", "")
        if "," in raw and not lead.startswith(("\u20b9", "Rs", "INR", "%")):
            # a western-style three digit leading group such as 275,000 is a misread rupee sign
            first = raw.split(",")[0]
            if len(first) == 3 and len(raw.split(",")[-1]) == 3 and len(raw.split(",")) == 2 and first[0] == "2":
                digits = (first[1:] + raw.split(",")[1])
        if digits:
            return int(digits)
    return None


def money_values(text):
    """All rupee amounts in a text, with the OCR repair of parse_amount."""
    vals = []
    for m in re.finditer(r"(?:\u20b9|Rs\.?|INR|%|\b2)?\s?(\d{1,3}(?:,\d{2,3})+|\d{4,})", text or "", re.I):
        raw = m.group(1)
        parts = raw.split(",")
        digits = raw.replace(",", "")
        prefix = m.group(0)[:len(m.group(0)) - len(m.group(1))].strip()
        if len(parts) == 2 and len(parts[0]) == 3 and prefix == "" and parts[0][0] == "2":
            digits = parts[0][1:] + parts[1]  # 275,000 -> 75,000
        elif len(parts) == 3 and len(parts[0]) == 3 and parts[0][0] == "2" and len(parts[1]) == 2:
            digits = parts[0][1:] + parts[1] + parts[2]  # 25,00,000 read as 2 5,00,000 style
        vals.append(int(digits))
    return vals


def sha(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def read_cache(key):
    p = os.path.join(CACHE_DIR, "ocr", key + ".json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return None
    return None


def write_cache(key, obj):
    with open(os.path.join(CACHE_DIR, "ocr", key + ".json"), "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def tesseract(img_path, psm=6):
    try:
        out = subprocess.run(["tesseract", img_path, "-", "--psm", str(psm)], capture_output=True, text=True, timeout=90)
        return out.stdout
    except Exception:
        return ""


def tesseract_conf(img_path, psm=6):
    """Mean word confidence from Tesseract; low values mean a scan that cannot be read."""
    try:
        out = subprocess.run(["tesseract", img_path, "-", "--psm", str(psm), "tsv"], capture_output=True, text=True, timeout=90).stdout
        confs = []
        for line in out.splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) >= 12 and parts[11].strip() and float(parts[10]) >= 0:
                confs.append(float(parts[10]))
        return sum(confs) / len(confs) if confs else 0.0
    except Exception:
        return 0.0


def render_pdf_pages(path, dpi=300, out_dir=None):
    """Render PDF pages to PNG files and return their paths (PyMuPDF)."""
    import fitz
    out_dir = out_dir or os.path.join(CACHE_DIR, "render")
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    doc = fitz.open(path)
    base = sha(path)
    for i, page in enumerate(doc):
        p = os.path.join(out_dir, f"{base}_{i + 1}.png")
        if not os.path.exists(p):
            page.get_pixmap(dpi=dpi).save(p)
        paths.append(p)
    return paths


def clean(s):
    return re.sub(r"[ \t]+", " ", (s or "").replace("\u00a0", " ")).strip()
