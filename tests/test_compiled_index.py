"""tasks/specs.jsonl and tasks/id_to_family.jsonl are generated (`python -m house_sim --compile`) but committed, and
`--task ID` / `--demo ID` read their specs from them: they must match what the compiler builds from tasks/authored/
and the catalog now, or a fresh clone runs an older version of an edited spec."""
import json
import unittest

from house_sim.catalog import ROOT, read_jsonl
from house_sim.compiler import build_records, family_rows


def canon(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True)


class CompiledIndexTests(unittest.TestCase):
    def test_the_committed_index_matches_the_authored_specs(self):
        records = build_records()
        for name, rows in (("specs.jsonl", records), ("id_to_family.jsonl", family_rows(records))):
            committed = read_jsonl(ROOT / "tasks" / name)
            self.assertEqual([r["catalog_id"] for r in committed], [r["catalog_id"] for r in rows], name)
            stale = [r["catalog_id"] for r, c in zip(rows, committed) if canon(r) != canon(c)]
            self.assertEqual(stale, [], "tasks/{} is out of date for {} entries; run `python -m house_sim --compile` "
                                        "and commit the result".format(name, len(stale)))


if __name__ == "__main__":
    unittest.main()
