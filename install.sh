#!/bin/bash
# KKC CODE 설치: 받은 폴더에서 ./install.sh 한 번. 다시 돌리면 그대로 업데이트다(설정 · 기록 · 패스키는 그대로 둔다).
#
#   ./install.sh               묻는 것이 있으면 묻는다(이미 있는 ~/.claude/CLAUDE.md 에 한 줄 더할지)
#   ./install.sh --yes         묻지 않고 추천대로(한 줄 더함 · 테일스케일이 있으면 폰 연결도 켬)
#   ./install.sh --uninstall   서비스를 내리고 앱 파일을 옆으로 옮긴다(지우지 않는다 · 더한 계정 · 붙인 파일 · 상태 폴더 · 기록은 그대로)
#   ./install.sh --no-services 파일만 놓는다(서비스 등록 · 폰 연결 · 폴더 허락 창은 건너뜀 · 시험용)
#   ./install.sh --readdress   접속 주소(이 맥 · 폰)를 다시 정한다(나중에 폰을 더할 때 · 주소가 바뀌면 패스키를 새 주소로 다시 등록)
#
# 놓는 자리(홈을 어지르지 않는다):
#   ~/.kkc-code/                      도구 · 훅 · 허브 화면(hub/) · 붙여넣기(paste/) · 헌장
#   ~/Library/Application Support/kkc-code/   서버 · 터미널 실행기 · 상태(패스키 · 셀 배치)
#   ~/Library/Logs/kkc-code/          기록
#   ~/Library/LaunchAgents/com.kkc-code.webhub.plist · com.kkc-code.webterm.plist
#   ~/.claude/settings.json 의 훅(있던 것은 그대로 두고 더하기만 · 바꾸기 전 백업)
# EN-HELP:START
# KKC CODE installer: run ./install.sh once in the downloaded folder. Running it again updates in place (settings, history and passkeys are kept).
#
#   ./install.sh               asks when needed (whether to add one line to an existing ~/.claude/CLAUDE.md)
#   ./install.sh --yes         no questions, recommended choices (adds the line · turns on phone access if Tailscale is there)
#   ./install.sh --uninstall   stops the services and moves the app files aside (nothing is deleted · added accounts, attachments, state and history stay)
#   ./install.sh --no-services files only (skips services, phone access and folder permission prompts · for testing)
#   ./install.sh --readdress   sets the address (this Mac · phone) again (to add a phone later · if it changes, register the passkey again)
#
# Where things go (keeps your home folder tidy):
#   ~/.kkc-code/                              tools · hooks · hub screens (hub/) · paste (paste/) · charter
#   ~/Library/Application Support/kkc-code/   server · terminal runner · state (passkeys · cell layout)
#   ~/Library/Logs/kkc-code/                  logs
#   ~/Library/LaunchAgents/com.kkc-code.webhub.plist · com.kkc-code.webterm.plist
#   hooks in ~/.claude/settings.json (existing entries are kept, ours are only added · backed up first)
# EN-HELP:END
set -u
umask 022

SRC="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/.kkc-code"
SUP="$HOME/Library/Application Support/kkc-code"
LOGD="$HOME/Library/Logs/kkc-code"
LA="$HOME/Library/LaunchAgents"
L_HUB="com.kkc-code.webhub"
L_TERM="com.kkc-code.webterm"
PORT="${KKC_PORT:-}"       # 9090 이 이미 쓰이면 KKC_PORT=9091 ./install.sh · 안 주면 지금 깔린 허브의 포트, 처음이면 9090(아래 1단계)
TS_PORT=9443
STAMP="$(date +%Y%m%d-%H%M%S)"
YES=0; SERVICES=1; UNINSTALL=0; REGCODE=""; READDR=0
# 안내 글 언어: KKC_LANG(ko|en) → 없으면 맥의 첫 언어(AppleLanguages) → 그것도 없으면 LANG. 한국어가 아니면 영어
EN=0
case "${KKC_LANG:-}" in
  en*) EN=1 ;;
  ko*) EN=0 ;;
  *) _al="$(defaults read -g AppleLanguages 2>/dev/null | sed -n '2p' | tr -d ' ",')"
     case "${_al:-${LANG:-ko}}" in ko*) EN=0 ;; *) EN=1 ;; esac ;;
esac
export KKC_EN="$EN"
t() { if [ "$EN" = 1 ]; then printf '%s' "$2"; else printf '%s' "$1"; fi; }
for a in "$@"; do
  case "$a" in
    --yes|-y) YES=1 ;;
    --no-services) SERVICES=0 ;;
    --uninstall) UNINSTALL=1 ;;
    --readdress) READDR=1 ;;
    -h|--help) if [ "$EN" = 1 ]; then sed -n '/^# EN-HELP:START/,/^# EN-HELP:END/p' "$0" | sed '1d;$d' | cut -c3-; else sed -n '2,15p' "$0" | cut -c3-; fi; exit 0 ;;
    *) echo "$(t "모르는 옵션: $a (도움말: ./install.sh --help)" "Unknown option: $a (help: ./install.sh --help)")"; exit 2 ;;
  esac
done
LAUNCHCTL="${KKC_LAUNCHCTL:-/bin/launchctl}"   # 시험이 가짜로 바꾼다
WAIT="${KKC_WAIT:-40}"                         # 0.5초 단위 기다림(허브 응답 · 셀 터미널). 시험이 줄인다

say()  { printf '%s\n' "$*"; }
ok()   { printf '  ✅ %s\n' "$*"; }
warn() { printf '  ⚠️  %s\n' "$*"; }
die()  { printf '  ⛔ %s\n' "$1"; exit "${2:-1}"; }   # 글은 첫 인자만(예전엔 "$*" 라 종료 코드 2 가 글 끝에 붙어 찍혔다)
ask()  {   # ask "질문" → 0=예 · 1=아니오 (--yes 면 예 · 입력할 수 없으면 아니오)
  if [ "$YES" = 1 ]; then return 0; fi
  if [ ! -t 0 ]; then return 1; fi
  printf '  ❓ %s [Y/n] ' "$1"; read -r r || return 1
  case "$r" in n|N|no|아니|아니오) return 1 ;; *) return 0 ;; esac
}

[ "$(uname -s)" = "Darwin" ] || die "$(t "맥에서만 돈다(지금은 $(uname -s))" "macOS only (this is $(uname -s))")" 2

