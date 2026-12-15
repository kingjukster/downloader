#!/usr/bin/env python3
"""Start and inspect one hidden Windows downloader job."""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
STATE = ROOT / "work" / "background-job.json"
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


class FileTime(ctypes.Structure):
    _fields_ = [("low", ctypes.c_ulong), ("high", ctypes.c_ulong)]


def process_identity(pid: int) -> int | None:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(FileTime)] * 4
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        code = ctypes.c_ulong()
        created = FileTime()
        exited = FileTime()
        kernel_time = FileTime()
        user_time = FileTime()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != STILL_ACTIVE:
            return None
        if not kernel.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return None
        return (created.high << 32) | created.low
    finally:
        kernel.CloseHandle(handle)


def is_running(state: dict) -> bool:
    return state.get("identity") is not None and process_identity(state["pid"]) == state["identity"]


def read_state() -> dict | None:
    if not STATE.exists():
        return None
    return json.loads(STATE.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start", help="Start a hidden job and return immediately")
    start.add_argument("--url-file", type=Path, required=True)
    start.add_argument("--output", type=Path, required=True)
    start.add_argument("--parallel", type=int, default=3)
    start.add_argument(
        "--expand-show-pages",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Expand lone /shows/ links into episodes (default: enabled)",
    )
    start.add_argument("--dry-run", action="store_true", help="Validate and print the command only")
    sub.add_parser("status", help="Show whether the job is running and its log path")
    sub.add_parser("stop", help="Stop the job and its child processes; current files may be incomplete")
    args = parser.parse_args()

    if os.name != "nt":
        parser.error("this launcher currently supports Windows only")

    if args.command == "status":
        state = read_state()
        if not state:
            print("No background job recorded.")
            return 0
        print(f"{'Running' if is_running(state) else 'Stopped'}: PID {state['pid']}")
        print(f"Log: {state['log']}")
        print(f"Output: {state['output']}")
        return 0

    if args.command == "stop":
        state = read_state()
        if not state or not is_running(state):
            print("No running background job.")
            return 0
        result = subprocess.run(["taskkill", "/PID", str(state["pid"]), "/T", "/F"], check=False)
        return result.returncode

    url_file = args.url_file.resolve()
    output = args.output.resolve()
    if not url_file.is_file():
        parser.error(f"URL file does not exist: {url_file}")
    if not any(line.strip() and not line.lstrip().startswith("#") for line in url_file.read_text(encoding="utf-8").splitlines()):
        parser.error("URL file has no links")
    if args.parallel < 1 or args.parallel > 4:
        parser.error("--parallel must be between 1 and 4")
    if not output.anchor or not Path(output.anchor).exists():
        parser.error(f"output drive is unavailable: {output.anchor}")
    if output.exists() and not output.is_dir():
        parser.error(f"output is not a directory: {output}")
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        parser.error("ffmpeg and ffprobe must be on PATH")
    try:
        import playwright  # noqa: F401
    except ImportError:
        parser.error("Playwright is not installed for this Python interpreter")

    existing = read_state()
    if existing and is_running(existing):
        parser.error(f"job {existing['pid']} is already running; inspect it with status")

    command = [
        sys.executable,
        str(ROOT / "download_from_captured_m3u8.py"),
        "--url-file", str(url_file),
        "--output", str(output),
        "--parallel", str(args.parallel),
        "--skip-existing",
        "--no-visible",
        "--no-auto-expand",
    ]
    if args.expand_show_pages:
        command.append("--expand-show-pages")
    if args.dry_run:
        print(subprocess.list2cmdline(command))
        return 0

    STATE.parent.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = STATE.parent / f"background-{stamp}.log"
    env = os.environ.copy()
    env["DOWNLOADER_BACKGROUND"] = "1"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )
    identity = process_identity(process.pid)
    state = {"pid": process.pid, "identity": identity, "log": str(log_path), "output": str(output), "url_file": str(url_file), "started": stamp}
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print(f"Started hidden job {process.pid}. Log: {log_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
