#!/bin/bash
. "$(dirname "$0")/cell-pane-env.sh" 2>/dev/null || true
[ -n "${WEBTERM_NOTIFY:-}" ] || exit 0   # 공개판: KKC CODE 셀에서만 돈다(허브 밖에서 쓰는 Claude Code 세션의 압축 · 시작을 건드리지 않는다)
set -u
[ -n "${KKC_NO_HOOKS:-}" ] && exit 0
case "${CLAUDE_CODE_ENTRYPOINT:-}" in sdk-*) exit 0;; esac
CWD="${CLAUDE_PROJECT_DIR:-$PWD}"

# 훅 입력(JSON)이 stdin으로 온다 — source(startup/resume/clear/compact)로 상황을 구분한다.
# 파싱에 실패해도 브리핑은 낸다(정보가 없다고 침묵하면 이 훅의 존재 이유가 사라진다).
HOOK_IN="$(cat 2>/dev/null || true)"
SRC="$(printf '%s' "${HOOK_IN}" | /usr/bin/python3 -c '
import sys,json
try:
    d=json.load(sys.stdin); print(d.get("source") or d.get("trigger") or "")
except Exception: print("")
' 2>/dev/null)"
case "$SRC" in
  compact|auto|manual) WHY="**직전에 컨텍스트가 압축됐다.** 대화 앞부분은 요약으로 대체됐고 세부는 사라졌다." ;;
  clear)               WHY="**/clear로 대화를 비웠다.** 이전 맥락은 남아 있지 않다." ;;
  resume)              WHY="세션을 재개했다. 중간이 비어 있을 수 있다." ;;
  startup)             WHY="새 세션이다." ;;
  *)                   WHY="컨텍스트가 새로 시작됐다(사유 미상)." ;;
esac
MAX_WS_BYTES=3500
MAX_BRIEF_CHARS=7500    # ★ws-curate.py 의 HOOK_MAX 와 같아야 한다 — 어긋나면 재단기는 옛 한도로 줄이고 훅은 새 한도로 고른다
MAX_OUT_CHARS=9700      # 출력 전체 상한(1만 자에 300자 여유) — 넘으면 끝의 맞춤기가 줄이고 줄이기 전 전문을 파일로 남긴다

# ── 출력 버퍼 — 전체를 모았다가 끝에서 1만 자 안으로 맞춘다 ─────────────────────
# 갈래 표식(\037SEC:이름 · 맞춤기가 지운다)을 사이사이 찍어 두면 덜 중요한 갈래부터 뒤에서 줄인다:
#   자동 스냅샷 → 프로젝트 brief → git → BRIEF 뒷부분 → 기타 경고. 머리·WORK_STATUS 머리·꼬리(언어 규칙)는 안 줄인다.
# ★EXIT 트랩으로 내보낸다 — set -u 로 중간에 죽어도 모은 것은 나간다(버퍼 때문에 침묵하면 이 훅의 존재 이유가 사라진다).
# ★맞춤기를 $( ) 안 heredoc 으로 두지 말 것 — /bin/bash 3.2 는 그 안의 따옴표·괄호를 잘못 읽는다. 파일로 받는다.
_OUT_BUF="$(/usr/bin/mktemp -t ccbrief 2>/dev/null || true)"
_sec() { [ -n "${_OUT_BUF:-}" ] && printf '\037SEC:%s\n' "$1"; return 0; }
_brief_flush() {
  [ -n "${_OUT_BUF:-}" ] && [ -f "${_OUT_BUF:-}" ] || return 0
  exec 1>&3 3>&-
  local _key _full
  _key="${CELLN:-}"; [ -n "$_key" ] || _key="${CELL_KEY:-misc}"
  _full="$HOME/.claude/work-status/.brief-full-$_key.txt"
  # 손으로 돌린 실행(검증)은 진짜 훅이 남긴 전문을 덮지 않는다 — .resolved 마커와 같은 이유(아래 113줄 근처 주석)
  case "${HOOK_IN:-}" in *hook_event_name*) : ;; *) _full="$HOME/.claude/work-status/.brief-full-$_key.manual.txt" ;; esac
  /usr/bin/python3 - "$_OUT_BUF" "$_full" "${MAX_OUT_CHARS:-9700}" > "$_OUT_BUF.fit" 2>/dev/null <<'PYEOF'
import os, sys
buf, full, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
U = lambda s: len(s.encode("utf-16-le")) // 2
chunks = [["head", []]]
for l in open(buf, encoding="utf-8", errors="replace").read().split("\n"):
    if l.startswith("\x1fSEC:") and len(l) <= 24:
        chunks.append([l[5:], []])
    else:
        chunks[-1][1].append(l)
def text(cs=None):
    return "\n".join("\n".join(c[1]) for c in (chunks if cs is None else cs) if c[1])