# 서비스 설정에 적힌 환경값 하나 → 글(없으면 빈 글). plist_env <python> <설정 파일> <이름>
plist_env() { "$1" -c 'import plistlib, sys
try: print(str((plistlib.load(open(sys.argv[1], "rb")).get("EnvironmentVariables") or {}).get(sys.argv[2]) or ""))
except Exception: print("")' "$2" "$3" 2>/dev/null; }
# 테일스케일 https 가 지금 넘기는 곳. 줄마다 「포트 ours」(우리 허브 포트로만) 또는 「포트 other」 · 못 읽으면 「unknown」(12-24: 남의 9443 연결을 묻지 않고 바꾸지 않게)
#   ts_ports <python> <tailscale> <허브 포트…>
ts_ports() { local p="$1" b="$2"; shift 2; "$b" serve status --json 2>/dev/null | "$p" -c 'import json, sys
try:
    d = json.load(sys.stdin); assert isinstance(d, dict)
except Exception: print("unknown"); sys.exit(0)
mine = {"http://%s:%s" % (h, p) for h in ("127.0.0.1", "localhost") for p in sys.argv[1:] if p}; out = {}
for c in [d] + list((d.get("Foreground") or {}).values()):
    for k in c.get("TCP") or {}: out.setdefault(str(k), "other")
    for host, w in (c.get("Web") or {}).items():
        hs = (w or {}).get("Handlers") or {}
        out[host.rsplit(":", 1)[-1]] = "ours" if set(hs) == {"/"} and str(hs["/"].get("Proxy", "")).rstrip("/") in mine else "other"
for k, v in out.items(): print(k, v)' "$@"; }

# ── 지우기 ───────────────────────────────────────────────────────────────
if [ "$UNINSTALL" = 1 ]; then
  say "$(t "▶ KKC CODE 내리기" "▶ Removing KKC CODE")"
  PYX="$(command -v python3 || echo /usr/bin/python3)"
  # 설치가 켠 테일스케일 https 전달(폰 주소)도 내린다. 남겨 두면 나중에 이 포트를 잡는 아무 프로그램이 그 이름으로 테일넷에 열린다
  if [ -f "$LA/$L_HUB.plist" ]; then
    TSP="$("$PYX" -c 'import plistlib, re, sys
try: e = plistlib.load(open(sys.argv[1], "rb")).get("EnvironmentVariables") or {}
except Exception: e = {}
m = re.match(r"https://[^/:]+:(\d+)$", str(e.get("WT_WAORIGINS", "")))
print(m.group(1) if m else "")' "$LA/$L_HUB.plist" 2>/dev/null)"
    TSU="${KKC_TAILSCALE:-}"
    if [ -z "$TSU" ]; then TSU="$(command -v tailscale 2>/dev/null)"; if [ -z "$TSU" ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then TSU=/Applications/Tailscale.app/Contents/MacOS/Tailscale; fi; fi
    if [ "$TSU" = "none" ]; then TSU=""; fi
    if [ -n "$TSP" ] && [ -n "$TSU" ]; then
      TSW="$(ts_ports "$PYX" "$TSU" "$(plist_env "$PYX" "$LA/$L_HUB.plist" WT_PORT)")"
      if printf '%s\n' "$TSW" | grep -qx "$TSP other"; then ok "$(t "테일스케일 https $TSP 는 다른 프로그램이 쓰고 있어 그대로 뒀어요" "Left Tailscale https $TSP alone (another program uses it)")"
      elif [ "$TSW" != unknown ] && ! printf '%s\n' "$TSW" | grep -qx "$TSP ours"; then :   # 이미 꺼져 있다
      elif "$TSU" serve --https="$TSP" off >/dev/null 2>&1; then ok "$(t "테일스케일 https $TSP 전달을 내림" "Turned off Tailscale https $TSP forwarding")"; else warn "$(t "테일스케일 https $TSP 전달을 내리지 못함. 직접: tailscale serve --https=$TSP off" "Couldn't turn off Tailscale https $TSP forwarding. Run: tailscale serve --https=$TSP off")"; fi
    fi
  fi
  # 훅부터 뺀다 — 앱 폴더를 먼저 옮기면 훅이 없는 파일을 가리킨 채 남을 수 있다(빼기에 실패하면 알리고 앱 폴더는 그대로 둔다)
  #   더한 계정(cc-profiles)의 설정에도 같은 훅이 있다. 계정은 제자리에 남기니 거기서도 뺀다(12-24)
  HOOKS_OUT=1; nprof=0
  for ST in "$HOME/.claude/settings.json" "$APP"/cc-profiles/*/settings.json; do
    if [ ! -f "$ST" ]; then continue; fi
    SHOW="~${ST#"$HOME"}"
    if ! cp -p "$ST" "$ST.bak-kkc-$STAMP"; then HOOKS_OUT=0; warn "$(t "$SHOW 백업을 만들지 못해 훅을 빼지 않았습니다. 앱 폴더도 그대로 둡니다" "Couldn't back up $SHOW, so the hooks were not removed. The app folder is left in place")"
    elif "$PYX" - "$ST" "$APP/" <<'PY'
import json, os, sys
p, app = sys.argv[1], sys.argv[2]
d = json.load(open(p, encoding="utf-8"))
H = d.get("hooks") or {}
for ev in list(H):
    keep = []
    for blk in H[ev]:
        hs = [h for h in blk.get("hooks", []) if app not in h.get("command", "")]
        if hs:
            blk["hooks"] = hs; keep.append(blk)
    if keep: H[ev] = keep
    else: del H[ev]
if not H: d.pop("hooks", None)   # 빈 칸이 남으면 다시 깔 때 허브가 「훅이 있다」로 보고 안 채운다
real = os.path.realpath(p); tmp = real + ".kkc-new"
json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
json.load(open(tmp, encoding="utf-8"))
os.chmod(tmp, os.stat(real).st_mode & 0o777)
os.replace(tmp, real)
PY
    then if [ "$ST" = "$HOME/.claude/settings.json" ]; then ok "$(t "~/.claude/settings.json 에서 KKC CODE 훅만 뺌(백업 settings.json.bak-kkc-$STAMP)" "Removed only the KKC CODE hooks from ~/.claude/settings.json (backup settings.json.bak-kkc-$STAMP)")"; else nprof=$((nprof + 1)); fi
    else HOOKS_OUT=0; warn "$(t "$SHOW 에서 훅을 빼지 못함(JSON 형식 확인). 앱 폴더는 옮기지 않고 둡니다. 고친 뒤 ./install.sh --uninstall 을 다시 돌리세요" "Couldn't remove the hooks from $SHOW (check the JSON). The app folder is left in place. Fix it and run ./install.sh --uninstall again")"; fi
  done
  if [ "$nprof" -gt 0 ]; then ok "$(t "더한 계정 ${nprof}개의 설정에서도 훅만 뺐어요" "Removed the hooks from ${nprof} added account(s) too")"; fi
  for L in "$L_HUB" "$L_TERM"; do
    "$LAUNCHCTL" bootout "gui/$(id -u)/$L" >/dev/null 2>&1 || true
    if [ -f "$LA/$L.plist" ]; then mv "$LA/$L.plist" "$LA/$L.plist.removed-$STAMP"; ok "$(t "서비스 내림 · $L" "Service stopped · $L")"; fi
  done
  # 계정(cc-profiles) · Codex 로그인(ai-homes) · 붙인 파일(paste) · 보관한 셀은 제자리에 둔다(12-24). 예전엔 앱 폴더째 옮기며 「확인 뒤 지우세요」라 해 놓고
  #   계정은 다른 폴더에 남겼다고 안내해, 따라 지우면 더한 계정이 사라졌다. 도는 셀도 그 계정 폴더를 그대로 쓴다
  KEPT=""
  if [ "$HOOKS_OUT" = 1 ] && [ -d "$APP" ]; then
    RM="$APP.removed-$STAMP"; moved=1; mkdir -p "$RM" || moved=0
    for x in "$APP"/* "$APP"/.[!.]*; do
      if [ ! -e "$x" ] && [ ! -L "$x" ]; then continue; fi
      case "${x##*/}" in cc-profiles|cc-profiles-archived.txt|cc-archived-cells.json|ai-homes) continue ;; paste) if [ -n "$(ls -A "$x")" ]; then continue; fi ;; esac
      mv "$x" "$RM/" || moved=0
    done
    rmdir "$APP" 2>/dev/null   # 남길 것이 없으면 빈 폴더도 치운다
    if [ "$moved" = 1 ]; then ok "$(t "앱 파일을 옮겨 둠 → $RM(고쳐 쓴 규칙집 · 설정도 여기 있어요. 확인한 뒤 지워도 돼요)" "Moved the app files → $RM (your edited rulebook and settings are here too; safe to delete once you've checked)")"
    else warn "$(t "앱 파일 일부를 옮기지 못했어요. $APP 를 확인하세요" "Some app files couldn't be moved. Check $APP")"; fi
  fi
  if [ -d "$APP/cc-profiles" ] || [ -d "$APP/ai-homes" ] || [ -d "$APP/paste" ]; then KEPT="$(t "$APP(더한 계정 · Codex 로그인 · 붙인 파일) · " "$APP (added accounts · Codex sign-in · attachments) · ")"; fi
  say "$(t "  남긴 것: ${KEPT}$SUP(패스키 · 셀 배치) · $LOGD · ~/.claude/CLAUDE.md 의 한 줄(@~/.kkc-code/CLAUDE.md) · ~/.claude/skills 의 kkc-checkpoint · kkc-reflect · ~/Library/Caches/webterm-conv(미리보기)" "  Kept: ${KEPT}$SUP (passkeys · cell layout) · $LOGD · one line in ~/.claude/CLAUDE.md (@~/.kkc-code/CLAUDE.md) · kkc-checkpoint · kkc-reflect in ~/.claude/skills · ~/Library/Caches/webterm-conv (previews)")"
  say "$(t "  셀 터미널(tmux)과 그 안의 Claude 는 그대로 돕니다. 끝내려면: tmux -L claude-web kill-server" "  The cell terminals (tmux) and Claude inside them keep running. To stop them: tmux -L claude-web kill-server")"
  exit 0
fi

# ── 1. 필요한 것 ──────────────────────────────────────────────────────────
say "$(t "▶ 1/7 필요한 것 확인" "▶ 1/7 Checking requirements")"
pick() { for c in "$@"; do if [ -n "$c" ] && [ -x "$c" ]; then printf '%s' "$c"; return 0; fi; done; return 1; }
BREW_PREFIX=""
for b in /opt/homebrew /usr/local; do if [ -x "$b/bin/brew" ]; then BREW_PREFIX="$b"; break; fi; done
PY="$(pick "${KKC_PY:-}" "$BREW_PREFIX/bin/python3.12" "$(command -v python3.12 2>/dev/null)")" || PY=""
TMUXB="$(pick "${KKC_TMUX:-}" "$BREW_PREFIX/bin/tmux" "$(command -v tmux 2>/dev/null)")" || TMUXB=""
TTYDB="$(pick "${KKC_TTYD:-}" "$BREW_PREFIX/bin/ttyd" "$(command -v ttyd 2>/dev/null)")" || TTYDB=""
NODEB="$(pick "${KKC_NODE:-}" "$BREW_PREFIX/bin/node" "$(command -v node 2>/dev/null)")" || NODEB=""
CLAUDEB="$(pick "${KKC_CLAUDE:-}" "$HOME/.local/bin/claude" "$(command -v claude 2>/dev/null)")" || CLAUDEB=""
miss=""
if [ -n "$PY" ] && "$PY" -c 'import ssl, sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then ok "python $("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])') · $PY"; else miss="$miss python@3.12"; fi
if [ -n "$TMUXB" ] && "$TMUXB" -V >/dev/null 2>&1; then ok "$("$TMUXB" -V) · $TMUXB"; else miss="$miss tmux"; fi
if [ -n "$TTYDB" ] && "$TTYDB" --version >/dev/null 2>&1; then ok "ttyd $("$TTYDB" --version 2>&1 | head -1 | awk '{print $NF}') · $TTYDB"; else miss="$miss ttyd"; fi
if [ -n "$NODEB" ] && "$NODEB" -e 'process.exit(0)' >/dev/null 2>&1; then ok "node $("$NODEB" -e 'process.stdout.write(process.version)') · $NODEB"; else miss="$miss node"; fi
if [ -n "$miss" ]; then
  if [ -z "$BREW_PREFIX" ]; then say "$(t "  Homebrew 가 없습니다. https://brew.sh 의 설치 한 줄을 먼저 돌려 주세요." "  Homebrew is missing. Run the one-line installer from https://brew.sh first.")"; fi
  die "$(t "없는 것:$miss → 터미널에서: brew install$miss  (설치 뒤 ./install.sh 를 다시 돌리세요)" "Missing:$miss → in Terminal: brew install$miss  (then run ./install.sh again)")" 2
fi
if [ -n "$CLAUDEB" ] && "$CLAUDEB" --version >/dev/null 2>&1; then ok "Claude Code $("$CLAUDEB" --version 2>/dev/null | head -1) · $CLAUDEB"
else die "$(t "Claude Code 가 없습니다 → https://docs.claude.com/claude-code 의 설치 한 줄로 깐 뒤 다시 돌리세요(로그인은 첫 셀에서)" "Claude Code is missing → install it with the one-liner at https://docs.claude.com/claude-code and run this again (you sign in from the first cell)")" 2; fi
# KKC_PORT 로 깐 맥은 다시 설치(업데이트)해도 그 포트 그대로(12-24: 안 주면 말없이 9090 으로 옮겨 즐겨찾기 · 홈 화면 앱이 안 열렸다)
OLDPORT="$(plist_env "$PY" "$LA/$L_HUB.plist" WT_PORT)"; case "$OLDPORT" in *[!0-9]*) OLDPORT="" ;; esac
if [ -z "$PORT" ]; then PORT="${OLDPORT:-9090}"; fi
# 포트를 다른 프로그램이 쓰고 있으면 여기서 멈춘다. 허브는 못 뜨는데 테일스케일 전달이 그 프로그램을 폰 주소로 열 수 있었다(이미 깔린 KKC CODE 허브면 그대로 간다)
if [ "$SERVICES" = 1 ] && /usr/bin/nc -z -w 1 127.0.0.1 "$PORT" >/dev/null 2>&1; then
  if ! /usr/bin/curl -s -m 3 "http://127.0.0.1:$PORT/auth/status" 2>/dev/null | grep -q '"rpId"' \
     && ! { [ "$OLDPORT" = "$PORT" ] && "$LAUNCHCTL" print "gui/$(id -u)/$L_HUB" 2>/dev/null | grep -q '^[[:space:]]*pid = '; }; then   # 우리 허브가 바빠 3초 안에 답을 못 한 것은 남의 프로그램이 아니다(12-24)
    die "$(t "포트 $PORT 를 다른 프로그램이 쓰고 있습니다. 다른 포트로: KKC_PORT=9091 ./install.sh" "Port $PORT is used by another program. Use another port: KKC_PORT=9091 ./install.sh")" 2
  fi
fi

# ── 2. 파일 놓기 ─────────────────────────────────────────────────────────
say "$(t "▶ 2/7 파일 놓기" "▶ 2/7 Placing files")"
MAP="$SRC/install-map.tsv"
[ -s "$MAP" ] || die "$(t "놓을 자리 목록(install-map.tsv)이 없습니다. 받은 폴더가 온전한지 확인하세요" "The file map (install-map.tsv) is missing. Check that the downloaded folder is complete")" 2
mkdir -p "$APP" "$SUP" "$LOGD" "$LA" && chmod 700 "$SUP" "$APP"   # ~/.local/bin 에는 아무것도 놓지 않는다(사용자 명령 자리를 덮지 않게) · 앱 폴더는 나만(계정 메일 · 기록 · 훅 열쇠가 든다)
mkdir -p "$APP/paste" && chmod 700 "$APP/paste"
# 놓은 파일의 해시를 적어 둔다. 다음 설치 때 그대로면 사용자가 안 고친 것이라 새 판으로 바꾸고, 다르면 고친 것이라 그대로 두고 옆에 .new (12-24:
#   예전엔 새 판과 다르기만 하면 「고쳐 쓰던 설정」이라 하고 안 바꿨고, 스킬은 늘 건너뛰어 업데이트가 영영 안 갔다)
INST="$SUP/installed.tsv"
sum_of() { /usr/bin/shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1; }
note_put() { { awk -F'\t' -v d="$1" '$2 != d' "$INST" 2>/dev/null; printf '%s\t%s\n' "$(sum_of "$HOME/$1")" "$1"; } > "$INST.tmp" && mv -f "$INST.tmp" "$INST"; }
put_sum()  { awk -F'\t' -v d="$1" '$2 == d {print $1}' "$INST" 2>/dev/null; }
untouched() {   # untouched <홈 아래 자리> <받은 폴더 안 자리> → 0 = 우리가 놓은 그대로(기록과 같거나, 기록이 없던 설치면 받은 폴더의 git 이력 어느 판과 같음)
  local r; r="$(put_sum "$1")"
  if [ -n "$r" ]; then [ "$r" = "$(sum_of "$HOME/$1")" ]; return; fi
  if [ ! -e "$SRC/.git" ]; then return 1; fi
  for r in $(git -C "$SRC" log -60 --format=%H -- "$2" 2>/dev/null </dev/null); do
    if git -C "$SRC" show "$r:./$2" 2>/dev/null </dev/null | cmp -s - "$HOME/$1"; then return 0; fi
  done
  return 1
}
n=0; bad=0; kept=0
while IFS="$(printf '\t')" read -r pub dest; do
  case "$pub" in ''|'#'*) continue ;; esac
  if [ ! -f "$SRC/$pub" ]; then warn "$(t "받은 폴더에 없음: $pub" "Not in the downloaded folder: $pub")"; bad=$((bad + 1)); continue; fi
  d="$HOME/$dest"; mkdir -p "$(dirname "$d")"
  # 사용자가 고쳐 쓰는 설정(규칙집 · 셀 명령 표 · 문구 가드 낱말 · 압축 문턱 둘): 고쳤으면 다시 설치(업데이트)해도 덮지 않고 새 판은 옆에 .new 로 둔다
  mine=0
  case "$dest" in
    .kkc-code/RULEBOOK.md|.kkc-code/cell-commands.map|.kkc-code/wording-guard-terms.txt|.kkc-code/context-window-tokens|.kkc-code/context-checkpoint-tokens)
      mine=1
      if [ -f "$d" ] && ! cmp -s "$SRC/$pub" "$d" && ! untouched "$dest" "$pub"; then
        if cp -p "$SRC/$pub" "$d.new"; then kept=$((kept + 1)); n=$((n + 1)); else warn "$(t "놓지 못함: $dest.new" "Couldn't place: $dest.new")"; bad=$((bad + 1)); fi
        continue
      fi ;;
  esac
  cp -p "$SRC/$pub" "$d.kkc-new" && mv -f "$d.kkc-new" "$d" || { warn "$(t "놓지 못함: $dest" "Couldn't place: $dest")"; bad=$((bad + 1)); continue; }
  case "$d" in *.sh|*.py|*.mjs|*.js) chmod 755 "$d" ;; esac
  if [ "$mine" = 1 ]; then note_put "$dest"; rm -f "$d.new"; fi
  n=$((n + 1))
