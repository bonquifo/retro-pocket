"""The emulator installer's archive handling and the macOS app build's checks, with synthetic files."""
import contextlib
import io
from pathlib import Path
import stat
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import build_linux  # noqa: E402
import bundle  # noqa: E402
import build_macos  # noqa: E402
import build_windows  # noqa: E402
import install_emulators  # noqa: E402
import tarfile  # noqa: E402

ARM64, X86_64 = 0x0100000c, 0x01000007


def macho(cpu, signed=True):
    """A minimal 64-bit Mach-O header with one load command (a code signature, or a UUID)."""
    command = struct.pack('<IIII', 0x1d if signed else 0x1b, 16, 0, 0)
    return struct.pack('<IIIIIIII', 0xfeedfacf, cpu, 0, 2, 1, len(command), 0, 0) + command + bytes(64)


def universal(*slices):
    header = struct.pack('>II', 0xcafebabe, len(slices))
    offset, body, table = 4096, b'', b''
    for cpu, data in slices:
        table += struct.pack('>iiIII', cpu, 0, offset + len(body), len(data), 12)
        body += data
    return (header + table).ljust(4096, b'\0') + body


def unix_zip(entries):
    """entries: (name, data, mode, is_link)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name, data, mode, link in entries:
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = ((stat.S_IFLNK if link else stat.S_IFREG) | mode) << 16
            archive.writestr(info, data)
    buffer.seek(0)
    return zipfile.ZipFile(buffer)


class ArchiveTest(unittest.TestCase):
    def test_single_top_folder_is_removed_unless_it_is_the_app(self):
        folder = unix_zip([('azahar-macos/Azahar.app/Contents/MacOS/azahar', b'x', 0o755, False),
                           ('azahar-macos/README', b'r', 0o644, False)])
        self.assertEqual([str(e.path) for e in install_emulators.entries(folder)],
                         ['Azahar.app/Contents/MacOS/azahar', 'README'])
        app = unix_zip([('melonDS.app/Contents/MacOS/melonDS', b'x', 0o755, False),
                        ('melonDS.app/Contents/Info.plist', b'p', 0o644, False)])
        entries = install_emulators.entries(app)
        self.assertEqual(str(entries[0].path), 'melonDS.app/Contents/MacOS/melonDS')
        self.assertEqual(entries[0].mode, 0o755)

    def test_links_are_kept_inside_the_package_and_unsafe_names_refused(self):
        framework = 'ares.app/Contents/Frameworks/SDL3.framework'
        ok = unix_zip([(f'{framework}/Versions/A/SDL3', b'lib', 0o755, False),
                       (f'{framework}/Versions/Current', b'A', 0o755, True),
                       (f'{framework}/SDL3', b'Versions/Current/SDL3', 0o755, True)])
        links = {str(e.path): e.link for e in install_emulators.entries(ok) if e.link}
        self.assertEqual(links[f'{framework}/SDL3'], 'Versions/Current/SDL3')
        for bad in ([('x.app/link', b'../../../etc', 0o755, True)], [('x.app/link', b'/etc/passwd', 0o755, True)],
                    [('../escape', b'x', 0o644, False)], [('C:/windows', b'x', 0o644, False)]):
            with self.subTest(bad=bad[0][:2]), self.assertRaises(ValueError):
                install_emulators.entries(unix_zip(bad))

    def test_frameworks_zipped_without_their_links_get_them_back(self):
        framework = 'Azahar.app/Contents/Frameworks/QtCore.framework'
        files = {'QtCore': b'library', 'Resources/Info.plist': b'plist', '_CodeSignature/CodeResources': b'seal'}
        flattened = [(f'{framework}/Versions/A/{name}', data, 0o755, False) for name, data in files.items()]
        flattened += [(f'{framework}/Versions/Current/{name}', data, 0o755, False) for name, data in files.items()]
        flattened += [(f'{framework}/QtCore', b'library', 0o755, False),
                      (f'{framework}/Resources/Info.plist', b'plist', 0o644, False)]
        entries = install_emulators.entries(unix_zip(flattened))
        links = {str(e.path): e.link for e in entries if e.link}
        self.assertEqual(links, {f'{framework}/Versions/Current': 'A',
                                 f'{framework}/QtCore': 'Versions/Current/QtCore',
                                 f'{framework}/Resources': 'Versions/Current/Resources'})
        self.assertEqual(sorted(str(e.path) for e in entries if not e.link),
                         sorted(f'{framework}/Versions/A/{name}' for name in files))
        # A copy that differs from its version is real content: left alone.
        changed = [(name, b'other' if name.endswith('Current/QtCore') else data, mode, link)
                   for name, data, mode, link in flattened]
        self.assertFalse([e for e in install_emulators.entries(unix_zip(changed)) if e.link])

    def test_architectures_of_windows_and_mac_programs(self):
        pe = bytearray(512)
        pe[:2] = b'MZ'
        struct.pack_into('<I', pe, 0x3C, 0x80)
        pe[0x80:0x86] = b'PE\0\0' + struct.pack('<H', 0x8664)
        self.assertEqual(install_emulators.header_architectures(bytes(pe)), {'x86_64'})
        self.assertEqual(install_emulators.header_architectures(macho(ARM64)), {'arm64'})
        fat = universal((X86_64, macho(X86_64)), (ARM64, macho(ARM64)))
        self.assertEqual(install_emulators.header_architectures(fat[:4096]), {'x86_64', 'arm64'})
        self.assertEqual(install_emulators.header_architectures(b'#!/bin/sh\n'), set())

    def test_every_platform_pins_its_releases(self):
        for platform, packages in install_emulators.PLATFORMS.items():
            for name, package in packages.items():
                with self.subTest(platform=platform, package=name):
                    if package.kind == 'source':  # Built here from pinned source: SourceBuildTest
                        self.assertEqual((platform, name), ('macos-x86_64', 'parallel_n64'))
                        self.assertRegex(package.sha256, '^[0-9a-f]{64}$')
                        self.assertIn(install_emulators.PARALLEL_N64_COMMIT, package.url)
                        self.assertTrue(package.fallback.url.startswith(install_emulators.BUILDBOT))
                    elif name in install_emulators.CORES:
                        self.assertIsNone(package.sha256)  # Nightly only: checked by architecture instead
                        self.assertIsNotNone(package.arch)
                        self.assertTrue(package.url.startswith(install_emulators.BUILDBOT))
                    else:
                        self.assertRegex(package.sha256, '^[0-9a-f]{64}$')
                        self.assertGreater(package.size, 0)
                    self.assertTrue(package.url.startswith('https://'))
        cores = set(install_emulators.CORES)
        self.assertEqual(set(install_emulators.PLATFORMS['macos-arm64']),
                         cores | {'melonds', 'ares', 'azahar', 'dolphin', 'cemu'})
        self.assertEqual(set(install_emulators.PLATFORMS['windows-x86_64']),
                         cores | {'desmume', 'melonds', 'mupen64plus', 'azahar', 'dolphin', 'cemu'})
        self.assertEqual(set(install_emulators.PLATFORMS['linux-x86_64']), cores | {'melonds', 'azahar', 'cemu'})

    def test_the_emulators_that_join_rooms_by_themselves_are_our_builds(self):
        """README: "Our builds of the emulators". Linux uses the distribution's Dolphin."""
        ours = f'{install_emulators.GITHUB}/bonquifo/retro-pocket/releases/download/'
        for platform, packages in install_emulators.PLATFORMS.items():
            for name in ('melonds', 'azahar') + (() if platform.startswith('linux') else ('dolphin',)):
                with self.subTest(platform=platform, name=name):
                    self.assertTrue(packages[name].url.startswith(ours), packages[name].url)
                    self.assertIn("Retro Pocket's build", packages[name].what)

    def test_single_program_and_seven_zip_packages_unpack(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        program = tmp / 'download.file'
        program.write_bytes(b'\x7fELF' + bytes(60))
        package = install_emulators.Package('x', 'https://example.invalid/x', None, None, 'x.AppImage', kind='file')
        install_emulators.unpack(program, package, tmp / 'file')
        self.assertTrue((tmp / 'file' / 'x.AppImage').is_file())
        listed = list(install_emulators.files(tmp / 'file'))
        self.assertEqual([entry[0] for entry in listed], ['x.AppImage'])
        self.assertTrue(listed[0][2] & 0o100)
        # A 7-Zip-style unpack lifts the single top folder, as Dolphin-x64/ in Dolphin's archive.
        folder = tmp / 'lift'
        (folder / 'Dolphin-x64' / 'Sys').mkdir(parents=True)
        (folder / 'Dolphin-x64' / 'Dolphin.exe').write_bytes(b'MZ')
        install_emulators._lift_single_folder(folder)
        self.assertTrue((folder / 'Dolphin.exe').is_file() and (folder / 'Sys').is_dir())


def tar_gz(path, folder, files):
    with tarfile.open(path, 'w:gz') as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f'{folder}/{name}')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


