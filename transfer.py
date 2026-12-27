"""Local GPM profile backup and non-destructive registration of new profiles."""
from __future__ import annotations

import http.client
import json
import os
import re
import tempfile
from pathlib import Path

import psutil
import archive_engine as archive
from gpm_api import Discovery, Profile, discover, folder_for


def portable_entry(parts, directory):
    """Only known portable user files, never browser login or website state."""
    names = tuple(part.casefold() for part in parts)
    if not names:
        return directory
    if names[0] == 'default' or re.fullmatch(r'profile [0-9]+', names[0]):
        names = names[1:]
    if directory:
        return not names or names == ('bookmarkbackups',)
    if len(names) == 1:
        return names[0] in ('bookmarks', 'bookmarks.bak', 'custom dictionary.txt', 'persdict.dat')
    return (len(names) == 2 and names[0] == 'bookmarkbackups'
            and names[1].startswith('bookmarks-') and names[1].endswith(('.jsonlz4', '.json')))


def busy_folders() -> set[Path]:
    """Identify data directories in use without closing applications."""
    result = set()
    for p in psutil.process_iter(['name']):
        name = (p.info['name'] or '').casefold()
        if not any(brand in name for brand in ('chrome', 'chromium', 'firefox', 'gpm_browser', 'gpm-browser', 'orbita', 'msedge')):
            continue
        try:
            args = p.cmdline()
        except (OSError, psutil.Error):
            continue
        for i, arg in enumerate(args):
            key, eq, val = arg.partition('=')
            if key.casefold() not in ('--user-data-dir', '-profile', '--profile'):
                continue
            if not eq and i + 1 < len(args):
                val = args[i + 1]
            path = Path(val.strip('"'))
            if path.is_absolute():
                result.add(path)
    return result


def in_use(folder: Path, busy: set[Path]) -> bool:
    return any(x == folder or x.is_relative_to(folder) for x in busy)


NO_FILES = 'Không có tệp phù hợp'
UNREADABLE = 'Không đọc được'


def source_status(state: Discovery, cancelled=lambda: False) -> dict[str, tuple[Path | None, str]]:
    busy = busy_folders()
    result = {}
    for p in state.profiles:
        archive._check(cancelled)
        path = folder_for(p, state.root)
        if not path:
            status = 'Thiếu thư mục'
        elif in_use(path, busy):
            status = 'Đang mở'
        else:
            try:
                _, size = archive.scan_source(path, cancelled, portable_entry)
                status = 'Sẵn sàng' if size else NO_FILES
            except (OSError, ValueError):
                status = UNREADABLE
        result[p.id] = path, status
    return result


def archive_profile(profile: Profile, state: Discovery, output: Path, progress, cancelled,
                    active: set[Path] | None = None) -> Path:
    src = folder_for(profile, state.root)
    if not src:
        raise ValueError('Không tìm thấy thư mục cục bộ của profile. Hãy tải lại danh sách.')
    if in_use(src, busy_folders() if active is None else active):
        raise ValueError('Profile đang mở. Hãy đóng trong GPM rồi thử lại.')
    dest = output.resolve()
    if state.root and dest.is_relative_to(state.root.resolve()):
        raise ValueError('Hãy lưu gói bên ngoài thư mục dữ liệu GPM.')
    return archive.pack(src, dest, dict(name=profile.name, browser=profile.browser,
                                       version=profile.version, group=profile.group), progress, cancelled,
                        include=portable_entry)