whole = text()
if U(whole) <= limit:
    sys.stdout.write(whole); sys.exit(0)
ref = None
try:
    tmp = "%s.tmp%d" % (full, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f: f.write(whole)
    os.replace(tmp, full); ref = full
except Exception:
    pass
NOTE_MAX = 260                      # 맨 위 안내 한 줄 몫을 먼저 비워 둔다
LABEL = {"snap": "자동 스냅샷", "pbrief": "프로젝트 자가 브리핑", "git": "git 상태", "brief": "BRIEF", "misc": "기타 경고"}
cut = []
def trim(name, need):
    for c in reversed([c for c in chunks if c[0] == name]):
        L = c[1]; prot = set()
        for i, l in enumerate(L):
            if l.startswith("--- "): prot.add(i); break      # 갈래 머리줄은 남긴다
        nz = [i for i, l in enumerate(L) if l.strip()]
        if nz and L[nz[-1]].startswith("📦 "): prot.add(nz[-1])   # BRIEF 끝의 📦 요약 줄은 남긴다
        mark_len = U("…(%s 뒷부분 999줄을 줄였다 — 전문: %s)" % (LABEL[name], ref or "위 경로")) + 1
        rem = [i for i in range(len(L)) if i not in prot]
        gone, got = [], 0
        while rem and got < need + mark_len:
            i = rem.pop(); gone.append(i); got += U(L[i]) + 1
        if got <= mark_len: continue                        # 줄여도 표시 줄보다 작으면 손대지 않는다
        g = set(gone); at = min(gone)
        keep = [l for i, l in enumerate(L) if i not in g]
        keep.insert(at, "…(%s 뒷부분 %d줄을 줄였다 — 전문: %s)" % (LABEL[name], len(gone), ref or "위 경로"))
        c[1] = keep
        if LABEL[name] not in cut: cut.append(LABEL[name])
        need -= got - mark_len
        if need <= 0: return
for name in ("snap", "pbrief", "git", "brief", "misc"):
    over = U(text()) - (limit - NOTE_MAX)
    if over <= 0: break
    trim(name, over)
if "BRIEF" in cut:
    note = "📄 **1만 자 한도 때문에 BRIEF 뒷부분까지 줄였다 — 이어가기 전에 줄이기 전 전문을 먼저 Read 할 것: `%s`**" % (ref or "(전문 파일을 못 썼다 · 아래 WORK_STATUS 경로를 직접 열 것)")
else:
    note = "📄 1만 자 한도 때문에 %s을 줄였다(BRIEF 는 온전하다) — 줄이기 전 전문: `%s`" % ("·".join(cut) or "일부", ref or "(전문 파일을 못 썼다)")
h = chunks[0][1]; h.insert(1 if h else 0, note)
if U(text()) > limit:               # 마지막 수단 — 꼬리(언어 규칙 등)만은 지키고 그 앞을 자른다
    foot = [c for c in chunks if c[0] == "foot"]; rest = [c for c in chunks if c[0] != "foot"]
    ft = text(foot); room = limit - U(ft) - 120; out, acc = [], 0
    for l in text(rest).split("\n"):
        if acc + U(l) + 1 > room: break
        out.append(l); acc += U(l) + 1
    out.append("…(여기서 잘랐다 — 전문: %s)" % (ref or "위 경로"))
    sys.stdout.write("\n".join(out) + ("\n" + ft if ft else "")); sys.exit(0)
sys.stdout.write(text())
PYEOF
  if [ "$?" = 0 ] && [ -s "$_OUT_BUF.fit" ]; then cat "$_OUT_BUF.fit"
  else awk 'substr($0,1,5)!="\037SEC:"' "$_OUT_BUF"; fi   # 맞춤기가 죽어도 모은 것은 낸다(표식만 지운다)
  rm -f "$_OUT_BUF" "$_OUT_BUF.fit"
}
[ -n "$_OUT_BUF" ] && { exec 3>&1 1>"$_OUT_BUF"; trap _brief_flush EXIT; }

echo "=== 세션 이어가기 브리핑 (cc-resume-brief.sh 자동 주입) ==="
echo "$WHY"
echo "아래는 훅이 파일에서 직접 읽어 넣은 사실이다. **추측으로 이어가지 말고 여기서 출발할 것.**"
echo "작업 디렉토리: $CWD"
echo

case "$SRC" in
  resume|startup)
    _WFP="$HOME/.kkc-code/wf-pending.py"
    if [ -f "$_WFP" ]; then
      _WFS="$(printf '%s' "${HOOK_IN}" | /usr/bin/python3 -c '
import sys,json
try:
    d=json.load(sys.stdin); print(d.get("transcript_path") or d.get("session_id") or "")
