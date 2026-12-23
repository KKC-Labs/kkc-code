
const digits = (s) => s.replace(/\D/g, "");
function luhn(d) {
  let sum = 0, alt = false;
  for (let i = d.length - 1; i >= 0; i--) { let n = d.charCodeAt(i) - 48; if (alt) { n *= 2; if (n > 9) n -= 9; } sum += n; alt = !alt; }
  return sum % 10 === 0;
}
function validYmd(yy, mm, dd) {
  const m = Number(mm), d = Number(dd);
  return m >= 1 && m <= 12 && d >= 1 && d <= 31 && /^\d{2}$/.test(yy);
}

const RRN = /(?<![\d-])(\d{2})(\d{2})(\d{2})\s?-\s?([1-8])\d{6}(?![\d-])/g;                     // 주민 · 외국인 등록번호(앞 6자리가 날짜 · 뒤 첫 자리 1~8)
const CARD = /(?<![\d-])(?:\d{4}[ -]?){3}\d{4}(?![\d-])|(?<![\d-])\d{4}[ -]?\d{6}[ -]?\d{5}(?![\d-])/g;   // 16자리(4-4-4-4) · 15자리(4-6-5) — 룬 검사를 통과할 때만
const ACCT_GROUPS = /(?<![\d.-])\d{2,6}(?:-\d{2,8}){2,3}(?![\d.-])/g;                                   // 숫자 묶음 셋 이상을 하이픈으로
const ACCT_KEY = /(계좌|입금|송금|이체|은행|뱅크|account)[^\n\d]{0,12}((?:\d[ -]?){9,15}\d)/gi;            // 「계좌 …」 바로 뒤 10~16자리
const PASSWORD = /(비밀\s?번호|비번|패스워드|암호|password|passwd|pwd|\bpw)\s*(?:[:=]|은|는|이|가|=>|->)?\s*([^\s가-힣,.()]{4,64})/gi;
const TOKENS = [
  ["열쇠", /\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}/g],
  ["열쇠", /\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}/g],
  ["열쇠", /\bxox[abpr]-[A-Za-z0-9-]{10,}/g],
  ["열쇠", /\bAKIA[0-9A-Z]{16}\b/g],
  ["열쇠", /\bAIza[0-9A-Za-z_-]{35}\b/g],
  ["열쇠", /\bka[ap]_[0-9a-f]{48}\b/g],
  ["열쇠", /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/g],
  ["열쇠", /-----BEGIN [A-Z ]*PRIVATE KEY-----/g],
];

export function findSensitive(text) {
  const s = String(text || ""), out = [];
  const add = (kind, a, b) => { if (!out.some((h) => a < h.end && b > h.start)) out.push({ kind, start: a, end: b }); };
  for (const m of s.matchAll(RRN)) if (validYmd(m[1], m[2], m[3])) add("주민등록번호", m.index, m.index + m[0].length);
  for (const m of s.matchAll(CARD)) { const d = digits(m[0]); if ((d.length === 16 || d.length === 15) && luhn(d)) add("카드번호", m.index, m.index + m[0].length); }
  for (const m of s.matchAll(ACCT_GROUPS)) {
    const g = m[0].split("-"), d = digits(m[0]);
    if (d.length < 10 || d.length > 14) continue;
    if (g[0].startsWith("0")) continue;                                         // 전화번호(010 · 02 · 031 …)
    if (g.length === 3 && g[0].length === 3 && g[1].length === 2 && g[2].length === 5) continue;   // 사업자등록번호(3-2-5)
    if (/^(19|20)\d{2}$/.test(g[0]) && g.length >= 3 && Number(g[1]) <= 12 && g[1].length <= 2) continue;
    add("계좌번호", m.index, m.index + m[0].length);
  }
  for (const m of s.matchAll(ACCT_KEY)) {
    const d = digits(m[2]);
    if (d.length < 10 || d.length > 16 || /^0\d{8,10}$/.test(d)) continue;      // 전화번호는 아님
    const a = m.index + m[0].length - m[2].length; add("계좌번호", a, a + m[2].length);
  }
  for (const m of s.matchAll(PASSWORD)) {
    const v = m[2];
    if (!/[0-9!@#$%^&*_+=~?]/.test(v)) continue;                                  // 「비밀번호를 바꾸세요」 같은 말은 아님(숫자 · 기호가 섞인 값만)
    const a = m.index + m[0].length - v.length; add("비밀번호", a, a + v.length);
  }
  for (const [kind, re] of TOKENS) for (const m of s.matchAll(re)) add(kind, m.index, m.index + m[0].length);
  return out.sort((x, y) => x.start - y.start);
}
export function sensitiveKinds(text) {
  return [...new Set(findSensitive(text).map((h) => h.kind))];
}
export function maskSensitive(text) {
  const s = String(text || ""); let out = "", i = 0;
  for (const h of findSensitive(s)) { out += s.slice(i, h.start) + "[" + h.kind + " 가림]"; i = h.end; }
  return out + s.slice(i);
}
