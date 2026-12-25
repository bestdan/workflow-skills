#!/usr/bin/env bats

# The flush against a local bare repo standing in for the shared GitHub repo.
# Kill states are built directly (an unpushed commit, a dirty tree, a
# half-made clone) rather than by killing a process mid-step.

# The empty bare remote is built once per file and copied into each test.
setup_file() {
  pin_git_env "$BATS_FILE_TMPDIR"
  git init -q --bare -b main "$BATS_FILE_TMPDIR/empty.git"
  mkdir "$BATS_FILE_TMPDIR/references"
}

setup() {
  setup_test
  unset CO_REVIEW_HOST CO_REVIEW_LEDGER_REMOTE CO_REVIEW_SYNC_LOCK_TIMEOUT
  REMOTE="$TEST_TMPDIR/remote.git"
  cp -R "$BATS_FILE_TMPDIR/empty.git" "$REMOTE"
  export CO_REVIEW_LEDGER_REMOTE="file://$REMOTE"
  A="$TEST_TMPDIR/a"
  B="$TEST_TMPDIR/b"
  mkdir -p "$A" "$B"
}
teardown() { teardown_test; }
load test_helper

SCRIPT_REL=scripts/co-review-ledger-sync.py

# sync <dir> <host> <push|pull|check>
sync() {
  run env CO_REVIEW_HOST="$2" python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$1" "--$3"
}

# add_run <dir> <host> <run_id>: a run with every field set, and one finding
# carrying every field plus one nobody listed.
add_run() {
  printf '{"type": "run", "schema": 1, "run_id": "%s", "host": "%s", "ts": "2026-10-01T00:00:00Z", "repo": "org/private", "pr": 7, "base_sha": "aaa", "head_sha": "bbb", "mode": {"local": false}, "diff_lines": 10, "co_review_version": "2.94.0", "coordinator_model": "c", "reconciler_model": "m", "prereqs_ready_at": 90, "reviewers": [{"name": "claude", "disposition": "ran", "model": "m", "duration_s": 5, "ready_at": 100.5, "ready_disposition": "ran", "command": "secret-cmd --token x", "reason": "r"}, {"name": "devin", "disposition": "ran", "model": null, "duration_s": 9, "ready_at": null, "ready_disposition": "timed-out"}]}\n' \
    "$3" "$2" >>"$1/findings.jsonl"
  printf '{"type": "finding", "run_id": "%s", "host": "%s", "sources": ["devin"], "human_corroborated": false, "verdict": "wrong", "issue": "private prose", "rationale": "why", "recommended_fix": "fix", "file": "secret/path.py", "line": 3, "extra": "unlisted"}\n' \
    "$3" "$2" >>"$1/findings.jsonl"
}

remote_file() { git --git-dir="$REMOTE" show "main:ledgers/$1.jsonl"; }
commits() { git --git-dir="$REMOTE" rev-list --count main; }

# reference <dir> <host>: the shared file an uninterrupted first push of
# <dir>'s ledger produces, against a fresh remote. Several tests compare against
# the same ledger, so each result is kept for the file, keyed by the ledger's
# bytes and the host.
reference() {
  local key cached ref="$TEST_TMPDIR/ref.git" rdir="$TEST_TMPDIR/ref"
  key="$(cksum <"$1/findings.jsonl")"
  cached="$BATS_FILE_TMPDIR/references/$2.${key%% *}.${key#* }"
  if [ ! -f "$cached" ]; then
    rm -rf "$ref" "$rdir"
    cp -R "$BATS_FILE_TMPDIR/empty.git" "$ref"
    mkdir -p "$rdir"
    cp "$1/findings.jsonl" "$rdir/findings.jsonl"
    CO_REVIEW_LEDGER_REMOTE="file://$ref" CO_REVIEW_HOST="$2" \
      python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$rdir" --push >/dev/null
    git --git-dir="$ref" show "main:ledgers/$2.jsonl" >"$cached"
  fi
  cat "$cached"
}

@test "an unset remote prints off, exits 0, and makes no clone" {
  unset CO_REVIEW_LEDGER_REMOTE
  add_run "$A" ha r1
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: off"
  assert_file_not_exists "$A/shared"
}

@test "the first push to an empty remote creates main, and the receipt is the only output" {
  add_run "$A" ha r1
  add_run "$A" ha r2
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: pushed 2 runs"
  assert_equal "$(commits)" 1
  assert_equal "$(git --git-dir="$REMOTE" log -1 --format=%s main)" "ledger: ha +2 runs"
  assert_equal "$(remote_file ha | wc -l | tr -d ' ')" 4
}