except Exception: print("")
' 2>/dev/null)"
      if [ -n "$_WFS" ]; then
        _WFB="$(/usr/bin/python3 "$_WFP" --session "$_WFS" --max-age 48 --brief 2>/dev/null)"
        [ -n "$_WFB" ] && printf '%s\n\n' "$_WFB"
      fi
    fi ;;
esac

SAFE_KEY="$(printf '%s' "$CWD" | sed 's#^/##; s#/#-#g')"; [ -n "$SAFE_KEY" ] || SAFE_KEY="root"
PROF="$(basename "${CLAUDE_CONFIG_DIR:-}" 2>/dev/null)"
case "$PROF" in ""|"."|"/") PROF="" ;; esac
[ -n "$PROF" ] && CELL_KEY="$PROF-$SAFE_KEY" || CELL_KEY="$SAFE_KEY"
# 쓸 곳: 프로젝트 루트가 쓰기 가능하면 거기, 아니면(=cwd가 / 인 셀) 프로필별 폴백.
#   "/WORK_STATUS.md 를 만들어라"는 쓰기 불가 경로라 지시 자체가 무효였다.
if [ -w "$CWD" ] && [ "$CWD" != "/" ]; then WS_WRITE="$CWD/WORK_STATUS.md"
else WS_WRITE="$HOME/.claude/work-status/$CELL_KEY.md"; fi
PROF_FALLBACK=""
[ -n "$PROF" ] && PROF_FALLBACK="$HOME/.claude/work-status/$PROF-root.md"

TMUXBIN=/opt/homebrew/bin/tmux; [ -x "$TMUXBIN" ] || TMUXBIN="$(command -v tmux 2>/dev/null || echo '')"
CELLN=""
if [ -n "${TMUX_PANE:-}" ] && [ -n "$TMUXBIN" ]; then
  CELLN="$(/usr/bin/perl -e 'alarm 3; exec @ARGV' "$TMUXBIN" display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null || true)"
fi
# 파일명 안전화: 공백·슬래시·대괄호 → '-'. 결과가 비면 셀 키를 쓰지 않는다(추측 금지).
CELLN="$(printf '%s' "$CELLN" | tr ' /[]' '----' | sed 's/-\{2,\}/-/g; s/^-//; s/-$//')"
CELL_FILE=""
[ -n "$CELLN" ] && CELL_FILE="$HOME/.claude/work-status/cell-$CELLN-$SAFE_KEY.md"
if [ -n "$CELL_FILE" ] && [ "$WS_WRITE" = "$HOME/.claude/work-status/$CELL_KEY.md" ]; then
  WS_WRITE="$CELL_FILE"
fi

WS=""
for c in "$CWD/WORK_STATUS.md" \
         "$CELL_FILE" \
         "$HOME/.claude/work-status/$CELL_KEY.md" \
         "$HOME/.claude/work-status/$SAFE_KEY.md" \
         "$HOME/.claude/work-status/$(basename "$CWD" 2>/dev/null).md" \
         "$PROF_FALLBACK"; do
  [ -n "$c" ] || continue
  case "$c" in *"//"*|*"/.md") continue;; esac
  [ -f "$c" ] && { WS="$c"; break; }
done

case "$HOOK_IN" in
  *hook_event_name*)
    _RESBODY="$(printf 'CWD=%s\nWS_READ=%s\nWS_WRITE=%s\nCELL=%s\nAT=%s\n' \
                "$CWD" "${WS:-(없음)}" "$WS_WRITE" "${CELLN:-(못읽음)}" "$(date '+%Y-%m-%d %H:%M:%S')")"
    [ -n "$CELLN" ] && printf '%s\n' "$_RESBODY" > "$HOME/.claude/work-status/.resolved-cell-$CELLN" 2>/dev/null
    _RES="$HOME/.claude/work-status/.resolved-${PROF:-noprofile}"
    printf '%s\n' "$_RESBODY" > "$_RES" 2>/dev/null
    # ★셀↔계정 이력 대장. 이게 있어야 "이 셀이 예전에 어느 계정이었는지"를 나중에 알 수 있다.
    #   계정을 갈아끼운 뒤에는 아무도 기억하지 못하기 때문에, 갈아끼우는 그 순간 기록해 두는 것이
    #   유일한 방법이다. (append-only · 같은 조합은 한 번만)
    if [ -n "$CELLN" ] && [ -n "$PROF" ]; then
      _REG="$HOME/.claude/work-status/.cell-profiles.tsv"
      _LINE="$(printf '%s\t%s\t%s' "$CELLN" "$PROF" "$SAFE_KEY")"
      grep -qxF "$_LINE" "$_REG" 2>/dev/null || printf '%s\n' "$_LINE" >> "$_REG" 2>/dev/null
    fi
    if [ -n "$WS" ] && [ -f "$WS" ]; then
      _SNAPD="$HOME/.claude/work-status/.snapshots"
      mkdir -p "$_SNAPD" 2>/dev/null
      _SKEY="$(printf '%s' "$WS" | sed 's#^/##; s#/#-#g; s#\.md$##')"
      _NEWEST="$(ls -t "$_SNAPD/$_SKEY".*.md 2>/dev/null | head -1)"
      if [ -z "$_NEWEST" ] || ! cmp -s "$WS" "$_NEWEST"; then
        # ★PID를 붙인다 — 같은 초에 두 번 뜨면 파일명이 겹쳐 앞의 것을 덮는다(실측: 회전 시험에서
        #   15회 중 3개만 남았다). 실제로는 세션당 1회라 드물지만, 덮어쓰기는 조용해서 위험하다.
        cp -p "$WS" "$_SNAPD/$_SKEY.$(date '+%Y%m%d-%H%M%S')-$$.md" 2>/dev/null
        ls -t "$_SNAPD/$_SKEY".*.md 2>/dev/null | tail -n +13 | while IFS= read -r _old; do
          [ -n "$_old" ] && rm -f "$_old"
        done
      fi
    fi ;;
