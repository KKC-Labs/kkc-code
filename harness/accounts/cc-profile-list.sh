#!/bin/zsh
# cc-profile-list.sh — 계정 프로필 목록 + 활성 표시.
#   ⚠️ 계정 이메일은 GUI 컨텍스트(웹터미널 셸/키센드)에서만 보임 — SSH는 macOS 키체인 못 읽음.
set -u
PD="$HOME/.kkc-code/cc-profiles"
CB="${WT_CLAUDE:-}"; [ -x "$CB" ] || CB="$HOME/.local/bin/claude"; [ -x "$CB" ] || CB="$(command -v claude)"
ACTIVE="$(cat "$PD/active" 2>/dev/null)"
echo "활성 프로필: ${ACTIVE:-（없음 = 기본 키체인 ~/.claude 사용）}"
echo "── 등록 프로필 ──"
[ -d "$PD" ] || { echo "  (없음)"; exit 0; }
found=0
for d in "$PD"/*(/N); do
  found=1; label="${d:t}"
  st="$(env -u CLAUDE_CODE_OAUTH_TOKEN CLAUDE_CONFIG_DIR="$d" "$CB" auth status 2>/dev/null)"
  email="$(printf '%s' "$st" | sed -nE 's/.*"email"[: ]+"([^"]*)".*/\1/p')"
  sub="$(printf '%s' "$st" | sed -nE 's/.*"subscriptionType"[: ]+"([^"]*)".*/\1/p')"
  logged="$(printf '%s' "$st" | grep -q '"loggedIn": true' && echo "✅" || echo "⚠️로그아웃")"
  mark=" "; [ "$label" = "$ACTIVE" ] && mark="*"
  printf "  %s %-16s %-28s %-6s %s\n" "$mark" "$label" "${email:-?}" "${sub:-?}" "$logged"
done
[ "$found" = 0 ] && echo "  (없음)"
exit 0
