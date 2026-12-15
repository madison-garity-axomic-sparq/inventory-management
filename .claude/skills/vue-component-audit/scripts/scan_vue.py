#!/usr/bin/env python3
"""
Static first pass over Vue 3 single-file components.

Finds structural signals that are tedious and error-prone to spot by eye
(index keys, repeated template calls, copy-pasted helpers and CSS, oversized
components, eager route imports...) and prints them with file:line evidence.

Every finding is a *lead*, not a verdict: the checks are regex heuristics, so
the person or model using this output should open the cited lines and confirm
before recommending a change.

Usage:
    python3 scan_vue.py [SRC_DIR] [--json OUT.json] [--min-css-files N]

SRC_DIR defaults to client/src. Markdown goes to stdout; --json also writes
the full machine-readable result. Standard library only.
"""
import argparse
import bisect
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

# Size thresholds (lines). Past these a component usually has more than one
# responsibility; they are prompts to look, not hard limits.
# Measured on template + script: long <style> blocks inflate line counts
# without adding responsibilities (duplicate CSS is reported on its own).
LOGIC_LINES_WARN = 450
SCRIPT_LINES_WARN = 300
TEMPLATE_LINES_WARN = 250

GENERIC_HANDLER = re.compile(
    r"^(load|fetch|handle|on|toggle|open|close|submit|reset|init|refresh|save|update|show|hide)[A-Z_]?")
ARRAY_OPS = ("filter", "map", "reduce", "sort", "slice", "find", "reverse", "concat")
# Identifiers that look like calls in templates but are not component methods.
TEMPLATE_CALL_IGNORE = {
    "t", "$t", "$emit", "emit", "String", "Number", "Math", "Object", "Array",
    "JSON", "Date", "parseInt", "parseFloat", "isNaN", "Boolean", "encodeURIComponent",
    "toFixed", "toLocaleString", "toUpperCase", "toLowerCase", "trim", "includes",
    "join", "split", "replace", "keys", "values", "entries", "min", "max", "abs",
    "round", "floor", "ceil", "push", "startsWith", "endsWith", "padStart", "charAt",
    "toString", "getTime", "has", "get", "if", "for", "while",
} | set(ARRAY_OPS)


# --------------------------------------------------------------------------- #
# Parsing helpers
# --------------------------------------------------------------------------- #

def _rel(path: Path, root: Path) -> str:
    """Path as the user will type it: relative to cwd if inside it, else to root."""
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(path.relative_to(root))


class Source:
    """File text plus fast offset -> line-number lookup."""

    def __init__(self, path: Path, root: Path):
        self.path = path
        self.rel = _rel(path, root)
        self.text = path.read_text(encoding="utf-8", errors="replace")
        self._nl = [i for i, c in enumerate(self.text) if c == "\n"]

    def line(self, offset: int) -> int:
        return bisect.bisect_left(self._nl, offset) + 1


def sfc_blocks(src: Source):
    """Return {'template'|'script'|'style': [(start, end, attrs)]} content spans.

    The template span runs from the first <template> to the LAST </template>,
    because templates nest (<template v-if>), and a non-greedy match would stop
    at the first inner close tag.
    """
    text = src.text
    blocks = defaultdict(list)
    m = re.search(r"<template(\s[^>]*)?>", text)
    if m:
        end = text.rfind("</template>")
        if end > m.end():
            blocks["template"].append((m.end(), end, m.group(1) or ""))
    for tag in ("script", "style"):
        for bm in re.finditer(rf"<{tag}(\s[^>]*)?>(.*?)</{tag}>", text, re.S):
            blocks[tag].append((bm.start(2), bm.end(2), bm.group(1) or ""))
    return blocks


def span_lines(src: Source, span) -> int:
    start, end, _ = span
    return src.line(end) - src.line(start) + 1 if end > start else 0


def match_brace(text: str, open_idx: int) -> int:
    """Index just past the brace matching text[open_idx] == '{'.

    Skips string and template literals and comments so braces inside them do
    not count. Returns -1 if unbalanced.
    """
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
        elif text.startswith("//", i):
            i = text.find("\n", i)
            if i == -1:
                return -1
        elif text.startswith("/*", i):
            i = text.find("*/", i)
            if i == -1:
                return -1
            i += 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def normalize_js(body: str) -> str:
    """Strip comments and whitespace so trivially reformatted copies compare equal."""
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    return re.sub(r"\s+", "", body)


