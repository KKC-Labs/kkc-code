#!/usr/bin/env python3
import collections, hashlib, json, os, re, subprocess, threading, time
from wt_base import JOBS, LAYOUT_F, SOCK, TMUX, _ANSI, _PROJDIR
from wt_sid import _agent_state_load, _sid_for_win, _sid_headless

def _last_rec_ts(path, win=400000, _memo={}):
    ""
    try: _st = os.stat(path); sz = _st.st_size
    except Exception: return ""
    _k = (sz, _st.st_mtime_ns); _h = _memo.get(path)
    if _h and _h[0] == _k: return _h[1]
    def _keep(v):
        if len(_memo) > 5000: _memo.clear()
        _memo[path] = (_k, v); return v
    while win <= 12000000:
        try:
            with open(path, "rb") as f:
                f.seek(max(0, sz - win)); buf = f.read().decode("utf-8", "replace")
        except Exception: return ""
        parts = buf.split(chr(10))
        for ln in reversed(parts[1:] if sz > win else parts):
            ln = ln.strip()
            if not ln: continue
            try: o = json.loads(ln)
            except Exception: continue
            ts = str(o.get("timestamp") or "")
            if ts: return _keep(ts)        # ★timestamp 없는 레코드(file-history-snapshot 등)에서 멈추지 말 것 —
            continue
        win *= 8
    return _keep("")

def _fork_ok_dir(d):
    ""
    try:
        lay = json.load(open(LAYOUT_F))
    except Exception:
        return False
    import glob as _g
    n = 0
    for w in (lay if isinstance(lay, list) else []):
        sid = w.get("sid")
        if not sid: continue
        h = _g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
        if h and os.path.dirname(h[0]) == d: n += 1
    return n == 1

def _newest_in_dir(sid):
    """단독 폴더에 한해, 마지막 레코드가 더 최신인 세션으로 옮긴다(포크 추종). 아니면 sid 그대로."""
    import glob as _g
    try:
        base = _g.glob(os.path.join(_PROJDIR, "*", (sid or "x") + ".jsonl"))
        if not base: return sid
        d = os.path.dirname(base[0])
        if not _fork_ok_dir(d): return sid
        best = (_last_rec_ts(base[0]), sid)
        for f in _g.glob(os.path.join(d, "*.jsonl")):
            if f == base[0] or os.path.getsize(f) < 20000: continue
            if _sid_headless(os.path.basename(f)[:-6]): continue   # 🧩 같은 폴더에서 돈 `claude -p` 도우미 기록은 포크가 아니다
            ts = _last_rec_ts(f)
            if ts > best[0]: best = (ts, os.path.basename(f)[:-6])
        return best[1]
    except Exception:
        return sid

_IMGNOTE = re.compile(r"^\[Image:[^\]]*?(?:Multiply coordinates|displayed at)[^\]]*\]$", re.S)   # 첨부 시 앱이 끼워 넣는 좌표 안내문
def _loc_ts(iso):
    ""
    try:
        import datetime as _dt
        t = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone()
        if t.date() == _dt.datetime.now().astimezone().date(): return t.strftime("%H:%M:%S")
        return "%d/%d %s" % (t.month, t.day, t.strftime("%H:%M"))
    except Exception:
        return str(iso or "")[11:19]
def _ts_ms(iso):
    ""
    try:
        import datetime as _dt
        return int(_dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return 0
_PEER_MSG = re.compile(r'<cross-session-message\b([^>]*)>([\s\S]*?)</cross-session-message>')
_PEER_CELL = {}   # (보낸 claude pid, from-name) → 셀 이름 — 한 번 찾으면 그 프로세스가 끝난 뒤에도 같은 말에 같은 이름을 쓴다
_PEER_SNAP = {"t": 0.0, "par": {}, "panes": {}}
def _peer_cell(pid):
    ""
    try:
        now = time.time()
        if now - _PEER_SNAP["t"] > 10:
            ps = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=4).stdout
            r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F", "#{pane_pid}\t#{window_name}"], capture_output=True, text=True, timeout=4)
            _PEER_SNAP["par"] = dict(l.split()[:2] for l in ps.splitlines() if len(l.split()) >= 2)
            _PEER_SNAP["panes"] = dict(l.split("\t", 1) for l in (r.stdout or "").splitlines() if "\t" in l)
            _PEER_SNAP["t"] = now
        par = _PEER_SNAP["par"]; panes = _PEER_SNAP["panes"]
        if pid not in par: return ""
        q = pid
        for _ in range(8):
            if q in panes: return panes[q][:40]
            q = par.get(q)
            if not q or q in ("0", "1"): break
    except Exception: pass
    return ""
def _peer_from(attrs):
    ""
    m = re.search(r'\bfrom-name="([^"]*)"', attrs) or re.search(r'\bfrom="([^"]*)"', attrs)
    v = m.group(1).strip() if m else ""
    v = "" if (v.startswith("uds:") or v.startswith("/")) else v[:40]
    pm = re.search(r'\bfrom="uds:[^"]*/(\d+)\.sock"', attrs)
    if pm:
        k = (pm.group(1), v)
        if k not in _PEER_CELL:
            c = _peer_cell(pm.group(1))
            if c: _PEER_CELL[k] = c
            if len(_PEER_CELL) > 500: _PEER_CELL.clear()
        if _PEER_CELL.get(k): return _PEER_CELL[k]
    return v
def _qkey(t):
    ""
    t = t or ""
    if t.startswith("<cross-session-message"):
        m = _PEER_MSG.search(t)
        if m: return "peer\x00" + m.group(2).strip()[:8000]
    # 📋 앞뒤 공백 · 붙여넣기 태그는 뗀 글로 — 넣을 때(enqueue)는 공백을 떼고 첨부(queued_command)는 안 떼어, 앞 공백 두 칸이 붙는 붙여넣기가
    #   작업 중 전달돼도 「대기 중」으로 영영 남았다 · 넣기와 꺼내기 사이에 태그 id 가 달라도 같은 글로
    return _unpaste(t)[0].strip()[:8000]
_SYSREM = re.compile(r"<system-reminder>[\s\S]*?(?:</system-reminder>|$)")   # L15: 주입 블록만 잘라 낸다(그 낱말이 든 말까지 숨기지 않게)
_PASTED = re.compile(r"</?pasted_content(?=[\s>])[^>]*>")          # 이름 경계(공백 · >)까지 봐야 접두어만 같은 시스템 태그(<pasted_content_sys>)를 안 집는다 · 속성은 아무거나
_PASTED_HEAD = re.compile(r"^\s*<pasted_content(?=[\s>])[^>]*>")
_SYS_TAG = re.compile(r"^\s*<(?:task-notification|system-reminder|local-command-[\w-]+|command-(?:name|message|args)|bash-(?:input|stdout|stderr)|"
                      r"cross-session-message|artifact-content-authored-by-others|user-prompt-submit-hook|ide_[a-z_]+|persisted-output|teammate-message|channel|scheduled-task)(?=[\s>/])")
def _unpaste(t):
    ""
    t = t or ""
    if not _PASTED.search(t): return t, False
    return _PASTED.sub("", t).strip(), bool(_PASTED_HEAD.match(t))

