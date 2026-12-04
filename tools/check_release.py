#!/usr/bin/env python3
"""Check publication files without printing matched credentials or source text."""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT_FILES = {"README.md", "LICENSE", ".gitignore", ".gitattributes", "requirements.txt", "requirements-hybrid.txt", "tabclinic_app.py", "package.json", "package-lock.json"}
DIRECTORIES = {"tabclinic", "tabclinic_static", "tests", "tools", ".github"}
SUFFIXES = {".py", ".js", ".cjs", ".css", ".html", ".yml", ".yaml"}
DEMO_MEDIA = {
    "docs/demo/upload.png", "docs/demo/first-assessment.png",
    "docs/demo/detection-contributions.png", "docs/demo/decision-path.png",
    "docs/demo/tabclinic-walkthrough.mp4",
}
PATTERNS = [
    ("provider credential", re.compile(r"\bsk[-_][A-Za-z0-9_-]{20,}")),
    ("GitHub credential", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("AWS credential", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("literal authorization credential", re.compile(r"Bearer\s+[A-Za-z0-9_-]{24,}")),
    ("private workstation path", re.compile(r"/(?:Users|home|data1)/[A-Za-z0-9_.-]+/")),
]


def inspect(root, names):
    findings = []
    for name in sorted(names):
        path = Path(name)
        media = name in DEMO_MEDIA
        if not media and name not in ROOT_FILES and not (path.parts[0] in DIRECTORIES and path.suffix in SUFFIXES):
            findings.append((name, "file is outside the publication allowlist"))
            continue
        full = root / path
        if not full.is_file() or full.is_symlink():
            findings.append((name, "not a regular publication file"))
            continue
        if full.stat().st_size > (10_000_000 if path.suffix == ".mp4" else 1_000_000):
            findings.append((name, "unexpectedly large publication file"))
            continue
        if media:
            data = full.read_bytes()
            valid = data.startswith(b"\x89PNG\r\n\x1a\n") if path.suffix == ".png" else data[4:8] == b"ftyp"
            if not valid:
                findings.append((name, "unexpected media format"))
                continue
            text = data.decode("latin-1")
        else:
            text = full.read_text(encoding="utf-8")
        for label, pattern in PATTERNS:
            if pattern.search(text):
                findings.append((name, label))
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--staged", action="store_true", help="Check the staged tree rather than current publication files")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.staged:
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
        names = [n for n in names if n]
    else:
        names = [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()
                 and ".git" not in p.relative_to(root).parts and "__pycache__" not in p.parts]
    findings = inspect(root, names)
    if findings:
        for name, issue in findings:
            print(f"{name}: {issue}", file=sys.stderr)
        return 1
    print(f"Publication check passed: {len(names)} allowlisted files; no matching secret or workstation-path patterns.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
