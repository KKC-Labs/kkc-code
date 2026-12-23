"""사용량 조회 묶음: 계정마다 주간 · 5시간 사용량을 모은다.
파일 값(cachedUsageUtilization) · 화면 읽기(/usage 패널) · 둘 중 더 신선한 값(_usage_all → 허브 /usage-all) · 다시 로그인 표시 · 기록 기반 토큰 집계(_usage).
「# 📍wt_usage:N」 표식은 서버에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다.
문자열로 찾는 장치(_prof_grants · _profile_org · _acct_add_sweep · _grants_forget)는 이 모듈 전역에서 찾는다(아래에서 wt_acct 로부터 불러 둔다 · 빼면 조용히 꺼진다).
"""
import glob, hashlib, json, os, re, subprocess, threading, time
from wt_base import CLAUDE, HOME, TMUX
from wt_acct import (_SCRAPE_LOCK, _SECURITY, _acct_add_sweep, _acct_valid, _archived_labels, _grants_forget, _prof_grants, _prof_has_oauth,
                     _profile_email, _profile_org, _profile_uuid)
from wt_cell import _prof_cap_state

# 📍wt_usage:1
_USAGE_INC = {}   # path -> {"m": mtime, "s": size, "ev": [(t,in,out,cache), ...]} — 파일별 파싱 결과 증분 캐시(무캐시 풀스캔=요청당 ~1GB 읽기였음)
_USAGE_RES = {"t": 0.0, "data": None}
def _usage():
    """Token usage from ~/.claude/projects transcripts: last 5h (sub window) / 24h / 7d. 증분 캐시 + mtime 내림차순(데드라인 히트 시 최신부터)."""
    import glob, datetime
    now = time.time()
    if _USAGE_RES["data"] is not None and now - _USAGE_RES["t"] < 60:
        return _USAGE_RES["data"]
    cut = {"h5": now-5*3600, "d1": now-86400, "d7": now-7*86400}
    b = {k: {"in":0,"out":0,"cache":0,"msgs":0} for k in cut}; oldest5h = now
    def ep(ts):
        try: return datetime.datetime.fromisoformat(str(ts).replace("Z","+00:00")).timestamp()
        except Exception: return 0
    proj = os.path.join(HOME, ".claude", "projects")
    try:
        files = [f for f in glob.glob(os.path.join(proj, "*", "*.jsonl")) if os.path.getmtime(f) > cut["d7"]]
        files.sort(key=lambda f: os.path.getmtime(f), reverse=True)   # 데드라인에 걸려도 최신 파일부터 집계
    except Exception: files = []
    deadline = time.time() + 6.0
    truncated = 0
    fset = set(files)
    for k in list(_USAGE_INC.keys()):
        if k not in fset: _USAGE_INC.pop(k, None)   # 7d 밖으로 밀린 파일 캐시 정리
    for f in files:
        try:
            st = os.stat(f); key = (int(st.st_mtime), st.st_size)
            c = _USAGE_INC.get(f)
            if c and (c["m"], c["s"]) == key:
                ev = c["ev"]
            else:
                if time.time() > deadline: truncated += 1; continue   # 캐시 히트는 공짜라 계속, 신규 파싱만 데드라인 적용
                sz = st.st_size; cap = 12*1024*1024
                with open(f, "rb") as fh:
                    if sz > cap: fh.seek(sz - cap)
                    data = fh.read()
                ev = []
                for line in data.split(b"\n"):
                    if b'"usage"' not in line: continue
                    try: o = json.loads(line)
                    except Exception: continue
                    m = o.get("message") or {}; u = m.get("usage")
                    if not u: continue
                    t = ep(o.get("timestamp", ""))
                    if not t: continue
                    ev.append((t, u.get("input_tokens",0), u.get("output_tokens",0),
                               u.get("cache_read_input_tokens",0) + u.get("cache_creation_input_tokens",0)))
                _USAGE_INC[f] = {"m": key[0], "s": key[1], "ev": ev}
            for (t, ti, to, tc) in ev:
                if t < cut["d7"]: continue
                for k in cut:
                    if t >= cut[k]:
                        b[k]["in"] += ti; b[k]["out"] += to; b[k]["cache"] += tc; b[k]["msgs"] += 1
                if t >= cut["h5"] and t < oldest5h: oldest5h = t
        except Exception: pass
    # weighted ~ billing-equiv (cache read discounted ~10%)
    for k in b:
        x = b[k]; x["weighted"] = int(x["in"] + x["out"] + x["cache"]*0.12)
    d = {"ts": int(now), "h5": b["h5"], "d1": b["d1"], "d7": b["d7"],
         "windowOldestAgeSec": int(now - oldest5h) if b["h5"]["msgs"] else 0,
         "files": len(files), "truncated": truncated}
    if not truncated: _USAGE_RES["t"] = now; _USAGE_RES["data"] = d   # 부분 집계는 캐시하지 않음(다음 호출이 이어 파싱)
    return d

