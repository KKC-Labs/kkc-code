#!/usr/bin/env python3
# Recreate the claude-web tmux session from a saved layout (index/name/cwd) and
# run `claude --continue` in each window so post-reboot you resume where you left off.
import sys, os, json, subprocess, re, shutil, time
TMUX, SOCK, SESS, LAYOUT, HOME, CLAUDE, CONF = (sys.argv[1:8] + [""]*8)[:7]
try: wins = json.load(open(LAYOUT))
except Exception: wins = []
wins = [w for w in wins if isinstance(w, dict) and w.get("cwd") and str(w.get("n") or "") != "🔑login"]
if not wins: sys.exit(1)
try: shutil.copy2(LAYOUT, LAYOUT + ".boot")      # 이번 복원이 쓴 셀 구성 한 벌 — 끝내 못 띄운 셀이 있어도 이름 · 대화를 잃지 않게(허브는 2분 뒤 지금 창들로 다시 저장한다)
except Exception: pass
def tm(*a):
    ""
    try: return subprocess.run([TMUX, "-L", SOCK] + list(a), capture_output=True, text=True, timeout=10)
    except Exception as ex: return subprocess.CompletedProcess(a, 124, "", type(ex).__name__)
def note(s):   # 실행기가 이 스크립트의 출력을 버린다 — 실패는 layout 옆 .guard.log 에 남긴다
    try:
        with open(LAYOUT + ".guard.log", "a", encoding="utf-8") as f: f.write("%s 복원 · %s\n" % (time.strftime("%m-%d %H:%M:%S"), s))
    except Exception: pass
def cwd_of(w):
    c = w.get("cwd") or HOME
    return c if os.path.isdir(c) else HOME
def name_of(w):
    n = (str(w.get("n") or "cc")).replace("\n", " ").replace("\t", " ").strip()[:40]
    return n or "cc"
_PERM = ""
try:
    _p = open(os.path.join(HOME, ".kkc-code", "claude-perm"), encoding="utf-8").read().strip()
    if _p in ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan"): _PERM = " --permission-mode " + _p
except Exception: pass
CMD = "clear; '%s'" % (CLAUDE,) + _PERM   # sid 없는 창에 --continue 금지(같은 cwd 다른 셀 세션 강탈) — 신규 세션으로
CMD_RESUME = "clear; '%s' --resume %s" + _PERM + " || '%s'" + _PERM   # resume 실패 폴백에 --continue 금지
def ids():
    """세션의 창 ID 목록 — 못 읽으면 None(빈 목록과 다르다 · 빈 목록으로 읽으면 있던 창을 새로 만든 창으로 착각했다 · 6)."""
    r = tm("list-windows", "-t", SESS, "-F", "#{window_id}")
    return (r.stdout or "").split() if r.returncode == 0 else None
LATE = []      # new-session 이 시간 초과였나 — 그때만 「이미 있는 세션」이 내가 만든 것일 수 있다(아니면 다른 복원 · 폴백이 만든 남의 세션이라 손대지 않는다)
def mk(w, *how):
    """그 셀의 창을 만든다 → 창 ID(못 만들면 ""). 늦게 대답했을 뿐 만들어졌으면 그 창을 찾아 쓴다(둘이 되지 않게)."""
    first = how[0] == "new-session"; had = set() if first else ids()
    r = tm(*(how + ("-n", name_of(w), "-c", cwd_of(w).replace("#", "##"), "-P", "-F", "#{window_id}")))
    got = (r.stdout or "").split()
    if r.returncode == 0 and got and got[0].startswith("@"): return got[0]
    if first and r.returncode == 124: LATE.append(1)
    now = ids()
    new = [x for x in now if x not in had] if now is not None and had is not None and (LATE or not first) else []   # 앞뒤 목록을 둘 다 읽었을 때만 「새로 생긴 창」을 가린다
    if len(new) > 1: new = []                                                       # 둘 이상이면 어느 것이 내 것인지 모른다
    note("⚠️ 창을 못 만듦 %s: %s%s" % (name_of(w), (r.stderr or "").strip()[:120] or "rc=%d" % r.returncode, " → 만들어져 있었음" if new else ""))
    return new[0] if new else ""
idxs = [""] * len(wins)
for n in range(4):
    idxs[0] = mk(wins[0], "new-session", "-d", "-s", SESS, "-x", "220", "-y", "50")
    if idxs[0] or (ids() and not LATE): break      # 남의 세션이 이미 있다 — 손대지 않고 끝(rc 2)
    time.sleep(1 + n)
if not idxs[0]: sys.exit(2)
tm("set", "-g", "base-index", "1"); tm("setw", "-g", "pane-base-index", "1")
for k, w in enumerate(wins):
    if k: idxs[k] = mk(w, "new-window", "-t", SESS + ":")
for n in range(5):   # 못 만든 셀은 조금 뒤 다시 — 앞 셀 바로 뒤에 끼워 순서를 지킨다
    miss = [k for k in range(len(wins)) if not idxs[k]]
    if not miss: break
    time.sleep((1, 2, 4, 8, 16)[n])
    for k in miss: idxs[k] = mk(wins[k], "new-window", "-d", "-a", "-t", next(idxs[j] for j in range(k - 1, -1, -1) if idxs[j]))
