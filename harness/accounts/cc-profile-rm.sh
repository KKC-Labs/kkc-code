#!/bin/zsh
# cc-profile-rm.sh <label> — 계정 프로필 제거(활성 프로필은 불가).
#   프로필 폴더 안 projects/todos/shell-snapshots는 심링크라 원본(~/.claude) 대화 히스토리는 보존됨.
set -u
L="${1:-}"; PD="$HOME/.kkc-code/cc-profiles"
[ -n "$L" ] || { echo "usage: cc-profile-rm.sh <label>"; exit 1; }
case "$L" in ''|*[!A-Za-z0-9_-]*) echo "프로필 이름 꼴이 아님(영문 · 숫자 · _ · - 만): $L"; exit 1 ;; esac
[ ${#L} -le 40 ] || { echo "프로필 이름이 너무 김: $L"; exit 1; }
[ "$(cat "$PD/active" 2>/dev/null)" = "$L" ] && { echo "활성 프로필은 제거 불가 — 먼저 다른 프로필로 전환"; exit 1; }
[ -e "$PD/$L" ] || { echo "프로필 없음: $L"; exit 1; }
rm -rf "$PD/$L" "$PD/$L.json"
echo "제거됨: $L (대화 히스토리는 ~/.claude 에 보존)"
