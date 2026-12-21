#!/usr/bin/env python3
"""Mirror just the temporary PICO Steam Guard challenge in a local window."""
import argparse
import base64
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk

if __package__:
    from .turnip import add_driver_options
else:
    from turnip import add_driver_options


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    parser.add_argument("--vr-test", action="store_true", help="Use the separate VR test container")
    parser.add_argument("--spirv-cache", action="store_true", help="Use the VR test SPIR-V cache")
    parser.add_argument("--fex-cache", action="store_true", help="Test windowed MSFS code caching")
    add_driver_options(parser)
    parser.add_argument("--launch", action="store_true", help="Start Steam sign-in on this headset")
    parser.add_argument("--debug-session", action="store_true")
    parser.add_argument("--fresh-login", action="store_true", help="Request a new QR instead of the saved sign-in")
    args = parser.parse_args()
    if args.spirv_cache and not (args.launch and args.vr_test):
        parser.error("--spirv-cache requires --launch --vr-test")
    if args.fex_cache and (args.vr_test or not args.launch):
        parser.error("--fex-cache requires --launch without --vr-test")
    serial = args.serial or subprocess.check_output(["adb", "get-serialno"], text=True).strip()
    root = tk.Tk()
    root.title("StratosXR · PICO Space Pro")
    root.configure(bg="#101a26")
    root.resizable(False, False)
    tk.Label(root, text="Microsoft Flight Simulator 2024", font=("Sans", 16, "bold"),
             bg="#101a26", fg="white", pady=16).pack()
    image = tk.Label(root, bg="#101a26", text="Connecting to Steam…", fg="white")
    image.pack()
    tk.Label(root, text="如出现二维码，请用手机 Steam 令牌确认登录 StratosXR PICO Space Pro\n"
             "仅确认你本人发起的登录。头显将加密保存本次 Steam 会话。",
             font=("Sans", 12), bg="#101a26", fg="white", padx=24, pady=18).pack()
    deadline = time.monotonic() + 210
    previous = None
    launcher = None

    def request_login():
        nonlocal launcher, deadline
        deadline = time.monotonic() + 210
        retry.pack_forget()
        image.configure(text="正在连接 Steam…")
        launcher = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("steam.py")),
                                     "launch", "--serial", serial] + (["--debug-session"] if args.debug_session else [])
                                     + (["--vr-test"] if args.vr_test else [])
                                     + (["--spirv-cache"] if args.spirv_cache else [])
                                     + (["--fex-cache"] if args.fex_cache else [])
                                     + (["--fresh-login"] if args.fresh_login else [])
                                     + (["--turnip-v41-patched"] if args.turnip_v41 == "patched" else
                                        ["--turnip-v41"] if args.turnip_v41 else []))
        root.after(750, refresh)

    retry = tk.Button(root, text="重新获取二维码", command=request_login)

    def failed():
        nonlocal previous
        previous = None
        image.configure(image="", text="扫码会话已结束，请检查头显上的提示")
        image.photo = None
        retry.pack(pady=(0, 20))

    def refresh():
        nonlocal previous
        if time.monotonic() > deadline:
            failed()
            return
        try:
            result = subprocess.run(["adb", "-s", serial, "exec-out", "run-as", "com.winlator.cmod",
                                     "cat", "cache/stratos-qr.png"], capture_output=True, timeout=4)
            data = result.stdout
        except subprocess.TimeoutExpired:
            data = b""
        if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) < 200000:
            if previous != data:
                try:
                    photo = tk.PhotoImage(data=base64.b64encode(data), format="png")
                except tk.TclError:
                    root.after(500, refresh)
                    return
                image.configure(image=photo, text="")
                image.photo = photo
                previous = data
                print("Steam Guard challenge displayed locally.", flush=True)
        elif previous or (launcher and launcher.poll() is not None):
            try:
                status = subprocess.run(["adb", "-s", serial, "shell",
                                         "logcat -d -s StratosSteam:I | tail -1"],
                                        capture_output=True, timeout=8)
            except subprocess.TimeoutExpired:
                root.after(1000, refresh)
                return
            if b"failed-" in status.stdout or (launcher and launcher.poll() not in (None, 0)):
                failed()
                return
            if b"launch" in status.stdout or b"account" in status.stdout:
                root.destroy()
                return
        root.after(1200, refresh)

    root.after(0, request_login if args.launch else refresh)
    root.mainloop()


if __name__ == "__main__":
    main()
