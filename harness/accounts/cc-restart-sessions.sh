#!/bin/zsh
# cc-restart-sessions.sh — claude-web 모든 창을 제자리 재시작(활성 계정 토큰 반영).
#   각 창의 claude --resume <id>를 ps에서 찾아 resume-cell.sh로 재기동(대화 유지). 셸 창 등 claude 없는 창은 건너뜀.
#   switch(수동 전환) / 페일오버(자동)에서 공용으로 호출.
#   --dry    무엇을 다시 띄울지만 찍는다
#   --force  워크플로가 일하는 중인 창도 다시 띄운다(기본은 건너뛴다 — 아래 🧵 · 한도로 멈춘 런은 원래 건너뛰지 않는다)
set -u
DRY=0; FORCE=0
for _a in "$@"; do case "$_a" in --dry) DRY=1;; --force) FORCE=1;; esac; done
TM="${KKC_TMUX_BIN:-${WT_TMUX:-/opt/homebrew/bin/tmux}}"; [ -x "$TM" ] || TM="$(command -v tmux)"; SOCK="${KKC_TMUX_SOCK:-claude-web}"   # 시험은 격리 소켓으로(KKC_TMUX_SOCK)
RC="$HOME/.kkc-code/resume-cell.sh"
WFP="${WF_PENDING:-$HOME/.kkc-code/wf-pending.py}"
WTP="$HOME/.kkc-code/cell-heal.py"
[ -f "$RC" ] || { echo "resume-cell.sh 없음"; exit 1; }
# ★창은 번호가 아니라 창 ID(@N)로 겨냥한다 — renumber-windows 라 도는 도중 창 하나가 닫히면 뒤 번호가 당겨져 옆 셀을 다시 띄운다.
"$TM" -L "$SOCK" list-windows -F '#{window_id}|#{window_index}|#{pane_pid}|#{pane_current_path}|#{window_name}' 2>/dev/null | while IFS='|' read -r WID WIDX PANEPID CWD WNAME; do
  [ -n "$WIDX" ] || continue
  ISCLAUDE=0; SID=""
  KIDS="$(pgrep -P "$PANEPID" 2>/dev/null | tr '\n' ' ')"
  for pid in "$PANEPID" ${=KIDS}; do
    CMD="$(ps -o command= -p "$pid" 2>/dev/null)"
    [ -n "$CMD" ] || continue
    case "$CMD" in *"/claude "*|*"/claude"|*"claude --"*|*resume-cell.sh*) ISCLAUDE=1;; esac   # claude 직접 or resume-cell.sh 관리 창
    S="$(printf '%s' "$CMD" | sed -nE 's/.*--resume[[:space:]]+([0-9a-f-]{36}).*/\1/p')"                      # claude --resume <sid>
    [ -z "$S" ] && S="$(printf '%s' "$CMD" | sed -nE 's#.*resume-cell\.sh[[:space:]]+([0-9a-f-]{36}).*#\1#p')"   # resume-cell.sh <sid> (경로 uuid 무시)
    [ -n "$S" ] && SID="$S"
  done
  PSTART="$(ps -p "$PANEPID" -o lstart= 2>/dev/null)"
  PEPOCH="$(date -j -f '%a %b %d %H:%M:%S %Y' "$PSTART" +%s 2>/dev/null || date -j -f '%a %b %e %H:%M:%S %Y' "$PSTART" +%s 2>/dev/null || echo 0)"
  for _asf in "$HOME/Library/Application Support/webterm/webterm-agent-state.json" "$HOME/Library/Application Support/kkc-code/webterm-agent-state.json"; do
    [ -f "$_asf" ] || continue
    AS_SID="$(python3 -c "
import json,sys
d=json.load(open(sys.argv[1])); w=d.get('win',{}).get(sys.argv[2]) or {}
ok = float(w.get('ts') or 0) >= float(sys.argv[3]) and (w.get('name') or '') == sys.argv[4]
print((w.get('sid') or '') if ok else '')
" "$_asf" "$WIDX" "$PEPOCH" "$WNAME" 2>/dev/null)"
    [ -n "$AS_SID" ] && { SID="$AS_SID"; break; }
  done
  if [ -z "$SID" ]; then   # 폴백: 이름 가드된 layout sticky sid(6h TTL로 agent-state가 잊어도 유지) — 밤샘 유휴 셀 전환 시 스폰시점 sid 롤백 방지(감사 적발 #7)
    LAY="$HOME/Library/Application Support/kkc-code/webterm-layout.json"
    [ -f "$LAY" ] && SID="$(python3 -c "
import json,sys
try: L=json.load(open(sys.argv[1]))
except Exception: L=[]
for w in L:
    if isinstance(w,dict) and (w.get('n') or '')==sys.argv[2] and w.get('sid'): print(w['sid']); break
" "$LAY" "$WNAME" 2>/dev/null)"
  fi
  [ "$ISCLAUDE" = 1 ] || { [ "$DRY" = 1 ] && echo "skip win $WIDX (claude 없음)"; continue; }   # claude 없는 창(셸 등) 건너뜀
  # ★안전: 세션ID 불명이면 건너뜀. --continue는 cwd의 '가장 최근' 세션을 물어 다른 창 세션을 복제할 위험(실사고 발생).
  if [ -z "$SID" ]; then echo "skip win $WIDX (세션ID 불명 — --continue 오복원 위험, 건너뜀)"; continue; fi
  if [ "$FORCE" != 1 ] && [ -f "$WFP" ]; then
    WFO="$(/usr/bin/python3 "$WFP" --session "$SID" --pane-pid "$PANEPID" --alive --working 2>/dev/null)"; WRC=$?
    if [ "$WRC" = 0 ]; then echo "skip win $WIDX $WNAME (워크플로가 일하는 중이다 — ${WFO%%$'\n'*} · 그래도 하려면 --force)"; continue; fi
  fi
  [ -d "$CWD" ] || CWD="$HOME"
  if [ "$DRY" = 1 ]; then echo "would restart win $WIDX  sid=$SID  cwd=$CWD"; continue; fi
  # 쏘기 직전에 그 창이 목록 때의 그 창인지(이름 · 판 pid) 다시 본다 — 그 사이 닫히거나 다른 길로 다시 떴으면 건너뛴다
  NOW="$("$TM" -L "$SOCK" display -p -t "$WID" '#{window_id}|#{pane_pid}|#{window_name}' 2>/dev/null)"
  if [ "$NOW" != "$WID|$PANEPID|$WNAME" ]; then echo "skip win $WIDX $WNAME (그 사이 창이 바뀌었다)"; continue; fi
  if [ -f "$WTP" ]; then
    if WHY="$(WT_TMUX="$TM" WT_SOCK="$SOCK" /usr/bin/python3 "$WTP" respawn "$WID" "$CWD" "/bin/zsh -l '$RC' $SID" </dev/null 2>&1)"; then :; else echo "fail win $WIDX $WNAME ($WHY)"; continue; fi
  elif ! "$TM" -L "$SOCK" respawn-pane -k -t "$WID" -c "$CWD" "/bin/zsh -l '$RC' $SID" 2>/dev/null; then echo "fail win $WIDX $WNAME (respawn-pane 실패)"; continue; fi   # 도구가 없는 옛 기계 — 실패하면 「restarted」라 말하지 않는다(18)
  echo "restarted win $WIDX (sid=$SID)"
done