esac
# ★계정 갈아끼우기로 흩어진 이 셀의 옛 기록을 **가리킨다**(합치지는 않는다 — 델타 철칙).
#   대장에 이 셀이 지나온 프로필들이 남아 있으므로, 그 이름으로 된 파일 중 실재하는 것만 짚어준다.
_REG="$HOME/.claude/work-status/.cell-profiles.tsv"
if [ -n "$CELLN" ] && [ -f "$_REG" ]; then
  _OTHERS=""
  while IFS="$(printf '\t')" read -r _c _p _k; do
    [ "$_c" = "$CELLN" ] || continue
    _f="$HOME/.claude/work-status/$_p-$_k.md"
    [ -f "$_f" ] || continue
    [ "$_f" = "$WS" ] && continue
    _OTHERS="$_OTHERS
   · $_f (계정 $_p 시절)"
  done < "$_REG"
  if [ -n "$_OTHERS" ]; then
    echo "ℹ️ **이 셀($CELLN)의 이전 계정 시절 기록이 따로 있다** — 계정을 갈아끼우면서 파일명이 바뀐 것이다."
    echo "   지금 주제의 앞부분이 안 보이면 여기를 열 것(합치지는 말 것 — 그 파일에 그대로 두고 참조한다):$_OTHERS"
    echo
  fi
fi
case "$SRC" in compact|auto|manual)
  _sec pins
  [ -f "$HOME/.kkc-code/owner-pins.py" ] && { printf '%s' "$HOOK_IN" | /usr/bin/python3 "$HOME/.kkc-code/owner-pins.py" show 2>/dev/null && echo; }
  if [ -f "$HOME/.kkc-code/owner-pins.py" ] && [ -n "$WS" ]; then
    _RM=""
    case "${CELLN:-}" in KKC-CODE|KKC-Code) for _r in "$HOME/dev/kkc-code/ROADMAP.md" "$HOME/kkc-code/ROADMAP.md"; do [ -f "$_r" ] && { _RM="$_r"; break; }; done ;; esac   # 작업 폴더가 / 인 셀 — 다음 일 정본이 레포에 있다
    [ -z "$_RM" ] && [ -f "$CWD/ROADMAP.md" ] && _RM="$CWD/ROADMAP.md"
    _ARC="$HOME/.claude/work-status/$(basename "$CWD")-archive"   # 프로젝트 셀이 끝난 절을 옮기는 곳(kkc-checkpoint 2-1) · 작업 폴더가 / 이면 「/-archive」라 없는 경로
    _ASKS="$(printf '%s' "$HOOK_IN" | /usr/bin/python3 "$HOME/.kkc-code/owner-pins.py" asks "$WS" "${WS%.md}.history.md" "$_ARC" ${_RM:+"$_RM"} 2>/dev/null)"
    [ -n "$_ASKS" ] && printf '%s\n\n' "$_ASKS"
  fi ;;
