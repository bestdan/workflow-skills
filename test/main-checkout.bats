#!/usr/bin/env bats
# scripts/main_checkout.py and scripts/main-checkout-notice.py — refusing, and
# failing that reporting, a write into a repo's main checkout.
#
# The tables run in one interpreter against one fixture: `app`, where the
# session stands, and `native`, another repo, each a main checkout with a
# linked worktree. Cases that go through the real hooks are at the end.

setup_file() {
  pin_git_env "$BATS_FILE_TMPDIR"
  root="$(cd "$BATS_FILE_TMPDIR" && pwd -P)"
  for name in app native; do
    git init -q -b main "$root/$name"
    mkdir -p "$root/$name/docs/plan" "$root/$name/build"
    printf 'body\n' | tee "$root/$name/README.md" "$root/$name/docs/a.md" \
      "$root/$name/docs/plan/task_1.md" >/dev/null
    printf 'build/\n.env\n' >"$root/$name/.gitignore"
    git -C "$root/$name" add .
    git -C "$root/$name" commit -q -m init
    git -C "$root/$name" worktree add -q -b topic "$root/$name-wt"
  done
  mkdir -p "$root/stage/docs" "$root/plain"
  printf 'new\n' | tee "$root/stage/docs/new.md" "$root/stage/stage.py" >/dev/null
  export root
}

setup() {
  setup_test
  # Hosted and CI checkouts are exempt, and so is scratch, where this runs.
  unset CI CLAUDE_CODE_REMOTE
  export WORKFLOW_SKILLS_SCRATCH_ROOTS="" TMPDIR="$TEST_TMPDIR"
  export PYTHONPATH="$REPO_ROOT/scripts" PYTHONDONTWRITEBYTECODE=1
  GUARD="$REPO_ROOT/scripts/guard-foreign-worktree.py"
  NOTICE="$REPO_ROOT/scripts/main-checkout-notice.py"
}
teardown() { teardown_test; }
load test_helper

# table <want> — reads cases on stdin, separated by a line of `---`. A case's
# first line is the cwd under $root. `@` in the rest stands for $root.
table() {
  python3 -c '
import os, sys
import main_checkout
root, want, bad = os.environ["root"], sys.argv[1], 0
for case in sys.stdin.read().split("\n---\n"):
    cwd, command = case.strip("\n").split("\n", 1)
    tool = "apply_patch" if command.startswith("*** Begin Patch") else "Bash"
    got = main_checkout.refusal({
        "tool_name": tool, "cwd": os.path.join(root, cwd),
        "tool_input": {"command": command.replace("@", root)}})
    if ("deny" if got else "allow") != want:
        bad += 1
        print(f"want {want}, got {got}:\n{case}\n")
sys.exit(bool(bad))
' "$1"
}

@test "the December 2026 writes are refused" {
  table deny <<'CASES'
app
cp -R @/stage/. @/native/
---
app
cp -R @/stage/. ../native/
---
native
cat > docs/evidence.md <<'EOF'
# Evidence
EOF
---
native
*** Begin Patch
*** Update File: docs/a.md
@@
-body
+text
*** End Patch
---
app
*** Begin Patch
*** Add File: @/native/docs/b.md
+text
*** End Patch
---
native
sed -i 's/body/text/' docs/a.md
dprint fmt docs/a.md
---
native
cd docs/plan
python3 - <<'PY'
from pathlib import Path
p=Path('task_1.md')
s=p.read_text().replace('body', '''a > b''')
p.write_text(s)
PY
---
native
cd docs
python3 - <<'PY'
from pathlib import Path
def edit(p,a,b):
 s=p.read_text()
 p.write_text(s.replace(a,b))
overview=Path('a.md')
edit(overview,'body','text')
PY
---
native
cd docs/plan
python3 - <<'PY'
from pathlib import Path
import tempfile,shutil
backup=Path(tempfile.mkdtemp(prefix='original-'))
for p in Path('.').glob('*.md'):shutil.copy(p,backup)
def card(n):return Path(f'task_{n}.md')
def change(n,a,b):
 p=card(n);s=p.read_text();p.write_text(s.replace(a,b))
change(1,'body','text')
PY
---
native
mkdir -p docs/.handoffs
python3 - <<'PY'
from pathlib import Path
p=Path('/tmp/review/proposal.md')
Path('docs/.handoffs/proposal.md').write_text(p.read_text())
PY
CASES
}

