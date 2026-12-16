#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
# ctxstatus.sh — 이 셀(또는 지정한 트랜스크립트)의 **실제 컨텍스트 사용량**을 본다.
#   보정할 것이 없다. `/context`와 같은 숫자를 파일에서 직접 읽을 뿐이다.
#   인자 없음: 훅이 마지막 턴 끝에 남긴 `.ctxlast-<창이름>`을 읽는다(즉시).
#   인자 있음: 그 트랜스크립트를 지금 읽는다.  예) bash ctxstatus.sh ~/.claude/projects/-/xxx.jsonl
#   `--all`  : 전 셀의 마지막 기록을 표로 본다.
set -u
WIN=1000000
if [ -f "$HOME/.kkc-code/context-window-tokens" ]; then
  _w="$(tr -dc '0-9' < "$HOME/.kkc-code/context-window-tokens" | head -c 9)"
  { [ -n "$_w" ] && [ "$_w" -ge 200000 ] 2>/dev/null && [ "$_w" -le 2000000 ] 2>/dev/null; } && WIN="$_w"
fi
PY=/usr/bin/python3
# ★`$s█` 처럼 쓰면 bash가 멀티바이트를 변수명에 붙여 읽어 `unbound variable`로 죽는다 — ${s} 로 감쌀 것.
bar(){ local p=$1 n i s=""; n=$(( p / 5 )); [ "$n" -gt 20 ] && n=20
  for ((i=0;i<20;i++)); do [ $i -lt "$n" ] && s="${s}█" || s="${s}·"; done; printf '%s' "$s"; }
compacted(){ echo "✅ 방금 압축됐다 — 압축 뒤 첫 응답이 아직 기록에 안 들어와 지금 값이 없다(압축 전 값은 이제 무효)."
  echo "$1 · /compact 를 다시 칠 필요 없다. 몇 초 뒤 다시 재면 실제 값이 나온다."; exit 0; }

if [ "${1:-}" = "--all" ]; then
  printf '%-14s %10s %5s  %s\n' "셀" "토큰" "%" "마지막 측정"
  for f in "$HOME"/.claude/work-status/.ctxlast-*; do
    [ -f "$f" ] || continue
    c="$(basename "$f" | sed 's/^\.ctxlast-//')"
    t="$(sed -n 's/.*tokens=\([0-9][0-9]*\).*/\1/p' "$f" | head -1)"
    [ -n "$t" ] || t="$(sed -n 's/.*cur=\([0-9][0-9]*\).*/\1/p' "$f" | head -1)"
    ts="$(sed -n 's/^ts=\([0-9-]* [0-9:]*\).*/\1/p' "$f" | head -1)"
    [ -n "${t:-}" ] || continue
    printf '%-14s %10s %4s%%  %s\n' "$c" "$t" "$(( t * 100 / WIN ))" "$ts"
  done
  echo
  echo "★이 표는 각 셀의 **마지막 턴 끝** 값이다 — 오래된 줄은 그 셀이 조용했다는 뜻이지 지금 값이 아니다."
  exit 0
fi

if [ -n "${1:-}" ]; then
  [ -f "$1" ] || { echo "❌ 파일 없음: $1" >&2; exit 1; }
  TOK="$($PY "$HOME/.kkc-code/ctxtokens.py" "$1")"; _crc=$?
  [ "$_crc" = "3" ] && compacted "지금 읽음: $1"
  [ "$_crc" = "0" ] && [ -n "$TOK" ] || { echo "❌ usage 레코드를 못 찾았다" >&2; exit 1; }
  SRC="지금 읽음: $1"
else
  TMUXBIN=/opt/homebrew/bin/tmux; [ -x "$TMUXBIN" ] || TMUXBIN="$(command -v tmux 2>/dev/null || echo '')"
  CELLN=""
  [ -n "${TMUX_PANE:-}" ] && [ -n "$TMUXBIN" ] && CELLN="$("$TMUXBIN" display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null || true)"
  CELLN="$(printf '%s' "$CELLN" | tr ' /[]' '----' | sed 's/-\{2,\}/-/g; s/^-//; s/-$//')"
  [ -n "${CTX_CELL:-}" ] && CELLN="$CTX_CELL"   # 시험용 — 셀 이름을 못 박는다
  F="$HOME/.claude/work-status/.ctxlast-$CELLN"
  [ -f "$F" ] || { echo "❌ $F 없음 — 이 셀에서 Stop 훅이 아직 안 돌았다(context-warn.enabled 확인)." >&2; exit 1; }
  TOK="$(sed -n 's/.*tokens=\([0-9][0-9]*\).*/\1/p' "$F" | head -1)"
  SRC="$CELLN · 마지막 턴 끝 $(sed -n 's/^ts=\([0-9-]* [0-9:]*\).*/\1/p' "$F" | head -1)"
  _sid="$(sed -n 's/.* sid=\([0-9A-Za-z._-]*\).*/\1/p' "$F" | head -1)"
  if [ -n "$_sid" ] && [ "$_sid" != "nosid" ]; then
    _tp="$(ls -t "$HOME"/.claude/projects/*/"$_sid".jsonl "$HOME"/.kkc-code/cc-profiles/*/projects/*/"$_sid".jsonl 2>/dev/null | head -1)"
    if [ -n "$_tp" ]; then
      _now="$($PY "$HOME/.kkc-code/ctxtokens.py" "$_tp" 2>/dev/null)"; _crc=$?
      [ "$_crc" = "3" ] && compacted "$CELLN · 지금 잼(세션 ${_sid:0:8})"
      [ -n "$_now" ] && { TOK="$_now"; SRC="$CELLN · 지금 잼(세션 ${_sid:0:8})"; }
    fi
  fi
  case "$SRC" in *"마지막 턴 끝"*) SRC="$SRC  ⚠️지난 턴 끝 값이다(지금 값 아님) — 지금 값: bash ~/.kkc-code/ctxstatus.sh <기록 파일 경로>";; esac
fi
P=$(( TOK * 100 / WIN ))
echo "[$(bar $P)] ${P}%   ${TOK} / ${WIN} 토큰"
echo "$SRC"