done < "$MAP"
[ "$n" -gt 0 ] || die "$(t "놓은 파일이 0개. 판정할 수 없습니다(목록 형식 확인)" "0 files placed. Can't tell what went wrong (check the map format)")" 2
mkdir -p "$APP/hub" && cp -R "$SRC/hub/." "$APP/hub/" && ok "$(t "허브 화면 → ~/.kkc-code/hub" "Hub screens → ~/.kkc-code/hub")" || die "$(t "허브 화면을 놓지 못했습니다(~/.kkc-code/hub)" "Couldn't place the hub screens (~/.kkc-code/hub)")"
# 놓지 못한 파일이 있으면 여기서 멈춘다. 예전엔 경고만 하고 서비스까지 올린 뒤 「끝났습니다」라고 했다(빠진 파일로 허브 · 훅이 조용히 안 돈다)
[ "$bad" = 0 ] && ok "$(t "파일 ${n}개" "${n} files")" || die "$(t "파일 ${bad}개를 놓지 못해 설치를 멈춥니다(위 줄). 받은 폴더가 온전한지 · 디스크 여유를 확인한 뒤 다시 돌리세요" "Stopping: ${bad} files couldn't be placed (see above). Check the downloaded folder and free disk space, then run again")"
if [ "$kept" -gt 0 ]; then ok "$(t "고쳐 쓰던 설정 ${kept}개는 그대로 둠(새 판은 같은 자리에 .new)" "Kept ${kept} settings you edited (the new version is next to each as .new)")"; fi
# 대화가 꽉 차기 직전에 「작업 메모부터 남기라」고 알리는 훅을 켠다(처음 설치만 · 끄려면 이 파일을 지운다)
if [ ! -e "$APP/context-warn.enabled" ] && [ ! -e "$APP/context-warn.off" ]; then touch "$APP/context-warn.enabled" && ok "$(t "대화가 꽉 차기 직전 작업 메모 알림 켬(끄려면 ~/.kkc-code/context-warn.off 를 만들고 context-warn.enabled 를 지움)" "Turned on the work-note reminder before the context fills up (to turn it off, create ~/.kkc-code/context-warn.off and delete context-warn.enabled)")"; fi

