---
created: 2026-12-03
status: proposed
---

# One Workstreams tab: the epic graph for every tracker

The task dashboard has two tabs that answer the same question, "what bodies of
work are open, how big are they, and what blocks what", in two different UIs.
The Jira-only **Initiatives** tab
([`2026-11-30-epic-blocking-graph.md`](2026-11-30-epic-blocking-graph.md))
shows summary cards that open into a top-down blocking graph. The fleet-only
**Workstreams** tab (`scripts/task-dashboard/workstreams.py`) shows GitHub
milestones, Linear projects and proposed design docs as cards in status lanes,
with no graph. This design replaces both with one tab, named **Workstreams**
on every instance, drawn by the Initiatives renderer and fed by one adapter per
tracker.

## Why

The owner's principle for the dashboard is one UI wherever the sources allow
it (2026-12-03). The Initiatives view's levels (theme, body of work, task)
and its edges are not Jira concepts: Linear has initiatives, projects, issues
and `blocks` relations, and GitHub has repos, milestones, issues and native
issue dependencies. Today a fleet instance cannot see the shape of its
blocking at all, and an owner moving between the work laptop and the Mac mini
reads two different pages for the same question.

## The data this is designed for

Measured on 2026-12-03 on the Mac mini's fleet mirror (`dashboard.db`; Jira
off, GitHub and Linear on, last sync minutes old):

| Measure                                                  | Value                                             |
| -------------------------------------------------------- | ------------------------------------------------- |
| Workstreams                                              | 43 milestones, 19 Linear projects, 19 design docs |
| Workstreams with no member at all                        | 6 milestones, 4 Linear projects, 14 design docs   |
| Open members per workstream                              | mean 4.4, max 21                                  |
| Linear project members                                   | 38, every one a GitHub PR naming a Linear key     |
| Linear issues in the mirror                              | 250, in 18 projects; 64 have an open blocker      |
| Open GitHub issues (`source = github`, `kind = issue`)   | 904                                               |
| Of those, with an open native blocker (`blocked_by > 0`) | 58                                                |

Three things follow from those numbers:

- **The graphs are small.** At most 21 open members, against the Jira
  census's 33, so the existing layout (`epic_graph.py`,
  `epic_graph_layout.py`) needs no change of scale.
- **GitHub has blocking, but the mirror cannot draw it.** `github_fleet.py`
  asks for `blockedBy { nodes { state } }` and stores a count (`_blocks`), so
  the mirror knows that 58 issues are blocked, but not by what.
- **Linear projects today hold PRs, not issues.** Membership
  (`workstream_members`) links only `source = github` rows; the 250 Linear
  issues carry a `project_id` and their `blocked_by`/`blocks` keys
  (`linear_api.py` `_issue`), but nothing puts them in their project's card.

## Goals

- One tab, **Workstreams**, with one page structure on every instance: theme
  cards, then one theme's work cards, then one card's blocking graph.
- The same card anatomy everywhere: title, ref, status pill, size bar, count
  line, ready / in progress / blocked, chain depth, warnings.
- A blocking graph for a GitHub milestone and for a Linear project, built by
  the same `epic_graph.build()` the Jira epics use.
- An instance with both Jira and the fleet on shows both trackers on the same
  page, in their own sections.
- `dashboard.py view workstreams --json` returns the same model the page
  draws, for every tracker.

## Non-goals

- New semantics. Ready, blocked, in progress, ignored-dimmed, outside stubs,
  cycles and windowed done counts keep the rules the epic graph design pins
  down, in "Semantics the builder must pin down" there.
- Cross-tracker edges. A GitHub PR can name a Linear key, which decorates a
  card (below), but no edge is drawn between trackers.
- Editing from the view, which stays the epic graph's follow-up.
- Time or scheduling.

## Anti-goals

- **A Jira-shaped page with GitHub data forced into it.** Each adapter says
  what its levels are called, and the page uses those words: "milestone" on a
  GitHub card, "project" on a Linear one.
- **Losing what the Workstreams lanes told the owner.** The lane (Complete,
  In progress, Planned, Design, Stalled) and each card's next action
  ("approve the milestone", "close it") survive, as a pill and a line on the
  card.

## Design

### Three levels, one adapter per tracker

