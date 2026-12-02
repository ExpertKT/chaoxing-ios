# chaoxing-ios — 学习通自动化（Windows 控 iPhone + 网页刷课）

两条独立的自动化线，都在 Windows 上跑，都用不到 macOS：

| 线 | 干什么 | 控制方式 |
|---|---|---|
| **A. 刷课** | 自动完成学习通课程的视频任务点 | CDP 驱动独立 Edge 实例，真实播放 |
| **B. 手机答题** | 读 iPhone 屏幕、答题、交卷 | go-ios + WebDriverAgent（USB） |

两者互不干扰，可以同时跑。

---

## A. 刷课（CDP + Edge）

### 原理
学习通的视频任务点要求「观看时长 ≥ 总时长 90%、不可拖拽、不可最小化」。所以这里不伪造接口，而是**真实播放**——播放器自己发心跳，服务端收到的是正常行为。

### 关键实现
- **独立 Edge profile**：不碰你日常用的浏览器。自带实例带 `--remote-debugging-port=9222`
- **递归穿透 iframe**：视频嵌在两层 iframe 里（`cards?num=1` → `ananas/modules/video/index.html`）
- **必须直接 `play()`**：播放器 `preload="none"`，点 UI 按钮不会加载资源
- **CDN 线路自动切换**：某些节的「公网1」源是坏的（`err.code=4`），失败时自动改点「公网2」
- **反节流启动参数**：`--disable-backgrounding-occluded-windows` 等，否则窗口在后台时 Chromium 会冻结 renderer，CDP 命令全部卡住

### 用法
```powershell
# 1. 起一个带调试端口的独立 Edge（profile 目录自选）
#    注意：Edge 136+ 不允许在默认 user-data-dir 上开调试端口，必须给独立目录

# 2. 扫描课程结构，生成待办列表
node cdp.mjs targets
node run-js.mjs js/scan.js --frame studentcourse

# 3. 逐节播放（断点续跑）
node drive.mjs

# 4. 挂守护：卡住/退出自动重启
node watchdog.mjs
```

进度记在 `scratch/done.json`，中断后重跑会跳过已完成的节。

### 已知限制
- 单个视频就是视频时长，**66 个任务点大约 8-14 小时**，无法压缩
- 部分课程开了 `captureInterval:10`（每 10 秒前置摄像头抓拍），这是唯一绕不过去的项
- 纯文档节没有「学习内容」tab，会被跳过——那类任务点需要另外处理

---

## B. 手机答题（go-ios + WDA）

### 链路
```
Apple Mobile Device Service (usbmuxd :27015)
  → go-ios tunnel start --userspace     (iOS 17+ 必须，不需要管理员)
  → go-ios ui run wda --host-port=8100  (起 WebDriverAgent)
  → http://127.0.0.1:8100               (WDA REST API)
```

### 一次性准备（手机侧）
1. USB 连电脑，点「信任」
2. 设置 → 隐私与安全性 → **有线配件 → 始终**（否则锁屏时 USB 数据被掐）
3. 用 go-ios 触发开发者模式菜单：
   ```powershell
   ios devmode enable     # 会失败，但菜单已经出现在设置里了
   ```
   然后 设置 → 隐私与安全性 → 开发者模式 → 打开 → 重启 → 解锁后再确认一次
4. 签名并安装 WebDriverAgent（用 Sideloadly 拖 ipa 即可，免费 Apple ID 7 天）
5. 设置 → 通用 → VPN与设备管理 → 信任你的开发者证书

### 挂载 Developer Disk Image（iOS 17+ 必须）
关键坑：`gs.apple.com`（Apple TSS 签名服务）用的证书由 **Apple 私有 CA** 签发，Windows 信任库里没有，`go-ios image auto` 会报 `x509: certificate signed by unknown authority`。

解决：用 `pymobiledevice3`，它的 TSS 请求天生 `verify=False`。
```powershell
pip install --user pymobiledevice3
python -m pymobiledevice3 mounter mount-personalized `
    devimages\ddi-XXXX\Restore\Image.dmg `
    devimages\ddi-XXXX\Restore\Firmware\Image.dmg.trustcache `
    devimages\ddi-XXXX\Restore\BuildManifest.plist