# 📍wt_usage:2
def _kc_oauth_state(pdir):
    ""
    svc = "Claude Code-credentials" if _is_default_prof(pdir) else "Claude Code-credentials-" + hashlib.sha256(pdir.encode("utf-8")).hexdigest()[:8]
    try: r = subprocess.run([_SECURITY, "find-generic-password", "-s", svc, "-w"], capture_output=True, text=True, timeout=8)
    except Exception: return "unknown"
    if r.returncode == 44: return "none"
    if r.returncode != 0: return "unknown"
    try: o = (json.loads(r.stdout or "{}") or {}).get("claudeAiOauth") or {}
    except Exception: return "unknown"
    return "ok" if o.get("refreshToken") else "norefresh"
def _parse_usage_panel(txt):
    import re
    lines = (txt or "").split("\n")
    def block_at(i):
        pct = None; reset = None
        for j in range(i, min(i+4, len(lines))):
            if pct is None:
                m = re.search(r"(\d+)%\s*used", lines[j])
                if m: pct = int(m.group(1))
            if reset is None:
                r = re.search(r"Resets\s+(.+)", lines[j])
                if r: reset = r.group(1).strip()[:40]
        return {"pct": pct, "reset": reset}
    def after(label):
        for i in range(len(lines)):
            if label in lines[i]: return block_at(i)
        return None
    week = after("Current week (all models)")
    session = after("Current session")
    dated = lambda b: bool(b and b.get("reset") and re.match(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b", b["reset"]))
    widx = next((i for i, l in enumerate(lines) if "Current week" in l), len(lines))
    if session is None:
        # "Current session" 라벨만 잘린 경우(다른 맥 등): "Current week" 이전의 **날짜 없는** 첫 "% used" 블록 = 5시간 세션
        for i in range(widx):
            if re.search(r"\d+%\s*used", lines[i]):
                b = block_at(i)
                if not dated(b): session = b; break
    if week is None:
        # 「(all models)」 제목만 잘린 경우: 남은 첫 "Current week (" 제목보다 **위에 있는 날짜 붙은** 블록은 전 모델 주간뿐이다
        #   (CLI 순서: 세션 → 전 모델 주간 → Sonnet → 모델별). 제목 없이 아래쪽 블록을 주간으로 읽지는 않는다.
        for i in range(widx):
            if re.search(r"\d+%\s*used", lines[i]):
                b = block_at(i)
                if dated(b): week = b; break
    return {"session": session, "week": week}
# 📊 전 계정 사용량(/usage-all): cc-profiles의 모든 프로필을 순차 스크레이프(프로필별 임시 usagebot, 캐시 10분).
#   허브 "계정" 탭이 사용. 스크레이프는 백그라운드 스레드(요청은 즉시 캐시 반환 + refreshing 플래그).
_uall_lock = threading.Lock()
_uall = {"accounts": {}, "refreshing": False}   # label -> {email,session,week,ts}
_UALL_TTL = 600   # 스크레이프 폴백 주기(자가갱신 lull 메움). 평소엔 파일 자가갱신이라 거의 안 탐
_UALL_BACKOFF_MAX = 7200   # 못 읽으면(조회 제한 등) 물러서는 상한 — _usage_all_refresh 참조
_UALL_RELOGIN_WIN = 900
_UALL_RELOGIN_RETRY = 60
def _usage_relogin_mark(label):
    ""
    with _uall_lock:
        e = _uall["accounts"].get(label) or {}
        keep = {k: e[k] for k in ("session", "week", "ts", "email") if e.get(k) is not None}
        keep["relogin"] = int(time.time())
        _uall["accounts"][label] = keep
        _uall["again"] = True
    _gf = globals().get("_grants_forget")
    if _gf:
        try: _gf(label)
        except Exception: pass
    try: threading.Thread(target=_usage_all_refresh, daemon=True).start()
    except Exception: pass

def _is_default_prof(pdir):
    ""
    try: return os.path.realpath(pdir) == os.path.realpath(HOME)
    except Exception: return False


def _profiles_list():
    base = os.path.join(HOME, ".kkc-code", "cc-profiles")
    out = []
    try:
        for n in sorted(os.listdir(base)):
            p = os.path.join(base, n)
            if (n != "active" and _acct_valid(n) and os.path.isdir(p)
                    and _prof_has_oauth(p) and n not in _archived_labels()
                    and not os.path.isfile(os.path.join(p, ".kkc-console"))):   # 💳 API 크레딧 계정은 5시간 · 주간 한도가 없다 — 조회 창을 헛되이 띄우지 않는다(wt_acct.CONSOLE_MARK)
                out.append((n, p))
    except Exception: pass
    if not out and _prof_has_oauth(HOME) and "default" not in _archived_labels():
        out.append(("default", HOME))
    return out



def _profile_plan(pdir):
    ""
    try:
        oa = json.load(open(os.path.join(pdir, ".claude.json"))).get("oauthAccount") or {}
        nm = str(oa.get("planDisplayName") or "").strip()
        if nm: return nm[:16]
        mult = ""
        for t in (oa.get("userRateLimitTier"), oa.get("organizationRateLimitTier")):
            m = re.search(r"(\d+)x\b", str(t or ""))
            if m: mult = m.group(1); break
        ot = str(oa.get("organizationType") or "")
        if ot == "claude_team": return "Team" + (" x" + mult if mult else "")
        if mult == "20": return "Ultra"
        if mult == "5": return "Max"
        if mult: return "x" + mult
        if ot == "claude_pro": return "Pro"
    except Exception: pass
    return ""

_CU_FRESH_MS = 180000   # .claude.json cachedUsageUtilization이 3분 이내면 스크레이프 없이 파일값 사용(초과=lull → 폴백 스크레이프로 갱신)

def _fmt_reset_kst(iso):
    # ISO UTC resets_at → 클라 parseResetKST가 읽는 "H:MMpm (Asia/Seoul)"/"Mon D H:MMpm" 형식
    if not iso: return ""
    try:
        import datetime as _dt
        d = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        kst = d.astimezone(_dt.timezone(_dt.timedelta(hours=9)))
        now = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9)))
        h = kst.hour % 12 or 12; ap = "am" if kst.hour < 12 else "pm"
        t = "%d:%02d%s" % (h, kst.minute, ap)
        if (kst - now).total_seconds() > 86400:
            mon = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"][kst.month - 1]
            t = "%s %d %s" % (mon, kst.day, t)
        return t + " (Asia/Seoul)"
    except Exception:
        return ""

