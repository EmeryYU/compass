#!/bin/bash
# Run one experiment; stop it (and only it) once two of its jobs have ended on an HTTP 429. Then
# requeue the 429 failures and the interrupted jobs without using an attempt (the infrastructure
# rule), wait 30 minutes and restart, at most 5 rounds. Every requeue is logged in the guard file.
#   bash bench/core/guarded_run.sh configs/experiments/<name>.toml <name>
cd "$(dirname "$0")/../.." || exit 1
CFG=$1; EXP=$2; LOG=results/$EXP.log; DB=results/$EXP/jobs.sqlite

count429() {
  python3 - "$DB" <<'PY'
import json, sqlite3, sys
from pathlib import Path
try:
    rows = sqlite3.connect(sys.argv[1]).execute("select run_dir from jobs where status='done' and exit_reason='failed'").fetchall()
except sqlite3.Error:
    rows = []
n = 0
for rd, in rows:
    try:
        if '429' in (json.load(open(Path(rd) / 'run.json')).get('exit_detail') or ''): n += 1
    except (OSError, ValueError):
        pass
print(n)
PY
}

requeue() {
  python3 - "$DB" <<'PY'
import json, sqlite3, sys
from pathlib import Path
db = sqlite3.connect(sys.argv[1])
keys = [k for k, in db.execute("select key from jobs where status='running'")]
for k, rd in db.execute("select key, run_dir from jobs where status='done' and exit_reason='failed'").fetchall():
    try:
        if '429' in (json.load(open(Path(rd) / 'run.json')).get('exit_detail') or ''): keys.append(k)
    except (OSError, ValueError):
        pass
for k in keys:
    db.execute("update jobs set status='pending', attempts=max(attempts-1,0) where key=?", (k,))
db.commit()
print(len(keys), "requeued without an attempt:", " ".join(keys))
PY
}

for round in 1 2 3 4 5; do
  echo "--- round $round start $(date -u +%H:%M:%S)" >> "$LOG"
  python3 -u -m bench.core.experiment "$CFG" >> "$LOG" 2>&1 &
  SCHED=$!
  tripped=0
  while kill -0 $SCHED 2>/dev/null; do
    sleep 20
    if [ "$(count429)" -ge 2 ]; then
      tripped=1
      echo "GUARD $(date -u +%H:%M:%S): two or more jobs ended on 429; stopping $EXP"
      kill $SCHED
      for pid in $(pgrep -f "bin/codex exec"); do
        cwd=$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
        case "$cwd" in *"/results/$EXP/"*) kill -TERM -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null ;; esac
      done
      break
    fi
  done
  wait $SCHED 2>/dev/null
  [ "$tripped" -eq 0 ] && break
  for i in $(seq 1 12); do pgrep -f "results/$EXP/jobs" > /dev/null || break; sleep 10; done
  pkill -f "results/$EXP/jobs" 2>/dev/null
  echo "GUARD $(date -u +%H:%M:%S): $(requeue)"
  sleep 1800
done
echo "scheduler ended $(date -u +%H:%M:%S)"
tail -5 "$LOG"
