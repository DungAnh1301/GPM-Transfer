# GPM Transfer 1.2.1

GPM Transfer gộp **dấu trang và từ điển cá nhân** của nhiều profile vào một tệp RAR hoặc ZIP trên Windows 10/11 x64. Gói kèm tên, nhóm, loại và phiên bản trình duyệt. Khi nhập vào GPM, ứng dụng tạo profile mới rồi đặt các tệp được hỗ trợ vào đó. Bạn cần đăng nhập lại.

**Muốn chuyển profile bằng GPM-Login 4.3?** Chọn các profile trong GPM-Login trên máy gửi, bấm **Export profiles**. Chuyển tệp do GPM xuất qua kênh riêng và chọn **Import** trong GPM-Login trên máy nhận. Thử một profile trước và giữ bản gốc để đối chiếu. GPM Transfer dùng định dạng riêng.

## Vì sao thấy thư mục mà không nén được?

GPM-Login có thể trả về một thư mục chứa nhiều tệp nhưng không có dấu trang hoặc từ điển nào có dữ liệu. GPM Transfer báo **Không có tệp phù hợp** và bỏ qua mục này khi chọn tất cả. **Thiếu thư mục** và **Không đọc được** là hai tình trạng khác.

Với gói cũ, **Chỉ có thông tin** nghĩa là gói còn thông tin mô tả profile nhưng không có tệp dữ liệu. Mục 0 B bị khóa để tránh tạo profile trống. Bạn vẫn có thể nhập các mục hợp lệ khác trong cùng gói. Nếu cần chuyển lại, hãy dùng dữ liệu gốc trên máy gửi.

Tài liệu GPM-Login v4 mô tả [đường dẫn lưu profile](https://duys-organization-7.gitbook.io/gpm-login-document/api-document/danh-sach-profiles) và phân biệt [bản ghi trong cơ sở dữ liệu với dữ liệu tại nơi lưu](https://duys-organization-7.gitbook.io/gpm-login-document/api-document/xoa-profile). Giải nén vào thư mục riêng chỉ lưu các tệp ra đĩa.

> **Trước khi nâng từ 1.1.0**, nếu còn gói mã hóa cần giữ, hãy mở bản cũ và bấm **Lưu về máy** để lấy tệp RAR hoặc ZIP. Bản 1.2.0 chỉ mở RAR và ZIP của GPM Transfer.

## Cài đặt

Tải [bộ cài Windows](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer-Setup.exe) hoặc [bản chạy trực tiếp](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer.exe). Bộ cài tạo lối tắt trên Desktop và menu Start cho người dùng hiện tại, không cần quyền quản trị. Nhấn **F1** để xem [hướng dẫn sử dụng](HUONG_DAN.txt).

## Chuyển dấu trang và từ điển bằng GPM Transfer

1. **Nén trên máy gửi.** Mở GPM-Login và đóng trình duyệt của các profile cần chuyển. Trong GPM Transfer, bấm **Tải lại**, chọn profile, định dạng và nơi lưu ngoài thư mục dữ liệu GPM. Bấm **Nén đã chọn**. Chọn ZIP nếu máy gửi chưa cài WinRAR.
2. **Chuyển tệp.** Bấm **Sao chép tệp** rồi nhấn **Ctrl+V** trong ứng dụng hỗ trợ dán tệp. Hoặc bấm **Hiện tệp đã nén** để mở File Explorer với gói đã chọn sẵn. Chuyển nguyên gói qua kênh riêng hoặc USB.
3. **Nhập trên máy nhận.** Mở GPM-Login và GPM Transfer. Kéo thả gói vào cửa sổ hoặc vào **Giải nén** và bấm **Thêm tệp**. Chỉ những mục có dữ liệu mới được chọn sẵn. Bỏ chọn các profile không cần, chọn **Tạo profile mới trong GPM** rồi bấm **Tạo trong GPM**. Máy nhận không cần WinRAR.

GPM cấp thư mục mới cho mỗi profile. Tên trùng được thêm số. Giữ bản gốc đến khi kiểm tra xong. Nếu chỉ cần lấy tệp, chọn **Giải nén ra thư mục**. Chế độ này hoạt động ngoại tuyến, không thêm profile vào GPM.

## Dữ liệu và giới hạn

- Gói gồm tên, nhóm, loại và phiên bản trình duyệt, dấu trang Chromium hoặc bản sao lưu dấu trang Firefox và từ điển cá nhân nếu có.
- Ứng dụng không chuyển cookie, mật khẩu, phiên đăng nhập, proxy, tiện ích hay dữ liệu trang web. Cần đăng nhập lại và đặt lại proxy trên máy nhận. Với ZIP cũ, ứng dụng cũng chỉ nhập các mục được hỗ trợ.
- **RAR và ZIP không được mã hóa.** Chỉ mở gói từ nguồn tin cậy và giữ tệp ở nơi riêng tư. Ứng dụng kiểm tra CRC và SHA-256 của các ZIP thành phần trước khi nhập. Khi tạo RAR, cần chỗ trống cho cả các ZIP tạm và gói cuối.

## Cập nhật

Nếu bật cập nhật tự động trong **Thiết lập**, bản EXE kiểm tra GitHub một lần mỗi khi mở. Ứng dụng tải bản ổn định mới, đối chiếu SHA-256 và cài khi đóng. Bấm nút phiên bản để kiểm tra thủ công hoặc cài ngay và mở lại.

## Dựng và kiểm thử

Dùng Windows x64, Python 3.13 và PowerShell 7. Cài WinRAR nếu muốn chạy các bài kiểm thử tạo RAR thật.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
python -X utf8 -m unittest discover -v
pwsh -File .\build.ps1
$test = Start-Process .\dist\GPM-Transfer.exe -ArgumentList '--self-test' -WindowStyle Hidden -Wait -PassThru
if ($test.ExitCode -ne 0) { throw 'Kiểm tra EXE thất bại.' }
```

Thư mục `dist` chứa bản chạy trực tiếp và bộ cài. Dùng `-PortableOnly` để chỉ dựng bản chạy trực tiếp. Tham số `--self-test` kiểm tra giao diện và tệp cục bộ bằng dữ liệu thử, không kết nối GPM-Login hay truy cập bộ nhớ tạm của người dùng.

## Giấy phép

Mã nguồn dùng [giấy phép MIT](LICENSE). Xem [thông báo giấy phép thư viện](THIRD_PARTY_NOTICES.txt). Người dùng cài WinRAR riêng nếu cần tạo RAR.
