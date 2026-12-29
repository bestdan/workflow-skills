#!/usr/bin/env bats
# scripts/guard-foreign-worktree.py — the PreToolUse guard that refuses a write
# into a worktree the session has not entered, and warns once on the first
# write in a main checkout sitting on its default branch.
#
# This cannot work on command text alone: the verdict depends on which
# worktree of which repo a path lands in, which the guard learns by asking git.
# So every case runs against real throwaway repos, and the payload's `cwd`
# field — the one Claude Code fills with the session's working directory — is
# what points the guard at them.

# The repo and its linked worktree are built once per file, because the guard
# only reads them. A case that changes either one (adding a worktree to the
# repo, say) calls own_fixture first and gets a private pair in its own tmp.
setup_file() {
  pin_git_env "$BATS_FILE_TMPDIR"
  build_fixture "$BATS_FILE_TMPDIR"
  fixture_root="$BATS_FILE_TMPDIR"
  export repo wt fixture_root
}

setup() {
  setup_test
  HOOK="$REPO_ROOT/scripts/guard-foreign-worktree.py"
  tmp="$TEST_TMPDIR"
  # Each case gets its own stamp directory unless it is explicitly testing
  # the once-per-session behaviour, so the warning is never suppressed by a
  # previous case's stamp.
  stamps="$tmp/stamps"
  mkdir -p "$stamps"
}
teardown() { teardown_test; }
load test_helper

new_repo() {
  local dir="$tmp/$1"
  git init -q -b main "$dir"
  git -C "$dir" commit -q --allow-empty -m init
  printf %s "$dir"
}

# build_fixture <dir> — sets repo, a main checkout with file.txt committed, and
# wt, its linked worktree on `feature`, both under <dir>.
build_fixture() {
  repo="$1/repo"
  wt="$1/wt"
  git init -q -b main "$repo"
  git -C "$repo" commit -q --allow-empty -m init
  git -C "$repo" worktree add -q -b feature "$wt"
  echo body >"$repo/file.txt"
  echo body >"$wt/file.txt"
  git -C "$repo" add file.txt
  git -C "$repo" commit -q -m file
}

own_fixture() { build_fixture "$tmp"; }

# verdict <tool> <cwd> <payload-field> <value> [session] -> deny|warn|allow
# The payload is built and the verdict read in bash, so a case costs one
# process, the guard itself. The guard prints with json.dumps' default
# separators; reason() below parses a denial in full, as JSON.
verdict() {
  local tool=$1 cwd=$2 key=$3 value=$4 session=${5:-$RANDOM.$RANDOM} out
  local j_tool j_cwd j_session j_key j_value
  json_string "$tool" || return 1
  j_tool=$REPLY
  json_string "$cwd" || return 1
  j_cwd=$REPLY
  json_string "$session" || return 1
  j_session=$REPLY
  json_string "$key" || return 1
  j_key=$REPLY
  json_string "$value" || return 1
  j_value=$REPLY
  out=$(printf '{"tool_name": %s, "cwd": %s, "session_id": %s, "tool_input": {%s: %s}}\n' \
    "$j_tool" "$j_cwd" "$j_session" "$j_key" "$j_value" \
    | TMPDIR="$stamps/$session" python3 "$HOOK" 2>/dev/null)
  case $out in
    '') printf 'allow' ;;
    *'"permissionDecision": "deny"'*) printf 'deny' ;;
    *'"additionalContext": "'[!\"]*) printf 'warn' ;;
    *) printf 'unexpected' ;;
  esac
}

# expect <want> <tool> <cwd> <payload-field> <value> [session]
expect() {
  local want=$1 got
  shift
  got=$(verdict "$@")
  if [ "$got" != "$want" ]; then
    echo "want $want, got $got: $*" >&2
    return 1
  fi
}

# bash_case <want> <cwd> <command>
bash_case() { expect "$1" Bash "$2" command "$3"; }

@test "a mutating git call into a foreign worktree is denied" {
  bash_case deny "$repo" "git -C $wt commit -m x"
  bash_case deny "$repo" "git -C $wt add ."
  bash_case deny "$repo" "git -C $wt push"
  bash_case deny "$repo" "git -C $wt reset --hard"
  bash_case deny "$repo" "git -C $wt branch -d feature" # a mutating branch flag
  bash_case deny "$repo" "git -C $wt tag v1"            # a positional creates a tag
  bash_case deny "$repo" "git -C ../wt commit -m x"     # a relative -C resolving foreign
}

# A work tree override is where checkout and commit write, whatever -C says.
@test "a work tree override naming a foreign worktree is denied" {
  bash_case deny "$repo" "git --git-dir $repo/.git --work-tree $wt checkout -- file.txt"
  bash_case deny "$repo" "git --work-tree=$wt checkout -- file.txt"
  bash_case deny "$repo" "GIT_WORK_TREE=$wt git checkout -- file.txt"
  bash_case allow "$repo" "git --work-tree $wt status"
}

@test "cd, redirects, writers and in-place editors into a foreign worktree are denied" {
  bash_case deny "$repo" "cd $wt && git commit -m x"
  bash_case deny "$repo" "cd $wt; touch a"
  bash_case deny "$repo" "echo hi > $wt/file.txt"
  bash_case deny "$repo" "echo hi >> $wt/file.txt"
  bash_case deny "$repo" "cp $repo/file.txt $wt/copy.txt"
  bash_case deny "$repo" "rm $wt/file.txt"
  bash_case deny "$repo" "sed -i '' s/a/b/ $wt/file.txt"
}

# The usual ghost edit: auto mode steers the edit into a heredoc, so the path is
# inside opaque code and no Edit/Write hook ever sees it.
@test "an interpreter fed inline code naming a foreign path is denied" {
  bash_case deny "$repo" "$(printf 'python3 - <<%s\nopen("%s/file.txt", "w").write("x")\nPY\n' "'PY'" "$wt")"
  bash_case deny "$repo" "python3 -c \"open('$wt/file.txt','w')\""
  bash_case deny "$repo" "node -e 'require(\"fs\").writeFileSync(\"$wt/file.txt\", \"x\")'"
  bash_case deny "$repo" "ruby -e 'File.write(\"$wt/file.txt\", \"x\")'"
}