class SourceBuildTest(unittest.TestCase):
    """ParaLLEl N64 for Intel Macs, built from its pinned source (nasm's and the core's builds stood in for)."""

    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(install_emulators, 'BUILT', self.tmp / 'cache' / 'built'))
        self.enterContext(mock.patch.object(install_emulators, 'EMULATORS', self.tmp / 'emulators'))
        nasm = tar_gz(self.tmp / 'nasm.tar.gz', 'nasm-2.16.03', {'configure': b'#!/bin/sh\n'})
        self.enterContext(mock.patch.object(install_emulators, 'cached', lambda *args: (nasm, 'nasm')))
        commit = install_emulators.PARALLEL_N64_COMMIT
        self.source = tar_gz(self.tmp / 'source.tar.gz', f'parallel-n64-{commit}', {'Makefile': b''})
        self.commands = []
        self.enterContext(mock.patch.object(install_emulators, '_run', self.run_command))
        self.tools = self.enterContext(mock.patch.object(install_emulators, 'developer_tools', return_value=True))
        self.machine = self.enterContext(mock.patch.object(install_emulators.platform, 'machine',
                                                           return_value='x86_64'))
        self.package = install_emulators.PLATFORMS['macos-x86_64']['parallel_n64']

    def run_command(self, command, cwd, what):
        self.commands.append(command)
        if 'platform=osx' in command:
            (Path(cwd) / install_emulators.PARALLEL_N64_LIBRARY).write_bytes(macho(X86_64))

    def test_built_with_exact_floating_point_and_kept(self):
        install_emulators.unpack(self.source, self.package, self.tmp / 'one')
        configure, make_nasm, make = self.commands
        self.assertEqual((configure, make_nasm[-1]), (['./configure'], 'nasm'))
        self.assertIn('CPUOPTS=-O3 -DNDEBUG -flto -ffp-contract=off', make)
        self.assertFalse([arg for arg in make if 'Ofast' in arg])
        self.assertIn(f"MINVERSION=-mmacosx-version-min={build_macos.TARGETS['x86_64'].minimum}", make)
        self.assertTrue([arg for arg in make if arg.startswith('NASM=') and arg.endswith('nasm')])
        self.assertFalse([arg for arg in make if arg.startswith('CROSS_COMPILE')])
        library = self.tmp / 'one' / self.package.check
        self.assertEqual(install_emulators.architectures(library), {'x86_64'})
        self.tools.return_value = False  # The next setup or app build uses the kept build
        install_emulators.unpack(self.source, self.package, self.tmp / 'two')
        self.assertEqual(len(self.commands), 3)
        self.assertEqual((self.tmp / 'two' / self.package.check).read_bytes(), library.read_bytes())

    def test_apple_silicon_builds_it_for_intel_macs(self):
        self.machine.return_value = 'arm64'
        with mock.patch.object(install_emulators.subprocess, 'run', return_value=mock.Mock(stdout='/sdk\n')):
            install_emulators.unpack(self.source, self.package, self.tmp / 'one')
        self.assertIn('CROSS_COMPILE=1', self.commands[-1])
        self.assertIn('LIBRETRO_APPLE_PLATFORM=x86_64-apple-macos10.15', self.commands[-1])
        self.assertIn('LIBRETRO_APPLE_ISYSROOT=/sdk', self.commands[-1])

    def test_without_the_tools_setup_installs_the_buildbot_build_until_it_can_build(self):
        self.tools.return_value = False
        with self.assertRaisesRegex(ValueError, 'xcode-select --install'):  # An app build stops here
            install_emulators.unpack(self.source, self.package, self.tmp / 'one')
        buildbot = macho(X86_64) + b'buildbot'

        def download(url, size, target, sha256=None):
            if url.startswith(install_emulators.BUILDBOT):
                with zipfile.ZipFile(target, 'w') as archive:
                    archive.writestr(self.package.check, buildbot)
                return 'b' * 64
            target.write_bytes(self.source.read_bytes())
            return sha256

        def install():
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as said:
                folder = install_emulators.install('parallel_n64', self.package)
            return (folder / self.package.check).read_bytes(), (folder / install_emulators.MARKER).read_text(), said
        self.enterContext(mock.patch.object(install_emulators, 'download', download))
        library, marker, said = install()
        self.assertEqual((library, marker), (buildbot, 'b' * 64))
        self.assertIn("buildbot's build", said.getvalue())
        self.tools.return_value = True  # Installed later: the next setup builds it
        library, marker, _ = install()
        self.assertEqual((library, marker), (macho(X86_64), install_emulators.PARALLEL_N64_RECIPE))
        self.assertEqual(len(self.commands), 3)
        install()
        self.tools.return_value = False  # Gone again: the build stays
        self.assertEqual(install()[:2], (macho(X86_64), install_emulators.PARALLEL_N64_RECIPE))
        self.assertEqual(len(self.commands), 3)


