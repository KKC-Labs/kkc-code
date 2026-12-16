#!/usr/bin/env python3
""
import fcntl, json, os, re, shlex, subprocess, sys, time

_F = "#{window_id}\t#{window_index}\t#{pane_pid}\t#{window_active}\t#{session_name}\t#{window_panes}\t#{window_name}"     # 이름은 맨 뒤(탭이 섞여도)
LOGIN_WIN = "🔑login"      # 계정 추가 창 — 셀이 아니다(되살리지 않는다 · 재부팅 복원 · 저장에서도 뺀다)
LOCKF = os.environ.get("WT_PANE_LOCK") or os.path.join(os.path.expanduser("~"), ".kkc-code", ".wt-pane.lock")


def _run(tmux, sock, a, timeout, run=None):
    try: return (run or subprocess.run)([tmux, "-L", sock] + list(a), capture_output=True, text=True, timeout=timeout)
    except Exception as ex: return subprocess.CompletedProcess(a, 124, "", type(ex).__name__)


def _row(line):
    f = line.rstrip("\n").split("\t", 6)
    if len(f) < 7 or not f[0].startswith("@"): return None
    pid = int(f[2]) if re.fullmatch(r"-?\d+", f[2]) else None             # 못 읽으면 None(「빈 창」으로 치지 않는다)
    return {"id": f[0], "i": f[1], "pid": pid, "active": f[3] == "1", "sess": f[4], "panes": int(f[5]) if f[5].isdigit() else 0, "name": f[6]}


def empty(w):
    ""
    return bool(w) and w.get("pid") is not None and w["pid"] <= 0


def look(tmux, sock, target, timeout=4, run=None):
    """→ {"id","i","pid","active","sess","panes","name"} 또는 None."""
    r = _run(tmux, sock, ["display", "-p", "-t", target, _F], timeout, run)
    return _row(r.stdout or "") if r.returncode == 0 else None


def rows(tmux, sock, sess, timeout=4, run=None):
    """그 세션의 창 전부(look 과 같은 꼴) · 못 읽으면 None."""
    r = _run(tmux, sock, ["list-windows", "-t", sess, "-F", _F], timeout, run)
    return [x for x in map(_row, (r.stdout or "").splitlines()) if x] if r.returncode == 0 else None


class _Lock:
    def __init__(self, secs): self.secs, self.f = secs, None
    def __enter__(self):
        try:
            os.makedirs(os.path.dirname(LOCKF), exist_ok=True)
            self.f = open(LOCKF, "a+"); end = time.time() + self.secs
            while True:
                try: fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB); return True
                except OSError:
                    if time.time() > end: self.f.close(); self.f = None; return False
                    time.sleep(0.1)
        except OSError: self.f = None; return False
    def __exit__(self, *a):
        if self.f: self.f.close()


def _same(target, w):
    """겨냥한 것과 돌려받은 창이 같은가 — tmux 는 없는 대상에 「지금 창」을 준다(2)."""
    t = str(target)
    if t.startswith("@"): return w["id"] == t
    m = re.fullmatch(r"(.+):(\d+)", t)
    return bool(m) and w["sess"] == m.group(1) and w["i"] == m.group(2)


def respawn(tmux, sock, target, cwd, cmd, tries=3, timeout=8, run=None, expect_empty=False, name=None):
    """창을 cmd 로 다시 띄운다 → (됐나, 창 ID, 글). 빈 창이었거나 띄우다 비면 새 창으로 바꿔 끼운다(창 ID 가 달라진다 — 돌려준 것을 쓸 것).
    expect_empty = 빈 창일 때만(되살리기) — 그사이 살아났으면 손대지 않는다 · name = 그 이름의 창일 때만.
    run = 부른 모듈의 subprocess.run(시험이 그 모듈의 subprocess 를 대역으로 바꾸면 여기도 그 대역을 쓴다)."""
    with _Lock(timeout + 10) as got:
        if not got: return False, "", "다른 곳이 창을 다시 띄우는 중(자물쇠)"
        return _respawn(tmux, sock, target, cwd, cmd, tries, timeout, run, expect_empty, name)


