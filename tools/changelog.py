#!/usr/bin/env python3
"""A release's change notes, from CHANGELOG.md, for the top of its GitHub release.

    python tools/changelog.py 1.4.0            # "## Title" and its New / Improved / Fixed lists
    python tools/changelog.py 1.4.0 --release  # then .github/release-notes.md: the whole release text

CHANGELOG.md has a part for each release, newest first:

    ## v1.4.0: A new library
    ### New
    - ...

This prints that part with the heading as "## A new library", which is how
Retro Pocket's Patch Notes page (patch_notes.py) finds a release's title and
lists. Exits 1, saying why, if the version has no part or the part has no
changes: a release isn't published without its notes.
"""
import argparse
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / 'CHANGELOG.md'
HEADING = re.compile(r'^## (v\d+\.\d+\.\d+|Unreleased)(?::\s*(.*?))?\s*$')


def parts(text):
    """{'v1.2.3' or 'Unreleased': (title, lines under the heading)}, in the file's order."""
    found, current = {}, None
    for line in text.replace('\r\n', '\n').split('\n'):
        heading = HEADING.match(line)
        if heading:
            if heading.group(1) in found:
                raise ValueError(f'CHANGELOG.md has two parts for {heading.group(1)}')
            current = heading.group(1)
            found[current] = ((heading.group(2) or '').strip(), [])
        elif line.startswith('## '):
            raise ValueError(f'CHANGELOG.md: "{line}" should look like "## v1.2.3: Title"')
        elif current is not None:
            found[current][1].append(line)
    return found


def section(text, version):
    """The release notes for ``version`` (1.2.3 or v1.2.3); ValueError if CHANGELOG.md has none."""
    tag = version if version.startswith('v') else f'v{version}'
    found = parts(text)
    if tag not in found:
        raise ValueError(f'CHANGELOG.md has no part for {tag}: add "## {tag}: Title" with its changes '
                         '(or rename "## Unreleased")')
    title, lines = found[tag]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    while lines and not lines[0].strip():
        lines = lines[1:]
    if not any(re.match(r'\s*[-*+]\s+\S', line) for line in lines):
        raise ValueError(f'CHANGELOG.md lists no changes for {tag}')
    return '\n'.join(([f'## {title}'] if title else []) + lines) + '\n'


TEMPLATE = ROOT / '.github' / 'release-notes.md'
# @NAME_VERSION@ in the template: the version requirements.txt pins for that package (what the builds carry),
# or for a package and a system, where that system's version differs (bundle.pinned).
PLACEHOLDERS = {'PYGAME': 'pygame-ce', 'PYWEBVIEW': 'pywebview', 'PYTHONNET': 'pythonnet', 'PYOBJC': 'pyobjc-core',
                'CRYPTOGRAPHY': 'cryptography',
                'INTELCRYPTOGRAPHY': ('cryptography', {'sys_platform': 'darwin', 'platform_machine': 'x86_64'})}


def release_notes(version, changelog_text, template_text):
    """A GitHub release's notes: its changes, then the template (downloads, included software)."""
    import bundle

    def pinned(match):
        if match.group(1) not in PLACEHOLDERS:
            raise ValueError(f'.github/release-notes.md: unknown placeholder {match.group(0)}')
        package = PLACEHOLDERS[match.group(1)]
        return bundle.pinned(*((package,) if isinstance(package, str) else package))
    body = re.sub(r'@([A-Z]+)_VERSION@', pinned, template_text)
    # The source the Intel Mac app's ParaLLEl N64 is built from (install_emulators.py), as its licence asks.
    import install_emulators
    body = body.replace('@PARALLEL_N64_COMMIT@', install_emulators.PARALLEL_N64_COMMIT)
    left = re.search(r'@[A-Z_]+@', body)
    if left:
        raise ValueError(f'.github/release-notes.md: unfilled placeholder {left.group(0)}')
    return section(changelog_text, version) + '\n' + body


def main(argv=None):
    parser = argparse.ArgumentParser(description='Print a release\'s notes from CHANGELOG.md.')
    parser.add_argument('version', help='such as 1.4.0')
    parser.add_argument('--release', action='store_true',
                        help='the whole GitHub release text: the changes, then .github/release-notes.md')
    args = parser.parse_args(argv)
    try:
        text = CHANGELOG.read_text(encoding='utf-8')
        if args.release:
            notes = release_notes(args.version, text, TEMPLATE.read_text(encoding='utf-8'))
        else:
            notes = section(text, args.version)
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stdout.write(notes)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