# ── 3. 하네스(~/.claude) ─────────────────────────────────────────────────
say "$(t "▶ 3/7 하네스(~/.claude)" "▶ 3/7 Harness (~/.claude)")"
mkdir -p "$HOME/.claude/skills"
for sk in "$SRC"/harness/skills/*/; do
  sk="${sk%/}"; nm="$(basename "$sk")"; SD=".claude/skills/$nm"; new=0; own=0; other=0
  if [ ! -e "$HOME/$SD" ]; then
    if cp -R "$sk" "$HOME/$SD"; then
      while IFS= read -r f; do note_put "$SD/${f#"$sk/"}"; done < <(find "$sk" -type f)
      ok "$(t "스킬 $nm" "Skill $nm")"
    fi
    continue
  fi
  while IFS= read -r f; do
    rel="${f#"$sk/"}"; d="$HOME/$SD/$rel"
    if cmp -s "$f" "$d"; then note_put "$SD/$rel"
    elif [ ! -e "$d" ] || untouched "$SD/$rel" "harness/skills/$nm/$rel"; then
      if mkdir -p "$(dirname "$d")" && cp -p "$f" "$d.kkc-new" && mv -f "$d.kkc-new" "$d"; then note_put "$SD/$rel"; rm -f "$d.new"; new=$((new + 1)); fi
    elif [ -n "$(put_sum "$SD/$rel")" ]; then cp -p "$f" "$d.new" && own=$((own + 1))
    else other=1; fi   # 우리가 놓은 적 없는 같은 이름의 스킬(사용자 것)
  done < <(find "$sk" -type f)
  if [ "$other" = 1 ]; then warn "$(t "스킬 $nm 은 이미 있어 그대로 둠" "Skill $nm already exists, left as is")"
  elif [ "$own" -gt 0 ]; then ok "$(t "고쳐 쓰던 스킬 $nm 은 그대로 뒀어요(새 판은 같은 자리에 .new)" "Kept your edited skill $nm (the new version is next to it as .new)")"
  elif [ "$new" -gt 0 ]; then ok "$(t "스킬 $nm 을 새 판으로 바꿨어요" "Updated skill $nm")"
  else ok "$(t "스킬 $nm" "Skill $nm")"; fi
done
CM="$HOME/.claude/CLAUDE.md"; LINE="@~/.kkc-code/CLAUDE.md"
if [ ! -f "$CM" ]; then printf '%s\n' "$LINE" > "$CM" && ok "$(t "~/.claude/CLAUDE.md 를 만들어 KKC CODE 헌장을 부름" "Created ~/.claude/CLAUDE.md that loads the KKC CODE charter")"
elif grep -qxF "$LINE" "$CM"; then ok "$(t "~/.claude/CLAUDE.md 는 이미 헌장을 부름" "~/.claude/CLAUDE.md already loads the charter")"
elif ask "$(t "이미 있는 ~/.claude/CLAUDE.md 끝에 KKC CODE 헌장을 부르는 한 줄($LINE)을 더할까요?" "Add one line ($LINE) to the end of your existing ~/.claude/CLAUDE.md to load the KKC CODE charter?")"; then
  cp -p "$CM" "$CM.bak-kkc-$STAMP" && printf '\n%s\n' "$LINE" >> "$CM" && ok "$(t "한 줄 더함(백업 CLAUDE.md.bak-kkc-$STAMP)" "Added the line (backup CLAUDE.md.bak-kkc-$STAMP)")"
else warn "$(t "더하지 않음. 쓰려면 ~/.claude/CLAUDE.md 에 $LINE 한 줄을 직접 넣으세요" "Not added. To use it, add the line $LINE to ~/.claude/CLAUDE.md yourself")"; fi
# 훅 넣기: put_hooks <settings.json> → 0 바꿈 · 3 이미 다 있음 · 그 밖 실패(그 파일은 그대로)
put_hooks() { "$PY" - "$SRC/harness/claude/hooks.json" "$1" "$NODEB" "$APP" <<'PY'
import json, os, sys
tpl, st, node, app = sys.argv[1:5]
want = json.load(open(tpl, encoding="utf-8"))["hooks"]
d = json.load(open(st, encoding="utf-8")) if os.path.isfile(st) else {}
H = d.setdefault("hooks", {})
# 우리 훅(명령에 앱 폴더가 든 것)은 지난 설치 것을 빼고 지금 것으로 다시 넣는다 — node 경로가 바뀌면 같은 훅이 두 번 들어갔다 · 사용자 훅은 그대로
before = {(ev, h.get("command")) for ev, bl in H.items() for b in bl for h in b.get("hooks", [])}
for ev in list(H):
    keep = []
    for b in H[ev]:
        hs = [h for h in b.get("hooks", []) if app not in h.get("command", "")]
        if hs: keep.append(dict(b, hooks=hs))
    if keep: H[ev] = keep
    else: del H[ev]
add = 0
for ev, blks in want.items():
    have = {h.get("command") for b in H.get(ev, []) for h in b.get("hooks", [])}
    for b in blks:
        hs = []
        for h in b["hooks"]:
            h = dict(h, command=h["command"].replace("{NODE}", node).replace("{KKC}", app))
            if h["command"] not in have:
                hs.append(h); have.add(h["command"])
        if hs:
            nb = {k: v for k, v in b.items() if k != "hooks"}; nb["hooks"] = hs
            H.setdefault(ev, []).append(nb); add += len(hs)
after = {(ev, h.get("command")) for ev, bl in H.items() for b in bl for h in b.get("hooks", [])}
if after == before and os.path.isfile(st):
    print("  ✅ Hooks already in place (settings.json unchanged)" if os.environ.get("KKC_EN") == "1" else "  ✅ 훅은 이미 다 있음(settings.json 은 그대로)"); sys.exit(3)
real = os.path.realpath(st)   # 다른 곳(dotfiles 등)을 가리키는 바로가기면 그 파일에 쓴다(바로가기를 보통 파일로 바꾸지 않게)
tmp = real + ".kkc-new"
json.dump(d, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
json.load(open(tmp, encoding="utf-8"))
if os.path.exists(real): os.chmod(tmp, os.stat(real).st_mode & 0o777)   # 원래 권한 그대로(0600 이던 것을 644 로 만들지 않게)
os.replace(tmp, real)
print(("  ✅ Added %d hook entries (existing ones kept · no duplicates)" if os.environ.get("KKC_EN") == "1" else "  ✅ 훅 %d줄 더함(있던 것은 그대로 · 같은 줄은 다시 안 넣음)") % add)
PY
}
ST="$HOME/.claude/settings.json"
if [ -f "$ST" ] && ! cp -p "$ST" "$ST.bak-kkc-$STAMP"; then die "$(t "settings.json 백업을 만들지 못해 건드리지 않습니다(~/.claude 쓰기 권한 확인)" "Couldn't back up settings.json, so it was left untouched (check write access to ~/.claude)")"; fi
if put_hooks "$ST"; then :
else
  _hrc=$?
  if [ "$_hrc" = 3 ]; then rm -f "$ST.bak-kkc-$STAMP"   # 바뀐 것이 없으면 백업도 남기지 않는다(다시 설치할 때마다 쌓이지 않게)
  else die "$(t "settings.json 에 훅을 넣지 못했습니다(백업 그대로). JSON 형식을 확인하세요" "Couldn't add the hooks to settings.json (backup kept). Check the JSON")"; fi
fi
# 더한 계정(cc-profiles)의 설정에도 같은 훅 — 계정은 만들 때 한 번 베껴 가서, 업데이트가 더한 훅 · 바뀐 node 자리가 그 계정 셀에는 안 갔다(12-24)
nprof=0
for ST in "$APP"/cc-profiles/*/settings.json; do
  if [ ! -f "$ST" ]; then continue; fi
  if ! cp -p "$ST" "$ST.bak-kkc-$STAMP"; then warn "$(t "계정 설정을 백업하지 못해 그대로 뒀어요: $ST" "Couldn't back up an account's settings, left as is: $ST")"; continue; fi
  put_hooks "$ST" >/dev/null 2>&1; _hrc=$?
  if [ "$_hrc" = 0 ]; then nprof=$((nprof + 1)); else rm -f "$ST.bak-kkc-$STAMP"; fi
  if [ "$_hrc" != 0 ] && [ "$_hrc" != 3 ]; then warn "$(t "계정 설정을 읽지 못해 훅을 못 넣었어요(JSON 형식 확인): $ST" "Couldn't add the hooks to an account's settings (check the JSON): $ST")"; fi
