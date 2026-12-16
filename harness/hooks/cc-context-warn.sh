#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
set -u
[ -n "${KKC_NO_HOOKS:-}" ] && exit 0
case "${CLAUDE_CODE_ENTRYPOINT:-}" in sdk-*) exit 0;; esac
FLAG="$HOME/.kkc-code/context-warn.enabled"
[ -f "$FLAG" ] || exit 0

IN="$(cat 2>/dev/null || true)"
PY=/usr/bin/python3
read -r TP SID ACTIVE AID <<< "$(printf '%s' "$IN" | $PY -c "
import sys,json
try: d=json.load(sys.stdin) or {}
except Exception: d={}
print(d.get('transcript_path') or '-', d.get('session_id') or 'nosid', 'y' if d.get('stop_hook_active') else 'n', 'y' if d.get('agent_id') else 'n')
" 2>/dev/null)"
[ "$ACTIVE" = "y" ] && exit 0
[ "${AID:-n}" = "y" ] && exit 0
[ -f "$TP" ] || exit 0

TMUXBIN=/opt/homebrew/bin/tmux; [ -x "$TMUXBIN" ] || TMUXBIN="$(command -v tmux 2>/dev/null || echo '')"
CELLN=""
if [ -n "${TMUX_PANE:-}" ] && [ -n "$TMUXBIN" ]; then
  CELLN="$(/usr/bin/perl -e 'alarm 3; exec @ARGV' "$TMUXBIN" display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null || true)"
fi
[ -n "${KKC_TEST_WINNAME:-}" ] && CELLN="$KKC_TEST_WINNAME"   # 시험용(tmux 밖에서 창 이름을 흉내 · reply-image-check 의 REPLYIMG_PANE_CWD 와 같은 방식)
CELLRAW="$CELLN"
CELLN="$(printf '%s' "$CELLN" | tr ' /[]' '----' | sed 's/-\{2,\}/-/g; s/^-//; s/-$//')"

SRC=real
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
# 수동 오버라이드(비상·시험). ★쓰고 나면 반드시 지울 것 — 예전에 시험값 99999999가 남아 기능이 꺼져 있었다.
#   ★**셀별 파일이 전역보다 우선**한다: `context-warn-tokens-<창이름>`.
#   전역 파일 하나로 시험하면 12셀이 동시에 경고를 받아 남의 작업을 끊는다. 시험은 반드시 셀별로 할 것.
_OVF=""
[ -n "$CELLN" ] && [ -f "$HOME/.kkc-code/context-warn-tokens-$CELLN" ] && _OVF="$HOME/.kkc-code/context-warn-tokens-$CELLN"
[ -z "$_OVF" ] && [ -f "$HOME/.kkc-code/context-warn-tokens" ] && _OVF="$HOME/.kkc-code/context-warn-tokens"
if [ -n "$_OVF" ]; then
  _m="$(tr -dc '0-9' < "$_OVF" | head -c 9)"
  if [ -n "$_m" ] && [ "$_m" -gt 0 ] 2>/dev/null; then LIM="$_m"; URG=$(( LIM + 2 * CKPT )); SRC="${SRC}+override"; fi
fi

# ★실측 토큰. 못 읽으면(꼬리가 전부 서브에이전트 레코드 등) 옛 문자수 지표로 폴백한다 —
#   조용히 지나가면 보호막이 사라지는 것이라, 부정확해도 경고하는 쪽이 낫다.
CUR="$($PY "$HOME/.kkc-code/ctxtokens.py" "$TP" 2>/dev/null)"; _CRC=$?
[ "$_CRC" = "3" ] && exit 0
if [ -z "${CUR:-}" ]; then
  SRC="fallback${SRC#real}"   # 오버라이드 표시를 지우지 않는다
  read -r CUR _ <<< "$($PY "$HOME/.kkc-code/ctxmeter.py" "$TP" "$SID" 2>/dev/null)"
  [ -n "${CUR:-}" ] && CUR=$(( CUR + 100000 ))   # 문자수엔 오버헤드가 빠져 있다 — 거칠게 얹는다
