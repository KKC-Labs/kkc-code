#!/bin/bash
set -u
export HOME="${HOME:-$(/usr/bin/dscl . -read "/Users/$(/usr/bin/id -un)" NFSHomeDirectory 2>/dev/null | awk '{print $2}')}"   # 공개판: launchd 가 준 홈(없으면 계정 정보에서)
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/opt/homebrew/opt/node/bin:/usr/bin:/bin:/usr/sbin:/sbin${PATH:+:$PATH}"
export LANG="en_US.UTF-8"
export TERM="xterm-256color"
export WEBTERM_NOTIFY=1   # scopes the claude Stop-hook telegram notify to web-terminal sessions only
export CLAUDE_CODE_DISABLE_ALTERNATE_SCREEN=1 CLAUDE_CODE_DISABLE_VIRTUAL_SCROLL=1   # classic renderer => transcript lands in tmux scrollback (phone scroll-back). 2.1.x는 virtual-scroll(alt-screen)이 기본→둘 다 꺼야 스크롤백 완전(안그럼 스크롤업 시 줄 유실)
# 🔑 다계정: 활성 프로필(cc-profiles/active)이 있으면 CLAUDE_CONFIG_DIR로 그 계정 사용(계정별 키체인 격리). 없으면 기본 키체인.
#   ⚠️ 인터랙티브 claude는 CLAUDE_CODE_OAUTH_TOKEN(env토큰)을 무시하고 키체인을 씀 → 계정전환은 CLAUDE_CONFIG_DIR 프로필로만.
_PROFDIR="$HOME/.kkc-code/cc-profiles"
if [ -f "$_PROFDIR/active" ]; then
  _PROFL="$(cat "$_PROFDIR/active" 2>/dev/null)"
  [ -n "$_PROFL" ] && [ -d "$_PROFDIR/$_PROFL" ] && export CLAUDE_CONFIG_DIR="$_PROFDIR/$_PROFL"
fi

TMUX_BIN="${WT_TMUX:-/opt/homebrew/bin/tmux}"
TTYD_BIN="${WT_TTYD_BIN:-/opt/homebrew/bin/ttyd}"
CLAUDE_BIN="${WT_CLAUDE:-}"; [ -x "$CLAUDE_BIN" ] || CLAUDE_BIN="$HOME/.local/bin/claude"; [ -x "$CLAUDE_BIN" ] || CLAUDE_BIN="$(command -v claude)"

SESSION="claude"
SOCK="claude-web"
WORKDIR="$HOME"                # start in home folder
BIND_ADDR="127.0.0.1"
PORT="7681"
LABEL="$(/usr/sbin/scutil --get LocalHostName 2>/dev/null || hostname -s)"   # 공개판: 이 맥 이름(tmux 왼쪽 표 · 터미널 제목)
SUP="$HOME/Library/Application Support/kkc-code"
CONF="$SUP/webterm.tmux.conf"
FONTFILE="$SUP/webterm-fontsize"
FS="$(cat "$FONTFILE" 2>/dev/null || echo 16)"; case "$FS" in ''|*[!0-9]*) FS=16;; esac
_perm="$(tr -d ' \t\r\n' < "$HOME/.kkc-code/claude-perm" 2>/dev/null)"   # 공개판: 보통 권한 모드가 기본 · 고르려면 이 파일에 acceptEdits 처럼 한 낱말(설치 도구가 만든다)
_pa=""; case "$_perm" in acceptEdits|auto|bypassPermissions|manual|dontAsk|plan) _pa=" --permission-mode $_perm";; esac   # bash 3.2 · set -u — 빈 배열을 펼치면 죽는다(글자로)
CLAUDE_CMD="'$CLAUDE_BIN'$_pa"   # 공개판: 첫 창도 보통 권한 모드(고른 모드가 있으면 그것)

for b in "tmux:$TMUX_BIN" "ttyd:$TTYD_BIN" "claude:$CLAUDE_BIN"; do
  if [ ! -x "${b#*:}" ]; then echo "[webterm] $(date '+%F %T') missing ${b%%:*}(${b#*:}); sleep 30" >&2; sleep 30; exit 1; fi
