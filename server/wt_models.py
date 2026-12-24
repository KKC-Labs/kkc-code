"""셀 모델 표 묶음: 셀마다 모델 · effort · 컨텍스트 창 · 멈춤을 잰다(_cell_models).
허브의 셀 모델 칸 · /cellmodel · 에이전트 목록 · 여러 셀 바꾸기 · 자동 압축이 쓴다.
「# 📍wt_models:1」 표식은 서버에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다.
"""
import json, os, re, subprocess, threading, time
from wt_base import HOME, LAYOUT_F, SESS, SOCK, TMUX
from wt_sid import _best_win_sid, _pane_start_ts, _sid_headless, _sids_in_use

# 📍wt_models:1
_MODEL_SHORT = {"claude-opus-5": "Opus 5", "claude-opus-4-8": "Opus 4.8", "claude-sonnet-5": "Sonnet 5",
                "claude-fable-5": "Fable 5", "claude-fable-5-1": "Fable 5.1",
                "claude-haiku-4-5-20251001": "Haiku 4.5"}
_CM_CACHE = {"t": 0, "d": [], "gen": 0}   # content-match가 화면 캡처를 하므로 캐시를 넉넉히(30s) · gen = 기억을 버린 횟수(_cm_forget)
_CM_GEN_LOCK = threading.Lock()            # 「gen 올리기」와 「gen 이 그대로면 기억하기」를 한 덩어리로
def _cm_forget():
    """셀 모델 기억을 버린다(계정 일괄 바꾸기 뒤) → 다음 _cell_models 가 새로 읽는다. 서버는 t 를 직접 0 으로 두지 않고 이것을 부른다.
    gen 을 올려, 이미 바꾸기 전 상태로 읽던 _cell_models(잠금 없이 여러 요청이 동시에 돈다)가 끝나며 옛 모델 · effort 를
    5~30초 다시 기억하지 못하게 한다(반증 -25 · 팀방 _tf_forget 과 같은 꼴)."""
    with _CM_GEN_LOCK: _CM_CACHE["gen"] = _CM_CACHE.get("gen", 0) + 1; _CM_CACHE["t"] = 0
def _model_label(m):
    ""
    if m in _MODEL_SHORT: return _MODEL_SHORT[m]
    x = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", m or "")
    if x: return x.group(1).capitalize() + " " + x.group(2) + ("." + x.group(3) if x.group(3) else "")
    return (m or "?").replace("claude-", "")


_EFF_ARG = re.compile(r"(?:^|/)claude(?:\s.*)?\s--effort[ =](low|medium|high|xhigh|max)(?:\s|$)")
_MDL_ARG = re.compile(r"(?:^|/)claude(?:\s.*)?\s--model[ =](opus|sonnet|haiku|fable)(?:\s|$)")
def _pane_launch_effort(rx=_EFF_ARG):
    ""
    out = {}
    try:
        rows = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F", "#{window_index}\t#{pane_pid}"],
                              capture_output=True, text=True, timeout=6).stdout
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=8).stdout
    except Exception:
        return out
    pane = {}
    for ln in rows.splitlines():
        f = ln.split("\t")
        if len(f) == 2: pane[f[1]] = f[0]
    par, eff = {}, {}
    for ln in ps.splitlines():
        g = ln.split(None, 2)
        if len(g) < 2: continue
        par[g[0]] = g[1]
        m = rx.search(g[2]) if len(g) == 3 else None
        if m: eff[g[0]] = m.group(1)
    for pid, v in eff.items():          # claude 에서 위로 — 팬 셸(resume-cell.sh)을 만나면 그 창
        p = pid
        for _ in range(6):
            if p in pane: out[pane[p]] = v; break
            p = par.get(p)
            if not p or p == "1": break
    return out


_SWITCH_LOG = os.path.join(HOME, "Library/Logs/kkc-code/model-switch.log")

