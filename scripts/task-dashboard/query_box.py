"""The header's filter box as a query language: GitHub-style `key:value` terms
that filter and sort the cards on any page, with suggestions as it is typed.

dev_docs/designs/2026-12-16-filter-query-language.md is the spec. The server's
part is here: each card states the values it can be filtered on as
`data-f-<field>` attributes (`fields()`), the page states its default query
and the user's name (`page_defaults()`), and the header draws the box
(`BOX`). The browser does the rest (`JS`): it parses the box, hides the cards
a term rules out, reorders the cards within each container for `sort:`, and
offers the qualifiers and values the page's cards carry.

A field holding several values (`label`, `is`) joins them with "|".
"""

import html
import json
from typing import Any, Iterable

_e = html.escape

# A Jira status category, as the `is:` value the box takes for it.
CATEGORY_IS = {"new": "todo", "indeterminate": "in-progress", "done": "done"}

# The query a page's box starts with when the user has typed none. Epic lists
# put in-progress epics first and not-started ones last.
DEFAULTS = {"/epics": "sort:status", "/initiatives": "sort:status"}

BOX = (
    '<div class="qbox"><input id="filter" type="search"'
    ' placeholder="Filter: words, status:, is:, assignee:, sort:"'
    ' aria-label="Filter and sort cards" autocomplete="off" spellcheck="false"'
    ' role="combobox" aria-autocomplete="list" aria-expanded="false"'
    ' aria-controls="filter-suggest" aria-describedby="filter-note">'
    '<ul id="filter-suggest" role="listbox" aria-label="Suggestions" hidden></ul>'
    '<div id="filter-note" class="qnote" aria-live="polite" hidden></div></div>'
)


def category_is(category: "str | None") -> "str | None":
    return CATEGORY_IS.get((category or "").lower())


def fields(
    *,
    status: "str | None" = None,
    category: "str | None" = None,
    assignee: "str | None" = None,
    kind: "str | None" = None,
    priority: "str | None" = None,
    labels: Iterable[str] = (),
    repo: "str | None" = None,
    updated: "str | None" = None,
    flags: Iterable[str] = (),
) -> dict[str, str]:
    """A card's `data` entries for the box, each left out when it has no value.

    `category` is a Jira status category (`new`, `indeterminate`, `done`), which
    joins `flags` under `is:`; `kind` is the card's `type:`.
    """
    is_ = [f for f in [category_is(category), *flags] if f]
    out = {
        "f-status": status,
        "f-assignee": assignee,
        "f-type": kind,
        "f-priority": priority,
        "f-label": "|".join(lb for lb in labels if lb),
        "f-repo": repo,
        "f-updated": updated,
        "f-is": "|".join(dict.fromkeys(is_)),
    }
    return {k: str(v) for k, v in out.items() if v}


def _labels(value: Any) -> list[str]:
    """A row's labels: a list, or the JSON array the issues table stores."""
    if isinstance(value, str):
        try:
            value = json.loads(value or "[]")
        except ValueError:
            return []
    return [str(v) for v in value] if isinstance(value, list) else []


def from_row(
    row: "dict[str, Any] | None", kind: "str | None" = None, flags: Iterable[str] = ()
) -> dict[str, str]:
    """`fields()` from a mirror row of any source, by the column names the
    issues, prs and board rows share; a column a row lacks is left out."""
    r = row or {}
    return fields(
        status=r.get("status_name"),
        category=r.get("status_category") or r.get("category"),
        assignee=r.get("assignee"),
        kind=kind,
        priority=r.get("priority") or r.get("priority_name"),
        labels=_labels(r.get("labels")),
        repo=r.get("repo"),
        updated=r.get("updated"),
        flags=[*flags, *(["draft"] if r.get("is_draft") else [])],
    )


def attrs(data: dict[str, str]) -> str:
    """`fields()`'s entries as HTML attributes, for markup cards.render does
    not draw (the Initiatives cards)."""
    return "".join(f' data-{k}="{_e(v)}"' for k, v in data.items())


def add_flag(data: dict[str, str], flag: str) -> None:
    """Add an `is:` value to a card's `data`, keeping the ones it has."""
    have = [f for f in data.get("f-is", "").split("|") if f]
    if flag not in have:
        data["f-is"] = "|".join([*have, flag])


