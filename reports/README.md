# reports/

Generated output lands here and is git-ignored: `python -m house_sim --verify` writes `verification.jsonl`,
`verification_run.json`, `coverage_summary.json`, `COVERAGE.md`, `pending.jsonl` and the root `coverage.csv`;
`--leaderboard` writes `leaderboard.*`; `cache/` holds verifier caches; `rl_eligible.jsonl` is where
[docs/TRAINING.md](../docs/TRAINING.md) puts `tools/rl_eligible.py`'s output. `test_commitment.json` is the public
test-split commitment and is meant to be committed.