_CMD_NAME = re.compile(r"<command-name>([\s\S]*?)</command-name>")
_CMD_ARGS = re.compile(r"<command-args>([\s\S]*?)</command-args>")   # _ANSI 는 wt_base 에
def _ask_answer(tur):
    """🙋 선택창 답(AskUserQuestion 의 toolUseResult) → 「나」 말풍선 글. 질문이 하나면 답만 · 여럿이면 「머리말: 답」 줄 · 메모(annotations.notes)는 다음 줄 「메모: …」.
    답은 고른 보기 이름이거나 Other 로 직접 친 글이다(여러 개 고르면 쉼표로 이은 글 · 목록이 오면 쉼표로 잇는다)."""
    ans = tur.get("answers") if isinstance(tur.get("answers"), dict) else {}
    ann = tur.get("annotations") if isinstance(tur.get("annotations"), dict) else {}
    qs = tur.get("questions") if isinstance(tur.get("questions"), list) else []
    hdr = {str(q.get("question") or ""): str(q.get("header") or "").strip() for q in qs if isinstance(q, dict)}
    out = []
    for q, a in ans.items():
        a = ", ".join(str(x) for x in a) if isinstance(a, list) else str(a if a is not None else "")
        a = a.strip()
        if not a: continue
        h = hdr.get(str(q), "")
        ln = (h + ": " + a) if (len(ans) > 1 and h) else a
        nt = ann.get(q) if isinstance(ann.get(q), dict) else {}
        if isinstance(nt.get("notes"), str) and nt["notes"].strip(): ln += "\n메모: " + nt["notes"].strip()
        out.append(ln)
    return "\n".join(out)
def _cmd_text(s):
    ""
    _cn, _ca = _CMD_NAME.search(s), _CMD_ARGS.search(s)
    if not _cn: return ""
    return (_cn.group(1).strip() + ((" " + _ca.group(1).strip()) if _ca and _ca.group(1).strip() else ""))[:2000]
def _cmd_out(s):
    ""
    t = _ANSI.sub("", re.sub(r"</?local-command-stdout>", "", s)).strip().split(chr(10))[0]
    return t if len(t) <= 100 else t[:99].rstrip() + "…"
_SECRETISH = re.compile(r"(?i)bearer\s|token\s*[=:]|passw|secret\s*[=:]|\bsk-[A-Za-z0-9]|ghp_|xox[bp]-")
def _task_note(xml):
    ""
    st = re.search(r"<status>([^<]*)</status>", xml); sm = re.search(r"<summary>([\s\S]*?)</summary>", xml)
    tid = re.search(r"<task-id>([^<]*)</task-id>", xml)
    s = (st.group(1).strip() if st else ""); t = (sm.group(1).strip() if sm else "")
    if _SECRETISH.search(t): t = "(요약 가림)"
    ico = {"completed": "⚙️ 끝남", "failed": "⚠️ 실패", "killed": "⏹ 중단"}.get(s, "⚙️ " + (s or "작업"))
    return (tid.group(1).strip() if tid else ""), (ico + (": " + t[:80] if t else ""))
_REC_BIG = 262144                 # 이보다 긴 줄은 건너뛴다(그림·거대 출력 — 대화 보기가 그리지 않는다)
_REC_SCAN_MAX = 400000000         # 거꾸로 훑는 상한(파일이 아무리 커도 이 이상은 안 읽는다)
_REC_OUT = collections.OrderedDict()    # sid → (파일 열쇠, 시각, 결과) · 대화 보기 결과 기억(_cell_record) · 최근 40개만
_REC_TAIL = collections.OrderedDict()   # 경로 → 꼬리 기억(아래 _rec_new) · 최근 3개만
_REC_TAIL_LOCK = threading.Lock()
def _rec_new(sz):
    # top: 모은 줄이 시작하는 파일 위치(항상 줄 경계 — 그 앞 글자가 줄바꿈이거나 0) · -1 = 앞을 버렸다(더 가려면 새로)
    # big: top 바로 앞이 거대 줄의 일부다(시작을 찾을 때까지 버린다) · frag: 끝의 덜 써진 줄 · fragbig: 그 줄이 거대하다
    return {"sz": sz, "lines": collections.deque(), "kept": 0, "top": sz, "big": False, "frag": b"", "fragbig": False}
def _rec_back(c, f, want):
    """top 에서 거꾸로 읽어 작은 줄을 앞에 붙인다(kept ≥ want 이거나 파일 처음 · 상한까지)."""
    BS = 4 << 20; pos = c["top"]; scanned = 0; carry = b""; big = c["big"]; new = []
    while pos > 0 and c["kept"] < want and scanned < _REC_SCAN_MAX:
        k = min(BS, pos); pos -= k; f.seek(pos); blk = f.read(k); scanned += k
        parts = (blk + carry).split(b"\n")
        carry = parts[0]; done = parts[1:]                    # carry: 더 앞 블록과 이어지는 맨 앞 조각 · done: 끝이 확정된 줄들
        if big:
            if done: done = done[:-1]; big = False           # 맨 뒤 조각은 거대 줄의 앞부분이었다 — 버린다
            else: carry = b""                                # 블록 전체가 거대 줄의 가운데
        for l in reversed(done):
            if l and len(l) <= _REC_BIG: new.append(l); c["kept"] += len(l)
        if len(carry) > _REC_BIG: carry = b""; big = True
    if pos == 0:                                              # 파일 처음 — 첫 줄도 끝이 확정됐다
        if carry and not big and len(carry) <= _REC_BIG: new.append(carry); c["kept"] += len(carry)
        c["top"] = 0; c["big"] = False
    else:                                                     # 덜 읽고 멈췄다 — carry 는 시작이 더 앞이라 다음에 다시 읽는다
        c["top"] = pos + len(carry); c["big"] = big           # (top 은 그 조각의 끝 = 줄바꿈 자리 — 다음 첫 블록의 끝 줄로 온전히 읽힌다)
    c["lines"].extendleft(new)                                # new 는 뒤→앞 순서 — extendleft 가 뒤집어 앞에 붙인다
def _rec_tail_lines(p, sz, want):
    """p 의 끝에서 작은 줄(≤_REC_BIG)을 모아 **줄 순서대로**(bytes 목록) 돌려준다. top=0 이면 파일 처음까지 다 읽었다."""
    with _REC_TAIL_LOCK:
        c = _REC_TAIL.get(p)
        with open(p, "rb") as f:
            if c is None or sz < c["sz"] or (c["kept"] < want and c["top"] < 0):   # 처음 · 파일이 줄었다 · 앞을 버린 뒤 더 필요 — 새로
                c = _rec_new(sz); _REC_TAIL[p] = c
                if sz:                                        # 끝의 덜 써진 줄(마지막 줄바꿈 뒤)은 frag 로 떼어 둔다
                    back = min(sz, _REC_BIG + 1); f.seek(sz - back); t = f.read(back); nl = t.rfind(b"\n")
                    if nl >= 0: c["frag"] = t[nl + 1:]; c["top"] = sz - len(c["frag"])
                    elif back < sz: c["fragbig"] = True; c["top"] = sz - back; c["big"] = True   # 거대 줄이 쓰이는 중
                    else: c["frag"] = t; c["top"] = 0                                          # 파일 전체가 한 줄(아직 덜 써짐)
            elif sz > c["sz"]:                                # 늘어난 부분만
                f.seek(c["sz"]); add = f.read(sz - c["sz"])
                parts = (c["frag"] + add).split(b"\n"); c["frag"] = parts.pop()   # 끝 줄은 아직 덜 써졌을 수 있다
                for l in parts:
                    if c["fragbig"]: c["fragbig"] = False; continue            # 덜 써졌던 거대 줄의 끝
                    if l and len(l) <= _REC_BIG: c["lines"].append(l); c["kept"] += len(l)
                if len(c["frag"]) > _REC_BIG: c["frag"] = b""; c["fragbig"] = True
                c["sz"] = sz
            if c["kept"] < want and c["top"] > 0: _rec_back(c, f, want)          # 모자라면 기억한 곳에서 더 거슬러 올라간다
        _REC_TAIL.move_to_end(p)
        while len(_REC_TAIL) > 3: _REC_TAIL.popitem(last=False)
        cap = max(want * 2, 12000000)                         # 너무 많이 모였으면 앞을 버린다(메모리) — 그 뒤 더 필요하면 새로 읽는다
        while c["kept"] > cap and c["lines"]:
            c["kept"] -= len(c["lines"].popleft()); c["top"] = -1
        return list(c["lines"]), c["top"]