# The two reads #987 reported as refused, from a session in a sibling worktree
# reading the main checkout. A script's arguments are data, as they are for
# any other program; and a heredoc that feeds no interpreter (here, one that
# prints a note) does not make the command's paths count as written.
@test "an interpreter that only reads a foreign path gets no decision" {
  local snap="$repo/data/barclay/2026-10.csv"
  bash_case allow "$wt" "python3 scripts/refresh_balances.py --snapshot $snap"
  bash_case allow "$wt" "uv run python scripts/refresh_balances.py --snapshot $snap"
  bash_case allow "$wt" "python3 -I - < $repo/script.py"
  bash_case allow "$wt" "python3 -I - < ../repo/script.py"
  bash_case allow "$wt" "$(printf 'python3 -I - < script.py && cat <<EOF\nread %s\nEOF\n' "$snap")"
}

# co-review's reviewer-diff write passes the main checkout's .co-review.yml
# from a linked worktree. skills/co-review/references/generated-files.md
# splits it into two calls because the joined form, a file written and then fed
# to an interpreter on stdin, is denied.
@test "co-review's reviewer-diff call reads the main checkout's config only when split" {
  local config="$repo/dev_docs/co-review/.co-review.yml"
  bash_case allow "$wt" "python3 /p/coreview-reviewer-diff.py --config $config --root $wt --json --out /tmp/claude/r < /tmp/claude/raw"
  bash_case deny "$wt" "gh pr diff 1 > /tmp/claude/raw && python3 /p/coreview-reviewer-diff.py --config $config --root $wt --json --out /tmp/claude/r < /tmp/claude/raw"
}

# The narrowing must not open the routes code reaches an interpreter by: code
# spelled out in the command — piped from a heredoc, or written to a file and
# then run — is still opaque.
@test "code an interpreter runs from this command is still denied" {
  bash_case deny "$repo" "$(printf 'cat <<PY | python3 -\nopen("%s/file.txt", "w")\nPY\n' "$wt")"
  bash_case deny "$repo" "$(printf 'cat > s.py <<%s\nopen("%s/file.txt", "w")\nPY\npython3 -I - < s.py\n' "'PY'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat > s.py <<%s\nopen("%s/file.txt", "w")\nPY\npython3 s.py\n' "'PY'" "$wt")"
  bash_case deny "$repo" "$(printf 'tee s.py >/dev/null <<%s\nopen("%s/file.txt", "w")\nPY\npython3 s.py\n' "'PY'" "$wt")"
  # A shell script written here and run, by a shell, `source` or its own path.
  bash_case deny "$repo" "$(printf 'cat > s.sh <<%s\necho hi > %s/file.txt\nSH\nbash s.sh\n' "'SH'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat > s.sh <<%s\ntouch %s/x\nSH\nsource s.sh\n' "'SH'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat > s.sh <<%s\ntouch %s/x\nSH\nchmod +x s.sh && ./s.sh\n' "'SH'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat > s.sh <<%s\ntouch %s/x\nSH\nsh < s.sh\n' "'SH'" "$wt")"
  bash_case deny "$repo" "echo \"touch $wt/x\" > /tmp/claude/s.sh && bash -x /tmp/claude/s.sh"
  # A note beside an unrelated shell run stays a read.
  bash_case allow "$repo" "$(printf 'cat > /tmp/claude/n.md <<%s\nrm %s/x broke it\nMD\nbash scripts/check.sh\n' "'MD'" "$wt")"
  bash_case deny "$repo" "$(printf 'python3 - \\\n  <<%s\nopen("%s/file.txt", "w")\nPY\n' "'PY'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat <<%s |\nopen("%s/file.txt", "w")\nPY\npython3 -\n' "'PY'" "$wt")"
  bash_case deny "$repo" "$(printf 'cat <<%s 2>&1 | python3 -\nopen("%s/file.txt", "w")\nPY\n' "'PY'" "$wt")"
  bash_case deny "$repo" "cat <<< 'open(\"$wt/file.txt\", \"w\")' | python3 -"
  bash_case deny "$repo" "$(printf 'cat > "s p.py" <<%s\nopen("%s/file.txt", "w")\nPY\npython3 "s p.py"\n' "'PY'" "$wt")"
}

# A script is a program run, wherever it lives: neither its location nor its
# arguments are write evidence, as for `./script.py`. An option that may take
# a value ahead of it changes nothing, and a script written by this command
# still counts as code spelled out in it.
@test "a script run from a foreign worktree is a read" {
  bash_case allow "$wt" "python3 $repo/script.py"
  bash_case allow "$wt" "uv run $repo/script.py"
  bash_case allow "$wt" "python3 -W ignore $repo/script.py"
  bash_case allow "$wt" "uv run --with pkg $repo/script.py"
  bash_case allow "$wt" "$repo/scripts/run_with_timeout.py 60 -- echo hi"
  bash_case deny "$repo" "$(printf 'cat > s.py <<%s\nopen("%s/file.txt", "w")\nPY\npython3 -W ignore s.py\n' "'PY'" "$wt")"
  bash_case deny "$repo" "echo \"open('$wt/f','w')\" > /tmp/claude/s.py && python3 -W ignore /tmp/claude/s.py"
}

# Stdin reaches an interpreter by more spellings than `-`: a device path as the
# program, a `<` from one, and a heredoc that follows a file redirect (the last
# redirect of fd 0 wins). A `<` the regex finds in a quoted argument or a
# comment is no redirect at all.
@test "a heredoc reaching an interpreter's stdin past a file redirect is denied" {
  local code="open(\"$wt/file.txt\", \"w\")"
  bash_case deny "$repo" "$(printf 'python3 /dev/stdin <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'node /dev/fd/0 <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'python3 /proc/$$/fd/0 <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'python3 //dev/./stdin <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'cat <<%s | python3 - < /dev/stdin\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'python3 - < x.py <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "python3 - < x.py <<< '$code'"
  bash_case deny "$repo" "$(printf 'python3 - "<x" <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'python3 - <<%s # <x\n%s\nPY\n' "'PY'" "$code")"
}

