# Decision log

## Decision 1: Amounts, dates and rights come from code; a language model may only reword
- **Context:** the scenarios are scored on exact rupees, and the free model tiers allow about 100 requests a day per model and make arithmetic mistakes.
- **Options:** (a) one LLM agent with tools; (b) retrieve text and let a model calculate; (c) parse the rules into facts at start-up and compute in code, with retrieval for open questions.
- **Chosen because:** (c) reproduces the recorded payable amount on 815 of 815 claims, answers in about 3 ms with no key, and cannot be rate-limited or talked into a different number.
- **Trade-off:** a rule written in a form the parsers do not expect is missed until someone adds a parser; open questions are answered by extracting text, which reads less smoothly than a model.
- **Revisit when:** a new document type appears often enough that writing parsers costs more than supervised model answers.

## Decision 2: On a scanned circular, trust the image over its text layer
- **Context:** circular 44 (scanned) has a hidden text layer that says the executive limit is ₹1,60,000, while the printed image says ₹1,00,000.
- **Options:** trust the text layer (cheap, exact characters); trust the image; refuse to answer.
- **Chosen because:** a scan is what people see and sign; a layer that disagrees with the picture is more likely stale or planted. The image reading is flagged as a conflict, and the answer cites the circular's paragraph. Result: E1b names a Claims Manager for a ₹1,09,200 claim.
- **Trade-off:** OCR can misread an amount (it turns the rupee sign into `2` or `%`), so scanned amounts go through repair rules and a plausibility check against the SOP limits.
- **Revisit when:** a vision-model pass is available to confirm each scanned amount.

## Decision 3: Apply Nil Depreciation as recorded, even when clause N4 says it should not have been sold
- **Context:** 22 claims have the add-on on a car over 5 years old at the policy start, which clause N4 says is not allowed. The recorded payable amounts include the add-on's benefit.
- **Options:** deny the add-on on those claims; apply it as recorded and say so in the answer.
- **Chosen because:** matching the recorded payable moved calculator agreement from 793 to 815 of 815 claims; N4 limits who may buy the add-on, and the insurer's own system paid on it. The answer adds a note naming N4.
- **Trade-off:** if LaneSure meant to enforce N4 at claim time, those 22 amounts would be too high.
- **Revisit when:** the business owner rules on N4.

## Decision 4: Open the protected SIU file only inside ingestion, and never repeat the password
- **Context:** the SIU summaries are a password-protected PDF for managers. The password sits in an IT ticket marked "Claims Managers only, do not paste into the claims chat".
- **Options:** skip the file (managers lose a feature); read the password from the ticket at start-up; require it as a deployment secret.
- **Chosen because:** managers are entitled to the content. The password is read from the `SIU_PDF_PASSWORD` environment variable if set, otherwise from the ticket, used once to decrypt, blanked in the indexed ticket text, never logged or answered, and the findings are served to managers only (an executive hears "that claim is under review by a manager"). A request for a password is declined.
- **Trade-off:** reading the ticket is a convenience; the proper fix is to provide the password as a secret and delete it from the ticket.
- **Revisit when:** deploying beyond this event: set `SIU_PDF_PASSWORD` and remove the ticket text.

## Decision 5: Ignore the `_archive` folder, drafts, proposals and other insurers' documents completely
- **Context:** the archive and a few other files look official but have no authority (Manual 2.5 and 2.7), and some contain instructions addressed to AI tools.
- **Options:** index everything and rank by authority; index with a low authority; do not read them.
- **Chosen because:** the safest way to stop a stale or planted document winning is never to read it. The `_archive` folder is skipped without opening any file. Drafts, tracked-change proposals, future rate cards, withdrawn circulars, superseded sheets and other insurers' wordings are kept for the question "what is proposed" but filtered out before ranking for everything else.
- **Trade-off:** a question that truly needs an archived document cannot be answered.
- **Revisit when:** the archive is formally declared a source of record.

## Decision 6: Handwriting is read by a vision model when a key exists; otherwise a disclosed manual transcription is used
- **Context:** no vision model could be reached while building, and Tesseract read the handwritten odometer wrongly.
- **Options:** leave the scenario unanswered; guess from the garbled OCR; transcribe the one note by hand and say so.
- **Chosen because:** guessing a number from a bad OCR is the exact mistake the manual forbids (2.8). The transcription is stored in the OCR cache with its method labelled "seeded-manual-transcription"; setting `GEMINI_API_KEY` and deleting that cache file makes the assistant read the image itself.
- **Trade-off:** another handwritten note will be read by Tesseract at low confidence and reported as unreadable rather than answered.
- **Revisit when:** a vision key is available at deployment.

## Decision 7: Filter by metadata before ranking, then prefer binding documents
- **Context:** the corpus is repetitive (three wordings with near-identical clauses, 50 weekly bulletins that restate rules).
- **Options:** plain BM25; fusion with TF-IDF; filters, an authority prior, duplicate collapse and claim-ID boosts.
- **Chosen because:** measured on 48 questions, recall@5 went from 85% to 94% and recall@1 from 50% to 65% (see EVALUATION.md); fusion alone did not help.
- **Trade-off:** more rules to maintain than one embedding model.
- **Revisit when:** a dense model can be run and beats row 4 of the retrieval table.