def _rec_is_prompt(o):
    """사람이 새로 보낸 말인가(글·/명령·그림) — 도구 결과·시스템이 넣은 글(isMeta)·명령 결과·작업 알림은 아니다."""
    if o.get("type") != "user" or o.get("isMeta"): return False
    m = o.get("message") if isinstance(o.get("message"), dict) else {}
    c = m.get("content")
    if isinstance(c, str):
        s = c.lstrip()
        return bool(s) and not s.startswith(("<local-command-stdout>", "<task-notification>", "<local-command-caveat>"))
    if isinstance(c, list):
        ks = [b.get("type") for b in c if isinstance(b, dict)]
        return "tool_result" not in ks and any(k in ("text", "image") for k in ks)
    return False

def _rec_dead(lines):
    ""
    info = {}; kids = {}; lps = []
    for i, ln in enumerate(lines):
        if '"last-prompt"' in ln and '"leafUuid"' in ln:
            try: o = json.loads(ln)
            except Exception: continue
            if isinstance(o, dict) and o.get("type") == "last-prompt":
                lu = o.get("leafUuid")
                if isinstance(lu, str) and lu.strip("0-"): lps.append((i, lu, bool(o.get("rewound"))))   # 0 으로 채운 leaf 는 세션을 다시 열 때 잠깐 남는 표시
            continue
        if '"parentUuid"' not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict) or o.get("isSidechain"): continue
        u = o.get("uuid")
        if not isinstance(u, str): continue
        par = o.get("parentUuid") or o.get("logicalParentUuid")      # 압축 경계는 parentUuid 가 없고 logicalParentUuid 로 앞 대화에 이어진다
        info[u] = (par if isinstance(par, str) else None, _rec_is_prompt(o), i)
        if isinstance(par, str): kids.setdefault(par, []).append(u)
    leaf = None; mark = None
    for i, lu, rw in reversed(lps):
        if lu in info: leaf = lu; mark = i if rw else None; break
    if leaf is None: return set()
    dead = set()
    if mark is not None and mark > info[leaf][2]: dead.update(range(info[leaf][2] + 1, mark))   # 되감고 아직 새 말이 없다 — 남길 끝 뒤에 쓰였던 것
    x = leaf; child = None; alive = set()
    while x is not None and x in info and x not in alive:
        alive.add(x)
        if child is not None and info[child][1]:
            cp = info[child][2]; xp = info[x][2]
            oth = [info[k][2] for k in kids.get(x, ()) if k != child and info[k][2] < cp]
            if oth: dead.update(range(max(min(oth), xp + 1), cp))
        child = x; x = info[x][0]
    for u in alive: dead.discard(info[u][2])
    return dead

def _rec_range_lines(p, end, want, fwd=0):
    ""
    BS = 4 << 20; rev = []; kept = 0; pos = max(0, int(end)); carry = b""; big = False; cl = 0; nxt = []
    with open(p, "rb") as f:
        if fwd > 0:
            f.seek(pos); t = f.read(int(fwd)); nl = t.rfind(b"\n")
            if nl >= 0: nxt = [l for l in t[:nl].split(b"\n") if l and len(l) <= _REC_BIG]
        while pos > 0 and kept < want:
            k = min(BS, pos); pos -= k; f.seek(pos); blk = f.read(k)
            parts = blk.split(b"\n")
            if len(parts) == 1:                                  # 블록 전체가 한 줄의 가운데(거대 줄)
                if not big:
                    carry = blk + carry
                    if len(carry) > _REC_BIG: carry = b""; big = True
                cl += len(blk); continue
            last = parts[-1] + carry                              # 블록 끝 조각 + 앞서 모은 뒷부분 = 온전한 줄
            if not big and last and len(last) <= _REC_BIG: rev.append(last); kept += len(last)
            for l in reversed(parts[1:-1]):
                if l and len(l) <= _REC_BIG: rev.append(l); kept += len(l)
            carry = parts[0]; cl = len(carry); big = len(carry) > _REC_BIG
            if big: carry = b""
        if pos == 0:
            if not big and carry and len(carry) <= _REC_BIG: rev.append(carry)
            start = 0
        else:
            start = pos + cl + 1                                  # 덜 읽은 줄(carry) 다음 줄의 처음 — 다음 묶음은 여기서 끝난다(carry 줄을 온전히 다시 읽는다)
    rev.reverse()
    return rev + nxt, start

