#!/bin/bash
# Like guarded_run.sh, but also stops the experiment once 2 of its runs have failed on an
# infrastructure error (codex start-up "Failed to load cloud config bundle", HTTP 429/5xx, a failed
# connection). Then it requeues those and the interrupted jobs without using an attempt, waits
# 10 minutes and restarts, at most 12 rounds. Every requeue is logged in the guard file.
#   bash bench/core/guarded_run2.sh configs/experiments/<name>.toml <name>
cd "$(dirname "$0")/../.." || exit 1
CFG=$1; EXP=$2; LOG=results/$EXP.log; DB=results/$EXP/jobs.sqlite

infra_keys() {
  python3 - "$DB" <<'PY'
import json, re, sqlite3, sys
from pathlib import Path
db = sqlite3.connect(sys.argv[1], timeout=30)
out = []
for k, rd in db.execute("select key, run_dir from jobs where status='done' and exit_reason in ('error','failed')"):
    try:
        d = json.load(open(Path(rd) / 'run.json')).get('exit_detail') or ''
        e = Path(rd) / 'harness' / 'exec.err'
        err = e.read_text(errors='replace') if e.exists() else ''
    except (OSError, ValueError):
        continue
    if ('Failed to load cloud config bundle' in err or re.search(r'\b(429|50[0-4])\b', d)
            or 'Connection failed' in d or 'gaierror' in d):
        out.append(k)
print(" ".join(out))
PY
}

requeue() {
  python3 - "$DB" "$1" <<'PY'
import sqlite3, sys
db = sqlite3.connect(sys.argv[1], timeout=30)
keys = [k for k, in db.execute("select key from jobs where status='running'")] + sys.argv[2].split()
for k in keys:
    db.execute("update jobs set status='pending', attempts=max(attempts-1,0) where key=?", (k,))
db.commit()
print(len(keys), "requeued without an attempt:", " ".join(keys))
PY
}

for round in $(seq 1 12); do
  echo "--- round $round start $(date -u +%H:%M:%S) (guard v2)" >> "$LOG"
  python3 -u -m bench.core.experiment "$CFG" >> "$LOG" 2>&1 &
  SCHED=$!
  tripped=0
  while kill -0 $SCHED 2>/dev/null; do
    sleep 15
    K=$(infra_keys)
    if [ "$(echo $K | wc -w)" -ge 2 ]; then
      tripped=1
      echo "GUARD $(date -u +%H:%M:%S): $(echo $K | wc -w) runs failed on infrastructure errors; stopping $EXP"
      kill $SCHED
      for pid in $(pgrep -f "bin/codex exec"); do
        cwd=$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
        case "$cwd" in *"/results/$EXP/"*) kill -TERM -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null ;; esac
      done
      break
    fi
  done
  wait $SCHED 2>/dev/null
  if [ "$tripped" -eq 0 ]; then
    K=$(infra_keys)
    [ -z "$K" ] && break
    echo "GUARD $(date -u +%H:%M:%S): scheduler ended with infrastructure failures"
  fi
  for i in $(seq 1 12); do pgrep -f "results/$EXP/jobs" > /dev/null || break; sleep 10; done
  pkill -f "results/$EXP/jobs" 2>/dev/null
  K=$(infra_keys)
  echo "GUARD $(date -u +%H:%M:%S): $(requeue "$K")"
  sleep 600
done
echo "scheduler ended $(date -u +%H:%M:%S)"
tail -5 "$LOG"