def _latest_switches():
    ""
    out = {}
    try:
        import datetime as _d
        with open(_SWITCH_LOG, encoding="utf-8", errors="replace") as f:
            for ln in f:
                try: r = json.loads(ln)
                except Exception: continue
                if r.get("event") != "PostModelSwitch" or not r.get("to_model"): continue
                sid = str(r.get("session") or "")[:8]
                try: t = _d.datetime.fromisoformat(str(r.get("ts")).replace("Z", "+00:00")).timestamp()
                except Exception: continue
                if sid and (sid not in out or t > out[sid][0]):
                    src = (r.get("source") or ((r.get("raw") or {}).get("source") if isinstance(r.get("raw"), dict) else None)) or ""
                    out[sid] = (t, r["to_model"], src)
    except Exception:
        pass
    return out

def _guard_off_wins():
    out = set()
    try:
        rows = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F",
                               "#{window_index}\t#{pane_pid}"],
                              capture_output=True, text=True, timeout=6).stdout
        snap = subprocess.run(["ps", "-axwwEo", "pid=,ppid=,command="],
                              capture_output=True, text=True, timeout=8).stdout
    except Exception:
        return out
    kids, envs = {}, {}
    for ln in snap.splitlines():
        f = ln.split(None, 2)
        if len(f) < 2: continue
        kids.setdefault(f[1], []).append(f[0]); envs[f[0]] = f[2] if len(f) > 2 else ""
    for ln in rows.splitlines():
        f = ln.split("\t")
        if len(f) < 2: continue
        widx, pp = f[0], f[1]
        for pid in [pp] + kids.get(pp, []):
            e = envs.get(pid, "")
            if "CLAUDE_CONFIG_DIR=" not in e: continue      # 그 판의 claude 프로세스만 본다
            if re.search(r"\bWEBTERM_GUARD_OFF=\S", e): out.add(str(widx))
            break
    return out

_CTXWIN = {"v": 970000, "t": 0.0}
def _ctx_win():
    ""
    now = time.time()
    if now - _CTXWIN["t"] < 60: return _CTXWIN["v"]
    v = 970000
    try:
        raw = open(os.path.join(HOME, ".kkc-code", "context-window-tokens"), encoding="utf-8").read()
        n = int("".join(c for c in raw if c.isdigit())[:9] or 0)
        if 200000 <= n <= 2000000: v = n
    except Exception: pass
    _CTXWIN["v"] = v; _CTXWIN["t"] = now
    return v
def _ctx_lim(name):
    ""
    def _num(fn, k):
        try:
            raw = open(os.path.join(HOME, ".kkc-code", fn), encoding="utf-8").read()
            return int("".join(c for c in raw if c.isdigit())[:k] or 0)
        except Exception: return 0
    win = _num("context-window-tokens", 9)
    if not (200000 <= win <= 2000000): win = 1000000   # 훅의 기본값(표시용 _ctx_win 의 970,000 과 다르다 — 문턱은 훅과 같아야 한다)
    ck = _num("context-checkpoint-tokens", 6)
    if not (3000 <= ck <= 100000): ck = 15000
    lim = win - 3 * ck
    cn = re.sub(r"-{2,}", "-", re.sub(r"[ /\[\]]", "-", str(name or ""))).strip("-")
    for fn in ([("context-warn-tokens-" + cn)] if cn else []) + ["context-warn-tokens"]:
        if os.path.isfile(os.path.join(HOME, ".kkc-code", fn)):
            m = _num(fn, 9)
            return m if m > 0 else lim      # 훅: 먼저 찾은 파일 하나만 본다(셀별 파일이 0 이면 공통 파일로 넘어가지 않는다)
    return lim


def _etime_s(t):
    """ps 의 ELAPSED(`[[DD-]HH:]MM:SS`)를 초로."""
    try:
        d = 0
        if "-" in t:
            a, t = t.split("-", 1); d = int(a)
        p = [int(x) for x in t.split(":")]
        while len(p) < 3: p.insert(0, 0)
        return d * 86400 + p[0] * 3600 + p[1] * 60 + p[2]
    except Exception:
        return 0

