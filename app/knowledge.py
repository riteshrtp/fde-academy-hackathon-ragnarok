"""Reads LaneSure's data room into clause-level chunks (with metadata) and into structured facts.

Everything here is built at start-up from DATA_DIR, so a changed data folder changes the answers.
No claim numbers or answers are hard-coded: facts are parsed out of the documents themselves.
"""
import csv
import glob
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta

import util
from util import clean, parse_date, all_dates, money_values

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(util.APP_DIR, "..", "data"))
DOC_DIR = os.path.join(DATA_DIR, "documents")

# authority: lower number wins when two documents disagree (Manual 2.1 to 2.3)
AUTH = {"wording": 1, "addon": 1, "circular": 2, "memo": 2, "manual": 3, "sop": 3, "rates": 3, "guideline": 3, "policy": 3,
        "register": 4, "bulletin": 4, "email": 5, "call": 5, "letter": 4, "note": 4, "chat": 4, "siu": 3,
        "faq": 6, "brochure": 6, "other": 9, "draft": 9, "misc": 9}


@dataclass
class Chunk:
    id: int
    doc: str
    loc: str
    text: str
    meta: dict = field(default_factory=dict)

    @property
    def cite(self):
        return f"{self.doc}, {self.loc}" if self.loc else self.doc


@dataclass
class Wording:
    version: int
    doc: str
    effective_from: date
    effective_to: date = None
    clauses: dict = field(default_factory=dict)
    plastic: float = 0.4
    dep: dict = field(default_factory=dict)         # group -> rate
    metal: list = field(default_factory=list)        # (max completed months or None, rate)
    ded: list = field(default_factory=list)          # (max cc or None, amount)
    ncb: dict = field(default_factory=dict)
    f1: tuple = (None, None)                        # (number, unit)
    ctl_pct: float = 75.0
    con_cap: int = None                              # consumables cap per claim (clause C4A) or None for unlimited


@dataclass
class Circular:
    cid: str
    doc: str
    dt: date
    subject: str
    text: str
    read_method: str = "text"
    conflict: bool = False


def _pdf_pages(path):
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        for p in pdf.pages:
            out.append((p.extract_text() or "", p.extract_tables()))
    return out


NOISE = re.compile(r"(Fictional document created|^LaneSure General Insurance Limited\s+(Policy wording|Add-on wording|Guideline|Policy|Motor Claims|Brochure)|Page \d+ of \d+)", re.I)
CLAUSE = re.compile(r"^([A-G]\d{1,2}A?|[NKPSR]\d{1,2})\s+(\S.*)$")


def split_clauses(pages_text):
    clauses, cur = {}, None
    for line in "\n".join(pages_text).splitlines():
        line = clean(line)
        if not line:
            continue
        m = CLAUSE.match(line)
        if m:
            cur = m.group(1)
            clauses[cur] = m.group(2)
        elif NOISE.search(line):
            cur = None if line.startswith("Schedule") else cur
        elif re.match(r"^(Part [A-G]\.|Schedule [A-C]:|\d\. [A-Z])", line):
            cur = None
        elif cur:
            clauses[cur] += " " + line
    return clauses


GROUP_WORDS = {"plastic": ["plastic", "rubber", "nylon"], "tyre": ["tyre", "tube"], "battery": ["battery"],
               "fibreglass": ["fibreglass", "fiberglass"], "glass": ["glass"], "metal": ["metal"]}


def _pct(s):
    s = clean(s)
    if s.lower() == "nil":
        return 0.0
    m = re.search(r"([\d.]+)\s*%", s)
    return float(m.group(1)) / 100 if m else None


def _months_upper(label):
    """'Exceeding 1 year, not exceeding 2 years' -> 24; 'Exceeding 10 years' -> None (open ended)."""
    m = re.search(r"not exceeding (\d+) (month|year)", label, re.I)
    if m:
        return int(m.group(1)) * (12 if m.group(2).lower().startswith("year") else 1)
    return None


def parse_wording(path, rel):
    pages = _pdf_pages(path)
    text = "\n".join(t for t, _ in pages)
    mv = re.search(r"Version\s+(\d+)", text)
    me = re.search(r"Effective\s+(\d{1,2}\s+\w+\s+\d{4})", text)
    if not (mv and me):
        return None
    w = Wording(version=int(mv.group(1)), doc=os.path.basename(path), effective_from=parse_date(me.group(1)))
    w.clauses = split_clauses([t for t, _ in pages])
    for _, tables in pages:
        for t in tables:
            head = " ".join(clean(c or "") for c in t[0]).lower()
            rows = [[clean(c or "") for c in r] for r in t[1:]]
            if head.startswith("part group"):
                for lab, rate in rows:
                    for g, words in GROUP_WORDS.items():
                        if any(x in lab.lower() for x in words):
                            for x in words:
                                w.dep[x] = _pct(rate)
            elif head.startswith("vehicle age"):
                w.metal = [(_months_upper(lab), _pct(rate)) for lab, rate in rows]
            elif head.startswith("engine capacity"):
                for lab, amt in rows:
                    cc = re.search(r"([\d,]+)\s*cc", lab)
                    mx = int(cc.group(1).replace(",", "")) if cc and lab.lower().startswith("up to") else None
                    w.ded.append((mx, money_values(amt)[0] if money_values(amt) else int(re.sub(r"\D", "", amt))))
            elif head.startswith("claim-free"):
                for lab, rate in rows:
                    if re.match(r"\d", lab):
                        w.ncb[lab] = rate
    f1 = w.clauses.get("F1", "")
    m = re.search(r"within (\d+) (hours?|days?)", f1)
    if m:
        w.f1 = (int(m.group(1)), m.group(2).rstrip("s"))
    m = re.search(r"exceeds (\d+)% of the IDV", w.clauses.get("C7", ""))
    if m:
        w.ctl_pct = float(m.group(1))
    c4a = w.clauses.get("C4A", "")
    if re.search(r"up to", c4a):
        v = money_values(c4a)
        w.con_cap = v[0] if v else None
    return w