| Level                    | Jira (today)                   | Linear               | GitHub                                |
| ------------------------ | ------------------------------ | -------------------- | ------------------------------------- |
| Section heading (page 1) | Space (`[initiatives] spaces`) | "Linear"             | "GitHub"                              |
| Theme card (page 1)      | Initiative                     | Linear initiative    | Repo                                  |
| Work card (page 2)       | Epic                           | Project              | Milestone, or a proposed design doc   |
| Graph node (page 3)      | Task under the epic            | Issue in the project | Issue in the work, or an unmatched PR |
| Edge                     | Jira Blocks link               | `blocks` relation    | Native issue dependency (`blockedBy`) |
| Catch-all theme card     | No initiative                  | No initiative        | (none: every milestone has a repo)    |

An adapter turns its tracker's rows into the model `epic_initiatives.build()`
returns today, generalized:

```text
{themes: [{key, summary, status, priority, url, tracker, ignored, works: [work]}],
 unattached: {count, works: [work]},
 done_window_days}
work = {key, summary, status, lane, next, url, kind_label, ...counts, graph, waits_on}
```

Beyond renaming `initiatives`/`epics` to `themes`/`works`, the model gains
`tracker` on a theme and `url`, `kind_label`, `lane` and `next` on a work. For
Jira they are fixed or empty, so the Jira page draws the same thing.

Where each adapter's levels come from:

- **Jira.** Unchanged: `parent_key` and the parent's type, as
  `epic_initiatives.py` reads them.
- **GitHub.** A theme per repo of `github.orgs` that has an open milestone or a
  proposed design doc. A work card per row of the `workstreams` table with a
  `ms:` or `design:` id, so the fold of a design doc into its milestone
  (`workstreams._fold_designs`) is unchanged. Its nodes are its open issue
  members, plus any open PR member that closes none of them (below). The
  mirror holds no closed GitHub issues (`github_fleet.py` searches
  `is:issue is:open`), so the graph shows no done nodes and the done count
  comes from the workstream row.
- **Linear.** A theme per Linear initiative, read with each project (gap 3
  below); a project in no initiative goes in "No initiative". A work card per
  `linear:` workstream row. Its nodes are the mirrored Linear issues whose
  `project_id` is that project, not `workstream_members`, which holds only
  PRs.

### Pull requests on the graph

A node is a tracker issue, with one exception. An open PR member that closes
or names an issue that is a node of its work marks that node instead of adding
one: an in-progress tint, and the PR's ref, readiness and link in the hover
card. An open PR member that closes or names no node of its work becomes a node
of its own. On GitHub that is a milestone PR whose closed issue the mirror does
not hold, or a PR a design doc names directly. A Linear project's PRs (today's
only members) mark each of its issues whose key they carry. One naming no issue
the mirror holds (a triage issue, or one created since the last read) is a node
of its own, as on GitHub.

The marking is one tracker-neutral step (`workstream_prs.mark`), taking a map
from node key to PRs. Each adapter builds the map its own way: the GitHub
adapter from the issues a PR closes, the Linear adapter from the key a PR
names.

### Card counts

GitHub and Linear know the true size of a body of work, unlike the windowed
Jira done count:

