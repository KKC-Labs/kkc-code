#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
set -u
[ -n "${KKC_NO_HOOKS:-}" ] && exit 0
case "${CLAUDE_CODE_ENTRYPOINT:-}" in sdk-*) exit 0;; esac
FLAG="$HOME/.kkc-code/precompact-pause.enabled"
[ -f "$FLAG" ] || exit 0                       # 무동작 기본값

IN="$(cat 2>/dev/null || true)"
GET() { printf '%s' "$IN" | /usr/bin/python3 -c "
import sys,json
try: print((json.load(sys.stdin) or {}).get('$1') or '')
except Exception: print('')
" 2>/dev/null; }
TRIG="$(GET trigger)"; SID="$(GET session_id)"
MODE="$(tr -d ' \n' < "$FLAG" 2>/dev/null)"

# 수동 압축은 기본 통과(테스트 모드일 때만 1회 막는다)
if [ "$TRIG" = "manual" ] && [ "$MODE" != "manual" ]; then exit 0; fi

TPATH="$(printf '%s' "$IN" | /usr/bin/python3 -c "
import sys,json
try: print((json.load(sys.stdin) or {}).get('transcript_path') or '')
except Exception: print('')
" 2>/dev/null)"
if [ -n "${TPATH:-}" ] && [ -f "$TPATH" ]; then
  _M="$(/usr/bin/python3 "$HOME/.kkc-code/ctxmeter.py" "$TPATH" "trigmeas-${SID:-x}" 2>/dev/null | awk '{print $1}')"
  rm -f "$HOME/.claude/work-status/.ctxmeter-trigmeas-${SID:-x}.json" 2>/dev/null
  [ -n "${_M:-}" ] && printf '%s trigger=%s chars (%s) sid=%s\n' "$(date '+%F %T')" "$_M" "$TRIG" "${SID:-?}" \
     >> "$HOME/.kkc-code/autocompact-trigger.log" 2>/dev/null
fi

MK="$HOME/.claude/work-status/.precompact-paused-${SID:-nosid}"
[ -f "$MK" ] && exit 0                         # 이 세션에서 이미 한 번 막았다 → 통과

mkdir -p "$(dirname "$MK")" 2>/dev/null
date '+%F %T' > "$MK" 2>/dev/null

cat >&2 <<'MSG'
⏸ 자동압축을 1회 막았다 — 컨텍스트가 거의 찼다(다음엔 안 막는다).
여유가 없으니 **긴 작업을 시작하지 말고**, 사용자에게 한 줄만 보고할 것:
  "컨텍스트가 찼습니다 — /compact 쳐 주세요. (WORK_STATUS는 <최신 여부> 입니다)"
WORK_STATUS가 낡았다면 그 한 줄만 짧게 갱신하고 보고한다(전체 체크포인트는 방이 없다).
MSG
exit 2
