"""Check the calculator's release manifest without blocking the UI."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from __version__ import __version__ as CURRENT_VERSION


REPOSITORY = 'squad-local-map-calculator'
GITEE_OWNER = 'geng_shen_admin'
GITHUB_OWNER = 'iamarealgoodman'

# The small manifest is mirrored with the source code, so a blocked GitHub
# does not prevent the update prompt from reaching users in mainland China.
MANIFEST_SOURCES = (
    ('Gitee', f'https://gitee.com/{GITEE_OWNER}/{REPOSITORY}/raw/main/update.json'),
    ('GitHub', f'https://raw.githubusercontent.com/{GITHUB_OWNER}/{REPOSITORY}/main/update.json'),
)
MAX_MANIFEST_BYTES = 64 * 1024
MAX_INSTALLER_BYTES = 512 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 256 * 1024
DEFAULT_TIMEOUT = 6
DOWNLOAD_TIMEOUT = 30
VERSION_PATTERN = re.compile(r'^v?(\d+)\.(\d+)\.(\d+)$')
SHA256_PATTERN = re.compile(r'^[0-9a-f]{64}$')


@dataclass(frozen=True)
class DownloadLink:
    label: str
    url: str
    sha256: str = ''
    size: int = 0


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    title: str
    notes: tuple[str, ...]
    downloads: tuple[DownloadLink, ...]
    source: str


@dataclass(frozen=True)
class UpdateCheck:
    update: UpdateInfo | None
    errors: tuple[str, ...] = ()


def version_tuple(value):
    """Return a numeric (major, minor, patch) tuple for stable releases."""
    match = VERSION_PATTERN.fullmatch(str(value).strip())
    if not match:
        raise ValueError('版本号格式无效')
    return tuple(int(part) for part in match.groups())


def is_newer(candidate, current=CURRENT_VERSION):
    return version_tuple(candidate) > version_tuple(current)


def _download_link(url, allowed_owner, host):
    if not isinstance(url, str) or len(url) > 1000:
        raise ValueError('下载地址无效')
    parts = urlsplit(url)
    expected_prefix = f'/{allowed_owner}/{REPOSITORY}/releases/download/'
    if (parts.scheme != 'https' or parts.netloc.lower() != host
            or not parts.path.startswith(expected_prefix)
            or parts.query or parts.fragment):
        raise ValueError('下载地址不属于本项目发布页')
    return url


def parse_manifest(raw, source='Gitee', current=CURRENT_VERSION):
    """Validate a release manifest and return it only when it is newer."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError('版本清单过大')
        raw = raw.decode('utf-8')
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:
        raise ValueError('版本清单过大')
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('版本清单格式无效')
    version = str(data.get('version', '')).strip()
    if not version_tuple(version):
        raise ValueError('版本清单缺少版本号')
    version = version.lstrip('v')
    if not is_newer(version, current):
        return None

    raw_notes = data.get('notes', ())
    if isinstance(raw_notes, str):
        raw_notes = raw_notes.splitlines()
    if not isinstance(raw_notes, (list, tuple)):
        raise ValueError('更新说明格式无效')
    notes = []
    for item in raw_notes[:20]:
        text = str(item).strip()
        if text:
            notes.append(text[:300])

    raw_downloads = data.get('downloads')
    if not isinstance(raw_downloads, dict):
        raise ValueError('版本清单缺少下载地址')
    links = {}
    digest = str(data.get('sha256', '')).strip().lower()
    if not SHA256_PATTERN.fullmatch(digest):
        raise ValueError('版本清单缺少有效的安装包校验值')
    size = data.get('size')
    if type(size) is not int or not (0 < size <= MAX_INSTALLER_BYTES):
        raise ValueError('版本清单中的安装包大小无效')
    for key, label, owner, host in (
            ('gitee', '从 Gitee 下载', GITEE_OWNER, 'gitee.com'),
            ('github', '从 GitHub 下载', GITHUB_OWNER, 'github.com')):
        if raw_downloads.get(key):
            links[key] = DownloadLink(
                label,
                _download_link(raw_downloads[key], owner, host),
                digest,
                size,
            )
    if not links:
        raise ValueError('版本清单中没有可用的下载地址')
    preferred = 'gitee' if source == 'Gitee' else 'github'
    ordered = [links[key] for key in (preferred, 'github', 'gitee') if key in links]
    ordered = list(dict.fromkeys(ordered))
    title = str(data.get('title') or '发现新版本').strip()[:120]
    return UpdateInfo(version, title, tuple(notes), tuple(ordered), source)


