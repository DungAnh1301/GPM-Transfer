"""Open GPM-Login's own UI. Never collect a selection, a path or a profile payload."""
from pathlib import Path
import subprocess
import sys


def bridge_path():
    root = Path(__file__).resolve().parent
    if not getattr(sys, 'frozen', False):
        root = root / 'build' / 'windows'
    return root / 'GpmBridge.exe'


def bridge_self_test() -> bool:
    # With no action, the compiled helper must exit before looking for GPM.
    try:
        return subprocess.run([str(bridge_path())], timeout=10, check=False,
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 17
    except (subprocess.TimeoutExpired, OSError):
        return False


def request_dialog(action: str) -> tuple[str, bool]:
    """Run once off the UI thread and report a handoff, never an export/import result."""
    if action not in ('export', 'import'):
        raise ValueError('Thao tác GPM không hợp lệ.')
    name = 'Export profiles' if action == 'export' else 'Import'
    manual = f'Mở danh sách Profiles trong GPM-Login rồi bấm “{name}”.'
    uncertain = f'Kiểm tra cửa sổ GPM trước khi bấm “{name}” lần nữa.'
    try:
        result = subprocess.run([str(bridge_path()), action], timeout=10, check=False,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return uncertain, True
    except OSError:
        return manual, True
    if result.returncode == 0:
        if action == 'export':
            return 'Đã yêu cầu GPM xuất profile. Chọn nơi lưu và kiểm tra kết quả trong GPM.', False
        return 'Trong GPM, chọn “From ZIP file”, nhóm đích và vị trí lưu rồi bấm “Import”.', False
    if result.returncode == 14 and action == 'export':
        return 'Chọn các profile trong GPM-Login rồi bấm “Export profiles” để lưu ZIP.', False
    return {
        10: 'Hãy mở GPM-Login và vào danh sách Profiles, sau đó thử lại.',
        11: 'Có nhiều cửa sổ GPM-Login. Hãy thao tác trực tiếp trong cửa sổ bạn muốn dùng.',
        12: f'Chưa hỗ trợ phiên bản này. Hãy dùng “{name}” trong GPM-Login.',
        13: 'GPM đang bận hoặc có hộp thoại khác. Hãy kiểm tra cửa sổ GPM-Login.',
        15: manual,
    }.get(result.returncode, uncertain), True
