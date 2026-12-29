# Review guidance

What counts as a failure in this repository, for `reviewer` and any other review:

- **Patient-level data leaves its place.** Patient-level values printed, logged, committed, written
  outside `data/`, or sent to an external service (RxNav receives NDC codes only).
- **Leakage.** A patient in more than one of train, val and test, or a vocabulary built from anything
  but the training split.
- **Silent loss.** Records, codes or NDCs dropped without being counted in `summary.json`.
- **Guardrails weakened.** Edits that loosen `.claude/settings.json` deny rules, the hooks,
  `scripts/check.sh` or `tests/acceptance/`.
- **Unrecorded clinical judgement.** A change to how diagnoses, drugs or windows are mapped that is
  not listed in the decisions section of `CLAUDE.md`.

Report at most five findings, most serious first. Style and naming nits are out of scope: the
formatter and linter decide those.