# A named script's own heredoc is not let through as data, unlike its
# arguments: the owner chose to keep main's refusal here (#998, round 3).
@test "a heredoc or here-string on a named script's own command is denied" {
  local code="open(\"$wt/file.txt\", \"w\")"
  bash_case deny "$repo" "$(printf 'python3 x.py <<%s\n%s\nPY\n' "'PY'" "$code")"
  bash_case deny "$repo" "$(printf 'python3 tool.py <<EOF\n%s/x\nEOF\n' "$wt")"
  bash_case deny "$repo" "python3 tool.py <<< '$wt/x'"
}

# The code follows the cluster's last letter, and a long flag may carry it
# attached.
@test "inline code behind a combined or attached flag is denied" {
  bash_case deny "$repo" "node -pe 'require(\"fs\").writeFileSync(\"$wt/file.txt\", \"x\")'"
  bash_case deny "$repo" "python3 -Bc \"open('$wt/file.txt','w')\""
  bash_case deny "$repo" "node --eval='require(\"fs\").writeFileSync(\"$wt/file.txt\", \"x\")'"
}

# Inline-code flags are per interpreter: `perl -c` only syntax-checks.
@test "a flag that is not inline code for that interpreter does not arm the rule" {
  bash_case allow "$repo" "perl -c check.pl && cat $wt/file.txt"
  bash_case allow "$repo" "python3 -E x.py && cat $wt/file.txt"
  bash_case allow "$repo" "node -r mod x.js && cat $wt/file.txt"
}

# The reverse direction matters as much: a session standing in a worktree must
# not reach back into the main checkout either.
@test "a worktree session reaching back into the main checkout is denied" {
  bash_case deny "$wt" "git -C $repo commit -m x"
  bash_case deny "$wt" "echo x > $repo/file.txt"
}

@test "Edit, Write and NotebookEdit into a foreign worktree are denied" {
  expect deny Edit "$repo" file_path "$wt/file.txt"
  expect deny Write "$repo" file_path "$wt/new.txt"
  expect deny NotebookEdit "$repo" notebook_path "$wt/nb.ipynb"
  # $HOME is the recommended spelling, and no shell has expanded it by the
  # time a hook sees it.
  HOME="$fixture_root" expect deny Write "$repo" file_path '$HOME/wt/new.txt'
}

# Per-command path flags are the recommended way to read another tree, so
# denying these would false-deny a taught idiom.
@test "reads into a foreign worktree are allowed" {
  bash_case allow "$repo" "git -C $wt status"
  bash_case allow "$repo" "git -C $wt log --oneline"
  bash_case allow "$repo" "git -C $wt diff"
  bash_case allow "$repo" "git -C $wt worktree list"
  bash_case allow "$repo" "git -C $wt stash list"
  bash_case allow "$repo" "git -C $wt config --get user.name"
  bash_case allow "$repo" "git -C $wt branch --show-current"
  bash_case allow "$repo" "git -C $wt branch --contains HEAD" # a value flag is not a new branch
  bash_case allow "$repo" "git -C $wt tag -l"
  bash_case allow "$repo" "git -C $wt fetch" # fetch writes only the shared object store
  bash_case allow "$repo" "rg pattern $wt"
  bash_case allow "$repo" "cat $wt/file.txt"
  bash_case allow "$repo" "diff $repo/file.txt $wt/file.txt"
}

# The shapes the papercuts ledger reported refused, from a session in a linked
# worktree reading the main checkout: co-review's gitignored config lives only
# there.
@test "a foreign path that is only a source or a program argument is a read" {
  local cfg="$repo/dev_docs/co-review/.co-review.yml"
  bash_case allow "$wt" "cat $cfg"
  bash_case allow "$wt" "cp $cfg /tmp/claude/co-review.yml"
  bash_case allow "$wt" "cp -r $repo/dir/ /tmp/claude/dir"
  bash_case allow "$wt" "rsync -a $repo/dir/ /tmp/claude/dir/"
  bash_case allow "$wt" "install -m 644 $cfg /tmp/claude/co.yml"
  bash_case allow "$wt" "dd if=$cfg of=/tmp/claude/co.yml"
  bash_case allow "$wt" "gh pr diff 1 | python3 scripts/pr-complexity.py --config $cfg"
  bash_case allow "$wt" "jq . $repo/data/x.json && fd . $repo/data"
  bash_case allow "$wt" "python3 scripts/refresh.py --snapshot $repo/s.csv > /tmp/claude/o && cp $repo/s.csv /tmp/claude/s.csv"
}

# A copier's destination, `mv`'s source, and a `-t` target are still writes.
@test "a copier's destination in a foreign worktree is still denied" {
  bash_case deny "$repo" "cp /tmp/claude/x $wt/x"
  bash_case deny "$repo" "cp -t $wt /tmp/claude/x"
  bash_case deny "$repo" "cp --target-directory=$wt /tmp/claude/x"
  bash_case deny "$repo" "install -t $wt /tmp/claude/x"
  bash_case deny "$repo" "cp -- /tmp/claude/x $wt/x"
  bash_case deny "$repo" "cp /tmp/claude/x -- $wt/x"
  bash_case deny "$repo" "rsync -a /tmp/claude/dir/ $wt/dir/"
  bash_case deny "$repo" "rsync --remove-source-files $wt/x /tmp/claude/x"
  bash_case deny "$repo" "install -d $wt/newdir /tmp/claude/d"
  bash_case deny "$repo" "ln -s /tmp/claude/x $wt/link"
  # A link's source is not only read: the link is an alias into the tree.
  bash_case deny "$repo" "ln -s $wt /tmp/claude/x"
  bash_case deny "$repo" "ln $wt/file.txt /tmp/claude/hard"
  bash_case deny "$repo" "dd if=/tmp/claude/x of=$wt/x"
  bash_case deny "$repo" "mv $wt/file.txt /tmp/claude/x"
  # An option after the destination may hide it, so every operand counts.
  bash_case deny "$repo" "rsync -a /tmp/claude/dir/ $wt/dir/ --exclude .git"
  bash_case deny "$repo" "cp /tmp/claude/x $wt/x -S .bak"
  # rsync's `-t` is --times, not a target directory.
  bash_case deny "$repo" "rsync -t /tmp/claude/x $wt/dir/"
  bash_case allow "$repo" "rsync -t $wt/dir/ /tmp/claude/dir/"
}

