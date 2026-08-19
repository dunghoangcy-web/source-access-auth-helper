# EBS Source Access Auth Helper

Ứng dụng Windows nhận deep link `ebs-auth://task/...`, mở Chromium để người vận hành tự đăng nhập Facebook và upload `SessionArtifact` một lần về Collector Orchestrator.

Helper không nhận mật khẩu, không giải CAPTCHA và không kết nối trực tiếp OpenBao.

## Cài đặt từ Portal

1. Mở `http://localhost:5173/tai-khoan-truy-cap`.
2. Chọn **Tải Windows Helper**.
3. Giải nén toàn bộ ZIP vào một thư mục cố định.
4. Chạy `EBS-Auth-Helper.exe` một lần. App tự đăng ký protocol `ebs-auth://` cho user Windows hiện tại, không cần quyền Administrator.
5. Quay lại Portal và chọn **Re-authenticate**. Windows sẽ mở Helper và Helper sẽ mở Chromium để đăng nhập.

Không di chuyển riêng file EXE ra khỏi thư mục đã giải nén vì app cần thư mục `_internal` và `ms-playwright` đi kèm.

## Trỏ Helper vào Collector Orchestrator

Helper đọc địa chỉ Collector Orchestrator từ biến môi trường `EBS_ORCHESTRATOR_URL` (mặc định `http://127.0.0.1:8090` nếu không đặt). Deep link `ebs-auth://task/...` KHÔNG mang theo địa chỉ này.

Với cluster `ebs-dev` dùng chung (MicroK8s, 3 node `10.86.222.65-67`): **không** dùng hostname Ingress `ebs-dev-api.dhs.com` — hostname đó chỉ phân giải trên máy có sẵn dòng thủ công trong `hosts` (Ingress định tuyến theo Host header, gọi thẳng IP không kèm Host header đúng sẽ nhận 404). `collector-orchestrator` Service đã được expose qua NodePort `30890` (patch trong `overlays/ebs-dev/kustomization.yaml`) để gọi thẳng bằng IP, không phụ thuộc DNS/hosts:

```powershell
[Environment]::SetEnvironmentVariable("EBS_ORCHESTRATOR_URL", "http://10.86.222.65:30890", "User")
```

Sau khi đặt biến môi trường User, cần đăng xuất/đăng nhập lại Windows (hoặc khởi động lại `explorer.exe`) để tiến trình được `ebs-auth://` protocol handler khởi chạy (qua Explorer) nhận giá trị mới — mở PowerShell mới không đủ vì `explorer.exe` đang chạy không tự đọc lại biến môi trường.

## Build bản phát hành local

Từ thư mục này:

```powershell
.\build-release.ps1
```

Script tạo portable app và đặt archive tại:

```text
../web-portal/public/downloads/EBS-Auth-Helper-windows-x64.zip
```

Archive được ignore khỏi Git vì chứa Chromium và có kích thước lớn. Mỗi máy phát triển cần chạy script build trước khi phục vụ Portal nếu chưa có file download local.

## Chạy development

```powershell
python -m pip install -e .
playwright install chromium
ebs-auth-helper "ebs-auth://task/<id>?token=<one-time-token>"
```
