from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import sys
import threading
import urllib.parse
import urllib.request
import winreg
from pathlib import Path
from typing import Any, Callable

Progress = Callable[[str], None]

TIKTOK_LOGIN_SETTLE_SECONDS = 5.0


def parse_deep_link(value: str) -> tuple[str, str, str]:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "ebs-auth" or parsed.netloc != "task":
        raise ValueError("Deep link phải có dạng ebs-auth://task/{taskId}?token=...")
    task_id = parsed.path.strip("/")
    qs = urllib.parse.parse_qs(parsed.query)
    token = qs.get("token", [""])[0]
    provider = qs.get("provider", ["FACEBOOK"])[0]
    if not task_id or not token:
        raise ValueError("Deep link thiếu task ID hoặc token")
    return task_id, token, provider


def deep_link_kind(value: str) -> str:
    """`task` cho luồng re-auth Facebook hiện có, `tiktok-rescue` cho luồng giải cứu
    session TikTok bị captcha/verify chặn (gọi thẳng sc-adapter-service + OpenBao,
    không qua Collector Orchestrator vì TikTok Adapter chỉ dùng một session chung)."""
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "ebs-auth":
        raise ValueError("Deep link phải có scheme ebs-auth://")
    return parsed.netloc


def register_protocol(executable: str | None = None) -> None:
    command_path = str(Path(executable or sys.executable).resolve())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\ebs-auth") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:EBS Source Access Authentication")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(
        winreg.HKEY_CURRENT_USER, r"Software\Classes\ebs-auth\shell\open\command"
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f'"{command_path}" "%1"')


def configure_bundled_browser() -> None:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None
    if base and (base / "ms-playwright").is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(base / "ms-playwright")


