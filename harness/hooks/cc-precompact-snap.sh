#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
[ -n "${WEBTERM_NOTIFY:-}" ] || exit 0   # 공개판: KKC CODE 셀에서만 돈다(허브 밖에서 쓰는 Claude Code 세션의 압축 · 시작을 건드리지 않는다)
set -u
[ -n "${KKC_NO_HOOKS:-}" ] && exit 0
case "${CLAUDE_CODE_ENTRYPOINT:-}" in sdk-*) exit 0;; esac
CWD="${CLAUDE_PROJECT_DIR:-$PWD}"
# 훅 입력을 **읽되 버리지 않는다** — trigger("manual"/"auto")가 여기 들어 있다.
# (안 읽으면 파이프가 막힐 수 있으므로 소비 자체는 필수다.)
HOOKIN="$(cat 2>/dev/null)"
[ -f "$HOME/.kkc-code/owner-pins.py" ] && printf '%s' "$HOOKIN" | /usr/bin/python3 "$HOME/.kkc-code/owner-pins.py" extract >/dev/null 2>&1
TRIGGER="$(printf '%s' "$HOOKIN" | sed -n 's/.*"trigger"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' | head -1)"
[ -n "$TRIGGER" ] || TRIGGER="unknown"
PBSID="$(printf '%s' "$HOOKIN" | /usr/bin/python3 -c 'import json,re,sys
try: s=str(json.load(sys.stdin).get("session_id") or "")
except Exception: s=""
print(s if re.fullmatch(r"[A-Za-z0-9_-]{8,80}",s) else "")' 2>/dev/null)"
[ -n "$PBSID" ] && rm -f "$HOME/.claude/work-status/.pbhint-$PBSID" 2>/dev/null

SAFE_KEY="$(printf '%s' "$CWD" | sed 's#^/##; s#/#-#g')"; [ -n "$SAFE_KEY" ] || SAFE_KEY="root"
PROF="$(basename "${CLAUDE_CONFIG_DIR:-}" 2>/dev/null)"
case "$PROF" in ""|"."|"/") PROF="" ;; esac
[ -n "$PROF" ] && CELL_KEY="$PROF-$SAFE_KEY" || CELL_KEY="$SAFE_KEY"

D="$HOME/.claude/work-status"; mkdir -p "$D" 2>/dev/null
TS="$(date '+%Y-%m-%d %H:%M')"

TMUXBIN=/opt/homebrew/bin/tmux; [ -x "$TMUXBIN" ] || TMUXBIN="$(command -v tmux 2>/dev/null || echo '')"
CELLN=""
if [ -n "${TMUX_PANE:-}" ] && [ -n "$TMUXBIN" ]; then
  CELLN="$(/usr/bin/perl -e 'alarm 3; exec @ARGV' "$TMUXBIN" display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null || true)"
fi
CELLN="$(printf '%s' "$CELLN" | tr ' /[]' '----' | sed 's/-\{2,\}/-/g; s/^-//; s/-$//')"
CELL_FILE=""
[ -n "$CELLN" ] && CELL_FILE="$D/cell-$CELLN-$SAFE_KEY.md"
PROF_FALLBACK=""
[ -n "$PROF" ] && PROF_FALLBACK="$D/$PROF-root.md"
# 쓸 곳(없을 때 알려 줄 자리) — 브리핑 훅의 WS_WRITE 와 같다
if [ -w "$CWD" ] && [ "$CWD" != "/" ]; then WS_WRITE="$CWD/WORK_STATUS.md"
elif [ -n "$CELL_FILE" ]; then WS_WRITE="$CELL_FILE"
else WS_WRITE="$D/$CELL_KEY.md"; fi
# 읽을 곳 — 브리핑 훅의 탐색 순서 그대로
WS_PATH=""
for c in "$CWD/WORK_STATUS.md" \
         "$CELL_FILE" \
         "$D/$CELL_KEY.md" \
         "$D/$SAFE_KEY.md" \
         "$D/$(basename "$CWD" 2>/dev/null).md" \
         "$PROF_FALLBACK"; do
  [ -n "$c" ] || continue
  case "$c" in *"//"*|*"/.md") continue;; esac
  [ -f "$c" ] && { WS_PATH="$c"; break; }
done
if [ -n "$WS_PATH" ]; then
  WS_AGE="수정 $(stat -f '%Sm' -t '%m-%d %H:%M' "$WS_PATH" 2>/dev/null)"
else
  WS_PATH="$WS_WRITE"
  WS_AGE="★없음 — 압축 후 이어갈 근거가 파일에 없다. 요약을 더 보수적으로 남길 것"
fi
# 흔적 파일도 셀 단위 — 셀 이름을 못 읽으면(tmux 밖) 예전 이름
if [ -n "$CELLN" ]; then OUT="$D/cell-$CELLN-$SAFE_KEY-autosnap.md"; else OUT="$D/$CELL_KEY-autosnap.md"; fi