def page_defaults(path: str, me: "str | None") -> str:
    """The hidden element the box reads on load: the page's default query and
    the name `assignee:me` stands for."""
    return (
        f'<div id="qdefaults" hidden data-default="{_e(DEFAULTS.get(path, ""))}"'
        f' data-me="{_e(me or "")}"></div>'
    )


CSS = """
/* The filter hides with the hidden attribute; a display rule on a row or card
   must not bring it back. */
[hidden] { display:none !important; }
.qbox { position:relative; margin-left:auto; }
.qbox #filter { width:22em; max-width:100%; }
#filter-suggest { position:absolute; top:100%; right:0; z-index:30; min-width:100%;
  margin:2px 0 0; padding:4px 0; list-style:none; background:var(--bg);
  border:1px solid var(--line); border-radius:6px; box-shadow:0 4px 12px rgba(0,0,0,.15);
  max-height:18em; overflow:auto; font-size:13px; }
#filter-suggest li { padding:3px 10px; cursor:pointer; white-space:nowrap;
  display:flex; gap:12px; justify-content:space-between; }
#filter-suggest li[aria-selected=true] { background:var(--card); color:var(--accent); }
#filter-suggest .qhint { color:var(--muted); }
.qnote { position:absolute; top:100%; right:0; z-index:29; margin-top:2px;
  font-size:12px; color:var(--warn); white-space:nowrap; }
#filter-suggest:not([hidden]) ~ .qnote { display:none; }
@media (max-width:600px) { .qbox { flex:1 1 8em; min-width:0; margin-left:0; }
  .qbox #filter { width:100%; } }
"""

