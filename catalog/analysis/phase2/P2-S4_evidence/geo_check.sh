#!/bin/sh
# The 51 realistic specs with --camera geometric on the merged tree (P2-S4 merge gate); caches and check log in scratch.
S=C:/Users/keanu/.claude/projects/C--Users-keanu-OneDrive-Desktop-house-ai/orchestration/p2_P2-S4-merge
mkdir -p $S/geo
export HOUSE_SIM_HOUSE_CACHE=$S/geo/cache HOUSE_AI_CHECK_LOG_DIR=$S/geo/check_log PYTHONDONTWRITEBYTECODE=1
cd C:/Users/keanu/OneDrive/Desktop/house_ai
for f in tasks/authored/*__perception.json; do
  n=$(basename $f .json)
  python -m house_sim --check $f --camera geometric --workers 3 --no-cache --json $S/geo/$n.jsonl > $S/geo/$n.log 2>&1
  echo "$n rc=$?" >> $S/geo/summary.log
done
echo done >> $S/geo/summary.log
