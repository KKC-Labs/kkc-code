'use strict';
const fs = require('fs');
const path = require('path');
const os = require('os');

const KINDS = [                                                       // 허브 IMGX·VIDX·AUDX 와 같게 — 밖의 확장자는 옮겨도 안 뜬다
  ['그림', 'png|jpe?g|gif|webp|heic|heif|bmp'],
  ['영상', 'mp4|m4v|mov|webm'],
  ['소리', 'mp3|m4a|aac|wav|ogg|oga|opus|flac|aiff?'],
];
const KIND_RE = KINDS.map(k => [k[0], new RegExp('\\.(?:' + k[1] + ')$', 'i')]);
const TOKEN_RE = new RegExp('[^\\s<>"\'`()\\[\\]{}|,;*]+\\.(?:' + KINDS.map(k => k[1]).join('|') + ')(?![A-Za-z0-9])', 'gi');
const PASTE_ENV = (process.env.WT_PASTE_DIR || '').replace(/\/+$/, '');
const ROOTS = ['webterm-shots', 'webterm-paste', 'Desktop', 'Downloads', 'Documents', 'gdrive', 'dev', '.claude/research-out'];
// 숨김 경로·비밀 이름을 막는 두 폴더(허브 서버 _SECRET_LOCS · _SECRET_NAME 과 같게 — 서버를 바꾸면 여기도)
const GUARDED = { 'dev': 1, '.claude/research-out': 1 };
const OK_DOT = new Set(['.audit']);
const SECRET_NAME = /(^|[._-])(env|envrc|secrets?|credentials?|creds|tokens?|passwords?|passwd|passkeys?|apikeys?|api[_-]keys?|private)([._-]|$)|\.(pem|key|p12|pfx|keychain|keychain-db|kdbx|jks|keystore|der|cer|crt|asc|gpg|ovpn)$|^id_(rsa|dsa|ecdsa|ed25519)|^\.?dev\.vars$|^\.?npmrc$|^\.?netrc$/i;
function guardedBlocked(p, dir) {   // 그 폴더 아래 경로 조각 중 점으로 시작하거나 비밀 이름 꼴이 있으면 허브가 404 를 준다
  try { const rd = fs.realpathSync(dir), rp = fs.realpathSync(p); return rp.slice(rd.length + 1).split('/').some(x => (x[0] === '.' && !OK_DOT.has(x)) || SECRET_NAME.test(x)); }
  catch (e) { return true; }
}
const TMP_RE = /^(?:\/private)?\/(?:tmp|var\/folders)(?:\/|$)/;
const FRESH_MS = 12 * 3600 * 1000;
const MAX_TAIL = 4 * 1024 * 1024;
const MAX_LIST = 8;

function turnText(tp) {
  const fd = fs.openSync(tp, 'r');
  let buf;
  try { const sz = fs.fstatSync(fd).size, n = Math.min(sz, MAX_TAIL); buf = Buffer.alloc(n); fs.readSync(fd, buf, 0, n, sz - n); }
  finally { fs.closeSync(fd); }
  const lines = buf.toString('utf8').split('\n'), parts = [];
  for (let i = lines.length - 1; i >= 0; i--) {
    let o; try { o = JSON.parse(lines[i]); } catch (e) { continue; }
    const m = o.message || {};
    if (o.type === 'user' || m.role === 'user') {
      if (o.isMeta) continue;
      const c = m.content;
      if (typeof c === 'string') break;
      if (Array.isArray(c) && !c.some(b => b && b.type === 'tool_result') && c.some(b => b && b.type === 'text')) break;
      continue;
    }
    if ((o.type === 'assistant' || m.role === 'assistant') && Array.isArray(m.content))
      for (let j = m.content.length - 1; j >= 0; j--) { const b = m.content[j]; if (b && b.type === 'text' && b.text) parts.push(b.text); }
  }
  return parts.reverse().join('\n');
}

function under(p, dir) {   // 허브 서버(_subpath)처럼 realpath 로 본다 — 밖을 가리키는 심링크는 안 뜬다
  try { const rd = fs.realpathSync(dir), rp = fs.realpathSync(p); return rp.indexOf(rd + '/') === 0; } catch (e) { return false; }
}

