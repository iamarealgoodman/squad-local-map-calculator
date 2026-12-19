import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from app_updates import (DownloadLink, MANIFEST_SOURCES, UpdateCheck, UpdateInfo,
                         check_for_update, is_newer, parse_manifest, version_tuple)
from __version__ import __version__
from ui import App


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
    }
    data.update(changes)
    return json.dumps(data)


class AppUpdateTests(unittest.TestCase):
    def test_runtime_manifest_and_windows_package_versions_match(self):
        root = Path(__file__).resolve().parents[1]
        release = json.loads((root / 'update.json').read_text('utf-8'))
        self.assertEqual(release['version'], __version__)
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


if __name__ == '__main__':
    unittest.main()
