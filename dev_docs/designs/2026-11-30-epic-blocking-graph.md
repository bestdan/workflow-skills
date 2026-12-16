---
created: 2026-11-30
status: proposed
tracks: https://github.com/bestdan/workflow-skills/issues/1587
---

# Epic blocking graph: initiatives as summaries, epics as a top-down DAG

A new read-only dashboard view with two levels. The top level shows every epic
under one Jira initiative as a summary card, so the owner can compare the size
and status of the work at a glance. Clicking an epic opens its open tasks as a
blocking graph that flows downward: the top row is what is ready now, and each
row below waits on the rows above it. Hovering a task traces everything it
waits on and everything it unlocks. Cards link out to Jira, where editing
happens.

## Why

The owner's question is the shape of blocking, not dates. The existing tabs
are lanes of cards: they show that an item is blocked, but not what the chain
looks like, where it is long, or what one item holds up. The census below
shows the chains are real and deep.

Inspirations: Steve Ruiz's canvas of nested, collapsible issues with
orthogonal dependency edges
(<https://x.com/steveruizok/status/2127132717754339398>), and the owner's CX
Explainers plan page (a dependency-driven Gantt with hover back-tracing and an
"unlocks N" marker on shared tasks).

## The data this is designed for

Measured on 2026-11-30 from the work laptop's mirror (`dashboard.db`, 572 Jira
issues, mostly `IP` and `GDNC`; the mirror's newest `synced_at` was
2026-11-21, so it is nine days stale):

| Measure                                              | Value                                               |
| ---------------------------------------------------- | --------------------------------------------------- |
| Open Blocks edges                                    | 221                                                 |
| Of those, both ends in the same epic                 | 200                                                 |
| Between two different epics                          | 3                                                   |
| Other (an end has no epic, or is outside the mirror) | 18                                                  |
| Open tasks per epic                                  | median 3, p90 18, max 33                            |
| Largest blocking cluster                             | 33 tasks, 20 levels deep, widest level 4 (`IP-199`) |
| Typical widest level                                 | 2–6 (one shallow cluster reaches 9)                 |
| Largest initiative                                   | `IP-14` Planning Service, 10 epics                  |
| Parent epics present as rows                         | 22 of 51                                            |

Two consequences drive the layout. Blocking is deep and narrow, so depth goes
on the scrolling axis (down) and a level fits across the page. Blocking almost
never crosses epics, so the epic is the unit for the graph, and cross-epic
blocking only needs a note on the summary card.

The view reuses the existing sync and mirror. Sync fetches issues assigned
to, reported by or watched by the owner, or in an active sprint, plus done
issues inside a recent window, and follows links one hop. A live check on
2026-11-30 compared all 149 children of `IP-14`'s epics in Jira (via `twg`)
with the mirror: every one of the 88 open children was present, but only 6 of
the 61 done ones. So for the owner's own initiatives the open graph is
complete and only old done items are missing. An initiative the owner barely
touches would also be missing open items; that case is a follow-up.

## Goals

- Show, for one initiative, the size and status of every epic the mirror can
  place under it, side by side, and say when some epics cannot be placed.
- Show, for one epic, how its open work blocks: chains, what is ready, what
  one item unlocks.
- Fast interaction: switching epics and hover tracing respond without a
  network call.
- Click any card to open the item in Jira.

## Non-goals

- Editing from the view. Changing an item's status from a card is a planned
  follow-up (see Follow-ups); everything else is edited in Jira.
- GitHub and Linear in v1. GitHub rows store only blocker counts, not keys, and
  no sub-issues; GitHub issues are mirrored only on fleet instances, while the
  Jira initiatives live on the Jira instance.
- Time. The view does not schedule or estimate dates.
- A single canvas across initiatives.

## Anti-goals

- Counts that silently disagree with Jira. Where the mirror holds only part
  of a number (done items outside the window), the card labels it as such.
- Nested boxes inside boxes. The owner rejected the nested-container layout
  as too dense.
- A view that waits on the network on interaction.

## Prerequisites

1. **The `twg` migration lands first.** The current Jira sync uses `acli`,
   whose authenticated calls have hung on the work laptop since 2026-11-09.
   The owner is moving the Jira sync to `twg` (milestone #22). `jira_twg.py`
   merged in #1585 but nothing calls it yet; #1580 wires it into sync
   (`config.py`, the per-run source choice in `sync.py`, the login banner).
   None of the milestone's issues change the sync scopes, reconcile, or
   `jira_acli.VIEW_FIELDS`, so this plan's addition to `VIEW_FIELDS` (item 2)
   does not collide with them. This plan bases on `main` and does not change
   `sync.py`, `config.py` or `jira_twg.py`.
   One `twg jira workitem query` call returns each issue's parent (with its
   type and status), its links with the linked issue's status category,
   sprint and Flagged. Requested fields come from `jira_acli.VIEW_FIELDS`,
   shared by both backends, and land in `raw_json` with no parse change.
