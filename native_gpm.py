"""Coordinate native ZIP transfers through GPM's local group API only."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QLockFile

from gpm_api import (Discovery, GpmError, Profile, discover_profiles, group_members,
                     set_group, validate_group_change)


def empty_groups(state: Discovery) -> dict[str, str]:
    """ID 1 is a virtual filter, even if no profile currently belongs to it."""
    used = {p.group_id for p in state.profiles}
    counts = Counter(name.strip().casefold() for name in state.groups.values())
    available = {}
    for gid, name in state.groups.items():
        key = name.strip().casefold()
        if (gid in used or gid == '1' or key in ('', 'all', 'tất cả', 'tất cả nhóm')
                or not name.isprintable() or counts[key] != 1):
            continue
        try:
            validate_group_change('check', gid)
        except GpmError:
            continue
        available[gid] = name
    return available


@dataclass(frozen=True)
class ExportPlan:
    port: int
    target: str
    label: str
    origins: dict[str, str]

    def matches(self, state: Discovery) -> bool:
        return (state.port == self.port and state.groups.get(self.target) == self.label
                and {p.id for p in state.profiles if p.group_id == self.target} == self.origins.keys())


@contextmanager
def _exclusive(journal: Path):
    journal.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(journal) + '.lock')
    lock.setStaleLockTime(0)  # Large batches can run for minutes.
    if not lock.tryLock(0):
        raise GpmError('Không khóa được tệp khôi phục. Kiểm tra cửa sổ GPM Transfer khác và quyền ghi.')
    try:
        yield
    finally:
        lock.unlock()


def _save(journal: Path, plan: ExportPlan):
    # Publish the complete mapping before the first POST, including any uncertain result.
    with tempfile.TemporaryDirectory(dir=journal.parent) as folder:
        temp = Path(folder) / 'groups.json'
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(asdict(plan), stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.rename(journal)


def read_plan(journal: Path) -> ExportPlan | None:
    try:
        with journal.open('r', encoding='utf-8') as stream:
            plan = ExportPlan(**json.load(stream))
        if (type(plan.port) is not int or not 1 <= plan.port <= 65535
                or not isinstance(plan.label, str) or not plan.label.strip() or plan.target == '1'
                or not isinstance(plan.origins, dict) or not plan.origins):
            raise ValueError
        for pid, origin in plan.origins.items():
            validate_group_change(pid, origin)
            validate_group_change(pid, plan.target)
            if origin == plan.target:
                raise ValueError
        return plan
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, RecursionError, GpmError, OSError) as exc:
        raise GpmError(f'Không đọc được tệp khôi phục nhóm. Giữ lại tệp để kiểm tra.\n{journal}') from exc


def _check(cancelled):
    if cancelled():
        raise GpmError('Đã dừng đồng bộ.')


def prepare_export(state: Discovery, selected: list[Profile], group_id: str, journal: Path,
                   report=lambda text: None, cancelled=lambda: False) -> Discovery:
    """Move selected IDs once. A failure leaves the original groups available for recovery."""
    with _exclusive(journal):
        if read_plan(journal):
            raise GpmError('Còn một lần đồng bộ chưa trả về nhóm gốc.')
        if not selected or len({p.id for p in selected}) != len(selected):
            raise GpmError('Hãy chọn các profile cần nén rồi thử lại.')
        report('Đang đối chiếu các profile và nhóm tạm với GPM…')
        fresh = discover_profiles(state.port)
        label = empty_groups(fresh).get(group_id)
        if not label or empty_groups(state).get(group_id) != label:
            raise GpmError('Nhóm tạm không còn trống hoặc đã thay đổi. Hãy bấm Tải lại.')
        current = {p.id: p for p in fresh.profiles}
        for p in selected:
            if current.get(p.id) != p or p.group_id not in fresh.groups:
                raise GpmError('Profile đã thay đổi hoặc thiếu nhóm gốc. Hãy bấm Tải lại và chọn lại.')
            validate_group_change(p.id, p.group_id)
            validate_group_change(p.id, group_id)
        if group_members(state.port, group_id):
            raise GpmError('Nhóm tạm đã có profile. Hãy chọn nhóm trống khác.')
        plan = ExportPlan(state.port, group_id, label, {p.id: p.group_id for p in selected})
        _check(cancelled)
        _save(journal, plan)
        for index, p in enumerate(selected, 1):
            _check(cancelled)
            if index > 1 and (index - 1) % 50 == 0:
                snapshot = discover_profiles(state.port)
                current = {item.id: item for item in snapshot.profiles}
                if (snapshot.groups.get(group_id) != label or
                        any(current.get(item.id) != item for item in selected[index-1:index+49])):
                    raise GpmError('Profile hoặc nhóm tạm đã thay đổi trong lúc đồng bộ.')
            report(f'Đang chuyển {index}/{len(selected)} profile vào “{label}”…')
            set_group(state.port, p.id, group_id)
            # Stop immediately if this GPM build ignores a group-only update.
            if index == 1 and len(selected) > 1 and group_members(state.port, group_id) != {p.id}:
                raise GpmError('GPM chưa xác nhận đúng profile đầu tiên. Đã dừng chuyển nhóm.')
        report('Đang kiểm tra từng ID trong nhóm tạm…')
        result = discover_profiles(state.port)
        if not plan.matches(result) or group_members(state.port, group_id) != plan.origins.keys():
            raise GpmError('Danh sách ID trong nhóm tạm không khớp. Chưa thể xuất ZIP.')
        return result


def restore_export(state: Discovery, journal: Path, report=lambda text: None,
                   cancelled=lambda: False, *, expected: ExportPlan | None = None) -> Discovery:
    """Recover idempotently, including after a timeout, cancellation or application restart."""
    with _exclusive(journal):
        plan = read_plan(journal)
        if not plan or plan.port != state.port:
            raise GpmError('Không có bản khôi phục cho cổng GPM hiện tại.')
        if expected is not None and plan != expected:
            raise GpmError('Lô đang xử lý đã thay đổi. Bấm Tải lại để kiểm tra.')
        report('Đang kiểm tra nhóm hiện tại trước khi trả profile…')
        fresh = discover_profiles(plan.port)
        current = {p.id: p.group_id for p in fresh.profiles}
        if not fresh.groups:
            raise GpmError('Chưa tải được các nhóm từ GPM. Hãy thử lại.')
        # Do not overwrite a third-party move or alter new occupants of the temporary group.
        pending = [(pid, origin) for pid, origin in plan.origins.items()
                   if current.get(pid) == plan.target and origin in fresh.groups]
        for index, (pid, origin) in enumerate(pending, 1):
            _check(cancelled)
            if index > 1 and (index - 1) % 50 == 0:
                fresh = discover_profiles(plan.port)
                current = {p.id: p.group_id for p in fresh.profiles}
            if current.get(pid) != plan.target or origin not in fresh.groups:
                continue
            report(f'Đang trả {index}/{len(pending)} profile về nhóm gốc…')
            set_group(plan.port, pid, origin)
        report('Đang xác nhận nhóm gốc của từng profile…')
        result = discover_profiles(plan.port) if pending else fresh
        groups = {p.id: p.group_id for p in result.profiles}
        failed = [f'{pid} → nhóm {origin}' for pid, origin in plan.origins.items() if groups.get(pid) != origin]
        if failed:
            raise GpmError(f'Còn {len(failed)}/{len(plan.origins)} profile chưa về nhóm gốc. '
                           'Kiểm tra profile đã chuyển sang nhóm khác, nhóm bị xóa hoặc GPM chưa cập nhật. '
                           'Danh sách khôi phục vẫn được giữ.\nID cần kiểm tra: ' + ', '.join(failed[:5]))
        journal.unlink()
        return result


@dataclass(frozen=True)
class ImportWatch:
    port: int
    before: frozenset[str]
    expected: int

    @classmethod
    def begin(cls, state: Discovery, expected: int):
        if type(expected) is not int or expected < 1:
            raise GpmError('Số profile cần nhập phải lớn hơn 0.')
        return cls(state.port, frozenset(p.id for p in state.profiles), expected)

    def compare(self, state: Discovery) -> tuple[list[Profile], int]:
        if state.port != self.port:
            raise GpmError('Cổng GPM đã đổi. Hãy kết thúc lần theo dõi này.')
        added = [p for p in state.profiles if p.id not in self.before]
        removed = len(self.before.difference(p.id for p in state.profiles))
        return added, removed