esac
_sec ws
if [ -n "$WS" ]; then
  if [ "$WS" != "$WS_WRITE" ] && [ "$WS" = "$HOME/.claude/work-status/$SAFE_KEY.md" ] && [ -n "$PROF" ]; then
    echo "ℹ️ 아래는 cwd가 같은 **여러 셀이 공유하는** 파일이다 — 다른 셀 내용일 수 있다."
    echo "   이 셀 전용으로 쓰려면 \`$WS_WRITE\` 에 쓸 것."
  fi
  if [ "$WS" != "$WS_WRITE" ] && [ -n "$PROF" ] \
     && { [ "$WS" = "$HOME/.claude/work-status/$CELL_KEY.md" ] || [ "$WS" = "$PROF_FALLBACK" ]; }; then
    echo "⚠️ **아래는 계정($PROF) 단위 파일이라 이 셀($CELLN) 것이 아닐 수 있다.**"
    echo "   같은 계정을 쓰는 다른 셀의 주제일 수 있으니, 내용이 지금 하는 일과 다르면 **그대로 믿지 말고 물어볼 것.**"
    echo "   이 셀 전용으로 쓰려면 \`$WS_WRITE\` 에 쓸 것(\`kkc-checkpoint\` 스킬이 그 이름으로 쓴다)."
  fi
  n=$(wc -l < "$WS" | tr -d ' '); b=$(wc -c < "$WS" | tr -d ' ')
  echo "--- WORK_STATUS ($WS · ${n}줄 ${b}B · 수정 $(stat -f '%Sm' -t '%m-%d %H:%M' "$WS")) ---"
  if [ "${b:-0}" -gt 20480 ]; then
    echo "🧹 상태 파일이 $((b / 1024))KB 다(상한 20KB) — 이번에 끝난 줄을 이력 파일로 옮길 것(지우지 말고 옮김 · \`kkc-checkpoint\` 스킬). 넘친 부분은 압축 뒤 아무도 안 읽는다."
  fi
  _CUR="$HOME/.kkc-code/ws-curate.py"
  if grep -q 'BRIEF:START' "$WS" 2>/dev/null; then
    _bc=""
    [ -f "$_CUR" ] && _bc="$(/usr/bin/python3 "$_CUR" "$WS" --measure 2>/dev/null)"
    case "$_bc" in ''|*[!0-9]*) _bc=0 ;; esac
    if [ "$_bc" -gt "$MAX_BRIEF_CHARS" ]; then
      echo "🔴 **BRIEF 구간이 상한을 넘었다 — ${_bc}자 / ${MAX_BRIEF_CHARS}자(📦 목록 제외).** 아래는 갈래 우선순위로 고른 것이다."
      echo "   끝난 🔴 절은 제목만 ✅(이력)으로 바꾸고 \`python3 ~/.kkc-code/ws-curate.py <이 파일> --apply\` (내용은 지우지 말 것)."
    elif [ "$((_bc * 100 / MAX_BRIEF_CHARS))" -ge 80 ]; then
      echo "🟠 BRIEF ${_bc}자 / ${MAX_BRIEF_CHARS}자 — 여유 $((MAX_BRIEF_CHARS - _bc))자. 넘으면 갈래 우선순위로 골라 넣는다."
    fi
  elif [ "$b" -gt "$MAX_WS_BYTES" ] 2>/dev/null; then
    echo "🔴 **이 파일은 앞 ${MAX_WS_BYTES}B만 주입됐다 — 뒤 $((b - MAX_WS_BYTES))B(약 $(((b - MAX_WS_BYTES) * 100 / b))%)가 잘려 나갔다.**"
    echo "   BRIEF 표시가 없어서다. 살아남아야 할 절을 <!-- BRIEF:START --> … <!-- BRIEF:END --> 로 감싸면"
    echo "   **위치·크기와 무관하게** 들어온다(합 ${MAX_BRIEF_CHARS}자까지). ★이 경고가 보이면 그 자리에서 표시할 것."
  fi
  _sec brief
  if grep -q 'BRIEF:START' "$WS" 2>/dev/null; then
    _emit=""
    [ -f "$_CUR" ] && _emit="$(/usr/bin/python3 "$_CUR" "$WS" --emit-brief --budget "$MAX_BRIEF_CHARS" 2>/dev/null)"
    if [ -n "$_emit" ]; then
      printf '%s\n' "$_emit"
      _sec wstail
      [ "${_bc:-0}" -gt "$MAX_BRIEF_CHARS" ] && echo "…(BRIEF가 상한을 넘어 **갈래 우선순위로 골라** 넣었다: 하지말것 → 지금·다음 → 미해결 → 지도 → 완료. 빠진 절은 바로 위 📦 줄에 있다.)"
    else
      # 폴백 — 표시 구간을 파일 순서대로(📦 목록만 빼고 끝에 개수 한 줄). 길면 끝의 맞춤기가 뒷부분을 줄인다.
      awk '/WSCURATE:PTR:START/{p=1;next} /WSCURATE:PTR:END/{p=0;next}
           /BRIEF:START/{on=1;next} /BRIEF:END/{on=0;next}
           p { if ($0 ~ /^- /) n++; next }
           on { print }
           END { if (n) printf "📦 BRIEF 밖으로 내린 절 %d개 — 제목·크기 목록은 이 파일의 「📦 BRIEF 밖으로 내린 절」에 있다(관련 작업 전에 그 절을 연다).\n", n }' "$WS"
      _sec wstail
    fi
    echo "…(위는 이 파일에서 **BRIEF로 표시된 구간**만이다. 전문 $(wc -c <"$WS" | tr -d ' ')B는 위 경로에 있다.)"
  else
    # 줄 경계에서 자른다(문장 중간에서 끊기면 오해를 부른다)
    awk -v lim="$MAX_WS_BYTES" '{ t+=length($0)+1; if(t>lim){ print "…(여기서 잘림 — 전문은 위 경로를 Read할 것. ★중요한 절이 이 아래 있으면 그 절을 <!-- BRIEF:START --> … <!-- BRIEF:END --> 로 감싸면 다음부터 여기 들어온다)"; exit } print }' "$WS"
    _sec wstail
  fi
  # ★신선도 판정 — 낡은 WORK_STATUS는 "없음"보다 위험하다(틀린 걸 사실로 믿게 만든다).
  #   마지막 커밋 시각과 대조해 뒤처졌으면 그렇게 말한다.
  if git -C "$CWD" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    ws_t=$(stat -f %m "$WS" 2>/dev/null || echo 0)
    cm_t=$(git -C "$CWD" log -1 --format=%ct 2>/dev/null || echo 0)
    if [ "$cm_t" -gt "$ws_t" ] 2>/dev/null; then
      echo
      echo "⚠️ **이 WORK_STATUS는 마지막 커밋보다 오래됐다**(파일 $(date -r "$ws_t" '+%m-%d %H:%M') < 커밋 $(date -r "$cm_t" '+%m-%d %H:%M'))."
      echo "   그 사이 한 일이 여기 안 적혀 있다. 믿기 전에 아래 git log와 대조하고, **작업을 이어가기 전에 갱신할 것**."
    fi
  fi
