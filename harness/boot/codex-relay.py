#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""codex-relay.py <이어받기 폴더>: Claude 셀이 한도에 걸린 동안 그 셀 안에서 codex 가 일을 이어받는 실행기.
허브(codex 이어받기)가 셀 판을 이 실행기로 다시 띄우고, 사람이 Claude 로 되돌리면 판을 resume-cell.sh 로 되돌린 뒤
이 폴더의 기록으로 인계 요약을 만들어 Claude 에게 넣는다.
격리: codex 는 비대화형(`codex exec`)으로 · 작업 폴더 쓰기만 되는 샌드박스로 돈다. 사용자 설정 · 실행 규칙은 읽지 않는다.
이 폴더에 쓰는 것(허브가 읽는다): state.json(지금 상태) · events.jsonl(codex 사건 + 턴 표시) · last.md(마지막 답) · stderr.log
"""
import codecs, json, os, queue, re, select, shutil, signal, subprocess, sys, threading, time, unicodedata

D = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else ""
if D: os.environ.setdefault("CODEX_HOOK_LOG", os.path.join(D, "hooks.log"))   # 훅 다리가 불릴 때마다 한 줄(hook_args · 훅은 안 돌아도 조용하다 — 밖에서 본다)
CFG = {}
CHILD = {"p": None, "cut": False}   # cut = 턴은 시작됐는데(phase=run) codex 가 아직 안 떴을 때 들어온 Ctrl+C — 뜨자마자 넘긴다(run_turn · on_int)
TTY = sys.stdin.isatty()
_DIS = ("plugins", "apps", "computer_use", "browser_use", "browser_use_external", "in_app_browser", "image_generation")
_LIMIT = re.compile(r"usage limit|rate limit|too many requests|\b429\b|quota", re.I)
_BACK = ("/claude", "/back", "/돌아가기")
C_DIM, C_RED, C_GRN, C_YEL, C_OFF = "\x1b[2m", "\x1b[31m", "\x1b[32m", "\x1b[33m", "\x1b[0m"
OUT_LOCK = threading.RLock()


def out_raw(s):
    with OUT_LOCK:
        try:
            sys.stdout.write(s); sys.stdout.flush()
        except Exception:
            pass


def out(s=""):
    out_raw(s.replace("\n", "\r\n") + "\r\n")     # 줄 단위 tty 를 껐으니 줄바꿈은 직접 맨 앞으로


def now_hm():
    return time.strftime("%H:%M")


def jdump(path, obj):
    tmp = "%s.tmp%d" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


STATE = {"phase": "boot", "thread": "", "turn": 0, "pid": 0, "since": time.time(), "t": time.time(), "last": "", "limit": "", "err": ""}


def state(**kw):
    STATE.update(kw); STATE["t"] = time.time()
    try: jdump(os.path.join(D, "state.json"), STATE)
    except Exception: pass


def log_event(obj):
    try:
        with open(os.path.join(D, "events.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ── 입력 — 줄 단위 tty 를 끄고(ICANON·ECHO 끔 · ISIG 는 둔다 = Ctrl+C 는 SIGINT) 읽는 쓰레드가 줄을 편집해 큐에 넣는다 ──
ORIG = {"tty": None}
IN = {"lock": threading.Lock(), "cv": threading.Condition(), "lines": [], "cur": "", "echo": False, "esc": "",
      "dec": codecs.getincrementaldecoder("utf-8")("replace")}


def tty_setup():
    if not TTY: return
    try:
        import termios
        ORIG["tty"] = termios.tcgetattr(0)
        a = termios.tcgetattr(0)
        a[3] &= ~(termios.ICANON | termios.ECHO)
        a[6][termios.VMIN] = 1; a[6][termios.VTIME] = 0
        termios.tcsetattr(0, termios.TCSANOW, a)
    except Exception:
        ORIG["tty"] = None


def tty_restore():
    if ORIG["tty"] is None: return
    try:
        import termios
        termios.tcsetattr(0, termios.TCSANOW, ORIG["tty"])
    except Exception:
        pass


def _cw(ch):
    if unicodedata.combining(ch): return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def want_back():
    try:
        with open(os.path.join(D, "want-back"), "w") as f: f.write(str(time.time()))
    except Exception:
        pass
    out(C_GRN + "Claude 로 돌아가기를 허브에 알렸습니다 · 곧 Claude 가 다시 뜹니다(그 셀 계정)" + C_OFF)


def feed(data):
    """키 입력 바이트 → 줄 편집. 지우기(␡·^H)·줄 지우기(^U)·Enter 만 처리하고 이스케이프 열·그 밖 제어 글자는 버린다. 완성된 줄은 큐로 · /claude 는 바로."""
    for ch in IN["dec"].decode(data):
        if IN["esc"]:
            IN["esc"] += ch; e = IN["esc"]
            if (len(e) == 2 and ch != "[") or (len(e) > 2 and 0x40 <= ord(ch) <= 0x7E) or len(e) > 64: IN["esc"] = ""
            continue
        if ch == "\x1b": IN["esc"] = ch; continue
        if ch in ("\r", "\n"):
            line = IN["cur"]; IN["cur"] = ""
            if IN["echo"]: out_raw("\r\n")
            if line.strip() in _BACK: want_back(); continue
            with IN["cv"]:
                IN["lines"].append((time.time(), line)); IN["cv"].notify_all()
            continue
        if ch in ("\x7f", "\x08"):
            if IN["cur"]:
                c = IN["cur"][-1]; IN["cur"] = IN["cur"][:-1]
                if IN["echo"]: w = _cw(c); out_raw("\b" * w + " " * w + "\b" * w)
            continue
        if ch == "\x15":
            if IN["echo"] and IN["cur"]:
                w = sum(_cw(c) for c in IN["cur"]); out_raw("\b" * w + " " * w + "\b" * w)
            IN["cur"] = ""; continue
        if ch == "\t" or ch >= " ":
            IN["cur"] += ch
            if IN["echo"]: out_raw(ch)


def reader():
    while True:
        try:
            r, _, _ = select.select([0], [], [], 1.0)
            if not r: continue
            b = os.read(0, 65536)
        except (InterruptedError, OSError, ValueError):
            time.sleep(0.5); continue
        if not b:                          # 입력이 닫혔다 — 헛돌지 않게
            time.sleep(1.0); continue
        try:
            with IN["lock"]: feed(b)
        except Exception:
            pass


def read_msg():
    """사람이 보낸 말 하나 — 허브 입력창은 글 + Enter 로, 여러 줄은 줄마다 오므로 0.4초 안에 이어 오는 줄을 한 덩어리로 묶는다."""
    with IN["cv"]:
        while not IN["lines"]: IN["cv"].wait(1.0)
    while True:
        time.sleep(0.1)
        with IN["cv"]:
            if time.time() - IN["lines"][-1][0] >= 0.4:
                lines = [l for _t, l in IN["lines"]]; IN["lines"][:] = []; break
    return "\n".join(lines).strip()


def prompt():
    with IN["lock"]:
        IN["echo"] = True
        out_raw("› " + IN["cur"])          # 일하는 동안 쳐 둔 반쪽 줄이 있으면 이어서 보이게


# ── codex 프로세스 나무 ──
SEEN = {}                                   # 이번 판에서 본 codex 자손 pid → (pgid, 명령 앞부분)


def ps_table():
    try:
        out_ = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,command="], capture_output=True, text=True, timeout=5).stdout or ""
    except Exception:
        return {}
    t = {}
    for ln in out_.splitlines():
        f = ln.split(None, 3)
        if len(f) >= 3 and all(x.isdigit() for x in f[:3]):
            t[int(f[0])] = (int(f[1]), int(f[2]), (f[3] if len(f) > 3 else "")[:80])
    return t


def tree(root, tab=None):
    ""
    tab = ps_table() if tab is None else tab
    kids = {}
    for pid, (pp, _g, _c) in tab.items(): kids.setdefault(pp, []).append(pid)
    res = {}; todo = [int(root)]
    while todo:
        x = todo.pop()
        if x in res or x <= 1 or x not in tab: continue
        res[x] = (tab[x][1], tab[x][2]); todo += kids.get(x, [])
    return res


def kill_pids(pids):
    """{pid: (pgid, 명령)} 을 끈다 → TERM(그룹째) · 3초 안에 안 죽으면 KILL. ★그새 번호가 다른 프로세스에 다시 쓰였을 수 있다 — 명령이 같은 것만."""
    if not pids: return 0
    me = os.getpgrp(); n = 0
    def same(tab, pid):
        x = tab.get(pid)
        return bool(x) and (x[1], x[2]) == pids[pid]
    tab = ps_table()
    live = [p for p in pids if same(tab, p)]
    for p in live:
        g = pids[p][0]
        try:
            if g > 1 and g != me: os.killpg(g, signal.SIGTERM)
        except Exception: pass
        try: os.kill(p, signal.SIGTERM); n += 1
        except Exception: pass
    end = time.time() + 3.0
    while live and time.time() < end:
        time.sleep(0.2); tab = ps_table(); live = [p for p in live if same(tab, p)]
    for p in live:
        try: os.kill(p, signal.SIGKILL)
        except Exception: pass
    return n


def watch(p):
    """턴 동안 codex 나무를 2초마다 적어 둔다 — 그 사이 떨어져 나간(ppid 1) 자손도 끌 수 있게."""
    while p.poll() is None:
        try:
            for pid, v in tree(p.pid).items(): SEEN.setdefault(pid, v)
        except Exception:
            pass
        time.sleep(2.0)


def kill_left():
    """이번 판에서 본 codex 자손 중 아직 살아 있는 것을 끈다(실행기 자신·판 그룹은 빼고)."""
    mine = os.getpid()
    left = {p: v for p, v in SEEN.items() if p != mine}
    n = kill_pids(left)
    SEEN.clear()
    return n


def codex_bin():
    c = CFG.get("codex") or ""
    if c and os.path.isfile(c) and os.access(c, os.X_OK): return c
    return shutil.which("codex") or "/opt/homebrew/bin/codex"


_FEAT = {"v": None}


def disables():
    ""
    if _FEAT["v"] is None:
        try:
            r = subprocess.run([codex_bin(), "features", "list"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            names = set(l.split()[0] for l in (r.stdout or "").splitlines() if l.strip()) if r.returncode == 0 else set()
        except Exception:
            names = set()
        _FEAT["v"] = [f for f in _DIS if f in names] if names else list(_DIS)
    return _FEAT["v"]


def hook_args(brief_resume=False):
    ""
    hk = os.path.join(os.path.dirname(os.path.abspath(__file__)), "codex-hook.py")
    if not os.path.isfile(hk) or re.search(r"[^A-Za-z0-9_./-]", hk): return []   # 경로에 특수 글자가 있으면 따옴표 처리를 하지 않고 훅 없이(배포 자리 ~/.kkc-code 은 해당 없음)
    cmd = json.dumps("/usr/bin/python3 " + hk)     # JSON 글 = TOML 기본 글
    return ["--dangerously-bypass-hook-trust",
            "-c", 'hooks.PreToolUse=[{matcher="^(Bash|apply_patch)$",hooks=[{type="command",command=%s,timeout=20}]}]' % cmd,
            "-c", 'hooks.SessionStart=[{matcher="%s",hooks=' % ("^(startup|resume)$" if brief_resume else "^startup$") + '[{type="command",command=%s,timeout=20,additionalContextLimit=6000}]}]' % cmd]


def base_args(brief_resume=False):
    a = ["--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"] + hook_args(brief_resume)
    if CFG.get("model"): a += ["-m", CFG["model"]]
    if CFG.get("effort"): a += ["-c", 'model_reasoning_effort="%s"' % CFG["effort"]]
    if CFG.get("tier"): a += ["-c", 'service_tier="%s"' % CFG["tier"]]
    a += ["-c", 'approval_policy="never"', "-c", "sandbox_workspace_write.exclude_slash_tmp=true"]
    for f in disables(): a += ["--disable", f]
    return a + ["-o", os.path.join(D, "last.md")]


def short_cmd(c):
    c = str(c or "")
    m = re.match(r'^/bin/(?:zsh|bash|sh) -l?c "(.*)"$', c, re.S)
    if m: c = m.group(1).replace('\\"', '"')
    c = c.replace("\n", " ⏎ ")
    return c if len(c) <= 260 else c[:257] + "…"


SHOWN = {"t": ""}                      # 이 턴에 화면에 낸 마지막 답(show)


def show(o):
    """codex 사건 한 줄 → 셀 화면에 사람이 읽을 줄."""
    t = o.get("type"); it = o.get("item") if isinstance(o.get("item"), dict) else {}
    k = it.get("type")
    if t == "thread.started":
        state(thread=str(o.get("thread_id") or ""))
        return
    if t == "turn.completed":
        u = o.get("usage") or {}
        out(C_GRN + "턴 끝 %s" % now_hm() + (" · 출력 %s 토큰" % u.get("output_tokens") if u.get("output_tokens") is not None else "") + C_OFF)
        return
    if t in ("turn.failed", "error"):
        msg = str(((o.get("error") or {}).get("message") if isinstance(o.get("error"), dict) else "") or o.get("message") or "")
        if _LIMIT.search(msg): state(limit=msg[:300]); out(C_YEL + "codex 도 한도에 걸렸습니다 — " + msg[:300] + C_OFF)
        else: out(C_RED + "오류 · " + (msg[:400] or t) + C_OFF)
        state(err=msg[:300])
        return
    if t == "item.started" and k == "command_execution":
        out(C_DIM + "▸ " + short_cmd(it.get("command")) + C_OFF)
        return
    if t != "item.completed": return
    if k == "agent_message":
        txt = str(it.get("text") or "").strip()
        if txt and txt == SHOWN["t"]: return
        if txt:
            SHOWN["t"] = txt
            state(last=txt[:4000])
            lines = txt.split("\n")
            out("codex: " + lines[0])
            for l in lines[1:]: out("       " + l)
    elif k == "command_execution":
        ec = it.get("exit_code")
        if ec not in (0, None):
            tail = [l for l in str(it.get("aggregated_output") or "").splitlines() if l.strip()][-3:]
            out(C_RED + "  실패 · 종료 코드 %s" % ec + C_OFF + ("" if not tail else C_DIM + " · " + " ⏎ ".join(tail)[:300] + C_OFF))
    elif k == "file_change":
        for ch in (it.get("changes") or []):
            if isinstance(ch, dict): out("고침 %s %s" % (ch.get("kind") or "", ch.get("path") or ""))
    elif k == "todo_list":
        for x in (it.get("items") or []):
            if isinstance(x, dict): out(("[x] " if x.get("completed") else "[ ] ") + str(x.get("text") or ""))
    elif k in ("mcp_tool_call", "web_search"):
        out(C_DIM + "도구 " + str(it.get("tool") or it.get("query") or k) + C_OFF)
    elif k == "error":
        msg = str(it.get("message") or "")
        if msg.startswith("`--dangerously-bypass-hook-trust` is enabled"): return   # 우리가 얹은 훅 때문에 턴마다 나오는 안내 — 오류가 아니다(hook_args)
        if _LIMIT.search(msg): state(limit=msg[:300])
        out(C_RED + "오류 · " + msg[:400] + C_OFF)


_IMP_WAIT = 120                        # 대화 옮기기 전체 상한(초) — OpenAI 공식 플러그인과 같은 2분
_IMP_HELLO = 20                        # 그 안에서 연결 인사(initialize) 답을 기다리는 상한 — 답이 없는 codex 때문에 첫 턴이 2분 늦지 않게


def import_session(src):
    ""
    ch = os.environ.get("CODEX_HOME") or ""
    if not ch or not os.path.isdir(ch): return "", "codex 계정 폴더를 몰라요"
    h = os.path.join(D, "imp-home")
    t0 = time.time(); P = {"p": None}; tid, why = "", "옮기기 오류"
    try:
        tid, why = _import_run(src, ch, h, t0, P)
    finally:
        p = P["p"]
        if p is not None:
            # ★거두기(wait · poll) 전에 묶음째 끈다 — 거두고 나면 그 번호가 다른 프로세스 묶음에 다시 쓰일 수 있다(남의 것을 끄게 된다)
            try: p.stdin.close()
            except Exception: pass
            try: os.killpg(p.pid, signal.SIGTERM)
            except Exception: pass                       # ESRCH · EPERM(좀비만 남은 묶음) = 이미 끝남
            dl = time.time() + 3
            while time.time() < dl and _grp_live(p.pid): time.sleep(0.1)
            try: os.killpg(p.pid, signal.SIGKILL)        # 아직 남은 것(codex 가 띄운 자식 포함)
            except Exception: pass
            try: p.wait(5)
            except Exception: pass
        shutil.rmtree(h, ignore_errors=True)
    log_event({"type": "relay.import", "t": time.time(), "ok": 1 if tid else 0, "thread": tid, "why": why, "ms": int((time.time() - t0) * 1000)})
    return tid, why


def _grp_live(pg):
    """그 프로세스 묶음에 좀비 말고 살아 있는 것이 있나(import_session 이 끌 때 · 묶음 우두머리를 거두기 전에만 부른다)."""
    try:
        r = subprocess.run(["ps", "-axo", "pgid=,stat="], capture_output=True, text=True, timeout=5)
        return any(len(x.split()) >= 2 and x.split()[0] == str(pg) and not x.split()[1].startswith("Z") for x in r.stdout.splitlines())
    except Exception:
        return False


def _import_run(src, ch, h, t0, P):
    """import_session 의 본문 → (세션 id, 까닭). 띄운 app-server 는 P["p"] 에 — 끄기 · 임시 홈 지우기는 부른 쪽 finally 가."""
    shutil.rmtree(h, ignore_errors=True)
    pd = os.path.join(h, ".claude", "projects", "-kkc-relay")
    tid = ""; why = ""
    try:
        os.makedirs(pd, mode=0o700)
        dst = os.path.join(pd, "relay-%d.jsonl" % time.time_ns())
        shutil.copyfile(src, dst)
        env = dict(os.environ); env.pop("CLAUDE_CONFIG_DIR", None); env["HOME"] = h; env["CODEX_HOME"] = ch
        with open(os.path.join(D, "import.log"), "ab") as ef:
            p = P["p"] = subprocess.Popen([codex_bin(), "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=ef, env=env,
                                          cwd=CFG["folder"], start_new_session=True)
        buf = [b""]

        def send(o):
            p.stdin.write((json.dumps(o) + "\n").encode("utf-8")); p.stdin.flush()

        def recv(until=None):
            while True:
                if b"\n" in buf[0]:
                    ln, buf[0] = buf[0].split(b"\n", 1)
                    if not ln.strip(): continue
                    try: o = json.loads(ln)
                    except Exception: continue
                    if isinstance(o, dict): return o
                    continue
                left = (until or (t0 + _IMP_WAIT)) - time.time()
                if left <= 0: raise TimeoutError()
                r, _, _ = select.select([p.stdout], [], [], min(left, 1.0))
                if r:
                    ch_ = os.read(p.stdout.fileno(), 65536)
                    if not ch_: raise EOFError()
                    buf[0] += ch_
        send({"method": "initialize", "id": 1, "params": {"clientInfo": {"name": "kkc_relay", "title": "KKC CODE relay", "version": "1"}}})
        while True:
            try: o = recv(t0 + min(_IMP_HELLO, _IMP_WAIT))
            except TimeoutError: return "", "codex 가 연결에 답하지 않음"
            if o.get("id") == 1 and "method" not in o:
                if o.get("error"): return "", "codex 연결 실패"
                break
        send({"method": "initialized"})
        send({"method": "externalAgentConfig/import", "id": 2, "params": {"migrationItems": [{"itemType": "SESSIONS", "description": "KKC CODE relay", "cwd": None,
              "details": {"plugins": [], "sessions": [{"path": dst, "cwd": CFG["folder"], "title": None}], "mcpServers": [], "hooks": [], "subagents": [], "commands": []}}]}})
        while True:
            o = recv()
            if o.get("id") == 2 and "method" not in o and o.get("error"):
                e = o["error"] if isinstance(o["error"], dict) else {}
                return "", ("이 codex 판은 대화 옮기기를 몰라요" if e.get("code") == -32601 or "unknown" in str(e.get("message") or "").lower() else "codex 가 거절(%s)" % str(e.get("message") or "")[:80])
            if o.get("method") != "externalAgentConfig/import/completed": continue
            res = ((o.get("params") or {}).get("itemTypeResults") or [])
            for x in res:
                for s in ((x or {}).get("successes") or []):
                    t = str((s or {}).get("target") or "")
                    if re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_-]{7,79}", t): tid = t
                for f in ((x or {}).get("failures") or []):
                    why = why or str((f or {}).get("subErrorType") or (f or {}).get("message") or "")[:80]
            return (tid, "") if tid else ("", why or "옮긴 세션이 없어요")
    except TimeoutError:
        return "", "2분 안에 안 끝남"
    except EOFError:
        return "", "codex 가 도중에 끝남(판이 낡았을 수 있어요)"
    except FileNotFoundError:
        return "", "codex 를 찾지 못함"
    except Exception as e:
        return "", "오류 %s" % type(e).__name__


def run_turn(text, first=False):
    """한 턴 — 첫 턴은 새 세션, 그다음은 같은 세션 이어 묻기. Ctrl+C(on_int)·허브의 SIGINT 는 그 턴만 끊는다.
    first = 옮긴 대화에 붙이는 첫 턴(이미 세션이 있지만 지시서 턴이다) — 셀 브리핑 훅을 이어 묻기에도 걸고 요약에 「지시서(자동)」로 남긴다."""
    n = int(STATE.get("turn") or 0) + 1
    tid = STATE.get("thread") or ""
    if tid:
        cmd = [codex_bin(), "exec", "resume"] + base_args(first) + ["-c", 'sandbox_mode="workspace-write"', tid, "-"]
    else:
        cmd = [codex_bin(), "exec"] + base_args() + ["-s", "workspace-write", "-C", CFG["folder"], "-"]
    log_event({"type": "relay.turn", "n": n, "t": time.time(), "input": text[:20000], "resume": bool(tid), "auto": bool(first or not tid)})
    out(C_DIM + "── 턴 %d · %s ──" % (n, now_hm()) + C_OFF)
    CHILD["cut"] = False               # 지난 턴에 남은 표시를 지운다(아래 「띄우기 전에 들어온 Ctrl+C」)
    SHOWN["t"] = ""                    # 같은 답 두 번 거르기는 턴 안에서만(show)
    state(phase="run", turn=n, since=time.time(), err="", limit="")
    with IN["lock"]: IN["echo"] = False    # 일하는 동안 친 글은 화면에 안 보이고 쌓였다가 다음 말이 된다(/claude 는 바로)
    rc = None; fin = False
    try:
        with open(os.path.join(D, "stderr.log"), "ab") as ef:
            # ★새 세션 — 판을 다시 띄울 때 tmux 의 SIGHUP 을 이 실행기만 받게 한다(stop 이 codex 나무를 통째로 끈다). Ctrl+C 는 on_int 가 넘긴다.
            p = subprocess.Popen(cmd, cwd=CFG["folder"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=ef, start_new_session=True)
            CHILD["p"] = p; state(pid=p.pid)
            if CHILD.get("cut"):
                CHILD["cut"] = False
                try: p.send_signal(signal.SIGINT)
                except Exception: pass
            threading.Thread(target=watch, args=(p,), daemon=True).start()
            try:
                p.stdin.write(text.encode("utf-8")); p.stdin.close()
            except Exception:
                pass
            q = queue.Queue()
            def pump():
                try:
                    for ln in iter(p.stdout.readline, b""): q.put(ln)
                except Exception:
                    pass
                q.put(None)
            threading.Thread(target=pump, daemon=True).start()
            ended = 0.0
            while True:
                try:
                    ln = q.get(timeout=0.5)
                except queue.Empty:
                    if p.poll() is not None:
                        ended = ended or time.time()
                        if time.time() - ended > 1.5: break
                    continue
                if ln is None: break
                s = ln.decode("utf-8", "replace").strip()
                if not s: continue
                try: o = json.loads(s)
                except Exception:
                    log_event({"type": "relay.raw", "text": s[:2000]}); continue
                log_event(o)
                if o.get("type") in ("turn.completed", "turn.failed"): fin = True
                try: show(o)
                except Exception: pass
            rc = p.wait()
    except FileNotFoundError:
        out(C_RED + "codex 를 찾지 못했습니다(%s)" % codex_bin() + C_OFF); rc = 127
    except Exception as e:
        out(C_RED + "codex 실행 오류: %s" % e + C_OFF); rc = -1
    finally:
        CHILD["p"] = None
    left = kill_left()                     # 턴이 끝났는데 남은 codex 자손(뒤로 띄운 서버 등) — 다음 턴은 새 codex 라 이어 쓸 수 없다
    if left: out(C_YEL + "codex 가 남긴 프로세스 %d개를 껐습니다" % left + C_OFF)
    if rc not in (0, None):
        try:
            tail = open(os.path.join(D, "stderr.log"), "rb").read()[-1500:].decode("utf-8", "replace")
            tl = [l for l in tail.splitlines() if l.strip() and "Reading additional input" not in l][-4:]
            if tl: out(C_DIM + "\n".join(tl) + C_OFF)
            if _LIMIT.search(tail): state(limit=" ".join(tl)[:300])
        except Exception:
            pass
    if not fin: out(C_YEL + "이 턴은 끝나지 않고 멈췄습니다(끊김)" + C_OFF)
    log_event({"type": "relay.end", "n": n, "t": time.time(), "rc": rc, "cut": 0 if fin else 1})
    state(phase="idle", pid=0, since=time.time())


def idle_loop():
    while True:
        if STATE.get("limit"):
            out(C_YEL + "codex 한도가 풀리면 다시 보낼 수 있습니다 · Claude 로 돌아가려면 /claude" + C_OFF)
        out(C_DIM + "codex 에게 보낼 말을 치고 Enter · Claude 로 돌아가려면 /claude(그 셀 계정) · 다른 계정은 허브 ⇄ 시트에서" + C_OFF)
        prompt()
        msg = read_msg()
        if not msg: continue
        out(C_DIM + "보낸 말: " + msg.replace("\n", " ⏎ ")[:300] + C_OFF)
        run_turn(msg)


def on_int(sig, _f):
    """Ctrl+C — codex 가 일하는 중이면 그 턴만 끊는다(codex 는 새 세션이라 tty 의 Ctrl+C 를 못 받는다 — 넘긴다). 쉬는 중이면 치던 줄만 지운다.
    ★KeyboardInterrupt 를 쓰지 않는다 — 기다리는 곳(잠·입력)에서 튀어나와 실행기가 끝나고 창이 닫혔다."""
    p = CHILD.get("p")
    if p and p.poll() is None:
        try: p.send_signal(signal.SIGINT)
        except Exception: pass
        out(C_YEL + "이 턴을 끊는 중…" + C_OFF)
        return
    if p is None and STATE.get("phase") == "run":      # 턴은 시작됐는데 codex 가 아직 안 떴다 — 뜨자마자 끊게 적어 둔다(run_turn 이 넘긴다)
        CHILD["cut"] = True
        out(C_YEL + "이 턴을 끊는 중…" + C_OFF)
        return
    try:
        if IN["cur"]:
            IN["cur"] = ""; out_raw("^C\r\n› ")
    except Exception:
        pass


def stop(sig, _f):
    p = CHILD.get("p")
    try:
        if p and p.poll() is None:
            pids = tree(p.pid)
            for k, v in pids.items(): SEEN.setdefault(k, v)
        kill_left()
    except Exception:
        pass
    state(phase="ended", pid=0)
    tty_restore()
    os._exit(0)


def main():
    global CFG
    signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGHUP, stop); signal.signal(signal.SIGINT, on_int)
    for s_ in ("SIGQUIT", "SIGTSTP", "SIGTTIN", "SIGTTOU"):
        try: signal.signal(getattr(signal, s_), signal.SIG_IGN)
        except Exception: pass
    tty_setup()
    threading.Thread(target=reader, daemon=True).start()
    if not D or not os.path.isfile(os.path.join(D, "relay.json")):
        out("이어받기 폴더가 없습니다: %s" % D); return
    CFG = json.load(open(os.path.join(D, "relay.json"), encoding="utf-8"))
    if CFG.get("home") and os.path.isfile(os.path.join(CFG["home"], "auth.json")): os.environ["CODEX_HOME"] = CFG["home"]   # 🔑 맡길 때 고른 codex 계정 — 이어 묻기(resume)도 같은 폴더의 기록을 써야 한다
    if not os.path.isdir(CFG.get("folder") or ""):
        out("작업 폴더가 없습니다: %s" % CFG.get("folder")); return
    try:
        st = json.load(open(os.path.join(D, "state.json"), encoding="utf-8"))
        if isinstance(st, dict) and st.get("thread"): STATE.update(thread=st["thread"], turn=int(st.get("turn") or 0))
    except Exception:
        pass
    out("\x1b[1mcodex 가 이 셀을 이어받았습니다 — %s\x1b[0m" % CFG.get("name", ""))
    out("   작업 폴더  %s" % CFG["folder"])
    out("   모델       %s · %s" % (CFG.get("model") or "기본", CFG.get("effort") or "기본"))
    out("   막아 둔 것 이 폴더 밖 쓰기 · 커밋·푸시·인터넷")
    out("   Claude     %s돌아오기는 직접 · /claude 또는 허브 ⇄ 시트" % (("한도 풀림 예정 %s · " % CFG["back"]) if CFG.get("back") else ""))
    out("")
    if STATE.get("thread"):                # 판이 다시 떴다(허브 재시작 등) — 같은 세션을 이어 쓴다. 저절로 다시 시키지는 않는다
        out(C_DIM + "이전 codex 세션 %s 를 이어 씁니다" % STATE["thread"][:8] + C_OFF)
        state(phase="idle", pid=0, since=time.time())
    else:
        hf, fst = "handoff.md", False
        imp = os.path.basename(str(CFG.get("imp") or ""))
        if imp and os.path.isfile(os.path.join(D, imp)) and os.path.isfile(os.path.join(D, "handoff-imp.md")):
            out(C_DIM + "Claude 대화를 codex 로 옮기는 중…" + C_OFF)
            tid, why = import_session(os.path.join(D, imp))
            if tid:
                state(thread=tid, imported=tid, imp_err="")
                out(C_DIM + "Claude 대화를 옮겼습니다(codex 세션 %s) · 그 대화에 이어서 일합니다" % tid[:8] + C_OFF)
                hf, fst = "handoff-imp.md", True
            else:
                state(imp_err=why)
                out(C_YEL + "대화 옮기기 안 됨(%s) · 요약 지시서로 시작합니다" % why + C_OFF)
        try: first = open(os.path.join(D, hf), encoding="utf-8").read()
        except Exception: first = ""
        if first.strip(): run_turn(first, first=fst)
        else: out("지시서(%s)가 비었습니다" % hf); state(phase="idle", pid=0, since=time.time())
    idle_loop()


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:             # ⛔끝나지 않는다 — 어떤 예외든 아래 기다리는 줄로
        try: out("실행기 오류: %s" % e)
        except BaseException: pass
    state(phase="idle", pid=0)
    while True:                            # 사람이 /claude 를 칠 수 있게 입력은 계속 받는다(읽는 쓰레드가 /claude 를 처리한다)
        try:
            read_msg()
        except BaseException:
            try: time.sleep(5)
            except BaseException: pass
