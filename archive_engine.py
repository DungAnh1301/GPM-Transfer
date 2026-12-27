"""Local, streaming ZIP transfers. Only complete results are published."""
from __future__ import annotations

import json
import ntpath
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
import zipfile

_MANIFEST = 'gpm-transfer.json'
_FORMAT = {'format': 'gpm-transfer', 'schema': 1}
_CHUNK = 1024 * 1024
_MAX_META = 65536


class Cancelled(Exception):
    """Cancellation requested by the caller."""


def _check(cancelled):
    if cancelled():
        raise Cancelled('Đã hủy thao tác.')


def _meta(value):
    if not isinstance(value, dict):
        raise ValueError('Thông tin ZIP không hợp lệ.')
    result = {k: value.get(k, '') for k in ('name', 'browser', 'version', 'group')}
    if any(not isinstance(s, str) or (s and not s.isprintable()) for s in result.values()):
        raise ValueError('Thông tin ZIP có ký tự không hợp lệ.')
    if not result['name'].strip():
        raise ValueError('ZIP thiếu tên profile.')
    return result


def _safe_name(name):
    name = re.sub(r'[<>:"/|?*]', '_', name.replace(chr(92), '_')).strip(' .')[:96].rstrip(' .') or 'Profile'
    return '_' + name if ntpath.isreserved(name) else name


def _validate_parts(parts):
    if any(p in ('', '.', '..') or ':' in p or chr(92) in p or ntpath.isreserved(p)
           or len(p.encode('utf-16-le')) > 510 for p in parts):
        raise ValueError('Tên tệp không an toàn hoặc không tương thích Windows.')


def _stat(path):
    st = path.lstat()
    if (stat.S_ISLNK(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400
            or not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode))):
        raise ValueError(f'Không hỗ trợ liên kết hoặc tệp đặc biệt: {path.name}')
    return st


def _path(value, create=False):
    path = Path(os.path.abspath(value))
    for p in (*reversed(path.parents), path):
        try:
            _stat(p)
        except FileNotFoundError:
            if not create:
                raise
            p.mkdir(exist_ok=True)
            _stat(p)
    return path


def _open_read(path):
    if os.name == 'nt':
        # Deny writers and deletions, and open the final component without
        # following reparse points. The file descriptor takes handle ownership.
        import _winapi
        import msvcrt
        h = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 1, 0,
                               _winapi.OPEN_EXISTING, 0x00200000, 0)
        try:
            fd = msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            _winapi.CloseHandle(h)
            raise
    else:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    return os.fdopen(fd, 'rb')


def _stamp(st):
    # On Windows stat(path) adds executable bits by extension, but fstat()
    # cannot infer them from a handle to the same file.
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size, stat.S_IFMT(st.st_mode)


def _unchanged(path, st, fd=None):
    current = _stat(path) if fd is None else os.fstat(fd)
    if _stamp(current) != _stamp(st):
        raise ValueError(f'Dữ liệu đã thay đổi trong lúc nén: {path.name}. Hãy đóng profile và thử lại.')


def scan_source(root, cancelled, include=None):
    """Return the entries and bytes that packing would use, without reading file contents."""
    stack, result = [root], []
    while stack:
        _check(cancelled)
        path = stack.pop()
        st = _stat(path)
        result.append((path, st))
        if stat.S_ISDIR(st.st_mode):
            names = set()
            parent = path.relative_to(root).parts
            with os.scandir(path) as entries:
                for entry in entries:
                    _check(cancelled)
                    if include and not include(parent + (entry.name,),
                                               entry.is_dir(follow_symlinks=False)):
                        continue
                    _validate_parts((entry.name,))
                    key = entry.name.casefold()
                    if key in names:
                        raise ValueError('Thư mục có tên tệp trùng nhau trên Windows.')
                    names.add(key)
                    stack.append(Path(entry.path))
    return result, sum(s.st_size for _, s in result if stat.S_ISREG(s.st_mode))


def _copy(reader, writer, size, done, total, progress, cancelled):
    remaining = size
    while remaining:
        _check(cancelled)
        chunk = reader.read(min(_CHUNK, remaining))
        if not chunk or writer.write(chunk) != len(chunk):
            raise OSError('Không thể sao chép đủ dữ liệu.')
        remaining -= len(chunk)
        done += len(chunk)
        progress(done, total)
    if reader.read(1):
        raise ValueError('Kích thước dữ liệu đã thay đổi.')
    return done


def _publish(temp, parent, base, ext):
    n = 1
    while True:
        final = parent / (base + (f' ({n})' if n > 1 else '') + ext)
        n += 1
        if os.path.lexists(final):
            continue
        try:
            if os.name != 'nt' and ext:
                os.link(temp, final)
                temp.unlink()
            else:
                temp.rename(final)  # Windows never replaces an existing target.
            return final
        except FileExistsError:
            continue