- a milestone's card uses the `done` and `total` its workstream row already
  holds (`workstreams.build`, from the milestone's closed and open counts);
- a Linear project's card uses its `progress`: its bar is the open issues the
  mirror holds, with a done part sized so it is that share of the whole, and
  the card says plainly that its graph shows only open issues from the mirror;
- the graph and the ready / in progress / blocked counts still come from the
  mirrored nodes.

Where those disagree (a milestone issue outside `github.orgs` scope, a
Linear issue the fetch missed), the card says how many it could not place, as
the Jira page's No initiative card counts the epics it cannot place.

### Status pill and lanes

A work card carries its lane, from today's rules in `workstreams.py`
(`_base_lane`, the stall rule, `LINEAR_LANES`), as a pill beside its status.
**Stalled** uses the warning style the chain-depth and cycle warnings use.
**Complete** cards sort last within their theme. The card's `next` action is a
line under the count line. A Jira epic has no lane and shows its Jira status
only.

A design doc with no milestone, and a work card with no members, render as a
card with an empty bar and "no tasks yet"; clicking it opens the doc or the
tracker, since there is no graph.

The lane cards carry more than the epic cards do today, and all of it moves
to the work card, for every tracker: the sync and Linear status notes at the
top of the tab (`workstreams._notes`), a milestone's "design: <file>" link,
the last-activity age, and the shared card's pin, snooze and ignore actions.

### Filters and links

The `?ws=<id>` filter that Pull requests and Issues take (`fleet_tabs.py`)
stays, and every GitHub and Linear work card keeps its two links to it. The
page's own parameters generalize: `?theme=<key>` and `?work=<key>`, replacing
`?initiative=` and `?epic=`. Keys are unique across trackers because each
adapter prefixes them as `workstreams` ids already are (`ms:`, `linear:`,
`design:`); Jira keys stay bare.

### Retiring `/initiatives`

The server already returns 404 for every tab `hidden_tabs()` (`views.py`)
leaves out (#1697), including `/epics` and `/board` on a Jira-off instance, so
the page and the agent view agree. With one Workstreams tab, retiring
`/initiatives` only removes its route. There is no redirect from
`/initiatives`: it shipped days ago (#1626), and only the owner has it
bookmarked.

### Config

`[initiatives]` (`spaces`, `space_names`; renamed from `[epic_graph]` in
#1631) moves under `[workstreams]`, beside `stalled_days`. `config.py` refuses
the old table with a message naming the new one, as #1631 did.

### Agent access

`dashboard.py view workstreams --json` returns the generalized model, with
`--theme <key>` and `--work <key>` in place of `view initiatives
--initiative`. The `initiatives` view name goes. The task-dashboard skill's
view list (`skills/task-dashboard/SKILL.md`, "view, scopes, items, item,
brief, overlay") is updated in the same PR.

## Data gaps, each a fetch change

1. **GitHub blocker keys.** Extend `blockedBy` (and `blocking`) in
   `github_fleet.py`'s issue query to return each node's
   `repository { nameWithOwner }`, `number`, `url` and `state`, and store the
   open ones as keys beside the existing counts. The counts stay, since Now and
   score read them. A blocker outside the mirror becomes an outside stub, as in
   Jira.
2. **Linear issues of each open project.** The mirror holds issues assigned to
   the owner plus the team backlog (`linear_issues.py`), so a project's graph
   misses issues assigned to someone else in another team, and it holds no
   done issue at all (`linear_api` asks only for backlog, unstarted and
   started states). Fetch the open issues, and those done inside
   `sync.done_window_days`, of each project in `linear_api.projects()`,
   through the same `_issue()` shape, with completed and canceled mapped to
   `done` in `linear_issues._CATEGORY`.
3. **Linear initiatives.** `linear_api.projects()` does not ask for a
   project's initiatives. Add `initiatives { nodes { id name url status } }`
   and store them on the project's workstream row. A project in more than one
   initiative appears under the first by name and says "also in N other".

## Plan

Each step ships on its own. The build plan splits the steps into PR-sized
tasks.

1. **Make the model and renderer tracker-neutral, with Jira as the first
   adapter.** Rename the model's levels, move Jira's reading into an adapter,
   and keep the Initiatives tab as it is. Acceptance: the Initiatives page's
   HTML is unchanged on the fake-twg fixture.
2. **Fetch GitHub blocker keys** (gap 1).
3. **Move Workstreams onto the shared renderer.** Add the GitHub and Linear
   adapters (Linear projects show their mirrored issues, with holes, and all
   sit under No initiative until step 4), the lane pill, and the config move. Retire the
   old lane renderer and the Initiatives tab and route. Update `agent_view`
   (`PATHS`, the `initiatives` and `workstreams` views) and the skill's view
   list.
4. **Fetch Linear project issues and initiatives** (gaps 2 and 3).

## Decided by the owner (2026-12-03)

- One tab, named Workstreams, on every instance.
- The epic graph's UI is the UI: cards, then a blocking graph.
- GitHub milestones are grouped by repo; Linear projects by Linear
  initiative.
- Workstream lanes become a status pill; Stalled gets a warning style.

## What's left to the builder

- The order of the sections on an instance that has both Jira and the fleet.
- Whether a repo theme card lists its milestones, as an initiative card lists
  its first four epics.
- The width of a GitHub or Linear node, which has no story points: `est:N`
  labels and Linear estimates are the candidates.