def _split_limits(u):
    """utilization dict → {"session"|"weekly_all"|"fable": {pct,sev,active,resets_at}}. 없는 통은 키가 없다."""
    out = {}
    try:
        for L in ((u or {}).get("limits") or []):
            k = L.get("kind")
            if k == "weekly_scoped":
                sc = L.get("scope") or {}
                nm = ((sc.get("model") or {}) if isinstance(sc.get("model"), dict) else {}).get("display_name") or sc.get("display_name") or ""
                if str(nm).lower() != "fable": continue
                k = "fable"
            elif k not in ("session", "weekly_all"): continue
            p = L.get("percent")
            out[k] = {"pct": (float(p) if p is not None else None), "sev": L.get("severity") or "",
                      "active": bool(L.get("is_active")), "resets_at": L.get("resets_at") or ""}
    except Exception:
        pass
    return out

# 📍wt_usage:3
def _reset_passed(iso):
    """초기화 시각(ISO)이 이미 지났는가 — 지난 창의 퍼센트는 **지금 값이 아니다**(그 뒤 0 부터 다시 찬다)."""
    if not iso: return False
    try:
        import datetime as _dt
        return _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() < time.time()
    except Exception:
        return False

def _read_cached_util(pdir):
    # Claude Code가 .claude.json에 쓰는 cachedUsageUtilization 직접 읽기(스크레이프 불필요·실행 세션이 갱신해 최신)
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        cu = j.get("cachedUsageUtilization") or {}
        u = cu.get("utilization") or {}
        fh = u.get("five_hour") or {}; sd = u.get("seven_day") or {}
        if fh.get("utilization") is None and sd.get("utilization") is None: return None
        # pct는 기존 소스(five_hour/seven_day)를 그대로 쓴다 — 회귀를 만들지 않는다.
        #   limits[]에서는 **더하기만** 한다: severity, 그리고 요약에 아예 없는 Fable 통.
        lb = _split_limits(u)
        _s_on = bool(fh.get("resets_at")) or bool((lb.get("session") or {}).get("resets_at"))
        r = {"session": ({"pct": fh.get("utilization"), "reset": _fmt_reset_kst(fh.get("resets_at")),
                          "sev": (lb.get("session") or {}).get("sev") or ""} if _s_on else None),
             "week": {"pct": sd.get("utilization"), "reset": _fmt_reset_kst(sd.get("resets_at")),
                      "sev": (lb.get("weekly_all") or {}).get("sev") or ""},
             "fetchedAtMs": cu.get("fetchedAtMs") or 0}
        fb = lb.get("fable")
        if fb and fb.get("pct") is not None:
            r["fable"] = {"pct": fb["pct"], "reset": _fmt_reset_kst(fb.get("resets_at")), "sev": fb.get("sev") or ""}
        for k, iso in (("session", fh.get("resets_at")), ("week", sd.get("resets_at")), ("fable", (lb.get("fable") or {}).get("resets_at"))):
            if r.get(k) is not None and _reset_passed(iso):
                r[k] = {"pct": None, "reset": "", "sev": "", "passed": 1}
        return r
    except Exception:
        return None

