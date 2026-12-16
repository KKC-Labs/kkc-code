#!/bin/zsh
# cc-profile-use.sh <label> — 활성 계정 프로필 전환 + 이 기기의 claude 세션 재시작(대화 --resume 유지).
#   앱에서는 계정칩 시트의 '전환' 버튼이 이걸 호출. CLI로도 사용 가능.
set -u
L="${1:-}"; PD="$HOME/.kkc-code/cc-profiles"
[ -n "$L" ] || { echo "usage: cc-profile-use.sh <label>"; exit 1; }
case "$L" in ''|*[!A-Za-z0-9_-]*) echo "프로필 이름 꼴이 아님(영문 · 숫자 · _ · - 만): $L"; exit 1 ;; esac
[ ${#L} -le 40 ] || { echo "프로필 이름이 너무 김: $L"; exit 1; }
[ -d "$PD/$L" ] || { echo "프로필 없음: $L  (cc-profile-list.sh 로 확인)"; exit 1; }
echo "$L" > "$PD/active"
TM="${WT_TMUX:-/opt/homebrew/bin/tmux}"; [ -x "$TM" ] || TM="$(command -v tmux)"
"$TM" -L claude-web set-environment -g CLAUDE_CONFIG_DIR "$PD/$L" 2>/dev/null
"$TM" -L claude-web set-environment -g -u CLAUDE_CODE_OAUTH_TOKEN 2>/dev/null
echo "활성 프로필 → $L. 세션 재시작(대화 유지)…"
zsh "$HOME/.kkc-code/cc-restart-sessions.sh"
