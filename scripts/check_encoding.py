"""Verify .bat files comply with: pure ASCII + CRLF + UTF-8 BOM.

Run automatically by install.bat after pip install.
Can also be run manually: python scripts\\check_encoding.py
Exit code 0 = all good, 1 = at least one .bat file fails.

Also re-encodes any non-conforming .bat file in place when run with
--fix (writes CRLF + BOM; strips non-ASCII bytes by refusing to fix
files that contain them, since these should be edited by hand).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BOM = b"\xef\xbb\xbf"
CR = 0x0D
LF = 0x0A


def _check_one(path: Path) -> list[str]:
    errors: list[str] = []
    data = path.read_bytes()
    if not data.startswith(BOM):
        errors.append("missing UTF-8 BOM")
    body = data[len(BOM):] if data.startswith(BOM) else data
    if not body:
        errors.append("empty file")
        return errors

    has_crlf = CR in body
    has_lf_only = (LF in body) and not has_crlf
    mixed = has_crlf and any(
        body[i] == LF and (i == 0 or body[i - 1] != CR)
        for i in range(len(body))
        if body[i] == LF
    )

    if has_lf_only:
        errors.append("LF-only line endings (need CRLF)")
    if mixed:
        errors.append("mixed CRLF/LF line endings")

    non_ascii_idx = next((i for i, b in enumerate(body) if b >= 0x80), -1)
    if non_ascii_idx >= 0:
        line_no = body.count(b"\n", 0, non_ascii_idx) + 1
        errors.append(f"non-ASCII byte at line ~{line_no}")
    return errors


def _fix_one(path: Path) -> tuple[bool, str]:
    data = path.read_bytes()
    had_bom = data.startswith(BOM)
    body = data[len(BOM):] if had_bom else data
    if any(b >= 0x80 for b in body):
        return False, "refusing to fix: file contains non-ASCII bytes (edit by hand)"
    body = body.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    body = body.replace(b"\n", b"\r\n")
    path.write_bytes(BOM + body)
    return True, "rewrote with UTF-8 BOM + CRLF"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true",
                    help="rewrite non-conforming .bat files in place")
    ap.add_argument("--quiet", action="store_true",
                    help="only print failures")
    args = ap.parse_args()

    bat_files = sorted(ROOT.rglob("*.bat"))
    if not bat_files:
        print("[check_encoding] no .bat files found.")
        return 0

    failures = 0
    for path in bat_files:
        errors = _check_one(path)
        if errors:
            if args.fix:
                ok, msg = _fix_one(path)
                if ok:
                    errs2 = _check_one(path)
                    if not errs2:
                        print(f"[check_encoding] FIXED {path.relative_to(ROOT)}: {msg}")
                        continue
                    errors = errs2
                else:
                    errors.append(msg)
            failures += 1
            print(f"[check_encoding] FAIL  {path.relative_to(ROOT)}: "
                  + "; ".join(errors))
        elif not args.quiet:
            print(f"[check_encoding] OK    {path.relative_to(ROOT)}")

    if failures:
        print(f"[check_encoding] {failures} file(s) failed.", file=sys.stderr)
        return 1
    print("[check_encoding] all .bat files comply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())