async def authenticate(
    deep_link: str, orchestrator_url: str, timeout_seconds: int, progress: Progress = lambda _: None
) -> None:
    task_id, token, provider = parse_deep_link(deep_link)
    helper_id = f"{platform.node()}-windows-helper"
    base = orchestrator_url.rstrip("/") + f"/api/v1/collector/authentication-tasks/{task_id}"

    browser = None
    context = None
    try:
        progress("Đang kết nối Collector Orchestrator…")
        await asyncio.to_thread(_post_json, base + "/claim", {"token": token, "helper_id": helper_id})

        configure_bundled_browser()
        from playwright.async_api import async_playwright

        from ebs_auth_helper.tiktok_rescue import _looks_blocked

        progress("Đang mở Chromium…")
        async with async_playwright() as playwright:
            # --disable-blink-features=AutomationControlled + ẩn navigator.webdriver: chỉ để
            # trang không nhận nhầm cửa sổ này là bot và chặn kênh xác nhận QR — người vận hành
            # vẫn tự quét QR/tự nhập mật khẩu, Helper không đọc hộ hay giải captcha hộ.
            browser = await playwright.chromium.launch(
                headless=False, args=["--disable-blink-features=AutomationControlled"]
            )
            context = await browser.new_context(locale="vi-VN")
            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', { get: () => undefined });"
            )
            page = await context.new_page()
            if provider == "TIKTOK":
                await page.goto("https://www.tiktok.com/login", wait_until="domcontentloaded")
                progress(
                    "Hãy đăng nhập TikTok trong cửa sổ Chromium. Helper không đọc mật khẩu của bạn. "
                    "Đừng đóng cửa sổ — hệ thống sẽ tự đóng khi thấy dòng \"Hoàn tất\"."
                )
            else:
                await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
                progress(
                    "Hãy đăng nhập Facebook trong cửa sổ Chromium. Helper không đọc mật khẩu của bạn. "
                    "Đừng đóng cửa sổ — hệ thống sẽ tự đóng khi thấy dòng \"Hoàn tất\"."
                )
            deadline = asyncio.get_running_loop().time() + timeout_seconds
            tiktok_sessionid_seen_at: float | None = None
            while asyncio.get_running_loop().time() < deadline:
                if provider == "TIKTOK":
                    cookies = await context.cookies("https://www.tiktok.com")
                    names = {str(cookie.get("name")) for cookie in cookies}
                    if "sessionid" not in names:
                        tiktok_sessionid_seen_at = None
                    else:
                        html = await page.content()
                        if _looks_blocked(html, page.url):
                            # TikTok thường yêu cầu xác minh thêm vài giây sau khi có cookie
                            # sessionid — không chụp/upload phiên ngay, chờ người vận hành tự
                            # xử lý xong mới coi là đăng nhập ổn định.
                            tiktok_sessionid_seen_at = None
                            progress("TikTok yêu cầu xác minh thêm — hãy tự xử lý trong cửa sổ Chromium.")
                        elif tiktok_sessionid_seen_at is None:
                            tiktok_sessionid_seen_at = asyncio.get_running_loop().time()
                            progress("Đã đăng nhập — chờ vài giây phòng TikTok yêu cầu xác minh thêm...")
                        elif (
                            asyncio.get_running_loop().time() - tiktok_sessionid_seen_at
                            >= TIKTOK_LOGIN_SETTLE_SECONDS
                        ):
                            progress("Đã đăng nhập ổn định. Đang gửi phiên an toàn về hệ thống…")
                            artifact = bytearray(
                                json.dumps(await context.storage_state(), ensure_ascii=False).encode("utf-8")
                            )
                            await asyncio.to_thread(_upload, base + "/session-artifact", token, artifact)
                            progress("Hoàn tất. Bạn có thể quay lại Portal.")
                            return
                else:
                    cookies = await context.cookies("https://www.facebook.com")
                    names = {str(cookie.get("name")) for cookie in cookies}
                    if {"c_user", "xs"}.issubset(names):
                        progress("Đã đăng nhập. Đang gửi phiên an toàn về hệ thống…")
                        artifact = bytearray(
                            json.dumps(await context.storage_state(), ensure_ascii=False).encode("utf-8")
                        )
                        await asyncio.to_thread(_upload, base + "/session-artifact", token, artifact)
                        progress("Hoàn tất. Bạn có thể quay lại Portal.")
                        return
                await asyncio.sleep(1)
            raise TimeoutError("Không phát hiện phiên đăng nhập trước timeout")
    except BaseException as failure:
        try:
            await asyncio.to_thread(
                _post_json, base + "/fail", {"failure_code": type(failure).__name__.upper()}
            )
        except Exception:
            pass
        raise
    finally:
        # Người vận hành có thể tự đóng cửa sổ Chromium (vd. tưởng đã xong ngay sau khi
        # đăng nhập) trước khi vòng lặp trên phát hiện cookie — context/browser lúc đó
        # đã đóng, gọi close() lần nữa sẽ ném lỗi mới và đè mất lỗi/kết quả gốc đang
        # propagate qua khối except ở trên. Đây chỉ là dọn dẹp, không phải nghiệp vụ,
        # nên nuốt lỗi "đã đóng rồi" thay vì để nó thế chỗ nguyên nhân thật.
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


def _post_json(url: str, body: dict[str, Any]) -> None:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15):
        return


