# local-review — design and contracts

The `local-review` skill is the plugin's human-in-the-loop review surface: a
local, stdlib-only web server renders a GitHub-style split diff, the user
leaves inline line comments in their browser, and the submitted
round lands in a JSON file the agent acts on. `/co-review` is agents reading a
diff; `local-review` is the human reading it. This doc holds the skill's
design and the contracts its code keeps.

## Provenance — why the code looks the way it does

`scripts/local-review/server.py` vendors **CaseyDiff** by Casey Rogers
(<https://github.com/caseycrogers>; no upstream repository exists — attribution
lives in `scripts/local-review/NOTICE`, and the vendored highlight.js carries
its full BSD-3-Clause text in `scripts/local-review/vendor/LICENSE`).

The file was landed **verbatim** and hardened in small, reviewable deltas
rather than rewritten into this repo's idiom, which is why it sits on the
**default** mypy tier (unannotated) and `scripts/local-review/**` is
dprint-excluded. "Cleaning it up" spends its diffability against Casey's
original.

## Architecture — five stages, one file

1. **Acquire** — `get_diff()`: `--diff-file`, `--git <spec>` (via
   `_git_diff_args()`, one helper mapping `uncommitted` → `git diff HEAD`, a
   single ref → `git diff <ref>...HEAD`, and an explicit `A...B` range
   straight through), or `gh pr diff`. `main()` pins the repo once at startup
   with `git rev-parse --show-toplevel`, and every later call re-runs `git -C
   <dir> diff ...` against that pinned dir instead of caching the result —
   but only `uncommitted` is a live *worktree* source: `/state` and
   `/refresh` see worktree edits under that spec because `git diff HEAD`
   re-reads the working tree every time. A ref or an `A...B` range diffs
   commit-to-commit, so re-running it only surfaces something new when the
   refs themselves move (a new commit, a rebase) — a worktree edit alone
   doesn't. `sh()` converts every subprocess failure (nonzero _or_ missing
   binary) into `RuntimeError`; `main()` reports one line on stderr and exits
   1 — this covers a non-repo cwd or bad `--git` spec the same way it covers
   a gh failure. `get_meta()`/`resolve_gh()` propagate gh failures too — PR
   mode fails loud, never degrades silently. Exactly one of PR number,
   `--diff-file`, `--git` must be given; `main()` validates this and exits 2
   otherwise.
2. **Parse** — `parse_diff()`: unified diff → `files → hunks → rows`, pairing
   pending `-`/`+` runs into left/right cells. Also accepts **headerless**
   `---`/`+++` patches (hunk extents tracked from the `@@` counts, so a deleted
   line starting `--` is not a file boundary) and **git-quoted** headers
   (full C escape set, octal only when all three digits are octal).
   `GENERATED_PATTERNS` marks lockfiles, codegen, minified bundles, snapshots,
   and vendored trees for auto-collapse.
3. **Render** — `build_page()` substitutes the parsed JSON into the `PAGE`
   template. Escaping is load-bearing here: `esc_py` covers quotes, and
   `_json_for_script()` escapes `<` and U+2028/9 so a fork-PR diff line
   containing `</script>` cannot execute in the page.
4. **Serve** — `ThreadingHTTPServer` on `127.0.0.1`, state on `Handler` class
   attributes. Routes live under a per-launch token (below).
5. **Hand off** — `/submit` writes `--out` atomically; the agent polls that
   file and posts any GitHub-flagged comments itself. The server holds no
   GitHub write capability.

## View modes

Each file renders in one of three per-file modes — `split`, `single`,
`preview` — picked by heuristic and overridable from a segmented control in the
file header. `parse_diff()` supplies the fact the heuristic reads:
`file["single"]` is `"r"` when the diff deletes nothing, `"l"` when it adds
nothing, and `None` when both sides are live. Defaults: one-sided → `single`,
everything else → `split`; wholly-added markdown → `preview`.