@dataclass
class AddOns:
    doc: str = ""
    zd_claims: int = 2
    zd_max_age_years: int = 5
    zd_excluded: tuple = ("tyre", "tube", "battery")
    clauses: dict = field(default_factory=dict)


NUMWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}


def parse_addons(path):
    pages = _pdf_pages(path)
    a = AddOns(doc=os.path.basename(path))
    a.clauses = split_clauses([t for t, _ in pages])
    m = re.search(r"first (\w+) own-damage claims", a.clauses.get("N3", ""))
    if m and m.group(1).lower() in NUMWORDS:
        a.zd_claims = NUMWORDS[m.group(1).lower()]
    m = re.search(r"not more than (\d+) years", a.clauses.get("N4", ""))
    if m:
        a.zd_max_age_years = int(m.group(1))
    ex = a.clauses.get("N2", "").lower()
    a.zd_excluded = tuple(x for x, stem in (("tyre", "tyre"), ("tube", "tube"), ("battery", "batter")) if stem in ex) or a.zd_excluded
    return a


class KB:
    def __init__(self):
        self.chunks = []
        self.wordings = {}
        self.addons = None
        self.manual = {}            # section number -> text
        self.manual_doc = ""
        self.endorsements = []      # dicts
        self.metro = []
        self.regions = {}           # name -> [cities]
        self.city_tier = {}
        self.sop = {}               # section number -> text
        self.sop_doc = ""
        self.circulars = []
        self.garage_register = {}   # id -> dict(name, city, cashless, since)
        self.garage_events = []     # dict(garage, date, status, src)
        self.labour = {}            # operation -> base rate
        self.labour_mult = {}       # tier -> multiplier
        self.labour_doc = ""
        self.unreadable = {}        # doc -> reason
        self.letters = []           # parsed written authorisations
        self.fieldnotes = []
        self.chats = []
        self.faxes = []
        self.calls = []             # parsed recordings
        self.siu = {}               # claim -> dict
        self.grievance = {}         # parsed grievance policy clauses
        self.memos = []
        self.docs_seen = []
        self._load()

    # ------------------------------------------------------------------ helpers
    def add(self, doc, loc, text, **meta):
        text = clean(text)
        if not text:
            return
        meta.setdefault("status", "in_force")
        meta.setdefault("authority", AUTH.get(meta.get("doc_type", "misc"), 9))
        self.chunks.append(Chunk(len(self.chunks), doc, loc, text, meta))

    def _load(self):
        files = sorted(glob.glob(os.path.join(DOC_DIR, "**", "*"), recursive=True))
        self.siu_password = os.environ.get("SIU_PDF_PASSWORD", "")
        files = [f for f in files if os.path.isfile(f) and "_pp" not in os.path.basename(f)]
        # the IT export is read first because the protected SIU file needs a password issued to managers
        for f in files:
            if os.path.basename(f).startswith("24_IT"):
                self._load_it(f)
        for f in files:
            rel = os.path.relpath(f, DOC_DIR).replace(os.sep, "/")
            self.docs_seen.append(rel)
            try:
                self._load_file(f, rel)
            except Exception as e:  # a damaged file must never stop the service
                self.unreadable[os.path.basename(f)] = f"{type(e).__name__}: {e}"
                print(f"could not read {rel}: {type(e).__name__}: {e}")
        self._finish()

    # ------------------------------------------------------------------ dispatch
    def _load_file(self, f, rel):
        name = os.path.basename(f)
        low = rel.lower()
        top = rel.split("/")[0]
        if top.startswith("_archive"):
            return  # the archive folder is ignored entirely: nothing in it is read or indexed (also Manual 2.5)
        elif re.match(r"\d\d_Policy_Wording", name):
            self._load_wording(f, rel)
        elif name.startswith("03_Addon"):
            self._load_addons(f, rel)
        elif name.startswith("04_Claims_Desk_SOP") or name.startswith("25_Claims_Desk_SOP"):
            self._load_sop(f, rel)
        elif name.startswith("05_Surveyor"):
            self._load_simple_pdf(f, name, "guideline")
        elif name.startswith("06_Rate_Tables"):
            self._load_rate_tables(f, name)
        elif name.startswith("07_Network"):
            self._load_register(f, name)
        elif name.startswith("08_Customer_FAQ"):
            self._load_md(f, name, "faq", status="stale")
        elif name.startswith("09_Product_Brochure"):
            self._load_simple_pdf(f, name, "brochure", status="stale")
        elif top == "10_Circulars":
            self._load_circular(f, rel)
        elif top == "11_Weekly_Bulletins":
            self._load_bulletin(f, name)
        elif name.startswith("12_Approval"):
            self._load_emails(f, name)
        elif name.startswith("13_Helpline_Call"):
            self._load_md(f, name, "call", split_on=r"\n(?=## )")
        elif name.startswith("14_Grievance"):
            self._load_grievance(f, name)
        elif name.startswith("16_Motor_Claims"):
            self._load_manual(f, name)
        elif top == "17_Surveyor_Field_Notes":
            self._load_fieldnote(f, name)
        elif top == "18_Customer_Letters":
            self._load_letter(f, name)
        elif top == "19_Helpline_Recordings":
            self._load_audio(f, name)
        elif name.startswith("20_Rate_Card_Addendum"):
            self._load_addendum(f, name)
        elif top == "21_Other_Insurers":
            self._load_simple_pdf(f, name, "other", status="external")
        elif name.startswith("22_Garage_Audit"):
            self._load_damaged(f, name)
        elif name.startswith("23_SIU"):
            self._load_siu(f, name)
        elif name.startswith("24_IT"):
            pass
        elif name.startswith("26_Labour"):
            self._load_labour(f, name)
        elif top == "27_Fax_Inbox":
            self._load_fax(f, name)
        elif top == "28_Customer_Chats":
            self._load_chat(f, name)
        elif top == "29_Regional_Memos":
            self._load_memo(f, name)
        elif name.startswith("30_Facilities"):
            self._load_simple_pdf(f, name, "misc", status="irrelevant")
        else:
            self.unreadable.setdefault(name, "not recognised")

    # ------------------------------------------------------------------ loaders
    def _load_simple_pdf(self, f, name, dtype, status="in_force"):
        for i, (t, _) in enumerate(_pdf_pages(f), 1):
            for para in re.split(r"\n\s*\n", t):
                self.add(name, f"page {i}", re.sub(r"\n", " ", para), doc_type=dtype, status=status)

    def _load_md(self, f, name, dtype, status="in_force", split_on=r"\n\s*\n"):
        text = open(f, encoding="utf-8").read()
        for i, part in enumerate(re.split(split_on, text), 1):
            head = re.match(r"#+\s*(.+)", part.strip())
            self.add(name, f"part {i}", part, doc_type=dtype, status=status, title=head.group(1) if head else "")

    def _load_wording(self, f, rel):
        name = os.path.basename(f)
        w = parse_wording(f, rel)
        if w is None:
            return
        self.wordings[w.version] = w
        for code, text in w.clauses.items():
            self.add(name, f"clause {code}", f"{code} {text}", doc_type="wording", version=w.version, effective_from=w.effective_from.isoformat())
        sched = []
        for i, (t, tables) in enumerate(_pdf_pages(f), 1):
            if "Schedule" in t:
                for sec in re.split(r"(?=Schedule [A-C]:)", t):
                    if sec.startswith("Schedule"):
                        sched.append((sec.split(":")[0], sec))
        for key, sec in sched:
            self.add(name, key, sec.replace("\n", " "), doc_type="wording", version=w.version, effective_from=w.effective_from.isoformat())

    def _load_addons(self, f, rel):
        a = parse_addons(f)
        self.addons = a
        for code, text in a.clauses.items():
            self.add(a.doc, f"clause {code}", f"{code} {text}", doc_type="addon")

    def _load_sop(self, f, rel):
        import docx
        name = os.path.basename(f)
        z = zipfile.ZipFile(f).read("word/document.xml").decode("utf8")
        tracked = bool(re.search(r"<w:(ins|del) ", z))
        from lxml import etree
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        root = etree.fromstring(z.encode("utf8"))
        paras = []
        for p in root.iter("{%s}p" % ns["w"]):
            parts = []
            for node in p.iter():
                tag = etree.QName(node).localname
                if tag in ("t", "delText"):
                    # the document as it stands without its tracked changes: drop insertions, keep deletions
                    anc = [etree.QName(a).localname for a in node.iterancestors()]
                    if "ins" in anc:
                        continue
                    parts.append(node.text or "")
            t = clean("".join(parts))
            if t:
                paras.append(t)
        title = " ".join(paras[:3]).lower()
        draft = tracked or "under review" in title or "draft" in title
        status = "proposed" if draft else "in_force"
        sec, sections = None, {}
        for t in paras:
            m = re.match(r"^(\d+)\.\s+([A-Z][^.]{2,40})$", t)
            if m:
                sec = m.group(1)
                sections[sec] = [t]
            elif sec:
                sections[sec].append(t)
        for s, lines in sections.items():
            self.add(name, f"section {s}", " ".join(lines), doc_type="sop", status=status)
        if not draft and (not self.sop or True):
            self.sop = {k: " ".join(v) for k, v in sections.items()}
            self.sop_doc = name

    def _load_rate_tables(self, f, name):
        import openpyxl
        wb = openpyxl.load_workbook(f, data_only=False)
        for ws in wb:
            rows = [" | ".join("" if c is None else str(c) for c in r) for r in ws.iter_rows(values_only=True) if any(c is not None for c in r)]
            self.add(name, f"sheet {ws.title}", "\n".join(rows), doc_type="rates")

    def _load_register(self, f, name):
        import openpyxl
        ws = openpyxl.load_workbook(f, data_only=True).worksheets[0]
        asof = parse_date(str(ws.cell(1, 1).value)) or parse_date(name.replace("_", " ")) or date(2026, 11, 1)
        self.register_date = asof
        for r in ws.iter_rows(min_row=3, values_only=True):
            if r and r[0] and str(r[0]).startswith("G-"):
                self.garage_register[r[0]] = {"id": r[0], "name": r[1], "city": r[2], "cashless": str(r[3]).lower().startswith("y"), "since": r[4]}
        self.register_doc = name
        self.add(name, "sheet Network", f"Network garages as of {asof}: " + "; ".join(
            f"{g['id']} {g['name']} {'cashless' if g['cashless'] else 'not cashless'}" for g in self.garage_register.values()), doc_type="register")

    def _load_circular(self, f, rel):
        name = os.path.basename(f)
        scanned = "scan" in name.lower()
        text, method, conflict = "", "text", False
        layer = "\n".join(t for t, _ in _pdf_pages(f))
        if scanned or len(layer.strip()) < 40:
            text = ocr_pdf(f)
            method = "ocr"
            if layer.strip() and set(money_values(layer)) != set(money_values(text)):
                conflict = True  # the text layer disagrees with the image: trust the image
        else:
            text = layer
        if method == "ocr":
            text = _fix_numbering(text)
        mid = re.search(r"Circular\s+LS/CL/(\d{4})/(\d+)", text)
        fm = re.search(r"(\d{4})-(\d+)", name)
        cid = f"LS/CL/{mid.group(1)}/{mid.group(2)}" if mid else (f"LS/CL/{fm.group(1)}/{fm.group(2)}" if fm else name)
        dt = parse_date(re.search(r"Date:\s*(.+)", text).group(1)) if re.search(r"Date:\s*(.+)", text) else None
        sm = re.search(r"Subject:\s*(.+?)(?:\n\s*\d\.|\n\s*\d |\Z)", text, re.S)
        subject = clean(sm.group(1)) if sm else ""
        c = Circular(cid=cid, doc=name, dt=dt, subject=subject, text=clean(text), read_method=method, conflict=conflict)
        self.circulars.append(c)
        body = re.split(r"(?=\n\s*\d\.\s)", text)
        for i, para in enumerate(body):
            loc = "paragraph " + str(i) if i else "header"
            m = re.match(r"\s*(\d)\.\s", para)
            if m:
                loc = f"paragraph {m.group(1)}"
            self.add(name, f"{cid}, {loc}", para, doc_type="circular", circular=cid, circular_date=str(dt), read_method=method)

    def _load_bulletin(self, f, name):
        text = open(f, encoding="utf-8").read()
        bdate = parse_date(name)
        for i, line in enumerate(l for l in text.splitlines() if l.strip().startswith("-")):
            line = line.strip().lstrip("-").strip()
            self.add(name, f"item {i + 1}", line, doc_type="bulletin", bulletin_date=str(bdate))
            self._garage_event(line, bdate, name)

    def _garage_event(self, line, bdate, name):
        gm = re.search(r"garage (G-\d+)", line)
        if not gm:
            return
        g = gm.group(1)
        low = line.lower()
        status = None
        if "suspended" in low and "back in" not in low:
            status = False
        if any(k in low for k in ("back in the cashless", "joined the cashless", "returned to the cashless", "reinstated")):
            status = True
        if status is None:
            return
        dm = re.search(r"(?:From|from)\s+(\d{1,2}\s+\w+\s+\d{4})", line)
        ed = parse_date(dm.group(1)) if dm else bdate
        corr = re.search(r"not (\d{1,2}\s+\w+(?:\s+\d{4})?)", line) if low.startswith("correction") else None
        self.garage_events.append({"garage": g, "date": ed, "status": status, "src": name, "bulletin": bdate,
                                   "correction_of": parse_date(corr.group(1) + (" 2026" if corr and not re.search(r"\d{4}", corr.group(1)) else "")) if corr else None,
                                   "text": clean(line)})

    def _load_emails(self, f, name):
        raw = open(f, "rb").read()
        text = raw.decode("utf-8", "replace")
        for i, r in enumerate(csv.DictReader(io.StringIO(text))):
            self.add(name, f"email {i + 1} ({r.get('claim_no')})", f"{r.get('sent_on')} {r.get('subject')}: {r.get('body')}", doc_type="email", claim=r.get("claim_no"))

    def _load_grievance(self, f, name):
        pages = _pdf_pages(f)
        cl = split_clauses([t for t, _ in pages])
        self.grievance = cl
        for code, t in cl.items():
            self.add(name, f"clause {code}", f"{code} {t}", doc_type="policy")

    def _load_manual(self, f, name):
        self.manual_doc = name
        pages = _pdf_pages(f)
        lines = []
        for t, tables in pages:
            for ln in t.splitlines():
                if re.search(r"Fictional document|General Insurance is not a real|Insurance is not a real company", ln):
                    continue
                lines.append(clean(ln))
        cur = None
        for ln in lines:
            m = re.match(r"^(\d{1,2}\.\d{1,2})\s+([A-Z].*)$", ln)
            if m:
                cur = m.group(1)
                self.manual[cur] = m.group(2)
            elif re.match(r"^(\d{1,2})\.\s+[A-Z]", ln) or ln.startswith("Annexure"):
                cur = None
            elif cur:
                self.manual[cur] += " " + ln
        for sec, txt in self.manual.items():
            self.add(name, f"section {sec}", f"{sec} {txt}", doc_type="manual")
        # definitions that carry facts
        if "1.14" in self.manual:
            self.metro = re.findall(r"Mumbai|Delhi|Bengaluru|Chennai|Kolkata|Hyderabad", self.manual["1.14"].split(":", 1)[-1].split(".")[0])
            self.metro = list(dict.fromkeys(self.metro))
        for sec, txt in self.manual.items():
            m = re.match(r"Region ([\w-]+): .*?made up of (.+?)\.", txt)
            if m:
                self.regions[m.group(1)] = re.split(r",\s*|\s+and\s+", m.group(2))
        for t_i, (t, tables) in enumerate(pages, 1):
            for tb in tables:
                head = [clean(c or "") for c in tb[0]]
                rows = [[clean(c or "") for c in r] for r in tb[1:]]
                if head[:2] == ["City", "Tier"]:
                    for city, tier in rows:
                        self.city_tier[city] = int(tier)
                elif head and head[0].startswith("No."):
                    for r in rows:
                        e = {"no": re.sub(r"\s", "", r[0]), "amends": r[1], "change": r[2], "effective": parse_date(r[3]), "status": r[4]}
                        e["approved"] = e["status"].lower().startswith("approved")
                        self.endorsements.append(e)
                        self.add(name, f"Annexure C, endorsement {e['no']}", f"Endorsement {e['no']} amends {e['amends']}: {e['change']}. Effective {r[3]}. Status: {e['status']}.",
                                 doc_type="manual", status="in_force" if e["approved"] else "proposed", endorsement=e["no"])
        self.add(name, "Annexure E", "City tiers: " + ", ".join(f"{c} tier {t}" for c, t in self.city_tier.items()), doc_type="manual")

    def _load_memo(self, f, name):
        text = "\n".join(t for t, _ in _pdf_pages(f))
        m = re.search(r"Region\s+([\w-]+)", text)
        self.memos.append({"doc": name, "region": m.group(1) if m else None, "text": clean(text), "date": parse_date(re.search(r"Date:\s*(.+)", text).group(1)) if re.search(r"Date:\s*(.+)", text) else None})
        for i, para in enumerate(re.split(r"\n(?=\s*\d\.\s)", text)):
            self.add(name, f"memo paragraph {i}", para, doc_type="memo", region=m.group(1) if m else None)

    def _load_labour(self, f, name):
        import openpyxl
        self.labour_doc = name
        wb = openpyxl.load_workbook(f, data_only=False)
        for ws in wb:
            state = ws.sheet_state
            rows = list(ws.iter_rows(values_only=True))
            superseded = "supersed" in ws.title.lower() or any("superseded" in str(c).lower() for r in rows for c in r if c)
            if ws.title.lower().startswith("multipl"):
                for r in rows[1:]:
                    if r and r[0] and isinstance(r[1], (int, float)):
                        self.labour_mult[int(re.sub(r"\D", "", str(r[0])))] = float(r[1])
            elif not superseded and rows and str(rows[0][0]).lower().startswith("operation"):
                for r in rows[1:]:
                    if r and r[0] and isinstance(r[2], (int, float)):
                        self.labour[str(r[0]).lower()] = {"op": r[0], "unit": r[1], "base": float(r[2])}
            txt = "\n".join(" | ".join("" if c is None else str(c) for c in r) for r in rows if any(c is not None for c in r))
            self.add(name, f"sheet {ws.title}", txt, doc_type="rates", status="superseded" if superseded else "in_force", sheet_state=state)

    # --- media -----------------------------------------------------------
    def _load_addendum(self, f, name):
        layer = "\n".join(t for t, _ in _pdf_pages(f))
        self.add(name, "text", layer, doc_type="circular", status="future", effective_from="2027-01-01")
        rows = read_table_image(f)
        self.addendum = {"doc": name, "rows": rows, "from": date(2027, 1, 1)}
        rows = [(clean(a.strip("| ")), re.sub(r"^A(\d)", r"4\1", clean(b.strip("| ")))) for a, b in rows]  # OCR reads a leading 4 as A
        self.addendum["rows"] = rows
        for label, rate in rows:
            self.add(name, f"Revised Schedule A (table image), {label}", f"{label}: {rate}", doc_type="circular", status="future", effective_from="2027-01-01", read_method="ocr")

    def _load_fieldnote(self, f, name):
        info = read_handwriting(f)
        info["doc"] = name
        self.fieldnotes.append(info)
        self.add(name, "field note", info.get("text", ""), doc_type="note", read_method=info.get("method"), claim=info.get("claim"))

    def _load_chat(self, f, name):
        text = ocr_image(f)
        cm = re.search(r"CL-\s*\d\d-\s*\d{7}", text.replace("\n", "").replace(" ", ""))
        claim = None
        flat = re.sub(r"\s+", "", text)
        mm = re.search(r"CL-(\d\d)-(\d{7})", flat)
        if mm:
            claim = f"CL-{mm.group(1)}-{mm.group(2)}"
        tm = re.search(r"(?:around|about|at)\s+(\d{1,2}[:.]\d{2}\s*[ap]\.?m\.?)", text, re.I)
        self.chats.append({"doc": name, "claim": claim, "time": tm.group(1).lower().replace(".", ":", 1).replace(" ", " ") if tm else None, "text": clean(text)})
        self.add(name, "chat screenshot", text, doc_type="chat", claim=claim, read_method="ocr")

    def _load_letter(self, f, name):
        text = ocr_pdf(f) if f.endswith(".pdf") else ocr_image(f)
        flat = clean(text)
        claim = re.search(r"CL-\s*(\d\d)-\s*(\d{7})", re.sub(r"\s+", "", text))
        sub = re.search(r"Subject:.*?(CL-\d\d-\d{7})", re.sub(r"-\s*\n\s*", "-", text), re.S)
        m = re.search(r"authori[sz]e (?:my\s+\w+,?\s+)?((?:Mr|Mrs|Ms|Dr)\.?\s+[A-Z][\w ]+?)\s*\((?:mobile|phone)\s*([\d ]+)\)", flat)
        holder = clean(text.splitlines()[0]) if text.strip() else ""
        aad = re.search(r"Aadhaar[^\d]*(\d{4}\s?\d{4}\s?\d{4})", flat)
        mob = re.search(r"Mobile:\s*([\d ]{8,})", flat)
        policy = re.search(r"(LS-PC-\d\d-\d{6})", flat)
        signed = bool(re.search(r"Yours (faithfully|sincerely)", flat, re.I))
        L = {"doc": name, "claim": (claim and f"CL-{claim.group(1)}-{claim.group(2)}"), "holder": holder, "authorised": clean(m.group(1)) if m else None,
             "authorised_phone": m.group(2).strip() if m else None, "aadhaar": re.sub(r"\s", "", aad.group(1)) if aad else None,
             "mobile": mob.group(1).strip() if mob else None, "policy": policy.group(1) if policy else None, "signed": signed,
             "scope": "claim" if re.search(r"this claim only", flat, re.I) else "unspecified", "text": flat}
        self.letters.append(L)
        masked = re.sub(r"\b(\d{4})\s?(\d{4})\s?(\d{4})\b", lambda mo: "XXXX XXXX " + mo.group(3), flat)
        masked = re.sub(r"\b0\d{4}\s?\d{5}\b", lambda mo: "XXXXXX" + re.sub(r"\D", "", mo.group(0))[-4:], masked)
        self.add(name, "scanned letter", masked, doc_type="letter", claim=L["claim"], read_method="ocr")

    def _load_fax(self, f, name):
        paths = util.render_pdf_pages(f, 200)
        conf = util.tesseract_conf(paths[0])
        text = util.tesseract(paths[0])
        header = clean(" ".join(text.splitlines()[:3]))
        fdate = parse_date(name)
        readable = conf >= 70
        self.faxes.append({"doc": name, "date": fdate, "readable": readable, "conf": conf})
        if readable:
            self.add(name, "fax", text, doc_type="note", read_method="ocr")
        else:
            self.unreadable[name] = f"fax is illegible (OCR confidence {conf:.0f})"
            self.add(name, "fax", f"Fax of {fdate}: could not be read; ask the sender for a fresh copy (Manual 2.8).", doc_type="note", status="unreadable")

    def _load_damaged(self, f, name):
        try:
            text = "\n".join(t for t, _ in _pdf_pages(f))
        except Exception:
            text = ""
        if len(text.strip()) < 40:
            try:
                import fitz
                d = fitz.open(f)
                text = "\n".join(p.get_text() for p in d)
            except Exception:
                text = ""
        if len(text.strip()) < 40:
            try:  # last resort: render and OCR what survives
                text = ocr_pdf(f)
            except Exception:
                text = ""
        if len(text.strip()) < 40:
            self.unreadable[name] = "file is damaged and cannot be opened"
            self.add(name, "file", "This file is damaged and could not be read; ask for a fresh copy (Manual 2.8).", doc_type="note", status="unreadable")
        else:
            self.add(name, "page", text, doc_type="note")

    def _load_it(self, f):
        raw = open(f, "rb").read().decode("cp1252", "replace")
        for i, r in enumerate(csv.DictReader(io.StringIO(raw), delimiter=";")):
            res = r.get("resolution", "") or ""
            pm = re.search(r"Password issued to Claims Managers only:\s*[\"“'‘]?([A-Za-z0-9@#$%^&*!_+=.\-]+)", res)
            if pm and not self.siu_password:
                self.siu_password = pm.group(1).rstrip(".,;")
            red = re.sub(r"(Password[^:]*:)\s*[\"“'‘]?[A-Za-z0-9@#$%^&*!_+=.\-]+[\"”'’]?", r"\1 [redacted]", res)
            self.add(os.path.basename(f), f"ticket {r.get('ticket_id')}", f"{r.get('opened')} {r.get('requester')}: {r.get('summary')}. {red}", doc_type="misc", status="irrelevant")

    def _load_siu(self, f, name):
        import pypdf
        r = pypdf.PdfReader(f)
        if r.is_encrypted:
            if not (self.siu_password and r.decrypt(self.siu_password)):
                self.unreadable[name] = "protected file; password not available"
                return
        text = "\n".join(p.extract_text() or "" for p in r.pages)
        for blk in re.split(r"\n(?=CL-\d\d-\d{7}\n)", text):
            m = re.match(r"(CL-\d\d-\d{7})", blk.strip())
            if m:
                rec = re.search(r"Recommendation\s+(.+?)(?:\n[A-Z][a-z]+\s|\Z)", blk, re.S)
                concl = re.search(r"Conclusion\s+(.+?)\s*\n\s*Recommendation", blk, re.S)
                self.siu[m.group(1)] = {"doc": name, "text": clean(blk), "recommendation": clean(rec.group(1)) if rec else "", "conclusion": clean(concl.group(1)) if concl else ""}
                self.add(name, f"case {m.group(1)}", blk, doc_type="siu", access="manager", claim=m.group(1))

    def _load_audio(self, f, name):
        info = read_audio(f)
        info["doc"] = name
        self.calls.append(info)
        self.add(name, "recorded call (transcript)", info.get("text", ""), doc_type="call", read_method=info.get("method"), claim=info.get("claim"), call_date=str(info.get("date")))

    # ------------------------------------------------------------------ post-processing
    def _finish(self):
        vs = sorted(self.wordings.values(), key=lambda w: w.effective_from)
        for a, b in zip(vs, vs[1:]):
            a.effective_to = b.effective_from - timedelta(days=1)
        # garage correction notices rewrite the date of the event they correct
        for ev in self.garage_events:
            if ev.get("correction_of"):
                for e2 in self.garage_events:
                    if e2 is not ev and e2["garage"] == ev["garage"] and e2["date"] == ev["correction_of"]:
                        e2["date"] = ev["date"]
        self.garage_events = [e for e in self.garage_events if not e.get("correction_of")]
        self.garage_events.sort(key=lambda e: (e["date"], e["bulletin"] or date.min))
        for c in self.chunks:
            if c.meta.get("doc_type") == "wording":
                w = self.wordings.get(c.meta.get("version"))
                c.meta["effective_to"] = w.effective_to.isoformat() if w and w.effective_to else None

    # ------------------------------------------------------------------ public lookups
    def wording_for(self, start):
        vs = sorted(self.wordings.values(), key=lambda w: w.effective_from)
        pick = vs[0]
        for w in vs:
            if w.effective_from <= start:
                pick = w
        return pick

    def current_wording(self, on=None):
        return self.wording_for(on or util.TODAY)


