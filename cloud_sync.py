"""Opt-in exchange through a folder already synchronized by the user's cloud client."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
from threading import Event, Thread
from queue import SimpleQueue
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from PySide6.QtCore import QObject, QTimer, Signal

import archive_engine as archive

_CHUNK = 4 * 1024 * 1024
_TTL = 120
_ROOM = 'GPM-Transfer-v1'


@dataclass(frozen=True)
class Peer:
    alias: str
    fingerprint: str
    seen: int
    key: str


@dataclass(frozen=True)
class Parcel:
    id: str
    sender: str
    fingerprint: str
    name: str
    size: int
    created: int
    key: str = ''


def _dpapi(data: bytes, protect: bool):
    """Bind only this app's generated device key to the current Windows user."""
    class Blob(ctypes.Structure):
        _fields_ = [('size', ctypes.c_uint32), ('data', ctypes.c_void_p)]

    buffer = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    api = ctypes.WinDLL('crypt32', use_last_error=True)
    operation = api.CryptProtectData if protect else api.CryptUnprotectData
    if not operation(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(result)):
        raise OSError('Không mở được khóa thiết bị của tài khoản Windows này.')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def _device_key(path: Path):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = X25519PrivateKey.generate().private_bytes_raw()
        with tempfile.TemporaryDirectory(dir=path.parent) as staging:
            temp = Path(staging) / 'device'
            temp.write_bytes(_dpapi(raw, True))
            try:
                temp.rename(path)  # Never replace a key created by a concurrent Windows instance.
            except FileExistsError:
                pass
    return X25519PrivateKey.from_private_bytes(_dpapi(path.read_bytes(), False))


def _fingerprint(key):
    code = hashlib.sha256(bytes.fromhex(key)).hexdigest()[:16].upper()
    return ' '.join(code[i:i+4] for i in range(0, 16, 4))


def _alias(value):
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value.strip()) <= 32:
        raise ValueError('Tên máy cần có từ 1 đến 32 ký tự.')
    return value.strip()


def _filename(name):
    if (not isinstance(name, str) or not name.isprintable() or len(name) > 220
            or Path(name).name != name or os.path.isreserved(name)
            or Path(name).suffix.lower() not in ('.rar', '.zip')):
        raise ValueError('Chỉ nhận tệp RAR hoặc ZIP có tên hợp lệ.')
    return name


def _plain_path(path):
    # Cloud Files placeholders can be reparse points without being redirects.
    if path.is_symlink() or path.is_junction():
        raise ValueError('Thư mục và tệp gửi nhận không được là liên kết.')
    return path


def _small_file(path):
    with _plain_path(path).open('rb') as fp:
        data = fp.read(8193)
    if len(data) > 8192:
        raise ValueError('Thông tin đồng bộ quá lớn.')
    return data


def _write(path, data):
    temp = path.with_name(secrets.token_hex(16) + '.part')
    try:
        with temp.open('xb') as f:
            f.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


