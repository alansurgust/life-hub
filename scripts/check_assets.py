"""Static asset, PWA precache, typography, CSS, and async DB safety checks for Life Hub OS."""

from __future__ import annotations

import ast
import json
import pathlib
import re
import subprocess
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent


def check_version_alignment(version: str, index_html: str, sw_js: str) -> list[str]:
    errs: list[str] = []
    expected_sw = f"SW_VERSION = 'lifehub-v{version}'"
    if expected_sw not in sw_js:
        errs.append(f"static/sw.js missing {expected_sw}")
    if f"/static/css/style.css?v={version}" not in index_html:
        errs.append(f"static/index.html missing style.css?v={version}")
    return errs


def check_js_coverage(js_files: list[pathlib.Path], index_html: str, sw_js: str, version: str) -> list[str]:
    errs: list[str] = []
    for f in js_files:
        ref = f"/static/js/{f.name}?v={version}"
        if ref not in sw_js:
            errs.append(f"static/sw.js SHELL_ASSETS missing {ref}")
        if ref not in index_html:
            errs.append(f"static/index.html missing script {ref}")
    return errs


def check_css_braces(css_txt: str) -> list[str]:
    # Strip /* ... */ comments before counting
    cleaned = re.sub(r"/\*.*?\*/", "", css_txt, flags=re.S)
    opens = cleaned.count("{")
    closes = cleaned.count("}")
    if opens != closes:
        return [f"static/css/style.css unbalanced braces: {{={opens} vs }}={closes}"]
    return []


def check_sub_11px(static_root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    pat = re.compile(r"text-\[(?:8|9|10)px\]")
    targets = [static_root / "index.html", *sorted((static_root / "js").glob("*.js"))]
    for p in targets:
        hits = pat.findall(p.read_text(encoding="utf-8"))
        if hits:
            errs.append(f"{p.relative_to(ROOT)} has {len(hits)} sub-11px class(es): {sorted(set(hits))}")

    css_path = static_root / "css" / "style.css"
    if css_path.exists():
        css_no_comments = re.sub(r"/\*.*?\*/", "", css_path.read_text(encoding="utf-8"), flags=re.S)
        px_pat = re.compile(r"font-size\s*:\s*(\d+(?:\.\d+)?)px\b", re.I)
        rem_pat = re.compile(r"font-size\s*:\s*(\d*(?:\.\d+)?)rem\b", re.I)
        bad_css: list[str] = []
        for m in px_pat.finditer(css_no_comments):
            if float(m.group(1)) < 11.0:
                bad_css.append(f"{m.group(1)}px")
        for m in rem_pat.finditer(css_no_comments):
            if float(m.group(1)) * 16.0 < 10.99:
                bad_css.append(f"{m.group(1)}rem")
        if bad_css:
            errs.append(f"{css_path.relative_to(ROOT)} has {len(bad_css)} sub-11px font-size declaration(s): {sorted(set(bad_css))}")
    return errs


def check_no_sync_db_in_async(app_root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    for path in sorted(app_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
        for child in ast.walk(tree):
            if not isinstance(child, ast.AsyncFunctionDef):
                continue
            stack = list(child.body)
            while stack:
                n = stack.pop()
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                if isinstance(n, ast.Call):
                    fn = n.func
                    if (isinstance(fn, ast.Name) and fn.id == "get_db_connection") or (
                        isinstance(fn, ast.Attribute) and fn.attr == "get_db_connection"
                    ):
                        errs.append(f"{path.relative_to(ROOT)}:{n.lineno} direct get_db_connection() inside async def {child.name}")
                stack.extend(ast.iter_child_nodes(n))
    return errs


def check_node_syntax(js_files: list[pathlib.Path], sw_path: pathlib.Path) -> list[str]:
    errs: list[str] = []
    for f in [*js_files, sw_path]:
        res = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        if res.returncode != 0:
            errs.append(f"node --check failed for {f.relative_to(ROOT)}: {res.stderr.strip()}")
    return errs


def check_manifest_assets(static_root: pathlib.Path) -> list[str]:
    errs: list[str] = []
    manifest_path = static_root / "manifest.json"
    if not manifest_path.exists():
        return ["static/manifest.json missing"]
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return [f"static/manifest.json invalid JSON: {exc}"]
    for icon in data.get("icons") or []:
        raw_src = str(icon.get("src") or "").split("?", 1)[0].lstrip("/")
        if raw_src and not (ROOT / raw_src).exists():
            errs.append(f"static/manifest.json icon missing on disk: {raw_src}")
    return errs


def check_static_files_exist(sw_js: str) -> list[str]:
    errs: list[str] = []
    for m in re.finditer(r"['\"](/static/[^'\"?]+)(?:\?[^'\"]*)?['\"]", sw_js):
        rel = m.group(1).lstrip("/")
        if not (ROOT / rel).exists():
            errs.append(f"static/sw.js references missing file on disk: {rel}")
    return errs


def check_unique_dom_ids(index_html: str) -> list[str]:
    ids = re.findall(r'\bid="([^"]+)"', index_html)
    dups = sorted(k for k, v in Counter(ids).items() if v > 1)
    if dups:
        return [f"static/index.html has duplicate DOM id(s): {dups}"]
    return []


def main() -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    index_html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    sw_path = ROOT / "static" / "sw.js"
    sw_js = sw_path.read_text(encoding="utf-8")
    css_txt = (ROOT / "static" / "css" / "style.css").read_text(encoding="utf-8")
    js_files = sorted((ROOT / "static" / "js").glob("*.js"))

    errors: list[str] = []
    errors.extend(check_version_alignment(version, index_html, sw_js))
    errors.extend(check_js_coverage(js_files, index_html, sw_js, version))
    errors.extend(check_css_braces(css_txt))
    errors.extend(check_sub_11px(ROOT / "static"))
    errors.extend(check_no_sync_db_in_async(ROOT / "app"))
    errors.extend(check_node_syntax(js_files, sw_path))
    errors.extend(check_manifest_assets(ROOT / "static"))
    errors.extend(check_static_files_exist(sw_js))
    errors.extend(check_unique_dom_ids(index_html))

    if errors:
        print(f"check_assets FAILED ({len(errors)} error(s)):")
        for e in errors:
            print("  -", e)
        return 1

    print(f"check_assets OK (version={version}, js_files={len(js_files)}, 0 errors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
