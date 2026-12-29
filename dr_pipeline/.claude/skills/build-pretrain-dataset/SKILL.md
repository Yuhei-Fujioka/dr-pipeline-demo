---
name: build-pretrain-dataset
description: Build or rebuild the pre-training dataset (pipeline stage 1) from MIMIC-IV tables (the public demo or the credentialed data), then check the aggregate summary. Use when changing data processing code, vocabulary settings, or when asked to produce a dataset.
---

# Build the pre-training dataset

**The agent never reads real patient data (RWD)** (CLAUDE.md, "RWD を読まない", decided by the
human): the public demo (`data/raw/mimic-iv-demo*`), the credentialed MIMIC-IV (`data/*/mimic-iv/`)
and the patient-level data built from them (`data/processed/`), neither with the Read tool nor by
printing it from Bash or Python. The agent runs the program and the program reads the data. The
credentialed data is also denied in `.claude/settings.json`, because MIMIC's data use agreement
restricts sharing patient-level data with external services. The reference tables hold no patients
and may be read: the CMS tables (`data/raw/cms-icd-10-cm/`) and the RxNav cache
(`data/interim/rxnav/`). Of what is built from RWD, read aggregates only
(`reports/<dataset>/summary.json`), and only the keys you need, never a whole file.

1. Choose the input:
   - Development: `data/raw/mimic-iv-demo` (public demo, 100 patients).
   - Real MIMIC-IV: only a path the human has provided under `data/raw/mimic-iv/` (credentialed access is
     a human step; see `docs/human-intervention-log.md`). Do not try to download MIMIC yourself.
2. Build. The command prints the whole summary on stdout, so discard stdout and look at the last
   lines of stderr only. Write stderr to a file first: piping it with `2>&1 >/dev/null |` also
   sends stdout into the pipe in zsh.

   ```
   uv run drugrepo build-dataset \
     --mimic-dir data/raw/<dataset> \
     --gem-path data/raw/cms-icd-10-cm/gem2018/2018_I9gem.txt \
     --tabular-path data/raw/cms-icd-10-cm/tables2019/icd10cm_tabular_2019.xml \
     --out-dir data/processed/<dataset> --report-dir reports/<dataset> \
     >/dev/null 2><scratchpad>/build.err; echo "exit $?"; tail -n 5 <scratchpad>/build.err
   ```

   The first run calls the NLM RxNav API once per NDC (minutes for the demo; only NDC codes and
   RxNorm ids are sent); results are cached in `data/interim/rxnav/ndc_atc.json`, and `--offline`
   uses only the cache. If the run fails, find the cause in the code and reproduce it with dummy
   data in a unit test, not by printing the input.
3. Check the aggregates with `jq`, one or a few keys at a time, for example
   `jq -c '.attrition' reports/<dataset>/summary.json`. Keys: `attrition`, `n_patients` (per split),
   `months_with_claims_per_patient`, `unique_tokens_per_patient`, `vocab_size_with_special_tokens`,
   and the mapping counts for diagnoses (`diagnosis_mapping_per_distinct_code`,
   `icd9_one_to_many_depth_after_collapse`) and NDCs (`ndc_mapping_per_ndc_lookup`). A high
   unmapped share means the dataset is thinner than it looks.
4. Run `bash scripts/check.sh` after changing any code under `src/drugrepo/data/`. Tests never use the
   real data (CLAUDE.md): a test that needs data makes dummy data with the features it checks.
   To check a new case, add it to that dummy data.
5. Judgement calls about clinical meaning (how to collapse one-to-many ICD-9 mappings, the 12-month window,
   how ATC levels and combination classes are handled) are **human decisions**. Propose a default, state
   the trade-off, and record the question with the `log-human-intervention` skill instead of silently
   deciding.
