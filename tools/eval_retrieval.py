"""Measures retrieval on its own (before any answer is written): is the deciding clause in the top 1 / top 5?
Usage (from the repository folder):  python tools/eval_retrieval.py
Compares three set-ups so each change is measured: BM25 alone, BM25 + TF-IDF fusion, and the full pipeline with metadata filters and clause boosts."""
import collections, json, os, sys, warnings
warnings.filterwarnings("ignore")
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(root, "app"))
from engine import Engine

e = Engine()
gold = [json.loads(l) for l in open(os.path.join(root, "eval", "retrieval.jsonl"))]


def hit(chunk, g):
    return g["gold_doc"].lower() in chunk.doc.lower() and g["gold_loc"].lower() in chunk.loc.lower()


def run(name, tfidf, filt, boost, rerank=False):
    saved = e.index._tfidf
    e.index.rerank = rerank
    e.index._tfidf = saved if tfidf else None
    stats = collections.defaultdict(lambda: [0, 0, 0])
    miss = []
    for g in gold:
        allow = e.allowed(g["role"], g["question"].lower()) if filt else None
        res = e.index.search(g["question"], k=5, allow=allow, boost_clause=boost)
        pos = next((i for i, (c, _) in enumerate(res) if hit(c, g)), None)
        for key in ("ALL", g["kind"]):
            stats[key][0] += 1
            stats[key][1] += pos == 0
            stats[key][2] += pos is not None
        if pos is None:
            miss.append(g["id"])
    e.index._tfidf = saved
    return name, stats, miss


runs = [run("1. BM25 only", False, False, False), run("2. + TF-IDF fusion", True, False, False), run("3. + metadata filter and clause-id boost", True, True, True),
        run("4. + authority prior, claim-id and source-type cues, duplicate collapse", True, True, True, True)]
e.index.rerank = True
print("| Set-up | n | recall@1 | recall@5 |\n|---|---|---|---|")
for name, st, miss in runs:
    n, a, b = st["ALL"]
    print(f"| {name} | {n} | {a / n:.0%} | {b / n:.0%} |")
print("\nFinal pipeline (row 4) by kind of source:\n| Kind | n | recall@1 | recall@5 |\n|---|---|---|---|")
for k, (n, a, b) in sorted(runs[-1][1].items()):
    if k != "ALL":
        print(f"| {k} | {n} | {a / n:.0%} | {b / n:.0%} |")
print("\nMissed in top 5 (row 4):", runs[-1][2], "| row 1:", runs[0][2])