def _wedged_map():
    ""
    out = {}
    try:
        snap = subprocess.run(["ps", "-axo", "pid=,ppid=,stat=,etime=,command="],
                              capture_output=True, text=True, timeout=6).stdout or ""
        rows = []
        for ln in snap.splitlines():
            p = ln.split(None, 4)
            if len(p) == 5: rows.append(p)
        bypid = {}
        for pid, ppid, st, et, cmd in rows:
            if "--resume" in cmd and "claude" in cmd:
                m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", cmd)
                if m: bypid[pid] = m.group(0)
        for pid, ppid, st, et, cmd in rows:
            if "Z" in st and ppid in bypid:
                a = _etime_s(et)
                if a >= 60:
                    s = bypid[ppid]
                    if a > out.get(s, 0): out[s] = a
    except Exception:
        pass
    return out

_EFF_SET_RE = re.compile(r"<local-command-stdout>(?:\x1b\[[0-9;]*m)?(?:Set effort level to (low|medium|high|xhigh|max)\b"
                         r"|Effort '[^']{1,20}' exceeds the cap [^\n]{0,160}?; set to '(low|medium|high|xhigh|max)' instead"
                         r"|Effort level set to (auto)\b)")

_OVER_RE = re.compile(r"prompt is too long|context limit reached", re.I)   # 꽉 찬 대화의 오류 글(기록엔 앞엣것 · 화면엔 뒤엣것)
def _cm_eff_cmd(o):
    """기록 한 줄(dict)이 /effort 결과면 그 값(low·medium·high·xhigh·max · 기본으로 되돌림은 "auto"), 아니면 None."""
    if not isinstance(o, dict) or o.get("isSidechain"): return None
    t = o.get("type")
    if t == "system" and o.get("subtype") == "local_command": c = o.get("content")
    elif t == "user": c = (o.get("message") or {}).get("content")
    else: return None
    if not isinstance(c, str): return None
    m = _EFF_SET_RE.match(c[:400])
    return (m.group(1) or m.group(2) or m.group(3)) if m else None

def _iso_epoch(s):
    """기록의 ISO 시각(…Z) → epoch · 못 읽으면 0."""
    if not s: return 0
    try:
        import datetime as _dt
        return _dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0

def _cm_pick(row, t_resp, ecmd, t_ps, launch=""):
    ""
    fresh = bool(t_ps and t_resp < t_ps)                      # 다시 뜬 뒤 아직 응답이 없다
    if fresh and row.get("model"): row["carried"] = 1
    if ecmd and ecmd[0] and ecmd[0] > t_resp and ecmd[0] >= (t_ps or 0):
        row["eff_src"] = "cmd"
        if ecmd[1] == "auto": row["effort"] = ""; row["eff_unset"] = 1
        else: row["effort"] = ecmd[1]
    elif fresh and launch:
        row["effort"] = launch; row["eff_src"] = "launch"
    elif fresh:
        row["effort"] = ""; row["eff_unset"] = 1
    return row

def _fam_newest(fam, ids):
    """계열(opus · sonnet …) → 아는 모델 이름들 가운데 그 계열의 가장 높은 판. 없으면 "".
    `--model opus` 로 뜬 셀이 아직 답하기 전에 칸에 보일 이름을 고른다(별칭은 판 번호를 안 알려 준다)."""
    best = ((), "")
    for x in ids:
        m = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", str(x or ""))
        if m and m.group(1) == fam and (int(m.group(2)), int(m.group(3) or 0)) > best[0]: best = ((int(m.group(2)), int(m.group(3) or 0)), str(x).replace("[1m]", ""))
    return best[1]

