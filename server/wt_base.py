#!/usr/bin/env python3
import collections, os, re

PORT     = int(os.environ.get("WT_PORT", "9090"))
STATIC   = os.environ.get("WT_STATIC", "")
TMUX     = os.environ.get("WT_TMUX", "/opt/homebrew/bin/tmux")
SOCK     = os.environ.get("WT_SOCK", "claude-web")
SESS     = os.environ.get("WT_SESSION", "claude")
AGENT    = os.environ.get("WT_AGENT", "")
# 🖥️ 어느 기계인가 — ttyd 라벨로 가른다(다른 맥 com.kkc-code.webterm · 이 맥 com.kkc-code.webterm). WT_MACHINE 이 있으면 그게 우선.
MACHINE  = os.environ.get("WT_MACHINE") or ("mac" if AGENT == "com.kkc-code.webterm" else "mini")
FONTFILE = os.environ.get("WT_FONTFILE", "")
CLAUDE   = os.environ.get("WT_CLAUDE", os.path.expanduser("~/.local/bin/claude"))
GIT      = "/usr/bin/git" if os.path.exists("/usr/bin/git") else ("/opt/homebrew/bin/git" if os.path.exists("/opt/homebrew/bin/git") else "git")
UID      = os.getuid()
HOME     = os.path.expanduser("~")

JOBS = os.environ.get("WT_JOBS") or (os.path.join(os.path.dirname(FONTFILE), "webterm-jobs.json") if FONTFILE else os.path.join(HOME, "webterm-jobs.json"))
LAYOUT_F = (os.path.join(os.path.dirname(JOBS), "webterm-layout.json") if JOBS else os.path.join(HOME, "webterm-layout.json"))
# --- 🟢 Agent Pulse: 창별 Claude 상태(훅 -> /agent-event -> 파일 -> /agent-state) ---
AGENT_STATE_F   = (os.path.join(os.path.dirname(JOBS), "webterm-agent-state.json") if JOBS else os.path.join(HOME, "webterm-agent-state.json"))
_PROJDIR = os.path.join(HOME, ".claude", "projects")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# 📍wt_base:1
OPLOG = collections.deque(maxlen=200)              # 최근 제어요청 (경로+코드) — /ops-log

# 📍wt_base:2
ALLOWED_ORIGINS = set(o for o in (os.environ.get("WT_ALLOW_ORIGIN") or "").split(",") if o)   # 공개판: 설치 도구가 이 맥의 접속 주소를 WT_ALLOW_ORIGIN 에 적는다

# 📍wt_base:3
COOKIE_NAME = "kkc_auth"

# 📍wt_base:4
def _cookie_from(headers):
    for part in (headers.get("Cookie", "") or "").split(";"):
        part = part.strip()
        if part.startswith(COOKIE_NAME + "="): return part[len(COOKIE_NAME) + 1:]
    return ""
