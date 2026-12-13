---
created: 2026-12-06
question: "Would an agent-drivable canvas (tldraw office, Excalidraw) be a better way to view and rearrange the task dashboard than its current page?"
---

# Canvas UIs for the task dashboard (tried 2026-12-06)

**No.** The owner tried an Excalidraw board built from the dashboard's brief
and found it worse than the existing dashboard page. The main complaint was
that cards could not be clicked into cleanly: a click on an Excalidraw shape
selects or edits it, and the card's link is a secondary affordance rather than
a click-through. The direction instead is good agent access to the dashboard,
plus rearranging the board on the fly from the existing page.

## tldraw office (docs only, not tried)

[tldraw office](https://office.tldraw.com/) is a free desktop app over local
`.tldraw` files, with an optional self-hosted team server in early-access
preview (a 90-day licence). Agents connect through installed "agent skills"
and a local HTTP API, not an MCP server, and the app must stay open while they
work ([agents](https://office.tldraw.com/docs/agents)). A file can carry an
SDK script that adds custom shapes, buttons and fetches
([custom behavior](https://office.tldraw.com/docs/tools)).

It does not fit the dashboard, for three reasons:

- **No live data locally.** Connectors are the documented way to bring in
  data, and the docs say "Today, connectors run through a server. Local files
  can't use them" ([connectors](https://office.tldraw.com/docs/connectors)).
  The docs do not say whether a local script may fetch the dashboard on
  `127.0.0.1`.
- **No phone access.** A file shared locally opens only in the desktop app,
  not in a browser ([tldraw-offline#109](https://github.com/tldraw/tldraw-offline/issues/109)),
  so the tailnet cannot reach it.
- **Licensing, if we embedded it ourselves.** The tldraw SDK needs a
  commercial licence, or a discretionary non-commercial hobby licence that puts
  a watermark on the canvas ([licence](https://tldraw.dev/community/license)).

## Alternatives surveyed (web search, not tried)

| Option                                                                                   | Why it falls short                                                                   |
| ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Excalidraw MCP servers (`excalidraw-boards`; `yctimlin/mcp_excalidraw` was tried, below) | Browser canvas with REST and MCP, but data arrives only as snapshots an agent pushes |
| Kanban tools with MCP (Kanzo, agentboard, Kanboard)                                      | Each keeps its own task store, duplicating state Jira, GitHub and the dashboard own  |
| JSON Canvas / Obsidian                                                                   | Static files only                                                                    |

## Hands-on trial: Excalidraw

Run on the mac-mini with `mcp-excalidraw-server` 2.2.0 (the npm release of
`yctimlin/mcp_excalidraw`, MIT), installed to a
scratch directory.

- **The canvas ran on `127.0.0.1:3000`.** The `start` command reads
  `EXPRESS_SERVER_URL`, not `PORT`, so `PORT=3787` was ignored.
- **The board was 29 cards in five columns.** A Python script turned
  `dashboard.py brief --minutes 120` into Now (12), Ready to merge (7), Review
  queue (3), CI failing (4) and Blocked (3 of 152, because the brief samples
  that list), plus empty Snooze and Not now drop zones. Each card carried its
  `link` and `customData` `{source, key, ref}`.
- **The first render overflowed.** Excalidraw's hand-drawn font is wider than
  expected. Cards 128px tall with text wrapped at 26 characters fixed it.
- **Read-back worked.** After a card was moved into the Snooze zone through
  the API, querying the elements listed it with its dashboard key.
- **It was shared over the tailnet with `ts-share.sh`.** The canvas API has no
  authentication, so anyone on the tailnet could edit it.

The owner's verdict after using it: worse than the current page, chiefly
because of card click-through. The share and the server were torn down the
same day, and nothing was written to the dashboard.

## What would reopen this

A canvas whose cards open their item on a single click, with live dashboard
data and write-back, reachable from the phone.
