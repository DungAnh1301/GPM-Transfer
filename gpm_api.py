"""Discover local GPM-Login v4 installations, profiles and storage, read-only."""

from __future__ import annotations

import ctypes
import http.client
import json
import ntpath
import os
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    folder: str
    browser: str
    version: str
    group: str


@dataclass(frozen=True)
class Discovery:
    port: int
    root: Path | None
    profiles: list[Profile]


class GpmError(RuntimeError):
    """A message that can be shown in the Vietnamese UI."""


def _install_dirs() -> Iterator[Path]:
    if psutil:
        for process in psutil.process_iter(['name']):
            if (process.info['name'] or '').lower() == 'gpmlogin.exe':
                try:
                    exe = process.exe()
                except (psutil.Error, OSError):
                    continue
                if exe:
                    yield Path(exe).parent
    if base := os.environ.get('LOCALAPPDATA'):
        yield Path(base) / 'Programs' / 'GPMLogin'
        yield Path(base) / 'GPMLogin'
    for key in ('ProgramFiles', 'ProgramFiles(x86)'):
        if base := os.environ.get(key):
            yield Path(base) / 'GPMLogin'


def _ports() -> Iterator[int]:
    for install in dict.fromkeys(_install_dirs()):
        try:
            with (install / 'api_port.dat').open('rb') as stream:
                value = stream.read(32).decode('utf-8-sig').strip()
            if value.isascii() and value.isdecimal() and 0 < int(value) <= 65535:
                yield int(value)
        except (OSError, UnicodeError):
            continue
    yield 19995


_PAGE_SIZE = 200
_MAX_RESPONSE = 8 * 1024 * 1024


def _get(port: int, endpoint: str) -> dict:
    # Never route private profile metadata through a proxy or follow a redirect.
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request('GET', '/api/v3/' + endpoint,
                           headers={'Accept': 'application/json', 'Connection': 'close'})
        with connection.getresponse() as response:
            if response.status != 200:
                raise GpmError(f'API GPM trả về HTTP {response.status} ở cổng {port}.')
            data = response.read(_MAX_RESPONSE + 1)
            if len(data) > _MAX_RESPONSE:
                raise GpmError('Phản hồi của GPM vượt quá dung lượng cho phép.')
            payload = json.loads(data)
    except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
        raise GpmError(f'Không đọc được API GPM ở cổng {port}.') from exc
    finally:
        connection.close()
    if (not isinstance(payload, dict) or payload.get('success') is not True
            or not isinstance(payload.get('data'), list)):
        raise GpmError(f'Cổng {port} không trả về danh sách hợp lệ từ API v3 của GPM.')
    return payload


def _string(value: object) -> str:
    return str(value) if type(value) in (str, int) else ''


def _groups(port: int) -> dict[str, str]:
    try:
        rows = _get(port, 'groups')['data']
    except GpmError:
        return {}
    return {_string(row.get('id')): _string(row.get('name'))
            for row in rows if isinstance(row, dict) and _string(row.get('id'))}


def _page(port: int, number: int) -> dict:
    return _get(port, f'profiles?page={number}&per_page={_PAGE_SIZE}&sort=0')


def _profiles(port: int, first: dict, report: Callable[[str], None]) -> list[Profile]:
    groups = _groups(port)
    profiles: dict[str, Profile] = {}
    previous_total = None
    for number in range(1, 10001):
        payload = first if number == 1 else _page(port, number)
        paging = payload.get('pagination') or {}
        if not isinstance(paging, dict):
            raise GpmError('Dữ liệu phân trang của GPM không hợp lệ.')
        try:
            total = int(paging['total']) if paging.get('total') is not None else None
            pages = int(paging.get('total_page') or 0)
            current = int(paging.get('page', number))
        except (TypeError, ValueError, OverflowError) as exc:
            raise GpmError('Không đọc được số trang từ GPM.') from exc
        rows = payload['data']
        if current != number or (previous_total is not None and previous_total != total):
            raise GpmError('Danh sách profile vừa thay đổi. Hãy tải lại danh sách.')
        previous_total = total
        for row in rows:
            if not isinstance(row, dict) or not (pid := _string(row.get('id'))):
                raise GpmError('GPM trả về một profile thiếu ID.')
            if pid in profiles:
                raise GpmError('GPM trả về ID trùng nhau. Hãy tải lại danh sách.')
            group_id = _string(row.get('group_id'))
            profiles[pid] = Profile(
                id=pid, name=_string(row.get('name')) or pid,
                folder=_string(row.get('profile_path')),
                browser=_string(row.get('browser_type')),
                version=_string(row.get('browser_version')),
                group=groups.get(group_id) or group_id,
            )
        count = len(profiles)
        summary = f'{count}/{total}' if total is not None else str(count)
        report(f'Đã tải {summary} profile từ GPM')
        if total is not None and count == total:
            return list(profiles.values())
        if not rows or (pages and number >= pages) or (
                total is None and not pages and len(rows) < _PAGE_SIZE):
            if total is None:
                return list(profiles.values())
            raise GpmError('Chưa tải đủ profile từ GPM. Hãy tải lại danh sách.')
    raise GpmError('GPM trả về quá nhiều trang. Hãy kiểm tra lại API.')