# A git call that writes an output file writes where git runs, `-C` or cd.
@test "git output files in a foreign worktree are denied" {
  bash_case deny "$repo" "git -C $wt log --output=x -1"
  bash_case deny "$repo" "cd $wt && git log --output=x -1"
  bash_case deny "$repo" "git -C $wt format-patch -1"
  bash_case deny "$repo" "git -C $wt format-patch -o d -1"
  bash_case deny "$repo" "git -C $wt archive -o x.tar HEAD"
  bash_case deny "$repo" "git -C $wt bundle create x HEAD"
  bash_case allow "$repo" "git -C $wt format-patch --stdout -1"
  bash_case allow "$repo" "git -C $wt archive HEAD"
  bash_case allow "$repo" "git -C $wt bundle verify x"
  bash_case allow "$repo" "git -C $wt ls-files -o && git -C $wt grep -o x"
  bash_case allow "$repo" "git -C $wt diff --output-indicator-new=+"
}

# A body is data to the command reading it: a note that mentions a worktree,
# even with a `>` or a writer at the start of a line, writes nothing there.
@test "a foreign path inside a heredoc body is a read" {
  bash_case allow "$repo" "$(printf 'cat > /tmp/claude/note.md <<%s\nWork is in %s\n> quoted %s/file.txt\ncp a %s/b\npython3 x\nMD\n' "'MD'" "$wt" "$wt" "$wt")"
  bash_case allow "$wt" "$(printf 'git commit -F - <<-EOF\n\trm %s/file.txt\n\tEOF\n' "$repo")"
  bash_case allow "$repo" "$(printf 'cat <<A <<B > /tmp/claude/n\n%s/x\nA\n%s/y\nB\n' "$wt" "$wt")"
  bash_case allow "$wt" "$(printf 'git commit -m "$(cat <<%s\nfix: cp a %s/b\nEOF\n)"\n' "'EOF'" "$repo")"
}

# A body fed to a shell is commands, a stray `<<` inside quotes is no operator,
# and one with no terminator is not stripped, so none hides a write.
@test "a heredoc that runs, or is no heredoc, still shows its writes" {
  bash_case deny "$repo" "$(printf 'bash <<EOF\ntouch %s/x\nEOF\n' "$wt")"
  bash_case deny "$repo" "$(printf 'cat <<EOF | sh\nrm %s/file.txt\nEOF\n' "$wt")"
  bash_case deny "$repo" "$(printf 'cat <<EOF |\nrm %s/file.txt\nEOF\nbash\n' "$wt")"
  bash_case deny "$repo" "$(printf 'echo \"a << b\"\nrm %s/file.txt\nb\n' "$wt")"
  bash_case deny "$repo" "$(printf 'cat <<EOF\nnote\nrm %s/file.txt\n' "$wt")"
  bash_case deny "$repo" "$(printf 'cat > /tmp/claude/n <<EOF\nnote\nEOF\necho x > %s/file.txt\n' "$wt")"
}

# `cd <tree> && <read>` is how a sibling checkout is inspected. Only what runs
# there decides: a known read or git's read verbs pass; a write, or any other
# program, is still refused. A script run there is refused too: its working
# directory is the foreign tree, so its relative writes land there.
@test "a read after a cd into a foreign worktree is a read" {
  bash_case allow "$repo" "cd $wt && git log --oneline -3 && git diff"
  bash_case allow "$repo" "cd $wt && git status; rg pattern . | head"
  bash_case allow "$repo" "cd $wt && git diff > /tmp/claude/d.diff"
  bash_case allow "$wt" "cd $repo; git log; cd $wt && touch a"
  bash_case allow "$repo" "cd $wt"
  bash_case allow "$repo" "pushd $wt && cat file.txt"
  bash_case allow "$repo" "cd $wt && sort -u file.txt && uniq file.txt && fd -H x"
  bash_case allow "$repo" "cd $wt && sort -k1 file.txt && uniq -f1 file.txt"
  bash_case allow "$repo" "cd $wt && rg --pretty pattern && rg --pre-glob '*.gz' pattern"
  bash_case allow "$repo" "cd $wt && bat --paging=never file.txt && less -R file.txt"
}

@test "printing lines with sed after a cd into a foreign worktree is a read" {
  bash_case allow "$repo" "cd $wt && sed -n 1,80p file.txt"
  bash_case allow "$repo" "cd $wt; sed -n '10,\$p' file.txt; sed -n '5p' file.txt"
  bash_case allow "$repo" "cd $wt && cat -n file.txt | sed -n '20,+5p'"
  # Any other option or program can write, run a command or edit in place.
  bash_case deny "$repo" "cd $wt && sed -n 1,5p file.txt -i"
  bash_case deny "$repo" "cd $wt && sed -ni 1,5p file.txt"
  bash_case deny "$repo" "cd $wt && sed -n 1,5p -e 'w out' file.txt"
  bash_case deny "$repo" "cd $wt && sed -n -f prog.sed file.txt"
  bash_case deny "$repo" "cd $wt && sed -n '1,5w out' file.txt"
  bash_case deny "$repo" "cd $wt && sed 's/a/b/w out' file.txt"
  bash_case deny "$repo" "cd $wt && sed '1e touch x' file.txt"
  # The split cuts these programs at the `;`.
  bash_case deny "$repo" "cd $wt && sed -n '1p;w out' file.txt"
  bash_case deny "$repo" "cd $wt && sed -n '1p;s/a/cat /w out' file.txt"
  bash_case deny "$repo" "cd $wt && sed -n 1,5p file.txt > out.txt"
}

