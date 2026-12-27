"""Fetch only the public Windows executable from this project's stable releases."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

import certifi

from app_version import REPOSITORY, VERSION

# Pin the numeric project ID too. A replacement repository at the same URL
# must not silently become an update channel for existing installations.
API = 'https://api.github.com/repositories/1513355083/releases/latest'
RELEASES = f'https://github.com/{REPOSITORY}/releases'
ASSET = 'GPM-Transfer.exe'
MAX_SIZE = 128 * 1024 * 1024
MAX_METADATA = 1024 * 1024


class UpdateError(Exception):
    """Safe to display. Do not include signed CDN URLs or raw HTTP responses."""


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    digest: str

    @property
    def url(self):
        return f'{RELEASES}/download/v{self.version}/{ASSET}'


def version_key(value: str):
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}', value):
        raise UpdateError('Số phiên bản không hợp lệ.')
    parts = tuple(map(int, value.split('.')))
    if max(parts) > 65535:
        raise UpdateError('Số phiên bản quá lớn.')
    return parts


def parse_release(data, current=VERSION) -> Release | None:
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise UpdateError('Chưa có bản phát hành ổn định.')
    tag = data.get('tag_name')
    if not isinstance(tag, str) or not tag.startswith('v'):
        raise UpdateError('Nhãn phiên bản không hợp lệ.')
    if version_key(tag[1:]) <= version_key(current):
        return None
    assets = data.get('assets')
    if not isinstance(assets, list):
        raise UpdateError('Chưa có tệp cập nhật.')
    matches = [a for a in assets if isinstance(a, dict) and a.get('name') == ASSET]
    if len(matches) != 1 or matches[0].get('state') != 'uploaded':
        raise UpdateError('Bản cập nhật chưa tải lên đầy đủ.')
    asset = matches[0]
    size, digest = asset.get('size'), asset.get('digest')
    if type(size) is not int or not 0 < size <= MAX_SIZE:
        raise UpdateError('Kích thước tệp cập nhật không hợp lệ.')
    if not isinstance(digest, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise UpdateError('GitHub chưa cung cấp mã SHA-256 hợp lệ.')
    release = Release(tag[1:], size, digest[7:])
    if asset.get('browser_download_url') != release.url:
        raise UpdateError('Đường dẫn tải bản cập nhật không hợp lệ.')
    return release


class _ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if (req.full_url == API or dest.scheme != 'https' or dest.netloc not in
                ('release-assets.githubusercontent.com', 'objects.githubusercontent.com',
                 'github-releases.githubusercontent.com')):
            raise UpdateError('GitHub chuyển hướng đến địa chỉ không được hỗ trợ.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    context = ssl.create_default_context(cafile=certifi.where())
    opener = build_opener(_ReleaseRedirect(), HTTPSHandler(context=context))
    headers = {'User-Agent': f'GPM-Transfer/{VERSION}', 'Accept-Encoding': 'identity'}
    if url == API:
        headers['Accept'] = 'application/vnd.github+json'
    return opener.open(Request(url, headers=headers), timeout=12)


def latest(current=VERSION):
    with _open(API) as response:
        raw = response.read(MAX_METADATA + 1)
    if len(raw) > MAX_METADATA:
        raise UpdateError('Thông tin bản phát hành quá lớn.')
    return parse_release(json.loads(raw), current)


def _matches(path, release):
    if not path.is_file() or path.is_symlink() or path.stat().st_size != release.size:
        return False
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest() == release.digest


def cache_dir():
    return Path(os.environ['LOCALAPPDATA']) / 'GPM Transfer' / 'Updates'


def download(release, folder, progress, cancelled):
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / (release.digest + '.exe')
    if _matches(final, release):
        return final
    # A closed app can leave an incomplete file. Never reuse a partial download.
    for previous in folder.glob('gpm-*.part'):
        try:
            if time.time() - previous.stat().st_mtime > 86400:
                previous.unlink()
        except OSError:
            pass
    digest = hashlib.sha256()
    total = 0
    start = time.monotonic()
    staging = tempfile.NamedTemporaryFile(dir=folder, prefix='gpm-', suffix='.part', delete=False)
    path = Path(staging.name)
    try:
        with staging, _open(release.url) as response:
            while not cancelled():
                if time.monotonic() - start > 600:
                    raise UpdateError('Quá thời gian tải bản cập nhật.')
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > release.size:
                    raise UpdateError('Tệp tải về lớn hơn dự kiến.')
                digest.update(chunk)
                staging.write(chunk)
                progress(total * 100 // release.size)
        if cancelled():
            raise UpdateError('Đã dừng tải.')
        if total != release.size or digest.hexdigest() != release.digest:
            raise UpdateError('Tệp tải về thiếu dữ liệu hoặc sai mã SHA-256.')
        path.replace(final)
        return final
    finally:
        path.unlink(missing_ok=True)


def check_and_download(progress, cancelled):
    try:
        release = latest()
        if release and not cancelled() and getattr(sys, 'frozen', False):
            progress(0)
            download(release, cache_dir(), progress, cancelled)
        return release
    except HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError('GitHub đang giới hạn lượt kiểm tra. Vui lòng thử lại sau.') from exc
        raise UpdateError(f'GitHub trả về HTTP {exc.code}. Vui lòng thử lại sau.') from exc
    except (URLError, http.client.HTTPException, TimeoutError, ConnectionError, ssl.SSLError) as exc:
        raise UpdateError('Không kết nối được GitHub. Hãy kiểm tra mạng và thử lại.') from exc
    except OSError as exc:
        raise UpdateError('Không lưu được bản cập nhật. Kiểm tra dung lượng và quyền ghi.') from exc
    except (ValueError, RecursionError) as exc:
        raise UpdateError('Không đọc được thông tin bản phát hành.') from exc


def install(release, restart):
    if not getattr(sys, 'frozen', False) or version_key(release.version) <= version_key(VERSION):
        raise UpdateError('Chỉ cập nhật bản EXE lên phiên bản mới hơn.')
    folder = cache_dir()
    target = Path(sys.executable)
    if not _matches(folder / (release.digest + '.exe'), release):
        raise UpdateError('Tệp cập nhật đã thay đổi. Hãy tải lại.')
    # The helper must outlive the temporary directory of a PyInstaller one-file app.
    helper = folder / f'UpdateHelper-{VERSION}.exe'
    shutil.copyfile(Path(__file__).with_name('UpdateHelper.exe'), helper)
    env = os.environ.copy()
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    for key in ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QT_QPA_PLATFORM_PLUGIN_PATH'):
        env.pop(key, None)
    subprocess.Popen([str(helper), str(target), str(os.getpid()), release.digest,
                      release.version, 'restart' if restart else 'exit'], cwd=folder, env=env)