done
if [ "$nprof" -gt 0 ]; then ok "$(t "더한 계정 ${nprof}개의 훅도 맞췄어요" "Updated the hooks of ${nprof} added account(s)")"; fi

# ── 4. 푸시(폰 알림) 준비 ─────────────────────────────────────────────────
say "$(t "▶ 4/7 폰 알림 준비" "▶ 4/7 Phone notifications")"
PD="$SUP/push"; mkdir -p "$PD/secrets" && chmod 700 "$PD/secrets"
if [ ! -f "$PD/package.json" ]; then printf '{"name":"kkc-push","private":true,"dependencies":{"web-push":"3.6.7"}}\n' > "$PD/package.json"; fi
NPMB="$(dirname "$NODEB")/npm"
if [ "${KKC_NPM:-}" = "none" ]; then warn "$(t "알림 꾸러미 받기 건너뜀(시험)" "Skipped the notification package (test)")"
elif [ -d "$PD/node_modules/web-push" ]; then ok "$(t "알림 꾸러미 있음" "Notification package present")"
elif [ -x "$NPMB" ] && (cd "$PD" && PATH="$(dirname "$NODEB"):$PATH" "$NPMB" install --no-audit --no-fund --silent >/dev/null 2>&1); then ok "$(t "알림 꾸러미(web-push) 받음" "Installed the notification package (web-push)")"   # npm 은 「#!/usr/bin/env node」라 node 폴더가 PATH 에 있어야 돈다(새 사용자 PATH 엔 Homebrew 가 없다)
else warn "$(t "알림 꾸러미를 받지 못함. 폰 알림만 꺼진 채 돕니다(인터넷 연결 뒤 ./install.sh 를 다시 돌리면 받습니다)" "Couldn't install the notification package. Everything works except phone notifications (run ./install.sh again when online)")"; fi
if [ ! -s "$PD/secrets/vapid.json" ] && [ -d "$PD/node_modules/web-push" ]; then
  (cd "$PD" && "$NODEB" -e 'const k=require("web-push").generateVAPIDKeys();require("fs").writeFileSync("secrets/vapid.json",JSON.stringify(k),{mode:0o600})') \
    && ok "$(t "알림 열쇠를 만듦(이 맥에만 둠)" "Created notification keys (kept on this Mac)")" || warn "$(t "알림 열쇠를 만들지 못함" "Couldn't create notification keys")"
