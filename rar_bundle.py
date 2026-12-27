"""A single RAR5 envelope for the already compressed GPM Transfer ZIPs.

WinRAR creates the envelope. The reader accepts only our flat, stored format
(https://www.rarlab.com/technote.htm), so the receiving PC needs no archiver.
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from zlib import crc32

from archive_engine import _check, _open_read, _path, _stat

_MANIFEST = 'gpm-bundle.json'
_MAX_MANIFEST = 2 * 1024 * 1024
_MAX_FILES = 10000
_MAGIC = b'Rar!\x1a\x07\x01\x00'
_INVALID = 'RAR không hợp lệ. Hãy dùng tệp do GPM Transfer tạo và giữ nguyên nội dung.'


def _rar_exe():
    if os.name != 'nt':
        return None
    import winreg
    locations = [Path(os.environ[key]) / 'WinRAR' for key in ('ProgramFiles', 'ProgramFiles(x86)')
                 if os.environ.get(key)]
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            path = r'Software\Microsoft\Windows\CurrentVersion\App Paths\WinRAR.exe'
            with winreg.OpenKey(hive, path) as key:
                locations.append(Path(winreg.QueryValueEx(key, '')[0].strip('"')).parent)
        except OSError:
            continue
    for folder in locations:
        exe = folder / 'Rar.exe'
        if exe.is_absolute() and exe.is_file():
            return exe
    return None


def can_create() -> bool:
    return _rar_exe() is not None


def _names(count):
    if type(count) is not int or not 1 <= count <= _MAX_FILES:
        raise ValueError('Số lượng profile trong RAR không hợp lệ.')
    return [_MANIFEST] + [f'{i:06d}.zip' for i in range(1, count + 1)]


def _run_rar(exe, source, result, total, progress, cancelled):
    # Flat, single-volume RAR5 Store with CRC32 and no extra headers or streams.
    args = [exe, 'a', '-cfg-', '-inul', '-m0', '-s-', '-htc', '-ts-', '-qo-', '-ep',
            '-r-', '-o-', result, _MANIFEST, '*.zip']
    progress(0, total)
    _check(cancelled)
    with subprocess.Popen(args, cwd=source, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            last, updated = 0, time.monotonic()
            while proc.poll() is None:
                _check(cancelled)
                try:
                    proc.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    size = result.stat().st_size if result.exists() else 0
                    if size > last:
                        last, updated = size, time.monotonic()
                        progress(min(size, total), total)
                    elif time.monotonic() - updated > 600:
                        raise TimeoutError('WinRAR không ghi thêm dữ liệu trong 10 phút.')
        finally:
            if proc.poll() is None:
                proc.kill()
        _check(cancelled)
        if proc.returncode:
            raise OSError(f'WinRAR báo lỗi {proc.returncode}. Kiểm tra quyền ghi và dung lượng trống.')


def create(source: Path, target: Path, progress, cancelled) -> None:
    """Wrap a staging directory in one new RAR. Never append to an existing file."""
    _check(cancelled)
    exe = _rar_exe()
    if not exe:
        raise FileNotFoundError('Cần cài WinRAR để tạo RAR. Bạn cũng có thể chọn định dạng ZIP.')
    source = _path(source)
    parent = _path(target.parent)
    if os.path.lexists(target):
        raise FileExistsError(target)
    inputs = {p.name: _stat(p).st_size for p in source.iterdir()}
    names = _names(len(inputs) - 1)
    if (inputs.keys() != set(names) or inputs[_MANIFEST] > _MAX_MANIFEST
            or any(not (source / name).is_file() for name in names)):
        raise ValueError('Danh sách tệp tạm để tạo RAR không hợp lệ.')
    total = sum(inputs.values())
    if total > shutil.disk_usage(parent).free:
        raise OSError('Không đủ dung lượng trống để tạo RAR.')
    with tempfile.TemporaryDirectory(prefix='.gpm-rar-', dir=parent) as folder:
        staging = Path(folder) / 'bundle.rar'
        _run_rar(exe, source, staging, total, progress, cancelled)
        # Refuse to publish if this version of WinRAR produced an unsupported layout.
        with _open_read(staging) as stream:
            index = _index(stream, cancelled)
            if {name: item.size for name, item in index.items()} != inputs:
                raise ValueError('Danh sách tệp trong RAR khác bản gốc.')
        progress(total, total)
        _check(cancelled)
        staging.rename(target)  # Rar.exe runs only on Windows, where rename never replaces.


@dataclass(frozen=True)
class _Member:
    offset: int
    size: int
    crc: int


def _read(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise ValueError(_INVALID)
    return data


def _vint(stream, prefix=None):
    value = 0
    for shift in range(0, 64, 7):
        byte = _read(stream, 1)[0]
        if prefix is not None:
            prefix.append(byte)
        value |= (byte & 127) << shift
        if byte < 128 and value < (1 << 64):
            return value
    raise ValueError(_INVALID)


def _header(stream):
    checksum = int.from_bytes(_read(stream, 4), 'little')
    prefix = bytearray()
    size = _vint(stream, prefix)
    # Only short fixed names and no extra records are allowed in our RARs.
    if len(prefix) > 3 or not 3 <= size <= 256:
        raise ValueError(_INVALID)
    data = _read(stream, size)
    if crc32(prefix + data) != checksum:
        raise ValueError(_INVALID)
    return data


def _index(stream, cancelled):
    length = os.fstat(stream.fileno()).st_size
    if _read(stream, 8) != _MAGIC or _header(stream) not in (b'\x01\x04\0', b'\x01\0\0'):
        raise ValueError(_INVALID)
    members = {}
    while True:
        _check(cancelled)
        raw = _header(stream)
        if raw in (b'\x05\x04\0', b'\x05\0\0'):
            break
        header = BytesIO(raw)
        # File header + data flag only. No links, extra fields or split volumes.
        if _vint(header) != 2 or _vint(header) != 2 or len(members) > _MAX_FILES:
            raise ValueError(_INVALID)
        size = _vint(header)
        if (_vint(header) != 4 or _vint(header) != size or _vint(header) & 0x410
                or size > length - stream.tell()):
            raise ValueError(_INVALID)
        checksum = int.from_bytes(_read(header, 4), 'little')
        # Compression method 0 (Store), non-solid, Windows host.
        if _vint(header) & 0x3C0 or _vint(header) != 0:
            raise ValueError(_INVALID)
        name_size = _vint(header)
        name = header.read()
        if len(name) != name_size or not re.fullmatch(rb'gpm-bundle\.json|[0-9]{6}\.zip', name):
            raise ValueError(_INVALID)
        name = name.decode('ascii')
        if name in members or (name == _MANIFEST and size > _MAX_MANIFEST):
            raise ValueError(_INVALID)
        members[name] = _Member(stream.tell(), size, checksum)
        stream.seek(size, os.SEEK_CUR)
    if stream.tell() != length or members.keys() != set(_names(len(members) - 1)):
        raise ValueError(_INVALID)
    return members


def _copy(stream, member, output, done, total, progress, cancelled):
    stream.seek(member.offset)
    remaining, crc = member.size, 0
    while remaining:
        _check(cancelled)
        data = _read(stream, min(remaining, 1024 * 1024))
        crc = crc32(data, crc)
        if output.write(data) != len(data):
            raise OSError('Ghi tệp từ RAR không hoàn tất.')
        remaining -= len(data)
        done += len(data)
        progress(done, total)
    if crc != member.crc:
        raise ValueError('Sai mã CRC trong RAR. Hãy kiểm tra lại bản sao.')
    return done


def read_manifest(path: Path) -> bytes:
    with _open_read(_path(path)) as stream:
        item = _index(stream, lambda: False)[_MANIFEST]
        output = BytesIO()
        _copy(stream, item, output, 0, item.size, lambda *_: None, lambda: False)
        return output.getvalue()


def unpack(path: Path, dest: Path, count: int, progress, cancelled) -> None:
    """Extract to a caller-owned empty staging folder. Generate all output names."""
    _check(cancelled)
    names = _names(count)
    dest = _path(dest)
    if any(dest.iterdir()):
        raise ValueError('Cần thư mục tạm trống để mở RAR.')
    with _open_read(_path(path)) as stream:
        index = _index(stream, cancelled)
        if len(index) != len(names):
            raise ValueError('Số lượng profile không khớp thông tin RAR.')
        total = sum(item.size for item in index.values())
        if total > shutil.disk_usage(dest).free:
            raise OSError('Không đủ dung lượng trống để mở RAR.')
        progress(0, total)
        created, done = [], 0
        try:
            for name in names:
                _check(cancelled)
                file = dest / name
                with file.open('xb') as output:
                    created.append(file)
                    done = _copy(stream, index[name], output, done, total, progress, cancelled)
            _check(cancelled)
        except BaseException:
            for file in created:
                file.unlink(missing_ok=True)
            raise