else
  echo "--- WORK_STATUS 없음 ---"
  echo "★이 작업의 진행 상태를 적어둔 파일이 없다. **무엇을 하던 중이었는지 모른다는 뜻이다.**"
  echo "  지어내서 이어가지 말고, 아래 git 신호로도 불충분하면 사용자에게 직접 물어볼 것."
  echo "★그리고 **지금 진행 중인 일이 있으면 먼저 \`$WS_WRITE\`를 만들고 이어갈 것.**"
  echo "  (이 지시는 매 압축·초기화마다 이 블록으로 다시 주입된다 — 잊혀서 되돌이표가 되지 않도록 훅에 태웠다.)"
fi

if [ -n "$CELLN" ]; then SNAP="$HOME/.claude/work-status/cell-$CELLN-$SAFE_KEY-autosnap.md"
else SNAP="$HOME/.claude/work-status/$CELL_KEY-autosnap.md"; fi
_sec snap
if [ -f "$SNAP" ]; then
  show=0
  if [ -z "$WS" ]; then show=1
  else
    s_t=$(stat -f %m "$SNAP" 2>/dev/null || echo 0); w_t=$(stat -f %m "$WS" 2>/dev/null || echo 0)
    [ "$s_t" -gt "$w_t" ] 2>/dev/null && show=1
  fi
  if [ "$show" = "1" ]; then
    echo
    echo "--- 압축 직전 자동 스냅샷 (기계가 뜬 흔적 · 수정 $(stat -f '%Sm' -t '%m-%d %H:%M' "$SNAP")) ---"
    awk 'NR<=45' "$SNAP"
    echo "(전문: $SNAP)"
  fi
fi
echo

_sec pbrief
BRIEF_CMD=""
if [ -f "$CWD/scripts/brief.mjs" ]; then BRIEF_CMD="node scripts/brief.mjs"
elif [ -x "$CWD/.claude-brief" ]; then BRIEF_CMD="./.claude-brief"
elif [ -f "$CWD/package.json" ] && grep -q '"brief"[[:space:]]*:' "$CWD/package.json" 2>/dev/null; then
  BRIEF_CMD="npm run -s brief"
fi
if [ -n "$BRIEF_CMD" ]; then
  _PB_URL="$(/usr/bin/git -C "$CWD" remote get-url origin 2>/dev/null || true)"
  _pb_ok=""
  if [ -f "$HOME/.kkc-code/brief-trusted-owners" ]; then
    while IFS= read -r _o || [ -n "$_o" ]; do
      _o="$(printf '%s' "$_o" | tr -d '[:space:]')"
      case "$_o" in ''|'#'*) continue;; esac
      case "$_PB_URL" in "https://github.com/$_o/"*|"git@github.com:$_o/"*|"ssh://git@github.com/$_o/"*) _pb_ok=1;; esac   # 맨 앞부터 맞춘다(가운데만 맞으면 남의 주소도 통과)
    done < "$HOME/.kkc-code/brief-trusted-owners"
  fi
  if [ -z "$_pb_ok" ]; then
    echo "ℹ️ 이 폴더의 brief(\`$BRIEF_CMD\`)는 믿는 GitHub 주인 목록(~/.kkc-code/brief-trusted-owners · 한 줄에 하나)에 없어 실행하지 않았다(보안 · 셀을 여는 것만으로 남의 코드가 돌지 않게)."; echo
    BRIEF_CMD=""
  fi
