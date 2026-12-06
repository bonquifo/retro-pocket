"""The Patch Notes page's releases: read from the repository's GitHub releases, newest first.

Each release's notes start with what CHANGELOG.md says about that version
(the release workflow copies it in):

    ## Play together online
    ### New
    - Host a room and send friends the invite code.
    ### Improved
    - ...
    ### Fixed
    - ...

The ``##`` heading is the release's title on the page; the ``### New``,
``### Improved`` and ``### Fixed`` lists are its changes. Anything else in the
notes (downloads, included software) isn't shown. The last list fetched is
kept in the data directory, so the page has something to show offline.
"""
import json
from pathlib import Path
import re
import sys
import threading
import time

import savestates
import updater

KINDS = ('New', 'Improved', 'Fixed')
CACHE = 'releases.json'
REFRESH_EVERY = 3600  # Seconds before a page visit asks GitHub again
RETRY_AFTER = 60  # Seconds before GitHub is asked again after it couldn't be reached (Try again asks at once)
_HEADING = re.compile(r'^(#{1,6})\s+(.*?)\s*#*\s*$')
_BULLET = re.compile(r'^\s*[-*+]\s+(.*\S)\s*$')
_INLINE = [(re.compile(r'\*\*(.+?)\*\*'), r'\1'), (re.compile(r'__(.+?)__'), r'\1'),
           (re.compile(r'`([^`]+)`'), r'\1'), (re.compile(r'\[([^\]]+)\]\([^)]*\)'), r'\1')]


def plain(text):
    """Markdown emphasis, code and links as plain words (the page shows text, never HTML)."""
    for pattern, replacement in _INLINE:
        text = pattern.sub(replacement, text)
    return text.strip()


def parse_notes(body):
    """(title or None, {'New': [...], 'Improved': [...], 'Fixed': [...]}) from a release's notes."""
    notes = {kind: [] for kind in KINDS}
    title, section, seen = None, None, False
    for line in (body or '').replace('\r\n', '\n').split('\n'):
        heading = _HEADING.match(line)
        if heading:
            level, text = len(heading.group(1)), plain(heading.group(2))
            kind = next((k for k in KINDS if text.lower() == k.lower()), None)
            if kind is not None:
                section, seen = kind, True
            else:
                section = None
                if level == 2 and not seen:
                    title = text  # The last ## before the lists names the release
            continue
        bullet = _BULLET.match(line)
        if section is not None and bullet:
            notes[section].append(plain(bullet.group(1)))
        elif section is not None and line.startswith(('  ', '\t')) and line.strip() and notes[section]:
            notes[section][-1] += ' ' + plain(line)  # A bullet that wraps onto the next line
    return (title if seen else None), notes  # Without the lists, a ## is some other heading


def from_github(data):
    """The page's releases from GitHub's list: published, plain versions only, newest first."""
    releases = []
    for item in data if isinstance(data, list) else ():
        if not isinstance(item, dict) or item.get('draft') or item.get('prerelease'):
            continue
        tag = str(item.get('tag_name') or '')
        version = updater.parse_version(tag)
        if version is None or version[3]:
            continue
        title, notes = parse_notes(item.get('body') or '')
        name = str(item.get('name') or '').strip()
        published = str(item.get('published_at') or item.get('created_at') or '')
        releases.append({
            'version': f'v{version[0]}.{version[1]}.{version[2]}',
            'date': published[:10] if re.fullmatch(r'\d{4}-\d{2}-\d{2}', published[:10]) else None,
            # The moment, in UTC: the page shows the day it was where the player is
            'published': published if re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', published) else None,
            'name': title or name or tag,
            'notes': notes,
            'url': str(item.get('html_url') or ''),
            '_order': version,
        })
    releases.sort(key=lambda release: release['_order'], reverse=True)
    for release in releases:
        del release['_order']
    return releases


def fetch(repository, timeout=20):
    """Ask GitHub for the repository's releases."""
    with updater._open(f'https://api.github.com/repos/{repository}/releases?per_page=50', timeout) as response:
        return from_github(json.loads(response.read(8 * 1024 * 1024).decode('utf-8')))


class Releases:
    """The releases for the Patch Notes page: the kept copy at once, refreshed from GitHub in the background."""

    def __init__(self, data_dir, repository, *, enabled=True, fetcher=fetch, clock=time.time):
        self.path = Path(data_dir) / CACHE if data_dir is not None else None
        self.repository = repository
        self.enabled = enabled
        self._fetch = fetcher
        self._clock = clock
        self._lock = threading.Lock()
        self._thread = None
        self.releases, self.checked, self.error = self._load()
        self.failed = None  # When GitHub last couldn't be reached
        self.busy = False

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if data.get('repository') == self.repository and isinstance(data.get('releases'), list):
                return data['releases'], float(data.get('checked', 0)), ''
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        return [], 0.0, ''

    def _save(self):
        if self.path is None:
            return
        try:
            savestates.write_json(self.path, {'repository': self.repository, 'checked': self.checked,
                                              'releases': self.releases})
        except OSError:
            pass  # Only a convenience for the next time offline

    def refresh(self, force=False):
        """Ask GitHub again in the background (unless it was asked recently)."""
        with self._lock:
            if not self.enabled or self.busy:
                return
            now = self._clock()
            if not force and (0 <= now - self.checked < REFRESH_EVERY
                              or (self.failed is not None and 0 <= now - self.failed < RETRY_AFTER)):
                return
            self.busy = True
        self._thread = threading.Thread(target=self._run, name='patch-notes', daemon=True)
        self._thread.start()

    def _run(self):
        try:
            releases = self._fetch(self.repository)
            with self._lock:
                self.releases, self.checked, self.error, self.failed = releases, self._clock(), '', None
            self._save()
        except Exception as exc:  # Offline or GitHub unreachable: keep what we have
            with self._lock:
                self.error, self.failed = "Couldn't reach GitHub for the latest notes.", self._clock()
            print(f'Patch notes: {exc}', file=sys.stderr)
        finally:
            with self._lock:
                self.busy = False

    def snapshot(self):
        with self._lock:
            return {'releases': list(self.releases), 'busy': self.busy, 'error': self.error,
                    'checked': self.checked}