@test "redaction copies only the allowlisted fields" {
  add_run "$A" ha r1
  sync "$A" ha push
  assert_success
  run python3 -c '
import json, sys
recs = [json.loads(l) for l in sys.stdin]
print(sorted(recs[0]))
print([sorted(r) for r in recs[0]["reviewers"]])
print(sorted(recs[1]))
' < <(remote_file ha)
  assert_line --index 0 "['co_review_version', 'coordinator_model', 'diff_lines', 'host', 'mode', 'prereqs_ready_at', 'reconciler_model', 'repo', 'reviewers', 'run_id', 'schema', 'ts', 'type']"
  assert_line --index 1 "[['disposition', 'duration_s', 'model', 'name', 'ready_at', 'ready_disposition'], ['disposition', 'duration_s', 'model', 'name', 'ready_at', 'ready_disposition']]"
  assert_line --index 2 "['host', 'human_corroborated', 'run_id', 'sources', 'type', 'verdict']"
  run remote_file ha
  refute_output --partial "private prose"
  refute_output --partial "secret"
  refute_output --partial "unlisted"
}

@test "a rerun with nothing new appends nothing, commits nothing, and needs no remote" {
  add_run "$A" ha r1
  sync "$A" ha push
  before="$(remote_file ha)"
  sync "$A" ha push
  assert_output "ledger sync: up to date"
  assert_equal "$(commits)" 1
  assert_equal "$(remote_file ha)" "$before"
  mv "$REMOTE" "$TEST_TMPDIR/gone.git"
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: up to date"
}

@test "a run whose last line is torn is skipped whole, not trimmed" {
  add_run "$A" ha r1
  printf '{"type": "run", "schema": 1, "run_id": "r2", "host": "ha", "reviewers": []}\n{"type": "finding", "run_id": "r2", "ho' >>"$A/findings.jsonl"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  run remote_file ha
  refute_output --partial '"r2"'
}

