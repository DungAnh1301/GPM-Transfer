# GPM Transfer

Ứng dụng Windows 10/11 x64 để chuyển thông tin profile GPM-Login, dấu trang và từ điển cá nhân giữa các máy. Chọn nhiều profile để tạo **một tệp RAR hoặc ZIP**. Máy nhận có thể chọn một phần hoặc toàn bộ danh sách để nhập.

## Cài đặt

Tải [bộ cài Windows](https://github.com/DungAnh1301/GPM-Transfer/releases/latest/download/GPM-Transfer-Setup.exe) từ [GitHub Releases](https://github.com/DungAnh1301/GPM-Transfer/releases/latest). Bộ cài tạo lối tắt trên Desktop và menu Start cho tài khoản hiện tại, không cần quyền quản trị. Có thể chạy trực tiếp bản `GPM-Transfer.exe`. Nhấn **F1** trong ứng dụng để xem [hướng dẫn chi tiết](HUONG_DAN.txt).

## Chuyển giữa hai máy

1. Trên cả hai máy, mở **Gửi / nhận**, chọn cùng một thư mục đã đồng bộ bằng Google Drive, OneDrive hoặc Dropbox, đặt tên máy rồi bấm **Kết nối**. Cả hai máy cần quyền đọc và ghi. Chọn thư mục riêng cho nhóm, tách khỏi dữ liệu GPM.
2. Trên máy gửi, mở GPM-Login, đóng các trình duyệt cần chuyển, bấm **Tải lại** rồi chọn profile. Chọn **Gộp 1 tệp RAR** và bấm **Nén đã chọn**. Nếu máy gửi thiếu WinRAR, dùng **Gộp 1 tệp ZIP**. Máy nhận đọc được gói do ứng dụng tạo mà không cần WinRAR.
3. Bấm **Gửi / nhận**, chọn máy, đối chiếu mã thiết bị với máy nhận rồi bấm **Gửi tệp**. Gói vừa nén được chọn sẵn. Chờ ứng dụng đồng bộ chuyển xong dữ liệu.
4. Trên máy nhận, vào **Hộp thư đến**, kiểm tra mã máy gửi, chọn gói và nơi lưu riêng, bấm **Lưu về máy** rồi chọn **Mở Giải nén**. Chọn những profile cần nhập và xác nhận **Tạo trong GPM**. Có thể giải nén ra thư mục riêng khi ngoại tuyến.

GPM Transfer đăng ký profile mới qua API GPM và dùng thư mục do GPM cấp. Tên trùng được thêm số. Công cụ giữ nguyên profile cũ. Hãy giữ bản gốc đến khi kiểm tra xong kết quả.

## Phạm vi dữ liệu và quyền riêng tư

- Gói chứa tên, nhóm, loại và phiên bản trình duyệt, dấu trang Chromium hoặc bản sao dấu trang Firefox và từ điển cá nhân nếu có. Cookie, mật khẩu, phiên đăng nhập, proxy, tiện ích và các dữ liệu trang web không đi theo. Cần đăng nhập lại và kiểm tra cấu hình trên máy đích. Với ZIP cũ của GPM Transfer, ứng dụng cũng chỉ nhập những mục được hỗ trợ.
- RAR và ZIP trên máy chưa mã hóa. Chỉ giữ chúng ở nơi riêng tư. Bên trong gói là danh mục và các ZIP thành phần. Công cụ kiểm tra CRC và SHA-256 của các thành phần trước khi nhập.
- **Gửi / nhận** dùng ứng dụng đồng bộ đã cài trên máy. Tên và mã máy hiển thị cho nhóm. Trạng thái được làm mới mỗi 30 giây và hết hạn sau 2 phút nếu máy ngừng báo. Không cần quét mạng hoặc cung cấp mật khẩu dịch vụ cho GPM Transfer.
- Tên tệp và nội dung gói được mã hóa cho máy nhận trước khi ghi vào thư mục chung. Khóa riêng của ứng dụng được bảo vệ bằng Windows DPAPI theo tài khoản hiện tại. Hãy đối chiếu mã máy qua kênh tin cậy. Người có quyền truy cập thư mục vẫn có thể thấy trạng thái máy, kích thước và thời gian truyền.
- Bản mã hóa vẫn ở thư mục chung sau khi nhận. Xem hướng dẫn F1 để quản lý dung lượng. Tệp người dùng và khóa thiết bị không được đưa vào bản phát hành GitHub.

## Cập nhật

Bản EXE kiểm tra GitHub **một lần khi mở** nếu đã bật cập nhật tự động. Khi có bản ổn định mới, ứng dụng tải tệp về, đối chiếu SHA-256 và cài khi đóng. Có thể bấm nút phiên bản để kiểm tra thủ công hoặc cài và mở lại ngay. Tắt tự động trong **Thiết lập**.

## Dựng và kiểm thử

Dùng Windows x64, Python 3.13 và PowerShell. WinRAR trên máy dựng cho phép chạy thêm các bài kiểm thử RAR thật.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-build.txt
python -X utf8 -m unittest discover -v
pwsh -File .\build.ps1
```

Kết quả trong `dist` gồm bản portable và bộ cài. Dùng `-PortableOnly` nếu chỉ cần bản portable. Tham số `--self-test` kiểm tra giao diện, tài nguyên và gửi nhận mã hóa trong thư mục tạm bằng dữ liệu giả, không kết nối dịch vụ đồng bộ hoặc GPM-Login.

## Giấy phép

Mã nguồn dự án dùng MIT. Xem [thông báo giấy phép thư viện](THIRD_PARTY_NOTICES.txt). WinRAR do người dùng cài riêng và không nằm trong bộ cài.