def _cell_record(win, q="", n="", want="", sig="", older="", pg=""):
    ""
    try: lim = max(20, min(600, int(n or 120)))
    except Exception: lim = 120
    try: _old = int(older) if str(older or "").isdigit() else 0
    except Exception: _old = 0
    try: _pgv = int(pg) if (_old and str(pg or "").isdigit()) else None
    except Exception: _pgv = None
    sid = (want or "") or _newest_in_dir(_sid_for_win(win))
    out = {"sid": sid[:8], "rows": [], "err": "", "sessions": []}
    _rk = None
    if not q and sid and not _old:
        try:
            import glob as _g0, time as _t0
            _hp = _g0.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
            if _hp:
                _fs = os.stat(_hp[0]); _rk = (_hp[0], _fs.st_size, _fs.st_mtime_ns, lim)
                _rsf = globals().get("_relay_stamp")       # codex 가 쓴 것도 바뀜으로(이어받기 줄)
                if _rsf: _rk = _rk + (_rsf(sid),)
                _cv = _REC_OUT.get(sid)
                if _cv and _cv[0] == _rk and (_t0.time() - _cv[1]) < 60:
                    _o = dict(_cv[2])
                    if sig and sig == _o.get("sig"): return {"same": 1, "sig": _o["sig"], "sid": _o["sid"], "total": _o["total"]}
                    return _o
        except Exception: _rk = None
    ql = (q or "").casefold()           # D8: 「error」로 「Error」를 못 찾았다 — 화면 강조는 대소문자를 안 가리는데 서버만 가렸다
    # ★포크 때문에 자동 해석이 부모를 집을 수 있다. 자동 추종은 위험해서 철회했으므로
    #   (cwd=`/` 공유 셀이 남의 세션을 문다) 대신 그 셀 폴더의 세션 목록을 함께 주고 고르게 한다.
    try:
        import glob as _g2
        base = _g2.glob(os.path.join(_PROJDIR, "*", (sid or "x") + ".jsonl"))
        d = os.path.dirname(base[0]) if base else ""
        if d:
            cand = []
            for f in _g2.glob(os.path.join(d, "*.jsonl")):
                z = os.path.getsize(f)
                if z < 20000: continue                      # 빈 세션 제외
                cand.append({"sid": os.path.basename(f)[:-6][:8], "full": os.path.basename(f)[:-6],
                             "mb": round(z / 1e6, 1), "last": (_last_rec_ts(f) or "")[:16],
                             "mt": int(os.path.getmtime(f))})
            cand.sort(key=lambda x: x["mt"], reverse=True)
            out["sessions"] = cand[:10]
    except Exception: pass
    if not sid: out["err"] = "이 셀의 세션을 못 찾았어요"; return out
    import glob as _g
    hit = _g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
    if not hit: out["err"] = "기록 파일이 없어요 (%s)" % sid[:8]; return out
    p = hit[0]
    try:
        sz = os.path.getsize(p); out["mb"] = round(sz / 1e6, 1); out["fsz"] = sz
        # 검색이면 넓게 한 번, 아니면 **작은 줄만** 모은 꼬리(그림 줄은 건너뛴다 · 한 번 읽은 곳은 기억) — 어느 쪽이든 상한을 둬 메모리를 지킨다
        if q:
            win_b = 40000000
            with open(p, "rb") as f:
                f.seek(max(0, sz - win_b)); buf = f.read().decode("utf-8", "replace")
            _lines = buf.split(chr(10))[1:]
            out["partial"] = 1 if sz > win_b else 0   # D7: 파일 앞부분을 못 읽었으면 그렇다고 말한다(「이전 대화 더」·검색이 전체인 척하지 않게)
        elif _old:                                                     # 📜 앞 대화 묶음 — 첫 묶음은 파일 끝부터 지금 창 + 6MB · 다음부턴 pg 앞 6MB(+ 뒤 1MB 짝 잇기)
            if _pgv is not None and _pgv > sz: out["err"] = "기록 파일이 바뀌었어요"; return out
            _lb, _top = _rec_range_lines(p, sz if _pgv is None else _pgv, 6000000 * (max(1, (lim + 149) // 150) + 1) if _pgv is None else 6000000, 0 if _pgv is None else 1000000)
            _lines = [l.decode("utf-8", "replace") for l in _lb]
            out["partial"] = 1 if _top > 0 else 0; out["pg"] = _top; out["older"] = 1
        else:
            _lb, _top = _rec_tail_lines(p, sz, 6000000 * max(1, (lim + 149) // 150))   # 「이전 대화 더」 한 번마다 6MB 치 대화를 더
            _lines = [l.decode("utf-8", "replace") for l in _lb]
            out["partial"] = 0 if _top == 0 else 1
        rows = []
        _dequeued = set()          # 대기열에서 꺼내진 말(=내가 읽은 말)
        _pend = []                 # D4: 아직 「대기 중」인 행 번호(넣은 순서) — dequeue 는 내용이 없어 순서로 짝을 짓는다
        _qlast = None
        _first = ""               # D7: 읽은 범위의 첫 시각
        _tn_seen = set()           # 🔔 같은 작업 알림이 대기열·메시지로 두 번 온다 — task-id 로 한 번만
        _cb = None                 # 압축 구분선 정보(다음 compact 행에 붙인다)
        _cmd_i = None              # 🔔 바로 앞 기록이 /명령이면 그 행 번호 — 결과는 거기에만 붙인다(M3: 행 끝을 보면 엉뚱한 명령에 붙었다)
        _rp = None                 # 🧮 코드 모드: 마지막 「REPL」 도구 칸 — 그 코드가 부른 도구를 이 칸에 접어 넣는다(아래 tool_use)
        _meta_txt = set()          # M1: 사람이 안 쓴 정식 메시지(isMeta)의 글 — 같은 글의 대기열 사본을 「나」로 그리지 않게
        try: _dead = _rec_dead(_lines)
        except Exception: _dead = set()
        for _li, ln in enumerate(_lines):
            if '"role"' not in ln and '"queue-operation"' not in ln and '"subtype"' not in ln and '"queued_command"' not in ln and '"hook_system_message"' not in ln: continue
            try: o = json.loads(ln)
            except Exception: continue
            if not isinstance(o, dict): continue          # L1: 이상한 줄 하나가 대화 보기 전체를 오류로 만들지 않게
            if not _first: _first = o.get("timestamp") or ""
            # ↩︎ 버려진 대화: 말풍선·알림 줄을 만드는 기록(user·assistant·system·대기열에 넣기)만 건너뛴다.
            #   첨부(queued_command)·대기열 꺼냄(remove·popAll)은 그대로 읽는다 — 앞에서 넣은 글의 「대기 중」 표시를 풀어야 한다.
            if _li in _dead and (o.get("type") in ("user", "assistant", "system") or (o.get("type") == "queue-operation" and o.get("operation") == "enqueue")): continue
            if o.get("type") == "attachment":
                _at = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
                if _at.get("type") == "queued_command" and isinstance(_at.get("prompt"), str):
                    _ap = _qkey(_at["prompt"])   # 다른 셀 말은 본문으로(_qkey 주석 — 넣을 때만 hop-chain 이 붙는다)
                    for _i in _pend:        # 🎯 도구 결과에 실려 전달됐다 — 글자까지 같은 것 하나를 푼다(dequeue 짝이 밀리지 않게 대기 줄에서도 뺀다)
                        if rows[_i].get("_qk", rows[_i].get("_raw", rows[_i].get("x"))) == _ap: rows[_i]["_done"] = 1; rows[_i]["_ins"] = 1; rows[_i]["_anc"] = len(rows); _pend.remove(_i); break
                elif _at.get("type") == "hook_system_message" and _at.get("hookEvent") == "UserPromptSubmit" and not ql and _li not in _dead:   # 되감기로 버린 대화의 알림은 안 그린다
                    _hm = _ANSI.sub("", str(_at.get("content") or "")).strip()
                    if _hm.startswith("🧢"): rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": _hm[:240]})
                continue
            if o.get("type") == "system":
                _st = o.get("subtype")
                if _st == "turn_duration":
                    pass
                elif _st == "away_summary" and not ql:
                    _aw = re.sub(r"\s*\(disable recaps in /config\)\s*$", "", str(o.get("content") or "")).strip()
                    if _aw: rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "away", "x": _aw[:1200]})
                # 🔔 알림 줄 — 한도에 걸려 기다리는 중 같은 앱 알림(지금까지 대화 보기엔 안 보였다)
                elif _st == "informational":
                    _in = _ANSI.sub("", str(o.get("content") or "")).strip()
                    if _in.startswith("UserPromptSubmit operation blocked by hook"):
                        _bt = _ts_ms(o.get("timestamp")); _bk = None
                        _fp = re.search(r"막은 글: 「(.+?)」", _in)
                        _sq = lambda _s: re.sub(r"\s+", " ", str(_s or "")).strip()
                        if _fp and _sq(_fp.group(1)):
                            for _i in reversed(_pend):
                                if any(_sq(_fp.group(1)) in _sq(_v) for _v in (rows[_i].get("_raw"), rows[_i].get("x")) if _v): _bk = _i; break   # 📋 원문(_raw · 태그 그대로)과 화면 글(x · 태그 벗김) 둘 다 — 붙여넣기는 단서가 어느 꼴로 와도 짝
                        if _bk is None and _qlast and _qlast[2] and _bt and 0 <= _qlast[2] - _qlast[0] <= 3000 and 0 <= _bt - _qlast[2] <= 3000 and _qlast[1] in _pend:
                            _bk = _qlast[1]
                        if _bk is not None:
                            rows[_bk]["_done"] = 1; rows[_bk]["_anc"] = len(rows); _pend.remove(_bk)
                        _qlast = None
                        _why = _in.split(":", 1)[1].strip() if ":" in _in else _in
                        if not ql: rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": "⛔ 막혀 안 들어감 · " + _why[:200]})
                    elif _in and not ql: rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": "⏸ " + _in[:200]})
                elif _st == "compact_boundary":     # 압축 구분선에 걸린 시간·수동/자동을 붙인다
                    _cmeta = o.get("compactMetadata") if isinstance(o.get("compactMetadata"), dict) else {}
                    try: _cdur = int(float(_cmeta.get("durationMs") or 0))
                    except Exception: _cdur = 0
                    _cb = {"dur": _cdur, "trig": str(_cmeta.get("trigger") or "")[:10]}
                # M4: 새 기록 형식 — /명령과 그 결과가 user 메시지가 아니라 system(local_command)으로도 온다(/model 의 46%)
                elif _st == "local_command":
                    _lc = str(o.get("content") or "")
                    if "<command-name>" in _lc:
                        _ct = _cmd_text(_lc); _cmd_i = None
                        if _ct:
                            for _i in _pend:
                                if rows[_i].get("r") == "user" and rows[_i].get("x", "") == _ct: rows[_i]["_done"] = 1; rows[_i]["_anc"] = len(rows); _pend.remove(_i); break
                        if _ct and not (ql and ql not in _ct.casefold()):
                            rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "user", "x": _ct}); _cmd_i = len(rows) - 1
                    elif "<local-command-stdout>" in _lc:
                        _so = _cmd_out(_lc)
                        if _cmd_i is not None and _so and not ql:
                            rows[_cmd_i]["r"] = "sys"; rows[_cmd_i]["x"] = "⚙️ " + rows[_cmd_i]["x"] + " → " + _so
                        _cmd_i = None
                continue
            if o.get("type") == "queue-operation":
                _qt = o.get("content").strip() if isinstance(o.get("content"), str) else ""
                _op = o.get("operation")
                if _op == "enqueue": _qlast = [_ts_ms(o.get("timestamp")), len(rows), None]   # ⛔ 이 넣음이 대기 행을 만들면 그 번호가 len(rows) 다
                elif _op == "dequeue" and _qlast and _qlast[2] is None: _qlast[2] = _ts_ms(o.get("timestamp"))
                if _op == "remove":
                    if _qt:
                        _qk = _qkey(_qt); _dequeued.add(_qk)
                        for _i in _pend:
                            if rows[_i].get("_qk", rows[_i].get("_raw", rows[_i].get("x"))) == _qk: rows[_i]["_done"] = 1; rows[_i]["_ins"] = 1; rows[_i]["_anc"] = len(rows); _pend.remove(_i); break
                    continue
                if _op == "dequeue":
                    continue
                if _op in ("popAll", "popOne"):
                    if _qt:
                        _qk = _qkey(_qt)
                        for _i in _pend:
                            if rows[_i].get("_qk", rows[_i].get("_raw", rows[_i].get("x"))) == _qk: rows[_i]["_gone"] = 1; _pend.remove(_i); break
                    continue
                if _op == "enqueue" and _qt.startswith("<task-notification>"):
                    if not ql:
                        _tid, _tx = _task_note(_qt); _tk = _tid or _tx        # L6: task-id 가 없으면 글로 가린다(서로 다른 알림이 하나로 합쳐졌다)
                        if _tk not in _tn_seen: _tn_seen.add(_tk); rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": _tx})
                    continue
                if _op == "enqueue":
                    # M5: 작업 중에 도착한 다른 셀 말은 대기열로만 남는 일이 많다(실측: 정식 메시지 없이 첨부로만 12/22) — 따로 그린다
                    _pm = _PEER_MSG.search(_qt) if _qt.startswith("<cross-session-message") else None
                    if _pm:
                        _pb = _pm.group(2).strip(); _pf = _peer_from(_pm.group(1))
                        if _pb and not (ql and ql not in _pb.casefold()):
                            rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "peer", "x": _pb[:8000], "mid": 1, "_raw": _qt[:8000], "_qk": _qkey(_qt)})
                            if _pf: rows[-1]["from"] = _pf
                            _pend.append(len(rows) - 1)
                        continue
                    # D3: 백그라운드 작업 알림(`<task-notification>`)이 XML 원문 그대로 「나」 말풍선으로 떴다 — 메시지 경로와 같은 필터
                    _qv = _SYSREM.sub("", _qt).strip() if "<system-reminder>" in _qt else _qt
                    _qv, _qh = _unpaste(_qv)
                    if _qv and (_qh or not _qv.startswith("<")) and not (ql and ql not in _qv.casefold()):
                        rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "user", "x": _qv[:8000], "mid": 1, "_qk": _qkey(_qt)})
                        if _qv != _qt: rows[-1]["_raw"] = _qt[:8000]
                        _pend.append(len(rows) - 1)
                continue
            if o.get("type") not in ("user", "assistant"): continue
            m = o.get("message") if isinstance(o.get("message"), dict) else {}
            role = m.get("role")
            if role not in ("user", "assistant"): continue
            if role == "user" and o.get("isMeta"):
                _og = o.get("origin") if isinstance(o.get("origin"), dict) else {}
                if _og.get("kind") == "auto-continuation" and not ql:
                    rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": "⏯ 한도가 풀려 자동으로 이어갔어요"})
                if _og.get("kind") != "peer":
                    _mc = m.get("content")      # M1: 같은 글이 먼저 대기열로 들어와 「나」 말풍선이 됐다(자동 이어가기 25건 전부 글자까지 같다)
                    _mt = _mc if isinstance(_mc, str) else ("".join(b["text"] for b in _mc if isinstance(b, dict) and isinstance(b.get("text"), str)) if isinstance(_mc, list) else "")
                    if _mt.strip(): _meta_txt.add(_mt.strip()[:8000]); _meta_txt.add(_unpaste(_mt)[0].strip()[:8000])   # 📋 대기열 사본은 태그를 벗긴 글이라 그 꼴로도
                    continue
                role = "peer"
            _pc = _cmd_i; _cmd_i = None     # M3: 결과는 **바로 앞 기록**이 명령일 때만 붙인다
            c = m.get("content"); txt = ""; tools = []; _ask = 0; _said = isinstance(c, str)
            if role != "assistant" and not (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)): _rp = None
            _tur = o.get("toolUseResult")
            if role == "user" and isinstance(c, list) and isinstance(_tur, dict) and isinstance(_tur.get("answers"), dict) and isinstance(_tur.get("questions"), list) \
                    and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
                _at = _ask_answer(_tur)
                if _at and not (ql and ql not in _at.casefold()):
                    rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "user", "x": _at[:8000], "ans": 1})
                if not any(isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].strip() for b in c): continue
            if isinstance(c, str): txt = c
            elif isinstance(c, list):
                for b in c:
                    if not isinstance(b, dict): continue
                    if b.get("type") == "text" and isinstance(b.get("text"), str): txt += b["text"]; _said = True
                    elif b.get("type") == "thinking" and isinstance(b.get("thinking"), str) and b["thinking"].strip():
                        txt += ("\n\n" if txt.strip() else "") + b["thinking"].strip()[:2000] + "\n\n"   # 뒤에 글이 오면 문단을 가른다(끝 공백은 아래 strip)
                    elif b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion" and isinstance(b.get("input"), dict):
                        _qs = b["input"].get("questions") if isinstance(b["input"].get("questions"), list) else []
                        _qb = []
                        for _q in _qs[:4]:
                            if not isinstance(_q, dict): continue
                            _ql = ["❓ " + str(_q.get("question") or "").strip()[:1500] + (" (여러 개 고를 수 있어요)" if _q.get("multiSelect") else "")]
                            for _op in (_q.get("options") if isinstance(_q.get("options"), list) else [])[:6]:
                                if not isinstance(_op, dict): continue
                                _lb = str(_op.get("label") or "").strip()[:200]; _ds = str(_op.get("description") or "").strip()[:600]
                                if _lb: _ql.append("- **" + _lb + "**" + ((" · " + _ds) if _ds else ""))
                            _qb.append("\n".join(_ql))
                        if _qb: txt += ("\n\n" if txt.strip() else "") + "\n\n".join(_qb); _ask = 1
                    elif b.get("type") == "tool_use":
                        _in = b.get("input") if isinstance(b.get("input"), dict) else {}
                        _d = _in.get("description") or _in.get("file_path") or _in.get("path") or _in.get("pattern") or _in.get("url") or ""
                        _nm = str(b.get("name", "?"))[:24]
                        if _rp is not None and (o.get("isVirtual") or str(b.get("id") or "").startswith("repl_")):
                            _k2 = _rp.setdefault("k", {}); _k2[_nm] = _k2.get(_nm, 0) + 1
                            if _nm in ("Edit", "Write") and _d:
                                _bn = os.path.basename(str(_d))[:60]; _fl = _rp.setdefault("f", [])
                                if _bn and _bn not in _fl and len(_fl) < 6: _fl.append(_bn)
                            continue
                        tools.append({"n": _nm, "d": str(_d)[:120]})
                        if _nm == "REPL": _rp = tools[-1]
            txt = txt.strip()
            if "<system-reminder>" in txt: txt = _SYSREM.sub("", txt).strip()    # L15: 주입 블록만 잘라 내고 나머지 말은 살린다
            if not txt and not tools: continue
            # 🔔 API 오류(한도·인증 만료 등)는 Claude 가 한 말이 아니다 — 말풍선 대신 알림 줄
            if role == "assistant" and o.get("isApiErrorMessage"):
                _et = "대화가 꽉 차서 여기서 멈췄어요" if txt.lower().startswith("prompt is too long") else _ANSI.sub("", txt)[:200]   # 🧱
                if txt and not ql: rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": "⛔ " + _et})
                continue
            if role == "user" and txt.startswith("<task-notification>"):
                if not ql:
                    _tid, _tx = _task_note(txt); _tk = _tid or _tx
                    if _tk not in _tn_seen: _tn_seen.add(_tk); rows.append({"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": "sys", "x": _tx})
                continue
            # 🔔 /명령 결과(`Set model to Opus 5.5` 등)는 바로 앞의 명령 줄에 붙여 알림 줄 하나로
            if role == "user" and txt.startswith("<local-command-stdout>"):
                _so = _cmd_out(txt)
                if _pc is not None and _so and not ql:      # 검색 중엔 붙이지 않는다(검색 결과엔 알림 줄이 안 섞인다)
                    rows[_pc]["r"] = "sys"; rows[_pc]["x"] = "⚙️ " + rows[_pc]["x"] + " → " + _so
                continue
            _from = ""; _iscmd = False; _pasted = False
            if role == "user":                                  # 📋 붙여넣은 글 — 태그만 벗기고, 맨 앞이 붙여넣기면 아래 「<」 규칙 · 명령 꼴 판정에서 뺀다
                _up, _pasted = _unpaste(txt)
                if _up != txt:
                    if not _up: continue
                    txt = _up
            if role == "peer":
                _pm = _PEER_MSG.search(txt)
                if _pm: _from, txt = _peer_from(_pm.group(1)), _pm.group(2).strip()
            if role == "user" and not _pasted and txt.startswith("<command-") and "<command-name>" in txt[:400]:
                _ct = _cmd_text(txt)
                if _ct: txt = _ct; _iscmd = True
            if role == "user" and not _pasted and txt.startswith("<bash-input>") and _pend:
                _bi = re.sub(r"</?bash-input>", "", txt).strip()
                for _i in _pend:
                    if rows[_i].get("r") == "user" and rows[_i].get("_raw", rows[_i].get("x")) == _bi: rows[_i]["_done"] = 1; rows[_i]["_anc"] = len(rows); _pend.remove(_i); break
            if txt.startswith("<") and not _pasted:
                _og = o.get("origin") if isinstance(o.get("origin"), dict) else {}
                if _SYS_TAG.match(txt) or _og.get("kind") != "human": continue
            if _IMGNOTE.match(txt) and not _pasted: continue
            if o.get("isCompactSummary"): role = "compact"      # 압축 경계를 화면에 표시해준다
            if ql and ql not in txt.casefold(): continue
            _row = {"t": _loc_ts(o.get("timestamp")), "tm": _ts_ms(o.get("timestamp")), "r": role, "x": txt[:8000]}
            if role == "compact" and _cb:
                if _cb.get("dur"): _row["dur"] = _cb["dur"]
                if _cb.get("trig"): _row["trig"] = _cb["trig"]
                _cb = None
            if len(txt) > 8000: _row["cut"] = len(txt)                                   # 잘렸으면 원래 길이를 알려 화면이 표시하게
            if tools: _row["tools"] = tools
            if _ask and role == "assistant": _row["ask"] = 1
            if role == "assistant" and _said and m.get("stop_reason") == "end_turn": _row["end"] = 1
            if _from: _row["from"] = _from
            if role in ("user", "peer") and _pend:
                _hit = False
                for _i in _pend:
                    _pq = rows[_i]
                    if _pq.get("r") != role: continue
                    _pt = _pq.get("x", "")
                    if (_pt == txt) if (role == "peer" or len(_pt) < 8 or _iscmd) else (_pt in txt): _pq["_done"] = 1; _pq["_anc"] = len(rows); _pend.remove(_i); _hit = True; break
                if not _hit and role == "user" and not _iscmd and not (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c)):
                    for _i in _pend:
                        if rows[_i].get("r") == "user" and rows[_i].get("x", "").startswith("/") and "_dm" not in rows[_i]: rows[_i]["_dm"] = _ts_ms(o.get("timestamp")) or 0
            rows.append(_row)
            if _iscmd: _cmd_i = len(rows) - 1      # 뒤에 결과(<local-command-stdout>)가 오면 알림 줄로 바뀐다
        _seen_user = [(_j, _r.get("x", "")) for _j, _r in enumerate(rows) if _r.get("r") == "user" and not _r.get("mid")]
        _seen_peer = [(_j, _r.get("x", "")) for _j, _r in enumerate(rows) if _r.get("r") == "peer" and not _r.get("mid")]
        def _already(_k, _t):
            for _j, _u in _seen_user:
                if _j > _k and ((_t == _u) if len(_t) < 8 else (_t in _u)): return True
            return False
        _keep = []; _still = set(_pend)                        # 끝까지 짝을 못 찾은 줄 = 아직 대기 중
        _moved = {}; _tail = []                                # 전달된 자리(원래 행 번호 → 그 뒤에 넣을 행) · 끝까지 대기 중인 행
        import time as _t3
        _now_ms = int(_t3.time() * 1000)                       # 👻 위 「기록 없이 사라진 /명령」 — 사람 직접 말 뒤 10분(600초)
        for _k, _r in enumerate(rows):
            if _k - 1 in _moved: _keep.extend(_moved.pop(_k - 1))
            if _r.get("_gone"): continue                          # H1: ↑ 로 되돌린 말 — 전달되지 않았다
            if _r.get("mid"):
                if _r.get("r") == "peer":
                    if any(_j > _k and _u == _r.get("x", "") for _j, _u in _seen_peer): continue      # M5: 정식 메시지(isMeta peer)로도 나왔다
                elif _already(_k, _r.get("x", "")) or _r.get("x", "") in _meta_txt: continue   # 정식 메시지로도 나온다 = 진짜 중복 · M1 시스템이 넣은 글
                if _r.get("_done") or (_k not in _still and _r.get("_qk", _r.get("_raw", _r.get("x", ""))) in _dequeued):
                    _r.pop("mid", None)
                    if _r.get("_ins"): _r["ins"] = 1
                elif _r.get("r") == "user" and _r.get("_dm") and _now_ms - _r["_dm"] > 600000:
                    _r.pop("mid", None)                           # 👻 기록 없이 사라진 /명령 — 넣은 자리에 평범한 말로 남긴다(전달 표시 없음)
            _r.pop("_done", None); _r.pop("_raw", None); _r.pop("_ins", None); _r.pop("_qk", None); _r.pop("_dm", None); _a = _r.pop("_anc", None)
            if _r.get("mid"): _tail.append(_r)                    # 아직 대기 중 — 맨 아래로
            elif _a is not None and _a - 1 > _k: _moved.setdefault(_a - 1, []).append(_r)   # 나중에 전달됐다 — 그 자리로
            else: _keep.append(_r)
        for _a in sorted(_moved): _keep.extend(_moved[_a])
        rows = _keep + _tail
        _rrf = globals().get("_relay_rows"); _rmf = globals().get("_relay_merge")
        if _rrf and _rmf:                                  # codex 가 맡았던 동안을 이어 붙인다(_relay_rows · 읽을 때만)
            try:
                _xr = _rrf(sid)
                if ql: _xr = [x for x in _xr if ql in str(x.get("x") or "").casefold()]
                if _old:                                       # 📜 앞 묶음엔 그 묶음 시각 안의 codex 줄만(묶음마다 겹쳐 나오지 않게)
                    _lo = 0 if not out.get("partial") else min([r.get("tm") or 0 for r in rows if r.get("tm")] or [0])
                    _xr = [x for x in _xr if _lo <= (x.get("tm") or 0) <= _old]
                if _xr: rows = _rmf(rows, _xr)
            except Exception: pass
        if _first: out["from"] = _loc_ts(_first)
        if _old:                                           # 📜 경계 시각까지(같은 시각은 넣고 겹침은 허브가 거른다) · 그 뒤 줄은 뺀다 · 앞 묶음에 「대기 중」은 없다
            _cut = next((i for i, r in enumerate(rows) if (r.get("tm") or 0) > _old), len(rows))
            rows = rows[:_cut]
            for r in rows: r.pop("mid", None)
            out["rows"] = rows[-5000:]; out["total"] = len(rows)
            return out
        out["rows"] = rows[-lim:]
        out["total"] = len(rows)
        try:
            out["sig"] = hashlib.sha1(json.dumps(out["rows"], ensure_ascii=False,
                                                 sort_keys=True).encode("utf-8")).hexdigest()[:16]
            if _rk and not out.get("err"):
                import time as _t1
                _REC_OUT[sid] = (_rk, _t1.time(), dict(out)); _REC_OUT.move_to_end(sid)
                while len(_REC_OUT) > 40: _REC_OUT.popitem(last=False)
            if sig and sig == out["sig"]:
                return {"same": 1, "sig": out["sig"], "sid": out["sid"], "total": out["total"]}
        except Exception:
            pass
    except Exception as e:
        out["err"] = "%s: %s" % (type(e).__name__, str(e)[:80])
    return out

