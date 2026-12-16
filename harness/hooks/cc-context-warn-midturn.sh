#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
set -u
[ -n "${KKC_NO_HOOKS:-}" ] && exit 0
case "${CLAUDE_CODE_ENTRYPOINT:-}" in sdk-*) exit 0;; esac
FLAG="$HOME/.kkc-code/context-warn.enabled"
[ -f "$FLAG" ] || exit 0

IN="$(cat 2>/dev/null || true)"
PY=/usr/bin/python3
# ★비용 최적화: 도구 호출마다 도는 훅이므로 **흔한 경로에서 python3를 띄우지 않는다.**
#   14셀 × 턴당 수십 호출이면 python 기동(30~50ms)이 그대로 지연이 된다. sed로 두 값만 뽑는다.
SID="$(printf '%s' "$IN" | sed -n 's/.*"session_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)"
TP="$(printf '%s' "$IN" | sed -n 's/.*"transcript_path"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)"
[ -n "${SID:-}" ] || SID=nosid
[ -f "${TP:-}" ] || exit 0
AID="$(printf '%s' "$IN" | sed -n 's/.*"agent_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)"
[ -n "${AID:-}" ] && exit 0

MK="$HOME/.claude/work-status/.context-warned-$SID"
CD="$HOME/.claude/work-status/.ctxmid-cool-$SID"


# ── 쿨다운: 도구 호출마다 재지 않는다(기본 90초) ──
COOL=90
[ -f "$HOME/.kkc-code/context-warn-midturn-cooldown" ] && \
  COOL="$(tr -dc '0-9' < "$HOME/.kkc-code/context-warn-midturn-cooldown" | head -c 4)"
{ [ -n "$COOL" ] && [ "$COOL" -ge 10 ] 2>/dev/null; } || COOL=90
if [ -f "$CD" ]; then
  _age=$(( $(date +%s) - $(stat -f %m "$CD" 2>/dev/null || echo 0) ))
  [ "$_age" -lt "$COOL" ] 2>/dev/null && exit 0
fi
: > "$CD" 2>/dev/null
_SW="$HOME/.claude/work-status/.ctxmid-sweep"
if [ ! -f "$_SW" ] || [ $(( $(date +%s) - $(stat -f %m "$_SW" 2>/dev/null || echo 0) )) -gt 86400 ]; then
  : > "$_SW" 2>/dev/null; find "$HOME/.claude/work-status" -maxdepth 1 -name ".ctxmid-cool-*" -mtime +14 -delete 2>/dev/null
fi

WIN=1000000
if [ -f "$HOME/.kkc-code/context-window-tokens" ]; then
  _w="$(tr -dc '0-9' < "$HOME/.kkc-code/context-window-tokens" | head -c 9)"
  { [ -n "$_w" ] && [ "$_w" -ge 200000 ] 2>/dev/null && [ "$_w" -le 2000000 ] 2>/dev/null; } && WIN="$_w"
fi
REWARN=10000
[ -f "$HOME/.kkc-code/context-rewarn-tokens" ] && \
  REWARN="$(tr -dc '0-9' < "$HOME/.kkc-code/context-rewarn-tokens" | head -c 6)"
{ [ -n "$REWARN" ] && [ "$REWARN" -ge 3000 ] 2>/dev/null && [ "$REWARN" -le 100000 ] 2>/dev/null; } || REWARN=10000
CKPT=15000
[ -f "$HOME/.kkc-code/context-checkpoint-tokens" ] && \
  CKPT="$(tr -dc '0-9' < "$HOME/.kkc-code/context-checkpoint-tokens" | head -c 6)"
{ [ -n "$CKPT" ] && [ "$CKPT" -ge 3000 ] 2>/dev/null && [ "$CKPT" -le 100000 ] 2>/dev/null; } || CKPT=15000
LIM=$(( WIN - 3 * CKPT ))
URG=$(( WIN - 5 * CKPT / 2 ))
if [ -f "$HOME/.kkc-code/context-warn-tokens" ]; then
  _m="$(tr -dc '0-9' < "$HOME/.kkc-code/context-warn-tokens" | head -c 9)"
  { [ -n "$_m" ] && [ "$_m" -gt 0 ] 2>/dev/null; } && { LIM="$_m"; URG=$(( LIM + 2 * CKPT )); }
fi

CUR="$($PY "$HOME/.kkc-code/ctxtokens.py" "$TP" 2>/dev/null)"
[ -n "${CUR:-}" ] || exit 0

# ── 단계 마커 읽기 + 되감기 리셋 ──
# ★반드시 임계 검사보다 **앞**이어야 한다. 압축 직후에는 CUR 이 작아 아래 임계 검사에서 먼저
#   빠져나가므로, 리셋을 그 뒤에 두면 마커가 영영 안 풀려 다시는 경고가 안 뜬다.
STAGE=0
if [ -f "$MK" ]; then
  PREV="$(sed -n 's/.*cur=\([0-9][0-9]*\).*/\1/p' "$MK" | head -1)"
  STAGE="$(sed -n 's/.*stage=\([0-9]\).*/\1/p' "$MK" | head -1)"
  [ -n "${STAGE:-}" ] || STAGE=0
  if [ -z "${PREV:-}" ] || [ "$CUR" -lt "$PREV" ] 2>/dev/null; then rm -f "$MK"; STAGE=0; fi
