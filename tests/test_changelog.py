"""CHANGELOG.md and tools/changelog.py: each release's notes, as its GitHub release and the Patch Notes page get them."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import changelog  # noqa: E402
import patch_notes  # noqa: E402
import updater  # noqa: E402

SAMPLE = """# What's new

Some words.

## Unreleased: Next
### New
- Coming soon.

## v1.1.0: Second
### New
- One thing.
### Fixed
- Another thing,
  over two lines.

## v1.0.0
### New
- First.
"""


class ChangelogTest(unittest.TestCase):
    def test_a_release_s_notes(self):
        notes = changelog.section(SAMPLE, '1.1.0')
        self.assertEqual(notes, '## Second\n### New\n- One thing.\n### Fixed\n- Another thing,\n  over two lines.\n')
        self.assertEqual(changelog.section(SAMPLE, 'v1.1.0'), notes)
        title, lists = patch_notes.parse_notes(notes)
        self.assertEqual((title, lists['New'], lists['Fixed']), ('Second', ['One thing.'], ['Another thing, over two lines.']))
        self.assertEqual(changelog.section(SAMPLE, '1.0.0'), '### New\n- First.\n')  # No title: the release's name

    def test_no_release_without_its_notes(self):
        with self.assertRaisesRegex(ValueError, 'no part for v2.0.0'):
            changelog.section(SAMPLE, '2.0.0')
        with self.assertRaisesRegex(ValueError, 'no part for vUnreleased'):
            changelog.section(SAMPLE, 'Unreleased')
        with self.assertRaisesRegex(ValueError, 'lists no changes'):
            changelog.section('## v1.0.0: Empty\nNothing yet.\n', '1.0.0')
        with self.assertRaisesRegex(ValueError, 'two parts'):
            changelog.section('## v1.0.0\n- a\n## v1.0.0\n- b\n', '1.0.0')
        with self.assertRaisesRegex(ValueError, 'should look like'):
            changelog.parts('## 1.0.0 First\n- a\n')

    def test_the_change_log_itself(self):
        text = changelog.CHANGELOG.read_text(encoding='utf-8')
        found = changelog.parts(text)
        versions = [name for name in found if name != 'Unreleased']
        for tag in ('v1.0.0', 'v1.1.0', 'v1.2.0', 'v1.3.0'):
            self.assertIn(tag, versions)
        self.assertEqual(versions, sorted(versions, key=updater.parse_version, reverse=True))  # Newest first
        if 'Unreleased' in found:
            self.assertEqual(next(iter(found)), 'Unreleased')
        for name in versions:
            with self.subTest(version=name):
                title, lists = patch_notes.parse_notes(changelog.section(text, name))
                self.assertTrue(title)
                self.assertTrue(any(lists.values()))
                for kind, items in lists.items():
                    for item in items:
                        self.assertTrue(item.endswith(('.', '!', ')')), item)

    def test_the_whole_release_text(self):
        import bundle
        template = changelog.TEMPLATE.read_text(encoding='utf-8')
        notes = changelog.release_notes('1.3.0', changelog.CHANGELOG.read_text(encoding='utf-8'), template)
        self.assertTrue(notes.startswith('## Play together online\n'))
        self.assertNotRegex(notes, '@[A-Z_]+@')
        for package in ('pygame-ce', 'pywebview', 'pythonnet', 'pyobjc-core', 'cryptography'):
            self.assertIn(f' {bundle.pinned(package)}', notes)
        intel = bundle.pinned('cryptography', {'sys_platform': 'darwin', 'platform_machine': 'x86_64'})
        self.assertIn(f'({intel} on Intel Macs)', notes)
        import install_emulators  # The Intel Mac's ParaLLEl N64 names the source it was built from
        self.assertIn(f'parallel-n64/tree/{install_emulators.PARALLEL_N64_COMMIT})', notes)
        changes =changelog.section(changelog.CHANGELOG.read_text(encoding='utf-8'), '1.3.0')
        title, lists = patch_notes.parse_notes(notes)  # The page reads only the changes, not the downloads
        self.assertEqual((title, lists), patch_notes.parse_notes(changes))
        self.assertEqual(title, 'Play together online')
        with self.assertRaisesRegex(ValueError, 'unknown placeholder @NOPE_VERSION@'):
            changelog.release_notes('1.3.0', SAMPLE.replace('v1.1.0', 'v1.3.0'), 'x @NOPE_VERSION@')
        with self.assertRaisesRegex(ValueError, 'unfilled placeholder @LEFT@'):
            changelog.release_notes('1.3.0', SAMPLE.replace('v1.1.0', 'v1.3.0'), 'x @LEFT@')

    def test_command_line(self):
        import io
        from unittest.mock import patch
        out = io.StringIO()
        out.reconfigure = lambda **options: None
        with patch('sys.stdout', out):
            self.assertEqual(changelog.main(['1.3.0']), 0)
        self.assertTrue(out.getvalue().startswith('## Play together online\n### New\n'))
        with patch('sys.stderr', io.StringIO()) as err:
            self.assertEqual(changelog.main(['0.0.1']), 1)
        self.assertIn('no part for v0.0.1', err.getvalue())


if __name__ == '__main__':
    unittest.main()
