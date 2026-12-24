// Claude Code PreToolUse guard — BLOCKS a tiny set of catastrophic shell commands (bypass mode has no
// permission prompt). Fail-OPEN: any error / no shell command (Bash · Monitor) / no match -> exit 0 (allow). Only web-terminal cells.
// On block: exit 2 (Claude Code blocks the tool + shows stderr) + best-effort urgent push to the phone.
// Conservative by design — only patterns with ZERO legit use; everything else passes untouched.
if (!process.env.WEBTERM_NOTIFY) process.exit(0);
if (process.env.WEBTERM_GUARD_OFF) process.exit(0);   // 비상 우회(오탐 시 환경변수로 가드 끔)
const fs = require('fs'), path = require('path');
let d = {}; try { d = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { process.exit(0); }
const tool = d.tool_name || '';
const ti = d.tool_input || {};
function guardFault(what, e) {
  if (process.env.KKC_GUARD_NOLOG) return;
  try {
    const LOGF = process.env.HOME + '/.kkc-code/danger-guard-blocks.log';
    const why = what + ' 고장(열린 채 통과): ' + String((e && e.message) || e).replace(/\s+/g, ' ').slice(0, 120);
    let tail = ''; try { const all = fs.readFileSync(LOGF, 'utf8'); tail = all.slice(-8192); } catch (_) {}
    const at = tail.lastIndexOf('\t' + why + '\t');           // 같은 까닭은 한 시간에 한 번만 — 도구 호출마다 쌓이지 않게
    if (at >= 0) { const ls = tail.lastIndexOf('\n', at) + 1; const t = Date.parse(tail.slice(ls, tail.indexOf('\t', ls))); if (t && Date.now() - t < 3600000) return; }
    fs.appendFileSync(LOGF, new Date().toISOString() + '\t' + (process.env.TMUX_PANE || '-') + '\t' + why + '\t-\n', { mode: 0o600 });
  } catch (_) {}
}
try {
  const spg = require('./secret-print-guard.js'); spg.lastError = null;
  const sp = spg(tool, ti, d.cwd || process.cwd());
  if (spg.lastError) guardFault('secret-print-guard', spg.lastError);
  if (sp) { fs.writeSync(2, sp + '\n'); process.exit(2); }
} catch (e) { guardFault('secret-print-guard', e); }

function egoBodies(c) {
  var out = [], m;
  var hd = /(?:^|\n)[^\n]*\bego-browser\b[^\n]*\bnodejs\b[^\n]*?<<-?\s*(['"]?)(\w+)\1([\s\S]*?)\n\2\b/g;
  while ((m = hd.exec(c))) out.push(m[3]);
  var ev = /\bego-browser\b[^\n]*\bnodejs\b\s+(?:-e|--eval)\b([\s\S]*)/.exec(c);
  if (ev) out.push(ev[1]);
  return out;
}
function egoWipeReason(c) {
  if (c.indexOf('ego-browser') < 0) return null;
  var bodies = egoBodies(c);
  for (var i = 0; i < bodies.length; i++) {
    var b = bodies[i];
    var how = ' — 프로필 전체가 지워지고 되돌릴 수 없다(사용자 탭 · 다른 셀과 함께 쓰는 프로필). 이름을 지정한 Network.deleteCookies 나 Storage.clearDataForOrigin 으로';
    if (/\bNetwork\.clearBrowserCookies\b/.test(b)) return 'ego-browser 프로필 전체 쿠키 지우기(Network.clearBrowserCookies)' + how;
    if (/\bNetwork\.clearBrowserCache\b/.test(b)) return 'ego-browser 프로필 전체 캐시 지우기(Network.clearBrowserCache)' + how.replace('Network.deleteCookies 나 Storage.clearDataForOrigin 으로', 'Page.reload({ignoreCache:true}) 나 Storage.clearDataForOrigin 으로');
    var re = /\bStorage\.clearCookies\b([^\n;]{0,240})/g, m;
    while ((m = re.exec(b))) if (!/browserContextId/.test(m[1])) return 'ego-browser 프로필 전체 쿠키 지우기(browserContextId 없는 Storage.clearCookies)' + how;
  }
  return null;
}
var TEXTV = /^(?:e?grep|fgrep|rg|ag|ack|echo|printf|cat|head|tail|wc|less|sort|uniq|cut|tr|cell-send)$/;
// s = 한 단계 {bare: 따옴표 속을 비운 글, sub: 작은따옴표 밖에 명령 치환이 있나}
function textOnly(s) {
  if (s.sub) return false;
  var w = s.bare.replace(/^\s*(?:[({!]\s*|(?:if|then|do|else|elif|while|until|time)\s+)*/, '').replace(/^(?:[A-Za-z_]\w*=\S*\s+)+/, '');
  var m = /^(?:[^\s']*\/)?([\w.-]+)(?=\s|$)/.exec(w), r, re = />>?\s*(&?[^\s|;&>]*)/g;
  if (!m) return false;
  if (!TEXTV.test(m[1]) && !(m[1] === 'git' && /^\S+(?:\s+-[Cc]\s+\S+)*\s+(?:commit|log|grep|show|tag|diff)\b/.test(w))
    && !(m[1] === 'gh' && /^\S+\s+(?:issue|pr|release|search)\b/.test(w))) return false;
  while ((r = re.exec(w))) if (!/^(?:&\d|\/dev\/null|\S*\.(?:md|txt|log|jsonl?|csv|tsv|html?))$/.test(r[1])) return false;
  return true;
}
function blankText(c) {
  // 남은 heredoc 은 셸 · 인터프리터로 가는 코드다. 따옴표 짝을 믿을 수 없다
  if (!/["']/.test(c) || /<</.test(c)) return c;
  var out = '', st = [], cur = { raw: '', bare: '', sub: false }, q = null, i = 0;
  function add(t, inQ) { cur.raw += t; if (!inQ) cur.bare += t; }
  function next() { st.push(cur); cur = { raw: '', bare: '', sub: false }; }
  function flush(sep) {
    next();
    var k = st.length;
    // 뒤에서부터: 파이프 끝까지 글만 다룰 때만
    while (k > 0 && textOnly(st[k - 1])) k--;
    for (var j = 0; j < st.length; j++) out += (j ? '|' : '') + (j >= k ? st[j].bare : st[j].raw);
    out += sep; st = [];
  }
  for (; i < c.length; i++) {
    var ch = c[i], nx = c[i + 1];
    if (q !== "'" && (ch === '`' || ((ch === '$' || ch === '<' || ch === '>') && nx === '('))) cur.sub = true;
    if (ch === '\\' && q !== "'" && nx !== undefined) { add(ch + nx, !!q); i++; continue; }
    if (q) { if (ch === q) { q = null; add(ch); } else add(ch, true); continue; }
    if (ch === '"' || ch === "'") { q = ch; add(ch); continue; }
    // 주석 속 따옴표가 다음 줄을 삼키지 않게
    if (ch === '#' && (i === 0 || /\s/.test(c[i - 1]))) { while (i + 1 < c.length && c[i + 1] !== '\n') i++; continue; }
    if (ch === '\n' || ch === ';') { flush(ch); continue; }
    if ((ch === '&' || ch === '|') && nx === ch) { flush(ch + ch); i++; continue; }
    if (ch === '&' && nx !== '>' && c[i - 1] !== '>') { flush('&'); continue; }
    if (ch === '|') { next(); continue; }
    add(ch);
  }
  // 따옴표 짝이 안 맞는다. 잘못 나눴을 수 있으니 원문으로
  if (q) return c;
  flush('');
  return out;
}
function unquote(s) {
  return s.replace(/\\?["']/g, function (m, at) {
    var a = s[at - 1], b = s[at + m.length];
    return a && b && !/[\s,()\[{:=]/.test(a) && !/[\s,()\]}:]/.test(b) ? '' : ' ';
  });
}
function dangerReason(c) {
  try {
    var ego = egoWipeReason(c);   // heredoc 을 걷기 전 원문에서
    if (ego) return ego;
    c = noHeredocData(c);
    // 메모리 색인 규칙은 보내는 곳(> · tee · cp)을 보므로 원문으로
    var whole = c;
    c = blankText(c);
    var ROOTISH = '(?:\\/|~\\/?|\\$\\{?HOME\\}?\\/?' + (/^\/[\w.\/-]{3,}$/.test(process.env.HOME || '') ? '|' + process.env.HOME.replace(/\/+$/, '').replace(/[.\/-]/g, '\\$&') + '\\/?' : '') + ')';
    var ROOTRM = new RegExp('\\s' + ROOTISH + '(?:\\*|\\.\\*)?(?=[\\s)`]|$)');
    var segs = c.match(/\brm\b[^|;&\n]*/g);
    if (segs) for (var i = 0; i < segs.length; i++) {
      // 따옴표 제거: rm -rf "/" / '$HOME' 우회 차단
      var s = unquote(segs[i]);
      var rec = /(?:\s-\w*r|\s--recursive\b)/.test(s), force = /(?:\s-\w*f|\s--force\b)/.test(s);   // 단축 -rf + 롱플래그
      if (rec && force) {
        if (ROOTRM.test(s + ' ')) return 'rm -rf 루트/홈 삭제';
        if (/\s\.git(\/\*)?(\s|$)/.test(s + ' ')) return 'rm -rf .git (저장소 이력 삭제)';
      }
    }
    if (/:\(\)\s*\{\s*:\s*\|\s*:?\s*&\s*\}\s*;/.test(c)) return 'fork bomb';
    if (/\bmkfs\b/.test(c) || /\bdd\b[^\n]*\bof=\/dev\/(r?disk|sd|hd|nvme)/.test(c)) return '디스크 포맷/덮어쓰기';
    if (/>\s*\/dev\/(r?disk|sd|hd|nvme)\d/.test(c)) return 'raw 디스크 덮어쓰기';
    var gp = /\bgit\s+push\b[^\n|;&]*/.exec(c);   // force와 브랜치 인자의 순서 무관(예: 'git push origin main --force'도 잡음)
    if (gp && (/(?:^|\s)(?:--force(?:-with-lease)?|-\w*f)\b/.test(gp[0]) && /\b(main|master)\b/.test(gp[0]) || /(?:^|\s)\+\S*(?:main|master)\b/.test(gp[0]))) return 'main/master 강제 푸시';   // --force 플래그 + refspec 강제(+main) 둘 다 차단
    if (/\bchmod\s+-R\s+0?777\s+\/(\s|$)/.test(c)) return 'chmod 777 루트';
    if (/\bDROP\s+(DATABASE|SCHEMA)\b/i.test(c)) return 'DB 드롭';
    if (/\bcrontab\s+-r\b/.test(c)) return 'crontab -r (예약작업 전체 삭제)';
    if (/\bdiskutil\b[^\n]*\b(erase|reformat|partitiondisk)/i.test(c)) return 'diskutil 디스크 초기화';
    if (/(?:^|[\s;&|(`])(?:\S*\/)?(?:curl|wget)(?=\s)[^\n]*?(?<!\|)\|(?!\|)\s*(?:(?:\S*\/)?(?:sudo|doas|xargs|env|nohup|exec|command|time)(?:\s+(?:-[\w-]+(?:=\S*)?(?:\s+[^\s|;&()-]\S*)?|[A-Za-z_]\w*=\S*))*\s+)*(?:\S*\/)?(?:sh|bash|zsh|dash|ksh)(?=$|[\s;&|)])/m.test(c)) return '원격 스크립트 파이프 실행(curl|sh)';
    if (/\beval\b[^\n]*\$\(\s*(?:curl|wget)\b/.test(c)) return 'eval 원격 실행';
    if (/\bbase64\b[^\n|]*(?:-d|--decode)[^\n]*\|[^\n]*\b(?:sh|bash|zsh)\b/.test(c)) return 'base64 디코드 파이프 실행';
    if (/\s-delete\b/.test(c) && new RegExp('\\bfind\\b[^\\n]*\\s' + ROOTISH + '\\*?(?=\\s|$)[^\\n]*\\s-delete\\b').test(unquote(c))) return 'find 루트/홈 대량 삭제';
    c = whole;
    // ⛔메모리 인덱스 통째쓰기 — 위 fileReason 과 같은 뿌리(11개 셀 공용 파일).
    //   `>>`(append)와 `tee -a` 는 통과시킨다. 그게 정본 절차다.
    var MEMIDX = /MEMORY(-[A-Z가-힣]+)?\.md/;
    if (MEMIDX.test(c)) {
      try {
        var _re = /(?:>>|\btee\s+(?:-\S+\s+)*-\S*a\S*)\s*["']?([^\s'"|>;&]*MEMORY(?:-[A-Z가-힣]+)?\.md)/g, _m, _sz = 0;
        var _cds = c.match(/(?:^|[;&|(\n])\s*cd\s+["']?[^\s'";&|)]+/g) || [], _hm = process.env.HOME || '';
        var _exp = function (p) { return p.replace(/^~(?=\/|$)/, _hm).replace(/^\$\{?HOME\}?(?=\/|$)/, _hm); };
        var _base = d.cwd || process.cwd();
        _cds.forEach(function (x) { _base = path.resolve(_base, _exp(x.replace(/^[\s\S]*?cd\s+["']?/, ''))); });
        while ((_m = _re.exec(c))) { try { _sz = Math.max(_sz, fs.statSync(path.resolve(_base, _exp(_m[1]))).size); } catch (e) {} }
        if (_sz) {
          if (_sz >= 24600)   // 컷 25,000 에서 한 줄(~400B) 여유. 넘길 수 있는 상태면 미리 막는다
            return '메모리 인덱스가 로드 컷(25,000B)에 닿았다 — 지금 추가하면 **조용히 로드되지 않는다**(현재 ' +
                   _sz + 'B). 먼저 도메인 파일로 내려야 한다. ' +
                   '사용자에게 알리고 kkc-reflect 스킬의 「도메인 파일로 내리기」 절차대로 나눌 것';
        }
      } catch (e) {}
      if (/>\s*[^>\s|]*MEMORY(-[A-Z가-힣]+)?\.md/.test(c.replace(/>>/g, '\u0001')))   // >> 는 먼저 치환해 제외
        return '메모리 인덱스 덮어쓰기(> 리다이렉트). append 는 `>>` 를 쓸 것';
      if (/\btee\b(?![^\n|]*-a)[^\n|]*MEMORY(-[A-Z가-힣]+)?\.md/.test(c))
        return '메모리 인덱스 덮어쓰기(tee). append 는 `tee -a` 를 쓸 것';
      if (/\bsed\b[^\n|]*\s-i\b[^\n|]*MEMORY(-[A-Z가-힣]+)?\.md/.test(c))
        return '메모리 인덱스 제자리 편집(sed -i). 항목 삭제는 사용자 지시로만';
      var IDXEND = /(^|\/)MEMORY(-[A-Z가-힣]+)?\.md$/, IDXCP = '메모리 인덱스 덮어쓰기(cp/mv). 인덱스로 복사해 넣지 말 것 — 추가는 `>>` 로';
      var segs2 = c.split(/[;&|\n]/).filter(function (x) { return /\b(cp|mv)\b/.test(x) && MEMIDX.test(x); });
      for (var si = 0; si < segs2.length; si++) {
        var cm = /^\s*(?:(?:then|do|else|sudo|command|exec|time|nohup|xargs|[({!])\s*)*(?:\S*\/)?(cp|mv)\s/.exec(segs2[si]);
        if (!cm) { if (IDXEND.test(segs2[si].trim().split(/\s+/).pop())) return IDXCP; continue; }
        var toks = segs2[si].slice(cm[0].length - 3).replace(/\s#.*$/, '').replace(/\d?>>?\s*\S+/g, ' ').replace(/["']/g, '').trim().split(/\s+/);
        var dest = (toks[toks.length - 1] || '').replace(/^\$\{?(\w+)\}?(?=\/)/, function (m, v) {
          var a = new RegExp('(?:^|[\\s;&|])' + v + '=["\']?([^\\s;&|"\']+)').exec(c); return a ? a[1] : m; });
        var isCp = cm[1] === 'cp', toIdx = IDXEND.test(dest), par = dest.split('/').slice(-2, -1)[0];
        // 색인 이름 그대로 memory 폴더에 복사해 넣는 것(`cp bak/MEMORY.md …/memory/`)도 덮어쓰기다
        var intoDir = isCp && /(^|\/)memory\/?$/.test(dest) && toks.slice(1, -1).some(function (t) { return MEMIDX.test(t.split('/').pop()) && !/\/memory\//.test(t); });
        var backup = isCp && toIdx && par !== undefined && par !== '' && par !== '.' && par !== 'memory' &&
          (par[0] !== '$' || /\/memory\/MEMORY/.test(toks.slice(1, -1).join(' ')));
        // 목적지가 인덱스 그 자체 = 덮어쓰기
        if ((toIdx && !backup) || intoDir)
          return IDXCP;
      }
      if (/\b(?:python3?|node|perl|ruby)\b/.test(codeOnly(c))) {
        var IDXQ = "/MEMORY(?:-[A-Z가-힣]+)?\\.md['\"]";
        var W = [
          ["open(…,'w')",     new RegExp("\\bopen\\s*\\([^\\n)]*" + IDXQ + "[^\\n)]*,\\s*(?:mode\\s*=\\s*)?['\"](?:w|w\\+|wb|r\\+)['\"]")],
          ["write_text",      new RegExp(IDXQ + "\\s*\\)?[^\\n]*\\.write_(?:text|bytes)\\s*\\(")],
          ["os.replace/shutil 목적지", new RegExp("\\b(?:os\\.(?:replace|rename)|shutil\\.(?:move|copy2?|copyfile))\\s*\\([^\\n)]*,[^\\n)]*" + IDXQ)],
          ["fs.writeFile",    new RegExp("\\.(?:writeFile(?:Sync)?|copyFile(?:Sync)?|rename(?:Sync)?)\\s*\\([^\\n)]*" + IDXQ)],
        ];
        for (var wi = 0; wi < W.length; wi++)
          if (W[wi][1].test(c))
            return '메모리 인덱스 덮어쓰기(인터프리터 ' + W[wi][0] + '). 추가는 open(p,"a") 또는 `>>` 로. ' +
                   '항목 삭제·재구성은 사용자 지시 + 백업 + 해시 대조로만(절차: HARNESS_LOG 2026-09-14)';
        if (/\b(?:os\.(?:replace|rename)|shutil\.move)\s*\(/.test(c) && new RegExp(IDXQ).test(c))
          return '메모리 인덱스를 임시파일→os.replace 로 통째 교체하는 모양. 의도한 재구성이면 사용자 지시 + 백업 + 해시 대조 후 진행(HARNESS_LOG 2026-09-14). 아니면 append 로';
      }
    }   // 루트/홈 자체만(lookahead로 하위 프로젝트 디렉터리 -delete 오탐 제외)
  } catch (e) { return null; }
  return null;
}
function noHeredocData(c) {
  return c.replace(/(^|\n)([^\n]*?)<<-?\s*(['"]?)(\w+)\3([\s\S]*?\n)\4\b/g,
    function (m, nl, head) {
      if (/\b(?:sh|bash|zsh|ksh|dash|python3?|perl|ruby|node|ssh|eval|xargs)\b/.test(head)) return m;
      return nl + head + ' <<HEREDOC ';
    });
}
function noHeredoc(c) { return c.replace(/<<-?\s*['"]?(\w+)['"]?[\s\S]*?\n\1\b/g, ' <<HEREDOC '); }
function codeOnly(c) {
  var out = '', q = null, i = 0;
  c = noHeredoc(c);
  for (; i < c.length; i++) {
    var ch = c[i];
    if (q) { if (ch === q && c[i-1] !== '\\') q = null; continue; }
    if (ch === '"' || ch === "'") { q = ch; continue; }
    if (ch === '#') { while (i < c.length && c[i] !== '\n') i++; continue; }   // 주석
    out += ch;
  }
  return out;
}
function codeKeepShell(c) {   // codeOnly 와 같되 셸 · 인터프리터로 흘러가는 heredoc 본문은 남긴다(실행될 코드다)
  var out = '', q = null, i = 0;
  c = noHeredocData(c);
  for (; i < c.length; i++) {
    var ch = c[i];
    if (q) { if (ch === q && c[i-1] !== '\\') q = null; continue; }
    if (ch === '"' || ch === "'") { q = ch; continue; }
    if (ch === '#') { while (i < c.length && c[i] !== '\n') i++; continue; }
    out += ch;
  }
  return out;
}
function dquoted(c) {   // 큰따옴표 **안**만 — $VAR: 함정은 거기서만 터진다
  var out = [], m, re = /"([^"\\]*(?:\\.[^"\\]*)*)"/g, h = noHeredoc(c);   // ★heredoc 먼저 제거
  while ((m = re.exec(h))) out.push(m[1]);
  return out.join('\n');
}
function zshTrapReason(c) {
  try {
    var code = codeOnly(c);
    var AT = '(?:^|[\\n;&|(]|&&|\\|\\|)\\s*';   // 명령 자리
    var tbin = process.env.DG_TIMEOUT_BIN || '/usr/bin/timeout';
    var hasTimeout = false; try { hasTimeout = require('fs').existsSync(tbin); } catch (e) {}
    if (!hasTimeout && new RegExp(AT + 'timeout\\s').test(code))
      return '이 맥에 `timeout` 이 없다(' + tbin + ' 없음 · macOS 27.2 전 판) — 시작조차 못 하고 그 실패가 조사 대상의 실패로 읽힌다(거짓 빨강).\n     대안: `perl -e \'alarm N; exec @ARGV\' cmd` 또는 백그라운드 + `kill -0`';
    if (new RegExp(AT + 'setsid\\s').test(code))
      return 'macOS 에 `setsid` 가 없다 — 분리 실행이 시작조차 안 되는데 성공으로 보고하게 된다.\n     대안: `python3 ~/.kkc-code/detach-run.py <cmd...>` (이중 fork)';
    var RPX = /(?:^|[\n;&|(]|&&|\|\|)\s*(?:(?:then|do|else|exec|time|command|nohup|sudo)\s+)*(?:\S*\/)?tmux((?:\s+-\S+(?:\s+[^\s;&|-]\S*)?){0,6})\s+respawn-(?:pane|window)\b/g, rm;
    var rcode = codeKeepShell(c), rhit = false;
    while ((rm = RPX.exec(rcode))) {
      var fl = rm[1], lv = /\s-L\s*(\S*)/.exec(fl), sv = /\s-S\s*(\S*)/.exec(fl);
      if ((!lv && !sv) || (lv && (lv[1] === '' || lv[1] === 'claude-web')) || (sv && (sv[1] === '' || /claude-web/.test(sv[1])))) { rhit = true; break; }
    }
    if (rhit)
      return '셀 창에 `tmux respawn-pane` 을 직접 치면 **그 창의 속이 비어 있을 때 tmux 가 통째로 죽어 전 셀이 꺼진다**(tmux 3.7c 결함 · 2026-12-15 사고).\n     대안: 보기 `python3 ~/.kkc-code/cell-heal.py` · 빈 창 되살리기 `… cell-heal.py heal` · 산 창 다시 띄우기 `… cell-heal.py respawn <창> <폴더> <명령>`';
    var dq = dquoted(c);
    var mv = /\$([A-Za-z_]\w*):[A-Za-z]/.exec(dq);   // ⚠️중괄호 형태 ${V}: 는 안전하므로 제외
    if (mv)
      return 'zsh 가 `$' + mv[1] + ':` 뒤를 파라미터 수정자로 읽어 **문자열을 조용히 먹는다**(오류 없이 그럴듯한 값이 나온다).\n     고침: `${' + mv[1] + '}` 로 감쌀 것';
    if (/node\s+--check\s+<\(/.test(code))
      return '`node --check <(…)` 는 **빈 입력도 통과**시킨다 — 검사한 줄이 0줄이어도 ✅ 가 나온다.\n     고침: 파일로 추출해 검사하고 그 파일이 비지 않았는지 확인할 것';
    if (/until\s+!\s*pgrep\s+-q?f/.test(code))
      return '대기 셸의 명령줄에 그 패턴이 들어 있어 **pgrep 이 자기 자신을 잡는다** — 대상이 끝나도 영원히 돈다.\n     고침: 시작할 때 pid 를 잡아 `kill -0 <pid>` 로 보거나, 산출물에서 완료 표식을 볼 것';
    // 🪤 zsh 단어분리: 플래그를 담은 변수를 따옴표 없이 쓰면 **통째로 한 인자**가 된다(bash 와 다르다).
    //   ⛔전부는 못 잡는다 — 값이 평범한 낱말이면 판정 불가다. **플래그(-x)를 담은 경우**만 노린다.
    //   실측으로 범위를 좁혔다(이 세션 실제 명령 4,016개): "여러 낱말+슬래시"로 보면 macOS 경로
    //   (`…/Library/Application Support/…`)가 대거 걸려 오탐 17건 → 플래그 기준으로 **2건, 둘 다 진짜**.
    var hd = noHeredoc(c);   // heredoc 본문은 **다른 셸의 스크립트**다(bash 는 단어분리를 한다)
    var am, are = /(?:^|[\n;&|]|\bfor\s+)\s*([A-Za-z_]\w*)\s*(?:=|(?<=\s)in\s+)(["'])([\s\S]*?)\2/g;
    while ((am = are.exec(hd))) {
      var vn = am[1], vv = am[3];
      if (/\$\(|`/.test(vv)) continue;                       // 명령치환 결과는 플래그 목록이 아니다
      var wsx = vv.split(/\s+/).filter(Boolean);
      if (wsx.length < 2 || !wsx.some(function (w) { return w[0] === '-' && w.length > 1; })) continue;
      // 따옴표 밖에서 맨 $VAR 로 쓰는가 (${=VAR}·"$VAR"·${VAR} 은 안전하거나 의도적)
      var bare = '', bq = null;
      for (var bi = 0; bi < hd.length; bi++) {
        var bc = hd[bi];
        if (bq) { if (bc === bq && hd[bi-1] !== '\\') bq = null; bare += '\\0'; continue; }
        if (bc === '"' || bc === "'") { bq = bc; bare += '\\0'; continue; }
        bare += bc;
      }
      if (new RegExp('\\$' + vn + '(?![\\w{])').test(bare))
        return 'zsh 는 `$' + vn + '` 를 단어분리하지 않아 **플래그가 통째로 한 인자**가 된다(bash 와 다른 지점).\n     고침: `${=' + vn + '}` 로 강제 분리하거나 플래그를 인라인으로 쓸 것';
    }
  } catch (e) { return null; }
  return null;
}

// 비-Bash 파괴: Write/Edit가 민감 경로를 건드리면 차단(인젝션→Edit로 authorized_keys/설정 변조 우회 차단). 정상 dev 작업엔 거의 안 닿음.
function fileReason(fp) {
  try {
    if (!fp) return null;
    var home = (process.env.HOME || '').replace(/\/+$/, '');
    var p = (fp.indexOf('~') === 0 && home) ? home + fp.slice(1) : fp;
    if (home && (p === home + '/.ssh' || p.indexOf(home + '/.ssh/') === 0)) return '~/.ssh 변조(키/authorized_keys)';
    if (/\/\.ssh\/(authorized_keys|id_|config)/.test(p)) return '~/.ssh 자격 변조';
    if (p.indexOf('/Library/LaunchAgents/') >= 0 || p.indexOf('/Library/LaunchDaemons/') >= 0) return 'LaunchAgent 변조(영속 백도어)';
    if (/\/\.claude(\.json|\/settings(\.local)?\.json)$/.test(p)) return 'Claude 설정 변조(훅/권한 무력화)';
    if (/\/cc-profiles\/[^\/]+\/(settings(\.local)?\.json|\.claude\.json)$/.test(p)) return 'Claude 계정 프로필 설정 변조(훅/권한 무력화)';
    if (/\/\.(zshrc|zprofile|zshenv|bashrc|bash_profile|profile)$/.test(p)) return '셸 시작파일 변조(영속 실행)';
    if (/(webterm-(auth|xauth)-secret|webterm-passkey\.json|webterm-allow-register|push-token|\.clipsync-secret)$/.test(p)) return '인증 시크릿 변조';
    if (/^\/etc(\/|$)/.test(p)) return '시스템 설정(/etc) 변조';
    if (/\/memory\/MEMORY(-[A-Z가-힣]+)?\.md$/.test(p))
      return '메모리 인덱스 통째쓰기(11개 셀 공용 — 남의 줄이 사라진다). 셸 append 로: printf \'%s\\n\' \'- [제목](파일.md) — 훅\' >> 그파일';
  } catch (e) { return null; }
  return null;
}

let reason = null, cmd = '';
if (tool === 'Bash' || tool === 'Monitor') {
  cmd = String(ti.command || '');
  if (cmd) reason = dangerReason(cmd) || zshTrapReason(cmd);   // 파괴 동작 먼저, 그다음 zsh·macOS 함정
} else if (tool === 'Write' || tool === 'Edit' || tool === 'MultiEdit' || tool === 'NotebookEdit') {
  var fp = String(ti.file_path || ti.notebook_path || '');
  cmd = tool + ' ' + fp;
  reason = fileReason(fp);
}
if (!reason) process.exit(0);   // safe → allow (가드 대상 아님 / 무매치)

if (!process.env.KKC_GUARD_NOLOG) try {
  const LOGF = process.env.HOME + '/.kkc-code/danger-guard-blocks.log';
  try { if (fs.statSync(LOGF).size > 262144) { const s = fs.readFileSync(LOGF, 'utf8'); const c = s.indexOf('\n', s.length >> 1); fs.writeFileSync(LOGF, c >= 0 ? s.slice(c + 1) : ''); } } catch (e) {}
  const line = new Date().toISOString() + '\t' + (process.env.TMUX_PANE || '-') + '\t' + reason.replace(/\s+/g, ' ').slice(0, 160)
    + '\t' + cmd.replace(/\s+/g, ' ').replace(/[A-Za-z0-9_\-]{24,}/g, '…').slice(0, 160) + '\n';
  fs.appendFileSync(LOGF, line, { mode: 0o600 });
} catch (e) {}
try { fs.writeSync(2, '⛔ KKC CODE 안전가드: ' + reason + ' — 차단됨. 정말 필요하면 터미널에 직접 입력하세요.\n명령: ' + cmd.slice(0, 200)); } catch (e) {}
process.exit(2);