fi
# 훅 ↔ 허브 열쇠: 셀의 훅(상태 · 답 대기 · 폰 알림)이 허브에 보낼 때 대는 값. 없으면 훅이 아무것도 안 보내 셀 상태 · 알림이 모두 멈춘다.
#   훅은 ~/.kkc-code/webterm-push-token.txt 하나를 읽고, 허브는 상태용(같은 파일)과 알림용(push/secrets/push-token.txt)을 따로 본다 → 같은 값을 두 자리에.
#   이미 있으면 그 값을 그대로 쓴다(다시 설치해도 바뀌지 않게) · 값은 화면에 찍지 않는다.
TOKF="$APP/webterm-push-token.txt"; PTOKF="$PD/secrets/push-token.txt"
if [ -s "$TOKF" ]; then HTOK="$(head -n 1 "$TOKF")"; elif [ -s "$PTOKF" ]; then HTOK="$(head -n 1 "$PTOKF")"; else HTOK="$("$PY" -c 'import secrets; print(secrets.token_hex(24))')"; fi
if [ -n "$HTOK" ] && (umask 077; printf '%s\n' "$HTOK" > "$TOKF" && printf '%s\n' "$HTOK" > "$PTOKF") && chmod 600 "$TOKF" "$PTOKF"; then ok "$(t "훅 ↔ 허브 열쇠(이 맥에만 둠)" "Hook ↔ hub key (kept on this Mac)")"
else die "$(t "훅 ↔ 허브 열쇠를 만들지 못했습니다. 셀 상태 · 알림이 돌지 않습니다" "Couldn't create the hook ↔ hub key. Cell status and notifications won't work")"; fi
unset HTOK

# ── 5. 접속 주소(이 맥 · 폰) ──────────────────────────────────────────────
say "$(t "▶ 5/7 접속 주소" "▶ 5/7 Address")"
ORIGIN_LOCAL="http://localhost:$PORT"; ALLOW="$ORIGIN_LOCAL"; RPID="localhost"; WAO="$ORIGIN_LOCAL"; PHONE=""
# 다시 설치(업데이트)는 원래 주소를 그대로 둔다. 패스키는 그 주소(RP ID)에 묶여 있어, 테일스케일이 잠깐 꺼진 때 다시 설치하면 이 맥 주소로 바뀌어 잠겼다.
#   패스키가 이미 있고 같은 포트일 때만(아직 등록 전이면 새로 정한다) · 바꾸려면 --readdress
KEEPADDR=""
# 패스키가 어느 주소의 것인지(RP ID)는 상태 폴더에 따로 적는다(12-24). 서비스 설정에서만 읽던 때는 지웠다 다시 깔면 모르게 되어, 주소가 바뀌었는데
#   옛 패스키를 그대로 두고 등록 주소도 안 줘 잠겼다(--readdress 도 「안 바뀜」으로 봄). 적힌 것이 없으면 지금 설정 → 지우며 옮겨 둔 설정 순으로 본다
RPF="$SUP/webterm-passkey.rpid"; OLDRPID="$(head -n 1 "$RPF" 2>/dev/null)"
for f in "$LA/$L_HUB.plist" "$(ls -t "$LA/$L_HUB.plist.removed-"* 2>/dev/null | head -1)"; do
  if [ -z "$OLDRPID" ] && [ -f "$f" ]; then OLDRPID="$(plist_env "$PY" "$f" WT_RPID)"; fi
done
if [ "$READDR" = 0 ] && [ -f "$LA/$L_HUB.plist" ] && [ -s "$SUP/webterm-passkey.json" ]; then
  KEEPADDR="$("$PY" -c 'import json, plistlib, sys
try: e = plistlib.load(open(sys.argv[1], "rb")).get("EnvironmentVariables") or {}
except Exception: e = {}
try: pk = json.load(open(sys.argv[3], encoding="utf-8"))
except Exception: pk = [1]
v = [str(e.get(k) or "") for k in ("WT_ALLOW_ORIGIN", "WT_RPID", "WT_WAORIGINS")]
print("\t".join(v) if pk and all(v) and str(e.get("WT_PORT") or "") == sys.argv[2] and "\t" not in "".join(v) else "")' "$LA/$L_HUB.plist" "$PORT" "$SUP/webterm-passkey.json" 2>/dev/null)"
fi
TS="${KKC_TAILSCALE:-}"
if [ -z "$TS" ]; then TS="$(pick "$(command -v tailscale 2>/dev/null)" /Applications/Tailscale.app/Contents/MacOS/Tailscale)" || TS=""; fi
[ "$TS" = "none" ] && TS=""
if [ -n "$KEEPADDR" ]; then
  ALLOW="$(printf '%s' "$KEEPADDR" | cut -f1)"; RPID="$(printf '%s' "$KEEPADDR" | cut -f2)"; WAO="$(printf '%s' "$KEEPADDR" | cut -f3)"
  case "$WAO" in https://*) PHONE="$WAO" ;; esac
  ok "$(t "접속 주소는 그대로 ${PHONE:-$ORIGIN_LOCAL}(바꾸려면 ./install.sh --readdress)" "Address kept: ${PHONE:-$ORIGIN_LOCAL} (to change it: ./install.sh --readdress)")"
elif [ "$SERVICES" = 1 ] && [ -n "$TS" ]; then
  DNS="$("$TS" status --json 2>/dev/null | "$PY" -c 'import json,sys
try:
    s = json.load(sys.stdin)["Self"]; print(s["DNSName"].rstrip(".") if s.get("Online") else "")
except Exception: print("")' 2>/dev/null)"
  # 9443 을 다른 프로그램이 이미 테일넷에 열어 두었으면 건드리지 않고 다음 번호로(12-24). 우리가 전에 연 번호가 있으면 그것 먼저
  if [ -n "$DNS" ]; then
    TSW="$(ts_ports "$PY" "$TS" "$PORT" "$OLDPORT")"; pick_ts=""
    for p in $(printf '%s\n' "$TSW" | sed -n 's/^\(94[0-9][0-9]\) ours$/\1/p') 9443 9444 9445 9446 9447 9448 9449 9450; do
      if ! printf '%s\n' "$TSW" | grep -qx "$p other"; then pick_ts="$p"; break; fi
    done
    if [ -z "$pick_ts" ]; then DNS=""; warn "$(t "테일스케일 9443~9450 을 모두 다른 프로그램이 쓰고 있어요" "Tailscale ports 9443-9450 are all in use by other programs")"
    elif [ "$pick_ts" != "$TS_PORT" ]; then TS_PORT="$pick_ts"; if printf '%s\n' "$TSW" | grep -qx "9443 other"; then ok "$(t "9443 은 다른 프로그램이 쓰고 있어 $TS_PORT 로 할게요" "9443 is used by another program, so using $TS_PORT")"; fi; fi
  fi
  if [ -n "$DNS" ] && ask "$(t "테일스케일이 있습니다. 폰에서도 열 수 있게 https://$DNS:$TS_PORT 를 켤까요?" "Tailscale found. Turn on https://$DNS:$TS_PORT so you can open it from your phone too?")"; then
    if "$TS" serve --bg --https="$TS_PORT" "http://127.0.0.1:$PORT" >/dev/null 2>&1; then
      PHONE="https://$DNS:$TS_PORT"; ALLOW="$PHONE,$ORIGIN_LOCAL"; RPID="$DNS"; WAO="$PHONE"
      ok "$(t "폰 주소 $PHONE" "Phone address $PHONE")"
    else warn "$(t "테일스케일 https 를 켜지 못함(관리 화면의 HTTPS 인증서 켜기가 필요할 수 있음). 이 맥에서만 엽니다" "Couldn't turn on Tailscale https (you may need to enable HTTPS certificates in the admin console). Opening on this Mac only")"; fi
  else warn "$(t "폰 연결은 건너뜀. 이 맥에서만 엽니다(나중에 폰을 더하려면 ./install.sh --readdress)" "Skipped phone access. Opening on this Mac only (to add a phone later: ./install.sh --readdress)")"; fi