def fetch_manifest(url, timeout=DEFAULT_TIMEOUT):
    request = Request(url, headers={
        'User-Agent': f'SquadMapCalculator/{CURRENT_VERSION}',
        'Cache-Control': 'no-cache',
    })
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError('版本清单过大')
    return raw


def check_for_update(current=CURRENT_VERSION, sources=MANIFEST_SOURCES, fetcher=fetch_manifest):
    """Use the first reachable source; a stale mirror falls through too."""
    errors = []
    confirmed_current = False
    for source, url in sources:
        try:
            raw = fetcher(url, timeout=DEFAULT_TIMEOUT)
            update = parse_manifest(raw, source=source, current=current)
            if update is not None:
                return UpdateCheck(update, tuple(errors))
            # A reachable but older mirror must not hide a newer manifest on
            # the other host. Keep checking, but remember the release is real.
            confirmed_current = True
        except Exception as exc:
            errors.append(f'{source}: {type(exc).__name__}')
    return UpdateCheck(None, () if confirmed_current else tuple(errors))


def _file_matches(path, link):
    if path.stat().st_size != link.size:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(DOWNLOAD_CHUNK_BYTES), b''):
            digest.update(block)
    return digest.hexdigest() == link.sha256


def download_update(link, version, directory, progress=None,
                    opener=urlopen, timeout=DOWNLOAD_TIMEOUT):
    """Download and verify one mirror without relying on a browser."""
    version_tuple(version)
    if not SHA256_PATTERN.fullmatch(link.sha256) or not (0 < link.size <= MAX_INSTALLER_BYTES):
        raise ValueError('更新安装包缺少有效的校验信息')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f'SquadMapCalculator-Setup-{version}.exe'
    if target.exists():
        if _file_matches(target, link):
            if progress:
                progress(link.size, link.size)
            return target
        target.unlink()
    partial = target.with_name(target.name + '.part')
    if partial.exists():
        partial.unlink()
    request = Request(link.url, headers={
        'User-Agent': f'SquadMapCalculator/{CURRENT_VERSION}',
        'Accept': 'application/octet-stream',
    })
    received = 0
    digest = hashlib.sha256()
    try:
        with opener(request, timeout=timeout) as response, partial.open('wb') as output:
            header = response.headers.get('Content-Length')
            if header and str(header).isdigit() and int(header) != link.size:
                raise ValueError('服务器返回的安装包大小与版本清单不一致')
            while True:
                block = response.read(DOWNLOAD_CHUNK_BYTES)
                if not block:
                    break
                received += len(block)
                if received > link.size:
                    raise ValueError('下载的安装包超过清单声明的大小')
                digest.update(block)
                output.write(block)
                if progress:
                    progress(received, link.size)
        if received != link.size:
            raise ValueError(f'安装包大小不符：应为 {link.size} 字节，实际为 {received} 字节')
        if digest.hexdigest() != link.sha256:
            raise ValueError('安装包 SHA-256 校验失败')
        os.replace(partial, target)
        return target
    finally:
        if partial.exists():
            partial.unlink()


def download_update_package(update, directory, progress=None, downloader=download_update):
    """Try configured mirrors in order and return a verified installer path."""
    errors = []
    for link in update.downloads:
        try:
            return downloader(link, update.version, directory, progress=progress)
        except Exception as exc:
            errors.append(f'{link.label}：{exc}')
    raise OSError('更新安装包下载失败：' + '；'.join(errors))


def installer_arguments(path):
    return [
        str(path),
        '/VERYSILENT',
        '/NORESTART',
        '/CLOSEAPPLICATIONS',
        '/RELAUNCH=1',
    ]


def launch_update_installer(path, popen=subprocess.Popen):
    path = Path(path)
    if not path.is_file():
        raise OSError('更新安装包不存在')
    flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    return popen(installer_arguments(path), cwd=str(path.parent), close_fds=True, creationflags=flags)