// 글 속 그림·영상·소리 경로 가운데 **허브가 못 띄우는 것**만 돌려준다. opts: {home, cwd, paneCwd, now, ignoreAge}
function scan(text, opts) {
  const home = String(opts.home || '').replace(/\/+$/, ''), pane = String(opts.paneCwd || ''), now = opts.now || Date.now();
  const bases = [opts.cwd, pane].filter(Boolean);
  const bad = [], seenAbs = {}, shown = {};
  const src = String(text || '');
  let m; TOKEN_RE.lastIndex = 0;
  while ((m = TOKEN_RE.exec(src))) {
    const raw = m[0], pre = m.index > 0 ? src[m.index - 1] : '';
    let t = raw.replace(/^[^\/~]*?[=:：]+/, '').replace(/^\/{2,}/, '/');   // 「경로=」「file://」 같은 앞머리를 떼고 가리키는 파일을 찾는다
    const k = t.search(/\/Users\/|~\//); if (k > 0) t = t.slice(k);          // 「그림은/Users/…」처럼 글자에 붙은 절대경로
    const glued = t !== raw || !(pre === '' || /[\s(\[`"'*|]/.test(pre));
    let abs = '', form = false;
    if (t.indexOf('~/') === 0) { abs = home + t.slice(1); form = true; }
    else if (t[0] === '/') { abs = t; form = /^\/Users\/[A-Za-z0-9._-]+\//.test(t) || (!!home && t.indexOf(home + '/') === 0); }
    else if (t.indexOf('/') > 0) {                                        // 상대경로 — 허브는 경로로 알아보지 못한다
      for (const b of bases) { const q = path.resolve(b, t); if (fs.existsSync(q)) { abs = q; break; } }
      if (!abs) continue;
    } else continue;                                                      // 파일 이름만 — 무엇을 가리키는지 모른다
    abs = path.normalize(abs);
    let st; try { st = fs.statSync(abs); } catch (e) { continue; }
    if (!st.isFile() || (!opts.ignoreAge && now - st.mtimeMs > FRESH_MS)) continue;
    const cellDir = pane && pane !== '/' && pane !== home ? pane : '';   // 허브는 `/`·홈인 셀 폴더를 열지 않는다
    let inRoot = false, hid = false;
    if (form && t.indexOf('..') < 0) {                                    // 허브 chFileUrl: 「..」이 있거나 점으로 시작하는 이름은 안 연다
      // 허브와 같은 순서: 셀 폴더 아래면 셀 폴더로 본다(숨김 폴더 .audit/ 도 뜬다) · 아니면 허용 폴더 — dev·research-out 은 숨김 경로·비밀 이름을 뺀다
      const inCell = !!(cellDir && abs.indexOf(cellDir + '/') === 0 && under(abs, cellDir));
      const inList = ROOTS.some(r => { const d = home + '/' + r; if (!(abs.indexOf(d + '/') === 0 && under(abs, d))) return false;
        if (GUARDED[r] && guardedBlocked(abs, d)) { hid = true; return false; } return true; })
        || (PASTE_ENV && abs.indexOf(PASTE_ENV + '/') === 0 && under(abs, PASTE_ENV));
      inRoot = path.basename(abs)[0] !== '.' && (inCell || inList);
    }
    if (inRoot && !glued) { shown[path.basename(abs)] = 1; continue; }
    if (seenAbs[abs]) continue; seenAbs[abs] = 1;
    const rel = t[0] !== '/' && t.indexOf('~/') !== 0;
    let why;
    if (inRoot && glued) why = '앞에 글자가 붙어 허브가 경로로 못 알아본다 — 경로 앞에 공백을 두고 적으면 뜬다';
    else if (TMP_RE.test(abs)) why = rel ? '임시 폴더(상대경로)' : '임시 폴더';
    else if (rel && cellDir && abs.indexOf(cellDir + '/') === 0) why = '상대경로 — 절대경로 ' + abs + ' 로 적으면 뜬다';
    else if (hid) why = '코드·보고서 폴더의 숨김 폴더나 비밀 이름 꼴 경로(.으로 시작 · token·secret·key 등) — 허브가 안 내준다';
    else why = rel ? '상대경로 · 허용 폴더 밖' : '허용 폴더 밖';
    bad.push({ text: glued ? raw : t, abs: abs, why: why });
  }
  return bad.filter(b => !shown[path.basename(b.abs)]);   // 같은 파일을 보이는 자리로 함께 적었으면 이미 고친 것이다
}

function kindOf(p) { for (const k of KIND_RE) if (k[1].test(p)) return k[0]; return '파일'; }

function paneCwd() {
  if (process.env.REPLYIMG_PANE_CWD != null) return process.env.REPLYIMG_PANE_CWD;   // 시험용(tmux 밖에서 셀 폴더를 흉내)
  if (!process.env.TMUX_PANE) return '';
  try {
    let tmux = '/opt/homebrew/bin/tmux'; if (!fs.existsSync(tmux)) tmux = 'tmux';
    return require('child_process').execFileSync(tmux, ['-L', 'claude-web', 'display-message', '-p', '-t', process.env.TMUX_PANE,
      '#{pane_current_path}'], { timeout: 1500, stdio: ['ignore', 'pipe', 'ignore'] }).toString().trim();
  } catch (e) { return ''; }
}

module.exports = function replyImageCheck(d) {
  try {
    const tp = d && d.transcript_path;
    const last = d && typeof d.last_assistant_message === 'string' ? d.last_assistant_message : '';
    const hasTp = !!tp && fs.existsSync(tp);
    if (!last && !hasTp) return null;
    const pane = paneCwd();
    if (!pane) return null;                                               // 셀 폴더를 모르면 판정하지 않는다
    const home = (process.env.HOME || os.homedir()).replace(/\/+$/, '');
    let text = last;
    if (hasTp) { try { text = turnText(tp) + '\n' + last; } catch (e) {} }   // 겹쳐도 된다 — 경로는 scan 이 한 번만 센다
    const bad = scan(text, { home: home, cwd: d.cwd || '', paneCwd: pane });
    if (!bad.length) return null;
    const memo = path.join(os.tmpdir(), 'kkc-replyimg-' + String(d.session_id || 'nosid').replace(/[^\w-]/g, '_') + '.json');
    let told = []; try { told = JSON.parse(fs.readFileSync(memo, 'utf8')); } catch (e) {}
    const fresh = bad.filter(b => told.indexOf(b.abs) < 0);
    if (!fresh.length) return null;                                       // 이미 한 번 알린 것 — 두 번 막지 않는다
    try { fs.writeFileSync(memo, JSON.stringify(told.concat(fresh.map(b => b.abs)).slice(-200))); } catch (e) {}
    const list = fresh.slice(0, MAX_LIST).map(b => '  - ' + b.text + '  ← ' + b.why).join('\n') +
      (fresh.length > MAX_LIST ? '\n  - …외 ' + (fresh.length - MAX_LIST) + '개' : '');
    const cnt = {}; fresh.forEach(b => { const k = kindOf(b.abs); cnt[k] = (cnt[k] || 0) + 1; });
    const label = KINDS.map(k => k[0]).concat(['파일']).filter(k => cnt[k]).map(k => k + ' ' + cnt[k] + '개').join('·');
    return '📸 방금 답장에 적은 ' + label + '가 사용자 KKC CODE 화면에 **안 뜬다**.\n' +
      '   대화 보기는 ~/webterm-shots · ~/webterm-paste · 바탕화면 · 다운로드 · 문서 · ~/gdrive · ~/dev · ~/.claude/research-out · 셀 작업폴더 아래를 ' +
      '`/Users/…`·`~/…` 절대경로로 적은 것만 띄운다(그림·영상·소리 모두 같다).\n' + list + '\n' +
      '고침: 보여 드릴 것이면 mkdir -p ~/webterm-shots/<주제> && cp <파일들> ~/webterm-shots/<주제>/ 한 뒤 새 절대경로를 파일마다 한 줄씩 다시 알릴 것.\n' +
      '      납품 원본은 그 자리에 두고 사본만 옮긴다. 다음부터는 처음부터 ~/webterm-shots/<주제>/ 에 둘 것. 보여 드릴 게 아니었으면 그렇다고 한 줄만 답하면 된다.';
  } catch (e) { return null; }
};
module.exports.scan = scan;
module.exports.turnText = turnText;
module.exports.KINDS = KINDS;   // 시험이 허브 IMGX·VIDX·AUDX·FROOTS 와 대조한다
module.exports.ROOTS = ROOTS;
