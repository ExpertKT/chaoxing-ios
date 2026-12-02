# -*- coding: utf-8 -*-
"""
一键起控制链路：tunnel -> runwda -> 等 WDA ready。

    python link.py             # 起链路并等就绪
    python link.py --check     # 只检查现状，不启进程
    python link.py --stop      # 杀掉本脚本起的进程

两个子进程的日志落在 scratch/tunnel.log / scratch/wda.log，
起不来先看这两个文件，别看控制台。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

import wda

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / "scratch"
SCRATCH.mkdir(exist_ok=True)
TUNNEL_LOG = SCRATCH / "tunnel.log"
WDA_LOG = SCRATCH / "wda.log"
PIDFILE = SCRATCH / "link-pids.json"


def spawn(args: list[str], log: Path) -> subprocess.Popen:
    f = log.open("a", encoding="utf-8", errors="replace")
    f.write(f"\n===== {time.strftime('%Y-%m-%dT%H:%M:%S')} {' '.join(args)}\n")
    f.flush()
    return subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")


def cmd_check() -> int:
    devs = wda.list_devices()
    print(f"设备数: {len(devs)}")
    for d in devs:
        print(f"  {d.get('Udid') or d.get('udid')}  {d.get('DeviceName', '')}  "
              f"iOS {d.get('ProductVersion', '?')}")
    w = wda.WDA()
    if w.alive():
        st = w.status()
        print(f"WDA: ready  {st.get('value', {}).get('ready')}  "
              f"{st.get('value', {}).get('message', '')}")
        return 0
    print("WDA: 不可达（tunnel 或 runwda 没起）")
    return 1


def cmd_stop() -> int:
    import json
    if not PIDFILE.exists():
        print("没有记录在案的进程")
        return 0
    pids = json.loads(PIDFILE.read_text("utf-8"))
    for name, pid in pids.items():
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True)
        print(f"{name} pid={pid} -> {r.returncode}")
    PIDFILE.unlink(missing_ok=True)
    return 0


def cmd_start(wait_s: int = 120) -> int:
    udid = wda.first_udid()
    print(f"设备: {udid}")

    print("起 tunnel …")
    p_tunnel = spawn([str(wda.IOS_EXE), "tunnel", "start", f"--udid={udid}"], TUNNEL_LOG)
    time.sleep(6)
    if p_tunnel.poll() is not None:
        print(f"tunnel 退出了(exit={p_tunnel.returncode})，看 {TUNNEL_LOG}")

    print("起 runwda …")
    p_wda = spawn([str(wda.IOS_EXE), "runwda",
                   f"--bundleid={wda.WDA_BUNDLE_ID}",
                   f"--testrunnerbundleid={wda.WDA_BUNDLE_ID}",
                   "--xctestconfig=WebDriverAgentRunner.xctest",
                   f"--udid={udid}"], WDA_LOG)

    PIDFILE.write_text(f'{{"tunnel": {p_tunnel.pid}, "wda": {p_wda.pid}}}', "utf-8")

    w = wda.WDA()
    t0 = time.time()
    while time.time() - t0 < wait_s:
        if w.alive():
            st = w.status()
            ready = st.get("value", {}).get("ready")
            print(f"\nWDA 通了，用时 {time.time() - t0:.0f}s，ready={ready}")
            if not ready:
                print("WDA 进程在但没 ready，再等几秒…")
                time.sleep(5)
            return 0
        time.sleep(2)
        print(".", end="", flush=True)
    print(f"\n{wait_s}s 内 WDA 没起来。看日志:\n  {TUNNEL_LOG}\n  {WDA_LOG}")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--stop", action="store_true")
    ap.add_argument("--wait", type=int, default=120)
    a = ap.parse_args()
    if a.check:
        return cmd_check()
    if a.stop:
        return cmd_stop()
    return cmd_start(a.wait)


if __name__ == "__main__":
    sys.exit(main())