# window.dashQuery: parse(text) -> {words, terms, sort, errors}; check(q,
# index) drops the terms the page cannot use and says why; matchText,
# matchFields and matches test an element; order() sorts a list of elements
# in place in the DOM. The box's own script below uses them for lane pages and
# hands the checked query to each `window.filterHooks` function, which pages
# without lanes (epic_graph_view.py) register.
JS = r"""
(function () {
  var KEYS = ['status', 'is', 'assignee', 'type', 'priority', 'label', 'repo'];
  var SORTS = ['status', 'key', 'updated', 'priority'];
  // A scope prefix aims a qualifier at the elements carrying that
  // data-qscope: on Initiatives, epic-status: picks the epic rows while
  // status: picks the initiatives.
  var SCOPES = ['epic'];
  function split(key) {
    for (var i = 0; i < SCOPES.length; i++) {
      var p = SCOPES[i] + '-';
      if (key.indexOf(p) === 0) return { scope: SCOPES[i], base: key.slice(p.length) };
    }
    return { scope: '', base: key };
  }
  function scoped(scope, field) { return scope ? scope + '-' + field : field; }
  // Words that name a status category, under status: or is:.
  var CATS = { 'todo': 'todo', 'to-do': 'todo', 'not-started': 'todo',
    'new': 'todo', 'in-progress': 'in-progress', 'doing': 'in-progress',
    'indeterminate': 'in-progress', 'done': 'done' };
  var STATUS_RANK = { 'in-progress': 0, 'done': 1, 'todo': 3 };
  var PRIORITY_RANK = ['highest', 'urgent', 'critical', 'high', 'medium',
    'normal', 'low', 'lowest'];

  // Split on spaces outside double quotes, keeping each token's position.
  function tokens(text) {
    var out = [], start = -1, quoted = false;
    for (var i = 0; i <= text.length; i++) {
      var ch = text.charAt(i);
      if (i === text.length || (!quoted && /\s/.test(ch))) {
        if (start >= 0) out.push({ raw: text.slice(start, i), start: start, end: i });
        start = -1;
        continue;
      }
      if (start < 0) start = i;
      if (ch === '"') quoted = !quoted;
    }
    return out;
  }
  function unquote(s) { return s.replace(/^"|"$/g, ''); }
  // Comma-separated values outside quotes.
  function values(s) {
    var out = [], cur = '', quoted = false;
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      if (ch === '"') { quoted = !quoted; continue; }
      if (ch === ',' && !quoted) { out.push(cur); cur = ''; continue; }
      cur += ch;
    }
    out.push(cur);
    return out.map(function (v) { return v.trim().toLowerCase(); })
      .filter(function (v) { return v; });
  }
  function colon(raw) {
    var quoted = false;
    for (var i = 0; i < raw.length; i++) {
      var ch = raw.charAt(i);
      if (ch === '"') quoted = !quoted;
      else if (ch === ':' && !quoted) return i;
    }
    return -1;
  }

  function parse(text, me) {
    var q = { words: [], terms: [], sort: null, errors: [] };
    tokens(text || '').forEach(function (t) {
      var raw = t.raw, neg = raw.length > 1 && raw.charAt(0) === '-';
      var body = neg ? raw.slice(1) : raw, at = colon(body);
      if (at <= 0) {
        var w = unquote(body).toLowerCase();
        if (w) q.words.push({ text: w, neg: neg });
        return;
      }
      var key = body.slice(0, at).toLowerCase(), vals = values(body.slice(at + 1));
      if (!vals.length) return;
      if (key === 'sort') {
        var v = vals[0], desc = /-desc$/.test(v), asc = /-asc$/.test(v);
        var base = v.replace(/-(asc|desc)$/, '');
        if (SORTS.indexOf(base) < 0) {
          q.errors.push('unknown sort: ' + v + ' (try ' + SORTS.join(', ') + ')');
          return;
        }
        // Newest first unless asked otherwise, as GitHub's sort:updated.
        q.sort = { key: base, desc: base === 'updated' ? !asc : desc };
        return;
      }
      var sk = split(key), base = sk.base;
      if (KEYS.indexOf(base) < 0) {
        q.errors.push('unknown qualifier: ' + key + ':');
        return;
      }
      var alts = vals.map(function (val) {
        if ((base === 'status' || base === 'is') && CATS[val]) {
          return { field: 'is', value: CATS[val], label: key + ':' + val };
        }
        if (base === 'assignee' && val === 'me') {
          if (!me) return { field: base, value: null, label: key + ':me' };
          return { field: base, value: me.toLowerCase(), label: key + ':me' };
        }
        return { field: base, value: val, label: key + ':' + val };
      });
      q.terms.push({ neg: neg, scope: sk.scope, alts: alts });
    });
    return q;
  }

  // The values each field takes on the page, with how many elements carry
  // each, keyed by the scoped qualifier (status, epic-status).
  function index(els) {
    var idx = {};
    els.forEach(function (el) {
      var scope = scopeOf(el);
      KEYS.forEach(function (f) {
        fieldValues(el, f).forEach(function (v) {
          var k = scoped(scope, f), m = idx[k] = idx[k] || {};
          m[v] = (m[v] || 0) + 1;
        });
      });
    });
    return idx;
  }

  // The query less what the page cannot use: a term naming a field no element
  // carries, or a value none has, is dropped with a note, not left to empty
  // the page.
  function check(q, idx) {
    var out = { words: q.words, terms: [], sort: q.sort, errors: q.errors.slice() };
    q.terms.forEach(function (t) {
      var alts = t.alts.filter(function (a) {
        if (a.value === null) {
          out.errors.push('assignee:me needs jira.me in config.toml');
          return false;
        }
        var have = idx[scoped(t.scope, a.field)];
        if (!have) {
          out.errors.push('no card here has a ' + scoped(t.scope, a.field));
          return false;
        }
        if (!have[a.value]) {
          out.errors.push('no card here has ' + a.label);
          return false;
        }
        return true;
      });
      if (alts.length) out.terms.push({ neg: t.neg, scope: t.scope, alts: alts });
    });
    out.active = !!(out.words.length || out.terms.length || out.sort);
    out.filtering = !!(out.words.length || out.terms.length);
    return out;
  }

  function scopeOf(el) { return el.getAttribute('data-qscope') || ''; }
  function fieldValues(el, f) {
    var v = el.getAttribute('data-f-' + f);
    return v ? v.toLowerCase().split('|') : [];
  }
  function text(el) {
    var q = el.getAttribute('data-q');
    if (q !== null) return q.toLowerCase();
    return Array.prototype.map.call(
      el.querySelectorAll('.title, .ref, .epic, .meta'),
      function (x) { return x.textContent; }).join(' ').toLowerCase();
  }
  function matchText(el, q) {
    if (!q.words.length) return true;
    var t = text(el);
    return q.words.every(function (w) { return (t.indexOf(w.text) !== -1) !== w.neg; });
  }
  // Only the terms of the element's own scope apply to it.
  function matchFields(el, q) {
    var scope = scopeOf(el);
    return q.terms.every(function (t) {
      if ((t.scope || '') !== scope) return true;
      var hit = t.alts.some(function (a) {
        return fieldValues(el, a.field).indexOf(a.value) !== -1;
      });
      return hit !== t.neg;
    });
  }
  function matches(el, q) { return matchText(el, q) && matchFields(el, q); }

  function rank(el, key) {
    if (key === 'status') {
      var cat = fieldValues(el, 'is').filter(function (v) {
        return STATUS_RANK[v] !== undefined;
      })[0];
      return cat === undefined ? 2 : STATUS_RANK[cat];
    }
    if (key === 'priority') {
      var p = PRIORITY_RANK.indexOf(fieldValues(el, 'priority')[0]);
      return p < 0 ? PRIORITY_RANK.length : p;
    }
    if (key === 'updated') return el.getAttribute('data-f-updated') || '';
    return el.getAttribute('data-key') || '';
  }
  function compare(a, b, sort) {
    var x = rank(a, sort.key), y = rank(b, sort.key), c;
    if (sort.key === 'updated') {
      // An undated element goes last whichever way the sort runs.
      if (!x || !y) c = (!x) - (!y);
      else c = (x < y ? -1 : x > y ? 1 : 0) * (sort.desc ? -1 : 1);
    } else if (typeof x === 'number') {
      c = (x - y) * (sort.desc ? -1 : 1);
    } else {
      c = x.localeCompare(y, undefined, { numeric: true }) * (sort.desc ? -1 : 1);
    }
    return c || (+a.dataset.qord - +b.dataset.qord);
  }
  // Reorder `els` among the places they hold now, so other children of their
  // parents (a heading, a "+N more" line) stay put. With no sort, back to the
  // order the server drew.
  function order(els, sort) {
    els.forEach(function (el, i) {
      if (el.dataset.qord === undefined) el.dataset.qord = i;
    });
    var groups = new Map();
    els.forEach(function (el) {
      var p = el.parentNode;
      if (!groups.has(p)) groups.set(p, []);
      groups.get(p).push(el);
    });
    groups.forEach(function (kids, p) {
      // The places they hold, in page order, whatever order `els` came in.
      var at = Array.prototype.slice.call(p.childNodes || p.children);
      kids.sort(function (a, b) { return at.indexOf(a) - at.indexOf(b); });
      var sorted = kids.slice().sort(sort ? function (a, b) { return compare(a, b, sort); }
        : function (a, b) { return +a.dataset.qord - +b.dataset.qord; });
      var marks = kids.map(function (el) {
        var m = document.createComment('q');
        el.parentNode.replaceChild(m, el);
        return m;
      });
      marks.forEach(function (m, i) { m.parentNode.replaceChild(sorted[i], m); });
    });
  }

  window.dashQuery = { parse: parse, check: check, index: index, tokens: tokens,
    split: split, scoped: scoped, SCOPES: SCOPES,
    matches: matches, matchText: matchText, matchFields: matchFields,
    order: order, KEYS: KEYS, SORTS: SORTS, CATS: CATS };
})();
(function () {
  var box = document.getElementById('filter');
  if (!box) return;
  var Q = window.dashQuery;
  var list = document.getElementById('filter-suggest');
  var note = document.getElementById('filter-note');
  var defs = document.getElementById('qdefaults');
  var dflt = defs ? defs.dataset.default || '' : '';
  var me = defs ? defs.dataset.me || '' : '';
  // Every element the box can filter: lane cards, then whatever a page
  // without lanes marks with data-f- fields.
  function laneCards() {
    return Array.prototype.slice.call(document.querySelectorAll('.lane .card'));
  }
  function all() {
    var els = laneCards();
    document.querySelectorAll('#epic-graph [data-qitem]').forEach(function (el) {
      els.push(el);
    });
    return els;
  }
  // A heading's title without its count; read again for a heading a card
  // refresh (refresh.py) put back.
  function base(h) {
    if (!h.dataset.base) h.dataset.base = h.textContent.replace(/\s*\(\d+\)$/, '');
    return h.dataset.base;
  }
  document.querySelectorAll('.lane > h2').forEach(base);
  // Every card action reloads the page; keep the query across that, per tab.
  var saved = 'filter:' + location.pathname;
  var current = null;
  function apply() {
    var idx = Q.index(all());
    var q = Q.check(Q.parse(box.value, me), idx);
    current = q;
    document.querySelectorAll('.lane').forEach(function (lane) {
      var cards = Array.prototype.slice.call(lane.querySelectorAll('.card'));
      var shown = 0;
      cards.forEach(function (c) {
        var hit = Q.matches(c, q);
        c.hidden = !hit;
        if (hit) shown++;
      });
      Q.order(cards, q.sort);
      var h = lane.querySelector('h2');
      if (h) h.textContent = base(h) + ' (' + shown + ')';
      lane.dataset.shown = shown;
      lane.classList.toggle('filtered-empty', q.filtering && shown === 0);
    });
    (window.filterHooks || []).forEach(function (fn) { fn(q); });
    // The lane tabs (lane_tabs.py) recount from each lane's data-shown.
    if (window.laneTabs) window.laneTabs.refresh(q.filtering ? box.value : '');
    note.textContent = q.errors.join(' · ');
    note.hidden = !q.errors.length;
  }
  function remember() {
    try { sessionStorage.setItem(saved, box.value); } catch (e) {}
    try {
      var u = new URL(location.href);
      if (box.value === dflt) u.searchParams.delete('q');
      else u.searchParams.set('q', box.value);
      history.replaceState(history.state, '', u.pathname + u.search + u.hash);
    } catch (e) {}
  }

  // --- suggestions (WAI-ARIA APG editable combobox, list autocomplete) ---
  var items = [], active = -1;
  function quote(v) { return /[\s,"]/.test(v) ? '"' + v.replace(/"/g, '') + '"' : v; }
  function caretToken() {
    var at = box.selectionStart === null ? box.value.length : box.selectionStart;
    var ts = Q.tokens(box.value);
    for (var i = 0; i < ts.length; i++) {
      if (ts[i].start <= at && at <= ts[i].end) return ts[i];
    }
    return { raw: '', start: at, end: at };
  }
  function ranked(m, prefix) {
    return Object.keys(m || {}).filter(function (v) {
      return !prefix || v.indexOf(prefix) !== -1;
    }).sort(function (a, b) {
      var pa = a.indexOf(prefix) === 0, pb = b.indexOf(prefix) === 0;
      return (pb - pa) || (m[b] - m[a]) || a.localeCompare(b);
    });
  }
  function suggestions() {
    var t = caretToken(), raw = t.raw, neg = raw.charAt(0) === '-' ? '-' : '';
    var body = neg ? raw.slice(1) : raw, at = body.indexOf(':');
    var idx = Q.index(all()), out = [];
    if (at > 0) {
      var key = body.slice(0, at).toLowerCase(), rest = body.slice(at + 1);
      var sk = Q.split(key), base = sk.base;
      var f = function (name) { return idx[Q.scoped(sk.scope, name)]; };
      var cut = rest.lastIndexOf(','), head = cut < 0 ? '' : rest.slice(0, cut + 1);
      var prefix = unq(cut < 0 ? rest : rest.slice(cut + 1)).toLowerCase();
      var m = {};
      if (key === 'sort') {
        Q.SORTS.concat(['updated-asc', 'status-desc']).forEach(function (s) { m[s] = 0; });
      } else if (base === 'status') {
        m = Object.assign({}, f('status') || {});
        var cats = f('is') || {};
        Object.keys(cats).forEach(function (v) {
          if (v === 'todo' || v === 'in-progress' || v === 'done') m[v] = cats[v];
        });
      } else if (base === 'assignee') {
        m = Object.assign({}, f('assignee') || {});
        if (me && m[me.toLowerCase()]) m.me = m[me.toLowerCase()];
      } else {
        m = idx[key] || {};
      }
      ranked(m, prefix).slice(0, 10).forEach(function (v) {
        out.push({ text: neg + key + ':' + head + quote(v) + ' ', label: v,
          hint: m[v] ? String(m[v]) : '' });
      });
      return { token: t, items: out };
    }
    var p = body.toLowerCase(), keys = Q.KEYS.slice();
    Q.SCOPES.forEach(function (sc) {
      Q.KEYS.forEach(function (k) { keys.push(Q.scoped(sc, k)); });
    });
    keys.concat(['sort']).forEach(function (k) {
      if (k !== 'sort' && !idx[k]) return;
      if (p && k.indexOf(p) !== 0) return;
      var ex = k === 'sort' ? 'status' : ranked(idx[k], '')[0];
      out.push({ text: neg + k + ':', label: k + ':', hint: ex ? 'e.g. ' + ex : '' });
    });
    if (p.length >= 2) {
      keys.forEach(function (k) {
        ranked(idx[k], p).slice(0, 3).forEach(function (v) {
          if (v.indexOf(p) < 0) return;
          out.push({ text: neg + k + ':' + quote(v) + ' ', label: k + ':' + quote(v),
            hint: String(idx[k][v]) });
        });
      });
    }
    return { token: t, items: out.slice(0, 12) };
  }
  function unq(s) { return s.replace(/"/g, ''); }
  var pending = null;
  function open() {
    var s = suggestions();
    pending = s.token;
    items = s.items;
    active = -1;
    list.innerHTML = '';
    items.forEach(function (it, i) {
      var li = document.createElement('li');
      li.id = 'filter-opt-' + i;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', 'false');
      var a = document.createElement('span');
      a.textContent = it.label;
      li.appendChild(a);
      if (it.hint) {
        var b = document.createElement('span');
        b.className = 'qhint';
        b.textContent = it.hint;
        li.appendChild(b);
      }
      li.addEventListener('mousedown', function (e) { e.preventDefault(); accept(i); });
      list.appendChild(li);
    });
    list.hidden = !items.length;
    box.setAttribute('aria-expanded', items.length ? 'true' : 'false');
    box.removeAttribute('aria-activedescendant');
  }
  function close() {
    list.hidden = true;
    items = [];
    active = -1;
    box.setAttribute('aria-expanded', 'false');
    box.removeAttribute('aria-activedescendant');
  }
  function move(by) {
    if (!items.length) return;
    active = (active + by + items.length) % items.length;
    Array.prototype.forEach.call(list.children, function (li, i) {
      li.setAttribute('aria-selected', i === active ? 'true' : 'false');
    });
    box.setAttribute('aria-activedescendant', 'filter-opt-' + active);
    list.children[active].scrollIntoView({ block: 'nearest' });
  }
  function accept(i) {
    var it = items[i], t = pending;
    if (!it || !t) return;
    var v = box.value;
    // A value brings its own trailing space; a key ('status:') keeps the one
    // before the next term.
    var rest = v.slice(t.end);
    if (/\s$/.test(it.text)) rest = rest.replace(/^\s+/, '');
    box.value = v.slice(0, t.start) + it.text + rest;
    var at = t.start + it.text.length;
    box.setSelectionRange(at, at);
    remember();
    apply();
    open();
  }
  box.addEventListener('input', function () { remember(); apply(); open(); });
  box.addEventListener('focus', open);
  box.addEventListener('click', open);
  box.addEventListener('blur', close);
  box.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); if (list.hidden) open(); else move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    // Only a highlighted option is accepted, so Tab still leaves the box.
    else if ((e.key === 'Enter' || e.key === 'Tab') && !list.hidden && items.length
      && active >= 0) {
      e.preventDefault();
      accept(active);
    } else if (e.key === 'Escape' && !list.hidden) { e.preventDefault(); close(); }
  });

  var asked = null;
  try { asked = new URL(location.href).searchParams.get('q'); } catch (e) {}
  var kept = null;
  try { kept = sessionStorage.getItem(saved); } catch (e) {}
  box.value = asked !== null ? asked : kept !== null ? kept : dflt;
  window.cardFilter = { apply: apply, query: function () { return current; } };
  apply();
})();
"""
