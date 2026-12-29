The per-entry analysis records (`part_*.jsonl`), the seed feature index (`seed_features.json`) and the field census
(`field_census.json`). The spec lint and the verifier read them (`house_sim/tasks/lint.py`, `verify.py`, `seeds.py`);
`tools/seed_features.py` and `tools/field_census.py` rewrite the index and the census.
The `caused` / `uncaused` counts of the committed census are not usable: it was recorded while the tool counted every
physical write as uncaused. The next full census run replaces them; nothing reads them.