def _safe_path(path: Path) -> bool:
    # Reject UNC, drive-relative paths, alternate data streams and path aliases.
    if path.anchor.startswith(('\\\\', '//')) or (path.anchor and not path.is_absolute()):
        return False
    names = path.parts[1:] if path.anchor else path.parts
    return bool(names) and all(
        part != '..' and not ntpath.isreserved(part) and '\\' not in part
        for part in names
    )


def _directory(path: Path) -> bool:
    """Check each ancestor before touching the next one, never follow a junction."""
    if not path.is_absolute() or not _safe_path(path):
        return False
    current = Path(path.anchor)
    try:
        for part in path.parts[1:]:
            current /= part
            info = current.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return False
    except (ValueError, OSError):
        return False
    return True


def folder_for(profile: Profile, root: Path | None) -> Path | None:
    """Return only existing profile directories strictly below a known root."""
    if not root or not profile.folder:
        return None
    base, sub = Path(root), Path(profile.folder)
    if not base.is_absolute() or not _safe_path(base) or not _safe_path(sub):
        return None
    target = base / sub
    if target == base or not target.is_relative_to(base):
        return None
    return target if _directory(target) else None


def _fixed_drives() -> Iterator[Path]:
    if os.name == 'nt':
        for drive in os.listdrives():
            # DRIVE_FIXED only. Never crawl mapped drives or removable storage.
            if ctypes.windll.kernel32.GetDriveTypeW(drive) == 3:
                yield Path(drive)


def _candidates(profiles: list[Profile]) -> Iterator[Path]:
    for profile in profiles:
        path = Path(profile.folder)
        if path.is_absolute() and _safe_path(path):
            yield path.parent
    home = Path.home()
    for base in (*_fixed_drives(), home, home / 'Documents', home / 'Desktop'):
        if base != Path(base.anchor) and not _directory(base):
            continue
        try:
            for child in base.iterdir():
                if 'gpm' in child.name.lower() or 'profile' in child.name.lower():
                    yield child
                    yield child / 'Profiles'
                    yield child / 'GPM'
                    yield child / 'GPM_Profiles'
        except OSError:
            continue


def _has_marker(path: Path) -> bool:
    # Inspect the storage marker's metadata only. Never open it or follow a link.
    try:
        info = (path / 'profile_data.db').lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _child_dirs(parent: Path, limit: int) -> Iterator[Path]:
    # Keep the fallback bounded even in a directory with many thousands of files.
    try:
        with os.scandir(parent) as entries:
            for entry in islice(entries, limit):
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                skip = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_SYSTEM
                if (stat.S_ISDIR(info.st_mode)
                        and not getattr(info, 'st_file_attributes', 0) & skip):
                    yield Path(entry.path)
    except OSError:
        return


def _custom_roots() -> Iterator[Path]:
    """Look only one and two levels below each local drive, without recursion."""
    skip = {'windows', 'program files', 'program files (x86)', 'programdata',
            'system volume information', '$recycle.bin', 'recovery'}
    for drive in _fixed_drives():
        parents = []
        for path in _child_dirs(drive, 400):
            if path.name.lower() in skip:
                continue
            if _has_marker(path):
                yield path
            else:
                parents.append(path)
        remaining = 2048
        for parent in parents:
            if remaining <= 0:
                break
            for child in _child_dirs(parent, min(remaining, 128)):
                remaining -= 1
                if _has_marker(child):
                    yield child


def _find_root(profiles: list[Profile]) -> Path | None:
    # Prefer a match with multiple real API folder references over directory names.
    samples = list({p.folder: p for p in profiles if p.folder and _safe_path(Path(p.folder))}.values())
    if len(samples) > 12:
        samples = [samples[i * (len(samples) - 1) // 11] for i in range(12)]
    found: list[tuple[tuple[int, bool], Path]] = []
    for candidates in (_candidates(profiles), _custom_roots()):
        for path in dict.fromkeys(candidates):
            if not _directory(path):
                continue
            score = sum(folder_for(p, path) is not None for p in samples)
            marker = _has_marker(path)
            if score or (marker and not samples):
                found.append(((score, marker), path))
        if found:
            break
    if not found:
        return None
    best = max(score for score, _ in found)
    winners = [path for score, path in found if score == best]
    # A copied root on a second drive must not silently win a tie.
    return winners[0] if len(winners) == 1 else None


def discover(port: int | None = None, root: Path | None = None,
             progress: Callable[[str], None] | None = None) -> Discovery:
    """Load GPM profiles. Call from a worker thread. A missing root needs user input."""
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise GpmError('Cổng API phải là số từ 1 đến 65535.')
    if root is not None:
        root = Path(root)
        if not _directory(root):
            raise GpmError('Thư mục GPM không hợp lệ. Hãy chọn thư mục lưu profile trên máy.')
    report = progress or (lambda _message: None)
    ports = [port] if port is not None else list(dict.fromkeys(_ports()))
    for candidate in ports:
        report(f'Đang kết nối GPM ở cổng {candidate}…')
        try:
            first = _page(candidate, 1)
        except GpmError:
            continue
        profiles = _profiles(candidate, first, report)
        report('Đang tìm thư mục lưu profile…')
        if root is None:
            root = _find_root(profiles)
        return Discovery(candidate, root, profiles)
    tried = ', '.join(map(str, ports))
    raise GpmError(f'Không kết nối được GPM ở cổng {tried}. Mở GPM-Login và kiểm tra cổng trong mục Tài liệu API.')