@test "a loop after a cd into a foreign worktree is graded by what it runs" {
  bash_case allow "$repo" "cd $wt && for f in a b; do echo \$f; cat \$f; done"
  bash_case allow "$repo" "cd $wt && for f in \$(find . -name '*.txt'); do sed -n 1,9p \$f; done | head"
  bash_case allow "$repo" "cd $wt && git ls-files | while read -r f; do if [ -f \$f ]; then wc -l \$f; fi; done"
  bash_case deny "$repo" "cd $wt && for f in *; do rm \$f; done"
  bash_case deny "$repo" "cd $wt && for f in *; do \$cmd \$f; done"
  bash_case deny "$repo" "cd $wt && for f in \$(find . -delete); do echo \$f; done"
  bash_case deny "$repo" "cd $wt && while make; do echo again; done"
  bash_case deny "$repo" "cd $wt && for f in *; do echo \$f; done > out.txt"
  bash_case deny "$repo" "cd $wt && for f in *; do echo \$f; done | sh"
}

# The main checkout's ignored, untracked files are local state every worktree
# shares (co-review's config, a .env), and writing one moves nothing tracked.
@test "a write to an ignored, untracked path in the main checkout is allowed" {
  own_fixture
  printf '.env\nlocal/\n.claude/\ntracked.txt\n' >"$repo/.gitignore"
  echo x >"$repo/tracked.txt"
  git -C "$repo" add .gitignore
  git -C "$repo" add -f tracked.txt
  git -C "$repo" commit -q -m ignore
  bash_case allow "$wt" "echo K=v > $repo/.env"
  bash_case allow "$wt" "cp /tmp/claude/x $repo/local/cfg.yml"
  expect allow Write "$wt" file_path "$repo/local/cfg.yml"
}

@test "a tracked, unignored, .claude or guessed write into the main checkout is still denied" {
  own_fixture
  printf '.env\n.claude/\ntracked.txt\n' >"$repo/.gitignore"
  echo x >"$repo/tracked.txt"
  git -C "$repo" add .gitignore
  git -C "$repo" add -f tracked.txt
  git -C "$repo" commit -q -m ignore
  bash_case deny "$wt" "echo x > $repo/file.txt"
  bash_case deny "$wt" "echo x > $repo/new.txt"
  bash_case deny "$wt" "echo x > $repo/tracked.txt"
  bash_case deny "$wt" "echo x > $repo/.claude/settings.json"
  expect deny Write "$wt" file_path "$repo/.claude/settings.json"
  bash_case deny "$wt" "rm -rf $repo"
  bash_case deny "$wt" "python3 -c 'open(\"$repo/.env\", \"w\")'"
  # A linked worktree's ignored files are its own session's state.
  printf '.env\n' >"$wt/.gitignore"
  bash_case deny "$repo" "echo K=v > $wt/.env"
}

# git acts on the whole checkout, wherever inside it the call runs.
@test "a git write run from an ignored directory of the main checkout is denied" {
  own_fixture
  echo 'local/' >"$repo/.git/info/exclude"
  mkdir "$repo/local"
  bash_case allow "$wt" "cp /tmp/claude/x $repo/local/cfg.yml"
  bash_case deny "$wt" "git -C $repo/local commit -am x"
  bash_case deny "$wt" "git -C $repo/local reset --hard HEAD~1"
  bash_case deny "$wt" "cd $repo/local && git commit -am x"
}

# git cannot restore an ignored file, so writing one is allowed, removing is not.
@test "removing an ignored path from the main checkout is denied" {
  own_fixture
  printf '.env\nlocal/\n' >"$repo/.git/info/exclude"
  mkdir "$repo/local"
  bash_case deny "$wt" "rm $repo/.env"
  bash_case deny "$wt" "rm -rf $repo/local"
  bash_case deny "$wt" "mv $repo/.env /tmp/claude/x"
  bash_case deny "$wt" "mv -t /tmp/claude $repo/.env"
  bash_case deny "$wt" "mv -t/tmp/claude $repo/.env"
  bash_case deny "$wt" "mv -vt /tmp/claude $repo/.env"
  bash_case deny "$wt" "mv --target-directory=/tmp/claude $repo/.env"
  bash_case deny "$wt" "mv --target=/tmp/claude $repo/.env"
  bash_case deny "$wt" "rsync -a --delete /tmp/claude/x/ $repo/local/"
  bash_case deny "$wt" "tar -cf /tmp/claude/x.tar --remove-files $repo/.env"
  bash_case allow "$wt" "tar -cf $repo/local/x.tar /tmp/claude/x"
  bash_case allow "$wt" "mv -f /tmp/claude/x $repo/.env"
  bash_case allow "$wt" "rsync -a --delay-updates /tmp/claude/x/ $repo/local/"
  bash_case allow "$wt" "rsync -a /tmp/claude/x/ $repo/local/"
}

@test "an ignored .claude or .git below the top of the main checkout is denied" {
  own_fixture
  printf '.claude/\nvendor/\n' >"$repo/.git/info/exclude"
  bash_case deny "$wt" "echo x > $repo/sub/.claude/settings.json"
  bash_case deny "$wt" "echo x > $repo/vendor/x/.git/config"
  bash_case deny "$wt" "echo x > $repo/vendor/.CLAUDE/settings.json"
  bash_case allow "$wt" "echo x > $repo/vendor/x/config"
  # A recursive mode or owner change would reach the nested ones.
  mkdir "$repo/vendor"
  bash_case deny "$wt" "chmod -R 700 $repo/vendor"
  bash_case deny "$wt" "chown --recursive me $repo/vendor"
  bash_case allow "$wt" "chmod 700 $repo/vendor"
}