done

cd "$WORKDIR" 2>/dev/null || cd "$HOME"

# 🔁 재부팅 후 세션 복원: 저장된 레이아웃 있으면 창 재생성 + 각 창 claude --continue (실패시 아래 기본생성)
if ! "$TMUX_BIN" -L "$SOCK" has-session -t "$SESSION" 2>/dev/null && [ -s "$SUP/webterm-layout.json" ] && [ -f "$SUP/webterm-restore.py" ]; then
  _rh_since="$(date +%s)"
  if /usr/bin/python3 "$SUP/webterm-restore.py" "$TMUX_BIN" "$SOCK" "$SESSION" "$SUP/webterm-layout.json" "$HOME" "$CLAUDE_BIN" "$CONF" >/dev/null 2>&1; then
    if [ -f "$HOME/.kkc-code/reboot-helper.py" ] && [ -f "$HOME/.kkc-code/detach-run.py" ]; then
      /usr/bin/python3 "$HOME/.kkc-code/detach-run.py" /usr/bin/python3 "$HOME/.kkc-code/reboot-helper.py" after --boot --since "$_rh_since" >/dev/null 2>&1 || true
    fi
  fi
fi
if ! "$TMUX_BIN" -L "$SOCK" has-session -t "$SESSION" 2>/dev/null; then
  _sh="${SHELL:-}"; case "${_sh##*/}" in zsh|bash|fish) [ -x "$_sh" ] || _sh=/bin/zsh ;; *) _sh=/bin/zsh ;; esac
  _w0="$("$TMUX_BIN" -L "$SOCK" new-session -d -P -F '#{window_id}' -s "$SESSION" -n cc -c "$WORKDIR" -x 220 -y 50 "$_sh" -lic "clear; $CLAUDE_CMD; exec '$_sh' -l")"
  "$TMUX_BIN" -L "$SOCK" new-window  -t "${SESSION}:" -n shell -c "$WORKDIR"
  [ -n "$_w0" ] && "$TMUX_BIN" -L "$SOCK" select-window -t "$_w0"
  [ -f "$CONF" ] && "$TMUX_BIN" -L "$SOCK" source-file "$CONF"
  "$TMUX_BIN" -L "$SOCK" set -g status-left "#[bg=colour90,fg=white,bold] $LABEL #[default] "
  "$TMUX_BIN" -L "$SOCK" move-window -r   # 창 인덱스 1부터로 재번호
fi

# 훅 발화 보장: tmux 서버 글로벌 env에 WEBTERM_NOTIFY 주입 → 이미 떠있는 서버에서 새 창을 만들어도 상속(세션 생성 경로 무관). 서버 존재 후라 항상 실행됨.
"$TMUX_BIN" -L "$SOCK" set-environment -g WEBTERM_NOTIFY 1 2>/dev/null || true
if [ -n "${WT_CLAUDE:-}" ]; then "$TMUX_BIN" -L "$SOCK" set-environment -g WT_CLAUDE "$WT_CLAUDE" 2>/dev/null || true; fi
if [ -n "${WT_PASTE_DIR:-}" ]; then "$TMUX_BIN" -L "$SOCK" set-environment -g WT_PASTE_DIR "$WT_PASTE_DIR" 2>/dev/null || true; fi

TTYD_SOCK="$SUP/webterm-ttyd.sock"
rm -f "$TTYD_SOCK"      # 지난 실행이 남긴 소켓 파일(비정상 종료) — 남아 있으면 못 뜬다
umask 077
echo "[webterm] $(date '+%F %T') starting ttyd unix:${TTYD_SOCK} font=${FS}" >&2
exec "$TTYD_BIN" \
  -i "$TTYD_SOCK" -O -W -m 8 -T xterm-256color \
  -t titleFixed="claude@${LABEL}" -t fontSize=${FS} -t 'theme={"background":"#121212"}' \
  -t cursorBlink=true -t disableLeaveAlert=true -t rendererType=dom -t reconnect=5 \
  "$TMUX_BIN" -L "$SOCK" attach-session -t "$SESSION"