fi
RESET=0
[ -n "${CUR:-}" ] || exit 0

# ★마지막 측정값을 셀별로 남긴다 — 임계를 못 넘어 조용히 통과할 때도 남긴다.
#   `ctxstatus.sh`가 세션 id 없이 이 셀의 현재 %를 보여줄 때 읽는다.
if [ -n "$CELLN" ]; then
  printf 'ts=%s tokens=%s lim=%s src=%s sid=%s\n' "$(date '+%F %T')" "$CUR" "$LIM" "$SRC" "$SID" \
    > "$HOME/.claude/work-status/.ctxlast-$CELLN" 2>/dev/null
fi

MK="$HOME/.claude/work-status/.context-warned-$SID"
STAGE=0
if [ -f "$MK" ]; then
  PREV="$(sed -n 's/.*cur=\([0-9][0-9]*\).*/\1/p' "$MK" | head -1)"
  if [ -z "${PREV:-}" ]; then rm -f "$MK"; STAGE=0; else
  STAGE="$(sed -n 's/.*stage=\([0-9]\).*/\1/p' "$MK" | head -1)"; [ -n "${STAGE:-}" ] || STAGE=1
  # 압축으로 지표가 되감겼으면 마커를 풀어 다음 사이클에 처음부터 다시 알린다
  if [ "$RESET" = "1" ] || { [ -n "${PREV:-}" ] && [ "$CUR" -lt "$PREV" ] 2>/dev/null; }; then
    rm -f "$MK"; STAGE=0
  fi
  fi
fi

# 1단계는 넘었고 2단계 미만인데 이미 1단계를 알렸으면 조용히 통과
if [ "$CUR" -lt "$URG" ] 2>/dev/null && [ "$STAGE" -ge 1 ] 2>/dev/null; then exit 0; fi
RE=0
if [ "$CUR" -ge "$URG" ] 2>/dev/null && [ "$STAGE" -ge 2 ] 2>/dev/null; then
  { [ -n "${PREV:-}" ] && [ "$CUR" -ge $(( PREV + REWARN )) ] 2>/dev/null; } || exit 0
  RE=1
fi
[ "$CUR" -lt "$LIM" ] 2>/dev/null && exit 0
if [ "$CUR" -ge "$URG" ] 2>/dev/null; then NOW_STAGE=2; else NOW_STAGE=1; fi

mkdir -p "$(dirname "$MK")" 2>/dev/null
printf '%s cur=%s limit=%s stage=%s\n' "$(date '+%F %T')" "$CUR" "$LIM" "$NOW_STAGE" > "$MK" 2>/dev/null
PCT=$(( CUR * 100 / WIN )); [ "$PCT" -gt 99 ] && PCT=99
if [ "$NOW_STAGE" = "2" ]; then HEAD="🔴 **마지막 호출** — 남은 방이 체크포인트 1회분 안팎이다"; else HEAD="🟠 컨텍스트가 임계를 넘었다"; fi
ACNOTE=""
if [ -n "$CELLRAW" ] && [ ! -f "$HOME/.kkc-code/autocompact.off" ]; then
  for _acf in "$HOME/Library/Application Support/kkc-code/webterm-autocompact.json" "$HOME/Library/Application Support/webterm/webterm-autocompact.json"; do
    [ -f "$_acf" ] || continue
    _arm="$(CELLRAW="$CELLRAW" $PY -c "
import json, os, sys
try: d = json.load(open(sys.argv[1], encoding='utf-8'))
except Exception: sys.exit(0)
c = (d.get('cells') or {}).get(os.environ.get('CELLRAW', ''))
print('y' if d.get('on', True) and isinstance(c, dict) and c.get('left') else '')
" "$_acf" 2>/dev/null)"
    [ "$_arm" = "y" ] && ACNOTE="