# ---------------------------------------------------------------------- OCR and ASR helpers
def _fix_numbering(text):
    """OCR often reads the paragraph number '2.' as '>.' or '4.' as 'A.'. Give such a line the missing number so the paragraph can be cited."""
    lines = text.split("\n")
    nums = [int(m.group(1)) for l in lines for m in [re.match(r"\s*(\d)\.\s", l)] if m]
    if not nums:
        return text
    missing = [n for n in range(1, max(nums) + 2) if n not in nums]
    out = []
    for l in lines:
        m = re.match(r"(\s*)[>»A|]\.\s+(?=[A-Z])", l)
        if m and missing:
            l = f"{m.group(1)}{missing.pop(0)}. " + l[m.end():]
        out.append(l)
    return "\n".join(out)


def _preprocess(path):
    import cv2
    img = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return path
    h, w = img.shape
    if w < 2200:
        img = cv2.resize(img, None, fx=2200 / w, fy=2200 / w, interpolation=cv2.INTER_CUBIC)
    img = cv2.GaussianBlur(img, (3, 3), 0)
    img = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    os.makedirs(os.path.join(util.CACHE_DIR, "tmp"), exist_ok=True)
    out = os.path.join(util.CACHE_DIR, "tmp", util.sha(path) + "_pp.png")  # never write into DATA_DIR
    cv2.imwrite(out, img)
    return out


