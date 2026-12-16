#!/usr/bin/env node
const fs = require('fs'), os = require('os'), path = require('path');
try { require(path.join(__dirname, 'cell-pane-env.js'))(); } catch (e) {}
const HOME = os.homedir();
const DRY = !!process.env.KKC_CONTINUE_GUARD_DRYRUN;
function out(o) { if (DRY) { try { process.stdout.write(JSON.stringify(o) + '\n'); } catch (e) {} } }
function done(o) { out(o); process.exit(0); }
if (!process.env.WEBTERM_NOTIFY || process.env.KKC_CONTINUE_GUARD_OFF) done({ act: 'pass', why: 'off' });
try { if (fs.existsSync(path.join(HOME, '.kkc-code/continue-guard.off'))) done({ act: 'pass', why: 'off' }); } catch (e) {}
// ① 셀 안에서 띄운 `claude -p`·SDK 는 셀이 아니다(agent-hook.js nestedClaude ① 과 같은 신호) · 하위 에이전트는 사람에게 말하지 않는다
if (/^sdk-/.test(String(process.env.CLAUDE_CODE_ENTRYPOINT || '')) && !process.env.KKC_CONTINUE_GUARD_ANYENTRY) done({ act: 'pass', why: 'sdk' });

let d = {}; try { d = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { done({ act: 'pass', why: 'input' }); }
if ((d.hook_event_name || '') !== 'Stop') done({ act: 'pass', why: 'event' });
if (d.agent_id !== undefined && d.agent_id !== null && d.agent_id !== '') done({ act: 'pass', why: 'subagent' });
const sid = String(d.session_id || '').replace(/[^A-Za-z0-9-]/g, '').slice(0, 64);

// ② 뒤 작업·예약 — 배열이 없으면(옛 CLI·레지스트리를 못 읽음) 모르는 것이므로 되돌리지 않는다
const bg = d.background_tasks, cr = d.session_crons;
if (!Array.isArray(bg) || !Array.isArray(cr)) done({ act: 'pass', why: 'no-task-info' });
if (bg.length || cr.length) done({ act: 'pass', why: 'background', n: bg.length + cr.length });

// ③ 컨텍스트 경보 표식(cc-context-warn.sh 가 쓰고 컨텍스트가 내려가면 지운다)
try {
  if (sid && fs.readdirSync(path.join(HOME, '.claude/work-status')).some(f => f.indexOf('.context-warned-' + sid) === 0)) done({ act: 'pass', why: 'ctx-warned' });
} catch (e) {}

// ④⑤ 마지막 문장
const raw = String(d.last_assistant_message || '');
const text = raw.replace(/```[\s\S]*?```/g, ' ').replace(/`[^`\n]*`/g, 'X').replace(/\*\*/g, '').replace(/[ \t]+/g, ' ').trim();
const tail = text.slice(-200);
const sents = text.split(/(?<=[.!?。])\s+|\n+/).map(s => s.trim()).filter(Boolean);
const last = (sents[sents.length - 1] || '').replace(/[」』"'”’)\]]+$/, '');
// 「지금·이제」는 넣지 않는다 — 「지금은 … 확인을 부탁합니다」 같은 보고 끝맺음까지 걸린다. 동사는 일을 벌이는 것만.
const ANNOUNCE = [
  /(바로|곧바로|곧장|이어서|계속)[^.?!\n]{0,60}?(시작|진행|착수)(합니다|하겠습니다)\.?$/,
  /(바로|곧바로|곧장|이어서)[^.?!\n]{0,60}?(들어갑니다|넘어갑니다|넘어가겠습니다|만듭니다|만들겠습니다|돌립니다|돌리겠습니다|하겠습니다)\.?$/,
  /이어 ?(가겠습니다|갑니다)\.?$/,
];
const QUESTION = /[?？]|까요|주세요|주십시오|주시면|여쭙|여쭈|알려 ?주|정해 ?주|골라 ?주|말씀해|원하시면|괜찮으시면/;
const WAIT = /면[ ,]|면서|대로|끝나면|뒤[ 에]|직후|후에|받아|받은|받으면|기다|대기|압축|다음 세션|내일|모레|다음 주|오전|오후|\d{1,2}시|\d{1,2}[-./]\d{1,2}|알림이|응답이|답이 오|승인/;
const brief = last.slice(0, 100);
if (!ANNOUNCE.some(r => r.test(last))) done({ act: 'pass', why: 'no-announce', last: brief });
if (QUESTION.test(tail)) done({ act: 'pass', why: 'question', last: brief });
if (WAIT.test(last)) done({ act: 'pass', why: 'conditional', last: brief });

// ⑥ 되풀이 방지 — 세션마다 되돌린 시각을 임시 폴더에 둔다
const now = Date.now(), mf = path.join(os.tmpdir(), 'kkc-contguard-' + (sid || 'nosid'));
let hist = []; try { hist = fs.readFileSync(mf, 'utf8').split(/\s+/).map(Number).filter(t => t > now - 3600e3); } catch (e) {}
if (hist.length && now - Math.max.apply(null, hist) < 60e3) done({ act: 'pass', why: 'just-nudged', last: brief });   // 순서와 상관없이 가장 최근 것
if (hist.length >= 6) done({ act: 'pass', why: 'hour-cap', last: brief });

// ③-2 경보 문턱 근처 — 경보 훅과 같은 Stop 에서 나란히 돌아 첫 경보 때는 표식이 아직 없을 수 있다(「멈추고 정리」와 「이어서」가 함께 가는 것을 막는다).
//   경보 훅이 지난 Stop 에 남긴 이 셀의 측정(.ctxlast-<창 이름> · 같은 세션일 때만)이 문턱 5만 토큰 안쪽이면 그냥 둔다. 되돌리기 직전에만 잰다(tmux 한 번).
try {
  if (process.env.TMUX_PANE && sid) {
    let tmux = '/opt/homebrew/bin/tmux'; if (!fs.existsSync(tmux)) tmux = 'tmux';
    const wn = require('child_process').execFileSync(tmux, ['-L', 'claude-web', 'display-message', '-p', '-t', process.env.TMUX_PANE, '#{window_name}'],
      { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim();
    const cn = wn.replace(/[ \/\[\]]/g, '-').replace(/-{2,}/g, '-').replace(/^-|-$/g, '');
    const cl = cn ? fs.readFileSync(path.join(HOME, '.claude/work-status/.ctxlast-' + cn), 'utf8') : '';
    const tk = +((cl.match(/tokens=(\d+)/) || [])[1] || 0), lm = +((cl.match(/lim=(\d+)/) || [])[1] || 0), cs = (cl.match(/sid=(\S+)/) || [])[1] || '';
    if (cs === sid && lm > 0 && tk >= lm - 50000) done({ act: 'pass', why: 'ctx-near', last: brief });
  }
} catch (e) {}
function log(act) {
  try {
    const lf = path.join(HOME, '.kkc-code/continue-guard.log');
    try { if (fs.statSync(lf).size > 256 * 1024) fs.renameSync(lf, lf + '.1'); } catch (e) {}
    const ts = new Date(); const p2 = n => String(n).padStart(2, '0');
    fs.appendFileSync(lf, `${p2(ts.getMonth() + 1)}-${p2(ts.getDate())} ${p2(ts.getHours())}:${p2(ts.getMinutes())}:${p2(ts.getSeconds())}\t${sid.slice(0, 8)}\t${act}\t${brief.replace(/\s+/g, ' ')}\n`);
  } catch (e) {}
}
const msg = '방금 「' + brief + '」라고 하고 턴을 끝내려 했습니다. 사용자께 묻는 질문도, 기다릴 뒤 작업도 없습니다. ' +
            '말한 그 일을 지금 이어서 하세요. 사용자 결정이 꼭 필요하면 질문을 분명히 쓰고 멈추면 됩니다. ' +
            '(continue-guard)';
if (DRY) done({ act: 'nudge', why: 'announce', last: brief });
try { fs.writeFileSync(mf, hist.concat([now]).join(' ')); } catch (e) {}
log('nudge');
process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'Stop', additionalContext: msg } }) + '\n');
process.exit(0);
