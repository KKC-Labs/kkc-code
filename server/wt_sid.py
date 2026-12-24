#!/usr/bin/env python3
import os, re, json, time, subprocess, glob
from wt_base import AGENT_STATE_F, HOME, LAYOUT_F, SOCK, TMUX, _PROJDIR

def _sids_in_use(exclude_win=""):
    busy = {}
    try:
        rows = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F",
                               "#{window_index}\t#{pane_pid}\t#{window_name}"],
                              capture_output=True, text=True, timeout=6).stdout
        snap = subprocess.run(["ps", "-axo", "pid=,ppid=,args="],
                              capture_output=True, text=True, timeout=8).stdout
    except Exception:
        rows = snap = ""
    kids, args = {}, {}
    for ln in snap.splitlines():
        f = ln.split(None, 2)
        if len(f) < 2: continue
        kids.setdefault(f[1], []).append(f[0])
        args[f[0]] = f[2] if len(f) > 2 else ""
    names = {}                                 # 지금 번호 → 창 이름(훅 상태의 번호가 낡았는지 아래에서 견준다)
    for ln in rows.splitlines():
        f = ln.split("\t", 2)
        if len(f) < 2: continue
        widx, pp = f[0], f[1]
        if len(f) == 3: names[widx] = f[2][:40]
        if exclude_win and widx == str(exclude_win): continue
        for pid in [pp] + kids.get(pp, []):
            mm = re.search(r"(?:--resume|resume-cell\.sh)\s+([0-9a-f-]{36})", args.get(pid, ""))
            if mm: busy[mm.group(1)] = widx; break
    try:
        st = (_agent_state_load().get("win") or {})
        for widx, w in st.items():
            widx = str(widx); nm = str((w or {}).get("name") or "")[:40]
            if names and nm and names.get(widx) != nm:
                own = [i for i, n in names.items() if n == nm]
                if not own: continue
                if len(own) == 1: widx = own[0]
            if exclude_win and widx == str(exclude_win): continue
            sd = (w or {}).get("sid")
            if sd: busy.setdefault(sd, widx)
    except Exception: pass
    return busy

def _tail_text(jf):
    out = []
    try:
        cap = 256*1024   # 대형 transcript(수십 MB) 전체 읽기 방지 — 마지막 50줄이면 끝 256KB로 충분
        with open(jf, "rb") as fb:
            sz = os.path.getsize(jf)
            if sz > cap: fb.seek(sz - cap)
            _data = fb.read().decode("utf-8", "replace")
        for ln in _data.splitlines()[-50:]:
            try: o = json.loads(ln)
            except Exception: continue
            m = o.get("message") or {}; c = m.get("content")
            if isinstance(c, str): out.append(c)
            elif isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "text": out.append(b.get("text", ""))
    except Exception: pass
    return " ".join(out)
def _win_sid_from_cmd(win):
    ""
    try:
        import glob as _g
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", "claude:" + win, "-p", "#{pane_start_command}"],
                           capture_output=True, text=True, timeout=5)
        m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", r.stdout or "")
        if not m: return ""
        sid = m.group(0)
        return sid if _g.glob(os.path.join(HOME, ".claude", "projects", "*", sid + ".jsonl")) else ""
    except Exception:
        return ""
def _resolve_win_sid(win, cwd, minov=None):
    # content-match(화면 vs transcript)로 현재 sid 확정 — agent-state 포크 회피.
    # minov: 다중 후보에서 요구 최소 매칭 점수(미달=빈값) — 오세션 resume 방지용(계정전환 폴백이 사용). None=기존 동작(보관함).
    import glob
    proj = os.path.join(HOME, ".claude", "projects", (re.sub(r"[^A-Za-z0-9]", "-", cwd or "") or "-"))
    cands = []
    for p in sorted(glob.glob(os.path.join(proj, "*.jsonl")), key=lambda p: os.path.getmtime(p), reverse=True):
        if _sid_headless(os.path.basename(p)[:-6]): continue
        cands.append(p)
        if len(cands) >= 6: break
    if not cands: return ""
    if len(cands) == 1: return os.path.basename(cands[0])[:-6]
    try:
        pane = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-S", "-140", "-t", "claude:" + win], capture_output=True, text=True, timeout=5).stdout or ""
    except Exception: pane = ""
    pn = re.sub(r"[^0-9A-Za-z가-힣]", "", pane)
    best = cands[0]; bestov = -1
    for c in cands:
        tn = re.sub(r"[^0-9A-Za-z가-힣]", "", _tail_text(c)); ov = 0
        for i in range(0, max(1, len(tn) - 30), 15):
            seg = tn[i:i+30]
            if len(seg) == 30 and seg in pn: ov += 1
        if ov > bestov: bestov = ov; best = c
    if minov is not None and bestov < minov: return ""
    return os.path.basename(best)[:-6]