def _upload(url: str, token: str, artifact: bytearray | bytes) -> None:
    request = urllib.request.Request(
        url,
        data=bytes(artifact),
        headers={
            "Content-Type": "application/octet-stream",
            "X-Upload-Token": token,
            "X-Artifact-Type": "PLAYWRIGHT_STORAGE_STATE",
            "X-Artifact-Version": "1",
            "X-Artifact-Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30):
            return
    finally:
        if isinstance(artifact, bytearray):
            for index in range(len(artifact)):
                artifact[index] = 0


def _friendly_error_message(failure: BaseException) -> str:
    """Playwright báo 'closed' bằng thông điệp kỹ thuật khó hiểu (vd. 'BrowserContext.close:
    Target page, context or browser has been closed') khi người vận hành tự đóng cửa sổ
    Chromium trước khi Helper kịp xác nhận đăng nhập xong — dịch sang hướng dẫn hành động
    rõ ràng thay vì hiện nguyên văn lỗi nội bộ."""
    text = str(failure)
    lowered = text.lower()
    if "closed" in lowered and ("browser" in lowered or "target page" in lowered or "context" in lowered):
        return (
            "Cửa sổ Chromium đã bị đóng trước khi đăng nhập được xác nhận hoàn tất. "
            "Vui lòng mở lại link xác thực từ Portal và không đóng cửa sổ cho tới khi "
            "thấy dòng \"Hoàn tất\"."
        )
    return text


def run_window(
    deep_link: str | None,
    orchestrator_url: str,
    timeout_seconds: int,
    *,
    tiktok_adapter_url: str = "",
    openbao_url: str = "",
) -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("EBS Source Access Auth Helper")
    root.geometry("560x300")
    root.minsize(520, 280)
    root.configure(bg="#f5f7fb")
    register_protocol()

    frame = ttk.Frame(root, padding=28)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="EBS Auth Helper", font=("Segoe UI", 19, "bold")).pack(anchor="w")
    ttk.Label(
        frame,
        text="Đăng nhập Facebook / giải cứu session TikTok an toàn cho crawler.",
        font=("Segoe UI", 10),
    ).pack(anchor="w", pady=(6, 22))
    status = tk.StringVar(value="Ứng dụng đã được cài và sẵn sàng mở từ Portal.")
    ttk.Label(frame, textvariable=status, wraplength=490, font=("Segoe UI", 11)).pack(
        anchor="w", fill="x"
    )
    progress = ttk.Progressbar(frame, mode="indeterminate")
    progress.pack(fill="x", pady=(22, 18))
    close = ttk.Button(frame, text="Đóng", command=root.destroy)
    close.pack(anchor="e")

    if deep_link:
        progress.start(12)
        close.configure(state="disabled")

        def update(value: str) -> None:
            root.after(0, status.set, value)

        def work() -> None:
            try:
                kind = deep_link_kind(deep_link)
                if kind == "tiktok-rescue":
                    from ebs_auth_helper.tiktok_rescue import rescue_tiktok_session

                    asyncio.run(
                        rescue_tiktok_session(
                            adapter_url=tiktok_adapter_url,
                            openbao_url=openbao_url,
                            timeout_seconds=timeout_seconds,
                            progress=update,
                        )
                    )
                else:
                    asyncio.run(authenticate(deep_link, orchestrator_url, timeout_seconds, update))
            except Exception as failure:
                error_msg = _friendly_error_message(failure)
                root.after(0, status.set, f"Không thể hoàn tất: {error_msg}")
                root.after(0, lambda msg=error_msg: messagebox.showerror("EBS Auth Helper", msg))
            finally:
                root.after(0, progress.stop)
                root.after(0, lambda: close.configure(state="normal"))

        threading.Thread(target=work, daemon=True).start()

    root.mainloop()


def run() -> None:
    parser = argparse.ArgumentParser(description="EBS Source Access Auth Helper")
    parser.add_argument("deep_link", nargs="?")
    parser.add_argument("--install", action="store_true")
    parser.add_argument(
        "--orchestrator-url",
        default=os.environ.get("EBS_ORCHESTRATOR_URL", "http://127.0.0.1:8070"),
    )
    parser.add_argument(
        "--tiktok-adapter-url",
        default=os.environ.get("EBS_TIKTOK_ADAPTER_URL", "http://127.0.0.1:8080/tiktok"),
        help="Base URL của sc-adapter-service cho luồng ebs-auth://tiktok-rescue/...",
    )
    parser.add_argument(
        "--openbao-url",
        default=os.environ.get("EBS_OPENBAO_URL", "http://127.0.0.1:8200"),
        help="Base URL OpenBao dùng để unwrap session TikTok đã export",
    )
    parser.add_argument("--timeout-seconds", type=int, default=600)
    args = parser.parse_args()
    if args.install:
        register_protocol()
        return
    run_window(
        args.deep_link,
        args.orchestrator_url,
        args.timeout_seconds,
        tiktok_adapter_url=args.tiktok_adapter_url,
        openbao_url=args.openbao_url,
    )


if __name__ == "__main__":
    run()
