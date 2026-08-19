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


def parse_deep_link(value: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "ebs-auth" or parsed.netloc != "task":
        raise ValueError("Deep link phải có dạng ebs-auth://task/{taskId}?token=...")
    task_id = parsed.path.strip("/")
    token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
    if not task_id or not token:
        raise ValueError("Deep link thiếu task ID hoặc token")
    return task_id, token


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
    task_id, token = parse_deep_link(deep_link)
    helper_id = f"{platform.node()}-windows-helper"
    base = orchestrator_url.rstrip("/") + f"/api/v1/collector/authentication-tasks/{task_id}"

    browser = None
    context = None
    try:
        progress("Đang kết nối Collector Orchestrator…")
        await asyncio.to_thread(_post_json, base + "/claim", {"token": token, "helper_id": helper_id})

        configure_bundled_browser()
        from playwright.async_api import async_playwright

        progress("Đang mở Chromium…")
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=False)
            context = await browser.new_context(locale="vi-VN")
            page = await context.new_page()
            await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
            progress("Hãy đăng nhập Facebook trong cửa sổ Chromium. Helper không đọc mật khẩu của bạn.")
            deadline = asyncio.get_running_loop().time() + timeout_seconds
            while asyncio.get_running_loop().time() < deadline:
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
        if context is not None:
            await context.close()
        if browser is not None:
            await browser.close()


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


def run_window(deep_link: str | None, orchestrator_url: str, timeout_seconds: int) -> None:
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
        text="Đăng nhập Facebook an toàn cho crawler. Mật khẩu không đi qua EBS.",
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
                asyncio.run(authenticate(deep_link, orchestrator_url, timeout_seconds, update))
            except Exception as failure:
                root.after(0, status.set, f"Không thể hoàn tất: {failure}")
                root.after(0, lambda: messagebox.showerror("EBS Auth Helper", str(failure)))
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
        default=os.environ.get("EBS_ORCHESTRATOR_URL", "http://127.0.0.1:8090"),
    )
    parser.add_argument("--timeout-seconds", type=int, default=600)
    args = parser.parse_args()
    if args.install:
        register_protocol()
        return
    run_window(args.deep_link, args.orchestrator_url, args.timeout_seconds)


if __name__ == "__main__":
    run()
