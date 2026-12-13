#!/usr/bin/env bash
set -euo pipefail

script="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/tree-drift-guard.sh"
fixture=$(mktemp -d "${TMPDIR:-/tmp}/test-tree-drift-guard.XXXXXX")
trap 'rm -rf "$fixture"' EXIT
export GIT_CONFIG_GLOBAL="$fixture/gitconfig"
export GIT_CONFIG_NOSYSTEM=1
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE
printf '[user]\n\tname = Test\n\temail = test@example.invalid\n' > "$GIT_CONFIG_GLOBAL"

snapshot="$fixture/tree"
expect_exit() {
  local want=$1 actual=0
  shift
  "$@" || actual=$?
  if [[ $actual != "$want" ]]; then
    printf 'expected exit %s, got %s: %s\n' "$want" "$actual" "$*" >&2
    exit 1
  fi
}

git init -q "$fixture/repo"
cd "$fixture/repo"
printf 'original\n' > tracked
printf 'binary\0original' > binary
git add tracked binary
git commit -qm baseline

"$script" snapshot "$snapshot"
mkdir sub
(cd sub && expect_exit 0 "$script" verify "$snapshot")

printf 'first edit\n' > tracked
git add tracked
printf 'second edit\n' > tracked
printf 'binary\0first edit' > binary
printf 'new file\n' > untracked
evidence=$("$script" snapshot "$snapshot")
[[ $evidence == *'MM tracked'* && $evidence == *'?? untracked'* ]]
[[ $evidence == *'Staged diff stat'*'tracked'*'Unstaged diff stat'*'binary'*'tracked'* ]]
expect_exit 0 "$script" verify "$snapshot"
status=$(git status --porcelain)
printf 'third edit\n' > tracked
[[ $(git status --porcelain) == "$status" ]]
expect_exit 1 "$script" verify "$snapshot"
printf 'second edit\n' > tracked
printf 'binary\0second edit' > binary
[[ $(git status --porcelain) == "$status" ]]
expect_exit 1 "$script" verify "$snapshot"

printf 'binary\0first edit' > binary
printf 'different staged edit\n' > tracked
git add tracked
printf 'second edit\n' > tracked
[[ $(git status --porcelain) == "$status" ]]
expect_exit 1 "$script" verify "$snapshot"

"$script" snapshot "$snapshot"
mv untracked renamed
expect_exit 1 "$script" verify "$snapshot"

expect_exit 2 "$script" verify "$fixture/missing"
printf 'malformed\n' > "$fixture/invalid"
expect_exit 2 "$script" verify "$fixture/invalid"
expect_exit 2 "$script" snapshot "$fixture/missing/tree"
(cd "$fixture" && expect_exit 2 "$script" snapshot "$snapshot")

# A failed diff cannot produce a valid empty-diff fingerprint or replace a snapshot.
mkdir "$fixture/bin"
export TREE_GUARD_TEST_GIT
TREE_GUARD_TEST_GIT=$(command -v git)
cat > "$fixture/bin/git" <<'GIT'
#!/usr/bin/env bash
if [[ $2 == diff ]]; then
  exit 42
fi
exec "$TREE_GUARD_TEST_GIT" "$@"
GIT
chmod +x "$fixture/bin/git"
cp "$snapshot" "$fixture/before-failure"
PATH="$fixture/bin:$PATH" expect_exit 2 "$script" snapshot "$snapshot"
PATH="$fixture/bin:$PATH" expect_exit 2 "$script" verify "$snapshot"
cmp "$snapshot" "$fixture/before-failure"

# Combined Git diffs omit the resolution bytes for unmerged binary files.
git reset -q --hard HEAD
git switch -qc other
printf 'binary\0other' > binary
git commit -qam other
git switch -qc current HEAD^
printf 'binary\0current' > binary
git commit -qam current
expect_exit 1 git merge --no-edit other
"$script" snapshot "$snapshot"
expect_exit 0 "$script" verify "$snapshot"
status=$(git status --porcelain)
printf 'binary\0resolution' > binary
[[ $(git status --porcelain) == "$status" && $status == *'UU binary'* ]]
expect_exit 1 "$script" verify "$snapshot"