fi
PROJ_BRIEF_OK=0
if [ -n "$BRIEF_CMD" ]; then
  PB_OUT="$(/usr/bin/python3 - "$CWD" "$BRIEF_CMD" <<'PYEOF' 2>/dev/null
import subprocess,sys
cwd,cmd=sys.argv[1],sys.argv[2]
try:
    r=subprocess.run(cmd,shell=True,cwd=cwd,capture_output=True,text=True,timeout=10)
    sys.stdout.write(r.stdout[:14000] if r.returncode==0 else "")
except Exception: pass
PYEOF
)"
  if [ -n "$PB_OUT" ]; then
    PROJ_BRIEF_OK=1
    echo "--- 프로젝트 자가 브리핑 (\`$BRIEF_CMD\` 실행 결과 · 매번 새로 계산된다) ---"
    printf '%s\n' "$PB_OUT"
    echo
  else
    echo "⚠️ 이 프로젝트의 brief(\`$BRIEF_CMD\`)가 실패했다 — 상태를 계산하지 못했으니 직접 확인할 것."
    echo
  fi
fi

CELL_MAP_CMD=""
case "${CELLN:-}" in
  "KKC-CODE") CELL_MAP_CMD="$HOME/dev/kkc-code/tools/kkc-status.py" ;;
esac
if [ -n "$CELL_MAP_CMD" ] && [ -f "$CELL_MAP_CMD" ]; then
  CM_OUT="$(/usr/bin/python3 - "$CELL_MAP_CMD" <<'PYEOF' 2>/dev/null
import subprocess,sys
try:
    r=subprocess.run(["/usr/bin/python3",sys.argv[1]],capture_output=True,text=True,timeout=8)
    sys.stdout.write(r.stdout[:3000] if r.returncode in (0,1) else "")
except Exception: pass
PYEOF
)"
  if [ -n "$CM_OUT" ]; then
    echo "--- 셀 운영 지도 (\`$(basename "$CELL_MAP_CMD")\` · 지금 잰 숫자 · ⛔ 부터 보고 다음 일은 ROADMAP 에서) ---"
    printf '%s\n' "$CM_OUT"
    echo
  else
    echo "⚠️ 셀 운영 지도(\`$CELL_MAP_CMD\`)가 실패했다 — 숫자를 못 쟀으니 직접 돌려 볼 것."
    echo
  fi
fi

# ── ② git: 실제로 무엇이 바뀌어 있나 (말보다 정확한 진행 증거) ──────────
# 프로젝트 brief가 이미 git을 냈으면 중복이라 건너뛴다.
_sec git
if [ "$PROJ_BRIEF_OK" = "1" ]; then :
elif git -C "$CWD" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "--- git 상태 ---"
  b=$(git -C "$CWD" rev-parse --abbrev-ref HEAD 2>/dev/null)
  m=$(git -C "$CWD" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
  echo "브랜치 $b · 미커밋 ${m}건"
  [ "$m" != "0" ] && git -C "$CWD" status --short 2>/dev/null | head -15
  echo "최근 커밋:"
  git -C "$CWD" log --oneline -3 2>/dev/null | sed 's/^/  /'
else
  echo "--- git 레포 아님 (이 디렉토리엔 변경 이력 신호가 없다) ---"
fi
echo

# ── ③ 이 프로젝트의 지침이 실제로 로드됐는지 ────────────────────────
# CLAUDE.md는 압축 후 재주입되지만, @include 대상이 없거나 경로가 바뀌면 조용히 빠진다.
_sec misc
if [ -f "$CWD/CLAUDE.md" ]; then
  inc=$(grep -oE '^@[A-Za-z0-9._/-]+' "$CWD/CLAUDE.md" 2>/dev/null | tr -d '@')
  for f in $inc; do
    [ -f "$CWD/$f" ] || echo "⚠️ CLAUDE.md가 @$f 를 include하는데 **그 파일이 없다** — 지침이 통째로 빠진 상태다."
  done
fi

if [ -n "${TMUX_PANE:-}" ] && command -v tmux >/dev/null 2>&1; then
  _alt=$(tmux display -p -t "$TMUX_PANE" '#{alternate_on}' 2>/dev/null)
  if [ "$_alt" = "1" ]; then
    _ptty=$(tmux display -p -t "$TMUX_PANE" '#{pane_tty}' 2>/dev/null)
    _h0=$(tmux display -p -t "$TMUX_PANE" '#{history_size}' 2>/dev/null)
    # 탈출 시퀀스는 **tty로** 보낸다 — stdout은 모델 컨텍스트라 거기 쓰면 안 된다.
    [ -n "$_ptty" ] && [ -w "$_ptty" ] && printf '\033[?1049l' > "$_ptty" 2>/dev/null
    _alt2=$(tmux display -p -t "$TMUX_PANE" '#{alternate_on}' 2>/dev/null)
    if [ "$_alt2" = "0" ]; then
      echo "🔧 **이 팬이 대체화면에 갇혀 있었다 — 훅이 빠져나왔다**(alt 1→0, 히스토리 ${_h0}줄에서 멈춰 있었다)."
      echo "   그 상태에선 출력이 스크롤백에 안 쌓여 위로 올려도 아무것도 없다. \`/clear\`로 안 고쳐지는 이유다."
      echo "   ★재발 방지: 셸 명령에 페이저를 태우지 말 것 — \`git --no-pager …\` / \`… | cat\` / \`PAGER=cat\`."
    else
      echo "⚠️ **이 팬이 대체화면에 갇혀 있다**(alt=1). 출력이 스크롤백에 쌓이지 않아 히스토리가 사라진다."
      echo "   탈출 실패 — 직접 실행할 것: \`printf '\\033[?1049l' > $_ptty\`"
    fi
    echo
  fi
fi

_CL="$$"
for _i in 1 2 3 4 5 6; do
  _pp=$(ps -o ppid= -p "$_CL" 2>/dev/null | tr -d ' '); [ -n "$_pp" ] || break
  case "$(ps -o command= -p "$_pp" 2>/dev/null)" in *"/claude"*|*"claude "*) _CL="$_pp"; break;; esac
  _CL="$_pp"; [ "$_CL" = "1" ] && break
