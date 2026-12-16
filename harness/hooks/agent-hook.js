if (!process.env.WEBTERM_NOTIFY) process.exit(0);
const fs = require('fs'), http = require('http'), os = require('os');
const { execSync } = require('child_process');

let raw = ''; try { raw = fs.readFileSync(0, 'utf8'); } catch (e) {}
let d = {}; try { d = JSON.parse(raw); } catch (e) {}
const ev = d.hook_event_name || '';

const NEED_INPUT = new Set(['permission_prompt', 'idle_prompt', 'elicitation_dialog', 'elicitation_url_dialog',
                            'agent_needs_input', 'worker_permission_prompt']);
let state = '';
const ASKQ = new Set(['AskUserQuestion']);
if (ev === 'PreToolUse' || ev === 'UserPromptSubmit') state = (ev === 'PreToolUse' && ASKQ.has(String(d.tool_name || '')) && !d.agent_id) ? 'needs-input' : 'working';
else if (ev === 'PermissionRequest') state = 'needs-input';
else if (ev === 'Notification') {
  if (d.notification_type && !NEED_INPUT.has(String(d.notification_type))) process.exit(0);
  state = 'needs-input';
}
else if (ev === 'Stop' || ev === 'SessionStart' || ev === 'SubagentStop' || ev === 'StopFailure') state = 'idle';
else process.exit(0);                 // unknown event -> ignore
const err = (ev === 'StopFailure') ? (String(d.error || 'error').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40) || 'error') : '';
const sub = (d && typeof d.agent_id === 'string' && d.agent_id) ? 1 : 0;
let src = '';
if (ev === 'UserPromptSubmit') { const _p = String(d.prompt || ''); const _q = _p.replace(/<\/?pasted_content(?=[\s>])[^>]*>/g, '').trim(); src = (/<cross-session-message\b/.test(_q.slice(0, 400)) || /^\s*</.test(_q) || /^\s*\[[^\]\n]{1,60}→[^\]\n]{1,60}\]/.test(_q)) ? 'other' : 'owner'; }
const ss = (ev === 'SessionStart') ? String(d.source || '').slice(0, 16) : '';
// 「Prompt is too long」으로 끝난 턴 — error 는 invalid_request 라 문서대로 last_assistant_message(오류 글)로 가른다. 서버가 문턱 없이 압축 대상으로 본다.
const over = (ev === 'StopFailure' && /prompt is too long/i.test(String(d.last_assistant_message || ''))) ? 1 : 0;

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
// Which tmux window? Must resolve in the claude-web socket, else this isn't a webterm cell.
let winIdx = '', winName = '', panePid = '', paneFirst = true;
try {
  let tmux = '/opt/homebrew/bin/tmux'; try { if (!fs.existsSync(tmux)) tmux = 'tmux'; } catch (e) { tmux = 'tmux'; }
  // TMUX_PANE · TMUX 가 **둘 다** 없을 때만(백그라운드 호스트 실측 모양) — TMUX_PANE 만 지운 것은 일부러 창을 떼어 낸 것이다(시험 · 도구)
  const paneT = process.env.TMUX_PANE || (process.env.WEBTERM_NOTIFY && !process.env.TMUX ? paneFromAncestors(tmux) : '');
  if (paneT) {
    const out = execSync(tmux + " -L claude-web display-message -p -t '" + paneT + "' '#{window_index}:#{pane_pid}:#{pane_index}:#{pane-base-index}:#{window_name}'",
      { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim();   // display-message is sub-10ms healthy; 800ms caps a wedged/contended tmux server
    const f = out.split(':');
    if (f.length >= 5) { winIdx = f[0]; panePid = f[1]; paneFirst = !(/^[0-9]+$/.test(f[2]) && /^[0-9]+$/.test(f[3]) && f[2] !== f[3]); winName = f.slice(4).join(':'); }
  }
} catch (e) {}
if (!/^[0-9]+$/.test(winIdx)) process.exit(0);   // not a resolvable claude-web cell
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
if (nestedClaude()) process.exit(0);
function cellKey(mtag, name, idx) {
  const n = String(name || '').replace(/[^0-9A-Za-z가-힣._-]/g, '_').slice(0, 40);
  return mtag + '-' + (n || String(idx));
}
const _mtag = 'mini';   // 공개판: 이 맥 한 대
if (state === 'working') { try { fs.unlinkSync(os.tmpdir() + '/kkc-input-' + cellKey(_mtag, winName, winIdx) + '.ts'); } catch (e) {} }
const FRESH_F = os.tmpdir() + '/kkc-fresh-' + cellKey(_mtag, winName, winIdx) + '.ts';
if (ev === 'SessionStart' && String(d.source || '') !== 'compact') { try { fs.writeFileSync(FRESH_F, String(Date.now())); } catch (e) {} }
if (ev === 'UserPromptSubmit') { try { fs.unlinkSync(FRESH_F); } catch (e) {} }   // 응답 시작 → '입력 필요' 알림 마커 삭제(다음 질문은 새로 알림)

// tool / cmd for the working badge (cheap)
let tool = '', cmd = '';
if (state === 'working' && ev === 'PreToolUse') {
  tool = String(d.tool_name || '');
  const ti = d.tool_input || {};
  const desc = String(ti.description || '');
  let prog = '';
  for (const tk of String(ti.command || '').trim().split(/\s+/)) { if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(tk)) continue; prog = tk.replace(/^.*\//, ''); break; }
  if (!/^[A-Za-z0-9._+-]{1,40}$/.test(prog)) prog = '';
  cmd = (tool === 'Bash' ? (desc || prog)
                         : String(ti.file_path || ti.path || ti.pattern || ti.url || desc || '')).slice(0, 160);
}

let asks = null;
if (ev === 'PreToolUse' && state === 'needs-input' && !d.agent_id) try {
  const qs = (d.tool_input || {}).questions, q0 = Array.isArray(qs) ? qs[0] : null;
  if (q0 && Array.isArray(q0.options)) asks = { n: qs.length, m: q0.multiSelect ? 1 : 0, o: q0.options.slice(0, 9).map(function (o) { return String((o && o.label) || '').slice(0, 60); }) };
} catch (e) {}

const inn = (state === 'working' && ev === 'PreToolUse' && /^(repl_|toolu_cc_)/.test(String(d.tool_use_id || ''))) ? 1 : 0;

// needs-input: pull last assistant text from the transcript (rare event -> ok to read) for the choice card
let text = '';
// 질문 도구·권한 요청은 훅 입력에 묻는 글이 있다 — 카드에 그걸 쓴다(명령 본문은 안 보낸다 · D9)
let askText = '';
function qText(qs) { try { return (qs || []).map(q => String((q && q.question) || '') + (Array.isArray(q && q.options) ? '\n' + q.options.map((o, i) => (i + 1) + '. ' + String((o && o.label) || '')).join('\n') : '')).join('\n\n').slice(0, 1500); } catch (e) { return ''; } }
if (state === 'needs-input' && (ev === 'PreToolUse' || (ev === 'PermissionRequest' && ASKQ.has(String(d.tool_name || ''))))) askText = qText((d.tool_input || {}).questions);
if (ev === 'PermissionRequest' && !askText) { const _ti = d.tool_input || {}; askText = '🔐 권한 요청: ' + String(d.tool_name || '') + (_ti.description ? ' — ' + String(_ti.description).slice(0, 160) : ''); }
if (state === 'needs-input' || ev === 'Stop') {   // Stop도 마지막 메시지 읽어 질문이면 needs-input 승격(60s Notification 안 기다림)
  text = String(d.message || '');
  const _last = (ev === 'Stop' && typeof d.last_assistant_message === 'string') ? d.last_assistant_message.trim() : '';
  if (askText) text = askText;
  else if (_last) text = _last;
  else try {
    const tp = d.transcript_path;
    if (tp && fs.existsSync(tp)) {
      // read only the TAIL (~256KB) so a 70MB+ transcript doesn't cost 380MB RSS / 160ms on the 24/7 mini.
      const fd = fs.openSync(tp, 'r'); const sz = fs.fstatSync(fd).size; const n = Math.min(sz, 262144);
      const buf = Buffer.alloc(n); fs.readSync(fd, buf, 0, n, sz - n); fs.closeSync(fd);
      const lines = buf.toString('utf8').split('\n');   // first line may be partial -> JSON.parse fails -> skipped (we want the LAST assistant text)
      for (let i = lines.length - 1; i >= 0; i--) {
        let o; try { o = JSON.parse(lines[i]); } catch (e) { continue; }
        const m = o.message || {};
        if ((o.type === 'assistant' || m.role === 'assistant') && Array.isArray(m.content)) {
          const _aq = m.content.filter(x => x && x.type === 'tool_use' && ASKQ.has(String(x.name || '')))[0];
          if (_aq) { const _qt = qText((_aq.input || {}).questions); if (_qt) { text = _qt; break; } }
          const t = m.content.filter(x => x && x.type === 'text' && x.text).map(x => x.text).join('\n').trim();
          if (t) { text = t; break; }
        }
      }
    }
  } catch (e) {}
}

var _QJ = null; try { _QJ = require('./question-judge.js'); } catch (e) {}
function looksLikeQuestion(t) {
  if (_QJ) return _QJ.looksLikeQuestion(t);
  var _t = t || '';
  return /[?？]\s*$/.test(_t.trim()) || /(할까요|하시겠|드릴까요|진행할까요|계속할까요|선택|골라|어느 것|어떤 걸|입력해|기다)/.test(_t.slice(-220));
}

if (ev === 'Stop') {   // 질문/선택지로 끝난 Stop → needs-input(즉시 빨강), 아니면 완료 → idle(본문 비움)
  if (looksLikeQuestion(text)) state = 'needs-input'; else text = '';
}

if (ev === 'Notification' && state === 'needs-input') {
  var _fresh = false; try { _fresh = fs.existsSync(FRESH_F); } catch (e) {}
  if (_fresh && !looksLikeQuestion(text)) { state = 'idle'; text = ''; }
}

let bg = null;
if (ev === 'Stop' && !sub && Array.isArray(d.background_tasks)) {
  bg = d.background_tasks.filter(function (x) { return x && x.id && String(x.type || '') !== 'monitor' && !/^(completed|failed|killed|stopped|done|error|cancel)/i.test(String(x.status || '')); })
    .slice(0, 8).map(function (x) { return { id: String(x.id).slice(0, 40), k: String(x.type || '').slice(0, 16), d: String(x.description || '').replace(/\s+/g, ' ').trim().slice(0, 120) }; });
  if (bg.length) try {
    const tp = d.transcript_path;
    if (tp && fs.existsSync(tp)) {
      const fd = fs.openSync(tp, 'r'); const sz = fs.fstatSync(fd).size; const n = Math.min(sz, 1048576);
      const buf = Buffer.alloc(n); fs.readSync(fd, buf, 0, n, sz - n); fs.closeSync(fd);
      const lines = buf.toString('utf8').split('\n');
      bg.forEach(function (b) {
        for (let i = 0; i < lines.length; i++) {
          if (lines[i].indexOf(b.id) < 0) continue;
          const m = lines[i].match(/"timestamp":"([^"]+)"/), t = m ? Date.parse(m[1]) : NaN;
          if (!isNaN(t)) { b.t0 = Math.floor(t / 1000); break; }
        }
      });
    }
  } catch (e) {}
}

// 시험용: 실제 파일을 그대로 돌리되 POST 대신 판정만 찍는다(사본을 시험하면 아무것도 보증하지 않는다).
if (process.env.KKC_AGENT_HOOK_DRYRUN) {
  try { process.stdout.write(JSON.stringify({ ev: ev, state: state, text: String(text || '').slice(0, 80), err: err, cmd: cmd, inn: inn, asks: asks, sub: sub, over: over, src: src, ss: ss, bg: bg }) + '\n'); } catch (e) {}
  process.exit(0);
}

let tok = ''; try { tok = fs.readFileSync(process.env.HOME + '/.kkc-code/webterm-push-token.txt', 'utf8').trim(); } catch (e) {}
if (!tok) process.exit(0);
let port = parseInt(process.env.WT_PORT || '', 10) || 9090;   // 공개판: 이 맥의 허브 포트

// session_id + cwd: lets keysend bake a per-window session id into the saved layout so a post-reboot
// restore can `claude --resume <id>` THAT window's conversation (not just --continue the latest in the cwd).
let sid = ''; try { sid = String(d.session_id || ''); if (!/^[A-Za-z0-9._-]{1,64}$/.test(sid)) sid = ''; } catch (e) {}
let cwd = ''; try { cwd = String(d.cwd || '').slice(0, 300); } catch (e) {}
const body = JSON.stringify({ token: tok, wi: winIdx, wn: winName, ev: ev, state: state, tool: tool, cmd: cmd, inn: inn, asks: asks, text: text.slice(0, 1200), sid: sid, cwd: cwd, err: err, sub: sub, over: over, src: src, ss: ss, bg: bg });
try {
  const req = http.request({ host: '127.0.0.1', port: port, path: '/agent-event', method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) }, timeout: 1500 },
    res => { res.on('data', () => {}); res.on('end', () => process.exit(0)); });
  req.on('error', () => process.exit(0));
  req.on('timeout', () => { try { req.destroy(); } catch (e) {} process.exit(0); });
  req.write(body); req.end();
} catch (e) { process.exit(0); }
setTimeout(() => process.exit(0), 1800);   // hard safety: never hang a tool call