if CONF and os.path.exists(CONF): tm("source-file", CONF)
tm("move-window", "-r")
try: from wt_pane import respawn as _respawn
except Exception: _respawn = None
FAILED = []   # 창은 있는데 끝내 못 띄운 셀 — 「N창」에 같이 세지 않고 이름을 남긴다(7)
SEEN = set()  # 이번 복원에서 이미 연 대화 — 같은 sid 가 두 줄이면 둘째는 새 대화로(한 대화를 두 셀이 물지 않게 · 8)
def go(wid, nm, cwd, cmd):
    """→ 그 셀의 창 ID(바꿔 끼웠으면 새 것)."""
    if _respawn:
        for n in range(3):   # 부팅 직후 바쁠 때 한 번 실패 · 시간 초과로 그 셀만 빠지지 않게(산 창에 다시 하는 것은 안전하다 · 빈 창은 respawn 이 새 창으로 바꾼다)
            ok, nw, why = _respawn(TMUX, SOCK, wid, cwd, cmd, name=nm); wid = nw or wid
            if why: note("%s %s: %s" % ("되살림" if ok else "⚠️ 못 띄움(%d번째)" % (n + 1), nm, why))
            if ok or why.startswith(("다른 셀", "판이 여럿")): break                     # 창을 못 읽은 것(시간 초과)은 다시 본다 · 남의 창은 그만(7)
            time.sleep(1 + n)
        if not ok: FAILED.append(nm)
        return wid
    tm("respawn-pane", "-k", "-t", wid, "-c", cwd.replace("#", "##"), cmd)   # 도구가 없는 기계 — 갓 만든 창이라 한 번은 안전하다(빈 창에 두 번 하지만 않으면 된다)
    return wid
import shlex
RC = os.path.join(HOME, ".kkc-code", "resume-cell.sh")
# 🧩 Claude 가 아닌 셀(예: Antigravity `agy`) — 창이름→명령 등록부.
#   ★없으면 이 루프가 **모든 창을 claude 로 되살려** 그 셀을 조용히 갈아엎는다(재부팅 한 번이면 사라진다).
#   형식: 창이름<TAB>명령  ·  '#' 주석 허용. 명령은 그대로 zsh -lc 로 실행된다.
NONCC = {}
try:
    _f = os.path.join(HOME, ".kkc-code", "cell-commands.map")
    for _l in (open(_f, encoding="utf-8") if os.path.exists(_f) else []):
        if _l.startswith("#") or "\t" not in _l: continue
        _n, _c = _l.rstrip("\n").split("\t", 1)
        if _n.strip() and _c.strip(): NONCC[_n.strip()] = _c.strip()
except Exception:
    NONCC = {}
def wait_dir(w, cmd):
    c = str(w.get("cwd") or ""); q = shlex.quote
    if not c or os.path.isdir(c): return cmd
    if not c.startswith("/Volumes/"): note("⚠️ %s: 폴더가 없어 홈에서 엶 · %s" % (name_of(w), c)); return cmd
    note("💾 %s: 외장 디스크가 아직 안 붙음 · 그 창에서 2분까지 기다림 · %s" % (name_of(w), c))
    return "/bin/zsh -lc %s" % q("d=%s; [ -d \"$d\" ] || echo \"외장 디스크를 기다려요 · $d\"; for i in {1..60}; do [ -d \"$d\" ] && break; sleep 2; done; "
        "cd \"$d\" 2>/dev/null || echo \"$(date '+%%m-%%d %%H:%%M:%%S') 복원 · ⚠️ \"%s\": 디스크가 안 붙어 홈에서 엶 · $d\" >> %s; exec %s" % (q(c), q(name_of(w)), q(LAYOUT + ".guard.log"), cmd))
for k, idx in enumerate(idxs):
    if not idx: continue      # 끝내 못 만든 셀(위에 기록)
    w = wins[k]; _nm = name_of(w)
    if _nm in NONCC:      # Claude 셀이 아니다 — 등록된 명령으로 되살리고 sid 로직을 건너뛴다
        idxs[k] = go(idx, _nm, cwd_of(w), wait_dir(w, "/bin/zsh -lc %s" % shlex.quote(NONCC[_nm] + "; exec /bin/zsh -l")))
        continue
    sid = w.get("sid") or ""
    if sid and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", str(sid)): sid = ""
    if sid and sid in SEEN: note("⚠️ 같은 대화가 두 줄 %s: 둘째는 새 대화로" % _nm); sid = ""
    if sid: SEEN.add(sid)   # 셸 보간 전 화이트리스트(상류 살균에 의존하지 않게 — 방어심화)
    if os.path.exists(RC):
        cmd = "/bin/zsh -l %s %s" % (shlex.quote(RC), shlex.quote(sid or "none"))
    else:
        inner = (CMD_RESUME % (CLAUDE, sid, CLAUDE)) if sid else CMD
        cmd = "/bin/zsh -lc %s" % shlex.quote(inner + "; exec /bin/zsh -l")
    idxs[k] = go(idx, _nm, cwd_of(w), wait_dir(w, cmd))
tm("move-window", "-r")
tm("select-window", "-t", idxs[0])
_n = sum(1 for x in idxs if x)
note("%d창%s%s" % (_n, "" if _n == len(wins) else " · ⚠️ 빠진 셀 " + " · ".join(name_of(wins[k]) for k in range(len(wins)) if not idxs[k]), (" · ⚠️ 못 띄운 셀 " + " · ".join(FAILED)) if FAILED else ""))
print("restored %d windows" % _n)
sys.exit(0)
