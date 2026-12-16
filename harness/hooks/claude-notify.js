if (!process.env.WEBTERM_NOTIFY) process.exit(0);
const fs = require('fs'), https = require('https'), http = require('http'), os = require('os');
const { execSync, spawn } = require('child_process');
const T0 = Date.now();
const SETTLE = (process.env.KKC_NOTIFY_SETTLE_MS != null && process.env.KKC_NOTIFY_SETTLE_MS !== '') ? (parseInt(process.env.KKC_NOTIFY_SETTLE_MS, 10) || 0) : 20000;
// ⏱ 분리 실행된 완료 확인기 — 훅 본체가 띄우고 곧바로 끝난다(Stop 이 20초 기다리지 않게). 아래 confirmJob() 을 부른다.
//   (CommonJS 모듈은 맨 위 return 이 된다 — 확인기에서는 훅 본체를 아예 돌지 않는다.)
if (process.argv[2] === '--confirm') {
  let job = null; try { job = JSON.parse(fs.readFileSync(process.argv[3], 'utf8')); } catch (e) {}
  try { fs.unlinkSync(process.argv[3]); } catch (e) {}
  if (!job) process.exit(0);
  setTimeout(function () { confirmJob(job, function () { process.exit(0); }); }, Math.max(0, job.delay | 0));
  setTimeout(function () { process.exit(0); }, Math.max(0, job.delay | 0) + 25000);   // 무슨 일이 있어도 끝난다
  return;
}
let raw = ''; try { raw = fs.readFileSync(0, 'utf8'); } catch (e) {}
let d = {}; try { d = JSON.parse(raw); } catch (e) {}
const ev = d.hook_event_name || '';
const NEED_INPUT = new Set(['permission_prompt', 'idle_prompt', 'elicitation_dialog', 'elicitation_url_dialog',
                            'agent_needs_input', 'worker_permission_prompt']);
if (ev === 'Notification' && d.notification_type && !NEED_INPUT.has(String(d.notification_type))) process.exit(0);
if (ev === 'Notification' && String(d.notification_type || '') === 'idle_prompt') { nlog({ ev: 'Notification', d: 'skip-idle' }); process.exit(0); }
const evNotif = (ev === 'Notification');   // urgent(입력 필요) 판정은 text/choices 계산 후로 미룸(Stop이 질문으로 끝나면 60s Notification 안 기다리고 즉시 발송)

