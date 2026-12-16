---
created: 2026-12-16
status: proposed
---

# A query language in the dashboard's filter box

The task dashboard's header holds one text box, `#filter`, on every page. It
hides each card whose title, key, epic or meta line does not contain the typed
text. This design keeps that box and teaches it GitHub-style qualifiers, so
`status:"Needs Refinement" sort:status` filters and sorts any page, with
suggestions for what can be typed. It adds no other control to the page.

## Why

The owner wants to sort and filter by status on every page, with not-started
epics last by default, and wants it typed rather than clicked (2026-12-16):
"some easy text input way of doing
filtering, like github search bar, which gives feedback about properties you
can search/filter on. I don't want another UI element."

The box already reaches every page. Lane pages filter their cards through it,
and the Initiatives page registers a `window.filterHooks` function to filter
its own markup. A language in that box reaches every page with one parser.

## Syntax

The syntax is GitHub's issue search, which the owner already uses
([GitHub docs][gh-filter]). The owner's sketch,
`filter(status:[Needs Refinement]), sort(status)`, carries the same terms; the
bare `key:value` form is shorter to type and needs no brackets to balance.

| Form                         | Meaning                                                |
| ---------------------------- | ------------------------------------------------------ |
| `word`                       | the card's text contains it, as the box does today     |
| `key:value`                  | the card's `key` property equals `value`, case ignored |
| `key:"two words"`            | a value with spaces                                    |
| `key:a,b`                    | either value (GitHub's comma OR)                       |
| `-key:value`                 | not that value                                         |
| `key:a key:b`                | both: two terms of one key must both hold              |
| `sort:key` / `sort:key-desc` | order the cards within each lane by `key`              |

Terms are separated by spaces, and every term must hold. There is no `OR`
between keys and no parentheses: GitHub has them, but no page here has been
seen to need them, and they double the parser.

### Qualifiers

Each card states what can be filtered on, as data attributes the server
writes (`cards.Card.data` already renders them). The first set:

| Qualifier   | Values                                                                              | Cards that carry it          |
| ----------- | ----------------------------------------------------------------------------------- | ---------------------------- |
| `status:`   | the status name (`"Needs Refinement"`), or a category alias                         | Jira and Linear items, epics |
| `is:`       | `todo`, `in-progress`, `done` (the status category), `blocked`, `pinned`, `snoozed` | the same                     |
| `assignee:` | a display name, or `me`                                                             | Jira and Linear items        |
| `type:`     | `epic`, `story`, `task`, `bug`, `pr`, `issue`                                       | every card                   |
| `priority:` | the tracker's priority name                                                         | where the tracker has one    |
| `label:`    | a label                                                                             | GitHub and Linear items      |
| `repo:`     | `owner/name`                                                                        | GitHub items                 |

`status:` also takes the category words `todo` (or `not-started`),
`in-progress` and `done`, as a shortcut for `is:`.

An `epic-` prefix aims a qualifier at the epics listed on an initiative card
rather than at the card: on Initiatives, `status:"In Execution"` keeps the
initiatives in execution, and `epic-status:"In Execution"` keeps the epics in
execution, with the initiatives that hold one. The rows carry
`data-qscope="epic"`, and each element answers only the terms of its own
scope.

`sort:` takes `status`, `key`, `updated` and `priority`. `sort:status` orders
in progress, then done, then not started: the order the owner asked for.
A page with no `sort:` keeps its own order, so Now stays ranked by score.

### Default queries

A page may start its box with a query, which shows in the box as typed text,
so it can be read and cleared like any other. Epics and Initiatives start with
`sort:status`; every other page starts empty (`query_box.DEFAULTS`). The box
loads, in order: the URL's `?q=`, then what the user last typed on that tab
this session, then the page's default.

A card without a qualifier's property fails a positive term on it and passes
a negative one, as GitHub treats a missing label.

## Feedback while typing

The box becomes an editable combobox with a list popup, following the WAI-ARIA
Authoring Practices pattern ([APG combobox][apg]): `aria-expanded`,
`aria-controls` and `aria-activedescendant` on the input, arrow keys to move,
Enter or Tab to accept the highlighted option (with none highlighted, Tab
leaves the box), Escape to close.

- **Empty box, or a new term begun:** the qualifiers this page's cards carry,
  each with an example (`status:  e.g. "In Progress"`).
- **After `key:`:** the values that key takes on this page, most frequent
  first, with a count each, narrowed as the value is typed. Primer's filter
  input does the same ([Primer][primer]).
- **A bare word that is a known value:** the full term as well, so typing
  `refinement` offers `status:"Needs Refinement"` (Dynatrace's filter field
  does this ([Dynatrace][dt])).
- **A term the page cannot use:** a muted line under the box names it
  (`unknown qualifier: owner:`, `no card here has status "Blocked"`) and the
  term is ignored rather than emptying the page.

Suggestions come from the cards on the current page, not from a schema, so
the list never offers a value that would match nothing here.

## Where it runs

All of it runs in the page's script, beside the existing filter:

- **The parser** turns the box's text into terms and a sort. It and the
  matcher are pure functions, tested under plain node with a stand-in for the
  two DOM calls sorting makes (`scripts/test_task_dashboard_query_box.py`).
- **Filtering** hides cards whose data attributes fail a term, and recounts
  lane headings and lane tabs as today.
- **Sorting** reorders the cards inside each lane or grid; it never moves a
  card between lanes.
- **Pages without lanes** (Initiatives) get the parsed query instead of the raw
  text through `filterHooks`, and filter and sort their epic cards the same
  way. An initiative card answers the free words and its own fields; `epic-`
  terms pick the epic rows listed on it, of which it shows the first four,
  and hide a card none of whose rows match. The sort orders both.
- **The query lives in the URL** as `?q=`, so a filtered page can be
  bookmarked. The sessionStorage copy per tab that survives a card action
  stays.

The server's part is the data attributes on each card (`query_box.fields`),
and a hidden element naming the page's default query and the `jira.me` name
`assignee:me` stands for (`query_box.page_defaults`).

## Not in scope

- The agent view (`dashboard.py view`) and its HTTP twin: they could take the
  same `q` later, through a Python port of the parser.
- Saved queries, and default queries the user sets.
- Server-side filtering. Every page already holds all of its cards, so the
  browser has what it needs.

[gh-filter]: https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/filtering-and-searching-issues-and-pull-requests
[apg]: https://www.w3.org/WAI/ARIA/apg/patterns/combobox/
[primer]: https://primer.style/components/filter-input
[dt]: https://developer.dynatrace.com/design/components/filters/FilterField/usage/