class MacBuildCheckTest(unittest.TestCase):
    def build(self, files, arch='arm64'):
        """A minimal app zip; files: name -> (data, mode)."""
        target = build_macos.TARGETS[arch]
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = tmp / 'app.zip'
        out = build_macos.AppZip(path, 'Retro Pocket.app')
        for name, (data, mode) in files.items():
            if mode == 'link':
                out.link(name, data)
            else:
                out.file(name, data, mode)
        out.close()
        return path, target

    def complete(self, **changes):
        files = {name: (b'#!/bin/sh\n' if executable else b'data', 0o755 if executable else 0o644)
                 for name, executable in build_macos.REQUIRED.items()}
        files['Contents/MacOS/python3.12'] = (macho(ARM64), 0o755)
        files[build_macos.ICON] = (b'icns\0\0\0\x14ic10\0\0\0\x0cdata', 0o644)  # Only the structure is checked
        files.update(changes)
        return files

    def test_a_complete_app_passes(self):
        build_macos.verify(*self.build(self.complete()))

    def test_problems_a_mac_would_hit_are_reported(self):
        cases = {
            'missing': self.complete(**{'Contents/MacOS/RetroPocket': None}),
            'not executable': self.complete(**{'Contents/MacOS/RetroPocket': (b'#!/bin/sh\n', 0o644)}),
            'no arm64 code': self.complete(**{'Contents/Resources/app/emulators/x.dylib': (macho(X86_64), 0o755)}),
            'unsigned arm64': self.complete(**{'Contents/Resources/lib.so': (macho(ARM64, signed=False), 0o755)}),
            'broken link': self.complete(**{'Contents/Frameworks/X.framework/X': ('Versions/Current/X', 'link')}),
            'damaged app icon': self.complete(**{build_macos.ICON: (b'not an icon', 0o644)}),
        }
        for problem, files in cases.items():
            with self.subTest(problem=problem):
                files = {name: value for name, value in files.items() if value is not None}
                with self.assertRaisesRegex(ValueError, problem):
                    build_macos.verify(*self.build(files))

    def test_the_app_explains_why_it_asks_about_the_home_network(self):
        import plistlib
        for arch, target in build_macos.TARGETS.items():
            with self.subTest(arch=arch):
                info = plistlib.loads(build_macos.info_plist(target))
                self.assertIn('friends', info['NSLocalNetworkUsageDescription'])

    def test_universal_code_passes_for_both_architectures_and_intel_needs_no_signature(self):
        fat = universal((X86_64, macho(X86_64, signed=False)), (ARM64, macho(ARM64)))
        for arch in ('arm64', 'x86_64'):
            with self.subTest(arch=arch):
                build_macos.verify(*self.build(self.complete(**{
                    'Contents/MacOS/python3.12': (fat, 0o755)}), arch))

    def test_linux_tarball_has_runnable_scripts_and_no_windows_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build_linux.build(Path(tmp))
            with tarfile.open(path) as tar:
                members = {m.name.split('/', 1)[1]: m for m in tar.getmembers()}
        for script in ('setup.sh', 'RetroPocket.sh'):
            self.assertEqual(members[script].mode & 0o777, 0o755, script)
        self.assertIn('ds_input_shim.c', members)  # The Linux DeSmuME keyboard fix is built at launch
        self.assertIn('roms/README.txt', members)
        self.assertNotIn('_win32.py', members)
        self.assertIn('net_shim.c', members)
        self.assertNotIn('net_shim.so', members)  # Built only when the build runs on Linux
        for name in ('frontend/ui/catalog/index.html', 'frontend/ui/catalog/js/catalog.js',
                     'frontend/ui/catalog/css/catalog.css', 'frontend/ui/catalog/fonts/OFL-Anton.txt'):
            self.assertIn(name, members)  # The library page, and its fonts' licences
        self.assertFalse([name for name in members if '/assets/' in name or name.endswith('catalog/README.md')])

    def test_linux_tarball_carries_the_network_helper_built_for_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = build_linux.build(Path(tmp), helper=b'\x7fELF stand-in')
            with tarfile.open(path) as tar:
                self.assertEqual(tar.extractfile('retro-pocket/net_shim.so').read(), b'\x7fELF stand-in')

    def test_windows_check_finds_missing_files_and_foreign_binaries(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = tmp / 'windows.zip'
        out = build_macos.AppZip(path, build_windows.FOLDER)
        arm = bytearray(512)
        arm[:2] = b'MZ'
        struct.pack_into('<I', arm, 0x3C, 0x80)
        arm[0x80:0x86] = b'PE\0\0' + struct.pack('<H', 0xAA64)  # 64-bit Arm
        out.file('python/python.exe', bytes(arm))
        out.close()
        with self.assertRaises(ValueError) as caught:
            build_windows.verify(path)
        self.assertIn('missing app.py', str(caught.exception))
        self.assertIn('not a 64-bit x86 Windows binary: python/python.exe', str(caught.exception))

    def test_windows_check_allows_dotnet_libraries_and_the_other_webview2_loaders(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def pe(machine, clr=False):
            data = bytearray(1024)
            data[:2] = b'MZ'
            struct.pack_into('<I', data, 0x3C, 0x80)
            data[0x80:0x86] = b'PE' + bytes(2) + struct.pack('<H', machine)
            struct.pack_into('<H', data, 0x80 + 24, 0x10b)  # A 32-bit optional header
            if clr:
                struct.pack_into('<II', data, 0x80 + 24 + 96 + 14 * 8, 0x2008, 0x48)
            return bytes(data)
        site = build_windows.SITE_PACKAGES
        cases = {
            site + 'pythonnet/runtime/Python.Runtime.dll': (pe(0x14C, clr=True), True),
            site + 'webview/lib/runtimes/win-arm64/native/WebView2Loader.dll': (pe(0xAA64), True),
            site + 'webview/lib/runtimes/win-x86/native/WebView2Loader.dll': (pe(0x14C), True),
            site + 'webview/lib/x86.dll': (pe(0x14C), False),  # 32-bit code that isn't .NET
            'emulators/x/arm.dll': (pe(0xAA64), False),
        }
        for name, (data, allowed) in cases.items():
            with self.subTest(name=name):
                path = tmp / 'windows.zip'
                out = build_macos.AppZip(path, build_windows.FOLDER)
                out.file(name, data)
                out.close()
                with self.assertRaises(ValueError) as caught:  # Everything else is missing
                    build_windows.verify(path)
                self.assertEqual(f'not a 64-bit x86 Windows binary: {name}' in str(caught.exception), not allowed)
                path.unlink()
        self.assertIn('missing frontend/ui/catalog/index.html', str(caught.exception))
        self.assertIn(f'missing {site}webview/__init__.py', str(caught.exception))

    def test_the_page_files_a_build_carries(self):
        names = [name for name, _ in bundle.page_files()]
        self.assertIn('frontend/ui/catalog/index.html', names)
        self.assertIn('frontend/ui/catalog/img/retro-pocket.ico', names)
        for name in names:
            relative = name[len('frontend/ui/catalog/'):]
            self.assertTrue(relative == 'index.html' or relative.startswith(('css/', 'js/', 'fonts/', 'img/')), name)
        self.assertEqual(len(set(names)), len(names))

    def test_a_source_package_installs_its_package_only(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = tmp / 'tool-1.0.tar.gz'
        with tarfile.open(source, 'w:gz') as tar:
            for name, data in (('tool-1.0/setup.py', b'x'), ('tool-1.0/tool/__init__.py', b'X = 1\n'),
                               ('tool-1.0/tool/sub/a.py', b''), ('tool-1.0/other/b.py', b'')):
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        out = bundle.Archive(tmp / 'out.zip', 'App')
        bundle.add_source_package(out, source, 'site/', ('tool',))
        out.close()
        with zipfile.ZipFile(tmp / 'out.zip') as archive:
            names = {n for n in archive.namelist() if '__pycache__' not in n}
        self.assertEqual(names, {'App/site/tool/__init__.py', 'App/site/tool/sub/a.py'})
        with self.assertRaises(ValueError):
            bundle.add_source_package(bundle.Archive(tmp / 'none.zip', 'App'), source, 'site/', ('missing',))

    def test_bytecode_needs_no_timestamp(self):
        compiled = bundle.pyc(b'x = 1\n', 'x.py')
        if sys.version_info[:2] != (3, 12):
            self.assertIsNone(compiled)
        else:
            import importlib.util
            self.assertEqual(compiled[:4], importlib.util.MAGIC_NUMBER)
            self.assertEqual(struct.unpack('<I', compiled[4:8])[0], 1)  # Hash-based, not checked