def short_hash(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:10]


# --------------------------------------------------------------------------- #
# Extraction
# --------------------------------------------------------------------------- #

FUNC_PATTERNS = [
    # const name = (args) => {   /  const name = async (args) => {  / const name = function (
    re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>\s*\{"),
    re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b[^(]*\([^)]*\)\s*\{"),
    # function name(args) {
    re.compile(r"(?<![\w$.])(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*\{"),
]
# Options API methods: `name(args) {` at the start of a line inside methods: {}
OPTIONS_METHOD = re.compile(r"^\s{2,}(?:async\s+)?([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*\{", re.M)
JS_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "return", "data",
               "setup", "mounted", "created", "beforeUnmount", "unmounted", "watch",
               "computed", "methods", "props", "emits", "components"}


def extract_functions(src: Source, script_span):
    """Yield (name, line, normalized_body) for helpers defined in a script block."""
    start, end, _ = script_span
    script = src.text[start:end]
    seen = set()
    for pat in FUNC_PATTERNS:
        for m in pat.finditer(script):
            name = m.group(1)
            brace = m.end() - 1
            close = match_brace(script, brace)
            if close == -1 or (name, m.start()) in seen:
                continue
            seen.add((name, m.start()))
            yield name, src.line(start + m.start()), normalize_js(script[brace:close])
    # Options API: only look inside a methods: { ... } object.
    mm = re.search(r"\bmethods\s*:\s*\{", script)
    if mm:
        mclose = match_brace(script, mm.end() - 1)
        body = script[mm.end():mclose] if mclose != -1 else ""
        for m in OPTIONS_METHOD.finditer(body):
            name = m.group(1)
            if name in JS_KEYWORDS:
                continue
            brace = mm.end() + m.end() - 1
            close = match_brace(script, brace)
            if close == -1:
                continue
            yield name, src.line(start + mm.end() + m.start(1)), normalize_js(script[brace:close])


def api_style(src: Source, blocks) -> str:
    scripts = blocks.get("script", [])
    if any("setup" in attrs for _, _, attrs in scripts):
        return "script-setup"
    text = "".join(src.text[s:e] for s, e, _ in scripts)
    if re.search(r"\bsetup\s*\(", text):
        return "composition"
    if re.search(r"\b(data\s*\(\s*\)|methods\s*:|computed\s*:\s*\{)", text):
        return "options"
    return "none" if not scripts else "unknown"


def css_rules(src: Source, style_span):
    """Yield (selector, line, frozenset_of_declarations) for flat rules.

    @media and other at-rule wrappers are descended into; nested rules inside
    them are reported with the at-rule prefixed to the selector.
    """
    start, end, _ = style_span
    css = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group()), src.text[start:end], flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selector = " ".join(m.group(1).split())
        decls = frozenset(
            " ".join(d.split()).lower()
            for d in m.group(2).split(";")
            if ":" in d and d.strip()
        )
        if selector and decls and not selector.startswith("@"):
            yield selector, src.line(start + m.start(1) + len(m.group(1)) - len(m.group(1).lstrip())), decls


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

class Findings:
    def __init__(self):
        self.items = []

    def add(self, category, severity, check, src, line, title, detail=""):
        self.items.append({
            "category": category,   # performance | reuse | consistency | maintainability
            "severity": severity,   # high | medium | low
            "check": check,
            "file": src.rel if isinstance(src, Source) else src,
            "line": line,
            "title": title,
            "detail": detail,
        })


