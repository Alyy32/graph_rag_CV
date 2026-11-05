# Validator development benchmark

Run from the project virtual environment:

    python .\validation_benchmark\evaluate.py --device cuda

Uses your existing Transformers/PyTorch installation and cached multilingual NLI model. No database access. No files are written unless --output is explicitly passed.

32 draft passage/skill pairs: 8 observed CV passage combinations and 24 synthetic examples. Reference decisions are assistant drafts, not independent human annotations. The synthetic examples are contrast cases, not real CVs. They may favor known wording and are not a held-out test set. Observed passages reuse known development failures and must not be used to claim general accuracy. Review references with a domain expert and collect separate, anonymized French/English CV examples before choosing a deployment threshold.

Compares the actual v5 short-claim/evidence-gate decision logic (frozen snapshot) against the earlier full-definition hypothesis on the same NLI model. This is an ablation of validation logic, not a comparison between different pretrained models. It intentionally isolates validation: retrieval and manual-review overrides are not evaluated.

The short-claim gate also requires a requirement-specific lexical anchor from
the ESCO label or definition. A concrete action alone is not enough: database
modelling can support database/schema skills, but cannot by itself support data
mining or data processing. This is a conservative evidence filter, not a
replacement for calibrated NLI or human review.

The provisional default entailment threshold is `0.65`. It was selected only
as a development setting because it improved recall without false accepts on
this draft benchmark; `threshold_calibrated` remains false and the setting
must not be treated as production calibration.

A reference of "supported" means the passage supports the skill, not that the person is proficient. "insufficient" means the passage does not establish it. Suggestions count as predicted positive; uncertain and no-evidence outputs are not accepted. Thus uncertainty on an actually supported pair counts as a missed supported case, and uncertainty on an insufficient pair is not a false accept. Abstentions are reported separately. Precision is N/A if the validator accepts nothing, not 100%.

No threshold tuning on this benchmark should be reported as independent test performance. Scores are draft development diagnostics only.

Run the focused regression checks with:

    python -m unittest validation_benchmark.test_validator