def _scrape_quit(tm, shell, wait=10.0):
    ""
    try:
        subprocess.run(tm + ["send-keys", "-t", "u", "Escape"], capture_output=True, timeout=4); time.sleep(0.3)
        subprocess.run(tm + ["send-keys", "-t", "u", "/exit", "Enter"], capture_output=True, timeout=4)
        t0 = time.time()
        while time.time() - t0 < wait:
            time.sleep(0.4)
            c = (subprocess.run(tm + ["display", "-p", "-t", "u", "#{pane_current_command}"], capture_output=True, text=True, timeout=4).stdout or "").strip()
            if not c or (shell and c == shell): return True
    except Exception: pass
    return False

_USAGE_CWD = os.path.join(HOME, ".kkc-code", "usage-probe")   # 공개판: 앱 전용 빈 폴더(이 폴더만 신뢰 처리한다)
try: os.makedirs(_USAGE_CWD, mode=0o700, exist_ok=True)
except Exception: pass
def _usage_scrape_profile(label, pdir):
    if label in _archived_labels():        # 보관 라벨은 절대 띄우지 않는다(띄우면 디렉토리가 되살아난다)
        return {}
    if not (os.path.isdir(pdir) and _prof_has_oauth(pdir)):
        return {}
    if _kc_oauth_state(pdir) in ("norefresh", "none"):
        return {"err": "loggedout"}
    _ucwd = globals().get("_USAGE_CWD") or HOME   # 조회 폴더(globals().get — 이 함수를 떼어 쓰는 시험이 그 이름 없이도 돈다)
    try:
        _pj = os.path.join(pdir, ".claude.json"); _prof = json.load(open(_pj))
        _pjs = _prof.get("projects") if isinstance(_prof.get("projects"), dict) else {}
        _tch = False
        _TRUSTED = (_ucwd,)   # 공개판: 사용량 조회는 앱 전용 빈 폴더에서만 돈다 — 홈 · / 는 신뢰 처리하지 않는다(사용자가 셀에서 정한다)
        for _c in _TRUSTED:
            _e = _pjs.get(_c) if isinstance(_pjs.get(_c), dict) else {}
            if not _e.get("hasTrustDialogAccepted"):
                _e["hasTrustDialogAccepted"] = True; _pjs[_c] = _e; _tch = True
        if _tch:   # 임시 파일은 원본 권한으로 바로 만든다(먼저 0644 로 만들고 나중에 줄이면 그 사이 계정 기록이 읽힌다) · 이름은 프로세스 · 스레드마다 · 실패하면 지운다
            _prof["projects"] = _pjs; _tmp = "%s.tmp-trust-%d-%d" % (_pj, os.getpid(), threading.get_ident())
            _fd = os.open(_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, os.stat(_pj).st_mode & 0o777)
            try:
                with os.fdopen(_fd, "w") as _f: json.dump(_prof, _f)
                os.replace(_tmp, _pj)
            except Exception:
                try: os.remove(_tmp)
                except OSError: pass
                raise
    except Exception: pass
    sock = "uball" + re.sub(r"[^A-Za-z0-9]", "", label)[:12]
    tm = [TMUX, "-L", sock]
    shell = ""
    try:
        subprocess.run(tm + ["kill-server"], capture_output=True, timeout=4)
    except Exception: pass
    try:
        subprocess.run(tm + ["new-session", "-d", "-s", "u", "-c", _ucwd, "-x", "200", "-y", "200"], timeout=6)
        shell = (subprocess.run(tm + ["display", "-p", "-t", "u", "#{pane_current_command}"], capture_output=True, text=True, timeout=4).stdout or "").strip()   # 끝날 때 이 셸로 돌아왔나 본다
        _cfg = "" if _is_default_prof(pdir) else "CLAUDE_CONFIG_DIR='%s' " % pdir
        cmd = "env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u ANTHROPIC_BASE_URL -u CLAUDE_CODE_OAUTH_TOKEN -u CLAUDE_CONFIG_DIR -u WEBTERM_NOTIFY -u TMUX_PANE KKC_NO_HOOKS=1 %s'%s'" % (_cfg, CLAUDE)
        subprocess.run(tm + ["send-keys", "-t", "u", cmd, "Enter"], timeout=6)
        for _ in range(15):   # 고정 sleep(13) 대신 부팅 폴링(1s 간격, 상한 15s) — 프롬프트 렌더 감지 즉시 진행해 스크레이프 벽시계 절반
            time.sleep(1.0)
            boot = subprocess.run(tm + ["capture-pane", "-p", "-t", "u"], capture_output=True, text=True, timeout=4).stdout or ""
            _bl = boot.replace("\xa0", " ").splitlines()
            if any(_bl[_i].strip()[:1] in (">", "\u276f") and _bl[_i - 1].lstrip().startswith("\u2500") and _bl[_i + 1].lstrip().startswith("\u2500")
                   for _i in range(1, len(_bl) - 1)): break
        subprocess.run(tm + ["send-keys", "-t", "u", "Escape"], timeout=4); time.sleep(0.5)
        subprocess.run(tm + ["send-keys", "-t", "u", "/usage", "Enter"], timeout=4); time.sleep(2.5)
        cap = ""; prev = ""; cur = ""
        for _ in range(10):
            time.sleep(0.6)
            cur = subprocess.run(tm + ["capture-pane", "-p", "-t", "u"], capture_output=True, text=True, timeout=4).stdout or ""
            if cur.count("% used") >= 1 and "Current week" in cur:
                cap = cur
                if cur == prev: break
            prev = cur
        if not cap:
            low = cur.lower()
            if "rate limit" in low: return {"err": "ratelimit"}
            if "total cost:" in low: return {"err": "nolimits"}
            return {"err": "fail"}
        return _parse_usage_panel(cap)
    except Exception:
        return {}
    finally:
        _scrape_quit(tm, shell)                  # 🔑 스스로 끝내고 기다린 뒤에 정리한다(갱신한 토큰을 쓸 틈 · 위 함수 주석)
        try: subprocess.run(tm + ["kill-server"], capture_output=True, timeout=4)
        except Exception: pass

