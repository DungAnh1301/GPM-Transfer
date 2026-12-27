# GPM Transfer 1.4.0

GPM Transfer dùng API cục bộ của GPM-Login v4 để gom các profile bạn chọn vào một nhóm tạm, trả chúng về nhóm gốc và đếm profile mới trên máy nhận. **Bạn xuất và nhập tệp ZIP trong GPM-Login.** GPM Transfer không xem màn hình hay bấm nút thay bạn.

## Cài đặt

Trên Windows 10/11 x64, tải [bộ cài](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer-Setup.exe) hoặc [bản chạy trực tiếp](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer.exe). Bộ cài tạo lối tắt trên Desktop và menu Start cho người dùng hiện tại, không cần quyền quản trị. Nhấn **F1** để xem [hướng dẫn sử dụng](HUONG_DAN.txt).

## Chuyển bằng GPM

Mở GPM-Login v4, sau đó mở thẻ **Chuyển bằng GPM** trong GPM Transfer. Nhấn **F5** để tải lại danh sách. Nếu chưa kết nối, kiểm tra cổng trong **Tài liệu API** của GPM-Login và nhập cổng đó vào **Thiết lập** của GPM Transfer.

### Máy gửi

1. Chọn các profile cần nén và một nhóm trống trong **Nhóm tạm**. Nếu chưa có nhóm trống, tạo một nhóm trong GPM-Login rồi nhấn **F5** trong GPM Transfer. Nhóm **All** hiển thị toàn bộ kho nên không dùng làm nhóm tạm.
2. Bấm **Đồng bộ để nén** và xác nhận. GPM Transfer lưu nhóm gốc trên máy, chuyển các profile sang nhóm tạm qua API rồi kiểm tra từng ID. Chờ đến khi danh sách khớp trước khi xuất.
3. Trong **Profiles** của GPM-Login, tải lại danh sách, bỏ các dấu chọn cũ, xóa từ khóa tìm kiếm rồi lọc đúng nhóm tạm. Chọn tất cả profile trong nhóm và kiểm tra số đã chọn, kể cả khi có nhiều trang. Bấm **Export profiles**, chọn nơi lưu và đợi GPM-Login xuất xong ZIP.
4. Dù đã xuất xong hay đã hủy xuất, quay lại GPM Transfer, bấm **Trả về nhóm gốc** và xác nhận. Nếu ứng dụng bị gián đoạn, mở lại trên cùng máy để trả nhóm. Giữ nguyên các nhóm trong GPM-Login cho tới khi hoàn tất.
5. Ghi lại số profile đã xuất và chuyển nguyên tệp ZIP qua USB hoặc kênh riêng. Giữ bản gốc đến khi kiểm tra xong trên máy nhận.

### Máy nhận

1. **Trước khi nhập**, bấm **Theo dõi nhập ZIP** trong GPM Transfer và nhập số profile dự kiến. Đợi ứng dụng ghi nhận danh sách hiện tại.
2. Trong GPM-Login, bấm **Import** → **From ZIP file**, chọn nhóm đích, chọn **Local** rồi bấm **Import** và chọn tệp ZIP.
3. GPM Transfer định kỳ đếm ID mới so với danh sách ban đầu. Bấm **Kiểm tra ngay** để cập nhật, đối chiếu danh sách với lô đã gửi rồi bấm **Kết thúc**.

Trong khi theo dõi, tránh tạo profile hay nhập thêm tệp khác. Mọi ID mới đều được tính. Số lượng khớp chưa xác nhận nội dung ZIP hoặc từng profile đã nhập đúng.

## Nén dấu trang và mở gói cũ

Hai thẻ này dùng định dạng RAR hoặc ZIP riêng của GPM Transfer. Gói chứa dấu trang, từ điển cá nhân và thông tin cơ bản về profile. Với ZIP do GPM-Login xuất, làm theo phần **Máy nhận** ở trên.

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
