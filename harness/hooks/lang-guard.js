#!/usr/bin/env node
const fs = require('fs'), os = require('os'), path = require('path');
const HOME = os.homedir();
if (!process.env.WEBTERM_NOTIFY || process.env.KKC_LANG_GUARD_OFF) process.exit(0);
if (/^sdk-/.test(process.env.CLAUDE_CODE_ENTRYPOINT || '')) process.exit(0);
try { if (fs.existsSync(path.join(HOME, '.kkc-code/lang-guard.off'))) process.exit(0); } catch (e) {}
// 공개판: 사용자가 Claude Code 응답 언어(설정 language)를 한국어로 정해 둔 때만 돈다(영어로 쓰는 사람의 도구 호출을 막지 않게)
try { const _sd = process.env.CLAUDE_CONFIG_DIR || path.join(HOME, '.claude'); const _lang = String((JSON.parse(fs.readFileSync(path.join(_sd, 'settings.json'), 'utf8')) || {}).language || ''); if (!/한국어|korean|^ko\b/i.test(_lang)) process.exit(0); } catch (e) { process.exit(0); }

let d = {}; try { d = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { process.exit(0); }
const ev = d.hook_event_name || '';
if (ev !== 'Stop' && ev !== 'PreToolUse') process.exit(0);
if (d.agent_id !== undefined && d.agent_id !== null && d.agent_id !== '') process.exit(0);

function clean(t) {
  return String(t || '')
    .replace(/```[\s\S]*?```/g, ' ')                 // 코드 블록
    .replace(/`[^`\n]*`/g, ' ')                      // 인라인 코드
    .replace(/https?:\/\/\S+/g, ' ')                 // 주소
    .replace(/(?:~|\.{0,2})?\/[\w.\-/~]+/g, ' ')     // 경로
    .replace(/\b[\w.\-]+\.(?:py|js|mjs|sh|md|json|html|txt|png|log|jsonl|plist|yml|yaml)\b/g, ' ');   // 파일 이름
}
function measure(t) {
  const c = clean(t);
  return { H: (c.match(/[가-힣]/g) || []).length, W: (c.match(/[A-Za-z][A-Za-z'’\-]+/g) || []).length };
}
function isEnglish(m) { return m.W >= 5 && m.W > m.H; }

function isGuardBlock(o) {
  const c = o.message && o.message.content;
  if (!Array.isArray(c)) return false;
  return c.some(x => x && x.type === 'tool_result' && x.is_error && /방금 쓴 글이 영어입니다/.test(typeof x.content === 'string' ? x.content : JSON.stringify(x.content || '')));
}
let AFTER_BLOCK = false;
function latestText(tp) {
  try {
    if (!tp || !fs.existsSync(tp)) return '';
    const fd = fs.openSync(tp, 'r'), sz = fs.fstatSync(fd).size, n = Math.min(sz, 262144), buf = Buffer.alloc(n);
    fs.readSync(fd, buf, 0, n, sz - n); fs.closeSync(fd);
    const lines = buf.toString('utf8').split('\n'), parts = [];
    let got = false, after = false;
    for (let i = lines.length - 1; i >= 0; i--) {
      let o; try { o = JSON.parse(lines[i]); } catch (e) { continue; }   // 첫 줄은 잘려 있을 수 있다
      if (o.type === 'user') {
        if (got) break;                                                   // 글 묶음 하나를 다 읽었다
        const c = o.message && o.message.content;
        const tool = Array.isArray(c) && c.some(x => x && x.type === 'tool_result');
        if (!tool && !o.isMeta) break;                                    // 사람 입력 — 그 앞은 앞 턴
        // 묶음 뒤에 이 훅의 막힘이 있으면 그 묶음은 막힌 걸 알기 전에 쓴 글이다
        if (isGuardBlock(o)) after = true;
        continue;                                                         // 도구 결과·시스템 알림은 건너뛴다
      }
      if (o.type !== 'assistant' || o.isSidechain) continue;
      if (o.isApiErrorMessage || (o.message && o.message.model === '<synthetic>')) continue;
      const cs = (o.message && Array.isArray(o.message.content)) ? o.message.content : [];
      const t = cs.filter(x => x && x.type === 'text' && x.text).map(x => x.text).join('\n');
      if (t) { parts.unshift(t); got = true; }
    }
    if (after && got) { AFTER_BLOCK = true; return ''; }
    return parts.join('\n');
  } catch (e) { return ''; }
}
// 같은 글은 한 번만 막는다 — 한 박자 늦게 보므로, 한국어로 다시 쓴 글이 기록에 들어오기 전까지 같은 영어 글이 계속 가장 최근 글이다
const SEEN_F = path.join(os.tmpdir(), 'kkc-langguard-' + String(d.session_id || 'x').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40) + '.json');
function h32(s) { let x = 0x811c9dc5; for (let i = 0; i < s.length; i++) { x ^= s.charCodeAt(i); x = Math.imul(x, 0x01000193) >>> 0; } return x.toString(16); }
function seenHas(k) { try { return (JSON.parse(fs.readFileSync(SEEN_F, 'utf8')).h || []).indexOf(k) >= 0; } catch (e) { return false; } }
function seenAdd(k) { let a = []; try { a = JSON.parse(fs.readFileSync(SEEN_F, 'utf8')).h || []; } catch (e) {}
  a.push(k); try { fs.writeFileSync(SEEN_F, JSON.stringify({ h: a.slice(-30) })); } catch (e) {} }

let text = '';
if (ev === 'Stop') {
  if (d.stop_hook_active) process.exit(0);
  text = typeof d.last_assistant_message === 'string' ? d.last_assistant_message : '';
} else {
  text = latestText(d.transcript_path);
}
const m = measure(text), key = text ? h32(text) : '';
let eng = !!text && isEnglish(m), again = false;
if (eng && seenHas(key)) { eng = false; again = true; }

const SEND_MAX = 600, SEND_GAP_MS = 20 * 60 * 1000;
const NOTE_F = path.join(os.tmpdir(), 'kkc-langguard-send-' + String(d.session_id || 'x').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40) + '.json');
let sendLen = -1, notice = '';
if (ev === 'PreToolUse' && d.tool_name === 'SendMessage' && d.tool_input && typeof d.tool_input.message === 'string'
    && !/^a[0-9a-f]{10,}$/.test(String(d.tool_input.to || ''))) {
  sendLen = d.tool_input.message.length;
  let last = 0; try { last = JSON.parse(fs.readFileSync(NOTE_F, 'utf8')).t || 0; } catch (e) {}
  if (!eng && sendLen > SEND_MAX && Date.now() - last >= SEND_GAP_MS)
    notice = '📏 방금 다른 셀에 보낸 글이 ' + sendLen + '자입니다(기준 ' + SEND_MAX + '자 · 이번 글은 그대로 보냈습니다). 받는 셀은 받은 글을 전부 읽어 컨텍스트가 찹니다 — '
           + '다음부터 결과·수치·바뀐 줄 목록은 파일에 두고, 메시지엔 「무엇이 바뀌었나 · 경로 · 받는 셀이 할 일 · 답 필요 여부」만 적어 주세요'
           + '(헌장 「셀 사이 글」).';
}

const STREAK_HINT = process.env.KKC_LANG_GUARD_STREAK === '1';
const STREAK_T = 8, STREAK_T_POST = 5, STREAK_EVERY = 10;
function silentStreak(tp) {
  const r = { n: 1, post: false, anchor: '' };
  try {
    if (!tp || !fs.existsSync(tp)) return r;
    const fd = fs.openSync(tp, 'r'), sz = fs.fstatSync(fd).size, n = Math.min(sz, 1048576), buf = Buffer.alloc(n);
    fs.readSync(fd, buf, 0, n, sz - n); fs.closeSync(fd);
    const lines = buf.toString('utf8').split('\n');
    let cnt = 0, stopAt = -1;
    outer: for (let i = lines.length - 1; i >= 0; i--) {
      let o; try { o = JSON.parse(lines[i]); } catch (e) { continue; }
      if (o.type === 'system' && o.subtype === 'compact_boundary') { r.post = true; stopAt = i; break; }
      if (o.type === 'user') {
        if (o.isCompactSummary) { r.post = true; stopAt = i; break; }
        const c = o.message && o.message.content;
        if (Array.isArray(c) && c.some(x => x && x.type === 'tool_result')) continue;
        if (o.isMeta) continue;
        r.anchor = 'u' + h32(JSON.stringify(c || '').slice(0, 400)); stopAt = i; break;     // 사람 입력 — 구간의 시작
      }
      if (o.type !== 'assistant' || o.isSidechain) continue;
      if (o.isApiErrorMessage || (o.message && o.message.model === '<synthetic>')) continue;
      const cs = (o.message && Array.isArray(o.message.content)) ? o.message.content : [];
      for (let j = cs.length - 1; j >= 0; j--) {
        const x = cs[j];
        if (x && x.type === 'text' && String(x.text || '').trim()) { r.anchor = 't' + h32(String(x.text).slice(0, 400)); break outer; }
        if (x && x.type === 'tool_use') cnt++;
      }
    }
    // 구간이 사람 입력에서 시작했으면 그 바로 앞(몇 줄 안)에 압축 요약이 있는지 본다 — 허브가 압축 뒤 「이어서 해줘」를 넣기 때문
    if (!r.post && stopAt > 0 && r.anchor[0] === 'u') {
      for (let i = stopAt - 1, seen = 0; i >= 0 && seen < 6; i--) {
        let o; try { o = JSON.parse(lines[i]); } catch (e) { continue; }
        seen++;
        if ((o.type === 'system' && o.subtype === 'compact_boundary') || (o.type === 'user' && o.isCompactSummary)) { r.post = true; break; }
        if (o.type === 'assistant' && !o.isSidechain) break;
      }
    }
    r.n = cnt + 1;
  } catch (e) {}
  return r;
}
let streak = { n: 0, post: false, anchor: '' }, hint = '';
if (STREAK_HINT && ev === 'PreToolUse' && !eng) {
  streak = silentStreak(d.transcript_path);
  const T = streak.post ? STREAK_T_POST : STREAK_T;
  if (streak.n === T || (streak.n > T && (streak.n - T) % STREAK_EVERY === 0)) {
    const HK = path.join(os.tmpdir(), 'kkc-langguard-streak-' + String(d.session_id || 'x').replace(/[^A-Za-z0-9_-]/g, '').slice(0, 40) + '.json');
    const k = streak.anchor + ':' + streak.n;
    let done = []; try { done = JSON.parse(fs.readFileSync(HK, 'utf8')).k || []; } catch (e) {}
    if (done.indexOf(k) < 0) {
      try { fs.writeFileSync(HK, JSON.stringify({ k: done.concat([k]).slice(-20) })); } catch (e) {}
      hint = '🇰🇷 기록상 마지막 글 이후 도구 호출이 ' + streak.n + '번째입니다' + (streak.post ? '(압축 직후 구간)' : '') + '. '
           + '이렇게 길어진 구간 뒤 진행 문장이 영어로 샌 비율이 ' + (streak.post ? '34~38%' : '12~22%') + '였습니다(11-07 실측). '
           + '사용자께 보이는 다음 글은 한국어 합니다체로 씁니다.';
    }
  }
}

try {
  const LOG = path.join(HOME, '.kkc-code/lang-guard.log');
  try { if (fs.statSync(LOG).size > 262144) { const s = fs.readFileSync(LOG, 'utf8'); fs.writeFileSync(LOG, s.slice(s.length >> 1).replace(/^[^\n]*\n/, '')); } } catch (e) {}
  // 글이 없는 도구 호출도 남긴다(none) — PreToolUse 시점에 방금 쓴 글이 대화기록에 벌써 들어와 있는지를 이 기록으로 확인한다
  fs.appendFileSync(LOG, JSON.stringify({ t: new Date().toISOString(), ev: ev, tool: d.tool_name || '', sid: String(d.session_id || '').slice(0, 8),
                                          H: m.H, W: m.W, d: eng ? 'block' : (again ? 'again' : (AFTER_BLOCK ? 'after' : (text ? 'ok' : 'none'))),
                                          L: sendLen >= 0 ? sendLen : undefined, n: notice ? 1 : undefined,
                                          s: STREAK_HINT && ev === 'PreToolUse' && !eng ? streak.n : undefined, p: streak.post ? 1 : undefined, k: hint ? 1 : undefined }) + '\n');
} catch (e) {}

if (process.env.KKC_LANG_GUARD_DRYRUN) { process.stdout.write(JSON.stringify({ ev: ev, H: m.H, W: m.W, block: eng, L: sendLen, notice: !!notice, S: streak.n, post: streak.post, hint: !!hint }) + '\n'); process.exit(0); }
if (!eng) {
  if (notice) { try { fs.writeFileSync(NOTE_F, JSON.stringify({ t: Date.now() })); } catch (e) {} }
  const ctx = [notice, hint].filter(Boolean).join('\n');
  if (ctx) process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PreToolUse', additionalContext: ctx } }) + '\n');
  process.exit(0);
}
seenAdd(key);
const why = '🇰🇷 방금 쓴 글이 영어입니다(영어 단어 ' + m.W + ' · 한글 ' + m.H + '자). 사용자께 드리는 말은 항상 한국어 합니다체로 씁니다 — 코드·명령·식별자만 원문으로.';
const keep = '\n사용자가 영어 글(메일 · 번역 · 영문 카피)을 부탁하신 것이면 그 글은 바꾸지 말고 코드 블록(```)에 원문 그대로 넣고, 설명만 한국어로 쓰세요.\n';
if (ev === 'Stop') process.stderr.write(why + '\n방금 답을 한국어로 다시 써서 끝내 주세요(내용은 그대로, 언어만).' + keep);
else process.stderr.write(why + '\n이 도구는 막았습니다. 방금 쓴 글을 한국어로 다시 쓴 뒤 도구를 다시 부르세요.' + keep);
process.exit(2);