function paneFromAncestors(tmux) {
  try {
    const lp = execSync(tmux + " -L claude-web list-panes -a -F '#{pane_pid} #{pane_id}'", { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
    const M = {};
    for (const l of lp.split('\n')) { const m = l.match(/^(\d+) (%\d+)$/); if (m) M[m[1]] = m[2]; }
    if (!Object.keys(M).length) return '';
    const out = execSync('ps -axo pid=,ppid=', { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
    const P = {};
    for (const l of out.split('\n')) { const m = l.match(/^\s*(\d+)\s+(\d+)/); if (m) P[m[1]] = m[2]; }
    let pid = String(process.ppid);
    for (let k = 0; k < 64 && pid && pid !== '0' && pid !== '1'; k++) { if (M[pid]) return M[pid]; pid = P[pid]; }
  } catch (e) {}
  return '';
}
// --- which machine + which cell (tmux window) ---
let machine = '이 맥';   // 공개판: 한 대
let winName = '', winIdx = '0', winId = '', panePid = '', paneFirst = true;
try {
  let tmux = '/opt/homebrew/bin/tmux'; try { if (!fs.existsSync(tmux)) tmux = 'tmux'; } catch (e) { tmux = 'tmux'; }
  const paneT = process.env.TMUX_PANE || (process.env.WEBTERM_NOTIFY && !process.env.TMUX && !process.env.KKC_NOTIFY_CELL ? paneFromAncestors(tmux) : '');
  if (paneT && !process.env.TMUX_PANE) process.env.TMUX_PANE = paneT;
  if (paneT) {
    const out = execSync(tmux + " -L claude-web display-message -p -t '" + paneT + "' '#{window_index}:#{pane_pid}:#{pane_index}:#{pane-base-index}:#{window_id}:#{window_name}'", { timeout: 3000 }).toString().trim();
    const f = out.split(':');
    if (f.length >= 6) { winIdx = f[0]; panePid = f[1]; paneFirst = !(/^[0-9]+$/.test(f[2]) && /^[0-9]+$/.test(f[3]) && f[2] !== f[3]); winId = /^@[0-9]+$/.test(f[4]) ? f[4] : ''; winName = f.slice(5).join(':'); }
  }
} catch (e) {}
if (!winName && process.env.KKC_NOTIFY_CELL) winName = String(process.env.KKC_NOTIFY_CELL).slice(0, 40);   // 시험용: tmux 밖에서 셀 이름을 준다
function nestedClaude() {
  if (/^sdk-/.test(String(process.env.CLAUDE_CODE_ENTRYPOINT || ''))) return true;
  // ② 같은 창의 다른 팬(팀원 분할·split 으로 띄운 대화형 claude)은 셀이 아니다 — 셀은 창의 첫 팬이다(팬이 하나면 늘 첫 팬 · 못 읽으면 첫 팬으로 본다).
  if (!paneFirst) return true;
  try {
    const pp = /^[0-9]+$/.test(panePid) ? panePid : '';
    const CL = /(^|\/)claude$|\/claude\/versions\/[^\/]+$/;   // 서버(_prof_live_procs)와 같은 이름 규칙 — 버전 경로(CLAUDE_CODE_EXECPATH)로 뜬 것도 claude
    const sid = String((d && d.session_id) || '').replace(/[^A-Za-z0-9-]/g, '').slice(0, 64);
    const mf = sid ? os.tmpdir() + '/kkc-celljudge3-' + sid : '', tag = process.ppid + ':' + pp;
    if (mf) { try { const c = fs.readFileSync(mf, 'utf8').split(' '); if (c[0] === tag && (c[1] === '0' || c[1] === '1')) return c[1] === '1'; } catch (e) {} }
    const out = execSync('ps -axo pid=,ppid=,args=', { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
    const P = {};   // pid → [ppid, 실행 파일(첫 낱말), 인자 전체] — 인자는 메모리에서만 본다(찍지 않는다)
    for (const l of out.split('\n')) { const m = l.match(/^\s*(\d+)\s+(\d+)\s+(\S+)(.*?)\s*$/); if (m) P[m[1]] = [m[2], m[3], m[3] + m[4]]; }
    const BGH = /\s--bg-pty-host\s|\sdaemon run\b/;
    let pid = String(process.ppid), n = 0, r = null, prevCl = false, bgh = false, prevArgs = null;
    for (let k = 0; k < 64 && P[pid]; k++) {
      const isCl = CL.test(P[pid][1]);
      if (BGH.test(' ' + P[pid][2] + ' ')) bgh = true;
      const args = P[pid][2].slice(P[pid][1].length).trim();
      if (isCl && !(prevCl && (bgh || (prevArgs !== null && args === prevArgs)))) n++;
      prevCl = isCl; prevArgs = isCl ? args : null;
      if (pp && pid === pp) { r = (n >= 2); break; }  // 팬에 닿았다 — 둘 이상이면 셀 안에서 띄운 것
      if (!pp && n >= 2) { r = true; break; }
      pid = P[pid][0];
    }
    if (r === null) r = !!pp;                          // 팬을 보는데 거기 닿지 못했다 = 떼어 띄운 것·다른 tmux 서버
    if (mf) { try { fs.writeFileSync(mf, tag + ' ' + (r ? '1' : '0')); } catch (e) {} }
    return r;
  } catch (e) {}
  return false;
}
if (nestedClaude()) { nlog({ ev: ev, d: 'skip-nested', cell: winName }); process.exit(0); }
const cell = machine + (winName ? ' · ' + winName : '');
// 🔔 deep-link: tapping the push opens KKC CODE on the exact cell (device tab + tmux window)
const tabId = 'mini';   // 이 맥 한 대(허브 탭 · 딥링크)
if (!winId && /^@[0-9]+$/.test(String(process.env.KKC_NOTIFY_WID || ''))) winId = String(process.env.KKC_NOTIFY_WID);   // 시험용: tmux 밖에서 창 ID 를 준다
const deepUrl = '/?m=' + tabId + '&w=' + encodeURIComponent(winIdx) + (winId ? '&wid=' + encodeURIComponent(winId) : '') + (winName ? '&n=' + encodeURIComponent(winName) : '');

// --- last assistant text (the actual question / response) — tail-read so a 70MB+ transcript is cheap ---
let text = '', tail = [];
try {
  const tp = d.transcript_path;
  if (tp && fs.existsSync(tp)) {
    const fd = fs.openSync(tp, 'r'); const sz = fs.fstatSync(fd).size; const n = Math.min(sz, 1048576);   // 1MB — 이번 턴 흐름(뒤에서 띄운 작업)까지 보려고 256KB 에서 늘림
    const buf = Buffer.alloc(n); fs.readSync(fd, buf, 0, n, sz - n); fs.closeSync(fd);
    tail = buf.toString('utf8').split('\n');
    for (let i = tail.length - 1; i >= 0; i--) {
      let o; try { o = JSON.parse(tail[i]); } catch (e) { continue; }
      const m = o.message || {};
      if ((o.type === 'assistant' || m.role === 'assistant') && Array.isArray(m.content)) {
        const t = m.content.filter(x => x && x.type === 'text' && x.text).map(x => x.text).join('\n').trim();
        if (t) { text = t; break; }
      }
    }
  }
} catch (e) {}
if (ev === 'Stop' && typeof d.last_assistant_message === 'string' && d.last_assistant_message.trim()) text = d.last_assistant_message.trim();
if (ev === 'Stop' && !d.stop_hook_active) {
  try {
    const why = require('./reply-image-check.js')(d);
    if (why) { try { fs.writeSync(2, why + '\n'); } catch (e) {} process.exit(2); }
  } catch (e) {}
}
let _QJ = null; try { _QJ = require('./question-judge.js'); } catch (e) {}
const choices = _QJ ? _QJ.parseChoices(text) : [];
// 입력 필요 판정: Notification(60s 지연) OR Stop인데 질문/선택지로 끝남(즉시 감지 → 늦은 알림 해소)
const looksQ = _QJ ? _QJ.looksLikeQuestion(text) : (/[?？]\s*$/.test((text||'').trim()) || /(할까요|하시겠|드릴까요|진행할까요|계속할까요|선택|골라|어느 것|어떤 걸|입력해|기다)/.test((text||'').slice(-220)));
const urgent = evNotif || (ev === 'Stop' && looksQ);
let title, body;
if (urgent) { title = '입력 필요 · ' + cell; body = text || d.message || 'Claude가 입력을 기다려요'; }
else { title = '완료 · ' + cell; body = text || '(응답 완료)'; }

function cellKey(mtag, name, idx) {
  const n = String(name || '').replace(/[^0-9A-Za-z가-힣._-]/g, '_').slice(0, 40);
  return mtag + '-' + (n || String(idx));
}
// --- 알림 디바운스/중복방지 ---
const _mtag = 'mini';   // agent-hook.js 의 _mtag 와 같아야 셀 표식(kkc-fresh · kkc-input)이 맞물린다
const _ck = cellKey(_mtag, winName, winIdx);
const inFile = os.tmpdir() + '/kkc-input-' + _ck + '.ts';      // ⚠️파일명은 agent-hook.js 와 짝 — 바꾸려면 양쪽 같이
const tsFile = os.tmpdir() + '/kkc-notify-' + _ck + '.ts';

const bgLive = (ev === 'Stop') ? liveBackground(d, tail) : [];
const strongQ = choices.length >= 2 || /[?？]\s*$/.test((text || '').trim());
const kind = urgent ? 'ask' : 'done';
let decision = urgent ? 'now' : (SETTLE > 0 ? 'settle' : 'check');
if (bgLive.length && !(urgent && strongQ)) decision = 'held-bg';

// push action buttons — Android Chrome shows max 2. Free-input→수락/Esc; 1~2지선다→번호 라벨; 3+→첫 선택지+"+N개 더"(앱 열어 전체 선택).
let acts;
if (!urgent) acts = [{ action: 'cont', title: '계속' }];
else if (choices.length >= 3) acts = [{ action: 'k:' + choices[0].n, title: ('1. ' + choices[0].label).slice(0, 24) }, { action: 'open', title: (choices.length - 1) + '개 더 보기' }];
else if (choices.length >= 1) { acts = choices.map(function (c) { return { action: 'k:' + c.n, title: (c.n + '. ' + c.label).slice(0, 24) }; }); if (choices.length === 1) acts.push({ action: 'k:esc', title: 'Esc' }); }
else acts = [{ action: 'reply', type: 'text', title: '답장', placeholder: '답장 입력…' }, { action: 'acc', title: '수락' }];   // 자유입력=잠금화면서 인라인 텍스트 답장(Android) + 제안 수락
const pushObj = { title: title, body: (body.length > 300 ? body.slice(0, 300) + '…' : body),
  url: deepUrl, tag: 'kkc-' + machine + '-' + (winName || winIdx), requireInteraction: urgent, renotify: urgent,   // 태그=창이름 키: 창 재번호(renumber-windows on)에도 뮤트·중복방지가 셀을 따라감(index 키는 다른 셀에 오상속)
  actions: acts, kind: kind };   // kind: 발송기(push-send.mjs)가 done·ask 만 폰으로 보낸다
const tgText = title + '\n\n' + (body.length > 3500 ? body.slice(0, 3500) + '\n…(생략)' : body);

// 시험용: 보내지 않고 제목·본문·판정만 찍는다(tests/notify-body.test.py · notify-settle.test.py).
if (process.env.KKC_NOTIFY_DRYRUN) {
  process.stdout.write(JSON.stringify({ title: title, body: body, urgent: urgent, kind: kind, decision: decision, bg: bgLive.map(function (x) { return String(x.id); }) }) + '\n');
  process.exit(0);
}
if (decision === 'held-bg') {
  nlog({ ev: ev, cell: cell, d: 'held-bg', kind: kind, bg: bgLive.map(function (x) { return String(x.id) + ':' + String(x.type || '?'); }).slice(0, 8) });
  process.exit(0);
}

if (urgent) {
  if (evNotif) {
    try { if (fs.existsSync(os.tmpdir() + '/kkc-fresh-' + _ck + '.ts') && !looksQ) process.exit(0); } catch (e) {}
    try { const dlast = parseInt(fs.readFileSync(tsFile, 'utf8'), 10) || 0; if (Date.now() - dlast < 90000) process.exit(0); } catch (e) {}
  }
  try { const last = parseInt(fs.readFileSync(inFile, 'utf8'), 10) || 0; if (Date.now() - last < 300000) process.exit(0); } catch (e) {}
  viewedAt(winName, function (at) {
    if (at && Date.now() - at * 1000 < 12000) { nlog({ ev: ev, cell: cell, d: 'held-viewed', ago: Math.round(Date.now() / 1000 - at) }); return process.exit(0); }
    try { fs.writeFileSync(inFile, String(Date.now())); } catch (e) {}
    sendAll(pushObj, tgText, function () { nlog({ ev: ev, cell: cell, d: 'sent-ask' }); process.exit(0); });
  });
  setTimeout(() => process.exit(0), 16000);
} else {
  // ✅ 완료: 바로 보내지 않는다 — SETTLE(20초) 뒤 분리 실행 확인기가 「그 사이 셀이 조용했나」를 보고 보낸다(45초 합치기도 그때).
  //   확인기는 새 세션(setsid)으로 떠서 훅이 끝나도 산다 · 입출력을 물려받지 않아 Claude Code 가 훅 끝을 기다리지 않는다.
  const job = { tp: String(d.transcript_path || ''), t0: T0, delay: SETTLE, tsFile: tsFile, cell: cell, name: winName, push: pushObj, tg: tgText };
  if (SETTLE <= 0) {   // 시험용(KKC_NOTIFY_SETTLE_MS=0): 같은 판정을 그 자리에서
    confirmJob(job, function () { process.exit(0); });
    setTimeout(() => process.exit(0), 16000);
  } else {
    const jp = os.tmpdir() + '/kkc-notify-job-' + _ck + '-' + process.pid + '.json';
    try {
      fs.writeFileSync(jp, JSON.stringify(job), { mode: 0o600 });
      const ch = spawn(process.execPath, [__filename, '--confirm', jp], { detached: true, stdio: 'ignore' });
      ch.unref();
      nlog({ ev: ev, cell: cell, d: 'settle', ms: SETTLE, pid: ch.pid });
      process.exit(0);
    } catch (e) {   // 띄우지 못하면 예전처럼 곧바로 보낸다 — 알림이 통째로 사라지는 것보다 낫다
      try { fs.unlinkSync(jp); } catch (e2) {}
      nlog({ ev: ev, cell: cell, d: 'settle-spawn-failed' });
      confirmJob(Object.assign(job, { tp: '' }), function () { process.exit(0); });
      setTimeout(() => process.exit(0), 16000);
    }
  }
}

// ── 아래는 함수들(끌어올려져 위에서 쓴다) ────────────────────────────────
// 확인기 본체 — 그 Stop 뒤로 셀이 조용했으면 45초 합치기를 보고 ✅ 를 보낸다.
function confirmJob(job, cb) {
  const why = settleWhy(job.tp, job.t0);
  if (why) { nlog({ ev: 'Stop', cell: job.cell, d: 'held-' + why }); return cb(); }
  try {
    const last = parseInt(fs.readFileSync(job.tsFile, 'utf8'), 10) || 0;
    if (Date.now() - last < 45000) { nlog({ ev: 'Stop', cell: job.cell, d: 'coalesced' }); return cb(); }   // recent completion from this cell -> skip (coalesce)
  } catch (e) {}
  viewedAt(job.name, function (at) {
    if (at && at * 1000 >= job.t0 - 1000) { nlog({ ev: 'Stop', cell: job.cell, d: 'held-viewed', ago: Math.round(Date.now() / 1000 - at) }); return cb(); }
    try { fs.writeFileSync(job.tsFile, String(Date.now())); } catch (e) {}
    sendAll(job.push, job.tg, function () { nlog({ ev: 'Stop', cell: job.cell, d: 'sent-done' }); cb(); });
  });
}
function viewedAt(name, cb) {
  let fin = false; const done = function (v) { if (!fin) { fin = true; cb(v); } };
  const tok = readTok('webterm-push-token.txt'); if (!tok || !name) return done(0);
const port = parseInt(process.env.KKC_VIEW_PORT || process.env.WT_PORT || '', 10) || 9090;   // 공개판: 이 맥의 허브
  try {
    const b = JSON.stringify({ token: tok, name: String(name).slice(0, 40) });
    const req = http.request({ host: '127.0.0.1', port: port, path: '/cell-viewed', method: 'POST', timeout: 1500,
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(b) } }, function (res) {
      let s = ''; res.on('data', function (c) { s += c; });
      res.on('end', function () { let at = 0; try { at = +JSON.parse(s).at || 0; } catch (e) {} done(at); });
    });
    req.on('error', function () { done(0); }); req.on('timeout', function () { req.destroy(); done(0); });
    req.write(b); req.end();
  } catch (e) { done(0); }
}
// 그 Stop(t0) 뒤로 대화기록에 무엇이 쌓였나 — '' 면 조용함.
//   blocked = 그 Stop 을 다른 훅이 되돌렸다(stop_hook_summary.hookErrors · 예: 컨텍스트 경고가 「멈추기 전에 정리」로 되돌림)
//   resumed = 그 뒤 모델이 다시 말했거나 사람·백그라운드 알림이 새 턴을 열었다(사람이 이미 화면 앞에 있으면 폰을 울릴 이유도 없다)
//   ★못 읽으면 '' — 예전처럼 보낸다(확인이 알림을 삼키면 안 된다).
function settleWhy(tp, t0) {
  let lines = [];
  try {
    if (!tp) return '';
    const fd = fs.openSync(tp, 'r'); const sz = fs.fstatSync(fd).size; const n = Math.min(sz, 1048576);
    const b = Buffer.alloc(n); fs.readSync(fd, b, 0, n, sz - n); fs.closeSync(fd); lines = b.toString('utf8').split('\n');
  } catch (e) { return ''; }
  let ours = false;
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]; if (!l || l.indexOf('"timestamp"') < 0) continue;
    let o; try { o = JSON.parse(l); } catch (e) { continue; }
    if (o.isSidechain) continue;
    const t = Date.parse(o.timestamp || '') || 0;
    if (!t || t < t0 - 2000) continue;
    if (o.type === 'system' && o.subtype === 'stop_hook_summary') {
      if (!ours) { ours = true; if (Array.isArray(o.hookErrors) && o.hookErrors.length) return 'blocked'; continue; }
      return 'resumed';   // 그 뒤에 턴이 또 끝났다 — 그 Stop 의 확인기가 따로 본다
    }
    if (t <= t0) continue;
    if (o.type === 'assistant') return 'resumed';
    if (o.type === 'user' && !o.isMeta) return 'resumed';
    if (o.type === 'attachment' && o.attachment && o.attachment.type === 'queued_command') return 'resumed';
  }
  return '';
}
// 이번 턴 흐름에서 띄운, 아직 도는 백그라운드 작업(위 ⏸ 주석).
function liveBackground(inp, lines) {
  const all = Array.isArray(inp.background_tasks) ? inp.background_tasks : [];
  if (!all.length || !lines.length) return [];
  const seg = [];
  for (let i = lines.length - 1; i >= 0; i--) {
    const l = lines[i]; if (!l) continue;
    let o = null; try { o = JSON.parse(l); } catch (e) { continue; }
    if (humanTurn(o)) break;
    seg.push(l);
  }
  const s = seg.join('\n');
  return all.filter(function (x) {
    return x && x.id && String(x.type || '') !== 'monitor'
      && !/^(completed|failed|killed|stopped|done|error|cancel)/i.test(String(x.status || ''))
      && s.indexOf(String(x.id)) >= 0;
  });
}
// 사람이 연 턴인가 — 도구 결과·백그라운드 알림(<task-notification>)·압축 요약·기계 주입(isMeta)은 아니다.
function humanTurn(o) {
  if (!o || o.isMeta || o.isSidechain) return false;
  let s = '';
  if (o.type === 'user') {
    const c = (o.message || {}).content;
    if (typeof c === 'string') s = c;
    else if (Array.isArray(c)) {
      if (c.some(function (x) { return x && x.type === 'tool_result'; })) return false;
      s = c.filter(function (x) { return x && x.type === 'text'; }).map(function (x) { return x.text || ''; }).join('\n');
    }
  } else if (o.type === 'attachment' && o.attachment && o.attachment.type === 'queued_command') s = String(o.attachment.prompt || '');
  else return false;
  s = s.replace(/^\s+/, '');
  return !!s && s.indexOf('<task-notification>') !== 0 && s.indexOf('This session is being continued') !== 0;
}
function readTok(name) { try { return fs.readFileSync(process.env.HOME + '/.kkc-code/' + name, 'utf8').trim(); } catch (e) { return ''; } }
function postJSON(host, port, path, obj, cb) {
  const b = JSON.stringify(obj);
  const req = (host === '127.0.0.1' ? http : https).request({ hostname: host, port: port, path: path, method: 'POST',   // 이 맥의 허브(공개판)는 http
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(b) }, timeout: 15000 },
    res => { res.on('data', () => {}); res.on('end', cb); });
  req.on('error', cb); req.on('timeout', () => { req.destroy(); cb(); });
  req.write(b); req.end();
}
// --- Web Push (primary) + Telegram (optional fallback; delete telegram-token.txt to disable) ---
function sendAll(push, tg, cb) {
  if (process.env.KKC_NOTIFY_NOSEND) return cb();   // 시험용: 판정·기록까지 다 하고 밖으로만 안 보낸다
  let pending = 0, fin = false;
  const one = function () { if (--pending <= 0 && !fin) { fin = true; cb(); } };
  const pushTok = readTok('webterm-push-token.txt');
if (pushTok && push) { pending++; postJSON('127.0.0.1', parseInt(process.env.WT_PORT || '', 10) || 9090, '/push-send', Object.assign({ token: pushTok }, push), one); }   // 공개판: 이 맥의 허브가 보낸다
  const tgTok = readTok('telegram-token.txt');
  if (pending === 0) { fin = true; cb(); }
}
// 무엇을 보냈고 무엇을 왜 참았나 — ~/.kkc-code/kkc-notify.log(256KB 넘으면 뒤 절반만 · 본문은 안 적는다)
function nlog(o) {
  try {
    const f = (process.env.HOME || os.homedir()) + '/.kkc-code/kkc-notify.log';
    try { if (fs.statSync(f).size > 262144) { const s = fs.readFileSync(f, 'utf8'); const c = s.indexOf('\n', s.length >> 1); fs.writeFileSync(f, c >= 0 ? s.slice(c + 1) : ''); } } catch (e) {}
    fs.appendFileSync(f, JSON.stringify(Object.assign({ t: new Date().toISOString() }, o)) + '\n');
  } catch (e) {}
}
