#!/usr/bin/env python3
import glob, json, os, re, subprocess, threading, time
from wt_base import HOME, JOBS, SESS, SOCK, TMUX
from wt_sid import _best_win_sid, _sids_in_use
from wt_record import _newest_in_dir
from wt_tmux import _snap_get

_PROF_DIR = os.path.join(HOME, ".kkc-code", "cc-profiles")   # 계정별 CLAUDE_CONFIG_DIR 프로필(계정별 키체인 격리). env토큰 방식 폐기.
def _map_pins():
    """셀 이름 → 고정 계정(cc-cell-profiles.map 의 주석 아닌 줄). 못 읽으면 빈 dict."""
    out = {}
    try:
        for l in open(os.path.join(_PROF_DIR, "cc-cell-profiles.map"), encoding="utf-8"):
            if l.lstrip().startswith("#") or "\t" not in l: continue
            pp = l.rstrip("\n").split("\t")
            if pp[0].strip() and len(pp) >= 2 and pp[1].strip(): out[pp[0].strip()] = pp[1].strip()
    except Exception: pass
    return out
def _cells_wf(cells):
    ""
    out = []
    for x in cells:
        try:
            r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", x["wid"], "-p", "#{window_index}\t#{window_name}\t#{pane_pid}\t#{pane_current_path}"], capture_output=True, text=True, timeout=4)
            idx, name, ppid, cwd = (r.stdout.rstrip("\n").split("\t") + ["", "", "", ""])[:4]
            _w = _wf_running(_cell_sid(idx, name, ppid, cwd), _cell_claude_start(ppid)) if (r.returncode == 0 and name == x["name"]) else None
            if _w and not (_w.get("stalled") and _w.get("limit")): out.append(name)
        except Exception: pass
    return out
# 🔎 respawn 대상 셀의 sid 고르기 — 계정전환(/cellacct)과 그냥 재시작(/cell-restart)이 **같은 근거**를 쓴다.
#   ★한쪽에만 고치면 다른 쪽이 옛 대화를 물어온다. 실사고 교훈이 이 안에 전부 들어 있으니 복제 금지.
def _cell_sid(win, name, ppid, cwd):
    busy = _sids_in_use(win)          # 다른 창이 쥔 sid 는 후보에서 제외한다
    def _free(x):
        return "" if (x and x in busy) else x
    # 🤖 codex 가 맡은 셀 — 판에 claude 가 없어 아래 신호(화면·프로세스)로는 못 찾거나 남의 것을 집는다. 맡길 때 적어 둔 sid 가 정본이다
    #   (셀 재시작·⇄ 계정 바꾸기·Claude 로 돌아오기가 모두 이 함수를 지나 같은 대화로 돌아온다).
    try:
        _rs = _relay_sid_win(win, name)
        if _rs: return _free(_rs)
    except Exception: pass
    sid = _best_win_sid(win, name, cwd, exclude=busy, ppid=ppid)
    try: sid = _free(_newest_in_dir(sid)) or sid
    except Exception: pass
    # 마지막 관문 — 어떤 경로로 왔든 남이 쥔 sid 면 돌려주지 않는다.
    # 빈 값이면 호출자가 "sid 불명"으로 재시작을 보류한다(남의 대화를 여는 것보다 낫다).
    return _free(sid)
_WF_FRESH_S = 300                                     # 이 안에 기록이 쓰였으면 「도는 중」 · 넘으면 「조용함」(한도로 멈춘 런은 조용하다 — 그래도 살아 있을 수 있다 · _wf_running)
_WF_LIMIT_RE = re.compile(r"hit your [a-z0-9-]+ limit|usage limit reached", re.I)
def _sess_dir(sid):
    """sid 의 세션 디렉토리(트랜스크립트 `<sid>.jsonl` 옆의 `<sid>/` 폴더). 못 찾으면 ''."""
    if not sid:
        return ""
    try:
        for f in glob.glob(os.path.join(HOME, ".claude", "projects", "*", sid + ".jsonl")):
            d = f[:-6]
            if os.path.isdir(d):
                return d
    except Exception:
        pass
    return ""
def _claude_start_from_ps(ps_text, pane_pid):
    """`ps -axo pid=,ppid=,lstart=,comm=` 출력에서 판(pane_pid) 아래 가장 가까운 claude 프로세스가 뜬 시각(epoch). 없으면 None.
    (hooks/wf-pending.py 의 claude_start_from_ps 와 같은 규칙 — 두 곳의 판정이 같은지는 tests/wf-guard.test.py 가 본다)"""
    kids, info = {}, {}
    for ln in (ps_text or "").splitlines():
        f = ln.split(None, 7)
        if len(f) < 8: continue
        kids.setdefault(f[1], []).append(f[0]); info[f[0]] = (" ".join(f[2:7]), f[7])
    def _is(comm): return os.path.basename(comm.strip()) == "claude" or "/claude/versions/" in comm
    def _when(pid):
        try: return time.mktime(time.strptime(info[pid][0], "%a %b %d %H:%M:%S %Y"))
        except Exception: return None
    p = str(pane_pid).strip()
    if not p.isdigit() or int(p) <= 1: return None       # 0·1 은 판이 아니다 — 그 아래 전체에서 남의 claude 를 집는다
    if p in info and _is(info[p][1]): return _when(p)
    q, seen = [p], set()
    for _ in range(4):                                   # 너비 우선 — 판 셸 → (resume-cell.sh) → claude(더 깊이 훑으면 claude 가 띄운 다른 claude 를 집는다)
        nxt = []
        for x in q:
            for k in kids.get(x, []):
                if k in seen: continue
                seen.add(k)
                if _is(info[k][1]): return _when(k)
                nxt.append(k)
        q = nxt
        if not q: break
    return None