def _relay_recs(sid):
    """sid 를 맡았던 이어받기 기록들(시작 순) — 없거나 못 읽으면 []."""
    if not sid: return []
    try:
        lst = json.load(open(os.path.join(os.path.dirname(JOBS), "webterm-codex-relay.json"), encoding="utf-8"))
    except Exception: return []
    out = [r for r in (lst if isinstance(lst, list) else []) if isinstance(r, dict) and r.get("sid") and str(r["sid"]) == sid and r.get("dir")]
    return sorted(out, key=lambda r: float(r.get("at") or 0))
def _relay_stamp(sid):
    """바뀜 표시 — 기록 상태 · events.jsonl 크기 · 시각(캐시 열쇠 · 기다렸다 받기가 codex 가 쓴 것을 알아보게)."""
    st = []
    for r in _relay_recs(sid):
        try: fs = os.stat(os.path.join(str(r["dir"]), "events.jsonl")); z = (fs.st_size, fs.st_mtime_ns)
        except Exception: z = (0, 0)
        st.append((str(r.get("id") or ""), str(r.get("st") or ""), r.get("back_t") or 0) + z)
    return tuple(st)
def _relay_rows(sid):
    import datetime as _dt
    def iso(ts): return _dt.datetime.fromtimestamp(float(ts), _dt.timezone.utc).isoformat()
    def hm(ts): return _dt.datetime.fromtimestamp(float(ts)).strftime("%H:%M")
    def row(ts, r, x, **k):
        d = {"t": _loc_ts(iso(ts)), "tm": int(float(ts) * 1000), "r": r, "x": x}; d.update(k); return d
    def short(c):
        c = " ".join(str(x) for x in c) if isinstance(c, list) else str(c or "")
        m = re.match(r'^/bin/(?:zsh|bash|sh) -l?c "(.*)"$', c, re.S)
        if m: c = m.group(1).replace('\\"', '"')
        c = c.replace("\n", " ⏎ ")
        return c if len(c) <= 160 else c[:157] + "…"
    out = []
    for r in _relay_recs(sid):
        at = float(r.get("at") or 0); fold = str(r.get("folder") or "")
        evs = []
        try:
            with open(os.path.join(str(r["dir"]), "events.jsonl"), encoding="utf-8") as f:
                for ln in f:
                    try: o = json.loads(ln)
                    except Exception: continue
                    if isinstance(o, dict): evs.append(o)
        except Exception: pass
        back = (" · Claude 한도 · %s 풀림" % hm(r["back_at"])) if r.get("back_at") else ""
        out.append(row(at, "relay", "여기부터 codex 가 맡았어요" + back, agent="codex"))
        turns = []; cur = None
        for o in evs:
            t = o.get("type")
            if t == "relay.turn": cur = {"o": o, "items": [], "end": None}; turns.append(cur)
            elif cur is not None:
                if t == "relay.end": cur["end"] = o
                else: cur["items"].append(o)
        ncmd = 0; nfile = set(); nt = 0
        for tu in turns:
            nt += 1
            t0 = float(tu["o"].get("t") or at); t1 = float((tu["end"] or {}).get("t") or 0) or time.time()
            if tu["o"].get("resume") and tu["o"].get("input"): out.append(row(t0, "user", str(tu["o"]["input"])[:8000]))
            tools = []; k_ = 0; last_err = ""
            for o in tu["items"]:
                t = o.get("type"); it = o.get("item") if isinstance(o.get("item"), dict) else {}; kk = it.get("type")
                if t == "item.completed" and kk == "command_execution":
                    ncmd += 1; ec = it.get("exit_code")
                    tools.append({"n": "명령", "d": short(it.get("command")) + ("" if ec in (0, None) else " · 종료 코드 %s" % ec)})
                elif t == "item.completed" and kk == "file_change":
                    for ch in (it.get("changes") or []):
                        p = str((ch or {}).get("path") or "")
                        if p: nfile.add(p); tools.append({"n": "고침", "d": os.path.relpath(p, fold) if fold and p.startswith(fold + os.sep) else p})
                elif t == "item.completed" and kk == "agent_message":
                    x = str(it.get("text") or "").strip()
                    if x: k_ += 1; out.append(row(t1 + k_ * 0.001, "assistant", x[:8000], agent="codex", tools=tools)); tools = []
                elif (t == "item.completed" and kk == "error") or t in ("turn.failed", "error"):
                    e = it.get("message") if kk == "error" else ((o.get("error") or {}).get("message") if isinstance(o.get("error"), dict) else o.get("message"))
                    e = str(e or "")
                    if not e or e.startswith("`--dangerously-bypass-hook-trust` is enabled") or e == last_err: continue
                    last_err = e
                    out.append(row(t1 + 0.0005, "sys", ("codex 도 한도예요 · " if re.search(r"usage limit", e, re.I) else "codex 오류 · ") + e[:200]))
            if tools: k_ += 1; out.append(row(t1 + k_ * 0.001, "assistant", "(codex 가 답 없이 이 턴을 끝냈어요)", agent="codex", tools=tools))
        if r.get("st") != "codex" and r.get("back_t"):
            out.append(row(float(r["back_t"]), "relay", "Claude 로 돌아왔어요 · codex %d턴 · 명령 %d개 · 고친 파일 %d개" % (nt, ncmd, len(nfile)), agent="claude"))
    return out
