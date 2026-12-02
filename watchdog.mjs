// 刷课守护进程：盯着 drive.mjs，卡住或退出就按断点续跑重启。
//   node watchdog.mjs            前台跑（Ctrl+C 停）
//   node watchdog.mjs --once     只检查一次
import { spawn, execSync, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const LOG = path.join(ROOT, 'scratch', 'drive.log');
const WLOG = path.join(ROOT, 'scratch', 'watchdog.log');
const DONE = path.join(ROOT, 'scratch', 'done.json');

const CHECK_MS = 60_000;      // 每分钟看一次
const STALL_LIMIT = 3;        // 连续 3 次采样都是"无有效时长"就判定卡死
const once = process.argv.includes('--once');

let drive = null;
let stallCount = 0;
let lastSize = -1;
let restarts = [];

function wlog(msg) {
  const line = `[${new Date().toLocaleString('zh-CN')}] ${msg}`;
  console.log(line);
  try { fs.appendFileSync(WLOG, line + '\n', 'utf8'); } catch {}
}

function doneCount() {
  try { return JSON.parse(fs.readFileSync(DONE, 'utf8')).length; } catch { return 0; }
}

function logTail(n = 6) {
  // 读最新的 drive*.log（重启会换新文件）
  try {
    const dir = path.join(ROOT, 'scratch');
    const files = fs.readdirSync(dir)
      .filter((f) => /^drive.*\.log$/.test(f))
      .map((f) => {
        const p = path.join(dir, f);
        return { p, m: fs.statSync(p).mtimeMs };
      })
      .sort((a, b) => b.m - a.m);
    if (!files.length) return [];
    const txt = fs.readFileSync(files[0].p, 'utf8');
    return txt.split('\n').filter(Boolean).slice(-n);
  } catch {
    return [];
  }
}

function startDrive() {
  // 用 cmd 的 >> 重定向，避免 Node 独占日志句柄（drive.mjs 可能已在写 drive.log）
  const tag = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14);
  const cmd = `node drive.mjs 1>> scratch\\drive-${tag}.log 2>&1`;
  drive = spawn('cmd', ['/c', cmd], { cwd: ROOT, stdio: 'ignore', windowsHide: true });
  wlog(`启动 drive.mjs（shell pid=${drive.pid}，日志 drive-${tag}.log，已完成 ${doneCount()}/57）`);
  drive.on('exit', (code) => {
    wlog(`drive.mjs 退出 code=${code}`);
    drive = null;
  });
}

// spawn 的是 cmd 外壳；只 kill 外壳会让 node drive.mjs 变孤儿并继续抢同一个页面，
// 多轮重启后多个 drive 互相打断 → 全部报"无有效时长"。这里按进程树杀干净。
function killDriveTree() {
  if (!drive) return;
  try { execSync(`taskkill /PID ${drive.pid} /T /F`, { stdio: 'ignore' }); } catch {}
  drive = null;
}

function driveAlive() {
  // 只数 node.exe 总数是不行的：watchdog 自己就是 node，永远 >0，
  // 于是 drive 挂了也判成"活着"、不会重启。这里按命令行精确数 drive.mjs。
  try {
    const out = execFileSync('powershell.exe', [
      '-NoProfile',
      '-Command',
      "(Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | Where-Object { $_.CommandLine -like '*drive.mjs*' } | Measure-Object).Count",
    ], { encoding: 'utf8', windowsHide: true });
    return parseInt(out.trim(), 10) > 0;
  } catch {
    return false;
  }
}

// 进程活着不等于主循环活着：异常被吞掉时进程会变僵尸，driveAlive() 照样判真。
// 日志 3 分钟没更新就认定僵尸（正常播放每 20 秒会写一行采样）。
function logStale(sec = 180) {
  try {
    const dir = path.join(ROOT, 'scratch');
    const files = fs.readdirSync(dir)
      .filter((f) => /^drive.*\.log$/.test(f))
      .map((f) => fs.statSync(path.join(dir, f)).mtimeMs)
      .sort((a, b) => b - a);
    if (!files.length) return true;
    return (Date.now() - files[0]) > sec * 1000;
  } catch {
    return true;
  }
}

function isRunning() {
  return drive !== null && drive.exitCode === null;
}

function check() {
  const tail = logTail(8);
  const joined = tail.join('\n');

  // 1) 进程死了（用 tasklist 兜底，防止 spawn 的 shell 已退出但子进程还在）
  if (!isRunning() && !driveAlive()) {
    wlog('没检测到 node 进程，重启');
    startDrive();
    stallCount = 0;
    restarts.push(Date.now());
    return;
  }

  // 2) 到顶了
  const d = doneCount();
  if (d >= 57 || joined.includes('完成 5') || joined.includes('完成 6')) {
    wlog(`看起来跑完了（done=${d}），停止守护`);
    killDriveTree();
    process.exit(0);
  }

  // 3) 僵尸：进程在但日志长时间不动
  if (logStale(180)) {
    wlog('日志超过 3 分钟未更新（疑似僵尸进程），杀掉按断点重启');
    killDriveTree();
    setTimeout(() => { startDrive(); stallCount = 0; restarts.push(Date.now()); }, 3000);
    return;
  }

  // 3) 卡在"无有效时长"
  if (joined.includes('无有效时长')) {
    stallCount++;
    wlog(`检测到卡死迹象 ${stallCount}/${STALL_LIMIT}`);
    if (stallCount >= STALL_LIMIT) {
      wlog('判定卡死，重启 drive.mjs（断点续跑）');
      killDriveTree();
      setTimeout(() => { startDrive(); stallCount = 0; restarts.push(Date.now()); }, 3000);
    }
  } else {
    stallCount = 0;
    const last = tail.slice(-1)[0] || '';
    if (last) wlog(`健康：${last.trim().slice(0, 70)}  done=${d}/57`);
  }
}

wlog('watchdog 启动');
check();
if (!once) {
  setInterval(check, CHECK_MS);
  process.on('SIGINT', () => {
    wlog('收到 SIGINT，守护退出（drive.mjs 保持运行）');
    process.exit(0);
  });
} else {
  process.exit(0);
}