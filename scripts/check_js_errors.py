#!/usr/bin/env python3
"""
Count uncaught JavaScript errors on each report page with headless Chrome. Works on macOS, Windows and Linux.

Chrome's console log capture (--enable-logging=stderr) does not work on Windows, so this injects a small
error trap into each page instead. The trap records window 'error' and 'unhandledrejection' events and
writes them to an attribute on <html>, which is read back from --dump-dom.

The trap is written into reports/<page>.html in place, because stock_chart.html calls replaceState with its
own file name and fails under any other name. The original bytes are restored in a finally block and checked
by hash afterwards. A probe page that throws on purpose runs first to prove the trap works.

Usage:
    python3 scripts/check_js_errors.py                      # all 8 pages
    python3 scripts/check_js_errors.py --screenshots shots  # also save a 1440x2400 PNG of each page
    python3 scripts/check_js_errors.py --chrome "C:/Program Files/Google/Chrome/Application/chrome.exe"

Exit code is 0 only when the probe is caught and every page has 0 errors.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[1]
PAGES = ["portfolio_master", "portfolio_review", "portfolio_recovery", "portfolio_dip_sim",
         "trades_ledger", "stock_chart", "watchlist", "advisor"]
TRAP_ATTR = "data-js-errors"
TRAP = ("<script>window.__jsErrs=[];"
        "window.addEventListener('error',function(e){__jsErrs.push(String(e.message))});"
        "window.addEventListener('unhandledrejection',function(e){__jsErrs.push('rejection: '+String(e.reason))});"
        "setTimeout(function(){document.documentElement.setAttribute('" + TRAP_ATTR + "',"
        "JSON.stringify(__jsErrs))},6000);</script>")
CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]


def find_chrome(explicit: Optional[str] = None) -> str:
    for path in [explicit, os.environ.get("CHROME")] + CHROME_CANDIDATES:
        if path and Path(path).is_file():
            return path
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise SystemExit("Chrome not found. Pass --chrome PATH or set CHROME.")


def inject_trap(html: str) -> str:
    """Insert the trap as the first thing in <head> so it sees errors from every later script."""
    new, n = re.subn(r"<head[^>]*>", lambda m: m.group(0) + TRAP, html, count=1, flags=re.IGNORECASE)
    return new if n else TRAP + html


def read_trap(dom: str) -> Optional[List[str]]:
    """Errors recorded by the trap, or None when the trap never ran."""
    m = re.search(TRAP_ATTR + r'="([^"]*)"', dom)
    if not m:
        return None
    raw = m.group(1).replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return json.loads(raw)


def _chrome(chrome: str, url: str, extra: List[str]) -> str:
    profile = tempfile.mkdtemp(prefix="jscheck_")
    try:
        return subprocess.run(
            [chrome, "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
             "--allow-file-access-from-files", "--virtual-time-budget=9000", *extra, url],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180).stdout
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def check_file(chrome: str, page: Path) -> Optional[List[str]]:
    """Trap page in place, dump its DOM, then restore the original bytes."""
    original = page.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    try:
        page.write_text(inject_trap(original.decode("utf-8")), encoding="utf-8")
        dom = _chrome(chrome, page.as_uri(), ["--dump-dom"])
    finally:
        page.write_bytes(original)
    if hashlib.sha256(page.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"{page} was not restored to its original bytes.")
    return read_trap(dom)


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Count uncaught JS errors on the report pages.")
    parser.add_argument("--chrome", help="path to Chrome or Edge")
    parser.add_argument("--reports", default=str(ROOT / "reports"), help="folder with the report pages")
    parser.add_argument("--screenshots", help="folder to save one PNG per page (1440x2400)")
    parser.add_argument("pages", nargs="*", default=PAGES, help="page names without .html")
    args = parser.parse_args(argv)
    chrome = find_chrome(args.chrome)
    reports = Path(args.reports).resolve()

    failed = False
    with tempfile.TemporaryDirectory(prefix="jsprobe_") as tmp:
        probe = Path(tmp) / "probe.html"
        probe.write_text("<html><head></head><body><script>throw new Error('probe')</script></body></html>",
                         encoding="utf-8")
        probe_errs = check_file(chrome, probe)
    if not probe_errs:
        print("probe: trap did not catch the deliberate error, so the results below cannot be trusted.")
        failed = True
    else:
        print(f"probe: caught {len(probe_errs)} deliberate error (trap works).")

    shots = Path(args.screenshots).resolve() if args.screenshots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    for name in args.pages:
        page = reports / f"{name}.html"
        if not page.is_file():
            print(f"{name}: missing {page}")
            failed = True
            continue
        errs = check_file(chrome, page)
        if errs is None:
            print(f"{name}: js_errors=TRAP-NOT-RUN")
            failed = True
        else:
            print(f"{name}: js_errors={len(errs)}" + (f"  {errs[:3]}" if errs else ""))
            failed = failed or bool(errs)
        if shots:
            _chrome(chrome, page.as_uri(), ["--window-size=1440,2400", f"--screenshot={shots / (name + '.png')}"])
    if shots:
        print(f"screenshots: {shots}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