def pack(source: Path, out_dir: Path, metadata: dict, progress, cancelled, *, include=None) -> Path:
    _check(cancelled)
    src = _path(source)
    if not src.is_dir() or Path(out_dir).resolve().is_relative_to(src.resolve()):
        raise ValueError('Chọn thư mục đích nằm ngoài thư mục nguồn.')
    meta = _meta(metadata)
    content = json.dumps(_FORMAT | meta, ensure_ascii=False).encode('utf-8')
    if len(content) > _MAX_META:
        raise ValueError('Thông tin ZIP quá dài.')
    entries, total = scan_source(src, cancelled, include)
    if include is not None and not total:
        raise ValueError(f'“{meta["name"]}” không có tệp phù hợp để nén. Hãy tải lại danh sách.')
    out = _path(out_dir, create=True)
    done = 0
    progress(done, total)
    with tempfile.TemporaryDirectory(dir=out, prefix='.gpm-pack-') as stage:
        temp = Path(stage) / 'partial.zip'
        with zipfile.ZipFile(temp, 'x', zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            zf.writestr(_MANIFEST, content)
            for path, st in entries:
                _check(cancelled)
                rel = path.relative_to(src).as_posix() if path != src else ''
                key = 'data/' + rel
                if stat.S_ISDIR(st.st_mode):
                    zf.mkdir(key)
                    continue
                try:
                    modified = time.localtime(st.st_mtime)[:6]
                except (OSError, OverflowError, ValueError):
                    modified = (1980, 1, 1, 0, 0, 0)
                modified = max((1980, 1, 1, 0, 0, 0), min((2107, 12, 31, 23, 59, 58), modified))
                info = zipfile.ZipInfo(key, modified)
                info.file_size = st.st_size
                info.compress_type, info.compress_level = zipfile.ZIP_DEFLATED, 1
                with _open_read(path) as f, zf.open(info, 'w') as dst:
                    _unchanged(path, st, f.fileno())
                    done = _copy(f, dst, st.st_size, done, total, progress, cancelled)
                    _unchanged(path, st, f.fileno())
        for path, st in entries:
            _check(cancelled)
            _unchanged(path, st)
        return _publish(temp, out, _safe_name(meta['name']), '.zip')


def _inspect(zf, cancelled):
    entries, nodes = [], {}
    manifest = None
    total = files = 0
    for info in zf.infolist():
        _check(cancelled)
        name = info.orig_filename
        directory = info.is_dir()
        kind = stat.S_IFMT(info.external_attr >> 16)
        if (name != info.filename or chr(92) in name or info.flag_bits & 0x61
                or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or info.external_attr & 0x400 or (directory and (info.file_size or info.CRC))
                or kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG)):
            raise ValueError('ZIP chứa liên kết, tệp đặc biệt hoặc dữ liệu không hỗ trợ.')
        if name == _MANIFEST:
            if manifest is not None or info.file_size > _MAX_META:
                raise ValueError('Thông tin ZIP trùng hoặc quá lớn.')
            manifest = info
            continue
        if not name.startswith('data/'):
            raise ValueError('Hãy chọn ZIP được tạo bởi công cụ này.')
        parts = tuple(name.removesuffix('/').split('/')[1:])
        _validate_parts(parts)
        key = tuple(p.casefold() for p in parts)
        if key in nodes:
            raise ValueError('ZIP chứa đường dẫn trùng nhau.')
        nodes[key] = directory
        entries.append((info, parts))
        if not directory:
            files += 1
            total += info.file_size
    if not manifest or not entries:
        raise ValueError('Thiếu thông tin hoặc dữ liệu. Hãy chọn ZIP được tạo bởi công cụ này.')
    for key in nodes:
        if any(nodes.get(key[:i]) is False for i in range(1, len(key))):
            raise ValueError('Đường dẫn tệp và thư mục trong ZIP bị trùng.')
    meta = json.loads(zf.read(manifest).decode('utf-8'))
    data = _meta(meta)
    if (meta.get('format') != _FORMAT['format'] or type(meta.get('schema')) is not int
            or meta['schema'] != 1):
        raise ValueError('Định dạng hoặc phiên bản ZIP không được hỗ trợ.')
    return data | {'bytes': total, 'files': files}, entries


def inspect_zip(path: Path) -> dict:
    """Validate the manifest and directory. Payload CRCs are verified on extraction."""
    with _open_read(_path(path)) as f, zipfile.ZipFile(f) as zf:
        return _inspect(zf, lambda: False)[0]


def selected_entries(entries, include):
    if include:
        entries = [(info, parts) for info, parts in entries if include(parts, info.is_dir())]
    return entries, sum(info.file_size for info, _ in entries)


def extract(path: Path, out_dir: Path, progress, cancelled, *, include=None, save_info=False) -> Path:
    _check(cancelled)
    with _open_read(_path(path)) as f, zipfile.ZipFile(f) as zf:
        meta, entries = _inspect(zf, cancelled)
        entries, total = selected_entries(entries, include)
        if include is not None and not total:
            raise ValueError(f'“{meta["name"]}” không có dữ liệu phù hợp để nhập. Hãy kiểm tra gói gốc.')
        out = _path(out_dir, create=True)
        done = 0
        if total > shutil.disk_usage(out).free:
            raise OSError('Không đủ dung lượng trống để giải nén.')
        progress(done, total)
        with tempfile.TemporaryDirectory(dir=out, prefix='.gpm-unpack-') as stage:
            temp = Path(stage) / 'data'
            temp.mkdir()
            if save_info:
                with (temp / _MANIFEST).open('x', encoding='utf-8') as report:
                    json.dump(_meta(meta), report, ensure_ascii=False, indent=2)
            for info, parts in entries:
                _check(cancelled)
                dest = temp.joinpath(*parts)
                if info.is_dir():
                    with zf.open(info) as src:
                        src.read(1)  # Check local ZIP header for directory entries too.
                    dest.mkdir(parents=True, exist_ok=True)
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, dest.open('xb') as dst:
                    done = _copy(src, dst, info.file_size, done, total, progress, cancelled)
                stamp = time.mktime(info.date_time + (0, 0, -1))
                os.utime(dest, (stamp, stamp))
            _check(cancelled)
            return _publish(temp, out, _safe_name(meta['name']), '')
