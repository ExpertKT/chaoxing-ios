// 本地回传服务：页面里的注入脚本把结果 POST 过来，直接落盘。
//   node receiver.mjs
// https 页面请求 http://127.0.0.1 属 potentially-trustworthy，不会被 mixed-content 拦。
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';

const OUT = 'D:/111111111111111/chaoxing-ios/scratch';
const PORT = Number(process.env.CX_PORT || 8899);
fs.mkdirSync(OUT, { recursive: true });

http.createServer((req, res) => {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Headers', '*');
  res.setHeader('Access-Control-Allow-Methods', 'POST,OPTIONS,GET');
  if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }

  const name = (req.url || '/').split('?')[0].replace(/^\//, '').replace(/[^\w.-]/g, '') || 'report';
  let body = '';
  req.on('data', (c) => { body += c; });
  req.on('end', () => {
    const stamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 15);
    const file = path.join(OUT, `${name}-${stamp}.json`);
    fs.writeFileSync(file, body, 'utf8');
    console.log(`[${new Date().toLocaleTimeString()}] ${req.method} /${name}  ${body.length} bytes -> ${path.basename(file)}`);
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end('{"ok":true}');
  });
}).listen(PORT, '127.0.0.1', () => {
  console.log(`receiver listening on http://127.0.0.1:${PORT}  ->  ${OUT}`);
});