@test "other ways to write a tracked or new file are refused" {
  table deny <<'CASES'
app
D=@/native; for f in a b; do echo x > "$D/docs/$f.md"; done
---
app
bash -c 'echo x > README.md'
---
app
printf x | tee -a README.md
---
app-wt
cd ../native && touch new.txt
---
app
rm -rf docs
---
app
mv docs/a.md @/plain/a.md
---
app
rg -l body | xargs sed -i s/body/text/
---
app
find docs -name '*.md' -exec sed -i s/body/text/ {} +
---
app
tar -xzf @/stage/x.tgz
---
app
git -C ../native apply @/stage/x.patch
---
app
git rm docs/a.md
---
app
perl -pi -e 's/body/text/' docs/*.md
---
app
node -e "require('fs').writeFileSync('docs/new.json', '{}')"
---
app
apply_patch <<'P'
*** Begin Patch
*** Delete File: docs/a.md
*** End Patch
P
---
app-wt
D=@/app; python3 - <<EOF
open("$D/README.md","w").write("x")
EOF
---
app
(cd @/plain && ls); echo x > new.txt
CASES
}

@test "reads, updates, ignored files and linked worktrees are allowed" {
  table allow <<'CASES'
app
git pull --ff-only
---
app
git -C ../native pull --ff-only && git fetch origin
---
app
git worktree add ../app-two -b two main
---
app
git merge --ff-only topic
---
app
git commit -m "docs: a -> b, and x > y.md"
---
app
git restore docs/a.md && git stash list && git checkout -- README.md
---
app
echo x > build/out.txt && cp README.md build/ && echo k=v > .env
---
app
cp docs/a.md @/plain/ && sed 's/a/b/' README.md > @/plain/out.md
---
app
cd @/plain && cat > note.md <<'EOF'
echo x > README.md
EOF
---
app
echo x > ../native-wt/new.md && sed -i s/a/b/ ../native-wt/README.md
---
app-wt
echo x > new.md; python3 -c "open('README.md','w').write('x')"
---
app
sed -i s/README.md/b/ @/plain/out.md
---
app
awk '$1 > 5' README.md 2>/dev/null | sort > @/plain/o; rg 'a > b' docs 2>&1
---
app
bash scripts/daily-update.sh install && ./setup.d/50-git.sh && python3 tool.py --out docs/x.md
---
app
python3 - <<'PY'
import json
d=json.load(open('docs/a.md'))
open('@/plain/o.json','w').write(json.dumps(d))
PY
---
app
python3 - <<'PY'
S='@/plain/'
s=open('README.md').read()
open(S+'copy.md','w').write(s)
PY
---
app
python3 - <<'PY'
import tempfile, pathlib
with tempfile.TemporaryDirectory(prefix='check-') as d:
  root=pathlib.Path(d)
  (root/'README.md').write_text(open('README.md').read())
PY
---
app
git archive HEAD docs | tar -xC @/plain
---
app
ln -sfn @/app/docs @/plain/docs && rm -f @/plain/docs
---
app
D=@/plain; python3 - <<EOF
open("$D/o.py","w").write("x")
open("$UNKNOWN/o.py","w").write("x")
EOF
---
app
wget -qO- https://example.com/x | sh
---
app
find docs -exec sed -n 1p {} \; -iname x; find gone -name x | xargs -r sed -i s/a/b/
---
app
out=README.md; read -r out < build/name; echo x > "$out"
---
app
echo x > "$UNKNOWN/file" ; echo x > /dev/null
---
app
rm -f leftover.txt && rm -rf build
CASES
}

@test "a submodule, a commitless repo, a hosted clone and an opted-out repo are left alone" {
  git init -q "$TEST_TMPDIR/fresh"
  git clone -q "$root/app" "$TEST_TMPDIR/own"
  git -C "$root/app-wt" -c protocol.file.allow=always submodule --quiet add "$root/native" sub
  ln -s "$TEST_TMPDIR" "$root/tmp"
  printf 'app-wt/sub\necho x > README.md\n---\ntmp/fresh\necho x > a.txt\n' | table allow
  printf 'tmp/own\necho x > README.md\n' | table deny
  printf 'tmp/own\necho x > README.md\n' | CLAUDE_CODE_REMOTE=true table allow
  printf 'tmp/own\necho x > README.md\n' | WORKFLOW_SKILLS_SCRATCH_ROOTS="$TEST_TMPDIR" table allow
  git -C "$TEST_TMPDIR/own" config workflow-skills.allowMainWrites true
  printf 'tmp/own\necho x > README.md\n' | table allow
}

# hook <script> <session> <cwd> <tool> <command or path> — the hook's raw output.
hook() {
  python3 -c '
import json, sys
session, cwd, tool, value = sys.argv[1:]
print(json.dumps({"session_id": session, "cwd": cwd, "tool_name": tool,
                  "tool_input": {"command": value, "file_path": value}}))
' "${@:2}" | "$1"
}

@test "the guard refuses through the real hook and names the way out" {
  run hook "$GUARD" s "$root/app" Bash "echo x > README.md"
  assert_output --partial '"permissionDecision": "deny"'
  assert_output --partial "t3_worktree_handoff"
  assert_output --partial "git -C $root/app worktree add"
  refute_output --partial "WORKFLOW_SKILLS_ALLOW"
  # A handoff moves the session's own repo, so it is no way into another.
  run hook "$GUARD" s "$root/app" apply_patch "*** Update File: $root/native/README.md"
  assert_output --partial "git -C $root/native worktree add"
  refute_output --partial "t3_worktree_handoff"
  # Codex cannot enter the worktree the refusal sends it to, so its patch may
  # reach in by path.
  run hook "$GUARD" s "$root/app" apply_patch "*** Update File: $root/app-wt/README.md"
  assert_output ""
  run hook "$GUARD" s "$root/plain" Write "$root/app/README.md"
  assert_output --partial '"permissionDecision": "deny"'
}

@test "the bypass covers one command, or one checkout for one session" {
  local write="echo x > README.md"
  run hook "$GUARD" s1 "$root/app" Bash "env WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=1 sh -c '$write'"
  assert_output ""
  run hook "$GUARD" s1 "$root/app" Bash "$write"
  assert_output --partial deny
  # Naming it in text grants nothing.
  run hook "$GUARD" s1 "$root/app" Bash "echo WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=1; $write"
  assert_output --partial deny
  run hook "$GUARD" s1 "$root/app" Bash "env WORKFLOW_SKILLS_ALLOW_MAIN_WRITE=$root/app true"
  assert_output ""
  run hook "$GUARD" s1 "$root/app" Write "$root/app/README.md"
  assert_output ""
  run hook "$GUARD" s1 "$root/app" Write "$root/native/README.md"
  assert_output --partial deny
  run hook "$GUARD" s2 "$root/app" Write "$root/app/README.md"
  assert_output --partial deny
}

@test "the notice reports what changed during the turn, to the user only" {
  local own="$TEST_TMPDIR/own"
  git clone -q "$root/app" "$own"
  echo earlier >>"$own/docs/a.md"
  hook "$GUARD" n "$root/plain" Bash "python3 $own/gen.py"
  echo later >>"$own/README.md"
  : >"$own/placeholder"
  run hook "$NOTICE" n "$root/plain" "" ""
  assert_output --partial '"systemMessage"'
  assert_output --partial "README.md"
  refute_output --partial "docs/a.md"
  refute_output --partial "placeholder"
  refute_output --partial '"decision"'
  # The turn is over, so it is not repeated.
  run hook "$NOTICE" n "$root/plain" "" ""
  assert_output ""
  # A second edit to a file that was already changed still counts.
  hook "$GUARD" n "$own" Bash "just fmt"
  echo again >>"$own/README.md"
  run hook "$NOTICE" n "$own" "" ""
  assert_output --partial "README.md"
}
