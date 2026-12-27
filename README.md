# GPM Transfer

Ứng dụng Windows để nén profile GPM-Login thành từng tệp ZIP và khôi phục profile trên máy đích. Dữ liệu trong ZIP không được mã hóa.

## Cài đặt

Tải `GPM-Transfer-Setup.exe` từ GitHub Releases rồi chạy. Bộ cài chỉ dùng tài khoản Windows hiện tại, không cần quyền quản trị, tạo shortcut trên Desktop và menu Start. Bạn cũng có thể chạy `GPM-Transfer.exe` trực tiếp.

Ứng dụng kiểm tra bản phát hành ổn định mới trên GitHub mỗi 6 giờ khi đang chạy. Có thể tắt trong `Thiết lập`. Khi có bản mới, ứng dụng tải đúng tệp `GPM-Transfer.exe`, kiểm tra SHA-256 và chỉ thay tệp sau khi bạn xác nhận.

## Dựng lại

Yêu cầu Windows x64, Python 3.13 và PowerShell.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
pwsh -File .\build.ps1
```

`dist\GPM-Transfer.exe` là bản portable. `dist\GPM-Transfer-Setup.exe` là bộ cài. Dùng `-PortableOnly` nếu chỉ cần bản portable.

## Kiểm thử

```powershell
python -m unittest discover -v
```

`GPM-Transfer.exe --self-test` kiểm tra khởi động GUI và các tệp đi kèm mà không kết nối GPM-Login hoặc đọc profile thật.

## Giấy phép

Mã nguồn dự án dùng MIT. Thông báo giấy phép của các thư viện đi kèm nằm trong `THIRD_PARTY_NOTICES.txt`.
