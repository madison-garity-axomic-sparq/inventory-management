# Vue 3 performance and reuse patterns

What to look for, why it costs something, and what the fix looks like. Use this
to judge scanner leads and to find what the scanner can't see. Each entry says
when it is *not* worth flagging, because a report padded with low-value items
hides the ones that matter.

## Contents
- Rendering: template work, keys, reactivity
- Data flow: watchers, fetching, races
- Structure: component size and extraction
- Reuse: composables, utils, shared components, CSS
- Build: route-level code splitting

---

## Rendering

### Method calls in templates
A method called from the template runs on **every render of that component**,
and any re-render (a filter change, a hover state, a modal opening) triggers it.
A `computed` runs once and is cached until a reactive input changes.

Worth flagging when the method filters, sorts, groups or maps a list, or when the
same call with the same arguments appears several times (each one recomputes).
`v-for="x in getItems('a')"` plus `v-if="getItems('a').length > 5"` plus
`{{ getItems('a').length }}` is three full passes per render.

Fix: one computed that returns everything the template needs, e.g.
`const byTrend = computed(() => groupBy(forecasts.value, 'trend'))`, then
`byTrend.value.increasing`. Not worth flagging: cheap formatters called per row
(`formatDate(row.date)`) - per-row calls with row arguments can't be a single
computed anyway, and they're cheap.

### Array operations in templates
`.filter/.map/.slice` in a template is a method call in disguise (above).
`.sort()` and `.reverse()` are worse: they **mutate the reactive array in place**
during render, which can trigger another render and reorders the source data
for everything else that reads it. Treat these as bugs. Fix: computed over a copy
(`[...list.value].sort(...)`).

### v-for keys
Keys tell Vue which DOM node belongs to which item. With an index key, removing
or inserting an item shifts every key after it: Vue patches the wrong nodes, and
any per-row state (an input's value, an open/closed toggle, a transition) moves
to the wrong row. With no key it patches in place, with the same problem.

Matters when the list can change order or length while mounted (filtering,
sorting, live updates) or rows have local state. For a static list that never
changes it is harmless, so say so and rank it low. Fix: a stable unique field
(`id`, `sku`, `month`); for nested lists without ids, a composite key
(`` `${order.id}-${item.sku}` ``).

### v-if with v-for on the same element
In Vue 3, `v-if` is evaluated before `v-for`, so it cannot reference the loop
variable - code written for Vue 2 behaves differently or throws. Fix: filter in a
computed, or move the `v-if` to a wrapping `<template v-for>`.

### Deep reactivity on large read-only data
`ref(bigArray)` makes every nested object a reactive proxy, which costs memory
and time when the data is large and never mutated field-by-field. `shallowRef`
(replace the whole array to update) or `markRaw` avoids that. Only worth
flagging for thousands of items or large nested API payloads; for a few hundred
rows the cost is negligible.

### Expensive derivations in watchers instead of computed
A `watch` that sets another ref (`watch(a, () => { b.value = derive(a.value) })`)
is a computed written the long way, and runs eagerly even when nothing reads `b`.
Fix: `const b = computed(() => derive(a.value))`.

---

## Data flow

### Refetch on every filter change
Pattern: `watch([filterA, filterB, ...], loadData)` where `loadData` fetches
several endpoints. Look at whether all endpoints actually depend on all the
filters (some don't; e.g. an inventory endpoint with no time dimension refetches
when only the month changes), and whether one change fires several watchers
that each fetch.

### Out-of-order responses
When a watcher fetches on each change, two quick changes start two requests; if
the first returns last, the page shows data for the old filter. This is a real
correctness bug, not just performance. Fix: track a request id or use an
`AbortController` and ignore stale responses.

### Fetching in the component vs the API module
Direct `axios`/`fetch` calls with hardcoded URLs in components bypass the shared
API client: base URL, params and error handling diverge, and changing the
backend URL means hunting through views. Fix: add a method to the API module
and call that.

---

## Structure

### Oversized components
Line count is only a prompt to look. The real question is whether the
component has several independent responsibilities: separate sections with
their own state, their own data loading, their own modal. Those are extraction
candidates: a child component per section, with props in and events out.

When recommending an extraction, name the new component, list its props and
emits, and say which state and functions move with it. "Split Dashboard.vue"
is not actionable; "Extract `<InventoryShortagesTable :items @create-po @view-po>`
(lines 180-240, with `openPOModal`, `viewPO`, the PO modal state)" is.

Long `<style>` blocks inflate line counts without adding responsibilities;
handle them under CSS reuse, not component size.

### Mixed API styles
A lone Options API component among Composition API ones can't use the shared
composables directly and reads differently from everything around it. Worth
converting when it's also being touched for other reasons; on its own, low
priority.

### Leftover debug output
`console.log` in components, especially inside functions called per render or
per row, floods the console and costs time. Low effort to remove.

---

## Reuse

### Duplicated helpers
The same helper defined in several components. Check the implementations:

- **Identical copies**: pure duplication. Extract once.
- **Same name, different bodies**: usually the more important finding. It
  means the app already shows the same kind of value differently on different
  pages (date formats, currency rounding, status colors, translated labels).
  Show the differences concretely (one page shows "Jan 5, 2025", another
  "1/5/2025") and propose one implementation.

Where it goes:
- pure formatting/parsing with no reactive state -> a module in `utils/`
- uses reactive state, i18n, the current locale/currency, or lifecycle -> a
  composable in `composables/` (`useX()` returning refs and functions)
- repeated markup plus behavior -> a component

Always check `composables/` and `utils/` first. If a helper already exists there
and a component has its own copy, the fix is "use the existing one", and any
difference in behavior needs calling out.

### Repeated markup and CSS (shared components)
Several components with the same structural CSS (`.modal-overlay`,
`.modal-header`, `.close-button`...) and the same template skeleton are one base
component used several times. A `<BaseModal>` with slots for header, body and
footer removes the duplicated markup, CSS and open/close/Escape handling at once.
Recommend the component, not "move CSS to a global file": a stylesheet keeps the
duplicated markup and behavior.

Repeated small utility rules (one or two declarations) aren't worth a
recommendation.

### Repeated table/list/badge patterns
Status badges, KPI cards and sortable tables often repeat across views with
small variations. Worth a shared component when there are 3+ copies and the
variations fit in props.

---

## Build

### Route-level code splitting
`import Page from './views/Page.vue'` in the router puts every page in the
initial bundle, so the first load downloads code for pages the user may never
open. `component: () => import('./views/Page.vue')` splits each route into its
own chunk, fetched on first visit. A one-line change per route; worth it once
pages are large or numerous. Mention the tradeoff (a short delay on the first
visit to each page), which a prefetch can hide if needed.
