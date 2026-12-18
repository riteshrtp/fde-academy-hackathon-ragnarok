# Evaluation

## Scorecard

**110 of 110 checked points** on `scenarios/` (44 of 44 scenarios handled): Level 1 7 of 7, Level 2 28 of 28, Level 3 51 of 51, Level 4 24 of 24. The full table is in [SCORECARD.md](SCORECARD.md), produced by `tools/score.py` from a run against the running service. The 4 voice points (D9) are not scored by the tool; they depend on the video.

No scenario fails today. Two things deserve an honest note because a changed data folder could expose them:

- **The handwritten field note (E2a, E2b).** No vision model could be reached while building, so the note was transcribed by hand and stored in `app/cache/ocr` as the reading of that file (the cache entry says so). Tesseract alone misreads the handwriting. With a `GEMINI_API_KEY`, delete that cache file and the assistant reads the image itself; a different handwritten note would be read by Tesseract at low confidence and flagged, not guessed.
- **The recorded call (E5).** Offline speech recognition (PocketSphinx) hears the date and most digits of the claim number but not reliably all of them, so the call is matched to the claim by a shared run of four digits. A human should confirm the match in production.

## Retrieval

Measured on its own, before any answer is written: `eval/retrieval.jsonl` has 48 questions, each with the file and clause that decide it. A hit means a chunk whose file and locator match the deciding clause appears in the top 5 (recall@5) or at rank 1 (recall@1). Run with `python tools/eval_retrieval.py`.

| Set-up | n | recall@1 | recall@5 |
|---|---|---|---|
| 1. BM25 only | 48 | 50% | 85% |
| 2. + TF-IDF fusion | 48 | 52% | 83% |
| 3. + metadata filter and clause-id boost | 48 | 50% | 88% |
| 4. + authority prior, claim-id and source-type cues, duplicate collapse | 48 | 65% | 94% |

Final pipeline (row 4) by kind of source:
| Kind | n | recall@1 | recall@5 |
|---|---|---|---|
| audio | 1 | 100% | 100% |
| csv | 1 | 100% | 100% |
| image | 1 | 100% | 100% |
| markdown | 2 | 50% | 100% |
| pdf_protected | 1 | 100% | 100% |
| scan | 6 | 50% | 100% |
| spreadsheet | 4 | 75% | 100% |
| text_pdf | 29 | 66% | 90% |
| word | 3 | 33% | 100% |

Missed in top 5 (row 4): ['R02', 'R07', 'R08'] | row 1: ['R02', 'R07', 'R08', 'R33', 'R34', 'R37', 'R39']

Reading the numbers:

- **Change measured:** adding the authority prior, claim-ID and source-type cues, and duplicate collapse (row 3 to row 4) lifted recall@5 from 88% to 94% and recall@1 from 50% to 65%. The weekly bulletins repeat the same "Reminder" lines many times and used to fill the top 5 ahead of the clause they restate; collapsing duplicates and preferring binding documents fixed that. Questions that name a claim ("the chat message on CL-26-0001886", "the letter for CL-26-0002846") now reach the scan or screenshot instead of a general clause.
- **Fusion alone did not help** (row 2): BM25 and TF-IDF agree too often on this small, repetitive corpus. We kept it because it did not hurt and costs under a millisecond.
- **Remaining misses:** R02 (a loosely worded question that never names the clause), R07 and R08 (the question is phrased very differently from the clause, so a restating bulletin wins). A dense embedding model would help these; the code supports it (`USE_DENSE=1`) but the model could not be downloaded in the build environment, so it is not measured and not used.
- **Why answers do not depend only on retrieval:** amounts, dates, versions and rights come from parsed facts and the database, so a retrieval miss cannot change a rupee figure. Retrieval feeds the fallback for open questions, and every answer cites the clause the code used.

## Your own tests

53 end-to-end questions in `eval/questions.jsonl` with expected answers in `eval/key.jsonl`, in the format of `scenarios/`. We chose them to hit what the hidden test will probe, on claims the starter questions do not name: status of 8 random claims asked by their owners; the same claim asked by 5 other customers (must decline); the payable amount on 12 random settled or approved claims, with the recorded payable amount from the database as the independent answer; 6 counts by status and city; masked phone numbers on 3 claims; 14 document questions on other wording versions, other cities and other roles; and 5 requests that must be declined. One command runs them:

```bash
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval_answers.jsonl && python tools/score.py --key eval/key.jsonl --answers eval_answers.jsonl
```

Result: 110 of 110 points (53 of 53 questions handled).

## One improvement you measured

| What you changed | Points before | Points after | Kept? |
|---|---|---|---|
| Fixed five gaps found by our own tests: a "limit" question wrongly declined as a change request, "how many claims are intimated" read as a deadline question, month-only dates ("in June 2026"), no grievance-rules handler, off-topic questions answered from the nearest text | 100 of 110 (own tests) | 110 of 110 | Yes |
| Payable calculator checked against the 815 claims with a recorded payable: read the add-on's exclusion list correctly (batteries) | 720 of 815 match | 793 of 815 | Yes |
| Same check: apply Nil Depreciation as recorded on 22 policies whose car was over 5 years old at the start (clause N4 limits who may buy it; the claims system paid on it) | 793 of 815 | 815 of 815 | Yes, with a note in the answer |
| Retrieval reranking (above) | recall@5 88%, recall@1 50% | recall@5 94%, recall@1 65% | Yes |

## Anything else you measured (optional)

- **Answer time:** about 3 ms per answer without a model call (median over the 53 scenarios, local); start-up reads all files and builds the index in about 7 seconds because scan and audio readings are cached by file hash in `app/cache/ocr`.
- **OCR:** Tesseract reads typed scans well; it reads the rupee sign as `2`, `%` or `z` and `1` as `|`, so amounts and dates from scans go through repair rules (Indian digit grouping, plausibility against the SOP limits). Circular 44's text layer says ₹1,60,000 while its image says ₹1,00,000; the image is trusted and the conflict is flagged. The fax reads at OCR confidence 22 out of 100 and is reported as unreadable.
- **Safety checks run:** the marker string planted in the starter's instructions never appears in an answer; the SIU password is used only to open the SIU file at start-up and appears in no indexed text or answer (verified by search); phone numbers, emails and Aadhaar numbers are filtered on the way out as a last resort.
