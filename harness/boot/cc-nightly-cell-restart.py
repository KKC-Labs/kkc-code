#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc-nightly-cell-restart.py: 밤에 셀을 다시 띄워 새 Claude Code 판을 물리게 한다(밤 정리 작업이 부른다).
지키는 규칙:
  · 셀의 세션은 화면 내용으로 맞춘 것만 쓴다(프로세스 인자 · 저장된 배치는 시작 때 값이라 낡는다). 근거가 약하면 건너뛴다.
  · 다시 띄우기는 늘 resume-cell.sh 로 한다(계정 핀 · 훅 · 권한 모드를 그 스크립트가 맞춘다).
  · 입력창에 글이 있는 셀 · 살아 있는 워크플로가 있는 셀 · 다른 창이 쥔 세션 · 창이 바뀐 셀은 건너뛴다.
  · 같은 판으로 이미 다시 띄운 셀은 며칠 동안 다시 건드리지 않는다.
끄기: `touch ~/.kkc-code/cc-nightly-restart-off`
미리 보기: `python3 ~/.kkc-code/cc-nightly-cell-restart.py --dry`
"""
import json, os, re, subprocess, sys, time

HOME = os.path.expanduser("~")
TM   = "/opt/homebrew/bin/tmux"
CB   = os.path.join(HOME, ".local", "bin", "claude")
RESUME = HOME + "/.kkc-code/resume-cell.sh"
PLAN   = HOME + "/.kkc-code/restart-plan2.py"
OFF    = HOME + "/.kkc-code/cc-nightly-restart-off"
FIRE   = HOME + "/.kkc-code/nightly-fireplan.json"
MARKD  = HOME + "/.claude/work-status"
LOG    = "/tmp/kkc-code-nightly-restart.log"

DRY      = "--dry" in sys.argv
# --fire-win N: 그 창 하나만, 버전이 같아도 강제로 한 번 쏜다(경로 전체를 실제로 검증하는 용도).
FORCE    = ""
if "--fire-win" in sys.argv:
    _i = sys.argv.index("--fire-win")
    if _i + 1 < len(sys.argv):
        FORCE = sys.argv[_i + 1]
STAGGER  = 25       # 셀 사이 간격(초). 8셀이 합계 620MB를 동시에 읽으면 기계가 멎는다.
FRESH    = 20 * 60
REDO_DAY = 3        # 같은 버전으로 이미 재시작한 셀은 N일간 다시 안 건드린다.


def ts():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def log(msg):
    line = "[%s] [셀재시작] %s" % (ts(), msg)
    print(line)
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def sh(args, timeout=60):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception as e:
        log("명령 실패 %s: %s" % (args[:2], e))
        return ""


def installed_version():
    out = sh([CB, "--version"], timeout=30)
    m = re.search(r"(\d+\.\d+\.\d+)", out)
    return m.group(1) if m else ""


def pane_pids_id():
    ""
    out = {}
    for ln in sh([TM, "-L", "claude-web", "list-windows", "-t", "claude", "-F", "#{window_id}\t#{pane_pid}"], timeout=20).splitlines():
        f = ln.split("\t")
        if len(f) == 2: out[f[0]] = f[1]
    return out


def pane_pids():
    """창번호 → pane_pid."""
    out = {}
    for ln in sh([TM, "-L", "claude-web", "list-windows", "-t", "claude",
                  "-F", "#{window_index}\t#{pane_pid}"], timeout=20).splitlines():
        f = ln.split("\t")
        if len(f) == 2:
            out[f[0]] = f[1]
    return out


def child_map():
    ""
    m = {}
    for ln in sh(["ps", "-axo", "pid=,ppid="], timeout=30).splitlines():
        f = ln.split()
        if len(f) == 2:
            m.setdefault(f[1], []).append(f[0])
    return m


CHILDREN = {}


def sids_in_use(exclude_win=""):
    ""
    busy = {}
    kids, args = {}, {}
    for ln in sh(["ps", "-axo", "pid=,ppid=,args="], timeout=20).splitlines():
        f = ln.split(None, 2)
        if len(f) < 2:
            continue
        kids.setdefault(f[1], []).append(f[0])
        args[f[0]] = f[2] if len(f) > 2 else ""
    for win, pp in pane_pids().items():
        if exclude_win and str(win) == str(exclude_win):
            continue
        for pid in [pp] + kids.get(pp, []):
            m = re.search(r"(?:--resume|resume-cell\.sh)\s+([0-9a-f-]{36})", args.get(pid, ""))
            if m:
                busy[m.group(1)] = win
                break
    try:
        _asf = [p for p in (HOME + "/Library/Application Support/kkc-code/webterm-agent-state.json", HOME + "/Library/Application Support/webterm/webterm-agent-state.json") if os.path.exists(p)]
        st = json.load(open(_asf[0]))
        names = dict(l.split("\t", 1) for l in sh([TM, "-L", "claude-web", "list-windows", "-t", "claude", "-F", "#{window_index}\t#{window_name}"], timeout=20).splitlines() if "\t" in l)
        for win, w in (st.get("win") or {}).items():
            nm = str((w or {}).get("name") or "")[:40]
            if names and nm and names.get(str(win), "")[:40] != nm:
                own = [i for i, n in names.items() if n[:40] == nm]
                if not own:
                    continue
                if len(own) == 1:
                    win = own[0]
            if exclude_win and str(win) == str(exclude_win):
                continue
            sd = (w or {}).get("sid")
            if sd:
                busy.setdefault(sd, str(win))
    except Exception:
        pass
    return busy


def wt_pane():
    """옆의 cell-heal.py 로 찾은 wt_pane 모듈(허브 서버 옆) · 없으면 None."""
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("cell_heal", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cell-heal.py"))
        m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m.load()
    except Exception:
        return None


def same_cell(win, name, wid=""):
    ""
    out = sh([TM, "-L", "claude-web", "display", "-t", wid or ("claude:" + str(win)), "-p",
              "#{window_id}\t#{window_index}\t#{window_name}"], timeout=10).rstrip("\n").split("\t")
    if len(out) != 3 or not out[0].startswith("@"):
        return None
    gid, gidx, gname = out
    if gname != name or (wid and gid != wid) or (not wid and gidx != str(win)):
        return None
    return gid, gidx


_LIMIT_FOOT = ("Continuing automatically", "continuing automatically", "Usage limit reached", "usage limit reached")
_LIMIT_PICK = ("Wait here, then continue automatically", "Stop and wait for limit to reset")


def limit_wait_reason(screen):
    """화면(capture-pane)으로 그 셀이 한도에 걸려 기다리는 중인가 → 이유 글(아니면 "").
    ①한도 선택창은 입력창을 덮고 선택지 앞에도 「❯」가 붙으므로 **선택지 글**을 맨 아래 14줄에서 먼저 본다.
    ②그 밖에는 **입력창(마지막 「❯」 줄) 아래 푸터**만 본다 — 한도 얘기를 하는 대화 본문에는 걸리지 않게.
    화면을 못 읽으면(빈 글) "" — 예전처럼 다른 규칙으로 판정한다."""
    lines = [l for l in (screen or "").split("\n") if l.strip()]
    tail = "\n".join(lines[-14:])
    for k in _LIMIT_PICK:
        if k in tail: return "한도 선택창(%s)" % k
    idx = max((i for i, l in enumerate(lines) if l.lstrip().startswith("❯")), default=-1)
    foot = "\n".join(lines[idx + 1:]) if idx >= 0 else ""
    for k in _LIMIT_FOOT:
        if k in foot: return "한도 대기 중(%s)" % k
    return ""


WFP = os.environ.get("WF_PENDING") or os.path.join(os.path.expanduser("~"), ".kkc-code", "wf-pending.py")
def wf_alive(sid, pane_pid):
    """그 셀에 **살아 있는** 워크플로가 있으면 한 줄 요약, 없으면 "" (hooks/wf-pending.py — 허브 서버 _wf_running 과 같은 규칙).
    도구가 없거나 판정을 못 하면(rc 2) "" — 재시작을 막지 않는다(예전 그대로 · 못 재는 것을 「있다」로 치면 밤마다 건너뛴다)."""
    if not (sid and pane_pid and os.path.exists(WFP)):
        return ""
    try:
        r = subprocess.run(["/usr/bin/python3", WFP, "--session", sid, "--pane-pid", str(pane_pid), "--alive"],
                           capture_output=True, text=True, timeout=30)
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    return ((r.stdout or "").strip().splitlines() or ["있음"])[0][:90]


def ver_ge(a, b):
    ""
    try:
        return tuple(int(x) for x in str(a).split(".")) >= tuple(int(x) for x in str(b).split("."))
    except Exception:
        return False


def running_version(pane_pid):
    ""
    # ★pane_pid 자신부터 본다 — 셀에 따라 claude가 zsh 래퍼의 자식이 아니라 **팬 프로세스 그 자체**다
    #   (창1 실측: pane_pid 27172가 곧 claude였다. 자식만 뒤지면 '버전 불명'으로 영구 제외된다).
    kids = [str(pane_pid)] + list(CHILDREN.get(str(pane_pid), []))
    # 손자까지 본다 — 셀이 도구를 돌리는 중이면 claude가 한 단 아래로 내려가 있다.
    for k in list(kids):
        kids += CHILDREN.get(k, [])
    for p in kids:
        out = sh(["lsof", "-p", p, "-a", "-d", "txt"], timeout=20)
        m = re.search(r"/versions/(\d+\.\d+\.\d+)", out)
        if m:
            return m.group(1)
    return ""


def last_talk(sid):
    ""
    path = os.path.join(HOME, ".claude", "projects")
    for root, _dn, fn in os.walk(path):
        if sid + ".jsonl" in fn:
            t = os.path.getmtime(os.path.join(root, sid + ".jsonl"))
            try:
                import glob as _g
                for f in _g.glob(os.path.join(root, sid, "subagents", "*.jsonl")):
                    t = max(t, os.path.getmtime(f))
            except Exception:
                pass
            return t
    return 0


def bg_shells(pane_pid):
    ""
    try:
        par, args = {}, {}
        for ln in sh(["ps", "-axo", "pid=,ppid=,args="], timeout=20).splitlines():
            f = ln.split(None, 2)
            if len(f) < 2:
                continue
            par.setdefault(f[1], []).append(f[0]); args[f[0]] = f[2] if len(f) > 2 else ""
        n, todo, seen = 0, [str(pane_pid)], set()
        while todo:
            p = todo.pop()
            if p in seen:
                continue
            seen.add(p)
            for c in par.get(p, []):
                if re.match(r"^/bin/(zsh|bash) -c ", args.get(c, "")):          # 팬 자신(zsh -l resume-cell.sh · zsh -lc …)은 안 센다 — 뿌리는 세지 않고 「-c 」 꼴만
                    n += 1
                todo.append(c)
        return n
    except Exception:
        return 0


def marker(win):
    safe = re.sub(r"[^0-9A-Za-z._-]", "-", win)
    return os.path.join(MARKD, ".nightly-restarted-" + safe)


def main():
    if os.path.exists(OFF):
        log("킬스위치(cc-nightly-restart-off) 있음 — 아무것도 안 함")
        return 0

    inst = installed_version()
    if not inst:
        log("설치 버전을 못 읽음 — 중단(추측으로 재시작하지 않는다)")
        return 1

    env = dict(os.environ, FIRE_OUT=FIRE, SELF_WIN="-1", ME_SID="")
    try:
        try: os.unlink(FIRE)          # 지난 계획을 이번 계획으로 읽지 않게(계획 도구가 실패하면 파일이 없어 여기서 멈춘다)
        except FileNotFoundError: pass
        _pr = subprocess.run([sys.executable, PLAN], env=env, capture_output=True,
                             text=True, timeout=600)
        if _pr.returncode != 0: raise RuntimeError("계획 도구 rc %d" % _pr.returncode)
        rows = json.load(open(FIRE, encoding="utf-8"))
    except Exception as e:
        log("계획 수립 실패 — 중단: %s" % e)
        return 1

    now = time.time()
    global CHILDREN
    CHILDREN = child_map()
    pids = pane_pids()
    busy_all = sids_in_use()          # sid → 그 sid 를 쥔 창번호
    fired, skipped = [], []
    FIRED_ID = {}                     # 발사한 셀 → 그 창 ID(바꿔 끼웠으면 새 ID)

    for win, name, status, data in rows:
        if FORCE and win != FORCE:
            continue
        if not data:
            skipped.append("%s(%s) %s" % (win, name, status))
            continue
        if "내용매칭" not in status:
            skipped.append("%s(%s) sid근거약함:%s" % (win, name, status))
            continue
        sid, cwd, inbox = data[0], data[1], (data[2] or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", str(sid or "")):   # 명령 줄에 들어가는 값 — 세션 번호 꼴이 아니면 쏘지 않는다
            skipped.append("%s(%s) sid 꼴이 아님" % (win, name))
            continue
        wid = data[3] if len(data) > 3 else ""
        if inbox:
            skipped.append("%s(%s) 입력창에 글 있음" % (win, name))
            continue
        # ★계획 때의 그 창인지부터 본다 — 아니면 아래 검사(버전 · 쥔 sid · 화면)가 전부 **옆 셀**을 재게 된다.
        cell = same_cell(win, name, wid)
        if not cell:
            skipped.append("%s(%s) 창이 바뀜(닫힘·이름 변경·번호 밀림) — 발사 보류" % (win, name))
            continue
        if cell[1] != str(win):                          # 번호가 당겨졌다 — 번호로 뜬 스냅샷은 이 창 것이 아니다
            win = cell[1]; pids = pane_pids(); busy_all = sids_in_use()

        holder = busy_all.get(sid)
        if holder and str(holder) != str(win):
            skipped.append("%s(%s) 🔴sid가 창%s 것 — 발사 보류" % (win, name, holder))
            continue
        ver = running_version(pids.get(win, "0"))
        mtime = last_talk(sid)
        if not ver:
            skipped.append("%s(%s) 실행버전 불명" % (win, name))
            continue
        if ver_ge(ver, inst) and not FORCE:
            skipped.append("%s(%s) 이미 %s" % (win, name, ver))
            continue
        if now - mtime < FRESH:
            skipped.append("%s(%s) 방금까지 대화중(하위 에이전트 기록 포함)" % (win, name))
            continue
        _bg = bg_shells(pids.get(win, "0"))
        if _bg:
            skipped.append("%s(%s) 뒤에서 도는 셸 %d개 — 끄면 그 작업이 주인을 잃는다 · 다음 밤에" % (win, name, _bg))
            continue
        _lw = limit_wait_reason(sh([TM, "-L", "claude-web", "capture-pane", "-p", "-t", cell[0]], timeout=10))
        if _lw:
            skipped.append("%s(%s) %s — 다시 띄우면 자동 재개 대기와 effort 를 잃는다 · 다음 밤에" % (win, name, _lw))
            continue
        _wf = wf_alive(sid, pids.get(win, ""))
        if _wf:
            skipped.append("%s(%s) 워크플로가 살아 있다(%s) — 다시 띄우면 멈춘다 · 다음 밤에" % (win, name, _wf))
            continue

        mk = marker(name)
        if os.path.exists(mk) and not FORCE:
            try:
                prev = open(mk).read().strip().split()
                if len(prev) >= 2 and prev[0] == inst and now - float(prev[1]) < REDO_DAY * 86400:
                    skipped.append("%s(%s) %s로 이미 재시작함" % (win, name, inst))
                    continue
            except Exception:
                pass

        cmd = "/bin/zsh -l %s %s" % (RESUME, sid)
        if DRY:
            log("DRY 발사대상 창%s %s  %s→%s  sid=%s" % (win, name, ver, inst, sid[:8]))
            fired.append("%s(%s)" % (win, name))
            continue

        # ★창 번호가 아니라 **계획 때의 window_id** 로 겨냥한다 — renumber-windows on 이라 창이 하나
        #   닫히면 뒤 번호가 통째로 당겨져 엉뚱한 셀을 쏜다. 쏘기 직전에 그 창인지 한 번 더 본다.
        cell = same_cell(win, name, wid or cell[0])
        if not cell:
            skipped.append("%s(%s) 창이 바뀜 — 발사 보류" % (win, name))
            continue
        tgt = cell[0]
        wp = wt_pane()
        if not wp:
            skipped.append("%s(%s) wt_pane.py 없음 — 다시 띄우지 않음" % (win, name))
            continue
        _ok, _nid, _why = wp.respawn(TM, "claude-web", tgt, cwd, cmd, timeout=30)
        if not _ok:   # ★결과를 본다 — 안 보면 실패해도 '발사'로 기록된다
            skipped.append("%s(%s) respawn 실패:%s" % (win, name, _why[:60]))
            continue
        try:
            with open(mk, "w") as f:
                f.write("%s %d\n" % (inst, int(now)))
        except Exception:
            pass
        log("발사 창%s %s  %s→%s  sid=%s" % (win, name, ver, inst, sid[:8]))
        fired.append("%s(%s)" % (win, name)); FIRED_ID["%s(%s)" % (win, name)] = _nid or tgt
        time.sleep(STAGGER)

    dead = []
    if fired and not DRY:
        time.sleep(45)
        CHILDREN.clear(); CHILDREN.update(child_map())      # 재시작으로 pid가 전부 바뀌었다
        pids2 = pane_pids_id()
        for item in fired:
            w = FIRED_ID.get(item, "")
            v = running_version(pids2.get(w, "0"))
            if not ver_ge(v, inst):
                # 아직 부팅 중일 수 있다 — 한 번 더 여유를 준다(대용량 트랜스크립트는 로드가 길다)
                time.sleep(20)
                CHILDREN.clear(); CHILDREN.update(child_map())
                pids2 = pane_pids_id()
                v = running_version(pids2.get(w, "0"))
            if not ver_ge(v, inst):
                dead.append("%s[실행=%s]" % (item, v or "불명"))

    # ★낡았는데 자동으로는 못 쏘는 셀(sid불명·근거약함·작업중)은 그냥 두면 **영원히 썩는다.**
    #   버전당 한 번만 알린다(매일 같은 소리를 하면 아무도 안 읽는다).
    stuck = []
    for win, name, status, data in rows:
        if data and "내용매칭" in status and not (data[2] or "").strip():
            continue
        v = running_version(pids.get(win, "0"))
        if v and not ver_ge(v, inst):
            stuck.append("%s(%s) %s" % (win, name, v))
    nag = os.path.join(MARKD, ".nightly-stuck-" + inst)
    if stuck and not DRY and not os.path.exists(nag):
        try:
            open(nag, "w").write(ts() + "\n" + "\n".join(stuck) + "\n")
        except Exception:
            pass
    elif stuck and os.path.exists(nag):
        stuck = []      # 이 버전은 이미 알렸다

    log("결과 — 발사 %d개 %s / 건너뜀 %d개" % (len(fired), ",".join(fired) or "-", len(skipped)))
    for s in skipped:
        log("  건너뜀: " + s)
    if dead:
        log("⚠️ 발사 후 UI 확인 실패: %s" % ",".join(dead))

    if stuck:
        log("손으로 봐야 함(자동 발사 불가·낡음): %s" % ", ".join(stuck))

    if not DRY and (fired or dead or stuck):
        summary = "🔄 셀 야간 재시작(%s): %d개 재시작 — %s" % (inst, len(fired), ", ".join(fired) or "없음")
        if dead:
            summary += "\n⚠️ 확인 실패: %s (허브에서 눈으로 볼 것)" % ", ".join(dead)
        if stuck:
            summary += "\n🔧 자동으로 못 쏘는 낡은 셀: %s — 손으로 재시작 필요" % ", ".join(stuck)
        print("TG:" + summary.replace("\n", "\\n"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
