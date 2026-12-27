# GPM Transfer 1.3.0

GPM Transfer mở sẵn thẻ **Chuyển bằng GPM** trên Windows 10/11 x64. Hai nút **Xuất bằng GPM** và **Nhập bằng GPM** giúp bạn dùng chức năng có sẵn trong GPM-Login v4. Bạn chọn profile, tệp và xác nhận trong GPM-Login. Thẻ này không quét thư mục profile hay gọi API GPM.

## Cài đặt

Tải [bộ cài Windows](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer-Setup.exe) hoặc [bản chạy trực tiếp](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer.exe). Bộ cài tạo lối tắt trên Desktop và menu Start cho người dùng hiện tại, không cần quyền quản trị. Nhấn **F1** để xem [hướng dẫn sử dụng](HUONG_DAN.txt).

## Chuyển bằng GPM

Trên mỗi máy, mở **Profiles** trong GPM-Login v4. Đặt hai cửa sổ GPM-Login và GPM Transfer trên cùng một màn hình nền Windows.

1. **Máy gửi.** Bấm **Xuất bằng GPM**. Nếu chưa chọn profile, GPM-Login hiện lên để bạn chọn rồi bấm **Export profiles**. Nếu đã chọn trong GPM-Login, nút này yêu cầu GPM-Login mở ngay chức năng **Export profiles**. Chọn nơi lưu trong GPM-Login.
2. **Chuyển tệp.** GPM-Login v4 gộp các profile đã chọn vào một tệp ZIP và bỏ qua bộ nhớ đệm. Chuyển nguyên tệp qua USB hoặc kênh riêng. Không cần giải nén hay nén lại.
3. **Máy nhận.** Bấm **Nhập bằng GPM**. Trong hộp thoại **Import Profile**, chọn **From ZIP file**, chọn nhóm đích, chọn **Local** rồi bấm **Import**. Chọn tệp ZIP do GPM-Login xuất và kiểm tra danh sách **Profiles** sau khi nhập.

GPM Transfer không tự chọn profile hay xác nhận việc xuất, nhập đã hoàn tất. Hãy giữ bản gốc đến khi kiểm tra xong trên máy nhận. Nếu giao diện khác GPM-Login 4.3 hoặc nút không phản hồi, dùng trực tiếp **Export profiles** hoặc **Import** trong GPM-Login.

## Nén dấu trang và mở gói cũ

Hai thẻ này dùng định dạng RAR hoặc ZIP riêng của GPM Transfer. Gói chứa dấu trang, từ điển cá nhân và thông tin cơ bản về profile. Với ZIP do GPM-Login xuất, hãy dùng **Nhập bằng GPM**. Thả tệp vào **Chuyển bằng GPM** sẽ không tự chuyển sang thẻ **Mở gói cũ**.

- **Nén dấu trang** bắt đầu tải danh sách khi bạn mở thẻ lần đầu. Mở GPM-Login, đóng trình duyệt của các profile cần nén, chọn profile và nơi lưu ngoài thư mục dữ liệu GPM rồi bấm **Nén đã chọn**. Chọn ZIP nếu chưa cài WinRAR. Dùng **Sao chép tệp** hoặc **Hiện tệp đã nén** để chuyển gói.
- **Mở gói cũ** cho phép thả gói vào thẻ hoặc bấm **Thêm tệp**. Mặc định, **Giải nén ra thư mục** lưu tệp riêng trên máy, dùng được ngoại tuyến và không tạo profile trong GPM. Máy nhận không cần WinRAR.
- Để đưa các mục có dữ liệu vào GPM, mở GPM-Login, bấm **Tải lại** nếu chưa kết nối, chọn **Tạo profile mới trong GPM** rồi bấm **Tạo trong GPM** và xác nhận. Bạn cần đăng nhập lại. **F5** tải lại danh sách trên hai thẻ này.

**Mục 0 B.** Khi nén, **Không có tệp phù hợp** nghĩa là thư mục không có dấu trang hoặc từ điển có dữ liệu. Khi mở gói cũ, **Chỉ có thông tin** nghĩa là mục đó chỉ có thông tin mô tả. Bạn vẫn có thể chọn các mục có dữ liệu khác trong cùng gói.

**Gói của GPM Transfer không được mã hóa.** Chỉ mở gói từ nguồn tin cậy và giữ tệp ở nơi riêng tư. Nếu còn gói mã hóa từ bản 1.1.0, hãy dùng **Lưu về máy** trong bản cũ để lấy tệp RAR hoặc ZIP trước khi nâng cấp.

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
