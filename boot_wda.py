# -*- coding: utf-8 -*-
"""
一键把 iPhone 控制链路拉起来：tunnel -> WDA -> 等 ready。

    python boot_wda.py            # 起链路
    python boot_wda.py --check    # 只看现状
    python boot_wda.py --stop     # 停掉本脚本起的进程

断了（拔线、手机移动、锁屏）之后重跑这条就行。
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
IOS = ROOT / "tools" / "go-ios" / "ios.exe"
SCRATCH = ROOT / "scratch"
SCRATCH.mkdir(exist_ok=True)
PIDFILE = SCRATCH / "boot-pids.json"

# Sideloadly 签名会给 bundle id 加随机后缀，所以从环境变量读。
# 查真实值：ios apps --list | grep WebDriverAgent
BUNDLE = os.environ.get("WDA_BUNDLE", "com.facebook.WebDriverAgentRunner.xctrunner")


def run(*args, timeout=60):
    return subprocess.run([str(IOS), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def jload(text: str):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # go-ios 有时把日志和 JSON 混在一行，取最后一个 '{' 开头
        i = text.find("{")
        if i >= 0:
            try:
                return json.loads(text[i:])
            except json.JSONDecodeError:
                return None
    return None


def devices() -> list[str]:
    p = run("list", "--pretty")
    d = jload(p.stdout)
    return (d or {}).get("deviceList") or []


def tunnel_info():
    p = run("tunnel", "ls")
    d = jload(p.stdout)
    if isinstance(d, list) and d:
        return d[0]
    return None


def wda_ready() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8100/status", timeout=6) as r:
            v = json.loads(r.read().decode("utf-8", "replace"))
        return bool((v.get("value") or {}).get("ready"))
    except Exception:
        return False


def spawn_log(name: str, args: list[str]) -> subprocess.Popen:
    f = (SCRATCH / f"{name}.log").open("a", encoding="utf-8", errors="replace")
    f.write(f"\n===== {time.strftime('%Y-%m-%dT%H:%M:%S')} {' '.join(args)}\n")
    f.flush()
    return subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")


def cmd_check() -> int:
    devs = devices()
    print(f"设备: {devs or '无'}")
    t = tunnel_info()
    print(f"tunnel: {t or '无'}")
    print(f"WDA ready: {wda_ready()}")
    return 0 if (devs and wda_ready()) else 1


def cmd_stop() -> int:
    if not PIDFILE.exists():
        print("没有记录")
        return 0
    pids = json.loads(PIDFILE.read_text("utf-8"))
    for name, pid in pids.items():
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, text=True)
        print(f"killed {name} {pid}")
    PIDFILE.unlink(missing_ok=True)
    return 0


def cmd_start() -> int:
    devs = devices()
    if not devs:
        print("没检测到 iPhone：插好线、解锁、点『信任』", file=sys.stderr)
        return 1
    udid = devs[0]
    print(f"设备: {udid}")

    info = tunnel_info()
    if not info:
        print("起 userspace tunnel …")
        p_tun = spawn_log("boot-tunnel", [str(IOS), "tunnel", "start", "--userspace", f"--udid={udid}"])
        for _ in range(20):
            time.sleep(1.5)
            info = tunnel_info()
            if info:
                break
        if not info:
            print("tunnel 没起来，看 scratch/boot-tunnel.log", file=sys.stderr)
            return 1
        print(f"tunnel ok: {info.get('address')} rsd={info.get('rsdPort')} userspace={info.get('userspaceTunPort')}")
    else:
        p_tun = None
        print(f"tunnel 已存在: {info.get('address')} rsd={info.get('rsdPort')}")

    if wda_ready():
        print("WDA 已就绪")
        return 0

    print("起 WDA …")
    args = [str(IOS), "ui", "run", "wda",
            f"--bundleid={BUNDLE}", f"--test-runner-bundleid={BUNDLE}",
            "--xctest-config=WebDriverAgentRunner.xctest", "--host-port=8100"]
    if info.get("userspaceTun"):
        args += ["--tunnel-info-port=60105", f"--userspace-port={info.get('userspaceTunPort')}"]
    p_wda = spawn_log("boot-wda", args)

    for i in range(40):
        time.sleep(2)
        if wda_ready():
            print(f"WDA ready（{i * 2 + 2}s）")
            pids = {"wda": p_wda.pid}
            if p_tun:
                pids["tunnel"] = p_tun.pid
            PIDFILE.write_text(json.dumps(pids), "utf-8")
            return 0
        print(".", end="", flush=True)
    print("\nWDA 没 ready，看 scratch/boot-wda.log")
    print("常见原因：手机锁屏了（要解锁并保持亮屏）")
    return 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "--check":
        sys.exit(cmd_check())
    if cmd == "--stop":
        sys.exit(cmd_stop())
    sys.exit(cmd_start())