@test "a write to an ignored directory holding a worktree or a tracked file is denied" {
  own_fixture
  printf 'trees/\nlocal/\nlink\n' >"$repo/.git/info/exclude"
  git -C "$repo" worktree add -q -b nested "$repo/trees/nested"
  bash_case deny "$wt" "chmod 700 $repo/trees"
  mkdir "$repo/local"
  echo x >"$repo/local/tracked.txt"
  git -C "$repo" add -f local/tracked.txt
  bash_case deny "$wt" "chmod 700 $repo/local"
  ln -s file.txt "$repo/link"
  bash_case deny "$wt" "echo x > $repo/link"
}

@test "a fast-forward of a clean main checkout on its default branch is allowed" {
  own_fixture
  local ff="merge --ff-only --no-overwrite-ignore"
  echo x >"$repo/untracked.txt"
  bash_case allow "$wt" "git -C $repo $ff origin/main"
  bash_case allow "$wt" "git -C $repo merge -q --no-overwrite-ignore --ff-only origin/main"
  bash_case allow "$wt" "git -C $repo fetch origin && git -C $repo $ff origin/main"
  bash_case allow "$wt" "cd $repo && git $ff origin/main"
}

# Without --no-overwrite-ignore git replaces an ignored file an incoming commit
# adds, and `git pull` rejects the option.
@test "a fast-forward that could replace an ignored file is denied" {
  own_fixture
  bash_case deny "$wt" "git -C $repo pull --ff-only"
  bash_case deny "$wt" "git -C $repo pull --ff-only origin main"
  bash_case deny "$wt" "git -C $repo pull --ff-only --no-overwrite-ignore origin main"
  bash_case deny "$wt" "git -C $repo merge --ff-only origin/main"
  bash_case deny "$wt" "git -C $repo merge --ff-only --no-overwrite-ignore --overwrite-ignore origin/main"
}

# Redirected, git would write another repo's files into the main checkout.
@test "a fast-forward that can point git at another repo is denied" {
  own_fixture
  local ff="merge --ff-only --no-overwrite-ignore origin/main" other=/tmp/claude/other/.git
  bash_case deny "$wt" "git --git-dir=$other --work-tree=$repo $ff"
  bash_case deny "$wt" "git --git-dir $other --work-tree $repo $ff"
  bash_case deny "$wt" "git -C $repo --git-dir=$other $ff"
  bash_case deny "$wt" "git -C $repo -c core.worktree=/tmp/claude/x $ff"
  bash_case deny "$wt" "GIT_DIR=$other git -C $repo $ff"
  bash_case deny "$wt" "env GIT_DIR=$other GIT_WORK_TREE=$repo git $ff"
  bash_case deny "$wt" "export GIT_DIR=$other; git -C $repo $ff"
}

@test "refusing a pull into the main checkout names a command the guard allows" {
  own_fixture
  local text cmd="git -C $repo merge --ff-only --no-overwrite-ignore origin/main"
  text=$(reason "$HOOK" "$wt" "git -C $repo pull --ff-only")
  [[ "$text" == *"\`$cmd\`"* ]]
  bash_case allow "$wt" "$cmd"
  # No origin/HEAD, main or master: no fast-forward passes, so none is offered.
  git -C "$repo" branch -q -m main trunk
  text=$(reason "$HOOK" "$wt" "git -C $repo pull --ff-only")
  [[ "$text" != *"--no-overwrite-ignore"* ]]
}

@test "any other merge into the main checkout, or into a dirty or moved one, is denied" {
  own_fixture
  local ff="merge --ff-only --no-overwrite-ignore"
  bash_case deny "$wt" "git -C $repo merge --no-overwrite-ignore origin/main"
  bash_case deny "$wt" "git -C $repo $ff"
  bash_case deny "$wt" "git -C $repo $ff --autostash origin/main"
  bash_case deny "$wt" "git -C $repo $ff --ff origin/main"
  bash_case deny "$wt" "git -C $repo $ff --no-f origin/main"
  bash_case deny "$wt" "git -C $repo $ff feature"
  bash_case deny "$wt" "git -C $repo $ff origin/feature"
  bash_case deny "$wt" "git -C $repo $ff origin/main origin/feature"
  bash_case deny "$wt" "git -C $repo $ff origin/main && git -C $repo commit -m x"
  bash_case deny "$repo" "git -C $wt $ff origin/feature"
  echo dirty >>"$repo/file.txt"
  bash_case deny "$wt" "git -C $repo $ff origin/main"
  git -C "$repo" checkout -q file.txt
  bash_case allow "$wt" "git -C $repo $ff origin/main"
  git -C "$repo" switch -q -c other
  bash_case deny "$wt" "git -C $repo $ff origin/other"
}