2. **Issue type and story points: the only fetch change (`VIEW_FIELDS` in
   `jira_acli.py`).** Add `issuetype`
   and `customfield_10300` to `VIEW_FIELDS` so both backends request them:
   epics and initiatives are then classified even when they have no
   children, and the card can show size. Neither field has been checked live
   through `twg` or `acli` yet; check both first. Whether they are read from
   `raw_json` or stored as columns (a `parse_issue` and schema change) is the
   builder's call.

The hierarchy itself needs no new fetch: `parent_key` and the parent's type
in `raw_json` give initiative → epic → task wherever the epic is itself a
mirror row. An epic that is only someone's parent, not a row, has a key,
summary, status and type (from its children's `parent` field) but no parent
of its own, so it cannot be placed under an initiative. On 2026-11-30, 33
parent keys were not rows: 29 epics (the table's 51 − 22, including the
owner's `IP-122` with 22 children and `IP-520` with 17), 1 initiative
(`IP-129`) and 3 tasks that parent sub-tasks. The view shows
such epics in a labelled **Unattached epics** group rather than dropping
them (owner's decision, 2026-11-30); fetching the missing parent rows is a
follow-up. Because the view cannot tell which initiative an unattached epic
belongs to, the initiative level says so whenever any exist ("N epics in the
mirror have no known initiative; see Unattached epics") rather than claiming
the initiative is complete.

## Approaches considered

1. **Python computes the layout; the server draws the page (chosen).** Levels
   and in-level ordering are computed in a tested `.py` module and emitted as
   inline SVG, the way every other tab is rendered. A small inline script does
   hover tracing and epic switching. Every epic graph of the initiative is
   rendered up front, so switching is instant.
2. **JSON endpoint, browser lays out and draws (vanilla JS).** Instant
   client-side re-render, but the layout logic would live in JavaScript on a
   weaker, environment-dependent test path, and it would be the dashboard's
   first page drawn in the browser.
3. **JSON endpoint plus a graph library (ELK.js or React Flow).** Better edge
   routing for free, at the cost of a new dependency. At 33 nodes and width
   ≤ 9 the gain is small.

Chosen: approach 1, because the repo puts logic in typed, tested files and
renders every tab on the server, and the interactions consume a computed
graph rather than edit its geometry. A status-change follow-up fits it too:
the existing refresh flow already re-fetches server-rendered HTML after an
action.

## Design

### Where it lives

A new tab, on Jira-enabled instances, that opens on an initiative. The
existing Epics tab is unchanged. How the owner chooses the initiative (a
picker, a link from an epic card, a default) is left to the builder.

### Initiative level: epic summary cards

A wrapping grid of cards, one per epic in the initiative, ordered by open
work, largest first. Each card shows:

- the epic's title, key, status and priority (priority as the card's left
  edge colour);
- a segmented bar of done / in progress / to do, whose **length is the task
  count on one scale across all cards**, so relative size reads at a glance;
- the count line: total tasks, and done · doing · to do;
- ready count, blocked count, and the depth of the epic's internal blocking
  chain (highlighted when 8 or more levels);
- "waits on IP-321" when an open item in this epic is blocked by one in
  another epic of the initiative. Cross-epic edges are not drawn; at three
  in the whole mirror, a note suffices.

### Epic level: top-down blocking graph

Clicking an epic card shows that epic's graph below the grid.

- **Nodes** are the epic's open tasks. Done tasks are hidden and counted in
  the header. An open blocker outside the epic appears as a dashed stub card
  (see "Outside stubs" below).
- **Rows** are blocking depth. Row 0 ("Ready") holds tasks with no open
  blocker; a task's row is one more than its deepest open blocker's row.
  Each row is labelled with its depth and item count in a left gutter.
- **Order within a row** is the mean position of the task's blockers in the
  row above (barycenter), and the row is centred. Crossings come first;
  after them, heavy blockers go left and free tasks right (most open items
  downstream first, then most blocked directly, then key), and each card
  lines up under its leftmost blocker when that crosses no other line, so
  what gates the most work reads from the left (amended 2026-12-10).
- **Edges** run from the bottom of a blocker to the top of what it blocks,
  orthogonally (down, across, down), ending in a dot.
- **Card encoding:** left edge colour is priority; width is size when story
  points are present (a fixed width otherwise); in-progress tasks are tinted;
  a dark outline marks a ready task; `↓N` counts open items downstream, and
  is emphasised at a threshold.
- **Hover** dims everything except the task, its ancestors and its
  descendants, and darkens the edges among them. **Click** opens the item in
  Jira.

### Semantics the builder must pin down

These are requirements, not choices:

- **"Ready" agrees with the dashboard's blocked test.** A task is ready only
  if it has no open blocker _and_ `score.is_blocked` (label, Flagged, blocked
  status) does not report it blocked. A task blocked only by those signals
  sits in row 0 but is drawn as blocked, not ready.
- **Started is in progress, never ready** (owner's decision). "Ready" means
  available to pick up; showing started work as ready invites a second
  person to claim it. An in-progress task with no open blocker sits in row 0,
  tinted, with no ready outline. The card's in progress, ready and blocked
  counts partition the open tasks, with **blocked taking precedence**: a
  started task that is also blocked (an open blocker or `score.is_blocked`)
  counts as blocked, as it does in `views.epics()` and Now's tier order, and
  keeps the in-progress tint as a marker that someone holds it.
- **Ignored initiatives and epics leave the card levels; ignored tasks are
  dimmed in the graph** (owner's decision, revised 2026-12-03). An ignore
  means "not mine", and an initiative or epic card that stays on the page
  after it reads as still in scope, so the overview drops an ignored
  initiative, each ignored epic, and an initiative whose every epic is
  ignored, and an initiative's page drops its ignored epics. A note counts
  what was left out, and `?ignored=1` shows it, dimmed; the parameter rides
  along on every link down. A task stays in its epic's graph, dimmed, and in
  the counts, because dropping it would cut the blocking chains through it.
  Every initiative card, every epic card, the initiative and epic page
  headings, and every task box inside the epic carry an ignore control
  (unignore once ignored), so the ignore is made where the item is seen. The
  No initiative card and its page heading carry none, as No initiative is not
  a Jira item, and outside stubs carry none, as they belong to another epic. The model (`epic_initiatives.build()`, and so
  `view initiatives --json`) still holds every item, flagged `ignored`.
- **Done counts are windowed.** The done segment and count cover done items
  the mirror holds, and the card says so ("done in the last N days", N from
  `sync.done_window_days`). A done or canceled epic is not shown at all,
  however recently it closed.
- **Internal depth excludes outside blockers.** The summary card's "chain N
  deep" counts only edges within the epic. The graph may still place a task
  below an outside stub.
- **Outside stubs have depth 0.** Sync follows links one hop, so a stub's own
  blockers are not reliably known and a "global" depth would be a cut-off
  lower bound. A stub counts as depth 0, and the tasks it blocks follow the
  normal rule. It may be drawn one row above its highest dependent to avoid
  long edges; that changes no task's row. A stub is never counted or outlined
  as ready.
- **Cycles are detected, not hidden.** A Blocks cycle has no valid layering.
  The layout breaks it at a deterministic edge, draws that edge distinctly,
  and the summary card says the epic has a cycle.

### Agent access

The same graph facts (levels, ready set, unlocks, chain depth, per-epic
summaries) are produced by a Python model separate from rendering, so
`dashboard.py view <name> --json` can return them, matching how other tabs
serve agents.

### Performance

The page reads SQLite only, never the network. Layout is computed per request
on the server; at the measured scale (≤ 33 nodes per epic, ≤ 10 epics per
initiative) that is negligible. All of an initiative's epic graphs ship in one
page, so switching and hovering are local DOM operations.

## Decided by the owner

- The view shows the shape of blocking, not time.
- Two levels: across epics for size and status, within an epic for blocking.
- The epic graph flows down (transposed), confirmed by the census.
- Epic summaries replace nested containers.
- Read-only in v1; cards link to Jira for editing.
- Jira only in v1; the `twg` migration lands first.
- Reuse the existing sync and database; no new fetch in v1.
- Started counts as in progress, not ready. Ignored items are dimmed.
- Epics with no mirror row appear in an Unattached epics group for now.

## What's left to the builder

- How the owner picks the initiative, and the tab's name.
- The exact thresholds for highlighting depth and `↓N`.
- Story-point width mapping, and the fallback when points are missing.
- Whether a very wide row (more than about 6 cards) wraps or scrolls.

## Follow-ups

- **Change status from a card.** The owner's most-wanted edit: items are
  often done in fact but not marked done. A card action lists the issue's
  available transitions and applies one through the same Jira client, then
  re-renders the epic through the existing refresh flow.
- **Fetch missing parent rows.** Fetch, by key, each parent epic or
  initiative that is not a mirror row (the way the linked pass fetches
  blockers), so unattached epics find their initiative.
- **Full hierarchy fetch.** For an initiative the owner barely touches, sync
  would fetch every child of its epics (and true done totals), kept through
  reconcile as a new scope. `parent in (…)` through `twg` worked on
  2026-11-30; `--limit` caps a page at 100, so it pages with `--after`.
- **GitHub parity.** Fetch blocking/blockedBy keys and sub-issues, and decide
  how GitHub's hierarchy maps onto initiative and epic.
- **The flat graph for very large epics** (tasks only, an outline carrying the
  hierarchy), if an epic outgrows the top-down layout.