def _respawn(tmux, sock, target, cwd, cmd, tries, timeout, run, expect_empty, name):
    w = look(tmux, sock, target, run=run)
    if not w or not _same(target, w): return False, "", "창 없음"
    if name is not None and w["name"] != name: return False, "", "다른 셀이에요(%s)" % w["name"]
    if w["pid"] is None: return False, w["id"], "창 상태를 못 읽음"
    if w["panes"] > 1: return False, w["id"], "판이 여럿인 창은 다시 띄우지 않아요"          # 창째 바꿔 끼우면 옆 판까지 닫힌다
    if expect_empty and not empty(w): return False, w["id"], "이미 살아 있음"
    c = ["-c", cwd.replace("#", "##")] if cwd else []; err = ""
    if not empty(w):
        r = _run(tmux, sock, ["respawn-pane", "-k", "-t", w["id"]] + c + [cmd], timeout, run); err = (r.stderr or "").strip()[:160]
        n = look(tmux, sock, w["id"], run=run)
        if n and n["id"] != w["id"]: n = None
        if n and n["pid"] is not None and n["pid"] > 0 and (r.returncode == 0 or n["pid"] != w["pid"]): return True, w["id"], ""   # 대답만 늦고 새로 떴으면 성공
        if n and n["pid"] is not None and n["pid"] > 0: return False, w["id"], err or "rc=%d" % r.returncode        # 안 바뀐 채 살아 있다 — 부른 쪽이 정한다
        if not n: return False, "", err or "창이 사라짐"
        w = n
    for k in range(tries):                                                                # 빈 창 — 여기서 respawn-pane 을 하면 서버가 죽는다
        n = look(tmux, sock, w["id"], run=run)
        if not n or n["id"] != w["id"]: return False, "", "창이 사라짐"                      # 그사이 다른 쪽이 바꿔 끼웠다
        before = rows(tmux, sock, w["sess"], run=run)
        r = _run(tmux, sock, ["new-window", "-d", "-a", "-t", w["id"], "-n", w["name"], "-P", "-F", "#{window_id}\t#{pane_pid}"] + c + [cmd], timeout, run)
        f = (r.stdout or "").strip().split("\t"); nid = f[0] if r.returncode == 0 and len(f) == 2 and f[1].isdigit() and int(f[1]) > 0 else ""
        if not nid and before is not None:                                                # 대답만 늦고 만들어졌으면 그 창을 쓴다(또 만들면 한 대화를 두 창이 문다)
            after = rows(tmux, sock, w["sess"], run=run) or []
            new = [x for x in after if x["id"] not in {y["id"] for y in before} and x["name"] == w["name"] and x["pid"] and x["pid"] > 0]
            if len(new) == 1: nid = new[0]["id"]
        if nid:
            if w["active"]: _run(tmux, sock, ["select-window", "-t", nid], 4, run)
            kr = _run(tmux, sock, ["kill-window", "-t", w["id"]], 4, run)
            gone = kr.returncode == 0 or look(tmux, sock, w["id"], run=run) is None
            return True, nid, "빈 창을 새 창으로 바꿈" + (" · 빈 창을 못 닫음" if not gone else "") + (" · " + err if err else "")
        err = (r.stderr or "").strip()[:160] or err; time.sleep(0.4 * (k + 1))
    return False, w["id"], err or "새 창도 못 띄움"