🗜 **이 셀은 허브 「자동 압축」이 걸려 있다** — 정리를 마치고 턴을 끝내면 허브가 쉬는 것을 확인한 뒤 /compact 와 이어가는 말을 넣는다.
  그래서 사용자께 /compact 를 부탁하지 말 것. 보고 직전에 \`python3 ~/.kkc-code/compact-ask.py\` 를 한 번 부르고,
  보고 끝은 **\"정리 끝났습니다 (지금 NNN,NNN / 상한) — 자동 압축을 기다립니다.\"** 로 쓴다.
  ★이 경고 없이 문턱 전에 스스로 정리하고 압축을 바랄 때도 같다 — compact-ask 를 안 부르고 그 말만 쓰면 허브는 문턱까지 안 친다."
    break
  done
fi
if [ -n "$ACNOTE" ] && [ -n "$CELLN" ] && [ -f "$HOME/.claude/work-status/.compact-ask-$CELLN" ]; then exit 0; fi
if [ "$RE" = "1" ]; then
cat >&2 <<MSG
🔴 **다시 알림** — 압축 전인데 마지막 알림 뒤로 +$(( CUR - PREV )) 토큰 늘었다: **${PCT}%** (${CUR} / ${WIN} 토큰).
★자동압축은 꺼져 있다 — 창에 닿으면 그 턴이 통째로 멈춘다(2026-09-28 IOT 셀: 정리 뒤 새 일을 시작해 9분 만에 벽).
이번 답 끝에 **한 줄만** 덧붙여라(정리는 이미 했다 — 다시 하지 말 것):
  \`bash ~/.kkc-code/ctxstatus.sh "${TP}"\` 로 잰 지금 수치 + **"이어서 하기 전에 /compact 부탁드립니다."**
★다음 턴에 사용자가 새 일을 시켜도 **큰 일을 새로 시작하지 말고** 먼저 /compact 를 부탁할 것. 모델은 /compact 를 호출할 수 없다.${ACNOTE}
MSG
exit 2
fi
cat >&2 <<MSG
${HEAD} — **${PCT}%** (${CUR} / ${WIN} 토큰 · 임계 ${LIM}). 실측값이다(${SRC}). 1단계는 1회 · 2단계는 압축 전까지 ${REWARN} 토큰 늘 때마다 다시 알린다.
★자동압축은 꺼 두었다(프로필 6개 + 기본 전부 false, 2026-09-11 확인) — 이 경고가 유일한 보호막이다.
  ⚠️다만 **그 설정보다 먼저 뜬 셀은 옛 값을 들고 돈다** — 자동압축이 아직 살아 있을 수 있으니 2)에서 다시 잰다.

**멈추기 전에 지금 정리할 것** — 아직 방이 남아 있는 지금이 그 타이밍이다:
1) \`kkc-checkpoint\` 스킬 호출 → WORK_STATUS에 "지금 상태 / 다음에 할 일 / 하지 말 것" 착지.
   ★\`ws-curate.py --apply\`까지 돌려 BRIEF를 재단할 것.
2) 끝나면 **그 자리에서 \`bash ~/.kkc-code/ctxstatus.sh "${TP}"\` 를 한 번 더 돌려** 지금 수치를 확인하고
   (★경로를 꼭 붙일 것 — 빼면 지난 턴 끝 값이 나온다. 09-28 IOT: 실제 936,840 인데 850,255 를 알렸다),
   그 숫자를 담아 보고한다. ★모델은 /compact를 호출할 수 없다 — 사람이 친다. 그래서 **헛치지 않도록 숫자를 같이 준다.**
   · 아직 높으면 → **"정리 끝났습니다 (지금 NNN,NNN / 상한) — /compact 치세요."**
   · 그 사이 20만 아래로 떨어졌으면 → **"정리 끝났습니다. 사이에 압축이 돌아 지금 NN% 입니다 — /compact 치지 마세요."**
   ⛔2026-09-11 실사고: 4번 셀에서 이 경고를 읽고 /compact 를 쳤는데 **이미 자동압축이 먼저 돌아 12%** 였다.
     경고가 뜬 시점과 사람이 읽고 치는 시점 사이에 압축이 끼어들 수 있다 — 그래서 **칠 때의 수치**로 판단해야 한다.${ACNOTE}
MSG
exit 2
