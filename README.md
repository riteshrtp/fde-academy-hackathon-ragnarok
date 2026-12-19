# LaneSure Claims Desk Assistant

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

An assistant for LaneSure General Insurance's claims desk. A customer, a claims executive or a claims manager asks in plain words and gets the right answer, with the clause that decides it, and with private data masked according to who is asking.

| | |
|---|---|
| Live assistant | [https://fde-academy-hackathon-ragnarok.vercel.app/](https://fde-academy-hackathon-ragnarok.vercel.app/) · [`/ask`](https://fde-academy-hackathon-ragnarok.vercel.app/ask) · [`/docs`](https://fde-academy-hackathon-ragnarok.vercel.app/docs) |
| Video walkthrough | [proposal_video.mp4](proposal_video.mp4) |
| Team | Rahul Solanki ([@RahulSolanki1487](https://github.com/RahulSolanki1487)), solo |

## What it does

- **Works out what LaneSure owes, to the rupee, in code.** The payable amount follows the wording clause C8 step by step: the right wording version from the policy start date, depreciation by material and vehicle age, Nil Depreciation limits, consumables caps, deductibles, constructive total loss. Checked against all 815 claims whose payable amount is recorded in the database: 815 of 815 match. _"Work out the payable amount on claim CL-26-0004802."_ gives ₹35,970.
- **Knows which document wins.** A withdrawn circular, a proposed endorsement, a draft SOP, a superseded rate sheet, another insurer's wording and the `_archive` folder are never used as authority. A chain such as SOP, circular 33, its withdrawal, then circular 43 resolves to today's ₹60,000 photo limit. _"Up to what estimate can a collision claim be assessed on photographs today?"_
- **Reads what is not text.** Scanned circulars, a handwritten field note, a chat screenshot, a signed letter, a fax and a phone recording are read by OCR and offline speech recognition. An illegible fax is reported as unreadable, never guessed. _"What odometer reading did the surveyor record on CL-26-0002811?"_ gives 1,62,400 km and the referral rule that follows.
- **Keeps private things private.** A customer sees only their own claims (or a claim a signed letter authorises them for); executives see phone and email masked to the last four characters; SIU findings are manager-only; Aadhaar is never shown beyond its last four digits; orders hidden in documents or in the database are treated as data.
- **Takes a spoken question on the same endpoint.** `POST /ask` still accepts a text `question`. Send base64 audio in `voice` instead, and the assistant transcribes it with OpenRouter Fish Audio Transcribe 2 Pro (free), then answers as usual. The reply includes `transcript` so the caller can see what was heard.

## How it works

```mermaid
flowchart LR
    C([Customer]) --> A
    E([Claims executive]) --> A
    M([Claims manager]) --> A
    A["POST /ask<br/>FastAPI"] --> V{"Voice?<br/>Fish Audio Transcribe 2 Pro"}
    V --> G{"Who is asking?<br/>role and ownership gate<br/>refusals: legal advice, changes,<br/>others' data, hidden orders"}
    G --> R["Intent router<br/>about 20 handlers"]
    R --> X["Calculator (clause C8)<br/>authority, intimation, towing,<br/>garage timeline, labour rate"]
    R --> D[("Claims database<br/>read-only SQLite<br/>validated SELECT")]
    R --> S["Retrieval fallback<br/>BM25 + TF-IDF fusion,<br/>metadata filters first,<br/>authority prior, clause boost"]
    I["Start-up ingestion from DATA_DIR<br/>per file type: PDF text, scans (OCR),<br/>handwriting, audio (ASR), xlsx, docx,<br/>tracked changes, protected PDF"] --> K[("Knowledge base<br/>clause-level chunks +<br/>parsed facts: wordings, rates,<br/>circulars, garages, manual")]
    K --> X
    K --> S
    S --> L["Optional free LLM<br/>rewords only, never supplies facts"]
```

Every fact is parsed from the documents and database at start-up, so pointing `DATA_DIR` at a changed folder changes the answers. Nothing about a particular claim is written into the code. Each chunk carries its document type, version, effective dates, status (in force, stale, draft, proposed, future, superseded, external, unreadable), authority rank and read method; the filters run before ranking.

## Run it on your laptop

```bash
pip install -r app/requirements.txt     # also needs the Tesseract program: apt install tesseract-ocr
python app/app.py                       # serves http://localhost:8000/ask, docs at /docs
```

Open `http://localhost:8000/` for the landing page, then sign in and go to `/chat`. Sign in with a migrated customer or staff email, or with a customer/staff ID such as `CU-10001` or `ST-031`. Any password is accepted. Sample accounts: `kunal.mehta0@example.com` (customer) and `lakshmi.fernandes@lanesure.example` (claims manager). After sign-in, `/chat` lists earlier conversations for that person. `POST /ask` stays open for the scorer and does not require a session. `GET /health` reports that the assistant is ready. Login data and chat history live in `app/auth.db`, separate from the read-only claims database.

The assistant answers without any API key. Keys are optional: set `GEMINI_API_KEY` (reads handwriting and table images with a vision model) and `LLM_CHAIN` (see `app/.env.example`; lets a hosted model reword answers that come from document search). Voice questions can use `OPENROUTER_API_KEY` with `STT_MODEL` (default `fish-audio/transcribe-2-pro:free`). If the OpenRouter account has no audio credit, `/ask` skips the hosted call after a short check and transcribes WAV offline with PocketSphinx, so the request does not wait on a paid gate. Never commit keys. `DATA_DIR` is optional.

A voice request uses the same `POST /ask` body, with `question` omitted and `voice` set to base64 audio (`voice_format` optional: `wav`, `mp3`, `webm`, `ogg`, `m4a`, `flac`, `aac`). Text `question` still works as before.

To test: `python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl` then `python tools/score.py --scorecard SCORECARD.md`.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | 110 of 110 checked points; voice (4 points) is shown in the video |
| Our own tests in `eval/` | 53 of 53 questions handled (110 of 110 points) |
| Payable-amount calculator against recorded payables | 815 of 815 |
| Retrieval, deciding clause in top 5 / top 1 (48 questions) | 94% / 65% |

The details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the key decisions in [DECISIONS.md](DECISIONS.md).

## Built with

Python 3.12, FastAPI, pdfplumber, PyMuPDF, pypdf, openpyxl, python-docx, sqlglot, rank-bm25, scikit-learn, Tesseract and OpenCV (OCR), PocketSphinx (offline speech recognition). Optional: Gemini and Groq/OpenRouter free tiers. Built with Claude (Anthropic) as the AI coding assistant.

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*
