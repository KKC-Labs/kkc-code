#!/usr/bin/env node
'use strict';
const fs = require('fs');

if (process.env.WEBTERM_PBHINT_OFF) process.exit(0);
if (!process.env.WEBTERM_NOTIFY) process.exit(0);   // 공개판: KKC CODE 셀에서만(허브 밖에서 쓰는 Claude Code 세션에 한국어 힌트를 붙이지 않는다)

let d = {};
try { d = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { process.exit(0); }
if (!['Bash', 'Monitor'].includes(d.tool_name || '')) process.exit(0);
const cmd = (d.tool_input && d.tool_input.command) || '';
if (!cmd) process.exit(0);

const HOME = process.env.HOME || '';
const KCODE = [HOME + '/dev/kkc-code', HOME + '/kkc-code']
  .find(p => { try { return fs.existsSync(p + '/PLAYBOOK.md'); } catch (e) { return false; } }) || '';
const cwd = String(d.cwd || process.cwd());
const inKCODE = !!KCODE && (cwd === KCODE || cwd.startsWith(KCODE + '/') || /kkc-code|webterm|webhub|\bttyd\b/.test(cmd));

// kkc-code 운영 규칙 → 그 레포 PB 번호. all=어느 레포에서나 맞는 것.
const RULES = [];   // 공개판: 이 표는 KKC CODE 레포 자체 플레이북 번호라 비운다(아래 셸 함정 한 줄 힌트는 어느 레포에나 붙는다)

// 공통 교훈의 「결과를 잘못 읽게 만드는」 함정 — 원문은 ~/.claude/RULEBOOK.md 그 절에 있다.
const TRAPS = [
  { k: 'rc-subst', re: /\$\?[^\n;|&]*\$\(|\$\([^\n]*\)[^\n;|&]*\$\?/,
    t: '같은 줄의 `$(…)` 가 먼저 돌아 `$?` 를 덮는다 — 종료코드는 `rc=$?` 로 먼저 잡고 출력할 것(교훈 「종료코드 측정」)' },
  { k: 'ssh-n-heredoc', re: /\bssh\b[^\n]*\s-n\b[^\n]*<</,
    t: '`ssh -n` 에 heredoc 을 넘기면 입력이 /dev/null 로 바뀌어 원격은 빈 입력으로 rc=0 을 낸다(거짓 초록) — 스크립트를 scp 한 뒤 `ssh -n <host> zsh /tmp/x.sh`(교훈 「쉘·도구」)' },
  { k: 'rsync-gnu', re: /\brsync\b[^\n]*--(info|outbuf|mkpath)\b/,
    t: 'macOS 기본 rsync(openrsync)는 `--info`·`--outbuf`·`--mkpath` 를 모른다 — 그 호출만 조용히 죽는다 · GNU 가 필요하면 `/opt/homebrew/bin/rsync`(교훈 「macOS 기본 rsync」)' },
  { k: 'bsd-sed', re: /(^|[\s;|&(])sed\s+(?![^\n|;]*\s-[a-zA-Z]*E)[^\n|;]*'[^'\n]*\\[+?|][^'\n]*'/,
    t: 'macOS sed 기본(BRE)은 `\\+`·`\\?`·`\\|` 를 모른다 — 치환이 조용히 0건이 된다 · `sed -E` 로(교훈 「macOS 기본 rsync」 같은 부류)' },
  { k: 'zsh-equals', re: /(?:\bzsh\s+(?:-\w+\s+)*(?:-c\b|\S+\.z?sh\b)|\bssh\s)[^\n]*?(^|[;&|'"(]\s*)echo\s+=/m,
    t: 'zsh 는 `=` 로 시작하는 낱말을 명령 경로로 바꾼다 — `zsh -c` · zsh 스크립트 · ssh 너머에서 `echo ===` 는 실패하고 `;` 뒤 명령까지 안 돈다 · `echo "---"` 로(교훈 「쉘·도구」 · Bash 도구 명령줄은 2.1.328 부터 괜찮음)' },
  { k: 'zsh-split', re: /\benv\s+\$[A-Za-z_]|\bset\s+--\s+\$[A-Za-z_]/,
    t: 'zsh 는 따옴표 없는 `$VAR` 를 단어로 안 나눈다 — `env $VARS`·`set -- $p` 는 통째로 한 인자라 오류 없이 반만 먹는다 · `${=VAR}` 로(교훈 「쉘·도구」)' },
  { k: 'git-push-quiet', re: /\bgit\s+push\b[^\n]*\s-q\b[^\n]*2>\s*\/dev\/null/,
    t: '`git push -q … 2>/dev/null` 은 원격 거절도 삼킨다 — 푸시 뒤 `git ls-remote origin refs/heads/<브랜치>` 를 로컬 HEAD 와 대조(교훈 「원격 명령의 PATH」)' },
];

// 세션당 한 번 — 이미 보낸 키
const sid = String(d.session_id || '');
const markF = /^[A-Za-z0-9_-]{8,80}$/.test(sid) ? HOME + '/.claude/work-status/.pbhint-' + sid : '';
let seen = new Set();
if (markF) { try { fs.readFileSync(markF, 'utf8').split('\n').forEach(k => k && seen.add(k)); } catch (e) {} }
const fresh = [];

const pbs = new Set();
for (const r of RULES) { if ((r.all || inKCODE) && r.re.test(cmd)) r.pb.forEach(p => pbs.add(p)); }
const pbLines = [];
if (pbs.size && KCODE) {
  let lines = [];
  for (const f of ['PLAYBOOK.md', 'PLAYBOOK-REF.md']) {
    try { lines = lines.concat(fs.readFileSync(KCODE + '/' + f, 'utf8').split('\n')); } catch (e) {}
  }
  for (const pb of pbs) {
    if (seen.has(pb)) continue;
    const line = lines.find(l => l.startsWith('- [' + pb + ']'));
    if (!line) continue;
    const body = line.replace(/^- \[[^\]]+\]\s*\([^)]*\)\s*/, '').split(' — ')[0];   // '(helpful..) 본문 — 근거' 에서 본문 앞부분
    pbLines.push('  ' + pb + ': ' + body.slice(0, 160));
    fresh.push(pb);
  }
}
const trapLines = [];
for (const t of TRAPS) {
  if (seen.has(t.k) || !t.re.test(cmd)) continue;
  trapLines.push('  ' + t.t); fresh.push(t.k);
}
if (!pbLines.length && !trapLines.length) process.exit(0);

const parts = [];
if (pbLines.length) parts.push('📖 kkc-code PLAYBOOK 관련 함정(이 명령 직전 확인):\n' + pbLines.join('\n'));
if (trapLines.length) parts.push('⚠️ 결과를 잘못 읽게 만드는 셸 함정:\n' + trapLines.join('\n'));
if (markF) { try { fs.appendFileSync(markF, fresh.join('\n') + '\n'); } catch (e) {} }
try {
  process.stdout.write(JSON.stringify({ hookSpecificOutput: { hookEventName: 'PreToolUse', additionalContext: parts.join('\n') } }));
} catch (e) {}
process.exit(0);   // ★항상 통과 — 정보 전달만, 절대 차단 안 함