`preview` renders a wholly-added markdown file as a document. It uses
`marked`'s **lexer** only and builds DOM nodes from the token stream, so no
attacker-derived string ever reaches an HTML parser and no sanitizer exists to
be bypassed (`marked` itself does not sanitize). `describe()` is a pure token-tree → description-tree function with
no DOM, which is what makes the security property testable under bare `node`;
`materialize()` adds no logic. Comments anchor to leaf blocks — a list item, a
table row — and carry `kind: "block"` with `endLine`. A **labelled** fence is
highlighted through the same structural token-tree path the diff view uses;
an unlabelled or unknown-labelled one renders plain rather than reach
`highlightAuto`, which would run every vendored grammar over a body a fork
PR chooses. A per-fence size cap would not fix that, because the cost is
additive across fences. A `mermaid` fence is drawn as a diagram by the
vendored Pele. Pele's output is an SVG string, so it is parsed only inside an
`<iframe sandbox="">`: no scripts, an opaque origin, and a CSP in the frame
document that blocks every fetch (`default-src 'none'`, with inline styles
allowed). The page itself never parses the SVG. That frame is the one
exception to the closed set of sinks, and it holds because nothing in the
frame can run or read the token. Output carrying a link, refresh or base
element is refused, and a document draws at most 50 diagrams or 200 KiB of
diagram source; a fence that reaches Pele spends its share whether or not it
draws. The fence stays one comment target, and its
source is a toggle away. The source opens by default when it carries `%%`
comments or `accTitle`/`accDescr` text, which the drawing would hide. If Pele
is missing or fails, the fence renders as plain code. The server sends
`Referrer-Policy: no-referrer` because the token is in the URL (see #386).
`marked` is vendored at one exact version, recorded with its SHA-256 in
`scripts/local-review/NOTICE`; `legalModes()` drops `preview` when the vendored
file is absent, so stripping `vendor/` costs the mode rather than breaking the
page.

Why preview is built this way, one decision per record:
[the closed set of sinks](decisions/2026-08-20-local-review-preview-builds-dom-from-tokens.md),
[showing what the file hides](decisions/2026-08-20-local-review-preview-shows-what-the-file-hides.md),
[the size and depth caps](decisions/2026-08-20-local-review-preview-bounds-the-lexer.md),
[leaf-block anchoring](decisions/2026-08-20-local-review-preview-anchors-leaf-blocks.md),
[the hand-tested DOM half](decisions/2026-08-20-local-review-preview-dom-is-tested-by-hand.md),
and [mermaid in a sandboxed frame](decisions/2026-11-12-local-review-mermaid-in-a-sandboxed-frame.md).

`single` emits a genuine two-column grid rather than hiding two of four, so
`insertAfterRow()` reads the column count from `grid.dataset.cols` instead of
assuming 4. It is offered **only** when one side is empty; a mixed
modification never gets it. Overrides live in `viewModes` and survive
`/refresh` (comments do not — refresh discards those on purpose); an override
that stops being legal falls back to the default. Collapse and "Viewed" live in
`fileUi` for the same reason: a mode switch re-renders one file via
`renderFile()`, which also re-materialises saved comment chips from the
`comments` store so the submit counter never disagrees with the page.

The reasoning, and the two constraints that look arbitrary from outside, are in
[`decisions/2026-08-19-local-review-view-modes.md`](decisions/2026-08-19-local-review-view-modes.md).

## The agent contract

### Modes

There is no mode flag; the server derives the mode from two arguments.
`--out` defaults to `None`, so "given" means "given explicitly":

| Launch shape             | Mode       | Behavior                                                          |
| ------------------------ | ---------- | ----------------------------------------------------------------- |
| `--out`, no `--once`     | threads    | stays alive across rounds; thread endpoints and thread UI on      |
| `--out` with `--once`    | one-shot   | one round, write `--out`, exit — one-shot payload shape           |
| no `--out`, no `--once`  | human-only | hand-run behavior; no thread endpoints, no Reply/Resolve controls |
| no `--out` with `--once` | human-only | one round, write `pr_comments.json`, exit                         |

`--once` always means "exit after one successful submit," in every mode.
Only an explicit `--out` with no `--once` keeps the server alive. Why there is
no flag:
[`decisions/2026-08-25-local-review-mode-derives-from-out.md`](decisions/2026-08-25-local-review-mode-derives-from-out.md).
No mode carries a verdict
([`decisions/2026-08-25-local-review-has-no-verdict.md`](decisions/2026-08-25-local-review-has-no-verdict.md)).

- **Startup:** the server prints `LOCAL_REVIEW_URL=http://127.0.0.1:<port>/<token>/`
  on its own line — the machine contract. Port defaults to the
  stable `8765`; if that's busy, `bind_server()` falls back to autoselect
  (bind 0) and logs the fallback to stderr. An explicit `--port` binds exactly
  as asked (its `OSError` propagates rather than falling back). The token is
  four hyphenated words drawn by `secrets` from a 1024-word list (40 bits of
  entropy), traded down from 128 bits for a URL a human can read and retype.
  A second, human-facing line —
  `Review UI: http://review.localhost:<port>/<token>/ …` — shows the same
  token under the vanity `review.localhost` host, which `*.localhost` browsers
  resolve straight to loopback (RFC 6761); `LOCAL_REVIEW_URL` stays the
  machine-parsed line either way. Use the URL verbatim — never rebuild it from
  the port; the token is the authorization. Poll the log for the
  `LOCAL_REVIEW_URL=` line with a bound (the skill shows the loop); a dead
  process means startup failed and the log has the details — gh failures, a
  bad `--git` spec, and a non-repo cwd are all normalized to a one-line
  `error:` (via `sh()`'s `RuntimeError`); other failures (an unreadable
  `--diff-file`, an occupied explicit `--port`) surface as a traceback.
- **Tailnet listener:** when `$SSH_CONNECTION`'s server address is in
  Tailscale's ranges (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`) **and**
  `tailscale status --self --json` lists it in `Self.TailscaleIPs`
  (`tailnet_self()`), `bind_tailnet()` adds a second listener on exactly that
  address and the bound port, and `Review UI:` switches to the MagicDNS name.
  The ownership check matters because `100.64.0.0/10` is shared CGNAT space:
  a range match alone could open the page on a carrier or corporate network.
  A missing or silent CLI fails closed, to the tunnel. The host names join
  `_origin_ok()`'s allowlist on the same port. It binds one address rather
  than `0.0.0.0` so the LAN still cannot reach the page. The page is plain
  HTTP; on the tailnet hop WireGuard encrypts it and the tailnet's ACLs
  decide which devices can route to it. Anyone the tailnet lets reach this
  host can try the URL, and the 40-bit token is then the only gate, so a
  tailnet shared with other people warrants `--no-tailnet`. Two further
  `TAILNET:` lines carry fallbacks: a bare-IP URL, and a same-port tunnel for
  a tailnet ACL that admits SSH but not the review port. A refused ownership
  check or a failed bind logs a `tailnet:` line to stderr and falls back to
  the `SSH:` tunnel hint. `startup_lines()` builds the stdout lines so both
  shapes are tested in-process.
- **`--once`:** the server exits after a successful submit. With `--out` it
  selects one-shot mode (see Modes above). The skill passes `--out` without
  `--once` (threads mode); `--once` is an explicit one-round opt-out. The
  recorded PID is cleanup only for an abandoned session (one the user never
  finishes).
- **`--out`:** written via temp file + `os.replace` — a poller checking
  `[ -s "$OUT" ]` never sees a torn payload. It is the **last** thing
  `/submit` does, and nothing outward happens after it.
- **`meta.sha`:** in PR mode, the head SHA `resolve_gh()` pinned at launch —
  the commit this page's diff was rendered from. The agent posts against it;
  re-resolving the head at posting time would anchor comments to whatever the
  PR advanced to while the page was open.
- **Payload:** `{meta, summary, comments:[{file, side, line, code,
  text}]}`. A `kind: "dismiss-comments"` entry adds `endLine` (delete lines
  `line`–`endLine` on `side`); `kind: "block"` adds `endLine` too (a preview
  comment about that whole span). `github: true` marks a comment the **user
  wants on the PR** — the agent posts it; the server never does.
  `code` is the anchor if line numbers shifted. This is the one-shot and human-only
  shape; threads mode adds `round`, per-comment `id`, the full-state
  `threads` array, and `finished` — see Round protocol below.
- **Submission slot:** concurrent `/submit`s get 409; the slot releases before
  the response on a stay-alive server (releasing it after the response makes a
  sequential submit read a spurious 409), and a completed `--once` submission
  keeps it.

### Round protocol (threads mode)

Each submit is a **round**, numbered from 1 by the server. The server mints
each new comment's id (`t1`, `t2`, … a per-launch counter) at submit time and
holds threads in memory only
([`decisions/2026-08-25-local-review-server-owns-thread-state.md`](decisions/2026-08-25-local-review-server-owns-thread-state.md)). `--out`'s `comments` array keeps its
one-shot meaning (the entries new in this round) plus the minted `id`;
`threads` carries the complete state, resolved threads included, so the
previous round's file can be overwritten with nothing lost. `finished: true`
marks the round the server writes just before Finish shuts it down; no
reply channel exists once that round is read, since the server has already
exited.

Endpoints active only in threads mode (`--out` without `--once`; they
404 under one-shot and human-only): `GET /threads` (full thread state, for
render and reload), `POST /reply` (agent and browser append a reply to a
thread; `author` is `"agent"` or `"user"`, a label rather than an
authenticated identity, since both callers share one bearer token), and
`/resolve` (browser only — sets or clears a thread's `resolved` bit;
resolve is the user's click, and the agent never calls it). `GET /state`
gains a `threads_rev` integer that increments on every store mutation; the
page diffs it against the value it last rendered and fetches `/threads`
only on change. A submit's response and stdout block also carry the count
of replies posted since the previous round, so a reply-only round does not
read as "Submitted 0 comment(s)"; `GET /state` also carries that count live,
so the page's Submit dialog can show it before the round is sent. Full
detail — schemas, anchor re-placement across `/refresh`, resolved-thread semantics — is in
`skills/local-review/references/threads.md`.

Why the protocol is shaped this way, one decision per record:
[HTTP replies and the `threads_rev` poll](decisions/2026-08-25-local-review-agent-replies-over-http.md),
[resolve is the user's](decisions/2026-08-25-local-review-resolve-is-the-users.md),
[replies are plain text](decisions/2026-08-25-local-review-replies-are-plain-text.md),
[re-placement that never drops a thread](decisions/2026-08-26-local-review-threads-re-place-and-never-drop.md),
and [the round summary's thread](decisions/2026-09-14-local-review-round-summary-is-a-thread.md).

## Threat model — loopback is not a trust boundary

Binding `127.0.0.1` does not protect against the user's own browser: any web
page can POST to localhost, and `/submit` writes the file the agent acts on.

**`/submit` never posts to GitHub.** Anything the handler can do, any page the
user has open can cause, and a `gh` post is not undoable, unlike the file
write. The **Comment on GitHub** button only records `github: true`; the
agent reads that and posts, where the write appears in the transcript and can be
interrupted. `scripts/test-local-review.sh` asserts the absence rather than
trusting it: a `gh` stand-in logs every invocation during a real PR-mode submit
of a flagged comment, and the log must contain no write.

The remaining defences, for the file write and for reads: every route mounts
under a path segment of four `secrets.choice()`-drawn words
from the 1024-word `WORDLIST` (bare 404 otherwise, slashless alias 301s),
POSTs reject any foreign `Origin` — the allowlist is `127.0.0.1`, `localhost`,
and the port-scoped vanity `http://review.localhost:<port>` only, so an
arbitrary `*.localhost` origin (e.g. `evil.localhost`) is still rejected — and
`Sec-Fetch-Site: cross-site`, and the vendor route's
`[\w.\-]+\.js` fullmatch blocks traversal. The token is per-launch; showing it
to the user is fine — it dies with the server.

**The token leaves the URL after the first hit.** A `GET /<token>/`
302s to `/`, setting a `HttpOnly`, `SameSite=Strict` session cookie named
`local_review_<port>=<token>` and stripping the token from `Location`. The
browser then rests on the bare `/`, so history and `Referer` do not
disclose the token; `_route_path()` accepts either the token path prefix
or the matching cookie, so the token URL itself stays valid as a bearer
credential for every route under it (`GET /<token>/state`,
`POST /<token>/submit`, `/<token>/vendor/*`). The page root is the one
exception: a client that fetches `/<token>/` gets the 302, so it must follow
redirects _and_ retain the cookie. `curl` without `-L` stops at the 302;
`curl -L` or `urllib.request.urlopen()` without a cookie jar lands on a 404.
That is what `open_token_url()` in `scripts/test-local-review.sh` exists for.
The redirect must be 302, not 301 — a browser caches a 301
forever, which would break a later review bound to the same port. The
cookie name embeds the port because cookies are not port-scoped (RFC 6265):
`127.0.0.1:8765` and `:8766` share one jar for host `127.0.0.1`, so naming
the cookie after the port is what keeps two concurrent reviews from
clobbering each other's session. The name fixes the collision, not the
exposure: the cookie is host-scoped, so the browser sends the token to
every other service it talks to on `127.0.0.1`. Accepted — those services are
the user's own, and the token dies with the server. Cookies have no port
scope, and a `__Host-` prefix would require `Secure`, hence HTTPS.

**The page parses no attacker-derived HTML anywhere.** Highlighting does not
take hljs's HTML string, whose safety would rest on a vendored escaper being
correct over content a fork PR chooses. It reads the **token tree** the same
`hljs.highlight()` call builds (`_emitter.rootNode`): `hlNodes()` turns it into
the `{tag, text, attrs, kids}` descriptors preview uses, and `materialize()`
creates `<span>`s and assigns source text with `textContent`. The diff view and
preview's labelled fences share that one path (auto-detection stays refused on
cost grounds, per **View modes** above). Whole-line comment detection (the ⊘
affordance) walks the same tree. The page carries **no HTML-escaping helper at
all**; every diff-derived value — file paths, `@@` headers, section labels —
and the reviewer's own comment text land through `textContent`.
`scripts/test-local-review.sh` asserts both halves: hostile diff lines
(`<img onerror=…>`, `</script>`, encoded variants) must round-trip byte for
byte through `hlNodes()` as spans of text, which a parse could not do, and a
source scan fails the build if any `innerHTML` assignment interpolates a
diff-derived name or the escaper returns. What remains on `innerHTML` is
developer-authored markup with no interpolation of untrusted content.

## Testing

`scripts/test-local-review.sh` (wired into `scripts/check.sh`) runs its
checks from **one** python3 harness invocation (interpreter startup dominates
suite time at this repo's scale) — the harness itself spawns real server
subprocesses for the live cases: parse_diff fixtures, server
cases (`--once` round trip, port autoselect, gh-failure propagation, security
gates, disconnect, submission races), and `--git` cases against throwaway git
fixture repos (`GIT_CONFIG_GLOBAL`/`GIT_CONFIG_SYSTEM` pinned to `/dev/null`
so a machine's global git config can't leak in): uncommitted-mode startup,
live refresh via `/refresh`, branch-vs-ref mode, a non-repo cwd, and an
invalid spec — all normalized to the same one-line `error:` contract. Two
Bash 3.2 traps it documents: a quoted heredoc containing an apostrophe breaks
inside `$(...)`, and `TextIOWrapper` buffering defeats `select()` on the
stream (read the raw fd).

## Deferred on purpose

- **`/co-review` / `/deliver-task` integration** — wiring the human round into
  the review pipeline was scoped out until the standalone skill had real use.