def _usage_all_refresh():
    with _uall_lock:
        if _uall["refreshing"]: return
        _uall["refreshing"] = True
    try:
      for _round in range(3):   # 🔑 바퀴가 도는 사이 로그인 끝 표시가 들어오면 한 바퀴 더(again · 최대 3바퀴)
        with _uall_lock: _uall["again"] = False
        for label, pdir in _profiles_list():
            e = _uall["accounts"].get(label) or {}
            now = time.time()
            rlm = e.get("relogin")                                 # 🔑 로그인 끝 표시(위 _usage_relogin_mark)
            rl = bool(rlm) and now - rlm < _UALL_RELOGIN_WIN       # 창 안이면 실패해도 1분 뒤 다시
            if not rlm:   # 표시가 있으면 파일값이 신선해도 읽는다 — 그 값이 로그인 전 계정 것일 수 있다
                cu = _read_cached_util(pdir)
                if cu and (time.time() * 1000 - (cu.get("fetchedAtMs") or 0) < _CU_FRESH_MS): continue   # .claude.json 신선 → 스크레이프 생략(실행 세션 있는 계정)
            if now < e.get("next", 0): continue                                   # 실패 뒤 물러서는 중(아래)
            if not rlm and now - e.get("tried", e.get("ts", 0)) < _UALL_TTL: continue        # 마지막 **시도**로부터 TTL(값의 시각 ts 와 따로 본다) · 표시가 있으면 next 만 본다(창 끝의 1분 예약을 지키게)
            with _SCRAPE_LOCK:   # ★확인과 claude 띄우기 사이에 지우기가 끼면 없는 폴더로 claude 를 띄워 껍데기를 되만든다 — 지우기도 이 잠금을 잡고 지운다
                if label in _archived_labels() or not (os.path.isdir(pdir) and _prof_has_oauth(pdir)):
                    _uall["accounts"].pop(label, None); continue
                d = _usage_scrape_profile(label, pdir)
            now = time.time()
            with _uall_lock:   # 표시(_usage_relogin_mark)와 같은 잠금으로 쓴다
              cur = _uall["accounts"].get(label) or {}
              if cur.get("relogin") and cur.get("relogin") != rlm:
                  continue   # 조회하는 사이 로그인이 끝났다 — 옛 토큰 · 옛 계정으로 읽은 결과는 버리고 새 표시를 그대로 둔다(다음 바퀴가 바로 다시)
              if d.get("err"):
                n = int(e.get("fail", 0)) + (0 if rl else 1)
                keep = {k: e[k] for k in ("session", "week", "ts") if e.get(k) is not None}
                keep.update({"email": _profile_email(pdir), "err": d["err"], "fail": n, "tried": int(now),
                             "next": int(now + (_UALL_RELOGIN_RETRY if rl else min(_UALL_TTL * (2 ** n), _UALL_BACKOFF_MAX)))})
                if rl: keep["relogin"] = rlm   # 로그인 뒤 창 안에서는 1분마다 다시(창이 지나면 평소 물러서기 · 표시도 버린다)
                _uall["accounts"][label] = keep
              else:
                _uall["accounts"][label] = {"email": _profile_email(pdir), "session": d.get("session"), "week": d.get("week"),
                                            "ts": int(now), "tried": int(now)}   # 반쪽(null)도 캐시 — TTL 내 재스크레이프 폭주 방지
        with _uall_lock:
            if not _uall.get("again"): break
    finally:
        _uall["refreshing"] = False

