---
name: vue-component-audit
description: Analyze Vue 3 component structure and recommend concrete, evidence-backed optimizations for rendering performance and code reuse (computed vs template calls, v-for keys, oversized components, duplicated helpers/CSS that should become composables, utils or shared components, lazy routes). Use this whenever the user asks to review, audit, analyze, refactor-plan, speed up, slim down, or deduplicate .vue files or the client/ frontend, asks why a Vue page is slow or re-renders, asks what could be extracted into a composable/shared component, or mentions a component being too big, even if they don't say "audit". Produces a ranked report; it does not edit code unless the user then picks items to apply.
---

# Vue component audit

Turn "look at our Vue components" into a short, ranked list of changes that are
each worth making, each backed by file:line evidence, each with a concrete fix.
The value is in the judgment - which signals matter here, which are noise - not in
listing every pattern that exists.

## Workflow

### 1. Scope

Work out what the user wants looked at: one component, a page and its children, or
the whole client. Default to the whole `client/src` when unspecified. If they
describe a symptom ("Demand page is sluggish when filters change"), that symptom is
the lens: start from that view and follow its imports and data flow.

### 2. Run the scanner

```bash
python3 .claude/skills/vue-component-audit/scripts/scan_vue.py client/src --json <scratch>/vue-scan.json
```

(Use the repo root as the working directory so paths print as `client/src/...`;
`<scratch>` is any temp directory.) Markdown goes to stdout: component sizes, API
style per file, what composables/utils already export, and heuristic findings.
The JSON holds the full lists (every duplicated CSS rule, every helper variant).

The scanner finds things that are tedious to spot by eye. It is regex-based, so
treat every finding as a lead: open the cited lines before recommending anything.
Drop findings that don't hold up, and say nothing about them.

### 3. Read the code the scanner can't judge

Read the in-scope components themselves (for the whole client, prioritize the
largest files and those with the most findings). The scanner is blind to most of
what actually matters for performance and reuse. Look for the patterns in
`references/patterns.md`, especially:

- data flow on filter/route changes: watchers that refetch, races between
  overlapping requests, work repeated in several watchers
- expensive derivations recomputed per render or per row (methods in templates,
  sorting/grouping inside loops, chart math in methods instead of computed)
- large static or read-only datasets held in deep `ref()`s
- sections of a big component that have their own state and markup and could be
  child components; logic repeated across views that could be a composable
- duplicated helpers whose implementations *differ*: that means the UI already
  behaves inconsistently (e.g. dates formatted differently on two pages), which
  is a bug the user will care about more than the duplication

Read `references/patterns.md` when you start this step; it explains why each
pattern matters and what the fix looks like.

Calibrate to this app: it is a demo with in-memory data and lists of tens to a few
hundred rows. Don't recommend virtual scrolling, `v-memo` or Web Workers for lists
that size; say why something matters *at this scale* or leave it out.

### 4. Check against existing project conventions

Before proposing a new composable or util, check what already exists (the scanner
prints exports of `composables/` and `utils/`) and reuse it: proposing a new
`formatCurrency` when `utils/currency.js` has one is a miss. Follow the repo's
CLAUDE.md files (client/CLAUDE.md has the component and composable conventions;
the root CLAUDE.md has the design system and data-flow rules).

### 5. Write the report

Use this structure. Keep it tight: a reader should be able to act from the summary
table alone, and read the details for anything they pick.

```markdown
# Vue component audit: <scope>

<2-3 sentences: overall state and the one or two changes with the biggest payoff.>

## Recommendations

| # | Change | Type | Impact | Effort | Where |
|---|--------|------|--------|--------|-------|
| 1 | Replace itemsByStatus() template calls with one computed map | Perf | Medium | S | Shipments.vue:18,33 |
| ... |

## Details

### 1. <Change, phrased as the action>
**Evidence:** `file:line` references, with a short code excerpt when it helps.
**Why it matters here:** concrete cost in this app (what recomputes, how often, what breaks).
**Fix:** the specific change - name the new computed/composable/component, its
inputs and outputs, and which files change. A short before/after sketch for
anything non-obvious.

## Checked and fine
<Things a reader might expect to be problems that you checked and are not, in one
line each. Optional; omit if nothing notable.>
```

Ordering: by impact relative to effort. Real bugs found along the way (a mutating
`.sort()` in a template, divergent formatters showing different output, a race
that can show stale data) go first and are labeled as bugs. Type is one of
Perf / Reuse / Bug / Consistency. Effort is S (under an hour), M (a few hours),
L (a day or more). Aim for roughly 5-12 recommendations; merge related findings
(three index-keyed `v-for`s in one file are one recommendation, not three).

Save the report as a markdown file if the user asked for one, or if the run
context says where outputs go; otherwise give it in the reply.

### 6. Offer to apply

End by asking which numbered items the user wants applied. Don't edit code in
this skill without that. When they pick items, the root CLAUDE.md requires
creating or significantly modifying `.vue` files to go through the `vue-expert`
agent: hand it the chosen recommendations verbatim (evidence, fix, files) so it
has the full context, then verify the result (build, and the affected page in the
browser if the servers are running).