def cell_cmd(home, name, sid):
    """그 셀을 되살리는 명령 — 부팅 복원(webterm-restore.py)과 같은 규칙: 등록된 다른 명령(cell-commands.map) → resume-cell.sh <sid|none> · 도구가 없으면 ""."""
    try:
        with open(os.path.join(home, ".kkc-code", "cell-commands.map"), encoding="utf-8") as f:
            for l in f:
                if l.startswith("#") or "\t" not in l: continue
                n, c = l.rstrip("\n").split("\t", 1)
                if n.strip() == name and c.strip(): return "/bin/zsh -lc %s" % shlex.quote(c.strip() + "; exec /bin/zsh -l")
    except Exception: pass
    rc = os.path.join(home, ".kkc-code", "resume-cell.sh")
    if not os.path.exists(rc): return ""
    sid = str(sid or "")
    return "/bin/zsh -l %s %s" % (shlex.quote(rc), shlex.quote(sid if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", sid) else "none"))


def saved(layout, name, i=""):
    """저장된 셀 구성(layout → 없으면 직전본 .prev)에서 그 이름의 줄. 같은 이름이 둘이면 번호까지 같은 것만 · 없으면 None."""
    for p in (layout, layout + ".prev"):
        try:
            with open(p, encoding="utf-8") as f: L = json.load(f)
        except Exception: continue
        m = [x for x in (L if isinstance(L, list) else []) if isinstance(x, dict) and str(x.get("n") or "") == name]
        if len(m) > 1: m = [x for x in m if str(x.get("i")) == str(i)]
        if len(m) == 1: return m[0]
    return None


def sid_busy(sid):
    """그 대화를 지금 어느 프로세스가 열고 있나(한 대화를 두 창이 물면 안 된다). 못 재면 True — 모르면 건드리지 않는다."""
    try: r = subprocess.run(["/bin/ps", "-axo", "command="], capture_output=True, text=True, timeout=8)
    except Exception: return True
    if r.returncode != 0: return True
    pat = re.compile(r"(?:--resume|--session-id|resume-cell\.sh'?)[ =]+'?" + re.escape(sid))      # 기록 파일을 읽는 다른 명령(tail · grep)은 세지 않는다
    return any(pat.search(l) for l in r.stdout.splitlines())


def heal(tmux, sock, sess, layout, home, only=None, used=None):
    """빈 창을 원래 대화로 되살린다 → [(이름, 됐나, 창 ID, 글)]. only = 그 창 ID 들만 · used = 다른 창이 쥔 sid 들(서버가 아는 것)."""
    W = rows(tmux, sock, sess) or []; out = []
    for w in W:
        if not empty(w) or w["name"] == LOGIN_WIN or (only is not None and w["id"] not in only): continue
        if any(x["name"] == w["name"] and x["pid"] and x["pid"] > 0 for x in W):          # 누가 이미 같은 이름으로 새로 열었다 — 빈 껍데기만 닫는다(속에 프로세스가 없어 잃는 것이 없다)
            with _Lock(10) as got:
                n = look(tmux, sock, w["id"]) if got else None
                k = _run(tmux, sock, ["kill-window", "-t", w["id"]], 4) if n and n["id"] == w["id"] and empty(n) else None
            out.append((w["name"], bool(k and k.returncode == 0), "", "같은 이름의 산 셀이 있어 빈 창만 닫음")); continue
        e = saved(layout, w["name"], w["i"])
        if not e: out.append((w["name"], False, w["id"], "저장된 셀 구성에 없는 창")); continue
        sid = str(e.get("sid") or "")
        if sid and (sid in (used or ()) or sid_busy(sid)): out.append((w["name"], False, w["id"], "그 대화를 다른 창이 쓰는 중")); continue
        cmd = cell_cmd(home, w["name"], sid)
        if not cmd: out.append((w["name"], False, w["id"], "resume-cell.sh 없음")); continue
        cwd = str(e.get("cwd") or ""); ok, wid, why = respawn(tmux, sock, w["id"], cwd if os.path.isdir(cwd) else home, cmd, expect_empty=True, name=w["name"])
        out.append((w["name"], ok, wid, why or "되살림"))
    return out


def main(a):
    home = os.path.expanduser("~"); tmux = os.environ.get("WT_TMUX") or "/opt/homebrew/bin/tmux"; sock = os.environ.get("WT_SOCK") or "claude-web"; sess = os.environ.get("WT_SESSION") or "claude"
    layout = os.environ.get("WT_LAYOUT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "webterm-layout.json")      # 셀 구성은 서버 옆에 저장된다
    if a[:1] == ["respawn"] and len(a) == 4:                                              # 셸 스크립트용: respawn <창 ID> <폴더> <명령>
        ok, wid, why = respawn(tmux, sock, a[1], a[2], a[3]); print("%s %s" % (wid, why)); return 0 if ok else 1
    if a and a != ["heal"]: print("쓰는 법: (없음) 보기 · heal 되살리기 · respawn <창 ID> <폴더> <명령>"); return 2
    W = rows(tmux, sock, sess)
    if W is None: print("판정 불가 — tmux 셀 목록을 못 읽음(-L %s)" % sock); return 2
    E = [w for w in W if empty(w)]
    print("창 %d개 · 빈 창 %d개%s" % (len(W), len(E), (": " + " · ".join(w["name"] for w in E)) if E else ""))
    if not a or not E: return 1 if E else 0
    bad = 0
    for n, ok, wid, why in heal(tmux, sock, sess, layout, home): print("  %s %s: %s" % ("되살림" if ok else "⚠️ 못 되살림", n, why)); bad += 0 if ok else 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