_FC_F = os.path.join(HOME, ".claude", "work-status", ".limit-forecast.json")
_FC_C = {"t": 0, "d": {}}


def _fc_get(label):
    try:
        st = os.stat(_FC_F)
        if time.time() - st.st_mtime > 1800:
            return None
        if _FC_C["t"] != st.st_mtime:
            _FC_C["d"] = (json.load(open(_FC_F)) or {}).get("p") or {}
            _FC_C["t"] = st.st_mtime
        v = _FC_C["d"].get(label)
        return dict(v) if isinstance(v, dict) else None
    except Exception:
        return None


def _sampler_kick():
    """📉 한도 표본기를 따로 돌리는 서비스가 없을 때(공개판) 허브가 몇 분에 한 번 돌린다 · 살아 있는 표본기(생존 표식 5분 안)가 있으면 안 돈다."""
    try:
        if time.time() - os.path.getmtime(os.path.join(HOME, ".claude", "work-status", ".limit-sampler.alive")) < 300:
            return False
    except OSError:
        pass
    for p in (os.path.join(HOME, ".kkc-code", "limit-sampler.py"), os.path.join(HOME, ".kkc-code", "limit-sampler.py")):
        if os.path.isfile(p):
            try:
                subprocess.Popen(["/usr/bin/python3", p], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return True
            except OSError:
                return False
    return False

def _usage_all():
    # 계정별로 두 소스(파일=세션 자가갱신 / _uall=usagebot 스크레이프) 중 '더 신선한' 값을 노출.
    #   파일은 실행 세션이, _uall은 스크레이프가 갱신 — 서로 독립이라 max(freshness)를 써야 정확.
    #   최신 소스도 임계(_CU_FRESH_MS) 초과면 백그라운드 스크레이프로 채움.
    profs = _profiles_list()
    out = []; need_scrape = False; now = time.time()
    for l, p in profs:
        cu = _read_cached_util(p)
        file_ts = ((cu.get("fetchedAtMs") or 0) / 1000.0) if cu else 0
        scr = _uall["accounts"].get(l) or {}
        scr_ts = scr.get("ts", 0)
        scr_half = scr.get("week") is None
        if cu and (file_ts >= scr_ts or scr_half):         # 파일이 스크레이프보다 최신(또는 스크레이프가 반쪽)
            e = {"label": l, "session": cu["session"], "week": cu["week"], "ts": int(file_ts)}
        elif scr.get("session") is not None or scr.get("week") is not None:   # 스크레이프가 최신
            e = dict(scr); e["label"] = l
        elif cu:                                           # 스크레이프 값 없음 → 파일이라도
            e = {"label": l, "session": cu["session"], "week": cu["week"], "ts": int(file_ts)}
        else:
            e = {"label": l}
        # ★Fable 통은 **파일에만** 있다 — /usage 화면 스크레이프에는 없으므로 어느 가지로 왔든 따로 붙인다.
        #   (여기서 빠뜨리면 서버는 아는데 화면은 모르는 상태가 된다)
        if cu and cu.get("fable"): e["fable"] = cu["fable"]
        # 보여 주는 값**보다 나중에** 다시 읽으려다 실패했으면 그 이유를 같이 준다 — 화면이 「몇 시간 전 값 · 조회 제한」처럼 알린다.
        #   (실행 중인 셀이 파일값을 새로 채운 계정엔 옛 실패를 붙이지 않는다)
        if scr.get("err") and (scr.get("tried") or 0) > (e.get("ts") or 0):
            e["err"] = scr["err"]; e["tried"] = scr.get("tried")
        if not e.get("email"): e["email"] = _profile_email(p)
        e["uuid"] = _profile_uuid(p)   # 같은 계정 중복 판별
        _po = globals().get("_profile_org")
        if _po:
            try: e["org"] = _po(p)
            except Exception: pass
        e["plan"] = _profile_plan(p)   # 요금제 배수(x5 · x20 · 없으면 빈 글)
        _fg = globals().get("_fc_get")
        if _fg:
            _f = _fg(l)
            if _f: e["fc"] = _f
        _cs = _prof_cap_state(l)
        if _cs: e["cap"] = {"cap": _cs["cap"], "over": 1 if _cs["over"] else 0, "soft": 1 if _cs.get("soft") else 0, "why": _cs["why"]}
        out.append(e)
        if max(file_ts, scr_ts) < now - (_CU_FRESH_MS / 1000.0) or scr.get("relogin"):   # 최신 소스도 스테일 → 스크레이프 · 🔑 로그인 끝 표시가 있어도
            if now >= (scr.get("next") or 0) and (scr.get("relogin") or now - (scr.get("tried") or scr_ts) >= globals().get("_UALL_TTL", 600)): need_scrape = True
    if need_scrape and not _uall["refreshing"]:
        threading.Thread(target=_usage_all_refresh, daemon=True).start()
    _sw = globals().get("_acct_add_sweep")
    if _sw:
        try: threading.Thread(target=_sw, daemon=True).start()
        except Exception: pass
    return {"accounts": out, "refreshing": _uall["refreshing"] or need_scrape}