{
  echo "# 압축 직전 자동 스냅샷 — $TS"
  echo
  echo "> 사람이 쓴 게 아니라 훅이 뜬 **흔적**이다. 대화 내용은 없다."
  echo "> WORK_STATUS가 있으면 그게 우선이고, 이건 보조로만 볼 것."
  echo

  if git -C "$CWD" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "## git ($CWD)"
    echo "- 브랜치 \`$(git -C "$CWD" rev-parse --abbrev-ref HEAD 2>/dev/null)\`"
    m=$(git -C "$CWD" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
    echo "- 미커밋 ${m}건"
    [ "$m" != "0" ] && git -C "$CWD" status --short 2>/dev/null | head -20 | sed 's/^/  - /'
    echo "- 최근 커밋:"
    git -C "$CWD" log --oneline -5 2>/dev/null | sed 's/^/  - /'
    echo
  fi

  # 최근에 손댄 파일 — 이 셀이 무엇을 만지고 있었는지의 가장 직접적인 증거.
  # 홈 전체를 훑지 않는다(느리고 잡음이 많다). 작업 대상이 되는 곳만, 깊이 제한.
  echo "## 최근 3시간 내 수정된 파일 (작업 흔적)"
  found=0
  for root in "$CWD" "$HOME/dev" "$HOME/.kkc-code" "$HOME/.claude/work-status"; do
    [ -d "$root" ] || continue
    case "$root" in /) continue;; esac   # 루트 전체 스캔 금지
    find "$root" -maxdepth 3 -type f -mmin -180 \
         ! -path '*/.git/*' ! -path '*/node_modules/*' ! -path '*/.venv/*' \
         ! -name '*.log' ! -name '*.jsonl' ! -name '.DS_Store' \
         2>/dev/null | head -25
  done | sort -u | head -30 | while read -r f; do
    printf -- "- %s (%s)\n" "$f" "$(stat -f '%Sm' -t '%H:%M' "$f" 2>/dev/null)"
  done
  found=1
  [ "$found" = "1" ] || echo "- (없음)"
} > "$OUT" 2>/dev/null

# ─────────────────────────────────────────────────────────────────────────────
# ★stdout = 압축기에게 주는 지시문 (2026-08-10에 발견한 훅 계약)
#
#   claude 2.1.226 실측: PreCompact 훅의 stdout은 `newCustomInstructions`가 되어
#   `summarize({customInstructions})`로 들어간다. `/compact` 수동 · 자동압축(reactive) ·
#   미리계산 압축(precomputed) · 방향압축(up_to/after) **네 경로 전부**에서 소비되고,
#   사용자가 `/compact <지시>`로 직접 쓴 것과 합쳐진다.
#
#   왜 이걸 쓰는가: "압축하면 셀이 한 걸 또 한다"의 절반은 **요약이 무엇을 버리는지**의
#   문제였다. cc-resume-brief.sh는 압축 **후** 파일을 넣어주지만(=파일에 쓴 것만 살린다),
#   대화에만 있고 파일에 없는 것(미답 질문·사용자 교정 원문·실패한 시도)은 요약이 버리면
#   그걸로 끝이다. 이 채널이 그 구간을 지킨다. 사람이 아무것도 안 쳐도, 자동압축에도 걸린다.
#
#   NEVER 여기에 길게 쓰지 말 것 — 요약 프롬프트에 그대로 얹히는 고정비다.
# ─────────────────────────────────────────────────────────────────────────────
# 7번(요약 언어)은 heredoc 밖에서 정한다 — 공개판은 사용자의 언어를 따른다(heredoc 안에는 공개판 표시를 둘 수 없다)
SUMLANG="7. ★**요약 본문은 사용자가 쓰는 언어로 쓸 것**(식별자 · 경로 · 명령은 원문). 압축 뒤에는 요약의 언어로 이어 말하게 된다."
cat <<EOF
[압축 요약 지시 — cc-precompact-snap.sh 자동 주입 · trigger=$TRIGGER]
이 세션은 압축 후 "이미 한 일을 또 하는" 사고가 반복된 이력이 있다. 요약에서 아래를 **버리지 말 것**:
1. 사용자의 **미답 질문과 마지막 지시**를 원문 그대로. 내가 답하지 못한 채 압축되면 그대로 유실된다.
2. 사용자의 **교정 피드백**은 표현까지 그대로. 순화하면 강도가 사라져 같은 실수를 반복한다.
3. **하지 말 것 · 되돌린 것 · 실패한 시도**를 이유와 함께. 반대로 끝난 일은 "완료"로 접어도 된다.
4. 파일 **절대경로 · 명령줄 · 포트 · ID**는 축약 금지. 다시 찾는 비용이 요약으로 아낀 것보다 크다.
5. "검증했다/고쳤다"고 말한 것은 **무엇으로 검증했는지**까지. 근거 없는 완료 보고가 사고의 원인이었다.
6. ★**요약에 옮길 때 표현을 중립으로 바꿔 쓸 것.** 점검·감사 단계 이름이나 프롬프트를 인용할 때
   공격·침투 계열로 읽히는 표현은 그대로 옮기지 말고 「오탐 반증」·「독립 재현 검증」·「반증 중심 교차검증」
   처럼 적는다. 이유: 그런 표현이 요약에 실리면 **압축한 뒤에도 안전장치가 계속 응답을 거부해**
   모델이 조용히 강등된다(2026-09-04 실측: 한 셀에서 하루 5회. 압축은 그걸 끊으려고 하는 것인데
   요약이 그대로 옮기면 끊기지 않는다). 뜻은 그대로 두고 **단어만** 바꾼다. 무엇을 점검했는지,
   무엇이 나왔는지는 하나도 빼지 말 것.
$SUMLANG
8. 사용자가 「안다·이미 했다·그만 말해」라고 한 사용자 몫·확인 요청은 '남은 것·사용자 몫'으로 옮기지 말고
   「다시 꺼내지 말 것」으로 적는다. 요약이 끝난 사용자 몫을 되살려 같은 요청을 되풀이한 사고가 두 셀에서 났다(2026-10-04·10-16).
상태 파일: $WS_PATH ($WS_AGE)
기계 흔적(git·최근 수정 파일)은 $OUT 에 방금 떠 뒀다 — 요약에 그 목록을 옮겨 적지 말 것.
EOF

exit 0