def _best_win_sid(win, name="", cwd="", exclude=None, ppid="", t0=None):
    ""
    import glob as _g
    exclude = exclude or {}
    win = str(win)
    if t0 is None:
        try: t0 = _pane_start_ts().get(win) or 0
        except Exception: t0 = 0
    def _mt(s):
        f = _g.glob(os.path.join(_PROJDIR, "*", s + ".jsonl"))
        try: return os.path.getmtime(f[0]) if f else None
        except Exception: return None
    cands = {}
    def _add(src, s):
        if not s or s in exclude or s in cands: return
        if _sid_headless(s): return                  # 🧩 셀이 띄운 `claude -p` 도우미 기록은 그 셀 세션이 아니다(실시간 보고·화면 대조 어느 쪽으로 와도)
        mt = _mt(s)
        if mt is not None: cands[s] = (src, mt)
    try:
        st = _agent_state_load().get("win") or {}
        w = st.get(win) or {}
        if name and str(w.get("name") or "")[:40] != name[:40]:
            same = [x for x in st.values() if isinstance(x, dict) and str(x.get("name") or "")[:40] == name[:40]]
            w = same[0] if len(same) == 1 else {}
        if w.get("sid"):
            live = (not t0) or (w.get("ts") or 0) >= t0
            _add("live" if live else "state", w["sid"])
            if live and w["sid"] in cands and t0 and cands[w["sid"]][1] >= t0 and _sid_kind(w["sid"]) == "cli":
                return w["sid"]                  # ①②를 다 갖춘 후보는 다른 신호가 이길 수 없다 — 대화 보기 폴링이 싸게 끝난다
    except Exception: pass
    try: _add("screen", _resolve_win_sid(win, cwd, minov=2))
    except Exception: pass
    try: _add("cmd", _win_sid_from_cmd(win))
    except Exception: pass
    if ppid:
        try:
            kids = subprocess.run(["pgrep", "-P", str(ppid)], capture_output=True, text=True, timeout=4).stdout.split()
            for pid in [str(ppid)] + kids:
                a = subprocess.run(["ps", "-ww", "-o", "args=", "-p", pid], capture_output=True, text=True, timeout=4).stdout or ""
                m = re.search(r"(?:--resume|resume-cell\.sh)\s+([0-9a-f-]{36})", a)
                if m: _add("args", m.group(1)); break
        except Exception: pass
    if not cands: return ""
    best, (src, mt) = max(cands.items(), key=lambda it: (1 if (t0 and it[1][1] >= t0) else 0, 1 if it[1][0] == "live" else 0,
                                                         1 if it[1][0] in ("cmd", "args") else 0, it[1][1]))
    # ★지금 프로세스가 뜬 뒤로 한 번도 안 쓰인 기록을 화면 대조·옛 보고만 믿고 고르지 않는다 — 그게 이번 사고의 모양이다.
    #   그 프로세스를 띄운 값(명령줄·인자)이나 그 프로세스의 실시간 보고면 받는다. 아니면 비워서 호출자가 재시작을 보류하게 한다
    #   (계정 전환은 「sid 불명 — 맵만 변경」으로 멈춘다. 옛 대화를 여는 것보다 낫다).
    if t0 and mt < t0 and src not in ("live", "cmd", "args"): return ""
    return best

_HEADLESS_EP = (b"sdk-cli", b"sdk-ts", b"sdk-py")
_HEADLESS_KIND = (b"daemon", b"daemon-worker")
_EP_RX = rb'"entrypoint"\s*:\s*"([A-Za-z0-9_-]+)"'
_headless_memo = {}          # sid → (첫 entrypoint, daemon 여부, 잰 크기, 판정)
def _sid_kind(sid):
    if not sid: return ""
    m = _headless_memo.get(sid)
    if m and m[0] == b"cli" and not m[1]: return "cli"
    import glob as _g
    try:
        hit = _g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
        if not hit: return ""
        sz = os.path.getsize(hit[0])
        if m and m[2] == sz: return m[3]
        first, daemon = (m[0], m[1]) if m else (None, False)
        tail = b""
        with open(hit[0], "rb") as f:
            if first is None:
                head = b""
                while len(head) < 4194304:
                    c = f.read(262144)
                    if not c: break
                    head += c
                    x = re.search(_EP_RX, head)
                    if x: first = x.group(1); break
                ln = next((l for l in head.split(b"\n") if b'"parentUuid":' in l), head[:262144])
                k = re.search(rb'"sessionKind"\s*:\s*"([A-Za-z0-9_-]+)"', ln)
                daemon = bool(k and k.group(1) in _HEADLESS_KIND)
            if first != b"cli":
                f.seek(max(0, sz - 65536)); tail = f.read(65536)
    except Exception: return ""
    last = (re.findall(_EP_RX, tail) or [None])[-1] if tail else None
    if daemon: v = "headless"
    elif first == b"cli" or last == b"cli": v = "cli"
    elif first in _HEADLESS_EP or last in _HEADLESS_EP: v = "headless"
    else: v = ""
    if len(_headless_memo) > 4000: _headless_memo.clear()
    _headless_memo[sid] = (first, daemon, sz, v)
    return v
