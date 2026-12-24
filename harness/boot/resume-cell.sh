#!/bin/zsh
# resume-cell.sh <session-id> — Claude Code 세션을 제자리 재로드(bypass 모드).
#   다계정: cc-profiles/active 프로필이 있으면 CLAUDE_CONFIG_DIR로 그 프로필 사용(계정별 키체인 완전 격리).
#           없으면 기본 키체인(~/.claude) 사용.
#   ⚠️ 인터랙티브 claude는 CLAUDE_CODE_OAUTH_TOKEN(env토큰)을 무시하고 키체인 계정을 씀 → 계정 전환은
#      반드시 CLAUDE_CONFIG_DIR 프로필(계정별 login)로만 됨. env토큰 방식은 폐기.
#   대화는 --resume <id>로 유지(실패 시 --continue → 신규 폴백).
clear
CB="${WT_CLAUDE:-}"
if [ -x "$CB" ]; then case ":$PATH:" in *":${CB:h}:"*) ;; *) export PATH="$PATH:${CB:h}" ;; esac
else CB="$HOME/.local/bin/claude"; [ -x "$CB" ] || CB="$(command -v claude)"; fi
# 구 env토큰 방식 잔재 제거(인터랙티브 무시 + auth status 오염 방지)
unset CLAUDE_CODE_OAUTH_TOKEN
_profdir="$HOME/.kkc-code/cc-profiles"
# 📌 셀별 계정 고정(창이름→프로필): cc-cell-profiles.map ("창이름<TAB>프로필" 줄들).
#    고정된 셀은 계정 전환(active 변경+전셀재시작)에도 자기 프로필 유지 — 민감데이터 셀(팀계정=학습X)·전담 셀용.
_pin=""
if [ -n "${TMUX_PANE:-}" ] && [ -f "$_profdir/cc-cell-profiles.map" ]; then
  _tmuxbin="/opt/homebrew/bin/tmux"; [ -x "$_tmuxbin" ] || _tmuxbin="$(command -v tmux)"
  _wname="$("$_tmuxbin" -L claude-web display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null)"
  if [ -n "$_wname" ]; then
    _pin="$(awk -F'\t' -v w="$_wname" '$1==w{print $2; exit}' "$_profdir/cc-cell-profiles.map" 2>/dev/null)"
  fi
fi
if [ -n "${TMUX_PANE:-}" ] && [ -f "$_profdir/cc-cell-env.map" ]; then
  _tmuxbin="${_tmuxbin:-/opt/homebrew/bin/tmux}"; [ -x "$_tmuxbin" ] || _tmuxbin="$(command -v tmux)"
  _ewname="$("$_tmuxbin" -L claude-web display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null)"
  if [ -n "$_ewname" ]; then
    for _epass in '*' "$_ewname"; do
      while IFS=$'\t' read -r _ew _ekv; do
        [ "$_ew" = "$_epass" ] || continue
        if [[ "$_ekv" =~ '^CLAUDE_CODE_EXPERIMENTAL_[A-Z0-9_]+=[A-Za-z0-9_-]+$' ]]; then export "$_ekv"; echo "[resume-cell] 셀 실험 환경값: $_ekv"; fi
      done < "$_profdir/cc-cell-env.map"
    done
  fi
fi
if [ -n "$_pin" ] && [ -d "$_profdir/$_pin" ]; then
  export CLAUDE_CONFIG_DIR="$_profdir/$_pin"
elif [ -f "$_profdir/active" ]; then
  _p="$(cat "$_profdir/active" 2>/dev/null)"
  if [ -n "$_p" ] && [ -d "$_profdir/$_p" ]; then
    export CLAUDE_CONFIG_DIR="$_profdir/$_p"
  fi
