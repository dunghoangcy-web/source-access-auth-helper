from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from typing import Any, Callable

Progress = Callable[[str], None]

TIKTOK_RESCUE_URL = "https://www.tiktok.com/foryou"
POLL_INTERVAL_SECONDS = 2.0

# Cùng bộ tín hiệu captcha/verify với ebs_tiktok_adapter.infrastructure.tiktok.diagnostics
# — không import trực tiếp module đó vì Auth Helper là app đóng gói portable riêng
# (chỉ collect playwright khi build), không kéo theo dependency của sc-adapter-service.
_BLOCKED_MARKERS = (
    "xác minh bạn không phải người máy",
    "please verify you are a human",
    "slide to verify",
    "select all images with",
)


def _looks_blocked(html: str, url: str) -> bool:
    lowered = " ".join((html or "").split()).lower()
    if "captcha" in (url or "").lower():
        return True
    if 'class="verify-container' in lowered or 'id="verify-bar-container' in lowered:
        return True
    return any(marker in lowered for marker in _BLOCKED_MARKERS)


def _looks_logged_out(html: str, url: str) -> bool:
    """Cùng tín hiệu SESSION_EXPIRED với ebs_tiktok_adapter.infrastructure.tiktok.diagnostics
    — vận hành viên có thể vô tình bị TikTok đăng xuất trong lúc xử lý captcha thay vì
    thấy lại tường verify; nếu không bắt riêng trường hợp này, helper sẽ tưởng nhầm là
    đã hết chặn và lưu lại một phiên chưa đăng nhập."""
    lowered = " ".join((html or "").split()).lower()
    if "/login" in (url or "").lower():
        return True
    return 'data-e2e="logincontainer"' in lowered


def _request_json(url: str, body: dict[str, Any], *, headers: dict[str, str] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise urllib.error.HTTPError(exc.url, exc.code, f"{exc.reason}: {detail}", exc.headers, exc.fp) from None

#quan trọng
async def rescue_tiktok_session(
    *, adapter_url: str, openbao_url: str, timeout_seconds: int, progress: Progress = lambda _: None
) -> None:
    """Tải phiên TikTok dùng chung đang bị captcha/verify chặn, mở Chromium có giao
    diện với đúng phiên đó, chờ người vận hành tự vượt captcha, rồi đẩy phiên đã sạch
    lên lại. Không đọc mật khẩu, không tự giải captcha — chỉ quan sát DOM/URL."""
    adapter_base = adapter_url.rstrip("/")

    progress("Đang tải phiên TikTok đang bị chặn...")
    export = await asyncio.to_thread(_request_json, f"{adapter_base}/internal/v1/tiktok/session-state/export", {})
    wrapped_token = export["wrapped_token"]
    unwrapped = await asyncio.to_thread(
        _request_json,
        f"{openbao_url.rstrip('/')}/v1/sys/wrapping/unwrap",
        {},
        headers={"X-Vault-Token": wrapped_token},
    )
    state = unwrapped["data"]

    from playwright.async_api import async_playwright

    progress("Đang mở Chromium với phiên hiện tại...")
    browser = None
    context = None
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=False)
            context = await browser.new_context(storage_state=state, locale="vi-VN")
            page = await context.new_page()
            await page.goto(TIKTOK_RESCUE_URL, wait_until="domcontentloaded")
            progress(
                "Hãy tự vượt captcha/xác minh trong cửa sổ Chromium vừa mở. "
                "Đừng đóng cửa sổ — hệ thống sẽ tự đóng khi thấy dòng \"Hoàn tất\"."
            )
            deadline = asyncio.get_running_loop().time() + timeout_seconds
            while asyncio.get_running_loop().time() < deadline:
                html = await page.content()
                if _looks_blocked(html, page.url):
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
                    continue
                if _looks_logged_out(html, page.url):
                    raise RuntimeError(
                        "Phiên đã bị đăng xuất trong lúc xác minh (TikTok chuyển hướng "
                        "sang trang đăng nhập thay vì hiện lại captcha) — không thể giải "
                        "cứu, cần chạy lại `tiktok-adapter-login` để đăng nhập phiên mới."
                    )
                cookies = await context.cookies()
                if not any(cookie["name"] == "sessionid" for cookie in cookies):
                    raise RuntimeError(
                        "Không còn cookie đăng nhập (sessionid) sau khi hết captcha — "
                        "phiên đã mất hiệu lực, cần chạy lại `tiktok-adapter-login` để "
                        "đăng nhập phiên mới."
                    )
                progress("Đã hết captcha. Đang lưu phiên mới về hệ thống...")
                new_state = await context.storage_state()
                await asyncio.to_thread(
                    _request_json, f"{adapter_base}/internal/v1/tiktok/session-state/import", new_state
                )
                progress("Hoàn tất. Bạn có thể đóng cửa sổ này.")
                return
            raise TimeoutError("Không phát hiện captcha đã được giải trước timeout")
    finally:
        # Cùng lý do với main.py::authenticate() — nếu người vận hành tự đóng cửa sổ
        # Chromium trước khi vòng lặp phát hiện xong captcha, context/browser đã đóng
        # rồi thì gọi close() lần nữa sẽ ném lỗi mới và đè mất lỗi/kết quả gốc đang
        # propagate lên trên.
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                await browser.close()
            except Exception:
                pass