@test "a write or an unknown program after a cd into a foreign worktree is denied" {
  bash_case deny "$repo" "cd $wt && make"
  bash_case deny "$repo" "cd $wt && just check"
  bash_case deny "$repo" "cd $wt && bash -c 'echo hi'"
  bash_case deny "$repo" "cd $wt && echo x > out.txt"
  bash_case deny "$repo" "cd $wt && cp /tmp/claude/x ."
  bash_case deny "$repo" "cd $wt && git switch --detach"
  bash_case deny "$repo" "cd $wt && find . -name '*.pyc' -delete"
  bash_case deny "$repo" "cd $wt && sort -o file.txt file.txt"
  bash_case deny "$repo" "cd $wt && sed -i '' s/a/b/ file.txt"
  # Reads that write or run commands through a flag, an operand or a program.
  bash_case deny "$repo" "cd $wt && sort -uo file.txt file.txt"
  bash_case deny "$repo" "cd $wt && fd -x rm"
  bash_case deny "$repo" "cd $wt && fd . --exec-batch touch"
  bash_case deny "$repo" "cd $wt && rg --pre ./x pattern"
  bash_case deny "$repo" "cd $wt && yq -i .a=1 f.yml"
  bash_case deny "$repo" "cd $wt && tree -o out.txt"
  bash_case deny "$repo" "cd $wt && uniq file.txt out.txt"
  bash_case deny "$repo" "cd $wt && xxd file.txt out.hex"
  bash_case deny "$repo" "cd $wt && sed -n 'w out' file.txt"
  bash_case deny "$repo" "cd $wt && awk -f prog.awk file.txt"
  bash_case deny "$repo" "cd $wt && sed -n p file.txt"
  bash_case deny "$repo" "cd $wt && sort -uoout.txt file.txt"
  bash_case deny "$repo" "cd $wt && sort --outp=out.txt file.txt"
  bash_case deny "$repo" "cd $wt && sort -T . file.txt"
  bash_case deny "$repo" "cd $wt && sort --compress-program=./x file.txt"
  bash_case deny "$repo" "cd $wt && fd . -Hx./evil"
  bash_case deny "$repo" "cd $wt && less -o out.txt file.txt"
  bash_case deny "$repo" "cd $wt && bat --pager ./x file.txt"
  bash_case deny "$repo" "cd $wt && uniq -- -in -out"
  bash_case deny "$repo" "cd $wt && uniq - out.txt"
  bash_case deny "$repo" "cd $wt && xxd - out.hex"
  bash_case deny "$repo" "cd $wt && less -O out.txt file.txt"
  bash_case deny "$repo" "cd $wt && rg --pr ./x pattern"
  bash_case deny "$repo" "cd $wt && yq -s .a f.yml"
  bash_case deny "$repo" "cd $wt && file -C -m magic"
  bash_case deny "$repo" "cd $wt && find -- . -delete"
  # A value-taking flag's value counts as an operand: refused on purpose.
  bash_case deny "$repo" "cd $wt && uniq -f 1 file.txt"
  bash_case deny "$repo" "cd ../wt && git commit -m x"
  bash_case deny "$repo" "cd $wt && python3 -c 'print(1)'"
  bash_case deny "$repo" "cd $wt && uv sync"
  bash_case deny "$repo" "cd $wt && python3 -m pytest"
  bash_case deny "$repo" "cd $wt && /usr/bin/make"
  bash_case deny "$repo" "cd $wt && ./scripts/run-tests.sh --quick"
  bash_case deny "$repo" "cd $wt && bash scripts/run-tests.sh"
  bash_case deny "$repo" "cd $wt && python3 scripts/x.py"
  bash_case deny "$repo" "cd $wt && uv run scripts/x.py"
  bash_case deny "$repo" "$(printf 'cd %s && python3 - <<%s\nopen(\"f\",\"w\")\nPY\n' "$wt" "'PY'")"
}

@test "the bypass, another repo, no repo, and a path outside every worktree are allowed" {
  local other
  other="$(new_repo other)"
  bash_case allow "$repo" "env WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=1 git -C $wt commit -m x"
  bash_case allow "$other" "echo x > $wt/file.txt"
  bash_case allow "$tmp" "echo x > $wt/file.txt"
  bash_case allow "$repo" "echo x > $tmp/scratch.txt"
}

# A deleted worktree stays listed with a `prunable` line. If it won the holder
# lookup, the guard would deny a command and name a path that no longer exists.
# Claude Code's default worktree layout nests them under the main checkout, so
# a path there is inside the session's own root and a foreign one at once.
@test "a worktree nested inside the main checkout is still foreign to it" {
  own_fixture
  local nested="$repo/.claude/worktrees/nested"
  git -C "$repo" worktree add -q -b nested "$nested"
  bash_case deny "$repo" "echo x > $nested/file.txt"
  bash_case deny "$repo" "git -C $nested commit -m x"
  expect deny Write "$repo" file_path "$nested/new.txt"
  expect allow Write "$nested" file_path "$nested/new.txt"
  expect deny Write "$nested" file_path "$repo/new.txt"
}

@test "writes the parser once missed are denied" {
  bash_case deny "$repo" "git -C $wt stash"
  bash_case deny "$repo" "git -C $wt stash -u"
  bash_case deny "$repo" "sed --in-place s/a/b/ $wt/file.txt"
  bash_case deny "$repo" "sudo -n cp a $wt/copy.txt"
  bash_case deny "$repo" "python3 -c \"open('../wt/file.txt','w')\""
}

@test "the bypass is only an assignment in command position, set to 1" {
  bash_case allow "$repo" "WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=1 git -C $wt commit -m x"
  bash_case deny "$repo" "WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=0 git -C $wt commit -m x"
  bash_case deny "$repo" "echo WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE=1 && echo x > $wt/file.txt"
}

@test "a cd outside command position and a config lookup are reads" {
  bash_case allow "$repo" "rg cd $wt/file.txt"
  bash_case allow "$repo" "git -C $wt config user.name"
  bash_case allow "$repo" "git -C $wt config get user.name"
  bash_case deny "$repo" "git -C $wt config user.name dan"
  bash_case deny "$repo" "git -C $wt config --unset user.name"
  bash_case allow "$repo" "git -C $wt config --file .gitmodules submodule.a.path"
  bash_case deny "$repo" "git -C $wt config --file .gitmodules submodule.a.path x"
}

@test "a prunable worktree is not a holder" {
  own_fixture
  local gone="$tmp/gone"
  git -C "$repo" worktree add -q -b gone-branch "$gone"
  rm -rf "$gone"
  bash_case allow "$repo" "echo x > $gone/file.txt"
}

@test "a tab in a worktree path is read intact" {
  own_fixture
  local tabbed
  tabbed="$(printf '%s/ta\tb' "$tmp")"
  git -C "$repo" worktree add -q -b tabbed "$tabbed"
  bash_case deny "$repo" "$(printf 'echo x > "%s/file.txt"' "$tabbed")"
}

# A NEWLINE is the case `--porcelain -z` is actually for: without `-z` the
# record splits, the guard learns a root that is a PREFIX of the real one, and
# misses everything under it. Asserted through a Write payload, because a
# command carrying a literal newline is split into segments long before this.
@test "a newline in a worktree path is read intact" {
  own_fixture
  local newlined
  newlined="$(printf '%s/new\nline' "$tmp")"
  git -C "$repo" worktree add -q -b newlined "$newlined"
  expect deny Write "$repo" file_path "$newlined/file.txt"
}