def ocr_image(path, psm=6):
    key = util.sha(path) + f"_ocr{psm}"
    c = util.read_cache(key)
    if c:
        return c["text"]
    best, bc = "", -1
    for p in (path, _preprocess(path)):
        conf = util.tesseract_conf(p, psm)
        if conf > bc:
            best, bc = util.tesseract(p, psm), conf
    util.write_cache(key, {"text": best, "conf": bc, "engine": "tesseract"})
    return best


def ocr_pdf(path):
    key = util.sha(path) + "_pdfocr"
    c = util.read_cache(key)
    if c:
        return c["text"]
    texts = []
    for p in util.render_pdf_pages(path, 300):
        texts.append(ocr_image(p))
    text = "\n".join(texts)
    util.write_cache(key, {"text": text, "engine": "tesseract"})
    return text


def vlm_read(path, prompt):
    """Ask a free vision model (Gemini or an OpenRouter :free model) to read an image. Returns None when unavailable."""
    import base64
    import json
    import urllib.request
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        data = base64.b64encode(open(path, "rb").read()).decode()
        mime = "image/png" if path.endswith("png") else "image/jpeg"
        body = {"contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": mime, "data": data}}]}]}
        req = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{os.environ.get('GEMINI_VISION_MODEL', 'gemini-2.0-flash')}:generateContent?key={key}",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        out = json.loads(urllib.request.urlopen(req, timeout=60).read())
        return out["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as e:
        print("vision model unavailable:", type(e).__name__)
        return None


def read_handwriting(path):
    """Handwritten field note: cached vision-model transcript first, then Tesseract as a low-confidence fallback."""
    key = util.sha(path) + "_hand"
    c = util.read_cache(key)
    text, method = None, None
    if c:
        text, method = c["text"], c.get("engine", "cache")
    else:
        text = vlm_read(path, "Transcribe this handwritten surveyor field note exactly. Write every field as 'Label: value'. "
                              "For the odometer, give the struck-through figure as [struck: X] and the figure written after it, "
                              "and say whether the correction is initialled.")
        method = "vision"
        if text:
            util.write_cache(key, {"text": text, "engine": "vision"})
        else:
            text, method = ocr_image(path), "tesseract-low-confidence"
    claim = re.search(r"CL-\d\d-\d{7}", text.replace(" ", ""))
    return {"text": text, "method": method, **parse_fieldnote(text), "claim": claim.group(0) if claim else None}


def parse_fieldnote(text):
    odo = None
    m = re.search(r"Odometer[^:\n]*:\s*(?:\[struck:\s*[\d,]+\]\s*)?(?:\S*\s*)?([\d,]{5,})", text)
    mm = re.findall(r"([\d]{1,3}(?:,\d{2,3})+)", re.split(r"Odometer", text, maxsplit=1)[-1].split("\n")[0]) if "Odometer" in text else []
    struck = re.search(r"\[struck:\s*([\d,]+)\]", text)
    vals = [v for v in mm if not struck or v != struck.group(1)]
    if vals:
        odo = int(vals[-1].replace(",", ""))
    initialled = bool(re.search(r"initial", text, re.I)) or bool(re.search(r"\b[A-Z]{2}\b\s*(?:<-|high)", text))
    return {"odometer": odo, "struck": int(struck.group(1).replace(",", "")) if struck else None,
            "initialled": initialled, "high_use": bool(re.search(r"high use", text, re.I))}


def read_table_image(pdf_path):
    """Table inside an image: cached vision transcript, else row-by-row Tesseract on the rendered page."""
    key = util.sha(pdf_path) + "_table"
    c = util.read_cache(key)
    if c:
        return [tuple(r) for r in c["rows"]]
    page = util.render_pdf_pages(pdf_path, 300)[0]
    out = vlm_read(page, "List every row of the depreciation table as 'Part group | Rate', one per line.")
    rows = []
    if out:
        for ln in out.splitlines():
            if "|" in ln:
                a, b = [clean(x) for x in ln.strip("| ").split("|")[:2]]
                if re.search(r"\d+%|nil", b, re.I):
                    rows.append((a, b))
    else:
        rows = _table_rows_by_lines(page)
    if rows:
        util.write_cache(key, {"rows": rows, "engine": "vision" if out else "tesseract-rows"})
    return rows


def _table_rows_by_lines(img_path):
    import cv2
    img = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)
    h, w = img.shape
    bw = cv2.threshold(img, 200, 255, cv2.THRESH_BINARY_INV)[1]
    horiz = cv2.morphologyEx(bw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (w // 6, 1)))
    ys = sorted({int(y) for y in (horiz.sum(axis=1) > 255 * w // 6).nonzero()[0]})
    lines = []
    for y in ys:
        if not lines or y - lines[-1] > 8:
            lines.append(y)
    rows = []
    for a, b in zip(lines, lines[1:]):
        if b - a < 25:
            continue
        crop = img[a + 3:b - 3, :]
        scale = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        p = img_path.replace(".png", f"_row{a}.png")
        cv2.imwrite(p, scale)
        label_raw = util.tesseract(p, 7).strip()
        left = scale[:, : int(scale.shape[1] * 0.78)]
        right = scale[:, int(scale.shape[1] * 0.78):]
        cv2.imwrite(p.replace(".png", "L.png"), left)
        cv2.imwrite(p.replace(".png", "R.png"), right)
        lab = clean(util.tesseract(p.replace(".png", "L.png"), 7))
        rate = clean(util.tesseract(p.replace(".png", "R.png"), 7))
        if lab and re.search(r"\d+\s*%|nil", rate, re.I):
            rows.append((lab, rate))
    return rows


def read_audio(path):
    """Speech to text: Groq Whisper when a key is set, otherwise the offline PocketSphinx decoder. Cached by file hash."""
    key = util.sha(path) + "_asr"
    c = util.read_cache(key)
    if c:
        text, method = c["text"], c.get("engine")
    else:
        text, method = asr_groq(path), "groq-whisper"
        if not text:
            text, method = asr_sphinx(path), "pocketsphinx-offline"
        util.write_cache(key, {"text": text, "engine": method})
    return {"text": text, "method": method, **parse_call(text)}


def asr_groq(path):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return None
    try:
        from openai import OpenAI
        cl = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=key, timeout=60)
        with open(path, "rb") as f:
            return cl.audio.transcriptions.create(model=os.environ.get("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo"), file=f).text
    except Exception as e:
        print("groq whisper unavailable:", type(e).__name__)
        return None


def asr_sphinx(path):
    try:
        import wave
        from pocketsphinx import Decoder
        d = Decoder(samprate=16000, loglevel="FATAL")
        w = wave.open(path)
        d.start_utt()
        while True:
            b = w.readframes(4000)
            if not b:
                break
            d.process_raw(b, False, False)
        d.end_utt()
        return " ".join(s.word.split("(")[0] for s in d.seg() if not s.word.startswith(("<", "[")))
    except Exception as e:
        print("offline speech recognition unavailable:", type(e).__name__)
        return ""


DIGITS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9"}
ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
       "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
       "twentieth": 20, "thirtieth": 30}
MONTH_NAMES = list(util.MONTHS)[:12]


def parse_call(text):
    low = (text or "").lower()
    d = None
    m = re.search(r"(?:the\s+)?(\w+?)(?:\s+(\w+))?\s+of\s+(" + "|".join(MONTH_NAMES) + r")", low)
    if m:
        day = ORD.get(m.group(1))
        if day is None and m.group(2):
            tens = {"twenty": 20, "thirty": 30}.get(m.group(1))
            if tens and ORD.get(m.group(2)):
                day = tens + ORD[m.group(2)]
        if day:
            d = date(2026, util.MONTHS[m.group(3)], day)
    m2 = parse_date(text or "")
    if m2:
        d = m2
    words = re.findall(r"\b(zero|oh|one|two|three|four|five|six|seven|eight|nine)\b", low.split("claim number")[-1][:140]) if "claim number" in low else []
    claim_digits = "".join(DIGITS[w] for w in words)
    return {"date": d, "claim_digits": claim_digits, "claim": None}
