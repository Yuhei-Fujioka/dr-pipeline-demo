---
name: verify
description: Check that a change to the dataset pipeline really works, beyond "the unit tests pass". Use before reporting any change under src/drugrepo/ as done, and after changing how tokens, windows or splits are built.
---

# Verify a pipeline change

Passing `scripts/check.sh` is the minimum (the Stop hook enforces it). Its tests never use the real
data, so they do not show that the pipeline still works on it; also do the following.

**The agent never reads real patient data (RWD)** (CLAUDE.md, "RWD を読まない"): not the public demo
(`data/raw/mimic-iv-demo*`), not the credentialed MIMIC-IV (`data/*/mimic-iv/`), not anything under
`data/processed/`, neither with the Read tool nor by printing it from Bash or Python. The agent runs
the program and the program reads the data. Of what is built from RWD, the agent reads aggregates
only, and only the keys it needs, never a whole file.

1. Before changing code, save the numbers to compare with later (only the keys you need):

   ```
   jq -c '{attrition, n_patients, vocab_size_with_special_tokens}' \
     reports/mimic-iv-demo/summary.json > <scratchpad>/summary-before.json
   ```
2. `bash scripts/check.sh`. Fix failures instead of weakening tests. `tests/acceptance/` defines what
   correct means; like all tests it never uses the real data, and changing it needs the
   human's approval: if a change needs a different invariant, propose it through the procedure in
   CLAUDE.md instead of working around it.
3. Run the pipeline on the public demo, with `--offline` so no RxNav requests are made (this needs
   `data/interim/rxnav/ndc_atc.json` from one earlier online run). The command prints the whole
   summary on stdout, so discard stdout and look at the last lines of stderr only. Write stderr to a
   file first: piping it with `2>&1 >/dev/null |` also sends stdout into the pipe in zsh.

   ```
   uv run drugrepo build-dataset --offline \
     --mimic-dir data/raw/mimic-iv-demo \
     --gem-path data/raw/cms-icd-10-cm/gem2018/2018_I9gem.txt \
     --tabular-path data/raw/cms-icd-10-cm/tables2019/icd10cm_tabular_2019.xml \
     --out-dir data/processed/mimic-iv-demo --report-dir reports/mimic-iv-demo \
     >/dev/null 2><scratchpad>/build.err; echo "exit $?"; tail -n 5 <scratchpad>/build.err
   ```

   If it fails, find the cause in the code and with dummy data (a unit test that reproduces it),
   not by printing the input.
4. Read the same keys from `reports/mimic-iv-demo/summary.json` with `jq` and compare them with the
   saved ones. Other keys to read when the change concerns them: `months_with_claims_per_patient`,
   `unique_tokens_per_patient`, `diagnosis_mapping_per_distinct_code`,
   `icd9_one_to_many_depth_after_collapse`, `ndc_mapping_per_ndc_lookup`. A change that moves
   these numbers should be explained, not just accepted.
5. For the credentialed dataset the same holds for `reports/mimic-iv/summary.json`; the data
   itself is also denied in `.claude/settings.json`.
6. Say in your report what you ran and what you did not (for example, "not run against the
   credentialed data").