@test "the first write in a main checkout on the default branch warns, once" {
  expect warn Write "$repo" file_path "$repo/new.txt" warn-once
  expect allow Write "$repo" file_path "$repo/second.txt" warn-once
  bash_case warn "$repo" "echo x > $repo/new.txt"
  bash_case warn "$repo" 'git commit -m x'
}

@test "reads, bare interpreters, linked worktrees and off-default checkouts do not warn" {
  local off_default
  bash_case allow "$repo" 'git status'
  bash_case allow "$repo" 'python3 scripts/foo.py'
  expect allow Write "$wt" file_path "$wt/new.txt"
  off_default="$(new_repo off-default)"
  git -C "$off_default" checkout -q -b topic
  expect allow Write "$off_default" file_path "$off_default/new.txt"
}

# reason <hook> <cwd> <command> — the deny reason that hook gives a Bash call.
reason() {
  python3 -c '
import json, sys
print(json.dumps({"tool_name": "Bash", "cwd": sys.argv[1], "session_id": "r",
                  "tool_input": {"command": sys.argv[2]}}))
' "$2" "$3" \
    | TMPDIR="$stamps/r" python3 "$1" 2>/dev/null \
    | python3 -c '
import json, sys
h = json.load(sys.stdin)["hookSpecificOutput"]
assert h["permissionDecision"] == "deny"
print(h["permissionDecisionReason"])
'
}

# hook_layout_worktree <n> — a worktree where the WorktreeCreate hook puts it.
hook_layout_worktree() {
  export WORKFLOW_SKILLS_WORKTREE_ROOT="$tmp/worktrees"
  export WORKFLOW_SKILLS_BRANCH_PREFIX="tester/"
  git -C "$repo" worktree add -q -b "tester/$1" "$tmp/worktrees/repo/$1"
}

@test "a write into a hook-layout worktree names the EnterWorktree name route" {
  local text
  own_fixture
  hook_layout_worktree feat-a
  text=$(reason "$HOOK" "$wt" "echo x > $tmp/worktrees/repo/feat-a/file.txt")
  [[ "$text" == *'`EnterWorktree` with `name: feat-a`'* ]]
  [[ "$text" == *'If this session is already in a worktree, call `ExitWorktree` with `action: keep` first'* ]]
  [[ "$text" == *'`worktree-entry` skill'* ]]
  [[ "$text" != *'with `path:'* ]]
}

@test "a write into a worktree with no name keeps the path route and its warning" {
  local text
  text=$(reason "$HOOK" "$repo" "echo x > $wt/file.txt")
  [[ "$text" == *"\`EnterWorktree\` with \`path: $(cd "$wt" && pwd -P)\`"* ]]
  [[ "$text" == *'an unattended or Remote Control session cannot answer it'* ]]
  [[ "$text" == *'`worktree-entry` skill'* ]]
  [[ "$text" != *'`name:'* ]]
}

@test "a write into the main checkout does not offer EnterWorktree, and names the keep route" {
  local text
  text=$(reason "$HOOK" "$wt" "echo x > $repo/file.txt")
  [[ "$text" == *'main checkout'* ]]
  [[ "$text" == *'`ExitWorktree` with `action: keep`'* ]]
  [[ "$text" == *"$REPO_ROOT/scripts/worktree-remove.sh"* ]]
  [[ "$text" != *'Enter it instead'* ]]
}

@test "a denial never offers the env bypass to the agent" {
  local text
  text=$(reason "$HOOK" "$repo" "echo x > $wt/file.txt")
  [[ "$text" != *WORKFLOW_SKILLS_ALLOW_FOREIGN_WRITE* ]]
  [[ "$text" != *'anyway'* ]]
}

# stub_hook <resolver body> — a copy of the hook, and the parser it imports,
# beside a stub resolver; prints the copy's path.
stub_hook() {
  local dir="$tmp/stub"
  mkdir -p "$dir"
  cp "$HOOK" "$REPO_ROOT/scripts/bash_command.py" "$dir/"
  if [ -n "$1" ]; then
    printf '#!/usr/bin/env bash\n%s\n' "$1" >"$dir/worktree-name-for.sh"
    chmod +x "$dir/worktree-name-for.sh"
  fi
  printf %s "$dir/guard-foreign-worktree.py"
}

@test "control: a stub resolver's name reaches the reason" {
  # Without this, the fallback cases below would pass on a hook that never
  # ran the sibling resolver at all.
  local text
  text=$(reason "$(stub_hook 'echo feat-s')" "$repo" "echo x > $wt/file.txt")
  [[ "$text" == *'`name: feat-s`'* ]]
}

@test "a missing, failing or garbled resolver still denies, with the path route" {
  local body text
  for body in '' 'echo feat-a; exit 2' 'kill -SEGV $$' 'printf "feat a\nmore\n"' \
    "printf '\\377'" "printf '\\377' >&2; echo feat-a"; do
    rm -rf "$tmp/stub"
    text=$(reason "$(stub_hook "$body")" "$repo" "echo x > $wt/file.txt")
    [[ "$text" == *'`EnterWorktree` with `path: '* ]] || {
      echo "resolver body: $body" >&2
      return 1
    }
    [[ "$text" != *'`name:'* ]]
  done
}

@test "a malformed payload fails open" {
  run bash -c 'printf "not json" | python3 "$1"' _ "$HOOK"
  assert_success
  assert_output ""
}

@test "the hook is registered for PreToolUse on Bash and on Edit|Write|NotebookEdit" {
  run python3 -c '
import json, sys
h = json.load(open(sys.argv[1]))["hooks"]["PreToolUse"]
print(sorted(g["matcher"] for g in h
             if any(e["command"] == sys.argv[2] for e in g["hooks"])))
' "$REPO_ROOT/hooks/hooks.json" '"${CLAUDE_PLUGIN_ROOT}/scripts/guard-foreign-worktree.py"'
  assert_success
  assert_output "['Bash', 'Edit|Write|NotebookEdit']"
}