else ok "$(t "이 맥 주소 $ORIGIN_LOCAL(폰 연결은 건너뜀 · 나중에 폰을 더하려면 테일스케일을 켠 뒤 ./install.sh --readdress)" "This Mac's address $ORIGIN_LOCAL (phone access skipped · to add a phone later, turn on Tailscale and run ./install.sh --readdress)")"; fi

# 주소를 다시 정해(--readdress · 지웠다 다시 깔기 · 포트 바꾸기) 패스키 주소(RP ID)가 바뀌면 옛 패스키는 새 주소에서 안 맞는다. 옆으로 옮겨 두고 새 주소로 다시 등록받는다
#   (나중에 폰을 더하는 길 · 등록은 설치 화면의 일회용 주소로만 받으니 그사이 남이 먼저 등록하지 못한다)
if { [ "$READDR" = 1 ] || [ "$SERVICES" = 1 ]; } && [ -n "$OLDRPID" ] && [ "$OLDRPID" != "$RPID" ] && [ -s "$SUP/webterm-passkey.json" ]; then
  if mv "$SUP/webterm-passkey.json" "$SUP/webterm-passkey.json.bak-readdress-$STAMP"; then
    warn "$(t "접속 주소가 바뀌어($OLDRPID → $RPID) 패스키를 새 주소로 다시 등록합니다(옛 패스키는 webterm-passkey.json.bak-readdress-$STAMP 로 옮겨 둠)" "The address changed ($OLDRPID → $RPID), so you'll register your passkey again for the new address (the old one was moved to webterm-passkey.json.bak-readdress-$STAMP)")"
  else die "$(t "옛 패스키를 옮기지 못해 주소를 바꾸지 않습니다" "Couldn't move the old passkey, so the address is not changed")"; fi
fi
if [ "$SERVICES" = 1 ]; then printf '%s\n' "$RPID" > "$RPF" || warn "$(t "패스키 주소를 적어 두지 못했어요: $RPF" "Couldn't save the passkey address: $RPF")"; fi   # 파일만 놓는 설치(--no-services)의 주소는 진짜가 아니라 안 적는다

# ── 6. 서비스 ───────────────────────────────────────────────────────────
say "$(t "▶ 6/7 서비스" "▶ 6/7 Services")"
SRV="$SUP/webterm-keys.py"; RUNNER="$SUP/claude-webterm.sh"
for f in "$SRV" "$RUNNER" "$SUP/wt-fileproxy.py"; do [ -f "$f" ] || die "$(t "놓였어야 할 파일이 없습니다: $f" "A file that should have been placed is missing: $f")" 2; done
BASEPATH="$HOME/.local/bin:$(dirname "$NODEB"):$(dirname "$CLAUDEB"):$(dirname "$TMUXB"):/usr/bin:/bin:/usr/sbin:/sbin"
"$PY" - "$LA" "$L_HUB" "$L_TERM" "$PY" "$SRV" "$RUNNER" "$HOME" "$BASEPATH" "$LOGD" "$SUP" "$APP" "$PORT" "$TMUXB" "$TTYDB" "$CLAUDEB" "$ALLOW" "$RPID" "$WAO" <<'PY' || die "$(t "서비스 설정 파일을 만들지 못했습니다" "Couldn't create the service files")"
import os, plistlib, sys
la, lh, lt, py, srv, runner, home, path, logd, sup, app, port, tmux, ttyd, claude, allow, rpid, wao = sys.argv[1:19]
common = {"HOME": home, "PATH": path, "LANG": "en_US.UTF-8", "WT_PASTE_DIR": os.path.join(app, "paste")}
hub_env = dict(common, WT_PORT=port, WT_STATIC=os.path.join(app, "hub"), WT_FONTFILE=os.path.join(sup, "webterm-fontsize"),
               WT_TMUX=tmux, WT_SOCK="claude-web", WT_SESSION="claude", WT_AGENT=lt, WT_CLAUDE=claude,
               WT_ALLOW_ORIGIN=allow, WT_RPID=rpid, WT_WAORIGINS=wao, WT_AUTH="1")
# WT_CLAUDE 도 준다 — 위에서 확인한 claude 를 실행기가 다시 찾다가 못 찾으면(nvm · fnm · volta) 첫 셀이 영영 안 떴다(12-24)
term_env = dict(common, WT_TMUX=tmux, WT_TTYD_BIN=ttyd, WT_CLAUDE=claude, WT_PORT=port)   # 셀의 훅이 허브 포트를 안다(KKC_PORT 로 바꿔 설치해도 9090 의 다른 프로그램에 보내지 않게)
def put(label, args, env, log):
    d = {"Label": label, "ProgramArguments": args, "EnvironmentVariables": env, "RunAtLoad": True, "KeepAlive": True,
         "ThrottleInterval": 10, "ProcessType": "Interactive", "WorkingDirectory": home,
         "StandardOutPath": os.path.join(logd, log), "StandardErrorPath": os.path.join(logd, log)}
    p = os.path.join(la, label + ".plist")
    with open(p + ".kkc-new", "wb") as f: plistlib.dump(d, f)
    os.replace(p + ".kkc-new", p)
put(lh, [py, srv], hub_env, "webhub.log")
put(lt, ["/bin/bash", runner], term_env, "webterm.log")
PY
ok "$(t "서비스 설정 둘($L_HUB · $L_TERM)" "Two service files ($L_HUB · $L_TERM)")"
GUI=1
if [ "$SERVICES" = 1 ] && ! "$LAUNCHCTL" print "gui/$(id -u)" >/dev/null 2>&1; then
  GUI=0; warn "$(t "이 맥 화면에 로그인한 세션이 아니라(ssh 등) 서비스를 올리지 못합니다. 화면에서 로그인한 뒤 터미널에서 ./install.sh 를 다시 돌리세요(설정 파일은 놓아 둠)" "Not in a session logged in at this Mac's screen (ssh, etc.), so services can't start. Log in at the screen and run ./install.sh again in Terminal (the service files are in place)")"