def _cell_claude_start(ppid):
    """그 판에서 도는 claude 가 뜬 시각(epoch). 못 재면 None — 그때 워크플로 판정은 예전 규칙(최근 5분)만 쓴다."""
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,lstart=,comm="], capture_output=True, text=True, timeout=8,
                            env=dict(os.environ, LC_ALL="C", LANG="C")).stdout
    except Exception: return None
    return _claude_start_from_ps(ps, ppid)
def _wf_tail_limit(path):
    ""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 16000)); t = f.read().decode("utf-8", "replace")
        o = json.loads(t.strip().splitlines()[-1])
        m = o.get("message") or {}
        if m.get("model") != "<synthetic>": return False
        if "limit" in str(o.get("apiError") or ""): return True
        c = m.get("content")
        s = c if isinstance(c, str) else " ".join((b.get("text") or "") for b in (c or []) if isinstance(b, dict))
        return len(s) < 200 and bool(_WF_LIMIT_RE.search(s))
    except Exception: return False
def _wf_running(sid, pstart=None):
    ""
    d = _sess_dir(sid)
    if not d:
        return None
    now = time.time()
    best, best_t = None, 0
    try:
        for j in glob.glob(os.path.join(d, "subagents", "workflows", "wf_*", "journal.jsonl")):
            agdir = os.path.dirname(j); rid = os.path.basename(agdir)
            if os.path.exists(os.path.join(d, "workflows", rid + ".json")):
                continue                                  # 완료 기록이 있으면 끝난 런(완료 · 실패 · 멈춤)
            ags = glob.glob(os.path.join(agdir, "agent-*.jsonl"))
            try:
                last = max([os.path.getmtime(j)] + [os.path.getmtime(a) for a in ags])
            except Exception:
                continue
            fresh = (now - last) <= _WF_FRESH_S
            if not (fresh or (pstart and last >= pstart)):
                continue                                  # 조용한데 프로세스가 그 뒤에 다시 떴다(또는 시작을 모른다) = 죽은 잔재로 본다
            if last <= best_t:
                continue
            done = 0
            try:
                for l in open(j, encoding="utf-8", errors="replace"):
                    if '"result"' in l: done += 1
            except Exception: pass
            sc = glob.glob(os.path.join(d, "workflows", "scripts", "*" + rid + ".js"))
            best_t = last
            best = {"runId": rid,
                    "agents": len(ags), "done": done,
                    "journal": j,
                    "script": sc[0] if sc else "",
                    "idleSec": int(now - last),
                    "stalled": not fresh,                 # 조용함 — 한도로 멈췄거나(limit) 긴 대기
                    "limit": _wf_tail_limit(max(ags, key=os.path.getmtime)) if ags else False}
    except Exception:
        return None
    return best
def _win_ident(tgt):
    """(window_id, window_name, window_index) — 못 찾으면 빈 값 셋."""
    _sg = globals().get("_snap_get"); _sv = _sg(tgt, "ident") if _sg else None
    if _sv: return _sv                                   # 📸 보내기 검사 중이면 떠 둔 장에서
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p", "#{window_id}\t#{window_name}\t#{window_index}"],
                           capture_output=True, text=True, timeout=3)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if r.returncode == 0 and len(f) == 3: return f[0], f[1], f[2]
    except Exception: pass
    return "", "", ""
_TGT_LOCKS = {}; _TGT_LOCKS_MU = threading.Lock()
def _tgt_lock(tgt):
    ""
    k = str(tgt)
    if not k.startswith("@"):
        try: k = _win_ident(tgt)[0] or k
        except Exception: pass
    with _TGT_LOCKS_MU: return _TGT_LOCKS.setdefault(k, threading.Lock())
_UCAP = [None, 0.0]
def _ucap_mod():
    p = os.path.join(HOME, ".kkc-code", "usage-cap.py")
    try: mt = os.path.getmtime(p)
    except Exception: return None
    if _UCAP[0] is None or _UCAP[1] != mt:
        try:
            import importlib.machinery as _im
            _UCAP[0] = _im.SourceFileLoader("kkc_usage_cap", p).load_module(); _UCAP[1] = mt
        except Exception: return None
    return _UCAP[0]
def _prof_cap_state(prof):
    """그 프로필에 한도가 걸려 있으면 {cap, pct, over, why, next} · 아니면 None."""
    m = _ucap_mod()
    if not m or not prof: return None
    try: return m.state(prof, os.path.join(_PROF_DIR, prof))
    except Exception: return None