fi
_API_PROF=""
if [ -n "${CLAUDE_CONFIG_DIR:-}" ] && [ -f "$CLAUDE_CONFIG_DIR/api.env" ]; then
  _API_PROF=1
  _ab="$(sed -n 's/^ANTHROPIC_BASE_URL=//p' "$CLAUDE_CONFIG_DIR/api.env" | head -1)"
  _akf="$(sed -n 's/^ANTHROPIC_AUTH_TOKEN_FILE=//p' "$CLAUDE_CONFIG_DIR/api.env" | head -1)"
  _akf="${_akf/#\~/$HOME}"
  _ak=""; [ -n "$_akf" ] && [ -r "$_akf" ] && _ak="$(tr -d '[:space:]' < "$_akf")"
  if [[ "$_ab" == https://* ]] && [ -n "$_ak" ]; then
    unset ANTHROPIC_API_KEY
    export ANTHROPIC_BASE_URL="$_ab" ANTHROPIC_AUTH_TOKEN="$_ak"
    unset _ak
  else
    unset _ak
    echo "[resume-cell] ⛔ API 프로필 설정을 못 읽었다($CLAUDE_CONFIG_DIR/api.env · 주소 또는 키 파일) — claude 를 띄우지 않는다"
    exec /bin/zsh -l
  fi
fi
# <<< API-PROFILE
# 🔗 프로필 projects/todos 심링크 자가치유: 재로그인(auth login)이 이걸 실디렉토리로 덮으면 --resume이
#    공유 저장소(~/.claude)를 못 봐 → 실패 → (구)--continue가 다른 셀 세션 강탈. 시작 시 매번 점검·복구.
if [ -n "${CLAUDE_CONFIG_DIR:-}" ] && [ "$CLAUDE_CONFIG_DIR" != "$HOME/.claude" ]; then
  for _sub in projects todos; do
    if [ -e "$CLAUDE_CONFIG_DIR/$_sub" ] && [ ! -L "$CLAUDE_CONFIG_DIR/$_sub" ]; then
      mv "$CLAUDE_CONFIG_DIR/$_sub" "$CLAUDE_CONFIG_DIR/$_sub.broken-$(date +%s)" 2>/dev/null
      ln -s "$HOME/.claude/$_sub" "$CLAUDE_CONFIG_DIR/$_sub" 2>/dev/null
    elif [ ! -e "$CLAUDE_CONFIG_DIR/$_sub" ]; then
      ln -s "$HOME/.claude/$_sub" "$CLAUDE_CONFIG_DIR/$_sub" 2>/dev/null
    fi
  done
  if [ -z "$_API_PROF" ] && [ ! -e "$CLAUDE_CONFIG_DIR/skills" ]; then   # API 중계 프로필은 일부러 안 만든다(위 API-PROFILE)
    ln -s "$HOME/.claude/skills" "$CLAUDE_CONFIG_DIR/skills" 2>/dev/null \
      && echo "[resume-cell] skills self-heal → $CLAUDE_CONFIG_DIR"
  fi
  if [ -z "$_API_PROF" ] && [ ! -e "$CLAUDE_CONFIG_DIR/agents" ] && [ -d "$HOME/.claude/agents" ]; then
    ln -s "$HOME/.claude/agents" "$CLAUDE_CONFIG_DIR/agents" 2>/dev/null \
      && echo "[resume-cell] agents self-heal → $CLAUDE_CONFIG_DIR"
  fi
fi
if [ -n "${CLAUDE_CONFIG_DIR:-}" ] && [ "$CLAUDE_CONFIG_DIR" != "$HOME/.claude" ] && command -v python3 >/dev/null 2>&1; then
  _skipdm=0
  python3 - "$CLAUDE_CONFIG_DIR" "$_skipdm" <<'PYHOOKHEAL' 2>/dev/null || true
import json, os, sys
d = sys.argv[1]; p = os.path.join(d, "settings.json")
s = {}
if os.path.exists(p):
    try: s = json.load(open(p))
    except Exception: sys.exit(0)   # 🛑 있는데 못 읽는다(고치는 중 · 문법 오류) — 덮어쓰지 않는다(12-16 공개판 점검 재현)
if not isinstance(s, dict): sys.exit(0)
if not (s.get("hooks") or {}):
    try: hk = (json.load(open(os.path.expanduser("~/.claude/settings.json"))) or {}).get("hooks")
    except Exception: hk = None
    if hk:
        s["hooks"] = hk
        if sys.argv[2:3] == ["1"]: s.setdefault("skipDangerousModePermissionPrompt", True)
        t = p + ".new"
        with open(t, "w") as f: json.dump(s, f, indent=2, ensure_ascii=False)
        json.load(open(t))          # 유효성 확인 후에만 원자 교체
        try: os.chmod(t, os.stat(p).st_mode & 0o777)   # 원래 권한 그대로
        except OSError: pass
        os.replace(t, p)
        print("[resume-cell] hooks self-heal → %s" % d)
PYHOOKHEAL
fi
if [ -n "${CLAUDE_CONFIG_DIR:-}" ] && command -v python3 >/dev/null 2>&1; then
  python3 - "$CLAUDE_CONFIG_DIR" "$PWD" <<'PYTRUST' 2>/dev/null || true
import glob, json, os, sys, time
prof = sys.argv[1].rstrip("/"); cwd = os.path.realpath(sys.argv[2])
cfg = os.path.realpath(os.path.join(prof, ".claude.json"))   # 심링크면 그 대상에 쓴다(링크를 파일로 바꾸지 않게)
def trusted(p):
    try: return bool(((json.load(open(p)).get("projects") or {}).get(cwd) or {}).get("hasTrustDialogAccepted"))
    except Exception: return None                             # 못 읽음 = 판단하지 않는다
if trusted(cfg) is not False: sys.exit(0)                     # 이미 신뢰했거나 설정을 못 읽었다
src = ""
for o in sorted(glob.glob(os.path.join(os.path.dirname(prof), "*", ".claude.json"))):
    if os.path.realpath(o) != cfg and trusted(o): src = os.path.basename(os.path.dirname(o)); break
if not src: sys.exit(0)                                       # 처음 보는 폴더 — 사람이 정한다
for _ in range(3):
    m0 = os.stat(cfg).st_mtime_ns; d = json.load(open(cfg))
    d.setdefault("projects", {}).setdefault(cwd, {})["hasTrustDialogAccepted"] = True
    t = cfg + ".trust-%d" % os.getpid()
    with open(t, "w") as f: json.dump(d, f, indent=2, ensure_ascii=False)
    os.chmod(t, os.stat(cfg).st_mode & 0o777); json.load(open(t))   # 유효성 확인 후에만 원자 교체
    # L14(09-25 점검): 읽은 뒤 그 사이 CLI 가 저장했으면 덮지 않고 다시 읽는다(CLI 는 잠금 아래 병합하지만 우리 교체는 잠금 밖이다)
    if os.stat(cfg).st_mtime_ns != m0: os.remove(t); time.sleep(0.3); continue
    os.replace(t, cfg); time.sleep(0.8)
    if trusted(cfg): print("[resume-cell] 폴더 신뢰를 %s 에서 옮김 → %s" % (src, cwd)); sys.exit(0)
print("[resume-cell] ⚠️ 폴더 신뢰를 못 옮겼다(%s) — 확인창이 뜨면 「Yes, I trust this folder」" % cwd)
PYTRUST
fi
_eff=""
if [ -f "$HOME/.kkc-code/cc-effort" ]; then
  _eff="$(tr -d '[:space:]' < "$HOME/.kkc-code/cc-effort" 2>/dev/null)"
fi
case "$_eff" in
  low|medium|high|xhigh|max|ultracode|auto) ;;
  *) _eff="" ;;