class Mailbox:
    """One device, one trusted folder. No service credentials or network scanning."""
    def __init__(self, folder, alias, private):
        self.folder = folder
        self.alias = _alias(alias)
        self.private = private
        self.key = private.public_key().public_bytes_raw().hex()
        self.fingerprint = _fingerprint(self.key)
        self.room = folder / _ROOM
        self.presence = self.room / f'peer-{self.key}.json'
        self.closed = Event()

    def _ready(self):
        if self.closed.is_set():
            raise archive.Cancelled('Đã ngắt kết nối.')
        if not _plain_path(self.folder).is_dir():
            raise ValueError('Thư mục chung chưa sẵn sàng. Kiểm tra ứng dụng đồng bộ.')
        _plain_path(self.room).mkdir(exist_ok=True)

    def announce(self):
        self._ready()
        _write(self.presence, _encode({'alias': self.alias, 'seen': int(time.time())}))
        if self.closed.is_set():
            self.presence.unlink(missing_ok=True)

    def leave(self):
        self.closed.set()
        try:
            _plain_path(self.folder)
            _plain_path(self.room)
            self.presence.unlink(missing_ok=True)
        except (ValueError, OSError):
            pass  # The heartbeat expires even if the sync client is unavailable.

    def _peer(self, key):
        if key == self.key or not re.fullmatch('[0-9a-f]{64}', key):
            raise ValueError('Mã máy không hợp lệ.')
        info = json.loads(_small_file(self.room / f'peer-{key}.json'))
        if not isinstance(info, dict) or type(info.get('seen')) is not int:
            raise ValueError('Không đọc được trạng thái máy.')
        if not -30 <= time.time() - info['seen'] <= _TTL:
            raise ValueError('Máy nhận đã ngắt kết nối. Hãy đồng bộ rồi thử lại.')
        return Peer(_alias(info.get('alias')), _fingerprint(key), info['seen'], key)

    def _cipher(self, parcel_id, sender, receiver):
        # A fresh random 256-bit salt selects a per-file key. Nonce zero protects
        # the index, followed by a unique counter for each authenticated chunk.
        other = receiver if self.key == sender else sender
        shared = self.private.exchange(X25519PublicKey.from_public_bytes(bytes.fromhex(other)))
        context = b'GPM Transfer v1' + bytes.fromhex(sender + receiver)
        key = HKDF(hashes.SHA256(), 32, bytes.fromhex(parcel_id), context).derive(shared)
        return AESGCM(key)

    def _paths(self, receiver, parcel_id):
        if not re.fullmatch('[0-9a-f]{64}', parcel_id):
            raise ValueError('Mã gói không hợp lệ.')
        return (self.room / f'to-{receiver}-{parcel_id}.gpmmsg',
                self.room / f'{parcel_id}.gpmdata')

    def _parcel(self, parcel_id):
        index, data = self._paths(self.key, parcel_id)
        envelope = _small_file(index)
        sender = envelope[:32].hex()
        cipher = self._cipher(parcel_id, sender, self.key)
        info = json.loads(cipher.decrypt(bytes(12), envelope[32:], b'index'))
        if not isinstance(info, dict) or type(info.get('created')) is not int:
            raise ValueError('Thông tin gói không hợp lệ.')
        size = info.get('size')
        if type(size) is not int or not 0 < size < 2**63:
            raise ValueError('Kích thước không hợp lệ.')
        if _plain_path(data).stat().st_size != size + 16 * ((size + _CHUNK - 1) // _CHUNK):
            raise ValueError('Gói chưa đồng bộ xong. Hãy chờ rồi làm mới.')
        return Parcel(parcel_id, _alias(info.get('sender')), _fingerprint(sender),
                      _filename(info.get('name')), size, info['created'], sender)

    def scan(self):
        self._ready()
        peers, inbox = [], []
        prefix = f'to-{self.key}-'
        for path in self.room.iterdir():
            if self.closed.is_set():
                break
            try:
                if path.name.startswith('peer-') and path.suffix == '.json':
                    peers.append(self._peer(path.stem[5:]))
                elif path.name.startswith(prefix) and path.suffix == '.gpmmsg':
                    inbox.append(self._parcel(path.stem[len(prefix):]))
            except (ValueError, OSError, TypeError, InvalidTag, RecursionError, OverflowError):
                continue  # Ignore stale, malformed or partially synchronized entries.
        return (sorted(peers, key=lambda p: (p.alias.casefold(), p.key)),
                sorted(inbox, key=lambda p: p.created, reverse=True))

    def send(self, path, peer, progress, cancelled):
        self._ready()
        current = self._peer(peer.key)
        if (current.alias, current.fingerprint) != (peer.alias, peer.fingerprint):
            raise ValueError('Máy nhận đã thay đổi. Chọn lại máy và kiểm tra mã.')
        name = _filename(path.name)
        if path.resolve().is_relative_to(self.folder):
            raise ValueError('Hãy chọn bản gốc ngoài thư mục chung.')
        parcel_id = secrets.token_hex(32)
        cipher = self._cipher(parcel_id, self.key, peer.key)
        index, data = self._paths(peer.key, parcel_id)
        temp = data.with_suffix('.part')
        try:
            with archive._open_read(archive._path(path)) as source, temp.open('xb') as out:
                size = os.fstat(source.fileno()).st_size
                if not size:
                    raise ValueError('Không gửi tệp rỗng.')
                meta = _encode(dict(sender=self.alias, name=name, size=size, created=int(time.time())))
                envelope = bytes.fromhex(self.key) + cipher.encrypt(bytes(12), meta, b'index')
                done = 0
                while done < size:
                    archive._check(cancelled)
                    chunk = source.read(min(_CHUNK, size - done))
                    if len(chunk) != min(_CHUNK, size - done):
                        raise ValueError('Tệp nguồn đã thay đổi.')
                    nonce = (done // _CHUNK + 1).to_bytes(12, 'big')
                    out.write(cipher.encrypt(nonce, chunk, b'data'))
                    done += len(chunk)
                    progress(done, size)
                if source.read(1):
                    raise ValueError('Tệp nguồn đã thay đổi.')
            archive._check(cancelled)
            self._ready()
            temp.rename(data)
            try:
                _write(index, envelope)
            except Exception:
                data.unlink(missing_ok=True)
                raise
        finally:
            temp.unlink(missing_ok=True)

    def receive(self, parcel, dest, progress, cancelled):
        self._ready()
        if dest.resolve().is_relative_to(self.folder):
            raise ValueError('Chọn nơi nhận bên ngoài thư mục chung.')
        dest = archive._path(dest, create=True)
        if self._parcel(parcel.id) != parcel:
            raise ValueError('Gói đã thay đổi. Hãy làm mới hộp thư.')
        if shutil.disk_usage(dest).free < parcel.size:
            raise OSError('Không đủ dung lượng lưu gói.')
        cipher = self._cipher(parcel.id, parcel.key, self.key)
        _, data = self._paths(self.key, parcel.id)
        with tempfile.TemporaryDirectory(dir=dest, prefix='.gpm-receive-') as tmp:
            path = Path(tmp) / 'receiving.part'
            with _plain_path(data).open('rb') as source, path.open('xb') as out:
                done = 0
                while done < parcel.size:
                    archive._check(cancelled)
                    nonce = (done // _CHUNK + 1).to_bytes(12, 'big')
                    length = min(_CHUNK, parcel.size - done)
                    try:
                        chunk = cipher.decrypt(nonce, source.read(length + 16), b'data')
                    except InvalidTag as exc:
                        raise ValueError('Gói bị lỗi hoặc chưa đồng bộ xong. Hãy thử lại.') from exc
                    if len(chunk) != length:
                        raise ValueError('Gói chưa đủ dữ liệu.')
                    out.write(chunk)
                    done += length
                    progress(done, parcel.size)
                if source.read(1):
                    raise ValueError('Dữ liệu dư trong gói nhận.')
            archive._check(cancelled)
            name = Path(parcel.name)
            return archive._publish(path, dest, name.stem, name.suffix)


class CloudController(QObject):
    changed = Signal()

    def __init__(self, parent, prefs, *, start=True, key_path=None):
        super().__init__(parent)
        self.prefs = prefs
        self.key_path = key_path or Path(os.environ['LOCALAPPDATA']) / 'GPM Transfer' / 'device.dpapi'
        self.alias = prefs.value('cloudAlias', '', str) or 'Máy ' + secrets.token_hex(2).upper()
        saved = prefs.value('cloudFolder', '', str)
        self.folder = Path(saved) if saved else None
        self.enabled = False
        self.fingerprint = self.error = ''
        self.peers, self.inbox = [], []
        self.gpm_root = None
        self._box = None
        self._scanning = False
        self._events = SimpleQueue()
        self._timer = QTimer(self, interval=30000)
        self._timer.timeout.connect(self.refresh)
        self._poll = QTimer(self, interval=200)
        self._poll.timeout.connect(self._collect)
        if start and self.folder and prefs.value('cloudEnabled', False, bool):
            try:
                self.configure(self.folder, self.alias)
            except (OSError, ValueError) as exc:
                self.error = str(exc)

    def configure(self, folder, alias):
        if not folder.is_absolute() or not folder.is_dir() or folder == Path(folder.anchor):
            raise ValueError('Chọn một thư mục chung có sẵn trên máy.')
        folder = _plain_path(folder).resolve()
        if self.key_path.resolve().is_relative_to(folder) or self._overlaps_gpm(folder):
            raise ValueError('Chọn thư mục chung riêng biệt với thư mục ứng dụng và dữ liệu GPM.')
        alias = _alias(alias)
        box = Mailbox(folder, alias, _device_key(self.key_path))
        self.shutdown()
        self.folder, self.alias = folder, alias
        self._box = box
        self.fingerprint = box.fingerprint
        self.error = ''
        self.enabled = True
        self.prefs.setValue('cloudFolder', str(folder))
        self.prefs.setValue('cloudAlias', alias)
        self.prefs.setValue('cloudEnabled', True)
        self._timer.start()
        self.refresh()
        self.changed.emit()

    def _overlaps_gpm(self, folder):
        if not self.gpm_root:
            return False
        root = self.gpm_root.resolve()
        return folder.is_relative_to(root) or root.is_relative_to(folder)

    def set_gpm_root(self, root):
        # The API may finish discovery after we have reconnected to a saved folder.
        if root:
            self.gpm_root = root
        if self.enabled and self._overlaps_gpm(self.folder):
            self.shutdown()
            self.prefs.setValue('cloudEnabled', False)
            self.error = 'Đã ngắt kết nối. Hãy chọn thư mục chung tách biệt với dữ liệu GPM.'
            self.changed.emit()

    def disconnect_folder(self):
        self.shutdown()
        self.prefs.setValue('cloudEnabled', False)
        self.error = ''
        self.changed.emit()

    def shutdown(self):
        self._timer.stop()
        self._poll.stop()
        self.enabled = self._scanning = False
        self.peers, self.inbox = [], []
        if self._box:
            self._box.leave()
            self._box = None

    def refresh(self):
        if not self.enabled or self._scanning:
            return
        self._scanning = True
        self._poll.start()
        box, events = self._box, self._events

        def scan():
            try:
                box.announce()
                peers, inbox = box.scan()
                events.put((box, peers, inbox, ''))
            except Exception as exc:
                events.put((box, [], [], str(exc) or 'Không đọc được thư mục đồng bộ.'))

        Thread(target=scan, daemon=True, name='cloud-presence').start()

    def _collect(self):
        while not self._events.empty():
            box, peers, inbox, error = self._events.get_nowait()
            if box is not self._box:
                continue
            self._scanning = False
            self._poll.stop()
            self.peers, self.inbox, self.error = peers, inbox, error
            self.changed.emit()

    def _check_folder(self, path):
        if not self._box:
            raise ValueError('Chưa kết nối thư mục chung.')
        if not path.is_absolute() or path.resolve().is_relative_to(self.folder):
            raise ValueError('Chọn đường dẫn cục bộ bên ngoài thư mục chung.')
        if self.gpm_root and path.resolve().is_relative_to(self.gpm_root.resolve()):
            raise ValueError('Chọn đường dẫn ngoài thư mục dữ liệu GPM.')

    def send(self, path, peer, progress, cancelled):
        from profile_bundle import inspect_file, open_profiles
        self._check_folder(path)
        # Keep a Windows read lock from validation through the final encrypted byte.
        with archive._open_read(archive._path(path)):
            with open_profiles(path, inspect_file(path), Path(tempfile.gettempdir()),
                               lambda *_: None, cancelled, for_sharing=True):
                pass
            self._box.send(path, peer, progress, cancelled)

    def receive(self, parcel, dest, progress, cancelled):
        self._check_folder(dest)
        return self._box.receive(parcel, dest, progress, cancelled)
