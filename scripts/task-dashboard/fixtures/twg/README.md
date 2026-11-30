# twg fixtures

`scripts/test_task_dashboard_twg.py` replays these files through a fake runner
in place of `twg`. Success envelopes carry `apiVersion`, `command`, `request`,
`data`, `pageInfo` and `meta` and no `ok` key; issues sit in `data.issues[]`
with their fields flattened onto them.

| File                                           | What it holds                                                                       |
| ---------------------------------------------- | ----------------------------------------------------------------------------------- |
| `real-query-page-1.json`                       | `jira workitem query --limit 2`, page 1, `nextCursor` `cursor-1`                    |
| `real-query-page-2.json`                       | the same query's page 2, `nextCursor` `cursor-2` (a mid-stream recording)           |
| `real-query-links-sprints-flagged-parent.json` | one issue (BETA-109): inward link, parent with nested fields, four sprints, Flagged |
| `real-sprints-active.json`                     | `jira board sprints query --state active`                                           |
| `real-error-auth-required.json`                | stdout of a logged-out call (exit 77): `ok: false`, code `AUTH_REQUIRED`            |
| `derived-query-links-both-ways.json`           | a query response built from the acli fixture `real-view-links-both-ways.json`       |

## Real recordings

The `real-` files are scrubbed twg 1.4.4 recordings, scrubbed by the same rules
as `../acli/README.md`. Pseudonymised, with one mapping across every file:
project keys (`DEMO`, `ALPHA`, `BETA`), issue numbers, ids, sprint ids and names
(`Sprint <id>`), and board ids. Every date is shifted by one fixed number of
days. Replaced: summaries, descriptions, display names, labels, sprint goals,
time zones, URLs and cursors. Dropped: account id, email address and avatar URL
keys.

The hygiene test fails on an at-sign, the Atlassian cloud domain, the account
id or email address key names, or an issue key outside `DEMO`, `ALPHA`, `BETA`
and `OTHR`. It scans this README too, so those key names are not spelled out
here.

## Derived

The `derived-` file is not a recording. It is the acli fixture's issue with its
`fields` moved onto the issue and the twg envelope keys (`id`, `self`, `expand`,
`url`) added, wrapped as a one-page query response. It exists so a test can
compare twg parsing with acli parsing on the same issue in the same state: acli
is broken on the recording machine, and the acli fixtures are pseudonymised and
date-shifted independently, so no live twg response describes the same issue.