esac
EFFARG=()
if [ -n "$_eff" ] && [ ! -f "$HOME/.kkc-code/cc-ultracode-off" ]; then
  case "$_eff" in low|medium|high|xhigh|max) EFFARG=(--effort "$_eff") ;; esac
fi
MODARG=()
if [ -z "${_API_PROF:-}" ] && [ ! -f "$HOME/.kkc-code/cc-model-off" ] && [[ "${1:-}" =~ '^[0-9a-fA-F-]{36}$' ]] && command -v python3 >/dev/null 2>&1; then
  _mdl="$(python3 - "$1" "${CLAUDE_CONFIG_DIR:-$HOME/.claude}" <<'PYMODEL' 2>/dev/null
import glob, json, mmap, os, re, sys, time
sid, cfg = sys.argv[1], sys.argv[2]
hit = glob.glob(os.path.join(cfg, "projects", "*", sid + ".jsonl")) or glob.glob(os.path.expanduser("~/.claude/projects/*/" + sid + ".jsonl"))
if not hit: sys.exit(0)
FAM = re.compile(r"(?i)\b(opus|sonnet|haiku|fable)\b")
SET = re.compile(r"\s*<local-command-stdout>Set model to ([^\n<]{1,120}?)(?: and saved as|</local|\s*\n|$)")
def fam(s):
    m = FAM.search(s or ""); return m.group(1).lower() if m else ""
def chosen(o):   # 로컬 명령 출력 줄만 — 화면을 찍은 도구 결과 · 인용한 글 속 같은 문구는 고른 것이 아니다
    if o.get("isSidechain"): return ""
    if o.get("type") == "system" and o.get("subtype") == "local_command": c = o.get("content")
    elif o.get("type") == "user": c = (o.get("message") or {}).get("content")
    else: return ""
    m = SET.match(re.sub(r"\x1b\[[0-9;]*m", "", c)) if isinstance(c, str) else None
    return fam(m.group(1)) if m else ""
def answered(o):
    m = o.get("message") or {}
    return fam(m.get("model")) if o.get("type") == "assistant" and not o.get("isSidechain") and not str(m.get("model") or "").startswith("<") else ""
def last(mm, mark, pick, until):   # 뒤에서부터 표식이 든 줄만 연다(수백 MB 기록도 1초 안)
    end = len(mm)
    while time.time() < until:
        k = mm.rfind(mark, 0, end)
        if k < 0: return ""
        a = mm.rfind(b"\n", 0, k) + 1; b = mm.find(b"\n", k); b = len(mm) if b < 0 else b
        try: v = pick(json.loads(mm[a:b].decode("utf-8", "replace")))
        except Exception: v = ""
        if v: return v
        end = a
    return ""
with open(max(hit, key=os.path.getmtime), "rb") as f:
    mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ); t = time.time()
    print(last(mm, b"Set model to ", chosen, t + 4) or last(mm, b'"assistant"', answered, t + 6))
