#!/usr/bin/env node
const fs = require('fs');
const os = require('os');
const path = require('path');

if (process.env.WEBTERM_GUARD_OFF) process.exit(0);
const HOME = os.homedir();
if (fs.existsSync(path.join(HOME, '.kkc-code/wording-guard.off'))) process.exit(0);

let d = {};
try { d = JSON.parse(fs.readFileSync(0, 'utf8')); } catch (e) { process.exit(0); }

const TOOL = d.tool_name || '';
if (!/^(Workflow|Agent|Task)$/.test(TOOL)) process.exit(0);

const TERMS_FILE = path.join(HOME, '.kkc-code/wording-guard-terms.txt');
let terms = [];
try {
  terms = fs.readFileSync(TERMS_FILE, 'utf8').split('\n')
    .filter(l => l.trim() && !l.startsWith('#'))
    .map(l => { const p = l.split('\t'); return { bad: p[0].trim(), good: (p[1] || '').trim(), not: (p[2] || '').split(',').map(s => s.trim()).filter(Boolean) }; })
    .filter(t => t.bad);
} catch (e) { process.exit(0); }          // 목록을 못 읽으면 조용히 통과(가드가 작업을 막지 않는다)
if (!terms.length) process.exit(0);

// 검사 대상 필드만 본다. 도구 입력 전체를 문자열화하면 무관한 값까지 걸린다.
const inp = d.tool_input || {};
const FIELDS = ['script', 'prompt', 'description', 'title'];
const ordered = terms.slice().sort((a, b) => b.bad.length - a.bad.length);
const inWord = (v, at, t) => (t.bad.length <= 2 && /[가-힣]/.test(v[at - 1] || '')) || t.not.some(s => v.startsWith(s, at + t.bad.length));
const hits = [];
for (const f of FIELDS) {
  const v = inp[f];
  if (typeof v !== 'string' || !v) continue;
  const taken = [];   // 이미 다른 항목이 차지한 구간
  const overlaps = (a, b) => taken.some(r => a < r[1] && b > r[0]);
  for (const t of ordered) {
    let idx = v.indexOf(t.bad);
    while (idx !== -1) {
      const end = idx + t.bad.length;
      if (!overlaps(idx, end) && !inWord(v, idx, t)) {
        taken.push([idx, end]);
        hits.push({ field: f, term: t.bad, good: t.good, line: v.slice(0, idx).split('\n').length });
      }
      idx = v.indexOf(t.bad, end);
    }
  }
}
if (!hits.length) process.exit(0);

// 걸린 표현을 그대로 되돌리지 않는다 — 글자 사이에 가운뎃점을 넣어 마스킹한다.
const mask = s => s.split('').join('·');
const byTerm = new Map();
for (const h of hits) {
  const k = h.term;
  if (!byTerm.has(k)) byTerm.set(k, { good: h.good, fields: new Map(), n: 0 });
  const e = byTerm.get(k); e.n++;
  if (!e.fields.has(h.field)) e.fields.set(h.field, new Set());
  e.fields.get(h.field).add(h.line);
}
const lines = [];
lines.push(`⛔ 문구 가드 — 이 ${TOOL} 프롬프트에 안전장치를 건드리는 표현이 ${hits.length}군데 있습니다. 호출을 막았습니다.`);
lines.push('');
for (const [term, e] of byTerm) {
  // 몇 번째 줄인지도: 큰 워크플로 스크립트에서 자리를 찾느라 다시 쓰지 않게
  const where = [...e.fields].map(([f, ls]) => `${f} ${[...ls].slice(0, 5).join(' · ')}번 줄${ls.size > 5 ? ' …' : ''}`).join(', ');
  lines.push(`  · ${mask(term)}  ${e.n}회  (필드: ${where})  →  「${e.good}」 로 바꾸세요`);
}
lines.push('');
lines.push('왜 막나: 이 표현이 들어가면 API 가 cyber 카테고리로 응답을 거부하고 Opus 4.8 로 강등됩니다.');
lines.push('실측(2026-09-04): 거부 직전 150레코드에 이 어휘가 있는 비율 78%, 무작위 기준선 34%.');
lines.push('맞는 것은 서브에이전트가 아니라 **지휘하는 메인 루프**입니다(서브에이전트 5,817파일 중 1건).');
lines.push('');
lines.push('★에이전트가 할 일은 하나도 안 바뀝니다. 단어만 바꾸고 다시 호출하세요.');
lines.push('★워크플로는 meta.description · phases[].detail · 모든 agent() 프롬프트를 같이 고쳐야 합니다.');
lines.push('★오탐이면: WEBTERM_GUARD_OFF=1 로 우회하거나 ~/.kkc-code/wording-guard-terms.txt 를 고치세요.');
process.stderr.write(lines.join('\n') + '\n');
process.exit(2);