fi
if [ "$SERVICES" = 1 ] && [ "$GUI" = 1 ]; then
  for L in "$L_TERM" "$L_HUB"; do
    "$LAUNCHCTL" bootout "gui/$(id -u)/$L" >/dev/null 2>&1 || true
    if "$LAUNCHCTL" bootstrap "gui/$(id -u)" "$LA/$L.plist" >/dev/null 2>&1; then ok "$(t "올림 · $L" "Started · $L")"; else warn "$(t "올리지 못함 · $L(기록: $LOGD)" "Couldn't start · $L (logs: $LOGD)")"; fi
  done
  up=0
  for i in $(seq 1 "$WAIT"); do
    if /usr/bin/curl -s -m 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/auth/status" 2>/dev/null | grep -q '^200$'; then up=1; break; fi
    sleep 0.5
  done
  [ "$up" = 1 ] && ok "$(t "허브 응답 · http://127.0.0.1:$PORT" "Hub responds · http://127.0.0.1:$PORT")" || warn "$(t "허브가 20초 안에 답하지 않음. $LOGD/webhub.log 를 보세요" "The hub didn't respond within 20 seconds. See $LOGD/webhub.log")"
  # 첫 패스키 등록 창(15분): 일회용 번호를 표식에 적고, 번호가 든 주소는 맨 끝에 이 화면에만 찍는다(같은 네트워크의 다른 기기가 먼저 등록하지 못하게)
  if [ ! -f "$SUP/webterm-passkey.json" ]; then
    if REGCODE="$("$PY" "$APP/reg-open.py" --code-only 2>/dev/null)" && [ -n "$REGCODE" ]; then ok "$(t "첫 패스키 등록 창을 열어 둠(15분 · 맨 끝에 나오는 주소로)" "Opened first-passkey registration (15 minutes · use the link shown at the end)")"
    else REGCODE=""; warn "$(t "첫 패스키 등록 창을 열지 못함. 끝난 뒤 python3 ~/.kkc-code/reg-open.py 를 돌리세요" "Couldn't open first-passkey registration. Afterwards, run python3 ~/.kkc-code/reg-open.py")"; fi
  fi
elif [ "$SERVICES" = 0 ]; then warn "$(t "서비스 등록 건너뜀(--no-services)" "Skipped services (--no-services)")"; fi

# ── 7. 미리보기 폴더 허락(바탕화면 · 문서 · 다운로드 · 외장 디스크) ───────────────────
say "$(t "▶ 7/7 미리보기 폴더 허락" "▶ 7/7 Preview folder access")"
if [ "$SERVICES" = 1 ] && [ "$GUI" = 0 ]; then warn "$(t "건너뜀. 허락 창은 화면 로그인 세션에서만 뜹니다" "Skipped. Permission prompts only appear in a session logged in at the screen")"
elif [ "$SERVICES" = 1 ]; then
  for i in $(seq 1 "$WAIT"); do "$TMUXB" -L claude-web has-session -t claude >/dev/null 2>&1 && break; sleep 0.5; done
  if "$TMUXB" -L claude-web has-session -t claude >/dev/null 2>&1; then
    say "$(t "  맥 화면에 「tmux 이(가) … 폴더에 접근하려고 합니다」 창이 차례로 뜨면 「허용」을 눌러 주세요." "  When prompts like “tmux would like to access files in …” appear on the Mac's screen, click Allow.")"
    T="$(mktemp -d /tmp/kkc-tcc.XXXXXX)"
    set -- "$HOME/Desktop" "$HOME/Documents" "$HOME/Downloads"
    /sbin/mount 2>/dev/null | grep -v -e nobrowse -e quarantine | sed -n 's/^.* on \(\/Volumes\/.*\) (.*$/\1/p' > "$T/vols"   # 외장 디스크는 mount 출력에서(디스크를 직접 열면 터미널에도 허락 창이 뜬다)
    while IFS= read -r v; do [ -n "$v" ] && set -- "$@" "$v"; done < "$T/vols"
    TST=""; n=0
    for d in "$@"; do
      n=$((n + 1)); out="$T/$n.json"   # 디스크마다 따로(이름을 바꿔 붙이면 Data-A · Data_A 가 같은 결과 파일이 된다)
      cmd="/usr/bin/python3 $(printf '%q' "$SUP/wt-fileproxy.py") list $(printf '%q' "$d") $(printf '%q' "$out")"   # 이름에 ' 가 있어도 인용이 안 깨지게
      "$TMUXB" -L claude-web run-shell -b "${cmd//\#/##}" >/dev/null 2>&1   # run-shell 은 글을 tmux 서식으로 먼저 푼다. 디스크 이름의 「#(…)」가 명령으로 돌지 않게 # 를 ## 로
      for i in $(seq 1 120); do [ -f "$out" ] || [ -f "$out.err" ] && break; sleep 0.5; done
      case "$d" in "$HOME/Desktop") k=desktop ;; "$HOME/Documents") k=documents ;; "$HOME/Downloads") k=downloads ;; *) k="vol:$(basename "$d")" ;; esac
      if [ -f "$out" ]; then TST="$TST$k=ok\n"; else TST="$TST$k=no\n"; fi
      if [ -f "$out" ]; then ok "$(t "허락됨 · $d" "Allowed · $d")"; else warn "$(t "아직 허락 안 됨 · $d(시스템 설정 › 개인정보 보호 및 보안 › 파일 및 폴더 에서 tmux 를 켜거나, 허브 설정 › 미리보기 폴더 허락 › 다시 받기)" "Not allowed yet · $d (turn on tmux in System Settings › Privacy & Security › Files and Folders, or hub Settings › Preview folder access › Ask again)")"; fi
    done
    rm -rf "$T"
    printf '%b' "$TST" | "$PY" -c 'import json, os, sys, time
p = sys.argv[1]
d = {"ts": int(time.time()), "dirs": dict(l.split("=", 1) for l in sys.stdin.read().splitlines() if "=" in l)}
json.dump(d, open(p + ".tmp", "w"), ensure_ascii=False); os.replace(p + ".tmp", p)' "$SUP/tcc-status.json" && ok "$(t "허브 설정의 「미리보기 폴더 허락」에 결과를 적음" "Saved the result to hub Settings › Preview folder access")"
    say "$(t "  (선택) 모든 폴더를 묻지 않고 열려면 시스템 설정 › 개인정보 보호 및 보안 › 전체 디스크 접근 에 $TMUXB 를 더하세요." "  (Optional) To open every folder without asking, add $TMUXB to System Settings › Privacy & Security › Full Disk Access.")"
  else warn "$(t "셀 터미널(tmux)이 아직 안 떠서 건너뜀. 첫 셀이 뜬 뒤 허브 설정 › 미리보기 폴더 허락 › 다시 받기" "Skipped because the cell terminal (tmux) isn't up yet. Once the first cell is up: hub Settings › Preview folder access › Ask again")"
    _why="$(grep '\[webterm\]' "$LOGD/webterm.log" 2>/dev/null | tail -1)"   # 왜 안 떴는지 실행기가 적은 마지막 줄(못 찾은 프로그램 등)
    if [ -n "$_why" ]; then warn "$(t "셀 터미널 기록의 마지막 줄이에요: $_why" "Last line of the cell terminal log: $_why")"; fi
  fi
else warn "$(t "건너뜀(--no-services)" "Skipped (--no-services)")"; fi

say ""
OPENURL="${PHONE:-$ORIGIN_LOCAL}"
if [ -n "$REGCODE" ]; then
  say "$(t "끝났습니다. 15분 안에 이 주소를 브라우저로 여세요(첫 패스키 등록 · 이 화면에만 나오는 일회용 주소):" "Done. Open this link in a browser within 15 minutes (first passkey registration · a one-time link shown only here):")"
  say "  $OPENURL/#reg=$REGCODE"
  say "$(t "  15분이 지났으면 python3 ~/.kkc-code/reg-open.py 로 새 주소를 받습니다. 등록한 뒤로는 $OPENURL 로 엽니다." "  If 15 minutes have passed, get a new link with python3 ~/.kkc-code/reg-open.py. After registering, open $OPENURL.")"
else say "$(t "끝났습니다. 브라우저로 여세요: $OPENURL" "Done. Open in a browser: $OPENURL")"; fi
[ -n "$PHONE" ] && say "$(t "  폰에서도 같은 주소($PHONE)를 열고 홈 화면에 추가하세요." "  On your phone, open the same address ($PHONE) and add it to the home screen.")"
say "$(t "  처음엔 패스키(지문 · 얼굴)를 등록합니다. 그 뒤 첫 셀에서 Claude 로그인을 마치면 됩니다." "  First you register a passkey (fingerprint · face). Then finish the Claude sign-in in the first cell.")"
