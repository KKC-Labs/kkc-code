'use strict';
const fs = require('fs');
const path = require('path');

const MARKER = 'SECRET_MASKED';
const MAX_BYTES = 2 * 1024 * 1024;

const NAME_RE = /^\s*(?:(?:export|readonly|local|declare(?:\s+-\w+)*)\s+)?([A-Z][A-Z0-9_]*)(\s*)=(?!=)(\s*)(\S.*)$/;
const WORD_RE = /^(?:[A-Z0-9]*(?:TOKENS?|SECRETS?|PASSWORD|PASSWD|APIKEY|ACCESSKEY|PRIVATEKEY)|PASSPHRASE|PASSCODE|CREDENTIALS?|(?!BY|COM|ENCOM|TRES|SUR)[A-Z0-9]*PASS)$/;
const QTY_RE = /(?:^|_)(?:TOKENS|MAX|MIN|NUM|COUNT|LIMIT|PER|TTL|BUDGET|LEN|LENGTH|SIZE|BYTES|EXP|EXPIRES|EXPIRY|AGE|SECS?|SECONDS|MS|MINUTES|HOURS|DAYS|RETRY|RETRIES)(?:_|$)/;
const META_RE = /_(?:F|FILE|FILES|PATH|DIR|NAME|ENV|RE|RES|REGEX|HEADER|PREFIX|TYPE)$/;
// 비밀값일 수 없는 값의 꼴: 맞으면 그 뒤에 이어지는 것만 다시 본다
const PLAIN_RES = [
  /^(["'])\1/, /^(?:None|null|undefined|true|false)(?!\w)/i, /^["']?(?:<[^<>"']*>|\*{3,}|…+)["']?/,
  /^["']?\$\(\([^)]*\)\)["']?/, /^["']?\$(?:\w+|\{\w+(?::?[-?]\}|\}))["']?/,
  /^(["']?)(?:~|\.{1,2}|\$\w+|\$\{\w+\}|\/(?:Users|home|etc|var|tmp|private|opt|usr|Volumes|Library|run|srv|mnt|root|data|app))(?:\/[^\s"';,&|/]*)+\1/,
];
// 글자와 수가 섞인 낱말 하나(열쇠 · 비밀번호 꼴). 코드 속 따옴표 문자열과, 따옴표 없는 값 자체에 쓴다
function keyish(s, min) { return s.length >= min && /[A-Za-z]/.test(s) && /\d/.test(s) && !/[\s가-힣]/.test(s) && !/^[A-Z][A-Z0-9_]*$/.test(s); }
// 정규식 글은 열쇠가 아니다
function hasLiteral(v) { return (v.match(/(["'`])(?:(?!\1).)+\1/g) || []).some((q) => keyish(q.slice(1, -1), 8) && !/[[\](){}|\\^]/.test(q)); }
function namedSecret(text, depth) {
  const m = (depth || 0) < 8 && NAME_RE.exec(text);
  if (!m) return false;
  const name = m[1], spaced = !!(m[2] && m[3]), v = m[4];
  const ws = name.split('_').map((w) => w.replace(/\d+$/, ''));
  const at = ws.findIndex((w, i) => WORD_RE.test(w) || (/^KEYS?$/.test(w) && /^(?:API|ACCESS|PRIVATE)$/.test(ws[i - 1] || '')));
  if (at < 0) return false;
  const bare = v.replace(/^(["'])(.*?)\1.*$/, '$2').replace(/[\s;].*$/, '');
  if (META_RE.test(name)) return keyish(bare, 20) && !/[\/.(]/.test(bare);
  // 뒤에 이어지는 것(`A=1; B_TOKEN=…` · `None or "…"`)은 따로 본다
  const more = (rest) => hasLiteral(rest) || namedSecret(rest.replace(/^[\s;,&|)}\]]+/, ''), (depth || 0) + 1);
  const num = /^(["']?)([-+]?\d[\d_.]*)\1((?:\s*[-+*/%]\s*\d[\d_.]*)*)(?=$|[\s;,)&|}\]])/.exec(v);
  if (num && (num[3] || num[2].replace(/\D/g, '').length <= 3 || QTY_RE.test(name))) return more(v.slice(num[0].length));
  for (const re of PLAIN_RES) { const p = re.exec(v); if (p && /^(?:$|[\s;,)&|}\]])/.test(v.slice(p[0].length))) return more(v.slice(p[0].length)); }
  if (/^["']?(?:\$\(|`)/.test(v) || /^[\[{(]\s*(?:#.*|\/\/.*)?$/.test(v)) return hasLiteral(v);
  // 코드에서만 나오는 꼴: 함수 호출 · 색인 · 환경값 읽기 · 정규식 · 한글 글
  if (/^(?:process\.env|import\.meta\.env|os\.environ)\b/.test(v) || (spaced && /^(?:(?:await|new|not)\s+)?[A-Za-z_$][\w.$]*\s*[(\[]/.test(v)) ||
      (spaced && /^[A-Za-z_$]+(?:\.[A-Za-z_$]+)+\s*(?:$|[;,#)|&?])/.test(v)) || /^\/(?=.*[\[(|\\^*?]).*\/[a-z]*\s*(?:[;,)].*)?$/.test(v) || /^r["']/.test(v) || /^["'`][^"'`]*[가-힣]/.test(v)) return hasLiteral(v);
  // 이름이 그 낱말로 시작하는 것(옛 식이 놓치던 자리)은 새로 막는 것이라 좁게: 셸 꼴은 여섯 글자부터, 코드 꼴은 열쇠처럼 보일 때만
  if (at === 0) return spaced ? hasLiteral(v) || keyish(bare, 16) : bare.length >= 6;
  return true;
}

// 한 줄이 비밀값을 담고 있는가(이름=값 꼴은 위 namedSecret). ★새 패턴을 넣을 땐 tests/secret-print-guard.test.py 로 오탐을 먼저 잴 것.
const SECRET_RES = [
  // 코드 속 상수: const CIRC2_TOKEN = "<20자 이상 토큰 문자>"
  /\b(const|let|var)\s+[A-Z0-9_]*(TOKEN|SECRET|PASS|PASSWORD|API_?KEY)[A-Z0-9_]*\s*=\s*["'][A-Za-z0-9+/=_-]{20,}["']/,
  // yaml·json: token: <16자 이상>  (값에 . ( 공백이 없어야 — 코드의 getToken() 같은 오탐 방지)
  /["']?\b(token|secret|password|passwd|api_?key|access_?key|private_?key|client_?secret|refresh_?token|access_?token)\b["']?\s*[:=]\s*["']?[A-Za-z0-9+/=_:-]{16,}/i,
  // 자격증명이 박힌 URL(스킴 뒤에 아이디·비번·골뱅이가 붙은 형태, $변수는 제외) — 예시를 그대로 적으면 이 줄이 걸린다
  /[a-z][a-z0-9+.-]*:\/\/[^\s/:@$]+:[^\s@$]+@/i,
  // 알려진 토큰 모양
  /\bV1:[A-Za-z0-9+/]{40,}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/,
  /\b(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35})\b/,
  /\b\d{8,10}:[A-Za-z0-9_-]{35}\b/,
];
function isSecret(text) { return namedSecret(text) || SECRET_RES.some((re) => re.test(text)); }

const cache = new Map();
function fileLines(fp) {
  try {
    const st = fs.statSync(fp);
    if (!st.isFile() || st.size > MAX_BYTES || st.size === 0) return null;
    const key = fp + ':' + st.mtimeMs + ':' + st.size;
    if (cache.has(key)) return cache.get(key);
    const buf = fs.readFileSync(fp);
    if (buf.subarray(0, 8192).includes(0)) return null;          // 바이너리
    const lines = buf.toString('utf8').split('\n');
    if (lines.length && lines[lines.length - 1] === '') lines.pop();   // 끝 줄바꿈 → tail/sed $ 범위가 한 칸 밀리지 않게
    const secret = [];
    for (let i = 0; i < lines.length; i++) if (isSecret(lines[i])) secret.push(i + 1);
    const r = { lines, secret };
    cache.set(key, r);
    return r;
  } catch (e) { return null; }
}

function expand(p, cwd) {
  if (!p) return '';
  const home = process.env.HOME || '';
  let s = String(p);
  if (s === '~' || s.startsWith('~/')) s = home + s.slice(1);
  s = s.replace(/^\$HOME(?=\/|$)/, home).replace(/^\$\{HOME\}(?=\/|$)/, home);
  return path.isAbsolute(s) ? s : path.resolve(cwd || process.cwd(), s);
}

// 가벼운 셸 토큰 분리(따옴표만 처리). 복잡한 문법이면 대충 나뉘어도 된다 — 판단이 애매하면 통과하므로.
function words(seg) {
  const out = []; let cur = ''; let q = null; let has = false;
  for (let i = 0; i < seg.length; i++) {
    const ch = seg[i];
    if (q) { if (ch === q) q = null; else cur += ch; continue; }
    if (ch === "'" || ch === '"') { q = ch; has = true; continue; }
    if (ch === '\\' && i + 1 < seg.length) { cur += seg[++i]; has = true; continue; }
    if (/\s/.test(ch)) { if (cur || has) out.push(cur); cur = ''; has = false; continue; }
    cur += ch; has = true;
  }
  if (cur || has) out.push(cur);
  return out;
}

const WHOLE = new Set(['cat', 'nl', 'bat', 'batcat', 'less', 'more', 'strings', 'xxd', 'od', 'hexdump', 'tac', 'rev', 'fold', 'column', 'jq', 'yq', 'awk', 'gawk', 'view']);
const GREP = new Set(['grep', 'egrep', 'fgrep', 'ggrep', 'rg', 'ag', 'ack']);
const COUNT_SINK = new Set(['wc', 'shasum', 'sha1sum', 'sha256sum', 'md5', 'md5sum', 'cksum', 'true']);

function stripRedirs(ws) {   // 파일로 보내는 출력(>·>>)은 화면에 안 나온다 → 표시 여부와 대상 파일 분리
  const args = []; let toFile = false;
  for (let i = 0; i < ws.length; i++) {
    const w = ws[i];
    if (/^(\d?>>?|&>>?)$/.test(w)) { if (ws[i + 1] && ws[i + 1] !== '/dev/stdout' && ws[i + 1] !== '/dev/stderr') toFile = !/^2/.test(w) || toFile; i++; continue; }
    if (/^(\d?>>?|&>>?)\S/.test(w)) { if (!/^2/.test(w)) toFile = true; continue; }
    if (/^\d?<$/.test(w)) { args.push(ws[++i] || ''); continue; }   // < 파일 은 읽기 대상
    if (/^</.test(w) && w.length > 1) { args.push(w.slice(1)); continue; }
    args.push(w);
  }
  return { args, toFile };
}

function grepPrinted(args, fileInfo) {   // grep 이 이 파일에서 찍을 텍스트(비밀값 줄에 한해) — 판단 불가면 null
  let pat = null; let icase = false, fixed = false, onlyMatch = false, invert = false; const rest = [];
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === '-e' || a === '--regexp') { pat = args[++i]; continue; }
    if (/^--regexp=/.test(a)) { pat = a.slice(9); continue; }
    if (a === '--') { rest.push(...args.slice(i + 1)); break; }
    if (/^-[A-Za-z]+$/.test(a)) {
      if (/[clLq]/.test(a)) return [];                                  // 세기·목록만 → 아무것도 안 찍힌다
      if (a.includes('i')) icase = true; if (a.includes('F')) fixed = true;
      if (a.includes('o')) onlyMatch = true; if (a.includes('v')) invert = true;
      if (/[ABCmf]$/.test(a)) i++;                                      // 인자를 먹는 옵션
      continue;
    }
    if (/^--(count|files-with-matches|files-without-match|quiet|silent)$/.test(a)) return [];
    if (/^--/.test(a)) continue;
    if (pat === null) { pat = a; continue; }
    rest.push(a);
  }
  if (pat === null) return null;
  let re = null;
  try {
    const src = fixed ? pat.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') : pat.replace(/\\([|(){}+?])/g, '$1');
    re = new RegExp(src, icase ? 'gi' : 'g');
  } catch (e) { re = null; }
  const out = [];
  for (const n of fileInfo.secret) {
    const line = fileInfo.lines[n - 1];
    if (!re) { out.push(line); continue; }                                // 패턴을 못 읽으면 보수적으로 찍힌다고 본다
    re.lastIndex = 0; const hit = re.test(line);
    if (invert ? !hit : hit) {
      if (onlyMatch && !invert) { re.lastIndex = 0; const ms = line.match(re) || []; out.push(ms.join(' ')); }
      else out.push(line);
    }
  }
  return out;
}

// awk 가 이 파일에서 찍을 비밀값 줄 번호: 줄 범위(NR) · 찾는 말(/…/) · 앞 칸만(-F= '{print $1}') 세 꼴만 읽고, 나머지는 null(=통째로 본다)
function awkSecret(args, info) {
  let scr = null, fs1 = '';
  for (let i = 0; i < args.length && scr === null; i++) {
    if (args[i] === '-F') fs1 = args[++i] || ''; else if (/^-F/.test(args[i])) fs1 = args[i].slice(2); else if (args[i] === '-v') i++; else if (args[i][0] !== '-') scr = args[i].trim();
  }
  if (scr === null) return null;
  if (/^[=:]$/.test(fs1) && /^\{\s*print\s+\$1\s*;?\s*\}$/.test(scr)) return [];
  const m = /^(?:NR\s*==\s*(\d+)(?:\s*,\s*NR\s*==\s*(\d+))?|NR\s*(>=?)\s*(\d+)\s*&&\s*NR\s*(<=?)\s*(\d+)|\/((?:[^\/\\]|\\.)+)\/)\s*(?:\{[^{}]*\})?$/.exec(scr);
  if (!m) return null;
  if (m[7] !== undefined) { let re; try { re = new RegExp(m[7]); } catch (e) { return null; } return info.secret.filter((n) => re.test(info.lines[n - 1])); }
  const a = m[1] ? +m[1] : +m[4] + (m[3] === '>' ? 1 : 0), b = m[1] ? +(m[2] || m[1]) : +m[6] - (m[5] === '<' ? 1 : 0);
  return info.secret.filter((n) => n >= a && n <= b);
}

function rangeFor(verb, args, total) {   // head/tail/sed -n 이 찍을 줄 범위 [a,b] — 모르면 null(=통째)
  if (verb === 'head' || verb === 'tail') {
    let n = 10;
    for (let i = 0; i < args.length; i++) {
      const a = args[i];
      if (a === '-n') { n = parseInt(args[++i], 10); continue; }
      if (/^-n\d+$/.test(a)) { n = parseInt(a.slice(2), 10); continue; }
      if (/^-\d+$/.test(a)) { n = parseInt(a.slice(1), 10); continue; }
      if (a === '-c' || /^-c\d/.test(a)) return null;
    }
    if (!Number.isFinite(n)) return null;
    return verb === 'head' ? [1, n] : [Math.max(1, total - n + 1), total];
  }
  if (verb === 'sed') {
    if (!args.includes('-n')) return null;
    const scr = args.find((a) => /^\d+(,\d+)?p$/.test(a) || /^\d+,\$p$/.test(a));
    if (!scr) return null;
    const m = scr.match(/^(\d+)(?:,(\d+|\$))?p$/);
    return [parseInt(m[1], 10), m[2] === undefined ? parseInt(m[1], 10) : (m[2] === '$' ? total : parseInt(m[2], 10))];
  }
  return null;
}

function msg(fp, lineNos) {
  const nums = lineNos.slice(0, 6).join(', ') + (lineNos.length > 6 ? ' …' : '');
  return '🔒 비밀값 출력 가드: ' + fp + ' 의 ' + nums + '번 줄에 토큰·비밀번호로 보이는 값이 있어 막았습니다(값은 표시하지 않음).\n' +
    '  → 필요한 줄만 보되 값은 가리세요: grep -n \'<키>\' 파일 | sed -E \'s/(=|: ).*/\\1<가림>/\'  · 키 이름만: grep -o \'^[A-Z_]*=\' 파일\n' +
    '  → Read 라면 그 줄을 피해 offset/limit 을 잡으세요. 값을 가렸다면 명령 끝에 `# ' + MARKER + '` 를 달면 통과합니다.';
}

function checkBash(cmd, cwd) {
  if (cmd.includes(MARKER)) return null;
  // heredoc 본문은 명령이 아니라 데이터다(파일에 쓰는 내용) — 걷어낸다
  const c = cmd.replace(/<<-?\s*['"]?(\w+)['"]?[^\n]*\n[\s\S]*?\n\s*\1\b/g, ' ');
  let dir = cwd;
  for (const stmt of splitTop(c, ['&&', '||', ';', '\n'])) {
    const parts = splitTop(stmt, ['|']);
    const sinkWords = words(parts[parts.length - 1].trim());
    const sinkVerb = sinkWords.length ? path.basename(sinkWords[0]) : '';
    const sinkCounts = parts.length > 1 && (COUNT_SINK.has(sinkVerb) || (GREP.has(sinkVerb) && sinkWords.some((w) => /^-[A-Za-z]*[cqlL]/.test(w))));
    for (const part of parts) {
      let ws = words(part.trim());
      while (ws.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(ws[0])) ws.shift();       // VAR=값 접두사
      while (ws.length && /^(sudo|command|nohup|time|env)$/.test(ws[0])) ws.shift();
      if (!ws.length) continue;
      const verb = path.basename(ws[0]);
      if (verb === 'cd') { if (ws[1]) dir = expand(ws[1], dir); continue; }
      if (sinkCounts) continue;
      const { args, toFile } = stripRedirs(ws.slice(1));
      if (toFile && parts.length === 1) continue;                                      // 파일로만 보냄
      const isGrep = GREP.has(verb);
      const isPrint = WHOLE.has(verb) || verb === 'head' || verb === 'tail' || verb === 'diff' ||
        (verb === 'sed' && !args.some((a) => /^-i/.test(a))) || (verb === 'plutil' && args.includes('-p'));
      if (!isGrep && !isPrint) continue;
      if (verb === 'diff' && args.some((a) => /^(-q|--brief)$/.test(a))) continue;
      let skipFirst = isGrep || verb === 'sed' || verb === 'awk' || verb === 'gawk';   // 첫 비옵션 인자는 패턴/스크립트
      if (isGrep && args.some((a) => a === '-e' || /^--regexp/.test(a))) skipFirst = false;
      let seenFirst = false;
      for (let i = 0; i < args.length; i++) {
        const a = args[i];
        if (a.startsWith('-') && a !== '-') {
          // 인자를 먹는 옵션만 건너뛴다 — grep 의 -n 은 줄번호 표시라 인자가 없다(head/tail 의 -n 은 있다)
          if ((isGrep && /^-[ABCmef]$/.test(a)) || ((verb === 'head' || verb === 'tail') && /^-[nc]$/.test(a))) i++;
          continue;
        }
        if (skipFirst && !seenFirst) { seenFirst = true; continue; }
        if (/[*?[]/.test(a)) continue;                                                     // 글롭은 판단 안 함(통과)
        const fp = expand(a, dir);
        const info = fileLines(fp);
        if (!info || !info.secret.length) continue;
        if (isGrep) {
          const printed = grepPrinted(args, info);
          if (printed && printed.some((t) => isSecret(t))) return msg(fp, info.secret);
          continue;
        }
        const aw = verb === 'awk' || verb === 'gawk' ? awkSecret(args, info) : null;
        const r = rangeFor(verb, args, info.lines.length);
        const hit = aw ? aw : r ? info.secret.filter((n) => n >= r[0] && n <= r[1]) : info.secret;
        if (hit.length) return msg(fp, hit);
      }
    }
  }
  return null;
}

const CONFIG_RE = /^(\.env(\.[\w-]+)?|[\w.-]+\.env|\.dev\.vars|local\.json|credentials(\.json)?|secrets?\.(json|ya?ml|toml|env)|\.netrc|\.pgpass|id_(rsa|ed25519|ecdsa)|[\w.-]+\.pem|go2rtc\.ya?ml)$/i;
const NOT_SECRET_RE = /\.(example|sample|template|dist)$/i;
const SECRETISH_RE = /(pass|pwd|token|secret|api_?key|access_?key|private|auth|cred|jwt|cookie|session)/i;
const PASS_THRU = new Set(['head', 'tail', 'cat', 'less', 'more', 'tr', 'cut', 'sort', 'uniq', 'column', 'nl', 'fold', 'tee', 'sed', 'grep', 'egrep', 'rg', 'awk']);
const SSH_OPT_ARG = new Set(['-i', '-p', '-o', '-l', '-F', '-J', '-L', '-R', '-D', '-b', '-c', '-E', '-e', '-I', '-m', '-O', '-Q', '-S', '-W', '-w', '-B']);

function splitTop(s, seps) {   // 따옴표 밖의 구분자로만 나눈다(seps: 정규식 · 길이 1~2)
  const out = []; let cur = ''; let q = null;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (q) { cur += ch; if (ch === q) q = null; else if (ch === '\\' && q === '"' && i + 1 < s.length) cur += s[++i]; continue; }
    if (ch === "'" || ch === '"') { q = ch; cur += ch; continue; }
    if (ch === '\\' && i + 1 < s.length) { cur += ch + s[++i]; continue; }
    const two = s.slice(i, i + 2);
    if (seps.includes(two)) { out.push(cur); cur = ''; i++; continue; }
    if (seps.includes(ch) && !(ch === '|' && s[i + 1] === '|')) { out.push(cur); cur = ''; continue; }
    cur += ch;
  }
  out.push(cur);
  return out;
}

function remoteVerdict(rcmd) {   // 원격에서 돌 명령 글 → 막을 까닭 글 | null
  rcmd = rcmd.replace(/^\s*(sudo\s+(-\S+\s+)*)?(bash|sh|zsh)\s+-[a-z]*c\s+/, '');   // `sh -c "…"` 껍데기(따옴표는 words 가 이미 벗겼다)
  for (const stmt of splitTop(rcmd, ['&&', '||', ';', '\n'])) {
    const parts = splitTop(stmt, ['|']);
    const sinkWords = words(parts[parts.length - 1].trim());
    const sinkVerb = sinkWords.length ? path.basename(sinkWords[0]) : '';
    if (parts.length > 1 && (COUNT_SINK.has(sinkVerb) || (GREP.has(sinkVerb) && sinkWords.some((w) => /^-[A-Za-z]*[cqlLo]/.test(w))) ||
        (sinkVerb === 'sed' && /s\/[^/]*[=:][^/]*\//.test(parts[parts.length - 1])))) continue;   // 세기만 · 키 이름만 · 값 가림 sed
    const stageVerb = (p) => { let w = words(p.trim()); while (w.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(w[0])) w.shift(); while (w.length && /^(sudo|command|nohup|time)$/.test(w[0])) w.shift(); return w.length ? path.basename(w[0]) : ''; };
    for (let pi = 0; pi < parts.length; pi++) {
      // 뒤에 내용을 처리하는 프로그램(python · node · jq 필터 …)이 받으면 통째로 찍히는 게 아니다 — 그대로 흘려보내는 것(head · tail · cat · tr · cut · sort …)만 이어질 때 판정
      if (parts.slice(pi + 1).some((p) => !PASS_THRU.has(stageVerb(p)))) continue;
      let ws = words(parts[pi].trim());
      while (ws.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(ws[0])) ws.shift();
      while (ws.length && /^(sudo|command|nohup|time)$/.test(ws[0])) ws.shift();
      if (!ws.length) continue;
      const verb = path.basename(ws[0]);
      const { args, toFile } = stripRedirs(ws.slice(1));
      if (toFile && parts.length === 1) continue;
      if ((verb === 'env' || verb === 'printenv') && args.length === 0 && pi === parts.length - 1) return '환경 변수 통째(' + verb + ')';
      const isGrep = GREP.has(verb);
      const isPrint = WHOLE.has(verb) || verb === 'head' || verb === 'tail' || (verb === 'sed' && !args.some((a) => /^-i/.test(a)));
      if (!isGrep && !isPrint) continue;
      if (isGrep && args.some((a) => /^-[A-Za-z]*[cqlLo]/.test(a))) continue;
      if (isGrep) {
        const ei = args.findIndex((a) => a === '-e' || /^--regexp/.test(a));
        const pat = ei >= 0 ? (args[ei].includes('=') ? args[ei].split('=').slice(1).join('=') : args[ei + 1] || '') : (args.find((a) => !a.startsWith('-')) || '');
        if (!SECRETISH_RE.test(pat) && !/^(\.|\.\*|\^|)$/.test(pat)) continue;
      }
      let skipFirst = isGrep || verb === 'sed' || verb === 'awk' || verb === 'gawk';
      if (isGrep && args.some((a) => a === '-e' || /^--regexp/.test(a))) skipFirst = false;
      let seenFirst = false;
      for (let i = 0; i < args.length; i++) {
        const a = args[i];
        if (a.startsWith('-') && a !== '-') { if ((isGrep && /^-[ABCmef]$/.test(a)) || ((verb === 'head' || verb === 'tail') && /^-[nc]$/.test(a))) i++; continue; }
        if (skipFirst && !seenFirst) { seenFirst = true; continue; }
        const bn = path.basename(a);
        if (CONFIG_RE.test(bn) && !NOT_SECRET_RE.test(bn)) return bn + ' 을 ' + verb + ' 로';
      }
    }
  }
  return null;
}

function checkRemote(cmd, depth) {
  if (cmd.includes(MARKER)) return null;
  if ((depth || 0) < 2 && cmd.includes('<<')) {
    // ★줄 단위로 찾는다 — `([^\n]*)<<` 정규식은 긴 한 줄(20만 자)에서 자리마다 줄 끝까지 다시 훑어 19초가 걸렸다(danger-guard-curl 시험이 잡음)
    const lines = cmd.split('\n');
    for (let li = 0; li < lines.length; li++) {
      const at = lines[li].indexOf('<<'); if (at < 0) continue;
      const dm = /^<<-?\s*['"]?(\w+)['"]?/.exec(lines[li].slice(at)); if (!dm) continue;
      let end = li + 1; while (end < lines.length && lines[end].trim() !== dm[1]) end++;
      if (end >= lines.length) continue;
      const head = lines[li].slice(0, at), body = lines.slice(li + 1, end).join('\n');
      li = end;
      const viaSsh = /\bssh\b/.test(head);
      const isScript = viaSsh || />\s*\S+\.(sh|bash|zsh)\b/.test(head) || /(^|[\s;&|])(bash|sh|zsh)(\s+-[sx]+)*\s*$/.test(head.trim());
      if (!isScript) continue;
      const r = checkRemote(body, (depth || 0) + 1);
      if (r) return r;
      if (viaSsh) { const why = remoteVerdict(body); if (why) return msgRemote('ssh 로 넘기는 스크립트', why); }
    }
  }
  const c = cmd.replace(/<<-?\s*['"]?(\w+)['"]?[^\n]*\n[\s\S]*?\n\s*\1\b/g, ' ');
  for (const stmt of splitTop(c, ['&&', '||', ';', '\n'])) {
    const pipe = splitTop(stmt, ['|']);
    let ws = words(pipe[0].trim());
    while (ws.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(ws[0])) ws.shift();
    while (ws.length && /^(sudo|command|nohup|time|env)$/.test(ws[0])) ws.shift();
    if (!ws.length) continue;
    const verb = path.basename(ws[0]);
    let rcmd = null, where = '';
    if (verb === 'ssh') {
      let i = 1;
      for (; i < ws.length; i++) { if (ws[i].startsWith('-')) { if (SSH_OPT_ARG.has(ws[i])) i++; continue; } break; }
      where = ws[i] || ''; rcmd = ws.slice(i + 1).join(' ');
    } else if (verb === 'docker' || verb === 'podman') {
      const sub = ws[1];
      if (sub === 'inspect' && !ws.some((w) => /^(-f|--format)(=|$)/.test(w)) && !(pipe.length === 1 && stripRedirs(ws.slice(1)).toFile)) {   // 파일로 보내는 백업은 화면에 안 나온다
        const rest = pipe.slice(1).join('|');
        const sv = (p) => { const w = words(p.trim()); return w.length ? path.basename(w[0]) : ''; };
        const processed = pipe.slice(1).some((p) => !PASS_THRU.has(sv(p)));   // python · node · jq … 가 받아 처리(해시 · 키 몇 개만)
        if (!processed && !(pipe.length > 1 && /\b(wc|grep\s+-[A-Za-z]*[cqlLo])/.test(rest))) return msgRemote('docker inspect ' + (ws[2] || ''), '설정 · 환경 변수(Env) 통째');
      }
      if (sub === 'exec') {
        let i = 2;
        for (; i < ws.length; i++) { if (ws[i].startsWith('-')) { if (/^(-u|-w|-e|--user|--workdir|--env|--env-file)$/.test(ws[i])) i++; continue; } break; }
        where = 'docker ' + (ws[i] || ''); rcmd = ws.slice(i + 1).join(' ');
      }
    }
    if (!rcmd) continue;
    if (pipe.length > 1) rcmd += ' | ' + pipe.slice(1).join('|');   // 원격 출력을 이 기계에서 받는 파이프(세기 · 가림이면 통과)
    const why = remoteVerdict(rcmd);
    if (why) return msgRemote(where, why);
  }
  return null;
}

function msgRemote(where, why) {
  return '🔒 비밀값 출력 가드: 다른 기계 · 컨테이너(' + where + ') 안의 설정을 통째로 찍으려 해 막았습니다 — ' + why + '(내용을 미리 볼 수 없어 이름으로 판정).\n' +
    '  → 열쇠 이름만: ssh … "grep -o \'^[A-Za-z_]*=\' <파일>"  · JSON 은 열쇠 길 · 길이만 찍는 스크립트로 · 비교는 원격에서 하고 True/False 만\n' +
    '  → 값을 가렸다면(sed -E \'s/(=|: ).*/\\1<가림>/\') 명령 끝에 `# ' + MARKER + '` 를 달면 통과합니다. (11-10 Staff: ssh 로 local.json 을 head 해 서명 키가 기록에 남았다)';
}

function checkRead(ti, cwd) {
  const fp = expand(ti.file_path, cwd);
  const info = fileLines(fp);
  if (!info || !info.secret.length) return null;
  const off = Math.max(1, parseInt(ti.offset, 10) || 1);
  const lim = parseInt(ti.limit, 10) || 2000;
  const hit = info.secret.filter((n) => n >= off && n < off + lim);
  return hit.length ? msg(fp, hit) : null;
}

module.exports = function secretPrintGuard(tool, ti, cwd) {
  try {
    if (tool === 'Read') return checkRead(ti || {}, cwd);
    if (tool === 'Bash' || tool === 'Monitor') { const c = String((ti && ti.command) || ''); return checkBash(c, cwd) || checkRemote(c); }
  } catch (e) { module.exports.lastError = e; }
  return null;
};
module.exports.isSecret = isSecret;
module.exports.checkRemote = checkRemote;