TAG_RE = re.compile(r"<([A-Za-z][\w.-]*)\b((?:[^<>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)
ATTR_RE = re.compile(r"(?:^|\s)((?::|v-bind:|@|v-on:|v-|#)?[\w.:\-\[\]#@]+)\s*=\s*\"([^\"]*)\"")
INTERP_RE = re.compile(r"\{\{(.*?)\}\}", re.S)
CALL_RE = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
ARRAY_OP_RE = re.compile(r"\.(%s)\s*\(" % "|".join(ARRAY_OPS))


def check_template(src: Source, span, method_names, F: Findings):
    start, end, _ = span
    tpl = src.text[start:end]
    call_sites = defaultdict(list)  # (name, normalized args) -> [line]

    def scan_expr(expr, offset, context, skip_array_ops=False):
        line = src.line(start + offset)
        for cm in CALL_RE.finditer(expr):
            name = cm.group(1)
            if name in TEMPLATE_CALL_IGNORE:
                continue
            call_sites[(name, " ".join(cm.group(2).split()))].append((line, context))
        for am in ([] if skip_array_ops else ARRAY_OP_RE.finditer(expr)):
            op = am.group(1)
            if op in ("sort", "reverse"):
                F.add("performance", "high", "template-mutating-array-op", src, line,
                      f"`.{op}()` in template mutates the array during render",
                      f"`{expr.strip()[:120]}` - sorts/reverses reactive data in place on every "
                      "render, which can trigger extra renders; use a computed over a copy.")
            elif context != "event":
                F.add("performance", "medium", "template-array-op", src, line,
                      f"`.{op}()` evaluated in template ({context})",
                      f"`{expr.strip()[:120]}` - recomputed on every render; a computed "
                      "property caches it until its inputs change.")

    for tm in TAG_RE.finditer(tpl):
        tag, attrs = tm.group(1), tm.group(2)
        if tag.lower() in ("script", "style"):
            continue
        tag_line = src.line(start + tm.start())
        parsed = {a: (v, am.start(2)) for am in ATTR_RE.finditer(attrs) for a, v in [am.groups()]}
        vfor = parsed.get("v-for")
        vfor_has_call = False
        key = parsed.get(":key") or parsed.get("v-bind:key") or parsed.get("key")
        if vfor:
            if not key and tag != "template":
                F.add("performance", "high", "v-for-missing-key", src, tag_line,
                      f"`v-for` on <{tag}> has no `:key`",
                      f"v-for=\"{vfor[0]}\" - without a key Vue patches in place and can "
                      "reuse the wrong DOM/state when the list changes.")
            idx = re.match(r"\s*\(\s*[\w$]+\s*,\s*([\w$]+)\s*(?:,\s*[\w$]+\s*)?\)\s+(?:in|of)\s", vfor[0])
            if idx and key and key[0].strip() == idx.group(1):
                F.add("performance", "medium", "v-for-index-key", src, tag_line,
                      f"`v-for` keyed by index `{idx.group(1)}`",
                      f"v-for=\"{vfor[0]}\" :key=\"{key[0]}\" - index keys break DOM/state "
                      "reuse when items are inserted, removed or reordered; key by a stable id.")
            if "v-if" in parsed:
                F.add("performance", "high", "v-if-with-v-for", src, tag_line,
                      "`v-if` and `v-for` on the same element",
                      "In Vue 3 v-if is evaluated first and cannot see the loop variable; "
                      "filter in a computed or move v-if to a wrapping <template>.")
            src_expr = re.split(r"\s(?:in|of)\s", vfor[0], maxsplit=1)
            vfor_has_call = False
            if len(src_expr) == 2:
                for cm in CALL_RE.finditer(src_expr[1]):
                    if cm.group(1) not in TEMPLATE_CALL_IGNORE:
                        vfor_has_call = True
                        F.add("performance", "medium", "v-for-source-call", src, tag_line,
                              f"`v-for` iterates over a method call `{cm.group(1)}(...)`",
                              f"v-for=\"{vfor[0]}\" - the list is rebuilt on every render; "
                              "expose it as a computed.")
        for aname, (aval, aoff) in parsed.items():
            if aname.startswith(("@", "v-on:")):
                context = "event"
            elif aname.startswith((":", "v-bind:")) or aname in ("v-if", "v-else-if", "v-show", "v-html", "v-text", "v-for"):
                context = "binding"
            else:
                continue
            # A v-for over a method call is already reported above; its trailing
            # .slice()/.filter() is part of the same fix, so don't report it twice.
            scan_expr(aval, tm.start() + len(tag) + 1 + aoff, context,
                      skip_array_ops=(aname == "v-for" and bool(vfor) and vfor_has_call))

    for im in INTERP_RE.finditer(tpl):
        scan_expr(im.group(1), im.start(1), "interpolation")

    # The same render-time call with identical arguments, more than once, is
    # work that a single computed would do once.
    for (name, args), sites in call_sites.items():
        render_sites = [s for s in sites if s[1] != "event"]
        if name in method_names and len(render_sites) >= 2 and args and _args_are_constant(args):
            lines = sorted({l for l, _ in render_sites})
            F.add("performance", "medium", "repeated-template-call", src, lines[0],
                  f"`{name}({args})` called {len(render_sites)}x per render",
                  f"Lines {', '.join(map(str, lines))} - same call with the same constant "
                  "arguments; compute it once (computed or a single derived object).")
    return call_sites


def _args_are_constant(args: str) -> bool:
    """True if every argument is a string/number literal (no loop variables)."""
    parts = [a.strip() for a in args.split(",")]
    return all(re.fullmatch(r"'[^']*'|\"[^\"]*\"|-?\d+(\.\d+)?|true|false|null", p) for p in parts)


def check_script(src: Source, span, is_api_module: bool, F: Findings):
    start, end, _ = span
    script = src.text[start:end]
    for m in re.finditer(r"console\.(log|debug|info)\s*\(", script):
        F.add("maintainability", "low", "console-log", src, src.line(start + m.start()),
              f"`console.{m.group(1)}` left in component",
              "Debug logging runs on every call (sometimes per render) and clutters the console.")
    for m in re.finditer(r"""['"`](https?://[^'"`\s]+)""", script):
        if is_api_module:
            continue
        F.add("consistency", "high", "hardcoded-url", src, src.line(start + m.start()),
              "Hardcoded URL in component", f"`{m.group(1)}` - bypasses the shared API client/base URL.")
    if not is_api_module:
        for m in re.finditer(r"\b(axios\s*\.\s*(get|post|put|patch|delete)|fetch\s*\()", script):
            F.add("consistency", "medium", "direct-http-call", src, src.line(start + m.start()),
                  "HTTP call made directly from component",
                  f"`{m.group(0)}` - put it behind the shared API client so base URL, errors "
                  "and params are handled in one place.")
    for m in re.finditer(r"deep\s*:\s*true", script):
        F.add("performance", "low", "deep-watch", src, src.line(start + m.start()),
              "Deep watcher", "Deep watchers traverse the whole object on every change; "
              "watch the specific fields or a getter instead when possible.")


def check_router(files, root: Path, F: Findings):
    """Flag route components that are imported eagerly instead of lazily."""
    for path in sorted(root.rglob("*.js")) + sorted(root.rglob("*.ts")):
        if "node_modules" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "createRouter" not in text and "routes" not in text:
            continue
        src = Source(path, root)
        eager = {m.group(1): m for m in re.finditer(
            r"^import\s+([A-Za-z_$][\w$]*)\s+from\s+['\"][^'\"]+\.vue['\"]", text, re.M)}
        used = [name for name in eager if re.search(rf"component\s*:\s*{name}\b", text)]
        if len(used) >= 2:
            F.add("performance", "medium", "eager-route-components", src, src.line(eager[used[0]].start()),
                  f"{len(used)} route components imported eagerly",
                  f"{', '.join(used)} - all are in the initial bundle. "
                  "`component: () => import('./views/X.vue')` splits each route into its own chunk.")


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def shared_exports(root: Path):
    """Names exported from composables/ and utils/ (what's already reusable)."""
    out = {}
    for sub in ("composables", "utils", "helpers", "lib"):
        d = root / sub
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.[jt]s")):
            text = path.read_text(encoding="utf-8", errors="replace")
            rel = _rel(path, root)
            for m in re.finditer(r"export\s+(?:async\s+)?(?:function|const|let)\s+([A-Za-z_$][\w$]*)", text):
                out.setdefault(m.group(1), rel)
            # composables commonly return helpers: return { formatX, ... }
            for m in re.finditer(r"return\s*\{([^{}]*)\}", text):
                for name in re.findall(r"([A-Za-z_$][\w$]*)\s*(?:,|$|:)", m.group(1)):
                    out.setdefault(name, rel)
    return out


def scan(root: Path, min_css_files: int):
    F = Findings()
    files = []
    func_index = defaultdict(list)    # name -> [(file, line, hash)]
    css_index = defaultdict(list)     # decl-set -> [(file, line, selector)]
    exports = shared_exports(root)
    styles = defaultdict(list)

    vue_files = sorted(p for p in root.rglob("*.vue") if "node_modules" not in p.parts)
    for path in vue_files:
        src = Source(path, root)
        blocks = sfc_blocks(src)
        style = api_style(src, blocks)
        styles[style].append(src.rel)
        info = {
            "file": src.rel,
            "lines": len(src._nl) + 1,
            "template_lines": sum(span_lines(src, s) for s in blocks.get("template", [])),
            "script_lines": sum(span_lines(src, s) for s in blocks.get("script", [])),
            "style_lines": sum(span_lines(src, s) for s in blocks.get("style", [])),
            "api_style": style,
        }
        files.append(info)

        method_names = set()
        for s in blocks.get("script", []):
            check_script(src, s, False, F)
            for name, line, body in extract_functions(src, s):
                method_names.add(name)
                if len(body) > 20:  # ignore trivial one-liners like () => {}
                    func_index[name].append((src.rel, line, short_hash(body)))
                if name in exports and exports[name] != src.rel:
                    F.add("reuse", "medium", "shadows-shared-helper", src, line,
                          f"Local `{name}` duplicates a shared helper",
                          f"`{exports[name]}` already exports `{name}`; the local copy can drift from it.")
        for s in blocks.get("template", []):
            check_template(src, s, method_names, F)
        for s in blocks.get("style", []):
            for selector, line, decls in css_rules(src, s):
                if len(decls) >= 3:
                    css_index[decls].append((src.rel, line, selector))

        logic = info["template_lines"] + info["script_lines"]
        if (logic > LOGIC_LINES_WARN or info["script_lines"] > SCRIPT_LINES_WARN
                or info["template_lines"] > TEMPLATE_LINES_WARN):
            F.add("maintainability", "medium", "large-component", src, 1,
                  f"Large component ({info['lines']} lines)",
                  f"template {info['template_lines']} / script {info['script_lines']} / "
                  f"style {info['style_lines']} lines - look for sections or logic to extract.")

    # Mixed API styles across the project.
    real = {k: v for k, v in styles.items() if k in ("script-setup", "composition", "options")}
    if len(real) > 1:
        minority = min(real, key=lambda k: len(real[k]))
        for f in real[minority]:
            F.add("consistency", "low", "mixed-api-style", f, 1,
                  f"Uses {minority} API; most components use "
                  f"{max(real, key=lambda k: len(real[k]))}",
                  "Mixed styles make shared composables harder to adopt in these files.")

    # Helpers defined in several components. Names like loadData or handleSubmit
    # are expected in every component and do different work, so for those only
    # identical bodies count; formatters/translators with the same name and
    # different bodies are reported because they usually mean inconsistent output.
    dup_funcs = []
    for name, defs in sorted(func_index.items()):
        files_with = {f for f, _, _ in defs}
        if len(files_with) < 2:
            continue
        hashes = defaultdict(list)
        for f, line, h in defs:
            hashes[h].append(f"{f}:{line}")
        identical = max(len(v) for v in hashes.values())
        if GENERIC_HANDLER.match(name) and identical < 2:
            continue
        dup_funcs.append({
            "name": name,
            "count": len(files_with),
            "identical_copies": identical,
            "variants": len(hashes),
            "locations": [f"{f}:{line}" for f, line, _ in defs],
            "shared_in": exports.get(name),
        })
        sev = "medium" if len(files_with) >= 3 or identical >= 2 else "low"
        first_file, first_line, _ = defs[0]
        F.add("reuse", sev, "duplicate-helper", first_file, first_line,
              f"`{name}` defined in {len(files_with)} files "
              + ("(identical)" if len(hashes) == 1 else f"({len(hashes)} different implementations)"),
              "; ".join(f"{f}:{line}" for f, line, _ in defs)
              + (" - differing implementations usually mean inconsistent output across pages."
                 if len(hashes) > 1 else " - identical copies; extract once."))

    # Identical CSS rule bodies across several files.
    dup_css = []
    for decls, defs in css_index.items():
        files_with = sorted({f for f, _, _ in defs})
        if len(files_with) < min_css_files:
            continue
        dup_css.append({
            "declarations": sorted(decls),
            "files": files_with,
            "locations": [f"{f}:{line} `{sel}`" for f, line, sel in defs],
        })
    dup_css.sort(key=lambda d: (-len(d["files"]), -len(d["declarations"])))
    if dup_css:
        # One summary finding: dozens of per-rule findings would bury everything
        # else. The full list stays in the JSON output under duplicate_css.
        all_files = sorted({f for d in dup_css for f in d["files"]})
        top = []
        for d in dup_css[:10]:
            sels = sorted({loc.split("`")[1] for loc in d["locations"]})
            top.append(f"{'/'.join(sels)} ({len(d['files'])} files)")
        f, line = dup_css[0]["locations"][0].split(" ")[0].rsplit(":", 1)
        F.add("reuse", "medium" if len(dup_css) >= 5 else "low", "duplicate-css", f, int(line),
              f"{len(dup_css)} CSS rule bodies repeated across {len(all_files)} files",
              "Most repeated: " + "; ".join(top)
              + ". Files: " + ", ".join(all_files) + ". Full list in the JSON output (duplicate_css).")

    check_router(files, root, F)

    order = {"high": 0, "medium": 1, "low": 2}
    F.items.sort(key=lambda x: (order[x["severity"]], x["category"], x["file"], x["line"]))
    return {
        "root": str(root),
        "files": sorted(files, key=lambda x: -x["lines"]),
        "api_styles": {k: len(v) for k, v in styles.items()},
        "shared_exports": exports,
        "duplicate_helpers": sorted(dup_funcs, key=lambda d: (-d["count"], d["name"])),
        "duplicate_css": dup_css,
        "findings": F.items,
    }


def to_markdown(r) -> str:
    out = [f"# Vue scan: {r['root']}", ""]
    out.append(f"{len(r['files'])} components; API styles: "
               + ", ".join(f"{k} {v}" for k, v in sorted(r["api_styles"].items())))
    out += ["", "## Largest components", "", "| file | total | template | script | style | API |",
            "|---|---:|---:|---:|---:|---|"]
    for f in r["files"][:8]:
        out.append(f"| {f['file']} | {f['lines']} | {f['template_lines']} | {f['script_lines']} "
                   f"| {f['style_lines']} | {f['api_style']} |")
    if r["shared_exports"]:
        out += ["", "## Already shared (composables/utils)", ""]
        by_file = defaultdict(list)
        for name, f in r["shared_exports"].items():
            by_file[f].append(name)
        for f, names in sorted(by_file.items()):
            out.append(f"- {f}: {', '.join(sorted(names))}")
    counts = defaultdict(int)
    for x in r["findings"]:
        counts[x["severity"]] += 1
    out += ["", f"## Findings ({len(r['findings'])}: high {counts['high']}, "
                f"medium {counts['medium']}, low {counts['low']})",
            "", "Heuristic leads - confirm each against the code before recommending it.", ""]
    for x in r["findings"]:
        out.append(f"- **[{x['severity']}/{x['category']}]** `{x['file']}:{x['line']}` "
                   f"{x['title']} ({x['check']})")
        if x["detail"]:
            out.append(f"  - {x['detail']}")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", nargs="?", default="client/src", help="directory holding .vue files")
    ap.add_argument("--json", help="also write the full result as JSON to this path")
    ap.add_argument("--min-css-files", type=int, default=3,
                    help="report a CSS rule body only when it appears in at least this many files")
    args = ap.parse_args()
    root = Path(args.src).resolve()
    if not root.is_dir():
        sys.exit(f"not a directory: {root}")
    result = scan(root, args.min_css_files)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2))
    sys.stdout.write(to_markdown(result))


if __name__ == "__main__":
    main()