def _cell_models():
    ""
    import glob as _g
    _ttl = 5 if (time.time() < _CM_CACHE.get("hot", 0) or time.time() - _CM_CACHE.get("ps_max", 0) < 120) else 30
    with _CM_GEN_LOCK: _t0, _d0, _g0 = _CM_CACHE["t"], _CM_CACHE["d"], _CM_CACHE.get("gen", 0)   # 한 번에 읽는다(따로 읽으면 그 사이 비워진 값이 섞인다)
    if time.time() - _t0 < _ttl and _d0: return _d0
    import datetime as _dt
    out = []
    _PANE_START = _pane_start_ts()
    try: _LAUNCH = _pane_launch_effort()  # 창마다 띄울 때 넘긴 --effort(다시 뜬 뒤 첫 응답 전 칩 값)
    except Exception: _LAUNCH = {}
    try: _LMODEL = _pane_launch_effort(_MDL_ARG)   # 띄울 때 넘긴 --model 계열
    except Exception: _LMODEL = {}
    try: _BUSY = _sids_in_use()          # 창마다 「다른 창이 쥔 sid」를 빼려고 한 번만 잰다
    except Exception: _BUSY = {}
    _SW = _latest_switches()
    _GOFF = _guard_off_wins()
    _WEDGED = _wedged_map()
    try:
        lay = json.load(open(LAYOUT_F))
    except Exception:
        lay = []
    _LIVEW = {}
    try:
        _lr = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        if _lr.returncode == 0: _LIVEW = dict(l.split("\t", 1) for l in (_lr.stdout or "").splitlines() if re.match(r"\d+\t", l))
    except Exception: pass
    for w in (lay if isinstance(lay, list) else []):
        if _LIVEW and _LIVEW.get(str(w.get("i"))) != str(w.get("n") or ""):
            _own = [i for i, n in _LIVEW.items() if n == str(w.get("n") or "")]
            if len(_own) != 1: continue
            w = dict(w, i=_own[0])
        sid = ""
        _wi = str(w.get("i") or "")
        try: sid = _best_win_sid(_wi, w.get("n") or "", w.get("cwd") or "", t0=_PANE_START.get(_wi) or 0,
                                 exclude={k: v for k, v in _BUSY.items() if v != _wi})
        except Exception: sid = ""
        if not sid and not _sid_headless(w.get("sid") or ""): sid = w.get("sid")   # 매칭 실패(갓 만든 셀 등)면 layout 폴백(도우미 sid 는 빼고)
        row = {"i": w.get("i"), "n": w.get("n"), "model": "", "effort": "", "short": "",
               "sid": (sid or "")[:8], "stale": 0, "ctx": 0, "ctxwin": _ctx_win(), "ctxlim": _ctx_lim(w.get("n")),
               "guard_off": 1 if str(w.get("i")) in _GOFF else 0, "over": 0,
               "wedged": (int(_WEDGED.get(sid, 0)) if sid else 0)}
        _seen_ts = ""; _ecmd = None
        if sid:
            hit = _g.glob(os.path.join(HOME, ".claude", "projects", "*", sid + ".jsonl"))
            if hit:
                try:
                    sz = os.path.getsize(hit[0])
                    for _tb in (400000, 4000000):
                        with open(hit[0], "rb") as f:
                            f.seek(max(0, sz - _tb)); tail = f.read().decode("utf-8", "replace")
                        _ctx = 0; _post = None; _cfirst = False
                        for ln in reversed(tail.split(chr(10))):
                            # ⚙️ 마지막 응답보다 새 /effort 결과(뒤에서부터 읽으므로 응답을 만나기 전에 나온 것이 그것이다).
                            #   응답보다 옛 것은 볼 필요가 없다 — 그 뒤 응답이 이미 그 값으로 답했다.
                            if _ecmd is None and not _seen_ts and "local-command-stdout" in ln and "ffort" in ln:
                                try:
                                    _eo = json.loads(ln); _ev = _cm_eff_cmd(_eo)
                                    if _ev: _ecmd = (_iso_epoch(_eo.get("timestamp")), _ev)
                                except Exception: pass
                            # ★압축 경계를 먼저 본다 — 압축 직후엔 마지막 assistant 의 usage 가
                            #   **압축 이전** 값이라 방금 비운 셀을 94% 로 보여준다. postTokens 가 그 직후의 실값이다.
                            # ★두 문자열을 **둘 다** 요구한다 — `"compactMetadata"` 하나만 보면 그 문자열을
                            #   화면·도구 결과로 출력한 줄에도 걸린다(셀 화면을 캡처해 다루는 이 셀이 실제로 그렇다).
                            if _post is None and '"postTokens"' in ln and '"compactMetadata"' in ln:
                                try:
                                    _cm = json.loads(ln).get("compactMetadata") or {}
                                    _post = int(_cm.get("postTokens") or 0) or None
                                    if _post and not _ctx: _cfirst = True
                                except Exception: pass
                            if '"assistant"' not in ln: continue
                            try: o = json.loads(ln)
                            except Exception: continue
                            m = o.get("message") or {}
                            # ★type 도 본다 — 새 판(2.1.29x~)의 요청 기록(type=api-request-blob)도 role=assistant 를 품는다(시각·모델 없음).
                            if o.get("type") != "assistant" or m.get("role") != "assistant": continue
                            _mo = m.get("model") or ""
                            if _mo.startswith("<"):
                                if not row["over"] and not _seen_ts and _post is None and o.get("isApiErrorMessage") and not o.get("isSidechain") and _OVER_RE.search(json.dumps(m.get("content"), ensure_ascii=False)):
                                    row["over"] = int(_iso_epoch(o.get("timestamp")) or 0)
                                continue
                            # ★하위 에이전트(isSidechain) 응답은 그 에이전트의 모델·effort 다 — 이 셀 값이 아니다(옛 판은 본 기록에 섞여 남았다).
                            if o.get("isSidechain"): continue
                            # ★컨텍스트 토큰은 **메인 루프 레코드에서만** 센다 — 서브에이전트(isSidechain)의
                            #   usage 는 그 에이전트의 컨텍스트지 이 셀 것이 아니다(ctxtokens.py 와 같은 근거).
                            #   input+cache_read+cache_creation 합이 그 요청에 실려간 컨텍스트 전체다.
                            if not _ctx and not o.get("isSidechain"):
                                _u = m.get("usage") or {}
                                if "input_tokens" in _u:
                                    _t = (int(_u.get("input_tokens") or 0)
                                          + int(_u.get("cache_read_input_tokens") or 0)
                                          + int(_u.get("cache_creation_input_tokens") or 0))
                                    if _t > 0: _ctx = _t
                            if not row["model"]:  row["model"]  = _mo
                            if not row["effort"]: row["effort"] = o.get("effort") or ""
                            if not _seen_ts:      _seen_ts      = o.get("timestamp") or ""
                            if row["model"] and row["effort"] and _ctx: break
                        if _ctx or _post or sz <= _tb: break
                    row["ctx"] = (_post if (_cfirst and _post) else _ctx) or 0
                except Exception: pass
        try: _cm_pick(row, _iso_epoch(_seen_ts), _ecmd, _PANE_START.get(str(row["i"])) or 0, _LAUNCH.get(str(row["i"])) or "")
        except Exception: pass
        _lm = _LMODEL.get(str(row["i"])) or ""
        if _lm and (row.get("carried") or not row["model"]):
            _nm = _fam_newest(_lm, [v[1] for v in _SW.values()] + [r["model"] for r in out] + [row["model"]])
            if _nm: row["model"] = _nm; row["launched"] = 1
        # ★전환 기록이 마지막 응답보다 새로우면 그 모델을 보여준다(응답이 아직 없어도). 훅이 남긴 값이라
        #   '지금 세션 설정'에 가장 가깝다. effort 는 전환 기록에 없으므로 건드리지 않는다.
        _sw = _SW.get((sid or "")[:8])
        if _sw:
            try:
                _last = _dt.datetime.fromisoformat(str(_seen_ts).replace("Z", "+00:00")).timestamp() if _seen_ts else 0
                _ps = _PANE_START.get(str(row["i"])) or 0
                if _sw[0] > _last and _sw[0] >= _ps:          # 응답보다 새롭고, 재시작 이전 기록도 아님
                    row["model"] = _sw[1]; row["switched"] = 1; row["stale"] = 0; row.pop("carried", None); row.pop("launched", None)
                    if _sw[2] and _sw[2] != "command": row["auto_switched"] = 1   # 안전장치 강등 등 자동 전환 표시
            except Exception: pass
        row["short"] = _model_label(row["model"]) if row["model"] else ""
        out.append(row)
    with _CM_GEN_LOCK:                     # 읽는 사이 누가 기억을 버렸으면(gen 이 바뀜) 이 값은 그 전 상태다 — 돌려주기만 하고 기억하지 않는다
        if _CM_CACHE.get("gen", 0) == _g0: _CM_CACHE["t"] = time.time(); _CM_CACHE["d"] = out
    try: _CM_CACHE["ps_max"] = max(list(_PANE_START.values()) or [0])   # 갓 다시 뜬 창이 있으면 2분 동안 5초만 기억(위 _ttl)
    except Exception: pass
    return out