done
if [ -n "$_CL" ] && [ "$_CL" != "1" ]; then
  _old=$(pgrep -P "$_CL" 2>/dev/null | while read -r _c; do
      _cmd=$(ps -o command= -p "$_c" 2>/dev/null)
      printf '%s' "$_cmd" | grep -qE '^/bin/(zsh|bash) -c' || continue
      _e=$(ps -o etime= -p "$_c" 2>/dev/null | tr -d ' ')
      # etime은 MM:SS / HH:MM:SS / D-HH:MM:SS — 1시간 이상은 '-'가 있거나 콜론이 둘이다.
      # ★case를 쓰지 말 것: 패턴 닫는 `)`가 $( ) 안에서 명령치환을 조기 종료시켜 문법오류가 난다.
      printf '%s' "$_e" | grep -qE '^[0-9]+-|^[0-9]+:[0-9]{2}:[0-9]{2}$' && printf '%s %s\n' "$_c" "$_e"
    done)
  if [ -n "$_old" ]; then
    echo "⚠️ **1시간 넘게 안 끝난 백그라운드 셸이 있다** — 끝난 일을 기다리는 중일 수 있다:"
    printf '%s\n' "$_old" | head -6 | while read -r _c _e; do
      echo "   pid $_c ($_e) $(ps -ww -o command= -p "$_c" 2>/dev/null | tr '\n' ' ' | tail -c 110)"
    done
    echo "   ★\`pgrep -f '<패턴>'\`으로 자기가 띄운 작업을 기다리면 **자기 명령줄이 그 패턴에 매치돼** 영원히 안 끝난다."
    echo "     PID를 기록해 \`kill -0\`로 보거나 완료 표식 파일을 쓸 것. 필요 없으면 kill."
    echo
  fi
fi

_sec foot
echo "--- 이어가기 전 확인 ---"
echo "1) 위 WORK_STATUS/git과 지금 하려는 일이 맞는가? 어긋나면 사용자에게 먼저 물을 것."
echo "2) 완료로 보이는 것을 다시 만들지 말 것 — git log/status가 이미 끝난 일을 말해준다."
echo "3) 톤·형식은 이 프로젝트 CLAUDE.md/PLAYBOOK 규약을 따를 것(압축으로 흐려졌을 수 있다)."
_rl="$(/usr/bin/python3 -c 'import json,os,sys; d=os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"); print(str(json.load(open(os.path.join(d,"settings.json"))).get("language","")))' 2>/dev/null)"   # 공개판: 사용자가 정한 응답 언어를 따른다
case "$_rl" in *한국어*|*[Kk]orean*|ko|ko-*) echo "   ★사용자에게 쓰는 말은 한국어로(식별자 · 명령만 원문). 압축 직후 첫 보고가 다른 언어로 새기 쉽다. 첫 문장을 쓰기 전에 언어부터 볼 것.";;
  *) echo "   ★Reply in the language the user writes in (identifiers and commands as-is). The first report after a compaction tends to slip into another language.";; esac
echo "4) ★**단계가 끝날 때마다 WORK_STATUS를 갱신할 것.** 다음 압축 때 이 블록이 주입하는 내용이 곧 그 파일이다 —"
echo "   갱신을 미루면 다음의 네가 낡은 사실로 이어가게 된다. 이 지시도 매번 함께 주입되므로 잊을 수 없다."
echo "=== 브리핑 끝 ==="
