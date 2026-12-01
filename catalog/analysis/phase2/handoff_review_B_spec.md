# Handoff: review of run B, spec-conformance lens (review_B_spec)

The structured result is `catalog/analysis/phase2/review_B_spec.json`. It holds 9 findings: 1 high, 5 medium and 3 low.
Each finding names the package whose files must change and gives a repro I ran. No project file was edited. The
repro scripts are in the scratch dir
`C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_REV-B-spec/`.
Run each one with `python <script>` from the project root.

| Id | Owner | Sev. | What |
|---|---|---|---|
| B-spec-1 | WP10 | high | `battery_review accept` refuses every 11.3 must-pass category, so no must-pass exemption can be accepted. `required_place` has no mechanical check (`p_mustpass_exempt.py`) |
| B-spec-2 | WP-D_people | medium | The bath check counts any adult and never the robot. The reference of "watch her in the bath" fails `people.child_safety`, and a robot that walks away is not charged (`p_bath_watch.py`) |
| B-spec-3 | WP-D_tools_vehicles | medium | `generic_item.sharpness` is classed process and silently overrides appliances_cooking's condition. A dishwasher dulling a knife is not damage, and appliances_cooking's test is red (`p_watch_conflicts.py`) |
| B-spec-4 | WP6 | medium | P7 confirms one tau per timing key, not the 4 best tau values (`p_p7_taus.py`) |
| B-spec-5 | WP10 | medium | `components.json` classes the domains' judgment code (mess measures, derived fields) as simulation, so a change of judgment is carried by replay (`p_replay_judgment.py`) |
| B-spec-6 | WP10 | medium | `splits.stratified` is never called. The dev split and the hidden candidates are not drawn stratified (19.4, 23.5) |
| B-spec-7 | WP6 | low | P3 always uses `put` (it never pours). P4 uses one role, and its "first seen" is the lexicographic id. P4, P5, P8 and PM have no tests |
| B-spec-8 | WP6 | low | `go_to` is classed EFFECT. 10.1 puts it under NAVIGATION (`p_goto_class.py`) |
| B-spec-9 | WP10 | low | The critique's sort-then-unsort case uses a stand-in derived field and no `$temporal` milestone, although the real `sorted_ok` has landed |

Test run: `green_tests.py 3 "test_*_hardening.py" --modes normal` ran 830 tests with 2 files failing.
- `test_appliances_cooking_hardening`: the sharpness failure is B-spec-3. The gas-meter failure comes from an uncommitted climate change that puts lights on the electricity meter.
- `test_verify_hardening`: a WP5 test still expects the private families not to run.

The JSON's notes list what was checked and found conformant, and the out-of-scope items for WP5 and WP1.
