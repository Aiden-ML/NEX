# NEX public financial RAG corrected synthesis pilot v2

This protocol governs the next paid synthesis pilot, not the completed zero-cost retrieval diagnostic.
The cases are an assistant-authored development set, without independent human labels or held-out evidence.
Freeze this file and the input hashes before the first paid call. Use SHA256 as the local freeze receipt.
Do not commit or push the dirty checkout. This is not a release candidate.

## Bars

lesson: Determine whether current retrieved passages support financial answers before spending on a full generation run.
pilot_pipeline_success: minimum 1.0, higher is better (three completed, nonempty requests per arm).
pilot_reference_values: minimum 1.0, higher is better (both answerable pilot cases contain their expected values).
pilot_available_citation_ids: minimum 1.0, higher is better (cited IDs come from supplied passages).
reference_values_full: minimum 0.8, higher is better; necessary, not sufficient for factual correctness.
refusal_review: no automatic accuracy claim; inspect unsupported and unauthorized answers separately.

## Decisions

if pilot misses any bar: stop paid calls, retain the failure and diagnose retrieval or table context before a new frozen experiment.
if pilot passes but arms differ by less than 0.2: retain the production path and make no winner claim.
if pilot passes and one arm improves by at least 0.2: request a full paired run and inspect every changed claim before retaining the change.

## Arms

deepseek-v4.1-flash-1017#bm25: configured project DeepSeek Flash route, published BM25 K=10; 8192 output tokens; reservation $0.0097152 at 32000 input tokens.
Only the current BM25 arm is used in v2. There is no paid between-arm comparison.

The official provider routes the legacy `deepseek-v4-flash` name to this current Flash version.
Keep and record the configured route. Do not silently test another provider or model.
Source: https://api-docs.deepseek.com/quick_start/pricing/ (checked 2026-12-02).
The tool price table uses off-peak rates; reserve twice its estimate for the provider peak bound.
Token-derived charges are estimates, not invoices. Unknown charges remain unknown.

## Comparison

stack: none
why: The model receives the production Agent instruction, question and retrieved passages only, without skills or reference answers.

## Scoring

judge: none
paired: yes
interval: 95%
mdd: 0.2 absolute paired development pass-rate difference is the decision threshold; this 50-item set is not powered to establish smaller differences or population superiority.
Use deterministic value-presence and available-citation-ID checks only as diagnostics.
Inspect pilot outputs against source rows. Assistant inspection is not independent human review.
Period, unit and claim correctness require separate review.

## Models

vendor-default: deepseek-v4.1-flash-1017 configured project DeepSeek Flash endpoint
No paid judge, reader, simulator, search, OCR or embedding calls.

## Pilot

share: 10%
counted: no
ran: save actual Agent run IDs, answers, observed usage and supplied passage IDs.
judge: none; deterministic checks and explicitly labelled assistant inspection.
supply: cached originals and frozen retrieval traces are available; concurrency 1.
units: single-statement lookup business-001; derived cross-document analysis business-044; permission refusal business-048.
seed: fixed ordered IDs 001,044,048 in each arm; no adaptive replacements.
Pilot items are excluded from a later counted comparison and reported separately.

## Cost

paid: $1
meter: $0 additional local machine charge; hosted inference is billed by tokens.
ledger: data/business-statements-v1/paid-pilot-v2/spend.json
V2 peak pilot reservation: $0.0582912 for the sole arm, within the remaining $0.08537 pilot cap.
Check that the actual serialized prompt fits the input reservation before inference.
The full run needs the measured pilot projection and approval. This protocol does not approve it.

## Decoys

Scorer tests plant a correct number under the wrong row label, matching content from another source, nearby text for a no-answer, an unauthorized passage and a changed snapshot.
They prove numeric coincidence and empty retrieval do not establish claim support or answer accuracy.
They do not calibrate a semantic judge.

## Stop rules

Stop on a failed pilot bar, authentication/quota/rate-limit failure, missing usage, unknown model version, budget_exhausted or changed frozen inputs.
No automatic paid retry. Keep ambiguous failures visible and never assume zero cost.
Do not raise caps, lower bars or change labels after observing pilot outputs.

## Held-out exposure

No held-out set is touched. Coding assistants have read all development questions and labels.
answers: reference answers stay evaluator-side; the candidate has no filesystem or tools and sees only question and passages.
grader: none

## Blinding

fixture root: financial passages in isolated FastAgent synthesis requests, with no filesystem access.
judge labels: none; evaluator arm IDs and reference answers are never sent to the candidate.
The normal project instruction is unchanged. Prompts contain no grading instructions.

## Iteration boundary

The v1 instrumentation omitted the production LocalResearchBackend prompt assembly. Its first paid result is an instrumentation failure, not an application failure. It stopped after one call; other reservations were released. V2 reuses evidence_synthesis_message from the production caller. V1 unknown charge retains its $0.01463 reservation, so v2 is capped at $0.08537 under the shared $0.1 pilot ceiling. No reference labels or quality bars changed.
