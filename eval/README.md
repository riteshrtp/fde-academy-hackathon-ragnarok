# Our own tests

| File | What it holds |
|---|---|
| `questions.jsonl`, `key.jsonl` | 53 end-to-end questions in the same format as `scenarios/`: 8 own-claim status, 5 another-customer refusals, 12 payable amounts, 6 counts, 3 masked phone numbers, 14 document questions with the deciding clause, 5 things to decline |
| `retrieval.jsonl` | 48 retrieval questions, each with the file and clause that decide it, across text PDFs, scans, an image, audio, spreadsheets, Word, Markdown, CSV and a protected PDF |

Expected answers for the claim questions come straight from the database tables, not from the assistant's code (`tools/make_eval.py` shows how). Run them:

```bash
python app/app.py &
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval_answers.jsonl
python tools/score.py --key eval/key.jsonl --answers eval_answers.jsonl
python tools/eval_retrieval.py            # recall at 1 and 5, by kind of source, with each retrieval change measured
```
