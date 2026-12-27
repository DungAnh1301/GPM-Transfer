"""One stored ZIP or RAR around numbered, backwards-compatible profile ZIPs."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
import zipfile

import archive_engine as archive
from gpm_api import Discovery, Profile
import rar_bundle
import transfer


_MANIFEST = 'gpm-bundle.json'
_FORMAT = {'format': 'gpm-bundle', 'schema': 1}
_MAX_MANIFEST = 2 * 1024 * 1024
_MAX_PROFILES = 10000
_INVALID = 'Gói profile không hợp lệ hoặc không đầy đủ.'


def _name(index):
    return f'{index + 1:06d}.zip'


def _span(progress, start, length, total):
    def report(n, size):
        progress(start + length * n // max(size, 1), total)
    return report


def _digest(reader, size, progress, cancelled, writer=None):
    digest = hashlib.sha256()
    done = 0
    while done < size:
        archive._check(cancelled)
        chunk = reader.read(min(size - done, archive._CHUNK))
        if not chunk or (writer and writer.write(chunk) != len(chunk)):
            raise OSError('Không sao chép đủ dữ liệu profile.')
        digest.update(chunk)
        done += len(chunk)
        progress(done, size)
    if reader.read(1):
        raise ValueError(_INVALID)
    return digest.hexdigest()


def pack(profiles: list[Profile], state: Discovery, output: Path, kind: str, progress, cancelled) -> Path:
    """Publish only a complete bundle. ZIP needs space for just one extra profile."""
    archive._check(cancelled)
    count = len(profiles)
    if kind not in ('rar', 'zip') or not 1 <= count <= _MAX_PROFILES:
        raise ValueError('Hãy chọn từ 1 đến 10.000 profile và định dạng ZIP hoặc RAR.')
    if not state.root or output.resolve().is_relative_to(state.root.resolve()):
        raise ValueError('Hãy lưu gói bên ngoài thư mục dữ liệu GPM.')
    out = archive._path(output, create=True)
    total = count * (1250 if kind == 'rar' else 1000)
    progress(0, total)
    records = []
    record_bytes = 0
    with tempfile.TemporaryDirectory(dir=out, prefix='.gpm-bundle-') as tmp:
        stage = Path(tmp)
        result = stage / ('bundle.' + kind)
        parts = stage / 'parts'
        parts.mkdir()
        last_check = float('-inf')
        with (zipfile.ZipFile(result, 'x', compression=zipfile.ZIP_STORED, allowZip64=True)
              if kind == 'zip' else nullcontext()) as outer:
            for index, profile in enumerate(profiles):
                archive._check(cancelled)
                if time.monotonic() - last_check > 1.5:
                    active = transfer.busy_folders()
                    last_check = time.monotonic()
                offset = index * 1000
                path = transfer.archive_profile(profile, state, stage / 'work',
                                                _span(progress, offset, 850, total), cancelled, active)
                meta = archive.inspect_zip(path)
                size = path.stat().st_size
                member = zipfile.ZipInfo(_name(index))
                member.file_size = size  # ZipFile.open automatically switches to Zip64 when needed.
                with archive._open_read(path) as src, (outer.open(member, 'w') if outer else nullcontext()) as dst:
                    digest = _digest(src, size, _span(progress, offset + 850, 150, total), cancelled, dst)
                record = dict(meta, size=size, sha256=digest)
                record_bytes += len(json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode())
                if record_bytes > _MAX_MANIFEST:
                    raise ValueError('Thông tin gói quá lớn. Hãy chọn ít profile hơn.')
                records.append(record)
                if outer:
                    path.unlink()
                else:
                    path.rename(parts / member.filename)

            archive._check(cancelled)
            raw = json.dumps(dict(_FORMAT, profiles=records), ensure_ascii=False, separators=(',', ':')).encode()
            if len(raw) > _MAX_MANIFEST:
                raise ValueError('Thông tin gói quá lớn. Hãy chọn ít profile hơn.')
            if outer:
                outer.writestr(_MANIFEST, raw)
            else:
                (parts / _MANIFEST).write_bytes(raw)
                rar_bundle.create(parts, result, _span(progress, count * 1000, count * 250, total), cancelled)
        archive._check(cancelled)
        base = f'GPM-{count}-profiles-' + time.strftime('%Y%m%d-%H%M%S')
        return archive._publish(result, out, base, '.' + kind)


def _parse(raw):
    if len(raw) > _MAX_MANIFEST:
        raise ValueError(_INVALID)
    data = json.loads(raw.decode('utf-8'))
    if (not isinstance(data, dict) or data.get('format') != _FORMAT['format']
            or type(data.get('schema')) is not int or data['schema'] != _FORMAT['schema']):
        raise ValueError(_INVALID)
    records = data.get('profiles')
    if not isinstance(records, list) or not 1 <= len(records) <= _MAX_PROFILES:
        raise ValueError(_INVALID)
    metadata = []
    for row in records:
        if (not isinstance(row, dict) or not isinstance(row.get('sha256'), str)
                or not re.fullmatch('[0-9a-f]{64}', row['sha256'])
                or any(type(row.get(k)) is not int or row[k] < 0 for k in ('bytes', 'files', 'size'))
                or not row['size']):
            raise ValueError(_INVALID)
        metadata.append(dict(archive._meta(row), bytes=row['bytes'], files=row['files']))
    return records, metadata


@contextmanager
def _read(path, cancelled):
    """Keep the input locked through verification and use, including legacy ZIPs."""
    archive._check(cancelled)
    with archive._open_read(archive._path(path)) as stream:
        if path.suffix.lower() == '.rar':
            records, metadata = _parse(rar_bundle.read_manifest(path))
            yield None, records, metadata, None
            return
        with zipfile.ZipFile(stream) as outer:
            if _MANIFEST not in outer.namelist():
                meta, entries = archive._inspect(outer, cancelled)
                yield outer, None, [meta], entries
                return
            members = outer.infolist()
            if len(members) > _MAX_PROFILES + 1 or outer.getinfo(_MANIFEST).file_size > _MAX_MANIFEST:
                raise ValueError(_INVALID)
            for info in members:
                archive._check(cancelled)
                if (info.orig_filename != info.filename or info.flag_bits & 0x61 or info.external_attr & 0x410
                        or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                        or info.compress_type != zipfile.ZIP_STORED or info.file_size != info.compress_size):
                    raise ValueError(_INVALID)
            records, metadata = _parse(outer.read(_MANIFEST))
            if len(members) != len(records) + 1:
                raise ValueError(_INVALID)
            sizes = {info.filename: info.file_size for info in members}
            if any(sizes.get(_name(i)) != row['size'] for i, row in enumerate(records)):
                raise ValueError(_INVALID)
            yield outer, records, metadata, None


def inspect_file(path: Path) -> list[dict]:
    """Read just the manifest and index. Payloads are checked before use."""
    with _read(path, lambda: False) as (_, _, metadata, _):
        return metadata


def preview_file(path: Path, cancelled):
    """Keep original metadata for verification, show only usable bytes for legacy ZIPs."""
    with _read(path, cancelled) as (_, _, metadata, legacy):
        if legacy is not None:
            return metadata, [archive.selected_entries(legacy, transfer.portable_entry)[1]]
        return metadata, [row['bytes'] if row['files'] else 0 for row in metadata]


def _verify(zf, expected, progress, cancelled):
    meta, entries = archive._inspect(zf, cancelled)
    if meta != expected:
        raise ValueError(_INVALID)
    # Check local headers and CRCs before the caller can import even the first profile.
    done = 0
    for info, _ in entries:
        archive._check(cancelled)
        with zf.open(info) as src:
            remaining = info.file_size
            while remaining:
                archive._check(cancelled)
                chunk = src.read(min(remaining, archive._CHUNK))
                if not chunk:
                    raise ValueError(_INVALID)
                remaining -= len(chunk)
                done += len(chunk)
                progress(done, meta['bytes'])
            if src.read(1):
                raise ValueError(_INVALID)


@contextmanager
def open_profiles(path: Path, expected: list[dict], staging_parent: Path, progress, cancelled):
    """Yield clean, ordered ZIP paths for the lifetime of the context only."""
    with _read(path, cancelled) as (outer, records, metadata, _):
        if metadata != expected:
            raise ValueError('Gói đã thay đổi. Vui lòng chọn lại tệp.')
        total = len(metadata) * 1000
        progress(0, total)
        if records is None:
            _verify(outer, metadata[0], _span(progress, 0, total, total), cancelled)
            progress(total, total)
            archive._check(cancelled)
            yield [(path, metadata[0])]
            return

        parent = archive._path(staging_parent, create=True)
        if sum(row['size'] for row in records) > shutil.disk_usage(parent).free:
            raise OSError('Không đủ dung lượng trống để mở gói profile.')
        with tempfile.TemporaryDirectory(dir=parent, prefix='.gpm-profiles-') as tmp:
            stage = Path(tmp)
            first = 0
            if outer is None:
                first = 250
                rar_bundle.unpack(path, stage, len(records), _span(progress, 0, total // 4, total), cancelled)
                if _parse((stage / _MANIFEST).read_bytes())[0] != records:
                    raise ValueError(_INVALID)
            result = []
            for index, row in enumerate(records):
                archive._check(cancelled)
                name = _name(index)
                member = stage / name
                offset = first * len(records) + (1000 - first) * index
                report = _span(progress, offset, 500 - first, total)
                if outer is not None:
                    with outer.open(name) as src, member.open('xb') as dst:
                        digest = _digest(src, row['size'], report, cancelled, dst)
                else:
                    with archive._open_read(archive._path(member)) as src:
                        digest = _digest(src, row['size'], report, cancelled)
                if digest != row['sha256']:
                    raise ValueError(f'Sai mã SHA-256 của profile thứ {index+1}. Hãy kiểm tra lại bản sao.')
                with archive._open_read(member) as src, zipfile.ZipFile(src) as zf:
                    _verify(zf, metadata[index], _span(progress, offset + 500 - first, 500, total), cancelled)
                result.append((member, metadata[index]))
            progress(total, total)
            archive._check(cancelled)
            yield result