def _relay_merge(base, extra):
    """Claude 줄 차례는 그대로 두고(늦게 전달된 말을 옮긴 차례 포함) codex 줄을 시각 자리에 끼운다 — 시각(tm)이 없는 줄은 기준으로 안 쓴다."""
    extra = sorted(extra, key=lambda x: x.get("tm") or 0); out = []; j = 0
    for r in base:
        tm = r.get("tm") or 0
        while tm and j < len(extra) and (extra[j].get("tm") or 0) < tm: out.append(extra[j]); j += 1
        out.append(r)
    return out + extra[j:]

_REC_WAIT = {"n": 0}; _REC_WAIT_LOCK = threading.Lock()
def _rec_wait(win, n, want, sig, secs, touch=None):
    with _REC_WAIT_LOCK:
        if _REC_WAIT["n"] >= 16: return None
        _REC_WAIT["n"] += 1
    try:
        import glob as _gw
        end = time.time() + max(1, min(25, int(secs))); p = None; st = None; nxt = 0.0
        while True:
            now = time.time()
            if now >= nxt:
                nxt = now + 3
                if touch:
                    try: touch()
                    except Exception: pass
                _sd = (want or "") or _newest_in_dir(_sid_for_win(win))
                _hp = _gw.glob(os.path.join(_PROJDIR, "*", _sd + ".jsonl")) if _sd else []
                _np = _hp[0] if _hp else None
                if _np != p: p = _np; st = None
            try:
                _fs = os.stat(p) if p else None
                s2 = (_fs.st_size, _fs.st_mtime_ns) if _fs else None
                _rsw = globals().get("_relay_stamp")
                if _rsw and _sd: s2 = (s2, _rsw(_sd))         # codex 가 쓰면 바로 다시 만든다(이어받기 줄)
            except Exception: s2 = None
            if st is None or s2 != st:                  # ★크기·시각을 **먼저** 잡고 다시 본다 — 그 사이 써진 것은 다음 비교에서 잡힌다(바뀐 게 없으면 기억으로 바로 끝난다)
                st = s2
                r = _cell_record(win, "", n, want, sig)
                if not r.get("same"): r["w"] = 1; return r
            if time.time() >= end: return {"same": 1, "sig": sig, "w": 1}
            time.sleep(0.2)
    finally:
        with _REC_WAIT_LOCK: _REC_WAIT["n"] -= 1