def _sid_headless(sid):
    return _sid_kind(sid) == "headless"

def _pane_start_ts():
    """창번호 → 그 pane 프로세스의 시작 epoch. 재시작 이후 기록인지 가리는 데 쓴다."""
    out = {}
    try:
        rows = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F",
                               "#{window_index}\t#{pane_pid}"],
                              capture_output=True, text=True, timeout=6).stdout
        ps = subprocess.run(["ps", "-axo", "pid=,lstart="], capture_output=True, text=True, timeout=8).stdout
    except Exception:
        return out
    import email.utils as _eu
    start = {}
    for ln in ps.splitlines():
        f = ln.strip().split(None, 1)
        if len(f) != 2: continue
        try:
            t = time.mktime(time.strptime(f[1].strip(), "%a %b %d %H:%M:%S %Y"))
            start[f[0]] = t
        except Exception: pass
    for ln in rows.splitlines():
        f = ln.split("\t")
        if len(f) == 2 and f[1] in start: out[f[0]] = start[f[1]]
    return out

def _follow_continued(sid, _depth=0, _seen=None, _orig=None):
    ""
    if not sid or _depth > 4: return sid
    _seen = set(_seen or ()) | {sid}; _orig = _orig or sid
    import glob as _g
    try:
        fs = _g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
        if not fs: return sid
        with open(fs[0], "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 16384)); tail = f.read().decode("utf-8", "replace")
        if '"continued-in"' not in tail: return sid
        _last = next((ln for ln in reversed(tail.splitlines()) if ln.strip()), "")
        try: o = json.loads(_last)
        except Exception: return sid
        if not (isinstance(o, dict) and o.get("type") == "continued-in"): return sid
        nx = str(o.get("continuedInSessionId") or "")
        if not re.fullmatch(r"[0-9A-Za-z-]{8,64}", nx) or nx in _seen: return (_orig if nx in _seen else sid)   # 고리(A→B→A)면 **처음 넣은 것**을 돌려준다 — 그 자리를 주면 저장마다 A·B 가 번갈았다
        if not _g.glob(os.path.join(_PROJDIR, "*", nx + ".jsonl")): return sid   # 이어진 기록이 아직 없으면 옛 것을 계속 본다
        return _follow_continued(nx, _depth + 1, _seen, _orig)
    except Exception:
        return sid

def _sid_for_win(win, _memo={}):   # _memo: 판정 기억(아래 ⚡) — 함수에 딸려 있어 함수만 떼어 가도(시험) 그대로 돈다 · 부르는 쪽은 인자 하나만
    ""
    win = str(win)
    try:
        lay = json.load(open(LAYOUT_F))
    except Exception:
        lay = []
    ent = next((w for w in (lay if isinstance(lay, list) else []) if str(w.get("i")) == win), None)
    name = (ent or {}).get("n") or ""; cwd = (ent or {}).get("cwd") or ""; ppid = ""
    try:   # 지금 그 창의 이름·폴더·판 pid(layout 은 낡을 수 있다) — ★없는 번호면 tmux 가 현재 창을 돌려주므로 번호를 대조한다
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", "claude:" + win, "-p",
                            "#{window_index}\t#{window_name}\t#{pane_current_path}\t#{pane_pid}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if len(f) == 4 and f[0] == win: name, cwd, ppid = f[1], f[2], f[3]
    except Exception: pass
    if ppid and ent and str(ent.get("n") or "") != name:
        same = [w for w in lay if isinstance(w, dict) and str(w.get("n") or "") == name]
        ent = same[0] if len(same) == 1 else None
    if not ent and not ppid: return ""
    _k = None
    if ppid:
        try: _as = str(((_agent_state_load().get("win") or {}).get(win) or {}).get("sid") or "")
        except Exception: _as = ""
        _k = (name, cwd, ppid, _as); _c = _memo.get(win)
        if _c and _c[0] == _k and (time.time() - _c[2]) < (120 if (_as and _c[1] == _as) else 20): return _c[1]
    try: s = _best_win_sid(win, name, cwd, exclude=_sids_in_use(win), ppid=ppid)
    except Exception: s = ""
    _ls = (ent or {}).get("sid") or ""
    r = s or ("" if _sid_headless(_ls) else _ls)
    _rf = _follow_continued(r)
    if _rf != r:                                       # ⛔이어진 쪽을 다른 창이 쥐고 있으면 따르지 않는다
        try:
            if _rf not in _sids_in_use(win): r = _rf
        except Exception: pass
    if _k and (not r or _sid_kind(r) == "cli"): _memo[win] = (_k, r, time.time())   # 아직 모르는 sid 는 기억하지 않는다(다음 폴링에 다시 잰다 · F2)   # 창 번호 → (확인 열쇠, sid, 판정 시각)
    return r

def _agent_state_load():
    try:
        d = json.load(open(AGENT_STATE_F))
        if isinstance(d, dict): return d
    except Exception: pass
    return {}
