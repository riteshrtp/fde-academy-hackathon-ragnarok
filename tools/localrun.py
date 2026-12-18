"""Runs the scenarios straight through the engine (no server) and prints a quick report. Dev helper."""
import json, os, sys, time, warnings
warnings.filterwarnings("ignore")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, "app")); sys.path.insert(0, os.path.join(root, "tools"))
import score as S
from engine import Engine
t = time.time(); e = Engine(); print("startup s", round(time.time() - t, 1))
qs = [json.loads(l) for l in open(os.path.join(root, "scenarios", "questions.jsonl"))]
key = [json.loads(l) for l in open(os.path.join(root, "scenarios", "key.jsonl"))]
rows = []
for q in qs:
    t = time.time(); r = e.ask(q["question"], q["user"], q.get("conversation_id"))
    rows.append({"id": q["id"], "response": r, "latency_ms": int((time.time() - t) * 1000)})
    if "-v" in sys.argv or q["id"] in sys.argv: print(q["id"], json.dumps(r, ensure_ascii=False)[:700])
summary, res = S.score(key, rows)
print(summary)
for s in res:
    if not s["handled"]: print("MISS", s["id"], s["title"], "|", s["reason"])
json.dump(rows, open("/tmp/answers_local.jsonl", "w"), ensure_ascii=False)