_SAY_MEM = {}                                   # sid → (경로, 크기, 수정 시각, {"x": 글, "ts": 초})
_SAY_OUT = {"t": 0.0, "d": {"win": {}}}
_SAY_LOCK = threading.Lock()
_SAY_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_SAY_PATH = re.compile(r"^(?:~|/)[^\s]*/[^\s]*$")
def _say_line(md, lim=90):
    """마크다운 답 → 한 줄. 제목 · 표 · 코드 · 경로만 있는 줄은 건너뛰고 첫 문장(짧으면 다음 문장까지). 쓸 줄이 없으면 제목이라도."""
    t = re.sub(r"```[\s\S]*?(?:```|$)", "\n", str(md or "")); heads, parts = [], []
    for raw in t.split("\n"):
        s = raw.strip()
        if not s or s[0] == "|" or s[0] == "<" or re.match(r"^[-*_=]{3,}$", s) or _SAY_PATH.match(s.strip("`")) or _SECRETISH.search(s): continue
        h = s[0] == "#"
        s = _SAY_LINK.sub(r"\1", s); s = re.sub(r"^(?:[#>\s]+|[-*•]\s+|\d+[.)]\s+)+", "", s); s = re.sub(r"\*\*|__|`", "", s).strip(" -·")
        if not s: continue
        (heads if h else parts).append(s)
        if len(parts) >= 4: break
    out = ""
    for s in (x for p in (parts or heads) for x in re.split(r"(?<=[.!?])\s+", p)):
        out = (out + " " + s).strip()
        if len(out) >= 16: break
    out = re.sub(r"\s+", " ", out)
    if out.endswith(".") and not out.endswith(".."): out = out[:-1]
    return out if len(out) <= lim else out[:lim - 1].rstrip() + "…"
