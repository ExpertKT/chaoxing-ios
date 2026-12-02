# -*- coding: utf-8 -*-
"""
WDA 客户端 —— Windows 上控制 iPhone 的薄封装。

链路: Apple Mobile Device Service (usbmuxd :27015)
        -> go-ios.exe (tunnel / runwda)
        -> WebDriverAgent 监听设备 :8100
        -> 本机 http://127.0.0.1:8100 (go-ios forward 或 runwda 自带)

只用标准库。命令行自检:
    python wda.py status
    python wda.py source            # 打印无障碍树 XML
    python wda.py shot out.png
    python wda.py tap 200 400
    python wda.py type "hello"
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
IOS_EXE = ROOT / "tools" / "go-ios" / "ios.exe"
SCRATCH = ROOT / "scratch"
SCRATCH.mkdir(exist_ok=True)

DEFAULT_WDA = "http://127.0.0.1:8100"
UDID: str | None = None


# ---------------------------------------------------------------- go-ios 层

def goios(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    """调用 go-ios，stdout 单独返回，stderr 保留供排错。"""
    p = subprocess.run(
        [str(IOS_EXE), *args],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    return p


def _json_or_raw(p: subprocess.CompletedProcess):
    """go-ios 一般吐单行 JSON 到 stdout，日志走 stderr。解析失败就返回原文。"""
    out = (p.stdout or "").strip()
    if not out:
        return {"_raw": "", "_stderr": (p.stderr or "").strip(), "_code": p.returncode}
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return {"_raw": out, "_stderr": (p.stderr or "").strip(), "_code": p.returncode}


def list_devices() -> list[dict]:
    p = goios("list", "--pretty")
    data = _json_or_raw(p)
    return data.get("deviceList") or []


def first_udid() -> str:
    devs = list_devices()
    if not devs:
        raise SystemExit(
            "没检测到 iPhone。\n"
            "  1) USB 线插好，手机上点『信任此电脑』\n"
            "  2) 确认 Apple Mobile Device Service 在跑\n"
            "  3) 重跑: tools\\go-ios\\ios.exe list --pretty"
        )
    d = devs[0]
    return d.get("Udid") or d.get("udid") or d.get("UniqueDeviceID")


def start_tunnel(udid: str | None = None, wait: float = 6.0) -> None:
    """iOS 17+ 必须先有 tunnel，WDA 才能起来。已存在则 go-ios 会自己报错，忽略即可。"""
    args = ["tunnel", "start"]
    if udid:
        args += [f"--udid={udid}"]
    goios(*args, timeout=60)
    time.sleep(wait)


WDA_BUNDLE_ID = "com.facebook.WebDriverAgentRunner.xctrunner"


def start_wda(udid: str | None = None,
              bundle_id: str = WDA_BUNDLE_ID) -> subprocess.Popen:
    """后台跑 runwda。返回 Popen，交还调用方决定何时 kill。

    Runner.app 的 CFBundleIdentifier 与 test runner bundle id 同名，
    xctest 配置固定为 WebDriverAgentRunner.xctest。
    """
    args = [str(IOS_EXE), "runwda",
            f"--bundleid={bundle_id}",
            f"--testrunnerbundleid={bundle_id}",
            "--xctestconfig=WebDriverAgentRunner.xctest"]
    if udid:
        args.append(f"--udid={udid}")
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace")


def forward(local_port: int = 8100, device_port: int = 8100) -> subprocess.Popen:
    """没有 runwda 走 tunnel 时，用 usbmux 端口转发。"""
    return subprocess.Popen(
        [str(IOS_EXE), "forward", f"{local_port}", f"{device_port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )


# ---------------------------------------------------------------- HTTP 层

class WDAError(RuntimeError):
    pass


class WDA:
    def __init__(self, base: str = DEFAULT_WDA, session_id: str | None = None,
                 timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.sid = session_id
        self.timeout = timeout

    # -- 底层
    def req(self, method: str, path: str, body=None, timeout: float | None = None,
            _retry: bool = True):
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        r = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(r, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
                if not raw:
                    return None
                txt = raw.decode("utf-8", "replace")
                try:
                    return json.loads(txt)
                except json.JSONDecodeError:
                    return txt
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:800]
            # WDA 会话会过期/被回收，自动重建一次再重试
            if _retry and "invalid session id" in detail:
                self.sid = None
                for attempt in range(3):
                    try:
                        self.new_session()
                        time.sleep(0.4)
                        break
                    except WDAError:
                        time.sleep(0.6)
                return self.req(method, path, body, timeout, _retry=False)
            raise WDAError(f"{method} {path} -> HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise WDAError(
                f"{method} {path} 连不上 {self.base} ({e.reason})。"
                "WDA 没起来 / tunnel 断了 / 端口没转发。"
            ) from None

    # -- session
    def status(self) -> dict:
        return self.req("GET", "/status", timeout=8)

    def alive(self) -> bool:
        try:
            self.status()
            return True
        except Exception:
            return False

    def new_session(self, bundle_id: str | None = None) -> str:
        caps: dict = {"shouldWaitForQuiescence": False}
        if bundle_id:
            caps["bundleId"] = bundle_id
        body = {"capabilities": {"alwaysMatch": caps, "firstMatch": [{}]}}
        r = self.req("POST", "/session", body, timeout=90)
        val = (r or {}).get("value", r) or {}
        sid = val.get("sessionId") or (val.get("capabilities") or {}).get("sessionId")
        if not sid:
            raise WDAError(f"建 session 失败: {json.dumps(r, ensure_ascii=False)[:600]}")
        self.sid = sid
        return sid

    def ensure_session(self, bundle_id: str | None = None) -> str:
        if self.sid:
            return self.sid
        return self.new_session(bundle_id)

    def _s(self, tail: str) -> str:
        return f"/session/{self.ensure_session()}{tail}"

    # -- 观察
    def source(self, fmt: str = "xml") -> str:
        r = self.req("GET", self._s(f"/source?format={fmt}"), timeout=60)
        if isinstance(r, dict):
            v = r.get("value")
            return v if isinstance(v, str) else json.dumps(r, ensure_ascii=False)
        return r or ""

    def screenshot_bytes(self) -> bytes:
        import base64
        r = self.req("GET", "/screenshot", timeout=30)
        v = (r or {}).get("value") if isinstance(r, dict) else r
        if isinstance(v, str) and len(v) > 100:
            return base64.b64decode(v)
        r2 = self.req("GET", self._s("/screenshot"), timeout=30)
        v2 = (r2 or {}).get("value") if isinstance(r2, dict) else r2
        return base64.b64decode(v2)

    def screenshot(self, path: str | pathlib.Path) -> pathlib.Path:
        p = pathlib.Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(self.screenshot_bytes())
        return p

    def window_size(self) -> tuple[int, int]:
        r = self.req("GET", self._s("/window/size"))
        v = (r or {}).get("value", {}) or {}
        return int(v.get("width", 0)), int(v.get("height", 0))

    def orientation(self) -> str:
        r = self.req("GET", self._s("/orientation"))
        return (r or {}).get("value", "")

    # -- 动作
    def tap(self, x: float, y: float) -> None:
        # WDA 13.x：/wda/tap 可用，/wda/tap/0 已移除
        self.req("POST", self._s("/wda/tap"), {"x": int(x), "y": int(y)})

    def tap_element(self, eid: str) -> None:
        self.req("POST", self._s(f"/element/{eid}/click"))

    def swipe(self, x1: float, y1: float, x2: float, y2: float, dur: float = 0.3) -> None:
        self.req("POST", self._s("/wda/dragfromtoforduration"),
                 {"fromX": x1, "fromY": y1, "toX": x2, "toY": y2, "duration": dur})

    def type_text(self, text: str) -> None:
        self.req("POST", self._s("/wda/keys"), {"value": list(text)})

    def press(self, name: str) -> None:
        """name: home / volumeUp / volumeDown"""
        self.req("POST", self._s("/wda/pressButton"), {"name": name})

    def find_by_label(self, label: str) -> str | None:
        """按 label 精确定位元素，返回 element id。WDA 13.x 只认 xpath / name。"""
        xp = "//*[@label=" + json.dumps(label, ensure_ascii=False) + "]"
        r = self.req("POST", self._s("/element"), {"using": "xpath", "value": xp})
        v = (r or {}).get("value") or {}
        return v.get("ELEMENT") or v.get("element-6066-11e4-a52e-4f735466cecf")

    def click_label(self, label: str) -> bool:
        eid = self.find_by_label(label)
        if not eid:
            return False
        self.req("POST", self._s(f"/element/{eid}/click"))
        return True

    def close(self) -> None:
        if self.sid:
            try:
                self.req("DELETE", f"/session/{self.sid}", timeout=10)
            except Exception:
                pass
            self.sid = None


# ---------------------------------------------------------------- CLI 自检

def _cli(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    w = WDA()
    if cmd == "devices":
        print(json.dumps(list_devices(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "status":
        print(json.dumps(w.status(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "source":
        print(w.source())
        return 0
    if cmd == "shot":
        out = rest[0] if rest else str(SCRATCH / f"shot-{int(time.time())}.png")
        print(w.screenshot(out))
        return 0
    if cmd == "tap":
        w.tap(float(rest[0]), float(rest[1]))
        print("tapped", rest[:2])
        return 0
    if cmd == "type":
        w.type_text(rest[0] if rest else "")
        print("typed", len(rest[0]) if rest else 0, "chars")
        return 0
    if cmd == "size":
        print(w.window_size())
        return 0
    print(f"未知命令 {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(_cli(sys.argv[1:]))
    except WDAError as e:
        print(f"\n[WDA] {e}\n"
              f"排查: 1) iPhone 插好并信任  2) ios.exe list --pretty 有设备  "
              f"3) tunnel/runwda 已启动", file=sys.stderr)
        raise SystemExit(1)
