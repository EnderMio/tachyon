#!/usr/bin/env python3

import pathlib
import re
import sys


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
EXCLUDED_PARTS = {
    '.git',
    'build',
    '.deps',
    '.tachyon-validation',
    '.sisyphus',
    '.worktrees',
    'tmp',
    '.cache',
}
LINK_RE = re.compile(r'\[[^\]]+\]\(([^)]+)\)')


def main() -> int:
    bad_absolute = []
    missing = []

    for path in REPO_ROOT.rglob('*.md'):
        rel = path.relative_to(REPO_ROOT)
        if any(part in EXCLUDED_PARTS for part in rel.parts):
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if '/home/ender/Workspace/Tachyon' in text:
            bad_absolute.append(rel)
        for target in LINK_RE.findall(text):
            if '://' in target or target.startswith('#') or target.startswith('mailto:'):
                continue
            normalized = target.split('#', 1)[0]
            if not normalized:
                continue
            if normalized.startswith('/'):
                candidate = (REPO_ROOT / normalized.lstrip('/')).resolve()
            else:
                candidate = (path.parent / normalized).resolve()
            if not candidate.exists():
                missing.append((rel, target))

    if bad_absolute:
        print('Markdown files contain machine-local absolute paths:', file=sys.stderr)
        for rel in bad_absolute:
            print(f'  {rel}', file=sys.stderr)
        return 1

    if missing:
        print('Markdown files contain missing relative links:', file=sys.stderr)
        for rel, target in missing:
            print(f'  {rel} -> {target}', file=sys.stderr)
        return 1

    print('Markdown link check OK')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
