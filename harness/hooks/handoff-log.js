#!/usr/bin/env node
'use strict';
const fs = require('fs'), os = require('os'), { execFileSync, spawn } = require('child_process');
if (!process.env.WEBTERM_NOTIFY) process.exit(0);
const CL = /(^|\/)claude$|\/claude\/versions\/[^/]+$/;   // cell-addr · agent-hook 과 같은 이름 규칙
if (process.argv[2] === '--child') { try { child(process.env.KKC_HANDOFF_JOB || ''); } catch (e) {} process.exit(0); }
let raw = ''; try { raw = fs.readFileSync(0, 'utf8'); } catch (e) {}
let d = {}; try { d = JSON.parse(raw); } catch (e) { process.exit(0); }
if (String(d.hook_event_name || '') !== 'PostToolUse' || String(d.tool_name || '') !== 'SendMessage') process.exit(0);
const ti = d.tool_input || {};
const full = String(ti.message || ti.content || '');
const job = JSON.stringify({ to: String(ti.to || ''), msg: full.slice(0, 4000), need: needOf(full), tf: (full.match(/#T[0-9]{4}-[0-9]+/) || [''])[0],
  pane: process.env.TMUX_PANE || '', bare: !process.env.TMUX_PANE && !process.env.TMUX ? 1 : 0, pp: process.ppid,
  sub: d.agent_id ? 1 : 0, t: Math.round(Date.now()) / 1000 });
if (process.env.KKC_HANDOFF_SYNC) { try { child(job); } catch (e) {} process.exit(0); }
try { spawn(process.execPath, [__filename, '--child'], { detached: true, stdio: 'ignore', env: Object.assign({}, process.env, { KKC_HANDOFF_JOB: job }) }).unref(); } catch (e) {}
process.exit(0);

function sh(cmd, args) { return execFileSync(cmd, args, { timeout: 1500, stdio: ['ignore', 'pipe', 'ignore'] }).toString(); }
// 마지막 표지로 · 「답 필요 여부: 없음」 · 「여부」만(틀 글) → 0 · 「여부: 있음」 → 1 · 서버 _handoff_note 와 같은 규칙
function needOf(msg) {
  const marks = [...String(msg).matchAll(/답\s*(?:이\s*)?필요(\s*여부)?\s*[:：]?\s*(없|X|x|아님|불필요|안\s*함|하지\s*않|치\s*않|있음|O|o)?/g)];
  const lm = marks[marks.length - 1];
  return lm && (lm[2] ? /^(있음|O|o)$/.test(lm[2]) : !lm[1]) ? 1 : 0;
}
function psTab() {
  const tab = {};
  sh('/bin/ps', ['-axo', 'pid=,ppid=,comm=']).split('\n').forEach(l => { const f = l.trim().match(/^([0-9]+)\s+([0-9]+)\s+(.*)$/); if (f) tab[f[1]] = { pp: f[2], comm: f[3] }; });
  return tab;
}
function child(jobS) {
  const j = JSON.parse(jobS), to0 = String(j.to || ''), msg = String(j.msg || '');
  if (!to0 || !msg.trim()) return;
  const T = process.env.KKC_HANDOFF_TMUX || (fs.existsSync('/opt/homebrew/bin/tmux') ? '/opt/homebrew/bin/tmux' : 'tmux');
  const SESS = process.env.KKC_HANDOFF_SESSION || 'claude', SOCKN = process.env.KKC_HANDOFF_SOCK || 'claude-web';
  const ws = sh(T, ['-L', SOCKN, 'display-message', '-p', '#{start_time}']).trim();
  // 관리 세션의 팬들: pid → {창 id, 창 이름, 첫 팬인가}
  const panes = sh(T, ['-L', SOCKN, 'list-panes', '-s', '-t', SESS, '-F', '#{pane_pid}\t#{window_id}\t#{pane_index}\t#{window_name}'])
    .split('\n').map(l => l.split('\t')).filter(a => a.length >= 4 && /^[0-9]+$/.test(a[0]));
  const minIdx = {}; panes.forEach(a => { const k = a[1], v = +a[2]; if (!(k in minIdx) || v < minIdx[k]) minIdx[k] = v; });
  const byPid = {}; panes.forEach(a => { byPid[a[0]] = { wid: a[1], first: +a[2] === minIdx[a[1]], name: a.slice(3).join('\t') }; });
  let from = '', fw = '', tab = null;
  if (j.pane) { const o = sh(T, ['-L', SOCKN, 'display-message', '-p', '-t', j.pane, '#{session_name}\t#{window_id}\t#{window_name}']).trim().split('\t');
    if (o[0] === SESS && o.length >= 3) { fw = o[1]; from = o.slice(2).join('\t'); } }
  else if (j.bare && j.pp) {   // 백그라운드 호스트 셀(TMUX_PANE · TMUX 둘 다 없음 · cell-pane-env 와 같은 조건) — 훅을 띄운 claude 부터 조상을 따라 관리 세션 팬에 닿으면 그 창
    tab = psTab(); let p = String(j.pp);
    for (let i = 0; i < 64 && p && p !== '0' && p !== '1'; i++) { const hit = byPid[p]; if (hit) { if (hit.first) { fw = hit.wid; from = hit.name; } break; } p = (tab[p] || {}).pp; }
  }
  if (!from) return;                                     // 관리 세션 밖(시험 claude · 맨 셸)이 보낸 것은 셀 사이 넘김이 아니다
  let to = '', tw = '', via = 'addr';
  const um = to0.match(/^uds:(\/.*\/([0-9]+)\.sock)$/);
  if (um) {
    const pid = um[2];
    if (!tab) tab = psTab();
    if (tab[pid] && CL.test(tab[pid].comm) && fs.existsSync(um[1])) {
      let p = pid;
      for (let i = 0; i < 16 && p && p !== '0' && p !== '1'; i++) { const hit = byPid[p]; if (hit) { if (hit.first) { to = hit.name; tw = hit.wid; } break; } p = (tab[p] || {}).pp; }
    }
  } else {
    const ids = new Set(Object.values(byPid).filter(x => x.name === to0).map(x => x.wid));
    if (ids.size !== 1) return;                          // 이름이 창 하나에 맞지 않으면(하위 에이전트 이름 · 같은 이름 창 둘) 적지 않는다
    to = to0; tw = [...ids][0];
  }
  const hm = msg.match(/^\s*\[([^\]\n→]*?)\s*(?:→|->)\s*([^\]\n]+)\]\s*/);   // → 와 -> 둘 다
  if (!to) { if (!um || !hm) return; to = Array.from(hm[2].trim()).slice(0, 40).join(''); via = 'head'; }
  if (tw && fw ? tw === fw : to === from) return;
  const body = hm ? msg.slice(hm[0].length) : msg;
  const first = (body.split('\n').find(l => l.trim()) || '').trim();
  const need = j.need === 0 || j.need === 1 ? j.need : needOf(msg);   // 부모가 원문 전체로 정한 값(옛 일감이면 여기서)
  const tf = typeof j.tf === 'string' ? j.tf : (msg.match(/#T[0-9]{4}-[0-9]+/) || [''])[0];
const m = 'mini';   // 공개판: 이 맥 한 대
  const rec = { t: j.t || Math.round(Date.now()) / 1000, from: Array.from(from).slice(0, 40).join(''), fw, to, tw, ws, head: Array.from(first).slice(0, 80).join(''),
    need, tf, m, via, sub: j.sub ? 1 : 0 };
  const dir = os.homedir() + '/.claude/tf/all', f = dir + '/msgs.jsonl';
  fs.mkdirSync(dir, { recursive: true });
  try {
    if (fs.statSync(f).size > (2 << 20)) fs.renameSync(f, dir + '/msgs-' + Date.now() + '-' + process.pid + '.jsonl');
  } catch (e) {}
  try { for (const n of fs.readdirSync(dir)) if (/^msgs-[0-9]+-[0-9]+\.jsonl$/.test(n) && Date.now() - fs.statSync(dir + '/' + n).mtimeMs > 7 * 86400e3) fs.unlinkSync(dir + '/' + n); } catch (e) {}
  let pre = '';
  try { const fd = fs.openSync(f, 'r'), st = fs.fstatSync(fd); if (st.size > 0) { const b = Buffer.alloc(1); fs.readSync(fd, b, 0, 1, st.size - 1); if (b[0] !== 10) pre = '\n'; } fs.closeSync(fd); } catch (e) {}
  fs.appendFileSync(f, pre + JSON.stringify(rec) + '\n');
}
