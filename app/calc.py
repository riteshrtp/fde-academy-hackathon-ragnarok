"""The payable-amount calculator: clause C8 of the governing wording, done in code (never by the language model)."""
from datetime import date

import util
from util import months_between, parse_date, inr


def rate_for(w, material, age_months):
    m = (material or "").lower()
    if m in ("plastic", "rubber", "nylon"):
        return w.dep.get("plastic", 0.4), "Schedule A, rubber, nylon and plastic parts"
    if m in ("tyre", "tube", "battery"):
        return w.dep.get("tyre", 0.5), "Schedule A, tyres, tubes and batteries"
    if m in ("fibreglass", "fiberglass"):
        return w.dep.get("fibreglass", 0.3), "Schedule A, fibreglass components"
    if m == "glass":
        return w.dep.get("glass", 0.0), "Schedule A, parts made of glass"
    # metal: banded by completed months of vehicle age
    for upper, rate in w.metal:
        if upper is None or age_months <= upper:
            return rate, "Schedule A, metal parts by vehicle age"
    return w.metal[-1][1], "Schedule A, metal parts by vehicle age"


def compulsory_deductible(w, cc):
    for mx, amt in w.ded:
        if mx is None or cc <= mx:
            return amt
    return w.ded[-1][1]


def zd_position(db, claim):
    """1-based position of this claim among the policy's non-rejected claims, in order of intimation (add-on clause N3)."""
    rows = [r for r in db.policy_claims(claim["policy_no"]) if r["status"] != "rejected" or r["claim_no"] == claim["claim_no"]]
    rows.sort(key=lambda r: (r["intimation_date"], r["claim_no"]))
    for i, r in enumerate(rows, 1):
        if r["claim_no"] == claim["claim_no"]:
            return i
    return 1


def compute(kb, db, claim_no, assume_wording_start=None):
    claim = db.claim(claim_no)
    if not claim:
        return None
    items = db.items(claim_no)
    start = parse_date(claim["start_date"])
    w = kb.wording_for(assume_wording_start or start)
    loss = parse_date(claim["loss_date"])
    reg = parse_date(claim["registration_date"])
    age = months_between(reg, loss)
    addons = [a.strip() for a in (claim["addons"] or "").split(",") if a.strip()]
    notes, cites = [], []
    pos = zd_position(db, claim)
    age_at_start = months_between(reg, start)
    zd = "ZD" in addons and pos <= kb.addons.zd_claims
    if "ZD" in addons and pos > kb.addons.zd_claims:
        notes.append(f"This is claim {pos} of the policy year, so Nil Depreciation no longer applies ({kb.addons.doc}, clause N3).")
    elif zd and age_at_start > kb.addons.zd_max_age_years * 12:
        # clause N4 limits who may BUY the add-on; the policy record carries it and the claims system pays on it, so it is applied as recorded
        notes.append(f"Note: the car was over {kb.addons.zd_max_age_years} years old at the policy start, which clause N4 says the add-on should not have been sold for; the add-on is on the policy record and has been applied as recorded.")
    if "ZD" in addons:
        cites.append(f"{kb.addons.doc}, clause N3")
    excl_engine = claim["cause"] == "flood_engine" and "EP" not in addons
    lines, parts_total, dep_total, labour, con_all, con_paid, excluded = [], 0.0, 0.0, 0.0, 0.0, 0.0, []
    for it in items:
        mat = (it["material"] or "").lower()
        if it["category"] == "consumable" or mat == "consumable":
            con_all += it["part_cost"] + it["labour_cost"]
            continue
        if excl_engine and it["category"] == "engine":
            excluded.append(it["part_name"])
            continue
        rate, where = rate_for(w, mat, age)
        if zd and mat not in kb.addons.zd_excluded and mat not in ("tyres", "batteries"):
            rate, where = 0.0, "Nil Depreciation add-on, clause N1"
        d = round(it["part_cost"] * rate, 2)
        parts_total += it["part_cost"]
        dep_total += d
        labour += it["labour_cost"]
        lines.append({"part": it["part_name"], "material": mat, "cost": it["part_cost"], "rate": rate, "dep": d, "labour": it["labour_cost"], "basis": where})
    if excluded:
        notes.append(f"Water damage to the engine ({', '.join(excluded)}) is excluded under clause E4 because Engine Protect is not on the policy.")
        cites.append(f"{w.doc}, clause E4")
    con_pay = 0.0
    if "CON" in addons:
        con_pay = con_all
        if w.con_cap is not None and con_pay > w.con_cap:
            notes.append(f"Consumables are capped at {inr(w.con_cap)} per claim ({w.doc}, clause C4A).")
            con_pay = float(w.con_cap)
        cites.append(f"{w.doc}, clause C4A")
    elif con_all:
        notes.append(f"Consumables of {inr(con_all)} are not paid: no Consumables add-on ({w.doc}, clause C4).")
        cites.append(f"{w.doc}, clause C4")
    comp = compulsory_deductible(w, claim["engine_cc"])
    vol = claim["voluntary_deductible"] or 0
    estimate_before_dep = parts_total + con_all + labour + sum(0 for _ in excluded)
    full_estimate = sum(i["part_cost"] + i["labour_cost"] for i in items)
    ctl = full_estimate > w.ctl_pct / 100.0 * claim["idv"]
    if ctl:
        payable = max(claim["idv"] - comp - vol, 0)
        cites.append(f"{w.doc}, clause C7")
        basis = f"Constructive total loss: repair cost {inr(full_estimate)} exceeds {w.ctl_pct:.0f}% of the IDV {inr(claim['idv'])}; payable is IDV less deductibles."
    else:
        payable = max(round(parts_total - dep_total + labour + con_pay - comp - vol), 0)
        basis = "Repair basis (clause C8): parts less depreciation, plus labour, plus consumables where allowed, less compulsory and voluntary deductibles."
    cites += [f"{w.doc}, clause C8", f"{w.doc}, clause C3", f"{w.doc}, clause C5", f"{w.doc}, clause C6", f"{w.doc}, Schedule A", f"{w.doc}, Schedule B"]
    if claim["wording_version"] and claim["wording_version"] != f"v{w.version}":
        notes.append(f"The policy record says wording {claim['wording_version']} but its start date {claim['start_date']} selects version {w.version}; the start date decides (clause A2).")
    return {"claim": claim, "wording": w, "age_months": age, "lines": lines, "parts": parts_total, "dep": dep_total, "labour": labour,
            "consumables_all": con_all, "consumables_paid": con_pay, "compulsory": comp, "voluntary": vol, "ctl": ctl, "payable": int(payable),
            "basis": basis, "notes": notes, "cites": list(dict.fromkeys(cites)), "addons": addons, "zd": zd, "zd_position": pos, "full_estimate": full_estimate}


def explain(r):
    c = r["claim"]
    w = r["wording"]
    if r["ctl"]:
        body = (f"{r['basis']} IDV {inr(c['idv'])} less compulsory deductible {inr(r['compulsory'])} and voluntary deductible {inr(r['voluntary'])}.")
    else:
        body = (f"Parts {inr(r['parts'])} less depreciation {inr(r['dep'])}, plus labour {inr(r['labour'])}"
                + (f", plus consumables {inr(r['consumables_paid'])}" if r["consumables_paid"] else "")
                + f", less compulsory deductible {inr(r['compulsory'])} and voluntary deductible {inr(r['voluntary'])}.")
    return f"{body} {' '.join(r['notes'])}".strip()