def _active_prof():
    try: return open(os.path.join(_PROF_DIR, "active"), encoding="utf-8").read().strip()
    except Exception: return ""
_RELAY_F = os.path.join(os.path.dirname(JOBS), "webterm-codex-relay.json")
_RELAY_LOCK = threading.Lock()
_RELAY_ACT = ("codex", "back")       # 아직 끝나지 않은 이어받기(codex 가 맡음 · Claude 가 돌아와 인계 글을 기다림)
def _relay_load():
    try:
        d = json.load(open(_RELAY_F, encoding="utf-8"))
        return [x for x in d if isinstance(x, dict) and x.get("id") and x.get("name") and x.get("wid")] if isinstance(d, list) else []
    except Exception: return []
def _relay_srv():
    """tmux 서버 pid — 창 ID(@N)는 서버가 다시 뜨면 처음부터 다시 매겨진다. 이어받기는 (창 ID, 서버) 짝으로 셀을 가리킨다. 못 재면 「」."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "#{pid}"], capture_output=True, text=True, timeout=4)
        v = (r.stdout or "").strip()
        return v if r.returncode == 0 and v.isdigit() else ""
    except Exception: return ""
def _relay_of_wid(wid, name="", srv=None):
    """그 창(ID · 같은 tmux 서버 · 이름을 주면 이름도)을 맡은 이어받기(아직 안 끝난 것) — 없으면 None."""
    srv = _relay_srv() if srv is None else srv
    try:
        with _RELAY_LOCK:
            for x in _relay_load():
                if x.get("st") in _RELAY_ACT and x.get("wid") == wid and (not srv or not x.get("srv") or x["srv"] == srv) and (not name or x.get("name") == name): return x
    except Exception: pass
    return None
def _relay_sid_win(win, name):
    """창 번호의 셀을 codex 가 판을 쥐고 맡았으면 그 Claude 대화(sid) — 판에 claude 가 없어 화면·프로세스로는 못 찾는다(맡길 때 적어 둔 것).
    번호를 지금 창 ID 로 바꿔 (창 ID · 서버 · 이름)이 다 맞을 때만. 없으면 「」."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", "%s:%s" % (SESS, win), "-p", "#{window_id}\t#{window_index}\t#{window_name}\t#{pid}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if r.returncode != 0 or len(f) != 4 or f[1] != str(win) or f[2] != name: return ""
        x = _relay_of_wid(f[0], name, f[3])
        return (x.get("sid") or "") if x and x.get("st") == "codex" else ""
    except Exception: return ""

# 📍wt_cell:1
_RL_FOLLOW = set()  # 여러 셀 바꾸기(_bulk_follow)가 지금 따라가는 창 ID — 그쪽이 고른다(둘이 같은 창에 키를 보내지 않게)

# 📍wt_cell:2
_BULK_LOCK = threading.Lock()

# 📍wt_cell:3
_RESV_ERRS = ("rate_limit", "billing_error")   # 계정에 묶인 한도만(서버 과부하·요청 오류는 계정을 바꿔도 그대로다)

# 📍wt_cell:4
def _relay_of(name):
    ""
    try:
        with _RELAY_LOCK:
            for x in _relay_load():
                if x.get("st") in _RELAY_ACT and x.get("name") == name: return x
    except Exception: pass
    return None
def _relay_active(name): return _relay_of(name) is not None


_WN_MAX = 65536


def _worknote():
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display-message", "-p", "-t", SESS + ":", "#{window_id}\t#{window_name}\t#{pane_current_path}"],
                           capture_output=True, text=True, timeout=3)
        wid, wname, cwd = (r.stdout.rstrip("\n").split("\t") + ["", "", ""])[:3]
    except Exception:
        return 503, {"err": "tmux"}
    if not wid:
        return 503, {"err": "tmux"}
    n = re.sub(r"[ /]", "-", (wname or "").strip())[:80]
    cand = []
    if n and re.fullmatch(r"[\w.\-가-힣]+", n) and ".." not in n:
        try:
            for l in open(os.path.join(HOME, ".claude", "work-status", ".resolved-cell-" + n), encoding="utf-8"):
                if l.startswith("WS_READ="):
                    cand.append(l[8:].strip())
        except OSError:
            pass
    if cwd:
        cand.append(os.path.join(cwd, "WORK_STATUS.md"))
    home = os.path.realpath(HOME)
    for p in cand:
        try:
            rp = os.path.realpath(p)
            if not rp.startswith(home + os.sep) or not rp.endswith(".md") or not os.path.isfile(rp):
                continue
            st = os.stat(rp)
            with open(rp, "rb") as f:
                raw = f.read(_WN_MAX)
            return 200, {"name": wname, "path": rp.replace(home, "~", 1), "mtime": int(st.st_mtime), "size": st.st_size,
                         "cut": 1 if st.st_size > _WN_MAX else 0,
                         "text": raw.decode("utf-8", "ignore" if st.st_size > _WN_MAX else "replace")}   # 잘린 끝 글자가 깨진 글자(�)로 붙지 않게
        except OSError:
            continue
    return 200, {"name": wname, "none": 1}