@test "rows committed but never pushed are pushed by the next flush" {
  add_run "$A" ha r1
  sync "$A" ha push
  add_run "$A" ha r2
  # Kill after the commit: a local commit the remote never saw.
  echo '{"junk": true}' >>"$A/shared/ledgers/ha.jsonl"
  git -C "$A/shared" commit -q -am "unpushed"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "a dirty clone is reset, and the shared file comes out the same" {
  add_run "$A" ha r1
  sync "$A" ha push
  add_run "$A" ha r2
  # Kill after the append: an uncommitted edit and a stray file.
  echo '{"junk": true}' >>"$A/shared/ledgers/ha.jsonl"
  echo stray >"$A/shared/ledgers/stray.jsonl"
  touch "$A/shared/.git/marker"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
  assert_file_exists "$A/shared/.git/marker"
  run git --git-dir="$REMOTE" show main:ledgers/stray.jsonl
  assert_failure
}

@test "a half-made clone and a leftover shared.tmp are discarded and recloned" {
  add_run "$A" ha r1
  mkdir -p "$A/shared/ledgers" "$A/shared.tmp/.git"
  echo junk >"$A/shared/ledgers/ha.jsonl"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_dir_exists "$A/shared/.git"
  assert_file_not_exists "$A/shared.tmp"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "a flush killed while it reclones leaves the last good copy" {
  add_run "$A" ha r1
  sync "$A" ha push
  before="$(cat "$A/shared/ledgers/ha.jsonl")"
  # A changed remote makes the clone unusable, and this one hangs the reclone.
  printf '#!/bin/sh\ntouch "%s/fetching"\nexec sleep 30\n' "$TEST_TMPDIR" >"$TEST_TMPDIR/fake-ssh"
  chmod +x "$TEST_TMPDIR/fake-ssh"
  run python3 -c '
import os, pathlib, signal, subprocess, sys, time
p = subprocess.Popen(sys.argv[2:], start_new_session=True)
for _ in range(150):
    if pathlib.Path(sys.argv[1]).exists():
        break
    time.sleep(0.1)
os.killpg(p.pid, signal.SIGKILL)
sys.exit(p.wait() != -signal.SIGKILL)
' "$TEST_TMPDIR/fetching" env GIT_SSH_COMMAND="$TEST_TMPDIR/fake-ssh" CO_REVIEW_HOST=ha \
    CO_REVIEW_LEDGER_REMOTE="ssh://hang.invalid/ledgers.git" \
    python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$A" --push
  assert_success
  assert_file_exists "$TEST_TMPDIR/fetching"
  assert_equal "$(cat "$A/shared/ledgers/ha.jsonl")" "$before"
}

@test "a flush killed between the two renames gets its copy back with no network" {
  add_run "$A" ha r1
  sync "$A" ha push
  mv "$A/shared" "$A/shared.old"
  mv "$REMOTE" "$REMOTE.away"
  sync "$A" ha push
  assert_output "ledger sync: up to date"
  assert_file_exists "$A/shared/ledgers/ha.jsonl"
  assert_file_not_exists "$A/shared.old"
}

@test "a failed push or pull keeps the last good copy, and the next flush reclones" {
  add_run "$A" ha r1
  sync "$A" ha push
  touch "$A/shared/.git/old-clone"
  add_run "$A" ha r2
  mv "$REMOTE" "$REMOTE.away"
  sync "$A" ha pull
  assert_output "$(printf 'ledger sync: ❌ unreachable\nledger sync: ❌ unreachable')"
  assert_file_exists "$A/shared/ledgers/ha.jsonl"
  mv "$REMOTE.away" "$REMOTE"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_file_not_exists "$A/shared/.git/old-clone"
  assert_file_not_exists "$A/shared.old"
}

@test "a clone mid-rebase is discarded and recloned" {
  add_run "$A" ha r1
  sync "$A" ha push
  add_run "$A" ha r2
  mkdir "$A/shared/.git/rebase-merge"
  touch "$A/shared/.git/marker"
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_file_not_exists "$A/shared/.git/marker"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "a clone of another remote is discarded and recloned" {
  add_run "$A" ha r1
  sync "$A" ha push
  git -C "$A/shared" remote set-url origin "file://$TEST_TMPDIR/elsewhere.git"
  add_run "$A" ha r2
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_equal "$(git -C "$A/shared" config --get remote.origin.url)" "$CO_REVIEW_LEDGER_REMOTE"
}

# rewrite_remote: replace main's history with a new root commit, same tree.
rewrite_remote() {
  local w="$TEST_TMPDIR/rewriter"
  git clone -q "$CO_REVIEW_LEDGER_REMOTE" "$w"
  git -C "$w" checkout -q --orphan fresh
  git -C "$w" commit -q -m rewritten
  git -C "$w" push -q -f origin fresh:main
}

@test "a rewritten remote is detected on the rejected push and the clone is rebuilt" {
  add_run "$A" ha r1
  sync "$A" ha push
  touch "$A/shared/.git/marker"
  rewrite_remote
  add_run "$A" ha r2
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: pushed 1 runs"
  assert_file_not_exists "$A/shared/.git/marker"
  assert_equal "$(git --git-dir="$REMOTE" log --format=%s main | tail -1)" rewritten
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "a push rejected because another host pushed is retried, and the clone survives" {
  add_run "$A" ha r1
  sync "$A" ha push
  touch "$A/shared/.git/marker"
  add_run "$B" hb x1
  sync "$B" hb push
  assert_output "ledger sync: pushed 1 runs"
  other="$(remote_file hb)"
  add_run "$A" ha r2
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: pushed 1 runs"
  assert_file_exists "$A/shared/.git/marker"
  assert_equal "$(remote_file hb)" "$other"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "two machines sharing a hostname both land their runs in the one file" {
  add_run "$A" same r1
  add_run "$B" same x1
  sync "$A" same push
  sync "$B" same push
  assert_output "ledger sync: pushed 1 runs"
  add_run "$A" same r2
  sync "$A" same push
  assert_output "ledger sync: pushed 1 runs"
  run remote_file same
  assert_equal "$(printf '%s\n' "$output" | grep -c '"type": "run"')" 3
}

# hold_lock <dir> <seconds>: hold shared.lock from another process.
hold_lock() {
  python3 -c 'import fcntl, pathlib, sys, time
f = open(sys.argv[1], "a")
fcntl.flock(f, fcntl.LOCK_EX)
pathlib.Path(sys.argv[2]).touch()
time.sleep(float(sys.argv[3]))' "$1/shared.lock" "$TEST_TMPDIR/held" "$2" >/dev/null 2>&1 3>&- &
  HOLDER=$!
  local i=0
  while [ ! -e "$TEST_TMPDIR/held" ] && [ "$i" -lt 100 ]; do
    sleep 0.1
    i=$((i + 1))
  done
}

@test "a flush that cannot get the lock in time says another flush is running" {
  add_run "$A" ha r1
  hold_lock "$A" 10
  CO_REVIEW_SYNC_LOCK_TIMEOUT=0.3 sync "$A" ha push
  kill "$HOLDER" 2>/dev/null || true
  assert_success
  assert_output "ledger sync: ❌ another flush is running"
  assert_file_not_exists "$A/shared"
}

@test "a second flush waits on the lock, and the run lands once" {
  add_run "$A" ha r1
  hold_lock "$A" 1
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  sync "$A" ha push
  assert_output "ledger sync: up to date"
  run remote_file ha
  assert_equal "$(printf '%s\n' "$output" | grep -c '"type": "run"')" 1
}

@test "an unreachable remote is a fixed reason, exit 0, and leaves no clone" {
  add_run "$A" ha r1
  export CO_REVIEW_LEDGER_REMOTE="file://$TEST_TMPDIR/missing.git"
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: ❌ unreachable"
  assert_file_not_exists "$A/shared"
  assert_file_not_exists "$A/shared.tmp"
}

@test "a remote with branches but no main is a clone failure, not a new branch" {
  w="$TEST_TMPDIR/w"
  git init -q -b other "$w"
  git -C "$w" commit -q --allow-empty -m x
  git -C "$w" push -q "$CO_REVIEW_LEDGER_REMOTE" other:other
  add_run "$A" ha r1
  sync "$A" ha push
  assert_success
  assert_output "ledger sync: ❌ clone failed"
  run git --git-dir="$REMOTE" rev-parse --verify -q main
  assert_failure
}

@test "a remote with main but no file for this host gives an empty watermark" {
  add_run "$B" hb x1
  sync "$B" hb push
  add_run "$A" ha r1
  sync "$A" ha push
  assert_output "ledger sync: pushed 1 runs"
  assert_equal "$(remote_file ha)" "$(reference "$A" ha)"
}

@test "--pull prints a second receipt naming the host files" {
  add_run "$A" ha r1
  add_run "$B" hb x1
  sync "$B" hb push
  sync "$A" ha pull
  assert_success
  assert_line --index 0 "ledger sync: pushed 1 runs"
  assert_line --index 1 "ledger sync: pulled 2 host files"
  assert_equal "${#lines[@]}" 2
}

@test "a pulled run row from another host keeps its readiness stamps" {
  add_run "$B" hb x1
  sync "$B" hb push
  sync "$A" ha pull
  run python3 -c '
import json, sys
run = json.loads(sys.stdin.readline())
print(run["prereqs_ready_at"])
print([(r["name"], r["ready_at"], r["ready_disposition"]) for r in run["reviewers"]])
' <"$A/shared/ledgers/hb.jsonl"
  assert_line --index 0 "90"
  assert_line --index 1 "[('claude', 100.5, 'ran'), ('devin', None, 'timed-out')]"
}

@test "--pull resets a dirty clone and rebuilds one whose remote was rewritten" {
  add_run "$A" ha r1
  sync "$A" ha push
  echo '{"junk": true}' >>"$A/shared/ledgers/ha.jsonl"
  sync "$A" ha pull
  assert_line --index 1 "ledger sync: pulled 1 host files"
  assert_equal "$(cat "$A/shared/ledgers/ha.jsonl")" "$(remote_file ha)"
  touch "$A/shared/.git/marker"
  rewrite_remote
  sync "$A" ha pull
  assert_output "$(printf 'ledger sync: up to date\nledger sync: pulled 1 host files')"
  assert_file_not_exists "$A/shared/.git/marker"
  assert_equal "$(git -C "$A/shared" log -1 --format=%s)" rewritten
}

@test "stats sum two hosts' files and the local ledger, counting each run once" {
  export HOME="$TEST_TMPDIR/home"
  H="$HOME/.claude/co-review"
  mkdir -p "$H"
  add_run "$H" ha r1
  add_run "$H" ha r2
  add_run "$B" hb x1
  sync "$B" hb push
  sync "$H" ha pull
  assert_line --index 0 "ledger sync: pushed 2 runs"
  assert_line --index 1 "ledger sync: pulled 2 host files"
  run python3 "$REPO_ROOT/scripts/co-review-stats.py"
  assert_success
  assert_output --partial "3 reconciled runs"
  assert_line --regexp '^devin +3 +3 +100\.0 '
}

@test "--pull after a failed push still leaves the stats on the local ledger" {
  export HOME="$TEST_TMPDIR/home"
  H="$HOME/.claude/co-review"
  mkdir -p "$H"
  add_run "$H" ha r1
  export CO_REVIEW_LEDGER_REMOTE="file://$TEST_TMPDIR/missing.git"
  sync "$H" ha pull
  assert_success
  assert_output "$(printf 'ledger sync: ❌ unreachable\nledger sync: ❌ unreachable')"
  assert_file_not_exists "$H/shared"
  run python3 "$REPO_ROOT/scripts/co-review-stats.py"
  assert_success
  assert_output --partial "1 reconciled runs"
}

@test "--check reports off as a pass, and an unreachable remote as a warning" {
  unset CO_REVIEW_LEDGER_REMOTE
  sync "$A" ha check
  assert_success
  assert_output "PASS  co-review ledger sync — off (CO_REVIEW_LEDGER_REMOTE unset)"
  export CO_REVIEW_LEDGER_REMOTE="file://$TEST_TMPDIR/missing.git"
  sync "$A" ha check
  assert_failure 1
  assert_output --regexp '^WARN  co-review ledger sync — remote unreachable'
  refute_output --partial "missing.git"
}

@test "--check reports a remote that refuses the SSH key as refused, not unreachable" {
  local ssh="$TEST_TMPDIR/fake-ssh"
  printf '#!/bin/sh\necho "git@example.invalid: Permission denied (publickey)." >&2\nexit 255\n' >"$ssh"
  chmod +x "$ssh"
  export GIT_SSH_COMMAND="$ssh"
  export CO_REVIEW_LEDGER_REMOTE="git@example.invalid:org/ledgers.git"
  sync "$A" ha check
  assert_failure 1
  assert_output --regexp '^WARN  co-review ledger sync — remote refused access or the repository does not exist; check the URL and credentials'
  refute_output --partial "example.invalid"
}

@test "--check reports a repository the host cannot find as refused or missing" {
  local ssh="$TEST_TMPDIR/fake-ssh"
  printf '#!/bin/sh\necho "ERROR: Repository not found." >&2\nexit 128\n' >"$ssh"
  chmod +x "$ssh"
  export GIT_SSH_COMMAND="$ssh"
  export CO_REVIEW_LEDGER_REMOTE="git@example.invalid:org/ledgers.git"
  sync "$A" ha check
  assert_failure 1
  assert_output --regexp '^WARN  co-review ledger sync — remote refused access or the repository does not exist'
  refute_output --partial "example.invalid"
}

@test "--check reports an untrusted host key as unreachable, not refused" {
  local ssh="$TEST_TMPDIR/fake-ssh"
  printf '#!/bin/sh\necho "Host key verification failed." >&2\nexit 255\n' >"$ssh"
  chmod +x "$ssh"
  export GIT_SSH_COMMAND="$ssh"
  export CO_REVIEW_LEDGER_REMOTE="git@example.invalid:org/ledgers.git"
  sync "$A" ha check
  assert_failure 1
  assert_output --regexp '^WARN  co-review ledger sync — remote unreachable'
  refute_output --partial "example.invalid"
}

@test "--check passes on a good clone and warns on a broken one" {
  sync "$A" ha check
  assert_success
  assert_output "PASS  co-review ledger sync — no clone yet (the next flush makes one), remote reachable"
  add_run "$A" ha r1
  sync "$A" ha push
  sync "$A" ha check
  assert_output "PASS  co-review ledger sync — clone ok, remote reachable"
  mkdir "$A/shared/.git/rebase-merge"
  sync "$A" ha check
  assert_failure 1
  assert_output --partial "is not a usable clone; the next flush reclones it"
}

# timed <cmd...>: run <cmd> with stdout and stderr on pipes, wait until both
# close, then print the seconds that took and the exit code, then its stdout. A
# detached flush that kept either pipe open would hold this until it finished.
timed() {
  python3 -c '
import subprocess, sys, time
t = time.monotonic()
p = subprocess.run(sys.argv[1:], capture_output=True)
print(f"{time.monotonic() - t:.2f} rc={p.returncode}")
sys.stdout.write(p.stdout.decode())
' "$@"
}

# wait_for <file> <text>: up to 15 s for <file> to contain <text>.
wait_for() {
  local i
  for i in $(seq 1 150); do
    grep -qF "$2" "$1" 2>/dev/null && return 0
    sleep 0.1
  done
  return 1
}

@test "--detach returns within the 1.5 s hook budget against a hanging remote, printing nothing" {
  printf '#!/bin/sh\nsleep 30\n' >"$TEST_TMPDIR/fake-ssh"
  chmod +x "$TEST_TMPDIR/fake-ssh"
  add_run "$A" ha r1
  run timed env CO_REVIEW_HOST=ha GIT_SSH_COMMAND="$TEST_TMPDIR/fake-ssh" \
    CO_REVIEW_LEDGER_REMOTE="ssh://hang.invalid/ledgers.git" \
    python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$A" --push --detach
  pkill -f "$TEST_TMPDIR" || true
  assert_success
  assert_equal "${#lines[@]}" 1
  assert_regex "${lines[0]}" ' rc=0$'
  run python3 -c 'import sys; sys.exit(float(sys.argv[1]) >= 1.5)' "${lines[0]%% *}"
  assert_success
}

@test "--detach finishes the push in the background and leaves its receipt in last-push.log" {
  add_run "$A" ha r1
  run env CO_REVIEW_HOST=ha python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$A" --push --detach
  assert_success
  assert_output ""
  wait_for "$A/last-push.log" "ledger sync: pushed 1 runs"
  assert_equal "$(commits)" 1
  run cat "$A/last-push.log"
  assert_regex "${lines[0]}" '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z$'
  assert_equal "${lines[1]}" "ledger sync: pushed 1 runs"
}

@test "--detach outlives a host that kills the session's systemd scope" {
  systemd-run --user --scope --quiet --collect true 2>/dev/null || skip "needs a systemd user manager"
  # A remote slow enough that the flush is still running when the scope stops.
  printf '#!/bin/sh\nsleep 1\nfor c; do :; done\neval "$c"\n' >"$TEST_TMPDIR/slow-ssh"
  chmod +x "$TEST_TMPDIR/slow-ssh"
  add_run "$A" ha r1
  unit="ledger-sync-test-$$-$RANDOM.scope"
  run env CO_REVIEW_HOST=ha GIT_SSH_COMMAND="$TEST_TMPDIR/slow-ssh" GIT_SSH_VARIANT=simple \
    CO_REVIEW_LEDGER_REMOTE="ssh://slow.invalid$REMOTE" \
    systemd-run --user --scope --quiet --collect --unit="$unit" \
    sh -c 'python3 "$1" --dir "$2" --push --detach; systemctl --user kill -s KILL "$3"; sleep 30' \
    sh "$REPO_ROOT/$SCRIPT_REL" "$A" "$unit"
  assert_failure 137
  wait_for "$A/last-push.log" "ledger sync: pushed 1 runs"
}

@test "--detach with sync off prints nothing, starts nothing, and writes no log" {
  unset CO_REVIEW_LEDGER_REMOTE
  add_run "$A" ha r1
  run python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$A" --push --detach
  assert_success
  assert_output ""
  assert_file_not_exists "$A/last-push.log"
}

@test "--detach without --push is a usage error" {
  run python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$A" --pull --detach
  assert_failure 2
  assert_output --partial "--detach needs --push"
}

@test "the plugin's SessionEnd hook runs the detached push" {
  run python3 -c '
import json, sys
hooks = json.load(open(sys.argv[1]))["hooks"]["SessionEnd"]
print("\n".join(h["command"] for group in hooks for h in group["hooks"]))
' "$REPO_ROOT/hooks/hooks.json"
  assert_success
  assert_output 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/co-review-ledger-sync.py" --push --detach'
}

# --- the trial's grading data: trial/<host>.jsonl ------------------------------

# tsync <dir> <host> <push|pull>: sync with the trial home at <dir>.trial.
tsync() {
  run env CO_REVIEW_HOST="$2" python3 "$REPO_ROOT/$SCRIPT_REL" --dir "$1" --trial-dir "$1.trial" "--$3"
}

trial_file() { git --git-dir="$REMOTE" show "main:trial/$1.jsonl"; }

# trial_row <dir> <grading_id> <status> [extra json fields]: one R row with
# every field grade.py writes, finding text and a repo path included.
trial_row() {
  printf '{"schema": 1, "trial_version": "rct-1", "host": "ha", "run_id": "r1", "grading_id": "%s", "seed": 42, "packet": "swap", "target": "codex", "dispatch_index": 1, "status": "%s", "pair_keys": {"codex": {"trial_version": "rct-1", "host": "ha", "run_id": "r1", "reviewer": "codex", "extra": "unlisted"}}, "source_contexts": {"Reviewer A": "repo", "Reviewer B": null}, "sources": ["Reviewer A"], "file": "secret/path.py", "line": 3, "verdict": "high", "issue": "private prose", "recommended_fix": "private fix", "rationale": "private why", "omitted_path": false, "base_matches_live": true, "diff_no_output": [], "graded_at": "2026-12-01T00:00:00Z"%s}\n' \
    "$2" "$3" "${4:-}" >>"$1/trial-repo-access.jsonl"
}

# trial_manifest <dir> <grading_id> [extra json fields]: a grading manifest with
# every field but the grading's models.
trial_manifest() {
  mkdir -p "$1.trial/gradings/$2"
  printf '{"schema": 1, "trial_version": "rct-1", "host": "ha", "run_id": "r1", "grading_id": "%s", "seed": 42, "capture": "cap-secret", "created_at": "2026-12-01T00:00:00Z", "base_matches_live": true, "diff_no_output": [], "enrolled": [{"reviewer": "codex", "label": "Reviewer A", "pair_key": {"trial_version": "rct-1", "host": "ha", "run_id": "r1", "reviewer": "codex"}, "extra": "unlisted"}], "runs": [{"dispatch_index": 0, "packet": "base", "target": null, "sha256": "digest-secret", "labels": ["Reviewer A", "Reviewer B"], "labels_with_findings": ["Reviewer A"], "contexts": {"Reviewer A": "diff", "Reviewer B": null}}]%s}\n' \
    "$2" "${3:-}" >"$1.trial/gradings/$2/manifest.json"
}

@test "trial rows and manifests reach trial/<host>.jsonl through their allowlists" {
  trial_manifest "$A" g1
  trial_row "$A" g1 graded ', "unlisted": "x"'
  trial_row "$A" g1 missing ', "reason": "export: capture entry scripts/private.py has no sha256"'
  trial_row "$A" g1 graded ', "appendix": true, "skipped": null, "raised_by": ["codex"]'
  tsync "$A" ha push
  assert_success
  assert_output "ledger sync: pushed 0 runs, 3 trial records"
  assert_equal "$(git --git-dir="$REMOTE" log -1 --format=%s main)" "ledger: ha +0 runs +3 trial records"
  run python3 -c '
import json, sys
recs = [json.loads(l) for l in sys.stdin]
print([r["type"] for r in recs])
print(sorted(recs[0]))
print(sorted(recs[0]["enrolled"][0]), sorted(recs[0]["enrolled"][0]["pair_key"]))
print(sorted(recs[0]["runs"][0]))
print(sorted(recs[1]))
print(sorted(recs[1]["pair_keys"]["codex"]))
print(recs[2]["status"], "reason" in recs[2])
' < <(trial_file ha)
  assert_success
  assert_line --index 0 "['manifest', 'grade', 'grade']"
  assert_line --index 1 "['enrolled', 'grading_id', 'host', 'run_id', 'runs', 'schema', 'trial_version', 'type']"
  assert_line --index 2 "['label', 'pair_key', 'reviewer'] ['host', 'reviewer', 'run_id', 'trial_version']"
  assert_line --index 3 "['contexts', 'dispatch_index', 'labels', 'labels_with_findings', 'packet', 'target']"
  assert_line --index 4 "['base_matches_live', 'diff_no_output', 'dispatch_index', 'graded_at', 'grading_id', 'host', 'omitted_path', 'packet', 'pair_keys', 'run_id', 'schema', 'source_contexts', 'sources', 'status', 'target', 'trial_version', 'type', 'verdict']"
  assert_line --index 5 "['host', 'reviewer', 'run_id', 'trial_version']"
  assert_line --index 6 "missing False"
  run trial_file ha
  for text in private secret unlisted '"seed"' '"capture"' sha256 created_at appendix raised_by '"reason"'; do
    refute_output --partial "$text"
  done
  # The findings ledger is untouched by trial data.
  run git --git-dir="$REMOTE" show main:ledgers/ha.jsonl
  assert_failure
}

@test "a manifest's grading models reach trial/<host>.jsonl" {
  trial_manifest "$A" g1 ', "grader_model": "g", "matcher_model": "m", "reconciler_model": "r"'
  tsync "$A" ha push
  assert_success
  run python3 -c '
import json, sys
r = json.loads(sys.stdin.readline())
print([r[k] for k in ("grader_model", "matcher_model", "reconciler_model")])
' < <(trial_file ha)
  assert_output "['g', 'm', 'r']"
}

@test "a value of the wrong shape under an allowlisted key is dropped, not copied" {
  trial_row "$A" g1 graded
  printf '{"grading_id": "g1", "status": {"text": "private"}, "verdict": ["private"], "sources": [{"private": 1}, "Reviewer A"], "source_contexts": {"Reviewer A": "private arm"}, "pair_keys": {"codex": "private"}}\n' \
    >>"$A/trial-repo-access.jsonl"
  tsync "$A" ha push
  assert_output "ledger sync: pushed 0 runs, 2 trial records"
  run trial_file ha
  refute_output --partial private
  assert_equal "$(trial_file ha | tail -1)" '{"grading_id": "g1", "pair_keys": {"codex": null}, "source_contexts": {}, "sources": ["Reviewer A"], "status": null, "type": "grade", "verdict": null}'
}

@test "a grading attempt's usage fields reach trial/<host>.jsonl, unknown kept as null" {
  trial_row "$A" g1 graded ', "usage_attempt": "a1", "grader_input_tokens": 345, "grader_output_tokens": 21, "matcher_input_tokens": null, "matcher_output_tokens": {"private": 1}'
  tsync "$A" ha push
  assert_success
  run python3 -c '
import json, sys
r = json.loads(sys.stdin.readline())
print([r[k] for k in ("usage_attempt", "grader_input_tokens", "grader_output_tokens", "matcher_input_tokens", "matcher_output_tokens")])
' < <(trial_file ha)
  assert_output "['a1', 345, 21, None, None]"
}

@test "a recovered row lands after its original, and a second push adds nothing" {
  trial_manifest "$A" g1
  trial_row "$A" g1 missing ', "reason": "grading deadline"'
  add_run "$A" ha r1
  tsync "$A" ha push
  assert_output "ledger sync: pushed 1 runs, 2 trial records"
  # The recovery repeats every key field of the row it recovers.
  trial_row "$A" g1 graded ', "recovered": true'
  tsync "$A" ha push
  assert_output "ledger sync: pushed 0 runs, 1 trial records"
  run python3 -c '
import json, sys
print([(r["type"], r.get("status"), r.get("recovered")) for r in map(json.loads, sys.stdin)])
' < <(trial_file ha)
  assert_output "[('manifest', None, None), ('grade', 'missing', None), ('grade', 'graded', True)]"
  before="$(trial_file ha)"
  tsync "$A" ha push
  assert_output "ledger sync: up to date"
  assert_equal "$(commits)" 2
  assert_equal "$(trial_file ha)" "$before"
}

@test "a torn last trial row waits for the next flush, and the rows before it go" {
  trial_row "$A" g1 graded
  printf '{"grading_id": "g1", "status": "gra' >>"$A/trial-repo-access.jsonl"
  tsync "$A" ha push
  assert_output "ledger sync: pushed 0 runs, 1 trial records"
}

@test "two machines sharing a hostname keep each other's trial rows" {
  trial_row "$A" ga graded
  trial_row "$B" gb graded
  tsync "$A" same push
  tsync "$B" same push
  assert_output "ledger sync: pushed 0 runs, 1 trial records"
  assert_equal "$(trial_file same | wc -l | tr -d ' ')" 2
}

@test "a rejected push with trial rows pending re-selects them against the fetched file" {
  trial_row "$A" ga graded
  tsync "$A" same push
  trial_row "$B" gb graded
  tsync "$B" same push
  # A's clone is now behind: its push is rejected, fetched, and retried.
  trial_row "$A" ga2 graded
  tsync "$A" same push
  assert_success
  assert_output "ledger sync: pushed 0 runs, 1 trial records"
  run python3 -c '
import json, sys
print(sorted(r["grading_id"] for r in map(json.loads, sys.stdin)))
' < <(trial_file same)
  assert_output "['ga', 'ga2', 'gb']"
  tsync "$A" same push
  assert_output "ledger sync: up to date"
}

@test "the trial home defaults to co-review-trial beside --dir" {
  H="$TEST_TMPDIR/home/.claude"
  mkdir -p "$H/co-review" "$H/co-review-trial/gradings/g1"
  trial_manifest "$TEST_TMPDIR/scratch" g1
  mv "$TEST_TMPDIR/scratch.trial/gradings/g1/manifest.json" "$H/co-review-trial/gradings/g1/"
  sync "$H/co-review" ha push
  assert_output "ledger sync: pushed 0 runs, 1 trial records"
}

@test "--pull leaves every host's trial file in the clone and names them" {
  trial_row "$B" gb graded
  tsync "$B" hb push
  trial_row "$A" ga graded
  add_run "$A" ha r1
  tsync "$A" ha pull
  assert_success
  assert_line --index 0 "ledger sync: pushed 1 runs, 1 trial records"
  assert_line --index 1 "ledger sync: pulled 1 host files, 2 trial files"
  assert_file_exists "$A/shared/trial/ha.jsonl"
  assert_file_exists "$A/shared/trial/hb.jsonl"
}