def _create(port: int, name: str, info: dict) -> Profile:
    kind = info['browser'].strip().casefold()
    if kind not in ('chrome', 'chromium', 'firefox'):
        raise ValueError('Trình duyệt chưa hỗ trợ. Hãy dùng Giải nén ra thư mục.')
    firefox = kind == 'firefox'
    payload = dict(profile_name=name, browser_core='firefox' if firefox else 'chromium',
                   browser_name='Firefox' if firefox else 'Chrome')
    version = info.get('version', '')
    if version:
        if not re.fullmatch(r'[0-9]{1,5}(?:[.][0-9]{1,7}){0,4}', version):
            raise ValueError('Phiên bản trình duyệt không hợp lệ.')
        payload.update(browser_version=version, is_random_browser_version=False)
    group = info.get('group', '').strip()
    if group and not group.isdecimal() and len(group) <= 120 and group.isprintable():
        payload['group_name'] = group
    con = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
    try:
        con.request('POST', '/api/v3/profiles/create', json.dumps(payload).encode(),
                    {'Content-Type': 'application/json', 'Connection': 'close'})
        with con.getresponse() as response:
            if response.status != 200:
                raise ValueError(f'GPM báo HTTP {response.status}. Kiểm tra profile mới trong GPM.')
            data = json.loads(response.read(1024 * 1024))
    except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError('Mất kết nối khi tạo profile. Kiểm tra danh sách GPM trước khi thử lại.') from exc
    finally:
        con.close()
    if not isinstance(data, dict) or data.get('success') is not True or not isinstance(data.get('data'), dict):
        raise RuntimeError('GPM từ chối tạo profile. Kiểm tra nhóm và phiên bản trình duyệt trên máy đích.')
    row = data['data']
    ref = row.get('profile_path')
    pid = row.get('id')
    if (type(pid) not in (int, str) or not pid or not str(pid).strip() or not str(pid).isprintable()
            or not isinstance(ref, str) or not ref or row.get('name') != name):
        raise RuntimeError('GPM chưa xác nhận đúng profile mới. Hãy kiểm tra trong GPM.')
    return Profile(str(row['id']), name, ref, info['browser'], version, group)


def new_name(name: str, existing: set[str]) -> str:
    name = name.strip()
    if not name or len(name) > 200 or not name.isprintable():
        raise ValueError('Tên profile không hợp lệ.')
    candidate = name
    index = 2
    while candidate.casefold() in existing:
        candidate = f'{name} ({index})'
        index += 1
    return candidate


class Restore:
    """Restore to new local profiles. Never write to any existing profile."""
    def __init__(self, state: Discovery):
        root = state.root
        if not root or not root.is_dir() or not (root / 'profile_data.db').is_file():
            raise ValueError('Chọn đúng thư mục GPM chứa profile_data.db trong Thiết lập.')
        fresh = discover(port=state.port, root=root)
        if fresh.profiles and not any(folder_for(p, root) for p in fresh.profiles):
            raise ValueError('Thư mục GPM không khớp với API. Kiểm tra đường dẫn trong Thiết lập.')
        self.root, self.port = root, state.port
        self.names = {p.name.casefold() for p in fresh.profiles}
        self.ids = {p.id.casefold() for p in fresh.profiles}
        self.reserved = {root / p.folder for p in fresh.profiles if p.folder}
        self.reserved.update(root.iterdir())

    def restore(self, path: Path, info: dict, progress, cancelled) -> Path:
        if archive.inspect_zip(path) != info:
            raise ValueError('ZIP đã thay đổi. Vui lòng chọn lại tệp.')
        name = new_name(info['name'], self.names)
        # Verify the archive before issuing the only modifying API call.
        with tempfile.TemporaryDirectory(dir=self.root, prefix='.gpm-transfer-') as staging:
            ready = archive.extract(path, Path(staging), progress, cancelled, include=portable_entry)
            if cancelled():
                raise archive.Cancelled()
            p = _create(self.port, name, info)
            self.names.add(name.casefold())
            try:
                root = self.root
                target = root / p.folder
                relative = Path(p.folder)
                if (not relative.is_absolute() and (relative.anchor or len(relative.parts) != 1)):
                    raise ValueError('Đường dẫn GPM không hợp lệ.')
                if (p.id.casefold() in self.ids or target in self.reserved or target.parent != root
                        or target == Path(staging) or target.name in ('.', '..')
                        or os.path.isreserved(target.name) or target.name.casefold() == 'profile_data.db'):
                    raise ValueError('GPM trả về thư mục không an toàn hoặc đã có sẵn.')
                self.ids.add(p.id.casefold())
                self.reserved.add(target)
                created_empty = os.path.lexists(target)
                if created_empty:
                    if folder_for(p, root) != target:
                        raise ValueError('Đường dẫn thư mục mới không hợp lệ.')
                    if in_use(target, busy_folders()):
                        raise ValueError('Profile mới đang mở.')
                    if any(target.iterdir()):
                        raise ValueError('Thư mục mới đã có dữ liệu. Tool giữ nguyên nội dung này.')
                    target.rmdir()  # empty, freshly created directory only
                try:
                    ready.rename(target)  # same volume, refuses replacement on Windows
                except OSError:
                    if created_empty and not os.path.lexists(target):
                        target.mkdir()
                    raise
            except (ValueError, OSError) as exc:
                raise RuntimeError(f'GPM đã tạo “{name}” nhưng chưa nhận dữ liệu. {exc} Gói gốc vẫn còn.') from exc
        return target

