'use strict';
const KW = /(할까요|하시겠|드릴까요|선택해\s?주|골라\s?주|정해\s?주시|입력해\s?주|넣어\s?주세요|로그인해\s?주|로그인하시면|(답|결정|지시|승인|판정)[은는이가을]?[^.\n]{0,12}(주시면|기다)|(여쭌|여쭤|여쭙)[^.\n]{0,40}기다|[다라]고 (하시면|말씀해\s?주)|[가-힣]지\s?(알려|말씀해|정해)\s?주)/;
const ASK_END = /[가-힣](까요|나요|실래요|시겠어요)\s*[.?!]?\s*$/;
// 번호 선택지(1.예 / 2.아니오) — 1부터 이어진 번호가 둘 이상이고 마지막 번호 줄 뒤에 글이 40자 이하일 때만(끝에 붙은 목록).
function parseChoices(t) {
  const lines = String(t || '').split('\n'); const num = {}; let lastIdx = -1;
  for (let i = 0; i < lines.length; i++) {
    const mm = lines[i].match(/^\s*(?:[❯>*\-]\s*)?(\d{1,2})[.)\]]\s+(.{1,40}?)\s*$/);
    if (mm) { const k = +mm[1]; if (k >= 1 && k <= 9 && !(k in num)) { num[k] = mm[2].replace(/\*\*/g, '').replace(/`/g, '').trim(); lastIdx = i; } }
  }
  let after = 0; for (let j = lastIdx + 1; j < lines.length; j++) after += lines[j].trim().length;
  const run = []; for (let k = 1; k <= 9 && (k in num); k++) run.push({ n: k, label: num[k] });
  return (run.length >= 2 && after <= 40) ? run : [];
}
function looksLikeQuestion(t) {
  const s = String(t || '');
  return parseChoices(s).length >= 2 || /[?？]\s*$/.test(s.trim()) || ASK_END.test(s.trim()) || KW.test(s.slice(-220));
}
module.exports = { parseChoices, looksLikeQuestion };
