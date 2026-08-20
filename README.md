# EBS Source Access Auth Helper

Ứng dụng Windows nhận deep link `ebs-auth://task/...`, mở Chromium để người vận hành tự đăng nhập Facebook và upload `SessionArtifact` một lần về Collector Orchestrator.

Helper không nhận mật khẩu, không giải CAPTCHA và không kết nối trực tiếp OpenBao.

## Giải cứu session TikTok (`ebs-auth://tiktok-rescue/session`)

Nhánh riêng, độc lập với luồng Facebook ở trên — dùng khi TikTok Adapter phát hiện
captcha/verify giữa lúc crawl và tự đánh dấu session dùng chung là `blocked`
(xem `sc-adapter-service`, `EBS_ENABLE_SESSION_RESCUE`). TikTok chỉ có một session
dùng chung (không phải nhiều tài khoản như Facebook) nên nhánh này gọi thẳng
sc-adapter-service + OpenBao, **không** qua Collector Orchestrator:

1. Helper gọi `POST {adapter}/internal/v1/tiktok/session-state/export` để lấy
   `wrapped_token` (dữ liệu session thật không đi qua response này).
2. Helper tự unwrap trực tiếp từ OpenBao (`POST {openbao}/v1/sys/wrapping/unwrap`,
   header `X-Vault-Token: <wrapped_token>`) — token dùng một lần, tự hết hạn.
3. Mở Chromium có giao diện, nạp sẵn session đó, người vận hành tự vượt captcha
   (helper không tự giải, không đọc mật khẩu).
4. Khi trang không còn dấu hiệu captcha/verify, helper lưu `storage_state` mới và
   `POST {adapter}/internal/v1/tiktok/session-state/import` để đẩy phiên đã sạch lên
   lại — trạng thái `blocked` tự động được gỡ.

Chạy thử ở local:

```powershell
python -m pip install -e .
playwright install chromium
ebs-auth-helper "ebs-auth://tiktok-rescue/session" --tiktok-adapter-url http://127.0.0.1:8080/tiktok --openbao-url http://127.0.0.1:8200
```

Base URL đọc từ `EBS_TIKTOK_ADAPTER_URL` (mặc định `http://127.0.0.1:8080/tiktok`) và
`EBS_OPENBAO_URL` (mặc định `http://127.0.0.1:8200`) nếu không truyền qua tham số dòng
lệnh — cùng quy ước với `EBS_ORCHESTRATOR_URL` của luồng Facebook.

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
