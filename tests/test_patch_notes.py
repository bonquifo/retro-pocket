"""The Patch Notes page's releases (patch_notes.py): read from GitHub's releases, kept for offline use."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import patch_notes

NOTES = """## Play together online
Some words about the release that the page doesn't show.

### New
- Host a room and send friends the **invite code**.
- Join with a `code` from a friend, or pick a room
  from the list.

### Improved
* Faster [start-up](https://example.invalid/start).

### Fixed
+ The Mac app updates itself again.

## Downloads
- Retro-Pocket-Windows.zip
"""


def release(tag, body='', **changes):
    item = {'tag_name': tag, 'name': f'Retro Pocket {tag}', 'body': body, 'draft': False, 'prerelease': False,
            'published_at': '2026-11-30T12:00:00Z', 'html_url': f'https://github.com/x/y/releases/tag/{tag}'}
    item.update(changes)
    return item


class ParseTest(unittest.TestCase):
    def test_title_and_the_three_lists(self):
        title, notes = patch_notes.parse_notes(NOTES)
        self.assertEqual(title, 'Play together online')
        self.assertEqual(notes, {
            'New': ['Host a room and send friends the invite code.',
                    'Join with a code from a friend, or pick a room from the list.'],
            'Improved': ['Faster start-up.'],
            'Fixed': ['The Mac app updates itself again.'],
        })

    def test_notes_without_the_lists_have_no_title(self):
        title, notes = patch_notes.parse_notes('## Downloads\n- Retro-Pocket-Windows.zip\n')
        self.assertIsNone(title)
        self.assertEqual(notes, {'New': [], 'Improved': [], 'Fixed': []})
        self.assertEqual(patch_notes.parse_notes(None), (None, {'New': [], 'Improved': [], 'Fixed': []}))

    def test_windows_line_endings_and_heading_case(self):
        title, notes = patch_notes.parse_notes('## Small fixes\r\n### fixed ###\r\n- One\r\n')
        self.assertEqual((title, notes['Fixed']), ('Small fixes', ['One']))

    def test_the_page_gets_plain_words(self):
        self.assertEqual(patch_notes.plain('**Bold**, __also__, `code` and [a link](https://x)'),
                         'Bold, also, code and a link')
        _, notes = patch_notes.parse_notes('### New\n- <b>not html</b>\n')
        self.assertEqual(notes['New'], ['<b>not html</b>'])  # Shown as text by the page, never as HTML


class FromGitHubTest(unittest.TestCase):
    def test_published_versions_newest_first(self):
        data = [release('v1.2.0', NOTES), release('v1.10.0'), release('v1.3.0', draft=True),
                release('v1.4.0', prerelease=True), release('v1.5.0-2-gabcdef0'), release('nightly'),
                release('v1.0.0', published_at=None, created_at='2026-01-02T00:00:00Z'), 'junk', None]
        releases = patch_notes.from_github(data)
        self.assertEqual([r['version'] for r in releases], ['v1.10.0', 'v1.2.0', 'v1.0.0'])
        newest, middle, oldest = releases
        self.assertEqual(middle['name'], 'Play together online')  # The notes' own title first
        self.assertEqual(newest['name'], 'Retro Pocket v1.10.0')  # Then the release's name
        self.assertEqual(newest['notes'], {'New': [], 'Improved': [], 'Fixed': []})
        self.assertEqual((middle['date'], oldest['date']), ('2026-11-30', '2026-01-02'))
        self.assertEqual((middle['published'], oldest['published']), ('2026-11-30T12:00:00Z', '2026-01-02T00:00:00Z'))
        self.assertEqual(middle['url'], 'https://github.com/x/y/releases/tag/v1.2.0')

    def test_odd_dates_and_names(self):
        item = release('1.1.0', name='', published_at='yesterday')
        [found] = patch_notes.from_github([item])
        self.assertEqual((found['version'], found['name'], found['date'], found['published']),
                         ('v1.1.0', '1.1.0', None, None))
        self.assertEqual(patch_notes.from_github({'message': 'Not Found'}), [])


class ReleasesTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = [1_000_000.0]
        self.calls = []
        self.answer = [{'version': 'v1.0.0', 'name': 'First', 'date': None, 'url': '', 'notes': {}}]
        self.fail = False
        self.enterContext(patch('patch_notes.print', create=True))  # A failed fetch is logged; not here

    def fetch(self, repository):
        self.calls.append(repository)
        if self.fail:
            raise OSError('offline')
        return self.answer

    def releases(self, repository='x/y', enabled=True):
        return patch_notes.Releases(self.root, repository, enabled=enabled, fetcher=self.fetch,
                                    clock=lambda: self.now[0])

    def settle(self, releases):
        deadline = time.monotonic() + 10
        while releases.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(releases.busy)
        return releases.snapshot()

    def test_fetches_once_an_hour_and_keeps_a_copy_for_offline(self):
        releases = self.releases()
        self.assertEqual(releases.snapshot()['releases'], [])
        releases.refresh()
        self.assertEqual(self.settle(releases)['releases'], self.answer)
        releases.refresh()
        self.assertEqual(len(self.calls), 1)  # Asked recently
        self.now[0] += patch_notes.REFRESH_EVERY
        releases.refresh()
        self.settle(releases)
        self.assertEqual(len(self.calls), 2)
        saved = json.loads((self.root / patch_notes.CACHE).read_text())
        self.assertEqual((saved['repository'], saved['releases']), ('x/y', self.answer))
        self.assertEqual(self.releases().snapshot()['releases'], self.answer)  # The next start, offline
        self.assertEqual(self.releases('someone/else').snapshot()['releases'], [])  # Another repository's

    def test_github_down_waits_a_minute_but_try_again_asks_at_once(self):
        self.fail = True
        releases = self.releases()
        releases.refresh()
        snapshot = self.settle(releases)
        self.assertEqual(snapshot['error'], "Couldn't reach GitHub for the latest notes.")
        releases.refresh()
        self.now[0] += patch_notes.RETRY_AFTER - 1
        releases.refresh()
        self.assertEqual(len(self.calls), 1)  # Not every poll of the page
        releases.refresh(force=True)  # Try again
        self.settle(releases)
        self.assertEqual(len(self.calls), 2)
        self.fail = False
        self.now[0] += patch_notes.RETRY_AFTER
        releases.refresh()
        snapshot = self.settle(releases)
        self.assertEqual((snapshot['error'], snapshot['releases']), ('', self.answer))
        self.assertIsNone(releases.failed)

    def test_failure_keeps_the_releases_it_had(self):
        releases = self.releases()
        releases.refresh()
        self.settle(releases)
        self.fail = True
        releases.refresh(force=True)
        snapshot = self.settle(releases)
        self.assertEqual(snapshot['releases'], self.answer)
        self.assertTrue(snapshot['error'])

    def test_one_fetch_at_a_time_and_none_when_off(self):
        gate = threading.Event()

        def slow(repository):
            self.calls.append(repository)
            gate.wait(10)
            return self.answer
        releases = patch_notes.Releases(self.root, 'x/y', fetcher=slow, clock=lambda: self.now[0])
        releases.refresh()
        releases.refresh(force=True)
        self.assertTrue(releases.snapshot()['busy'])
        gate.set()
        self.settle(releases)
        self.assertEqual(len(self.calls), 1)
        off = self.releases(enabled=False)
        off.refresh(force=True)
        self.assertFalse(off.busy)
        self.assertEqual(len(self.calls), 1)

    def test_a_damaged_copy_is_ignored(self):
        (self.root / patch_notes.CACHE).write_text('{"repository": "x/y", "releases": 5}')
        self.assertEqual(self.releases().snapshot()['releases'], [])
        (self.root / patch_notes.CACHE).write_text('not json')
        self.assertEqual(self.releases().snapshot()['releases'], [])


if __name__ == '__main__':
    unittest.main()
