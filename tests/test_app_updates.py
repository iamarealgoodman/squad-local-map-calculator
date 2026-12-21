import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from app_updates import (DownloadLink, MANIFEST_SOURCES, UpdateCheck, UpdateInfo,
                         check_for_update, download_update, download_update_package,
                         installer_arguments, is_newer, launch_update_installer,
                         parse_manifest, version_tuple)
from __version__ import __version__
from ui import App


SAMPLE_SHA256 = 'a' * 64
SAMPLE_SIZE = 123456


def manifest(version='1.3.0', **changes):
    data = {
        'version': version,
        'title': '自动检查程序更新',
        'notes': ['启动时自动检查更新。', '支持 Gitee 下载。'],
        'downloads': {
            'gitee': 'https://gitee.com/geng_shen_admin/squad-local-map-calculator/'
                     f'releases/download/v{version}/SquadMapCalculator-Setup-{version}.exe',
            'github': 'https://github.com/iamarealgoodman/squad-local-map-calculator/'
                      f'releases/download/v{version}/SquadMapCalculator-Setup-{version}.exe',
        },
        'sha256': SAMPLE_SHA256,
        'size': SAMPLE_SIZE,
    }
    data.update(changes)
    return json.dumps(data)


class FakeResponse:
    def __init__(self, payload, content_length=True):
        self.stream = io.BytesIO(payload)
        self.headers = {'Content-Length': str(len(payload))} if content_length else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stream.close()

    def read(self, size=-1):
        return self.stream.read(size)