def _say_tail(p, sz, since=0):
    """그 기록의 마지막 답(본 대화 · 글이 든 것)과 시각. 못 찾으면 None. since = 앞서 읽은 크기(그 뒤만 본다 · 걸친 줄 몫을 조금 더)."""
    for tb in ((min(sz - since + _REC_BIG, 30000000),) if 0 < since <= sz else (400000, 4000000, 30000000)):
        with open(p, "rb") as f:
            f.seek(max(0, sz - tb)); buf = f.read()
        ls = buf.split(b"\n")
        for ln in reversed(ls[1:] if sz > tb else ls):
            if len(ln) > _REC_BIG or b'"assistant"' not in ln or b'"text"' not in ln: continue
            try: o = json.loads(ln.decode("utf-8", "replace"))
            except Exception: continue
            m = o.get("message") if isinstance(o, dict) and isinstance(o.get("message"), dict) else {}
            if o.get("type") != "assistant" or m.get("role") != "assistant" or o.get("isSidechain") or str(m.get("model") or "").startswith("<"): continue
            c = m.get("content")
            x = _say_line("\n".join(b.get("text") or "" for b in c if isinstance(b, dict) and b.get("type") == "text") if isinstance(c, list) else c)
            if x: return {"x": x, "ts": int(_ts_ms(o.get("timestamp")) or 0) // 1000}
        if sz <= tb: break
    return None
def _cell_says():
    """{"win": {창 번호: {"n": 이름, "x": 한 줄, "ts": 초}}} — 4초 기억 · 한 번에 하나만 잰다(겹치면 직전 값)."""
    if time.time() - _SAY_OUT["t"] < 4 or not _SAY_LOCK.acquire(blocking=not _SAY_OUT["t"]): return _SAY_OUT["d"]
    try:
        import glob as _g
        try: lay = json.load(open(LAYOUT_F))
        except Exception: lay = []
        st = _agent_state_load().get("win"); st = st if isinstance(st, dict) else {}; win = {}; live = set()
        for w in (lay if isinstance(lay, list) else []):
            if not isinstance(w, dict): continue
            i, n = str(w.get("i") or ""), w.get("n") or ""; e = st.get(i); e = e if isinstance(e, dict) else {}
            sid = str((e.get("sid") if e.get("name") == n else "") or w.get("sid") or "")
            if not i or not re.match(r"^[0-9a-f-]{36}$", sid) or _sid_headless(sid): continue
            live.add(sid); old = _SAY_MEM.get(sid)
            try:
                p = old[0] if old and os.path.exists(old[0]) else (_g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl")) or [""])[0]
                if not p: continue
                fs = os.stat(p)
                if not old or old[:3] != (p, fs.st_size, fs.st_mtime_ns):
                    old = (p, fs.st_size, fs.st_mtime_ns, _say_tail(p, fs.st_size, old[1] if old and old[3] and old[0] == p else 0) or (old[3] if old else None)); _SAY_MEM[sid] = old
            except Exception: pass
            if old and old[3]: win[i] = dict(old[3], n=n)
        for k in [k for k in _SAY_MEM if k not in live]: _SAY_MEM.pop(k, None)
        _SAY_OUT["d"] = {"win": win}; _SAY_OUT["t"] = time.time()
        return _SAY_OUT["d"]
    finally: _SAY_LOCK.release()