```
> 挂载前**必须解锁手机**，否则报 `DeviceLocked`

### 用法
```powershell
python boot_wda.py --check    # 看链路状态
python boot_wda.py            # 一键拉起 tunnel + WDA
python wda.py status          # WDA 状态
python wda.py shot out.png    # 截图
```

### 答题
```powershell
python exam_ios.py --dry      # 只判题不点（校准用）
python exam_ios.py            # 真答，末题自动交卷
python exam_ios.py --pace fast --no-submit
```

答案三层来源（`answer.py`）：
1. **本地题库** `bank/bank.json` —— 命中就不花钱、不联网
2. **外部 API** —— OpenAI 兼容，`config.json` 配 `provider: external`
3. **人工** —— `--collect` / `--apply` 两趟流程

### 从「查看详情」页灌题库
已交卷的试卷详情页能看到「正确答案」，可以批量抓：
```powershell
python harvest_answers.py --max 50
```

---

## 踩过的坑（全部已修，写在这里省得再踩）

### CDP / Edge
| 现象 | 原因 | 修法 |
|---|---|---|
| 每条 CDP 命令卡 90 秒 | Node 里 `send()` 的 `setTimeout` 没释放，进程退不出去 | 定时器加 `.unref()` |
| 窗口在后台时 CDP 全卡死 | Chromium 冻结了后台 renderer | `--disable-backgrounding-occluded-windows` + `--disable-features=CalculateNativeWinOcclusion` |
| 默认 profile 开不了调试端口 | Edge 136+ 的安全限制 | 必须给独立 `--user-data-dir` |
| `document.body.innerText` 卡死 | 超大 DOM 强制重排 | 用 `textContent` |

### WDA
| 现象 | 原因 | 修法 |
|---|---|---|
| `POST /session/{id}/wda/tap/0` 返回 404 `unknown command` | WDA 13.x 移除了这个端点 | 用 `POST /session/{id}/wda/tap` |
| `-ios predicate string` 定位报 `invalid argument` | 这个构建不支持 | 用 `xpath` 或 `accessibility id` |
| `invalid session id` 后脚本直接崩 | session 会被回收 | 捕获后重建 session 并重试 |
| 无障碍树坐标点不中 | 树里有离屏元素，坐标不可信 | 用 xpath 定位元素后 `element/{id}/click` |

### 考试页解析
不同页面的 DOM 结构完全不同，`cx.py` 里做了两套：

- **结构 A**（详情页/回顾）：`A. 选项内容` 在同一元素
- **结构 B**（正式答题页）：字母 `A` 和内容 `HVI` 是两个独立元素，靠 y 坐标配对

题干识别的坑：无障碍树里最大的文本块可能是**用户名**或**底部提示**，所以要限定 `150 <= y <= 700` 且排除「姓名(学号)」形态。

---

## 文件结构
```
answer.py            答案三层来源（题库/API/人工）
cx.py                学习通 iOS 考试页解析（真机校准）
exam.py              通用 WDA 无障碍树解析
exam_ios.py          手机答题主循环（抗打断）
wda.py               WDA 客户端
boot_wda.py          一键拉起 tunnel + WDA
harvest_answers.py   从详情页灌题库
stealth.py           拟人节奏 + 风控熔断
selftest.py          75 项无设备自检

cdp.mjs              CDP 客户端（targets/frames/eval/click/cookies/inject…）
drive.mjs            逐节播放驱动
watchdog.mjs         刷课守护
net.mjs              抓包
receiver.mjs         本地回传服务
run-js.mjs           在页面/iframe 里执行 JS 文件
js/auto.js           注入浏览器的自动播放器
js/scan.js           课程结构扫描
```

## 环境
- Windows 10/11
- Python 3.10+（用了 `X | None` 语法，需要 3.10 以上）
- Node 22+（依赖内置 `WebSocket` / `fetch`）
- go-ios 1.3.2
- pymobiledevice3（挂 DDI）

## 不包含
本仓库**只有代码**。以下都不在仓库里，需要自己准备：
- `config.json`（答案源配置，含 API key）
- `bank/bank.json`（题库）
- `cookies.json`（学习通登录态）
- `selfIdentity.plist`（设备配对私钥）
- `tools/`、`devimages/`、`wda/*.ipa`（二进制和镜像）

---

## 使用范围
仅限**自己有权访问的账号和课程**，以及自己抓包分析的学习环境。不要用于他人账号、代考、或任何违反学校规定的场景。