class AppUpdateTests(unittest.TestCase):
    def test_runtime_manifest_and_windows_package_versions_match(self):
        root = Path(__file__).resolve().parents[1]
        release = json.loads((root / 'update.json').read_text('utf-8'))
        # A local test build can be ahead of the published update manifest.
        # The manifest is advanced only after its installer exists publicly.
        self.assertLessEqual(version_tuple(release['version']), version_tuple(__version__))
        self.assertRegex(release['sha256'], r'^[0-9a-f]{64}$')
        self.assertGreater(release['size'], 0)
        self.assertTrue(all(isinstance(url, str) for url in release['downloads'].values()))
        number = tuple(int(part) for part in __version__.split('.'))
        version_info = (root / 'packaging' / 'version_info.txt').read_text('utf-8')
        installer = (root / 'packaging' / 'installer.iss').read_text('utf-8')
        self.assertIn(f'filevers={number + (0,)}', version_info)
        self.assertIn(f'#define AppVersion "{__version__}"', installer)

    def test_semantic_versions_are_compared_numerically(self):
        self.assertEqual(version_tuple('v1.10.2'), (1, 10, 2))
        self.assertTrue(is_newer('1.3.0', '1.2.9'))
        self.assertTrue(is_newer('1.10.0', '1.9.9'))
        self.assertFalse(is_newer('1.3.0', '1.3.0'))
        self.assertFalse(is_newer('1.2.9', '1.3.0'))
        for invalid in ('', '1.3', 'latest', '1.3.0-beta'):
            with self.assertRaises(ValueError):
                version_tuple(invalid)

    def test_new_release_contains_notes_and_both_download_sources(self):
        update = parse_manifest(manifest(), source='Gitee', current='1.2.1')
        self.assertEqual(update.version, '1.3.0')
        self.assertEqual(update.title, '自动检查程序更新')
        self.assertEqual(len(update.notes), 2)
        self.assertEqual(update.source, 'Gitee')
        self.assertEqual([link.label for link in update.downloads],
                         ['从 Gitee 下载', '从 GitHub 下载'])
        self.assertTrue(all(isinstance(link, DownloadLink) for link in update.downloads))
        self.assertTrue(all(link.sha256 == SAMPLE_SHA256 and link.size == SAMPLE_SIZE
                            for link in update.downloads))
        update = parse_manifest(manifest(), source='GitHub', current='1.2.1')
        self.assertEqual(update.downloads[0].label, '从 GitHub 下载')

    def test_current_or_older_manifest_does_not_prompt(self):
        self.assertIsNone(parse_manifest(manifest('1.3.0'), current='1.3.0'))
        self.assertIsNone(parse_manifest(manifest('1.2.1'), current='1.3.0'))

    def test_check_falls_back_when_gitee_is_unavailable(self):
        calls = []

        def fetcher(url, timeout):
            calls.append(url)
            if 'gitee.com' in url:
                raise OSError('blocked')
            return manifest('1.4.0').encode()

        result = check_for_update(current='1.3.0', fetcher=fetcher)
        self.assertEqual(calls, [url for _, url in MANIFEST_SOURCES])
        self.assertEqual(result.update.version, '1.4.0')
        self.assertEqual(result.update.source, 'GitHub')
        self.assertEqual(result.update.downloads[0].label, '从 GitHub 下载')
        self.assertEqual(len(result.errors), 1)

    def test_bad_mirror_falls_through_and_valid_current_release_confirms(self):
        responses = iter(('not json', manifest('1.2.0')))

        def fetcher(url, timeout):
            return next(responses)

        result = check_for_update(current='1.2.1', fetcher=fetcher)
        self.assertIsNone(result.update)
        self.assertEqual(result.errors, ())

    def test_stale_mirror_does_not_hide_newer_release_on_other_host(self):
        responses = iter((manifest('1.2.1'), manifest('1.3.0')))

        def fetcher(url, timeout):
            return next(responses)

        result = check_for_update(current='1.2.1', fetcher=fetcher)
        self.assertEqual(result.update.version, '1.3.0')
        self.assertEqual(result.update.source, 'GitHub')

    def test_reachable_current_source_suppresses_other_host_failure(self):
        def fetcher(url, timeout):
            if 'gitee.com' in url:
                return manifest('1.3.0').encode()
            raise OSError('GitHub is unavailable')

        result = check_for_update(current='1.3.0', fetcher=fetcher)
        self.assertIsNone(result.update)
        self.assertEqual(result.errors, ())

    def test_manifest_rejects_non_release_download_urls(self):
        for bad_url in ('javascript:alert(1)',
                        'http://gitee.com/geng_shen_admin/squad-local-map-calculator/releases/download/v1/a.exe',
                        'https://example.com/geng_shen_admin/squad-local-map-calculator/releases/download/v1/a.exe',
                        'https://gitee.com/another/repo/releases/download/v1/a.exe'):
            data = json.loads(manifest())
            data['downloads'] = {'gitee': bad_url}
            with self.assertRaises(ValueError):
                parse_manifest(json.dumps(data), current='1.2.1')

    def test_manifest_requires_valid_installer_integrity(self):
        for changes in ({'sha256': ''}, {'sha256': 'abc'}, {'sha256': 'g' * 64},
                        {'size': 0}, {'size': '123'}, {'size': True},
                        {'size': 512 * 1024 * 1024 + 1}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    parse_manifest(manifest(**changes), current='1.2.1')

    def test_unreachable_sources_return_no_update_without_raising(self):
        def fetcher(url, timeout):
            raise OSError('offline')

        result = check_for_update(current='1.3.0', fetcher=fetcher)
        self.assertIsNone(result.update)
        self.assertEqual(len(result.errors), len(MANIFEST_SOURCES))

    def test_ui_marks_new_release_and_opens_reminder(self):
        app = App.__new__(App)
        app.app_update_checking = True
        app.available_update = None
        app.version_label = Mock()
        app.status = Mock()
        app.show_app_update_dialog = Mock()
        info = UpdateInfo(
            '1.3.0', '自动检查程序更新', ('启动时提醒。',),
            (DownloadLink('从 Gitee 下载', 'https://gitee.com/example'),), 'Gitee')
        app.finish_app_update(UpdateCheck(info), manual=False)
        self.assertFalse(app.app_update_checking)
        self.assertIs(app.available_update, info)
        self.assertIn('发现新版本 v1.3.0', app.version_label.configure.call_args.kwargs['text'])
        app.show_app_update_dialog.assert_called_once_with()

    def test_manual_check_reports_network_failure_without_blocking_startup(self):
        app = App.__new__(App)
        app.app_update_checking = True
        app.available_update = None
        app.version_label = Mock()
        app.status = Mock()
        app.root = Mock()
        with patch('ui.messagebox.showwarning') as warning:
            app.finish_app_update(UpdateCheck(None, ('Gitee: OSError', 'GitHub: OSError')), manual=True)
        warning.assert_called_once()
        self.assertIn('无法连接', warning.call_args.args[1])

    def test_download_verifies_hash_size_progress_and_reuses_cached_file(self):
        payload = b'installer-data-' * 30000
        link = DownloadLink(
            '从 Gitee 下载',
            'https://gitee.com/geng_shen_admin/squad-local-map-calculator/releases/download/v1.4.0/a.exe',
            hashlib.sha256(payload).hexdigest(), len(payload))
        seen = []
        with TemporaryDirectory() as directory:
            path = download_update(
                link, '1.4.0', directory,
                progress=lambda done, total: seen.append((done, total)),
                opener=lambda request, timeout: FakeResponse(payload))
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(path.name, 'SquadMapCalculator-Setup-1.4.0.exe')
            self.assertEqual(seen[-1], (len(payload), len(payload)))
            self.assertFalse(Path(str(path) + '.part').exists())

            def unreachable(*args, **kwargs):
                raise AssertionError('cached installer should not be downloaded again')

            reused = download_update(link, '1.4.0', directory, opener=unreachable)
            self.assertEqual(reused, path)

    def test_download_rejects_wrong_hash_and_leaves_no_partial_file(self):
        payload = b'not-the-release'
        link = DownloadLink(
            '从 Gitee 下载',
            'https://gitee.com/geng_shen_admin/squad-local-map-calculator/releases/download/v1.4.0/a.exe',
            '0' * 64, len(payload))
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                download_update(link, '1.4.0', directory,
                                opener=lambda request, timeout: FakeResponse(payload))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_download_rejects_wrong_size_before_writing_installer(self):
        payload = b'short'
        link = DownloadLink(
            '从 GitHub 下载',
            'https://github.com/iamarealgoodman/squad-local-map-calculator/releases/download/v1.4.0/a.exe',
            '0' * 64, len(payload) + 20)
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, '不一致|大小不符'):
                download_update(link, '1.4.0', directory,
                                opener=lambda request, timeout: FakeResponse(payload))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_download_package_falls_back_to_second_mirror(self):
        links = (
            DownloadLink('从 Gitee 下载', 'https://gitee.com/a', SAMPLE_SHA256, SAMPLE_SIZE),
            DownloadLink('从 GitHub 下载', 'https://github.com/a', SAMPLE_SHA256, SAMPLE_SIZE),
        )
        update = UpdateInfo('1.4.0', '更新', (), links, 'Gitee')
        calls = []
        expected = Path('installer.exe')

        def downloader(link, version, directory, progress=None):
            calls.append((link.label, version, Path(directory)))
            if link.label == '从 Gitee 下载':
                raise OSError('mirror unavailable')
            return expected

        with TemporaryDirectory() as directory:
            result = download_update_package(update, directory, downloader=downloader)
        self.assertEqual(result, expected)
        self.assertEqual([item[0] for item in calls], ['从 Gitee 下载', '从 GitHub 下载'])

    def test_installer_launches_silently_and_requests_restart(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'setup.exe'
            path.write_bytes(b'x')
            calls = {}

            def fake_popen(args, **kwargs):
                calls.update(args=args, kwargs=kwargs)
                return Mock()

            launch_update_installer(path, popen=fake_popen)
        args = calls['args']
        self.assertEqual(args, installer_arguments(path))
        self.assertIn('/VERYSILENT', args)
        self.assertIn('/CLOSEAPPLICATIONS', args)
        self.assertIn('/RELAUNCH=1', args)
        self.assertNotIn('/RESTARTAPPLICATIONS', args)
        self.assertTrue(calls['kwargs']['close_fds'])

    def test_ui_download_ready_launches_installer_then_closes_for_restart(self):
        app = App.__new__(App)
        app.closed = False
        app.available_update = UpdateInfo('1.4.0', '更新', (), (), 'Gitee')
        app.app_update_percent = 0
        app.app_update_message_text = ''
        app.app_update_downloading = True
        app.app_update_installing = False
        app.app_update_error = False
        app.version_label = Mock()
        app.status = Mock()
        app.save = Mock()
        app.root = Mock()
        app._refresh_app_update_dialog = Mock()
        with patch('ui.launch_update_installer') as launch:
            app.handle_app_update_event('app_update_ready', 'C:/cache/setup.exe')
        launch.assert_called_once_with('C:/cache/setup.exe')
        app.save.assert_called_once_with()
        self.assertTrue(app.app_update_installing)
        self.assertEqual(app.app_update_percent, 100)
        app.root.after.assert_called_once_with(350, app.close)

    def test_ui_download_failure_can_retry_without_closing(self):
        app = App.__new__(App)
        app.closed = False
        app.available_update = UpdateInfo('1.4.0', '更新', (), (), 'Gitee')
        app.app_update_percent = 10
        app.app_update_message_text = ''
        app.app_update_downloading = True
        app.app_update_installing = False
        app.app_update_error = False
        app.version_label = Mock()
        app.status = Mock()
        app.root = Mock()
        app.app_update_window = None
        app._refresh_app_update_dialog = Mock()
        with patch('ui.messagebox.showwarning') as warning:
            app.handle_app_update_event('app_update_failed', '网络中断')
        self.assertFalse(app.app_update_downloading)
        self.assertTrue(app.app_update_error)
        self.assertIn('网络中断', app.app_update_message_text)
        warning.assert_called_once()


if __name__ == '__main__':
    unittest.main()
