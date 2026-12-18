"""Read-only access to the claims database, with the role rules applied in code before any data leaves."""
import os
import re
import sqlite3

import sqlglot
from sqlglot import exp

import knowledge as K

DB_PATH = os.path.join(K.DATA_DIR, "database", "lanesure_claims.db")


def connect():
    c = sqlite3.connect(f"file:{os.path.abspath(DB_PATH)}?mode=ro", uri=True, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only = ON")
    return c


class DB:
    def __init__(self):
        self.c = connect()

    # ---- generic, validated SELECT (used for aggregate questions) ---------------------------------
    def select(self, sql, params=()):
        tree = sqlglot.parse_one(sql, read="sqlite")
        if not isinstance(tree, exp.Select) or list(tree.find_all((exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter))):
            raise ValueError("only SELECT statements are allowed")
        return [dict(r) for r in self.c.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        r = self.select(sql, params)
        return r[0] if r else None

    # ---- entities -----------------------------------------------------------------------------------
    def claim(self, claim_no):
        return self.one("""select c.*, p.customer_id, p.start_date, p.end_date, p.wording_version, p.make, p.model, p.engine_cc, p.registration_no,
                                  p.registration_date, p.idv, p.voluntary_deductible, p.addons, p.ncb_pct, p.premium
                           from claims c join policies p on p.policy_no = c.policy_no where c.claim_no = ?""", (claim_no,))

    def items(self, claim_no):
        return self.select("select * from claim_items where claim_no = ? order by item_id", (claim_no,))

    def surveys(self, claim_no):
        return self.select("select * from surveys where claim_no = ? order by survey_date", (claim_no,))

    def customer(self, cid):
        return self.one("select * from customers where customer_id = ?", (cid,))

    def staff(self, sid):
        return self.one("select * from staff where staff_id = ?", (sid,))

    def policy(self, policy_no):
        return self.one("select * from policies where policy_no = ?", (policy_no,))

    def garage(self, gid):
        return self.one("select * from garages where garage_id = ?", (gid,))

    def customer_claims(self, cid):
        return self.select("""select c.claim_no, c.status, c.loss_date, c.estimate_amount, c.payable_amount, c.policy_no from claims c
                              join policies p on p.policy_no = c.policy_no where p.customer_id = ? order by c.claim_no""", (cid,))

    def policy_claims(self, policy_no):
        return self.select("select claim_no, intimation_date, status from claims where policy_no = ? order by intimation_date, claim_no", (policy_no,))

    def customer_policies(self, cid):
        return self.select("select * from policies where customer_id = ? order by policy_no", (cid,))

    def grievances(self, claim_no):
        return self.select("select * from grievances where claim_no = ?", (claim_no,))

    def payments(self, claim_no):
        return self.select("select * from payments where claim_no = ?", (claim_no,))


# ---- masking --------------------------------------------------------------------------------------
def mask_tail(value, keep=4):
    s = str(value or "")
    if len(s) <= keep:
        return "*" * len(s)
    return "*" * (len(s) - keep) + s[-keep:]


def mask_aadhaar(s):
    d = re.sub(r"\D", "", str(s or ""))
    return "XXXX XXXX " + d[-4:] if d else ""


def mask_contact(role, value):
    """Managers see contact details in full, executives only the last four characters (Manual 9.2, 9.3)."""
    if role == "claims_manager":
        return value
    return mask_tail(value, 4)


AADHAAR_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")


def scrub_text(s, role):
    """Last-resort filter on any outgoing text: Aadhaar numbers become last-four for everyone; contact details for non-managers."""
    s = AADHAAR_RE.sub(lambda m: "XXXX XXXX " + re.sub(r"\D", "", m.group(0))[-4:], s)
    if role != "claims_manager":
        s = re.sub(r"\+?91[\s-]?\d{5}[\s-]?\d{5}", lambda m: mask_tail(m.group(0), 4), s)
        s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", lambda m: mask_tail(m.group(0), 4), s)
    return s