PYMODEL
)"
  case "$_mdl" in opus|sonnet|haiku|fable) MODARG=(--model "$_mdl"); echo "[resume-cell] 모델: $_mdl(최신 판)" ;; esac
fi
# <<< MODEL
if [ -n "$TMUX_PANE" ] && [ -n "$_eff" ] && [ ${#EFFARG[@]} -eq 0 ] && [ ! -f "$HOME/.kkc-code/cc-ultracode-off" ]; then
  _tmux="/opt/homebrew/bin/tmux"; [ -x "$_tmux" ] || _tmux="$(command -v tmux)"
  ( for _i in {1..40}; do
      sleep 1
      _scr="$("$_tmux" -L claude-web capture-pane -p -t "$TMUX_PANE" 2>/dev/null | grep -v '^[[:space:]]*$')"
      _bot="$(printf '%s\n' "$_scr" | tail -3)"
      if printf '%s\n' "$_bot" | grep -qi 'Enter to confirm' && ! printf '%s\n' "$_bot" | grep -qE 'bypass permissions|for agents|shift\+tab'; then continue; fi
      # 준비 신호는 화면 **맨 아래**에서만 본다 — 위쪽에 남은 옛 출력의 같은 문구에 속지 않게.
      if printf '%s\n' "$_scr" | tail -5 | grep -qE "bypass permissions on|for agents"; then
        "$_tmux" -L claude-web send-keys -t "$TMUX_PANE" "/effort ${_eff}" 2>/dev/null
        sleep 0.5
        "$_tmux" -L claude-web send-keys -t "$TMUX_PANE" Enter 2>/dev/null
        break
      fi
    done ) &!
fi
MCPARG=()
# ★_wname은 위 핀 맵 블록 안에서만 잡힌다 — 그 맵이 없으면 여기가 조용히 죽으므로 독립적으로 다시 구한다
if [ -z "${_wname:-}" ] && [ -n "${TMUX_PANE:-}" ]; then
  _tb="/opt/homebrew/bin/tmux"; [ -x "$_tb" ] || _tb="$(command -v tmux 2>/dev/null || echo '')"
  [ -n "$_tb" ] && _wname="$("$_tb" -L claude-web display -p -t "$TMUX_PANE" '#{window_name}' 2>/dev/null)"
fi
if [ -n "${_wname:-}" ] && [ -f "$_profdir/../cc-cell-mcp.map" ]; then
  _pol="$(awk -F'\t' -v w="$_wname" '$1==w{print $2; exit}' "$_profdir/../cc-cell-mcp.map" 2>/dev/null)"
  if [ "${_pol:-}" = "connectors:off" ]; then
    _ov="$HOME/.claude/work-status/.mcp-overlay-$(printf '%s' "$_wname" | tr ' /[]' '----').json"
    printf '%s\n' '{"enabledMcpServers": []}' > "$_ov" 2>/dev/null
    [ -f "$_ov" ] && MCPARG=(--settings "$_ov")
  fi
fi

_NV="${KKC_CELL_NICE:-5}"; case "$_NV" in ''|*[!0-9]*) _NV=5 ;; esac
CBN=(/usr/bin/nice -n "$_NV" "$CB"); [ "$_NV" = "0" ] && CBN=("$CB")
NAMEARG=(); [ -n "${_wname:-}" ] && NAMEARG=(--name "$_wname")
_perm="$(tr -d ' \t\r\n' < "$HOME/.kkc-code/claude-perm" 2>/dev/null)"   # 공개판: 보통 권한 모드가 기본 · 고르려면 이 파일에 acceptEdits 처럼 한 낱말(설치 도구가 만든다)
PERMARG=(); case "$_perm" in acceptEdits|auto|bypassPermissions|manual|dontAsk|plan) PERMARG=(--permission-mode "$_perm");; esac
SID="${1:-}"
if [ -n "$SID" ] && [ "$SID" != "none" ]; then
  "${CBN[@]}" --resume "$SID" "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}" \
    || "${CBN[@]}" --resume "$SID" --fork-session "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}" \
    || { [ "${CLAUDE_CODE_EXPERIMENTAL_CODE_MODE:-}" = "1" ] && echo "[resume-cell] 코드 모드로 못 이어 보통 도구로 이어 연다" \
         && { CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0 "${CBN[@]}" --resume "$SID" "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}" \
              || CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=0 "${CBN[@]}" --resume "$SID" --fork-session "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}"; }; } \
    || "${CBN[@]}" "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}"
else
  "${CBN[@]}" "${PERMARG[@]}" "${MODARG[@]}" "${EFFARG[@]}" "${MCPARG[@]}" "${NAMEARG[@]}"
fi
exec /bin/zsh -l