fi

[ "$CUR" -lt "$LIM" ] 2>/dev/null && exit 0

# ── 이번 호출의 단계(중복 알림 방지) ──
if [ "$CUR" -ge "$URG" ] 2>/dev/null; then NOW=2; else NOW=1; fi
RE=0
if [ "$NOW" -le "$STAGE" ] 2>/dev/null; then
  { [ "$NOW" = "2" ] && [ -n "${PREV:-}" ] && [ "$CUR" -ge $(( PREV + REWARN )) ] 2>/dev/null; } || exit 0
  RE=1
fi

mkdir -p "$(dirname "$MK")" 2>/dev/null
printf '%s cur=%s limit=%s stage=%s src=midturn\n' "$(date '+%F %T')" "$CUR" "$LIM" "$NOW" > "$MK" 2>/dev/null
PCT=$(( CUR * 100 / WIN )); [ "$PCT" -gt 99 ] && PCT=99
LEFT=$(( WIN - CUR )); [ "$LEFT" -lt 0 ] && LEFT=0
if [ "$NOW" = "2" ]; then HEAD="🔴 **마지막 호출** — 남은 방이 체크포인트 1회분 안팎이다"; else HEAD="🟠 컨텍스트가 임계를 넘었다"; fi
if [ "$RE" = "1" ]; then
# 다시 알림 — 정리는 이미 했다. 새 일을 멈추고 수치와 함께 /compact 를 부탁하게 한다(짧게).
cat <<MSG | $PY -c 'import json,sys;print(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":sys.stdin.read()}},ensure_ascii=False))'
🔴 **다시 알림** — 압축 전인데 마지막 알림 뒤로 +$(( CUR - PREV )) 토큰 늘었다: ${PCT}% (${CUR} / ${WIN} 토큰 · 창까지 약 ${LEFT} 토큰).
★자동압축은 꺼져 있다 — 창에 닿으면 이 턴이 통째로 멈추고 하던 일이 끊긴다(2026-09-28 IOT 셀: 9분 동안 알림 없이 벽).
★사용자가 새 일을 시켰더라도 여기서 멈추는 것이 맞다:
1) 지금 도구 호출을 마치면 새 단계로 넘어가지 말고 멈춘다.
2) 정리는 이미 했다 — 그 뒤 바뀐 것만 WORK_STATUS 에 한두 줄 델타로 남긴다.
3) \`bash ~/.kkc-code/ctxstatus.sh "${TP}"\` 로 지금 수치를 재고 → **"지금 NNN,NNN — 이어서 하기 전에 /compact 부탁드립니다."** 한 줄로 알린다.
   ★모델은 /compact 를 호출할 수 없다. 사람이 쳐야 한다.
MSG
exit 0
fi
cat <<MSG | $PY -c 'import json,sys;print(json.dumps({"hookSpecificOutput":{"hookEventName":"PreToolUse","additionalContext":sys.stdin.read()}},ensure_ascii=False))'
${HEAD} — ${PCT}% (${CUR} / ${WIN} 토큰 · 임계 ${LIM}). **턴 진행 중에 알린다.**
★이 알림은 도구를 막지 않는다 — 지금 하던 도구 호출은 그대로 진행된다.
★Stop 훅은 턴이 끝날 때만 발동하므로, 긴 에이전트 턴에서는 이 알림이 유일한 신호다
  (2026-08-24 창7: 사용자 발화 1개로 8분 돌며 경고구간 레코드 22개를 그냥 통과해 벽에 부딪혔다).
지금 하던 것을 마무리하고 정리로 넘어갈 것:
1) 진행 중인 작업을 여기서 끊을 수 있는 지점까지만 하고 멈춘다(새 큰 작업 시작 금지).
2) kkc-checkpoint 스킬 호출 → WORK_STATUS에 "지금 상태 / 다음에 할 일 / 하지 말 것" 착지.
   ★ws-curate.py --apply 까지 돌려 BRIEF를 재단할 것.
3) 끝나면 **\`bash ~/.kkc-code/ctxstatus.sh "${TP}"\` 를 한 번 더 돌려** 그때 수치로 보고한다
   (★경로를 꼭 붙일 것 — 빼면 지난 턴 끝 값이 나온다. 09-28 IOT: 실제 936,840 인데 850,255 를 알렸다).
   · 아직 높으면 "정리 끝났습니다 (지금 NNN,NNN) — /compact 치세요."
   · 사이에 압축이 돌아 20만 아래면 "이미 압축됐습니다 — /compact 치지 마세요."
   ⛔2026-09-11: 4번 셀에서 이 안내를 읽고 쳤는데 이미 자동압축이 먼저 돌아 12%였다.
   ★모델은 /compact를 호출할 수 없다. 사람이 쳐야 한다.
MSG
exit 0   # ★NEVER exit 2 — 도구를 막으면 턴을 망가뜨린다
