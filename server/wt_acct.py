#!/usr/bin/env python3
import hashlib, json, os, re, subprocess, threading, time
from wt_base import CLAUDE, HOME, SESS, SOCK, TMUX
from wt_sid import _agent_state_load
from wt_cell import (_PROF_DIR, _active_prof, _cell_claude_start, _cell_sid, _cells_wf, _map_pins, _prof_cap_state, _tgt_lock, _wf_running)

_acct_cache = {"t": 0.0, "data": None}
MAP_LOCK = threading.Lock()
_login_state = {"label": None, "win": None}
def _prof_active_label():
    try:
        al = os.path.join(_PROF_DIR, "active")
        if os.path.exists(al):
            return (open(al).read().strip() or None)
    except Exception:
        pass
    return None
def _prof_dir(label):
    return os.path.join(_PROF_DIR, label) if label else None
def _prof_config_dir(label):
    d = _prof_dir(label)
    return d if (d and os.path.isdir(d)) else None
def _auth_status_for(config_dir):
    """keysend=gui/501 컨텍스트라 키체인 읽힘(SSH는 못 읽음). env토큰 제거(오염방지). config_dir=None이면 기본 키체인(~/.claude)."""
    env = dict(os.environ)
    for k in ("CLAUDE_CODE_OAUTH_TOKEN","ANTHROPIC_API_KEY","ANTHROPIC_AUTH_TOKEN","ANTHROPIC_BASE_URL"):
        env.pop(k, None)
    if config_dir:
        if not os.path.isdir(config_dir):
            return {}
        env["CLAUDE_CONFIG_DIR"] = config_dir
    try:
        p = subprocess.run([CLAUDE,"auth","status","--json"], capture_output=True, text=True, timeout=12, env=env)
        return json.loads((p.stdout or "").strip() or "{}")
    except Exception:
        return {}
CONSOLE_MARK = ".kkc-console"
def _prof_console(label):
    try: return bool(label) and os.path.isfile(os.path.join(_prof_dir(label), CONSOLE_MARK))
    except Exception: return False
def _prof_meta_path(label):
    return os.path.join(_PROF_DIR, label + ".json")
def _prof_meta(label, live=False):
    """프로필 계정 메타(email/sub). 캐시파일 우선(빠름), 없거나 live면 auth status로 조회+기록."""
    mp = _prof_meta_path(label)
    if not live:
        try:
            m = json.load(open(mp))
            if m.get("email"): return m
        except Exception:
            pass
    s = _auth_status_for(_prof_dir(label))
    m = {"label": label, "email": s.get("email"), "subscriptionType": s.get("subscriptionType"),
         "loggedIn": bool(s.get("loggedIn"))}
    try:
        if m.get("email"):
            with open(mp, "w") as f: json.dump(m, f)
    except Exception:
        pass
    return m
_ARCHIVED_FILE = os.path.join(HOME, ".kkc-code", "cc-profiles-archived.txt")
def _archived_labels():
    ""
    try:
        with open(_ARCHIVED_FILE, encoding="utf-8") as f:
            return {l.strip() for l in f if l.strip() and not l.lstrip().startswith("#")}
    except Exception:
        return set()
def _prof_has_oauth(pdir):
    """그 디렉토리에 '계정'이 들어있나(oauthAccount). 로그아웃하면 비므로 '로그인 여부'에 가깝다."""
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return bool((j.get("oauthAccount") or {}).get("emailAddress"))
    except Exception:
        return False
def _prof_is_real(label):
    """★디렉토리 존재는 프로필의 증거가 못 된다 — claude를 그 CLAUDE_CONFIG_DIR로 한 번 띄우기만 해도
       (auth status·usagebot 스크레이프 포함) 빈 껍데기 디렉토리가 생긴다. 2026-08-15에 보관한 프로필을
       사용량 스크레이프가 되만들어 목록에 영구 부활시키는 자기지속 루프가 실제로 돌았다.
       계정(oauthAccount)이 있거나, 메타 json이 있으면 진짜 — 둘 다 없으면 껍데기다.
       ※oauthAccount만으로 판정하면 '로그아웃된 진짜 프로필'이 목록에서 사라져 재로그인 경로가 막힌다."""
    pdir = os.path.join(_PROF_DIR, label)
    if _prof_has_oauth(pdir):
        return True
    return os.path.isfile(_prof_meta_path(label))
def _list_profiles():
    labels = []
    try:
        if os.path.isdir(_PROF_DIR):
            for fn in sorted(os.listdir(_PROF_DIR)):
                # ★디렉토리라고 전부 프로필이 아니다 — claude가 만드는 <프로필>.lock 락 디렉토리가 계정 목록에
                #   섞여 들어왔다. 라벨 규칙(_acct_valid: 영숫자/-/_)에 맞는 것만 프로필로 취급한다.
                #   + 껍데기 배제(_prof_is_real): 보관한 프로필이 스크레이프로 되만들어져 부활하던 것을 끊는다.
                if (_acct_valid(fn) and os.path.isdir(os.path.join(_PROF_DIR, fn))
                        and _prof_is_real(fn) and fn not in _archived_labels()):
                    labels.append(fn)
    except Exception:
        pass
    return labels
def _prof_login_info(label):
    ""
    try:
        import hashlib, math
        svc = "Claude Code-credentials-" + hashlib.sha256(_prof_dir(label).encode()).hexdigest()[:8]
        sec = globals().get("_SECURITY") or "/usr/bin/security"
        _pc = globals().get("_prof_console")
        if _pc and _pc(label):
            rk = subprocess.run([sec, "find-generic-password", "-s", "Claude Code-" + hashlib.sha256(_prof_dir(label).encode()).hexdigest()[:8]],
                                capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
            if rk.returncode == 0: return {"end": None, "state": "ok"}
            if rk.returncode == 44: return {"end": None, "state": "out"}
            return {"end": None, "state": "unknown"}
        r = subprocess.run([sec, "find-generic-password", "-s", svc, "-w"], capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
        if r.returncode == 44: return {"end": None, "state": "out"}
        if r.returncode != 0: return {"end": None, "state": "unknown"}
        o = (json.loads(r.stdout.strip() or "{}").get("claudeAiOauth") or {}); r = None
        has_rt = bool(o.get("refreshToken")); v = o.get("refreshTokenExpiresAt"); o = None
        if not has_rt: return {"end": None, "state": "out"}
        if isinstance(v, bool): return {"end": None, "state": "unknown"}
        v = float(v); v = v / 1000 if v > 1e11 else v
        if not (math.isfinite(v) and 1e9 < v < 4e9): return {"end": None, "state": "unknown"}
        return {"end": v, "state": "ok"}
    except Exception:
        return {"end": None, "state": "unknown"}
_GRANTS = {}
_GRANTS_LOCK = threading.Lock()
_GRANTS_RUN = threading.Lock()   # 한 번에 한 계정만 잰다(허브 여러 대가 처음 열 때 계정 수만큼 한꺼번에 묻지 않게)
_GRANTS_TTL = 3600               # 한 시간에 한 번(초기화권은 하루에도 거의 안 바뀐다 · 쓰면 그 자리에서 다시 잰다)
_GRANTS_MOD = {}
def _grants_mod(name, fn):
    """~/.kkc-code 의 조회 도구를 모듈로(파일이 바뀌면 다시) — 판정 · 조회를 여기서 새로 짜지 않는다(limit-reset-check 의 토큰 읽기 · limit-reset-use 의 kind_of)."""
    p = os.path.join(HOME, ".kkc-code", fn)
    try: mt = os.path.getmtime(p)
    except Exception: return None
    c = _GRANTS_MOD.get(name)
    if c and c[1] == mt: return c[0]
    try:
        import importlib.machinery as _im
        m = _im.SourceFileLoader(name, p).load_module(); _GRANTS_MOD[name] = (m, mt); return m
    except Exception: return None
def _grants_fetch(label):
    """→ (초기화권 목록 | None, 까닭) — 읽기 전용 GET 한 번(`/api/oauth/usage?cedar_ember=1` · limit-reset-check 와 같은 요청).
       ⛔토큰은 이 함수 밖으로 안 나간다 · 기록 · 화면에 안 남긴다 · 접근 토큰이 끝났으면 갱신하지 않고 건너뛴다(그 계정 셀이 돌면 다시 읽힌다)."""
    lrc = _grants_mod("kkc_grants_lrc", "limit-reset-check.py"); lru = _grants_mod("kkc_grants_lru", "limit-reset-use.py")
    if not lrc or not hasattr(lrc, "token_of"): return None, "조회 도구 없음"
    tok, why = lrc.token_of(_prof_dir(label))
    if not tok or not tok.get("accessToken"): return None, why or "토큰 없음"
    try: exp = float(tok.get("expiresAt") or 0)
    except Exception: exp = 0
    exp = exp / 1000 if exp > 1e11 else exp
    if exp and exp < time.time() + 60: tok = None; return None, "토큰 끝남(그 계정 셀이 돌면 다시)"
    import urllib.request, urllib.error
    req = urllib.request.Request(lrc.URL, headers={"Authorization": "Bearer " + tok["accessToken"], "anthropic-beta": "oauth-2025-04-20",
                                                   "Content-Type": "application/json", "User-Agent": "claude-cli/%s (external, cli)" % lrc.cli_ver()})
    tok = None
    try:
        with urllib.request.urlopen(req, timeout=20) as r: body = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e: return None, "HTTP %s" % e.code
    except Exception as e: return None, type(e).__name__
    req = None
    if not isinstance(body, dict): return None, "응답 꼴 이상"
    ce = body.get("cedar_ember")
    if not isinstance(ce, dict): return [], ""                       # 그 계정엔 초기화권 기능이 없다(빈 목록 = 「없음」 · limit-reset-check 와 같은 읽기)
    grs = ce.get("grants")
    if grs is None: grs = []
    if not isinstance(grs, list): return None, "응답 꼴 이상(grants)"
    out = []
    kind_of = getattr(lru, "kind_of", None) if lru else None
    for g in grs:
        if not isinstance(g, dict): continue
        try: left = int(g.get("resets_left") or 0)
        except Exception: left = 0
        try: total = int(g.get("resets_total") or 0)
        except Exception: total = 0
        try: k = kind_of(g) if kind_of else None
        except Exception: k = None
        out.append({"kind": k or "", "left": max(0, left), "total": max(0, total), "now": bool(g.get("usable_now")),
                    "ends": str(g.get("ends_at") or "")[:32], "name": str(g.get("label") or "")[:80]})
    return out, ""
def _grants_refresh(label):
    with _GRANTS_RUN:
        try: g, why = _grants_fetch(label)
        except Exception as e: g, why = None, type(e).__name__
        now = time.time()
        with _GRANTS_LOCK:
            old = _GRANTS.get(label) or {}
            if g is None: _GRANTS[label] = {"t": now - _GRANTS_TTL + 600, "g": old.get("g"), "gt": old.get("gt"), "why": why}   # 못 읽으면 옛 값을 그대로(언제 값인지 gt 로) · 10분 뒤 다시(토큰은 그 계정 셀이 돌면 곧 새로워진다)
            else: _GRANTS[label] = {"t": now, "g": g, "gt": now, "why": ""}
        time.sleep(0.6)
def _prof_grants(label):
    """기억한 값만 돌려준다(요청을 붙잡지 않는다) — 없거나 한 시간 지났으면 뒤에서 한 번 다시 잰다. → {"g", "gt", "why"} | None(아직 한 번도 못 잼)."""
    now = time.time()
    with _GRANTS_LOCK:
        c = _GRANTS.get(label)
        busy = bool(c and c.get("busy") and now - c["busy"] < 120)   # 재는 중 표시는 2분이면 낡은 것으로 본다(스레드가 어떻게든 죽어도 영영 안 갱신되지 않게)
        if (not c or now - c.get("t", 0) > _GRANTS_TTL) and not busy:
            _GRANTS[label] = dict(c or {"t": 0, "g": None, "gt": None, "why": ""}, busy=now)
            try: threading.Thread(target=_grants_refresh, args=(label,), daemon=True).start()
            except Exception: _GRANTS[label] = dict(c or {"t": 0, "g": None, "gt": None, "why": ""}, busy=0)   # 못 띄웠으면 표시를 거둔다 · 다음 부름에 다시
    return {"g": c.get("g"), "gt": c.get("gt"), "why": c.get("why", "")} if c and (c.get("g") is not None or c.get("why")) else None
def _grants_forget(label):
    """다시 로그인 · 계정 지우기 · 같은 이름 다시 추가 때 그 계정의 기억을 버린다 — 옛 실패 문구 · 지운 계정의 초기화권이 한 시간 남지 않게."""
    with _GRANTS_LOCK: _GRANTS.pop(label, None)
def _acct_valid(label):
    import re
    return bool(label) and bool(re.fullmatch(r'[A-Za-z0-9_-]{1,40}', label))
def _acct_loggedin(label):
    try:
        m = _prof_meta(label)
        if m.get("email"): return True
        return bool(_prof_meta(label, live=True).get("email"))   # 캐시에 email 없으면 실조회로 확정(반쪽 프로필 판별)
    except Exception: return False
def _acct_switch(label):
    if not _acct_valid(label): return {"ok": False, "error": "bad label"}
    if not _prof_config_dir(label):
        return {"ok": False, "error": "unknown profile"}
    _cs = _prof_cap_state(label)
    if _cs and _cs.get("over") and _cs.get("block", True): return {"ok": False, "error": "🧢 " + _cs["why"]}
    _capw = ("🧢 " + _cs["why"]) if (_cs and _cs.get("over")) else ""
    if not _acct_loggedin(label):   # 미로그인(반쪽) 프로필로 전환하면 전 셀이 로그아웃 claude로 재시작 = 함대 마비(감사 적발)
        return {"ok": False, "error": "미로그인 프로필 — 로그인 먼저(계정 추가 완료 필요)"}
    try:
        os.makedirs(_PROF_DIR, exist_ok=True)
        ap = os.path.join(_PROF_DIR, "active")
        with open(ap, "w") as f: f.write(label)
    except Exception:
        return {"ok": False, "error": "write failed"}
    _acct_cache["data"] = None
    try:   # 신규 창이 활성 프로필을 쓰도록 tmux 서버 env 갱신 + 구 env토큰 잔재 제거
        _cfg = _prof_config_dir(label)
        if _cfg: subprocess.run([TMUX,"-L",SOCK,"set-environment","-g","CLAUDE_CONFIG_DIR",_cfg], capture_output=True, timeout=4)
        subprocess.run([TMUX,"-L",SOCK,"set-environment","-g","-u","CLAUDE_CODE_OAUTH_TOKEN"], capture_output=True, timeout=4)
    except Exception: pass
    restarting = False
    try:
        rs = os.path.join(HOME, ".kkc-code", "cc-restart-sessions.sh")
        if os.path.exists(rs):
            subprocess.Popen(["/bin/zsh", rs], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             stdin=subprocess.DEVNULL, start_new_session=True)
            restarting = True
    except Exception:
        pass
    out = {"ok": True, "activeLabel": label, "restarting": restarting}
    if _capw: out["capWarn"] = _capw
    return out
def _prof_live_users(label):
    """그 프로필(CLAUDE_CONFIG_DIR)로 **지금 도는** claude 들 → 셀 이름 목록(셀 밖이면 「셀 밖 pid N」). 못 재면 None.
    ★핀 맵이 아니라 프로세스 환경을 본다 — 맵은 다음 재시작부터의 약속이고, 이미 뜬 claude 는 뜰 때 받은 폴더를 계속 쓴다."""
    r = _prof_live_procs(label)
    if r is None: return None
    out = []
    for x in r:
        n = x["name"] or ("셀 밖 pid " + x["pid"])
        if n not in out: out.append(n)
    return out
def _prof_live_procs(label):
    ""
    d = os.path.realpath(_prof_dir(label))
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=5)
        if ps.returncode != 0: return None
    except Exception: return None
    par = {}; cl = []
    for ln in ps.stdout.splitlines():
        f = ln.split(None, 2)
        if len(f) < 3: continue
        par[f[0]] = f[1]
        a0 = f[2].split(" ", 1)[0]
        if os.path.basename(a0) == "claude" or "/claude/versions/" in a0: cl.append(f[0])
    if not cl: return []
    try:
        ev = subprocess.run(["ps", "eww", "-o", "pid=,command=", "-p", ",".join(cl)], capture_output=True, text=True, timeout=5)
        if not (ev.stdout or "").strip(): return None
    except Exception: return None
    if not re.search(r"(?:^|\s)HOME=/", ev.stdout): return None
    hit = []
    for ln in ev.stdout.splitlines():
        f = ln.strip().split(None, 1)
        m = re.search(r"(?:^|\s)CLAUDE_CONFIG_DIR=(\S+)", f[1]) if len(f) == 2 else None
        if m and os.path.realpath(m.group(1).rstrip("/")) == d: hit.append(f[0])
    panes = {}
    if hit:
        try:
            r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F", "#{pane_pid}\t#{window_index}\t#{window_id}\t#{window_name}"], capture_output=True, text=True, timeout=4)
            for ln in (r.stdout or "").splitlines():
                f = ln.split("\t", 3)
                if len(f) == 4: panes[f[0]] = (f[1], f[2], f[3])
        except Exception: pass
    out = []
    for p in hit:
        q = p; pw = None
        for _ in range(8):                  # 팬 셸 → (resume-cell.sh) → claude 몇 겹 위로
            if q in panes: pw = panes[q]; break
            q = par.get(q)
            if not q or q in ("0", "1"): break
        out.append({"pid": p, "win": pw[0] if pw else "", "wid": pw[1] if pw else "", "name": pw[2] if pw else ""})
    return out
def _prof_same_account(label):
    ""
    d = _prof_dir(label); me = _profile_uuid(d) or _profile_email(d)
    if not me: return None
    org = _profile_org(d)
    for l in _list_profiles():
        if l == label: continue
        dl = _prof_dir(l); ol = _profile_org(dl)
        if me in (_profile_uuid(dl), _profile_email(dl)) and not (org and ol and org != ol): return l
    return None
def _acct_target_ok(t, label):
    """옮길 곳·새 기본으로 쓸 수 있는 계정인가 — 이 기기에 있고 로그인돼 있고 보관 아님, 지울 계정 자신은 아님."""
    return bool(_acct_valid(t or "") and t not in ("default", "active") and t != label and _prof_config_dir(t) and _prof_has_oauth(_prof_dir(t)) and t not in _archived_labels())   # default·active 는 예약 이름(_cell_pin 이 default 를 「핀 없음」으로 읽는다)
def _cells_busy(cells):
    """그 셀들 가운데 지금 답을 쓰는 중(훅이 남긴 working · 2시간 안)인 셀 이름 — 옮기면(재시작) 하던 답이 끊긴다."""
    try: w = (_agent_state_load().get("win") or {})
    except Exception: w = {}
    now = time.time(); work = set()
    for s in w.values():   # ★창 번호가 아니라 셀 이름으로 본다 — 앞 창이 닫혀 번호가 당겨진 직후엔 훅 기록의 번호가 옛 번호다
        if isinstance(s, dict) and s.get("state") == "working" and now - float(s.get("ts") or 0) < 7200: work.add(s.get("name") or "")
    return [x.get("name") for x in cells if x.get("name") in work]
def _cell_move_target(x, label, is_def, pins):
    """지울 계정으로 도는 셀을 어디로 다시 띄울까 — 지울 계정에 고정된 셀만 고른 계정으로(None 이면 호출부가 moveto 를 쓴다),
       고정 안 된 셀은 기본 계정을 따라(default), 다른 계정에 고정됐는데 아직 옛 계정으로 도는 셀은 제 고정 계정으로(그 핀을 지키려고)."""
    pin = pins.get(x.get("name") or "")
    if pin == label: return None
    # ★다른 계정 핀은 로그인 여부와 상관없이 지킨다(옛 판은 로그아웃된 G2 핀을 지우고 기본으로 보냈다) · resume-cell 도 폴더만 본다
    if pin and pin not in ("default", "active") and _acct_valid(pin) and os.path.isdir(_prof_dir(pin)): return pin
    return "default"
def _prof_email_quick(label):
    """그 프로필의 이메일 — .claude.json → 메타 파일 순. claude 를 띄우지 않는다(_prof_meta 는 메타에 없으면 auth status 를 띄운다)."""
    try:
        e = _profile_email(_prof_dir(label))
        if e: return e
    except Exception: pass
    try: return (json.load(open(_prof_meta_path(label))) or {}).get("email") or ""
    except Exception: return ""
_REMOVED_F = os.path.join(_PROF_DIR, ".removed-accounts.json")   # 최근 지운 계정(라벨·이메일·시각) — 「＋ 계정 추가」에서 같은 이름으로 다시 넣게
def _removed_load():
    try:
        d = json.load(open(_REMOVED_F, encoding="utf-8"))
        return [x for x in d if isinstance(x, dict) and _acct_valid(str(x.get("label") or ""))] if isinstance(d, list) else []
    except Exception: return []
def _removed_add(label, email):
    try:
        lst = [x for x in _removed_load() if x.get("label") != label]
        lst.insert(0, {"label": label, "email": email or "", "ts": int(time.time())})
        tmp = "%s.tmp%d-%d" % (_REMOVED_F, os.getpid(), threading.get_ident()); json.dump(lst[:10], open(tmp, "w", encoding="utf-8"), ensure_ascii=False); os.replace(tmp, _REMOVED_F)
    except Exception: pass
def _keychain_forget(paths):
    ""
    n = 0; err = ""
    for p in paths:
        svc = "Claude Code-credentials-" + hashlib.sha256(p.encode("utf-8")).hexdigest()[:8]
        for _ in range(5):
            try: r = subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", svc], capture_output=True, text=True, timeout=8)
            except Exception: err = err or "security 실행 실패"; break
            if r.returncode == 0: n += 1; continue
            if r.returncode != 44: err = err or ("security rc=%d" % r.returncode)   # 44 = 항목 없음(정상 끝) · 그 밖은 못 지운 것(옛 판은 실패도 「없음」으로 읽었다)
            break
    return n, err
_SECURITY = os.environ.get("WT_SECURITY") or "/usr/bin/security"      # 시험은 가짜 security 로 바꾼다
def _acct_plan(label):
    """🗑 지우기 카드가 보여 줄 것 — 이 기기에서 그 계정으로 도는 셀(작업 중인지), 기본 계정인지, 옮길 수 있는 계정."""
    if not _acct_valid(label): return {"ok": 0, "err": "이름이 올바르지 않아요"}
    if not os.path.isdir(_prof_dir(label)): return {"ok": 0, "err": "이 기기엔 없어요"}
    procs = _prof_live_procs(label)
    if procs is None: return {"ok": 0, "err": "이 계정을 쓰는 셀을 확인하지 못했어요 · 잠시 뒤 다시"}
    cells = []; seen = set()
    for x in procs:
        if x["win"] and x["wid"] not in seen: seen.add(x["wid"]); cells.append(x)
    busy = set(_cells_busy(cells)); wf = set(_cells_wf(cells)); is_def = (_prof_active_label() == label); pins = _map_pins()
    return {"ok": 1, "label": label, "email": _prof_email_quick(label),
            "cells": [{"win": x["win"], "wid": x["wid"], "name": x["name"], "busy": x["name"] in busy, "wf": x["name"] in wf} for x in cells],
            "outside": len([x for x in procs if not x["win"]]), "isDefault": is_def,
            "needMove": any(_cell_move_target(x, label, is_def, pins) is None for x in cells),
            "targets": [{"label": l} for l in _list_profiles() if _acct_target_ok(l, label)]}
_ACCT_RM_LOCK = threading.Lock()   # 계정 지우기는 한 번에 하나(A 를 지우며 새 기본을 B 로 고른 사이 B 를 지우면 기본이 없는 폴더를 가리켰다)
_SCRAPE_LOCK = threading.Lock()    # 사용량 수집의 「폴더 확인 → claude 띄우기」와 지우기의 「폴더 지우기」가 엇갈리지 않게(엇갈리면 껍데기가 되살아난다)
def _acct_remove(label, moveto="", newdef="", go=False):
    if not _ACCT_RM_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "다른 계정을 지우는 중이에요 · 끝나면 다시 눌러 주세요"}
    try:
        r = _acct_remove_in(label, moveto, newdef, go)
        _gf = globals().get("_grants_forget")
        if _gf and isinstance(r, dict) and r.get("ok"): _gf(label)
        return r
    finally: _ACCT_RM_LOCK.release()
def _acct_remove_in(label, moveto="", newdef="", go=False):
    if not _acct_valid(label): return {"ok": False, "error": "이름이 올바르지 않아요"}
    procs = _prof_live_procs(label)
    if procs is None: return {"ok": False, "error": "이 계정을 쓰는 셀을 확인하지 못했어요 · 잠시 뒤 다시 해 주세요"}
    users = _prof_live_users(label) or []
    cells = []; seen = set()
    for x in procs:
        if x["win"] and x["wid"] not in seen: seen.add(x["wid"]); cells.append(x)
    names = [x["name"] for x in cells]
    is_def = (_prof_active_label() == label); pins = _map_pins()
    if procs and not cells:
        return {"ok": False, "cells": users, "error": "이 계정으로 잠깐 도는 claude 가 있어요(사용량 확인 등) · 잠시 뒤 다시 해 주세요"}
    if cells and not go:
        return {"ok": False, "cells": users,
                "error": "이 계정으로 도는 셀이 있어요(%s) · 셀 위 👤 로 다른 계정으로 옮긴 뒤 지워 주세요" % ", ".join(names[:4]) + (" 외 %d개" % (len(names) - 4) if len(names) > 4 else "")}
    nd = None
    if is_def:
        nd = newdef or _prof_same_account(label)
        if not nd:
            return {"ok": False, "error": "이 기기의 기본 계정이에요(새 창·고정 안 된 셀이 이 계정으로 떠요) · 같은 계정의 다른 프로필이 없어 지울 수 없어요"}
        if not _acct_target_ok(nd, label):
            return {"ok": False, "error": "새 기본 계정(%s)이 이 기기에 없거나 로그인돼 있지 않아요 · 아무것도 바꾸지 않았어요" % nd}
    if cells:
        if any(_cell_move_target(x, label, is_def, pins) is None for x in cells) and not _acct_target_ok(moveto, label):
            return {"ok": False, "error": "옮길 계정(%s)이 이 기기에 없거나 로그인돼 있지 않아요 · 아무것도 바꾸지 않았어요" % (moveto or "없음")}
        busy = _cells_busy(cells)
        if busy:
            return {"ok": False, "cells": busy, "error": "답을 쓰는 중인 셀이 있어요(%s) · 끝나면 다시 눌러 주세요" % ", ".join(busy[:4])}
        wf = _cells_wf(cells)
        if wf:
            return {"ok": False, "cells": wf, "error": "워크플로가 도는 셀이 있어요(%s) · 지금 옮기면 그 작업이 끊겨요 · 끝나면 다시 눌러 주세요" % ", ".join(wf[:4])}
    moved = []; nd_done = None
    def _fail(msg):   # 바꾼 뒤 실패하면 무엇이 이미 바뀌었는지 같이 말한다(옛 판은 오류 한 줄만 보여 줘 어중간한 상태를 몰랐다)
        extra = (["이미 옮긴 셀: " + ", ".join(moved)] if moved else []) + (["기본 계정은 %s 로 바뀌었어요" % nd_done] if nd_done else [])
        return {"ok": False, "moved": list(moved), "newDefault": nd_done, "error": msg + "".join(" · " + e for e in extra)}
    if nd:   # ★셀을 옮기기 **전에** 넘긴다 — 고정 안 된 셀이 다시 뜰 때 새 기본을 물게
        try:
            ap = os.path.join(_PROF_DIR, "active"); tmp = ap + ".tmp"
            with open(tmp, "w") as f: f.write(nd)
            os.replace(tmp, ap)
            if _prof_active_label() != nd: raise OSError("read-back")
        except Exception:
            return {"ok": False, "error": "기본 계정을 %s 로 넘기지 못해 아무것도 지우지 않았어요" % nd}
        nd_done = nd
        _acct_cache["data"] = None   # (tmux 전역 env 는 아래 끝에서 — 지울 계정을 가리킬 때만 바꾸던 예전 그대로 · 다시 뜨는 셀은 resume-cell 이 active 를 읽는다)
    for x in cells:
        if _cells_busy([x]):   # 옮기기 바로 앞에서 한 번 더 — 그사이 답을 쓰기 시작했을 수 있다
            return _fail("%s 셀이 답을 쓰기 시작했어요 · 끝나면 다시 눌러 주세요" % x["name"])
        tgt = _cell_move_target(x, label, is_def, pins) or moveto
        code, res = _cell_pin(x["win"], tgt, wid=x["wid"], expect=x["name"])   # 창 ID 로 겨냥 · 이름이 다르면 멈춘다
        if code != 200 or not res.get("ok"):
            why = res.get("err") or res.get("note") or ("응답 %s" % code)
            return _fail("%s 셀을 옮기지 못했어요(%s) · 셀 위 👤 로 옮긴 뒤 다시 눌러 주세요" % (x["name"], why))
        moved.append(x["name"])
    if procs:   # 옮긴 셀의 옛 claude 가 다 꺼질 때까지(다시 띄우면 곧 꺼진다 · 보통 몇 초)
        _dl = time.time() + 25
        while True:
            left = _prof_live_procs(label)
            if left == []: break
            if left is None or time.time() > _dl:
                return _fail("이전 claude 가 아직 안 꺼져서 지우지는 못했어요 · 잠시 뒤 다시 눌러 주세요" if moved else "이 계정으로 도는 claude 가 아직 있어요 · 잠시 뒤 다시 해 주세요")
            time.sleep(1)
    _email = _prof_email_quick(label)
    _kc_paths = []
    try:
        _p0 = _prof_dir(label); _kc_paths = [_p0, _p0 + "/"]
        _rp = os.path.realpath(_p0)
        if _rp not in _kc_paths: _kc_paths.append(_rp)
    except Exception: pass
    import shutil
    if not _SCRAPE_LOCK.acquire(timeout=60):
        return _fail("사용량 확인이 끝나지 않아 지우지 못했어요 · 잠시 뒤 다시 눌러 주세요")
    try:
        if _prof_live_procs(label) != []:   # 잠금을 잡은 뒤 한 번 더 — 사용량 확인이 그 계정으로 막 claude 를 띄웠을 수 있다
            return _fail("이 계정으로 도는 claude 가 있어요 · 잠시 뒤 다시 눌러 주세요")
        ok = False
        try:
            d = _prof_dir(label)
            if d and os.path.isdir(d):
                shutil.rmtree(d); ok = True   # 하위 projects/todos/shell-snapshots는 심링크라 원본 미삭제(unlink만)
            mp = _prof_meta_path(label)
            if os.path.exists(mp): os.remove(mp)
        except Exception:
            pass
    finally:
        _SCRAPE_LOCK.release()
    gone = not os.path.isdir(_prof_dir(label))
    unpinned = []
    if gone:   # ★폴더가 남아 있으면(지우다 실패) 핀·보관 참조·tmux 기본값은 건드리지 않는다 — 계정은 그대로인데 셀들만 풀려 버린다
        try:   # 잔존 참조 청소 — 안 하면 이 프로필에 핀된 셀이 재시작 때 없는 CONFIG_DIR로 깨져 스폰(맵→resume-cell.sh 경로)
            mapf = os.path.join(_PROF_DIR, "cc-cell-profiles.map")
            with MAP_LOCK:                      # 읽기-수정-쓰기를 한 덩어리로 (MAP_LOCK 주석 참조)
                lines = [l.rstrip("\n") for l in open(mapf, encoding="utf-8")] if os.path.exists(mapf) else []
                keep = []
                for l in lines:
                    pp = l.split("\t")
                    if l.lstrip().startswith("#"): keep.append(l); continue
                    if len(pp) >= 2 and pp[1] == label: unpinned.append(pp[0])
                    elif l.strip(): keep.append(l)
                if unpinned:
                    tmp = mapf + ".tmp"; open(tmp, "w", encoding="utf-8").write("\n".join(keep) + ("\n" if keep else "")); os.replace(tmp, mapf)
        except Exception: pass
        try:   # 보관 셀의 prof 참조도 해제(복원 시 active로 폴백되게)
            with _arch_lock:
                lst = _arch_load(); ch = False
                for e in lst:
                    if e.get("prof") == label: e["prof"] = ""; ch = True
                if ch: _arch_save(lst)
        except Exception: pass
        try:   # tmux 글로벌 env가 삭제 프로필을 가리키면 active 것으로 재설정(신규 창 깨진 스폰 방지)
            cur = subprocess.run([TMUX, "-L", SOCK, "show-environment", "-g", "CLAUDE_CONFIG_DIR"], capture_output=True, text=True, timeout=4).stdout or ""
            if cur.strip().rstrip("/").endswith("/cc-profiles/" + label):   # 옛 판은 「/G1」 이 「/G1x」 안에도 걸리는 부분 일치였다
                _ac = _prof_config_dir(_prof_active_label())
                if _ac: subprocess.run([TMUX, "-L", SOCK, "set-environment", "-g", "CLAUDE_CONFIG_DIR", _ac], capture_output=True, timeout=4)
                else: subprocess.run([TMUX, "-L", SOCK, "set-environment", "-g", "-u", "CLAUDE_CONFIG_DIR"], capture_output=True, timeout=4)
        except Exception: pass
    _kc = 0; _kc_err = ""
    if ok:
        _kc, _kc_err = _keychain_forget(_kc_paths)   # 로그인 정보까지 — 폴더를 지운 뒤에(지우다 실패하면 로그인은 남겨 둔다)
        _removed_add(label, _email)
    _acct_cache["data"] = None
    out = {"ok": ok, "unpinned": unpinned, "newDefault": nd_done, "moved": moved, "keychain": _kc}
    if _kc_err: out["keychainErr"] = _kc_err
    if not ok: out["error"] = _fail("이 기기엔 그 프로필 폴더가 없어요" if gone else "프로필 폴더를 지우지 못했어요")["error"]
    return out
_ADD_PENDING_F = os.path.join(_PROF_DIR, ".acct-add-pending.json")
_ADD_GRACE = 1800            # 같은 이름의 로그인 창이 살아 있어도 이만큼 지나면 그만둔 것으로 본다(CLI 로그인은 그 전에 끝난다)
_ADD_SWEEP_EVERY = 60        # 허브 폴링에서 부를 때 최소 간격
_add_pending_lock = threading.Lock()
_add_sweep_t = [0.0]
def _add_pending_load():
    try:
        d = json.load(open(_ADD_PENDING_F, encoding="utf-8"))
        return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, (int, float))} if isinstance(d, dict) else {}
    except Exception:
        return {}
def _add_pending_save(d):
    tmp = "%s.tmp%d-%d" % (_ADD_PENDING_F, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f)
    os.replace(tmp, _ADD_PENDING_F)
def _add_pending_mark(label, existed):
    """계정 추가가 폴더를 만들기 직전에 부른다 — 새로 만드는 폴더 · 원래 껍데기였던 폴더만 기록(진짜 프로필은 기록 안 함)."""
    try:
        if existed and _prof_is_real(label): return
        with _add_pending_lock:
            d = _add_pending_load(); d[label] = int(time.time()); _add_pending_save(d)
    except Exception: pass
def _add_pending_done(label):
    """로그인이 끝나 진짜 프로필이 됐다 — 기록을 뺀다."""
    try:
        with _add_pending_lock:
            d = _add_pending_load()
            if label in d: d.pop(label); _add_pending_save(d)
    except Exception: pass
def _acct_add_sweep(force=False):
    """기록된 계정 추가 중 그만둔 것의 빈 폴더를 휴지통으로 → 옮긴 라벨 목록. 진행 중 · 쓰는 중 · 판정 불가면 그대로 둔다(다음에 다시)."""
    now = time.time()
    if not force and now - _add_sweep_t[0] < _ADD_SWEEP_EVERY: return []
    _add_sweep_t[0] = now
    _rp = globals().get("_login_win_reap")
    if _rp and not force:
        try: _rp()
        except Exception: pass
    with _add_pending_lock: pend = _add_pending_load()
    if not pend: return []
    import shutil
    moved, drop = [], []
    for label, ts in sorted(pend.items()):
        d = _prof_dir(label)
        if not _acct_valid(label) or not d or not os.path.isdir(d) or _prof_is_real(label):
            drop.append(label); continue                      # 없어졌거나 로그인돼 진짜 프로필이 됐다
        if _login_state.get("label") == label and now - ts < _ADD_GRACE:
            pn = _login_pane(_login_state.get("win") or "") if _login_state.get("win") else {}
            if pn.get("name") == "🔑login" and not pn.get("dead"): continue   # 아직 그 로그인이 코드를 기다린다
        try:
            if label == _prof_active_label() or label in set((_map_pins() or {}).values()): continue
        except Exception:
            continue
        procs = _prof_live_procs(label)
        if procs is None or procs: continue                   # 그 폴더로 도는 claude 가 있거나 모른다 — 다음에
        if not _SCRAPE_LOCK.acquire(timeout=5): continue      # 사용량 확인과 엇갈리지 않게(지우기와 같은 잠금)
        try:
            if not os.path.isdir(d) or _prof_is_real(label): drop.append(label); continue
            dest = os.path.join(HOME, ".Trash", "%s-계정추가-그만둠-%s" % (label, time.strftime("%m%d-%H%M%S", time.localtime(now))))
            n = 0
            while os.path.exists(dest + ("-%d" % n if n else "")): n += 1
            shutil.move(d, dest + ("-%d" % n if n else ""))
            moved.append(label); drop.append(label)
        except Exception:
            pass
        finally:
            _SCRAPE_LOCK.release()
    if drop:
        with _add_pending_lock:
            cur = _add_pending_load()
            for k in drop:
                if cur.get(k) == pend.get(k): cur.pop(k, None)   # 그사이 같은 이름으로 다시 시작했으면(시각이 바뀜) 남긴다
            try: _add_pending_save(cur)
            except Exception: pass
    if moved: _acct_cache["data"] = None
    return moved
def _login_win_target():
    def find():
        try:
            wl = subprocess.run([TMUX,"-L",SOCK,"list-windows","-F","#{window_id} #{pane_dead} #{window_name}"],
                                capture_output=True, text=True, timeout=4).stdout
            for line in wl.splitlines():
                parts = line.split(" ", 2)
                if len(parts) == 3 and parts[2] == "🔑login":
                    return parts[0]
        except Exception:
            pass
        return None
    t = find()
    if t: return t
    try:
        subprocess.run([TMUX,"-L",SOCK,"new-window","-d","-n","🔑login","-c",HOME], capture_output=True, timeout=4)
    except Exception:
        return None
    return find()
def _login_pane(tw):
    """그 창 ID 의 지금 상태 {id, name, dead, mode} — 없으면 {}(창이 닫혔다). 코드를 넣기 전에 「아직 그 🔑login 창인가 · 살아 있나 · 스크롤 중인가」를 본다."""
    try:
        r = subprocess.run([TMUX,"-L",SOCK,"display","-p","-t",tw,"#{window_id}\t#{window_name}\t#{pane_dead}\t#{pane_in_mode}\t#{window_panes}"],
                           capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if r.returncode == 0 and len(f) == 5 and f[0] == tw: return {"id": f[0], "name": f[1], "dead": f[2] == "1", "mode": f[3] == "1", "panes": int(f[4]) if f[4].isdigit() else 0}
    except Exception: pass
    return {}
def _login_win_close(tw):
    """그 창 ID 가 **아직 🔑login 창이면** 닫는다 → 닫았나. 이름 · ID 를 다시 대조한다(창 번호는 당겨지고 이름은 바뀐다) — 다른 셀은 닫지 않는다."""
    if not tw: return False
    pn = _login_pane(tw)
    if pn.get("id") != tw or pn.get("name") != "🔑login": return False
    try: return subprocess.run([TMUX,"-L",SOCK,"kill-window","-t",tw], capture_output=True, timeout=4).returncode == 0
    except Exception: return False
def _acct_add_cancel(tok=""):
    ""
    if not tok: return {"ok": False, "error": "어느 로그인인지 몰라요"}
    if not _ACCT_LOCK.acquire(timeout=3):
        if tok == _login_state.get("tok"): _login_state["cancel"] = tok; return {"ok": True, "pending": 1}
        return {"ok": False, "busy": 1, "error": "코드를 확인하는 중이에요 · 잠시 뒤 다시 해 주세요"}
    try:
        if tok != _login_state.get("tok"): return {"ok": True, "closed": 0, "stale": 1}
        tw = _login_state.get("win"); closed = _login_win_close(tw)
        if not closed and tw and _login_pane(tw).get("id") == tw: return {"ok": False, "error": "로그인 창을 닫지 못했어요 · 잠시 뒤 다시 해 주세요"}
        _login_state["label"] = None; _login_state["win"] = None; _login_state["relogin"] = False; _login_state["tok"] = None; _login_state["kind"] = None
        return {"ok": True, "closed": 1 if closed else 0}
    finally: _ACCT_LOCK.release()
def _login_win_reap():
    ""
    if not _ACCT_LOCK.acquire(blocking=False): return 0
    try:
        wl = subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,"-F","#{window_id}\t#{pane_dead}\t#{window_panes}\t#{window_name}"], capture_output=True, text=True, timeout=4).stdout
        n = 0
        for line in (wl or "").splitlines():
            parts = line.split("\t", 3)   # 이름이 정확히 🔑login · 패인 하나 · 죽은 것만(다른 셀 · 나눈 창의 산 패인은 그대로)
            if len(parts) == 4 and parts[1] == "1" and parts[2] == "1" and parts[3] == "🔑login":
                if _login_state.get("win") == parts[0]: _login_state["label"] = None; _login_state["win"] = None; _login_state["relogin"] = False; _login_state["kind"] = None
                if _login_win_close(parts[0]): n += 1
        return n
    except Exception: return 0
    finally: _ACCT_LOCK.release()
def _cap_pane(target):
    try:
        return subprocess.run([TMUX,"-L",SOCK,"capture-pane","-p","-t",target],
                              capture_output=True, text=True, timeout=4).stdout
    except Exception:
        return ""
_AUTH_HOSTS = ("https://claude", "https://platform.claude.com", "https://console.anthropic.com")   # 구독 로그인 · 콘솔(API 크레딧) 로그인(2.1.347 은 platform.claude.com)
def _extract_auth_url(cap):
    url = ""; on = False
    for l in (cap or "").split("\n"):
        _h = next((h for h in _AUTH_HOSTS if h in l), "") if not on else ""
        if (not on) and _h and ("oauth" in l):
            url = l[l.find(_h):].strip(); on = True; continue
        if on:
            s = l.strip()
            if (not s) or (" " in s) or s.startswith("Paste code") or s.lower().startswith("code:"):
                break
            url += s
    return url if url.startswith("https://") else ""
_PROF_LINKS = ("projects", "todos", "shell-snapshots", "skills", "agents", "CLAUDE.md")   # 공개판: 규칙집은 헌장(~/.kkc-code/CLAUDE.md)이 제 옆자리에서 부른다 · 프로필에 잇지 않는다
_ACCT_LOCK = threading.Lock()
def _acct_add_start(label, relogin=False, console=False):
    if not _ACCT_LOCK.acquire(blocking=False): return {"ok": False, "error": "다른 계정 추가가 진행 중이에요 · 잠시 뒤 다시 해 주세요"}
    try: return _acct_add_start_in(label, relogin, console)
    finally: _ACCT_LOCK.release()
def _acct_add_start_in(label, relogin=False, console=False):
    if not _acct_valid(label): return {"ok": False, "error": "라벨은 영문/숫자/-/_ 만"}
    if label in _archived_labels():
        return {"ok": False, "error": "보관해 둔 이름이에요 · 다른 이름으로 해 주세요"}
    _was_in = False
    if _prof_config_dir(label) and _acct_loggedin(label):
        _live = _auth_status_for(_prof_dir(label))
        if not isinstance(_live, dict) or "loggedIn" not in _live:
            return {"ok": False, "error": "로그인 상태를 확인하지 못했어요 · 잠시 뒤 다시 해 주세요"}
        if _live.get("loggedIn") and not relogin:
            return {"ok": False, "error": "이미 로그인된 프로필"}
        if _live.get("loggedIn") and relogin: _was_in = True
    d = _prof_dir(label)
    _pm = globals().get("_add_pending_mark")   # 🧹 그만두면 빈 폴더를 치우게 기록(위 _acct_add_sweep · 시험이 떼어 가는 구간이라 globals 로 찾는다)
    if _pm: _pm(label, os.path.isdir(d))
    try:
        os.makedirs(d, exist_ok=True)
        for sub in _PROF_LINKS:
            link = os.path.join(d, sub); tgt = os.path.join(HOME, ".claude", sub)
            if not os.path.exists(link):
                try: os.symlink(tgt, link)
                except Exception: pass
    except Exception:
        return {"ok": False, "error": "프로필 생성 실패"}
    tw = _login_win_target()
    if not tw or _login_pane(tw).get("name") != "🔑login": return {"ok": False, "error": "로그인 창 생성 실패"}
    _rl = bool(relogin and _was_in); _exp = ""; _before = None
    if _rl:   # 같은 계정으로만 다시 들어오게 로그인 화면에 기존 이메일을 미리 채운다(--email · 다른 계정이면 이 자리가 그 계정으로 바뀐다)
        _exp = str((_prof_meta(label) or {}).get("email") or "")
        if not re.fullmatch(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}", _exp): _exp = ""
        _gi = globals().get("_prof_login_info"); _before = (_gi(label) or {}).get("end") if _gi else None
    _pcf = globals().get("_prof_console")                                 # 시험이 이 구간만 떼어 돌린다
    _con = bool(console) or bool(relogin and _pcf and _pcf(label))          # 💳 콘솔(API 크레딧) 계정 — 다시 로그인도 콘솔로(구독으로 바뀌지 않게)
    cmd = "clear; exec env -u CLAUDE_CODE_OAUTH_TOKEN BROWSER=true CLAUDE_CONFIG_DIR='%s' '%s' auth login%s%s" % (d, CLAUDE, " --console" if _con else "", (" --email '%s'" % _exp) if _exp else "")
    try:
        from wt_pane import respawn as _rsp
        _rok, tw, _rwhy = _rsp(TMUX, SOCK, tw, HOME, cmd, run=subprocess.run, name="🔑login")
        if not _rok: return {"ok": False, "error": "로그인 시작 실패"}
    except Exception:
        return {"ok": False, "error": "로그인 시작 실패"}
    import secrets as _sc
    _login_state["label"] = label; _login_state["win"] = tw; _login_state["tok"] = _sc.token_hex(8)
    _login_state["relogin"] = _rl; _login_state["before"] = _before; _login_state["expect"] = _exp; _login_state["console"] = _con
    _login_state["cancel"] = None; _login_state["kind"] = "claude"   # 💳 이 창이 지금 누구 로그인인가 — API 크레딧 관리자 로그인(wt_credit · kind "ant")과 같은 🔑login 창 · 같은 잠금을 쓴다(그 코드 길이 이 로그인에 코드를 넣지 않게)
    _sw = globals().get("_acct_add_sweep")   # 🧹 앞서 그만둔 다른 이름의 계정 추가가 남긴 빈 폴더(이 로그인이 앞 로그인 창을 갈아 끼웠다)
    if _sw:
        try: _sw(force=True)
        except Exception: pass
    url = ""
    for _ in range(10):
        time.sleep(1)
        url = _extract_auth_url(_cap_pane(tw))
        if url: break
    if not url:
        return {"ok": False, "error": "인증 URL을 못 읽음 — 다시 시도하거나 🔑login 창 확인"}
    if "prompt=" not in url and "client_id=" in url and not _con:                 # 콘솔 주소에는 덧붙이지 않는다(그 화면이 받는지 모른다)
        url += ("&" if "?" in url else "?") + "prompt=select_account"
    return {"ok": True, "label": label, "url": url, "tok": _login_state.get("tok"), "console": 1 if _con else 0,
            "hint": ("Claude 콘솔(platform.claude.com) 계정으로 로그인하세요. 콘솔 계정은 셀로는 못 써요(구독 API 크레딧은 Claude Code 제외)." if _con else
                     "⚠️ 브라우저에 이미 로그인된 계정이 있으면 그게 등록됩니다. 다른 계정을 넣으려면 그 계정으로 로그인(또는 시크릿 창)하세요.")}
def _seed_profile_config(label):
    """새 프로필에 온보딩완료 + bypass기본 + hooks(보안·알림) 이식 → 첫실행 프롬프트 없이 바로 사용.
       계정/기기 고유 필드는 프로필 것 보존(격리 유지)."""
    d = _prof_dir(label)
    if not d or not os.path.isdir(d): return
    PRESERVE = {"oauthAccount","userID","machineID","claudeCodeFirstTokenDate",
                "clientDataCacheSlots","additionalModelOptionsCache","additionalModelCostsCache",
                "modelAccessCache","orgModelDefaultCache","autoCompactWindowsCache",
                "cachedChromeExtensionInstalled","changelogLastFetched","seenNotifications",
                "opusProMigrationComplete","sonnet1m45MigrationComplete","migrationVersion"}
    try:   # .claude.json — 프로필 자신의 것(로그인 결과=올바른 계정)에 온보딩 플래그만 세팅.
           # NEVER default(~/.claude.json)의 oauthAccount·계정캐시를 복사하지 않음 — 그게 계정 중복·표시오염(키체인≠표시) 원인이었음(PB).
        pj = os.path.join(d, ".claude.json"); prof = {}
        try: prof = json.load(open(pj))
        except Exception: pass
        prof["hasCompletedOnboarding"] = True
        prof["hasUsedBackslashReturn"] = True
        prof["autoUpdates"] = True
        json.dump(prof, open(pj, "w"))
    except Exception: pass
    try:   # settings.json — 기본 hooks(danger-guard·notify) + 테마 + bypass 프롬프트 스킵
        base = {}
        try: base = json.load(open(os.path.join(HOME, ".claude", "settings.json")))
        except Exception: pass
        base["theme"] = "dark"   # 공개판: 권한 생략 경고는 건너뛰지 않는다
        base["disableRemoteControl"] = True; base["remoteControlAtStartup"] = False   # RC off: 앱 세션목록에 안 뜸
        pass   # 공개판: 자동 압축은 Claude Code 기본값 그대로(끄면 대신 지켜 줄 경고 훅 · 창 크기 감지가 공개판엔 기본으로 꺼져 있다)
        base.setdefault("cleanupPeriodDays", 365)
        try:
            _old = json.load(open(os.path.join(d, "settings.json")))
            if isinstance(_old, dict) and isinstance(_old.get("cleanupPeriodDays"), int): base["cleanupPeriodDays"] = _old["cleanupPeriodDays"]
            for _k in ("idleCompaction", "autoCompactEnabled"):
                if isinstance(_old, dict) and isinstance(_old.get(_k), bool): base[_k] = _old[_k]
        except Exception: pass
        json.dump(base, open(os.path.join(d, "settings.json"), "w"), indent=2)
    except Exception: pass
_PLUG_LOG = os.path.join(HOME, ".kkc-code", "cc-profiles", ".plugin-seed.log")
def _common_plugins(label):
    """→ [(플러그인, 깃허브 마켓 저장소 또는 "")] · 비교할 다른 프로필이 없으면 []."""
    cnt = {}; n = 0; srcs = {}
    for p in _list_profiles():
        if p == label: continue
        pd = _prof_dir(p)
        try: s = json.load(open(os.path.join(pd, "settings.json")))
        except Exception: continue
        en = {k for k, v in (s.get("enabledPlugins") or {}).items() if v and "@" in k}
        n += 1
        for k in en: cnt[k] = cnt.get(k, 0) + 1
        try: km = json.load(open(os.path.join(pd, "plugins", "known_marketplaces.json")))
        except Exception: km = {}
        for mk, v in (km.items() if isinstance(km, dict) else []):
            src = (v or {}).get("source") or {}
            if src.get("source") == "github" and src.get("repo"): srcs.setdefault(mk, src["repo"])
    return [(pl, srcs.get(pl.split("@", 1)[1], "")) for pl in sorted(k for k, c in cnt.items() if c * 2 > n)]
def _seed_plugins(label):
    d = _prof_dir(label)
    if not d or not os.path.isdir(d): return []
    env = dict(os.environ, CLAUDE_CONFIG_DIR=d, PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""))
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"): env.pop(k, None)
    try: have = dict(json.load(open(os.path.join(d, "plugins", "known_marketplaces.json"))))
    except Exception: have = {}
    def note(s):
        try:
            with open(_PLUG_LOG, "a", encoding="utf-8") as f: f.write("%s %s %s\n" % (time.strftime("%F %T"), label, s))
        except Exception: pass
    plan = _common_plugins(label)
    note("시작 %d개" % len(plan) if plan else "공통 플러그인 없음")
    out = []
    for pl, repo in plan:
        mk = pl.split("@", 1)[1]
        steps = ([["plugin", "marketplace", "add", repo]] if repo and mk not in have else []) + [["plugin", "install", pl, "--scope", "user"]]
        for st in steps:
            try:
                r = subprocess.run([CLAUDE] + st, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=240)
                tail = (((r.stdout or "") + (r.stderr or "")).strip().splitlines() or [""])[-1][:120]
                out.append("%s rc=%s %s" % (" ".join(st[:4]), r.returncode, tail))
                if st[1] == "marketplace" and r.returncode == 0: have[mk] = 1   # 같은 마켓 플러그인이 둘이면 두 번째에 또 add 하던 것(헛 실패 줄)
            except Exception as e: out.append("%s 실패 %s" % (" ".join(st[:4]), e))
            note(out[-1])
    if plan: note("끝")
    return out
def _acct_add_code(code):
    if not _ACCT_LOCK.acquire(blocking=False): return {"ok": False, "error": "코드를 확인하는 중이에요 · 잠시만 기다려 주세요"}   # 🔒 Enter 두 번(위 _ACCT_LOCK)
    try: return _acct_add_code_in(code)
    finally: _ACCT_LOCK.release()
_LOGIN_OK = ("login successful", "successfully logged in", "you are logged in")
_LOGIN_BAD = ("invalid", "failed", "error")
def _acct_add_code_in(code):
    code = (code or "").strip()
    if not code or len(code) > 500 or any(c in code for c in " \t\r\n;|&`$"):
        return {"ok": False, "error": "코드 형식 오류"}
    tw = _login_state.get("win")      # ⛔창을 새로 찾지 않는다 — 시작한 그 창(ID)에만 넣는다(옛 판은 없으면 찾다가 죽은 창을 셸로 되살렸다)
    label = _login_state.get("label")
    if _login_state.get("kind") == "ant": return {"ok": False, "error": "API 크레딧 관리자 로그인 중이에요 · 그 카드에서 코드를 넣어 주세요"}   # 💳 같은 🔑login 창(wt_credit)
    if not tw or not label: return {"ok": False, "restart": 1, "error": "진행 중인 로그인이 없어요(추가를 다시 시작)"}
    pn = _login_pane(tw)
    if pn.get("name") != "🔑login":
        _login_state["label"] = None; _login_state["win"] = None
        return {"ok": False, "restart": 1, "error": "로그인 창이 닫혔어요 · 추가를 처음부터 다시 해 주세요"}
    if pn.get("dead"):
        _login_state["label"] = None; _login_state["win"] = None
        _login_win_close(tw)
        return {"ok": False, "restart": 1, "error": "로그인이 끝나 있어요(시간 초과·거부) · 추가를 처음부터 다시 해 주세요"}
    if pn.get("panes", 1) != 1:
        return {"ok": False, "error": "로그인 창이 나뉘어 있어요 · 나눈 칸을 닫고 다시 눌러 주세요"}
    if pn.get("mode"):                # 📜 터미널 보기에서 그 창을 스크롤해 뒀으면 코드가 copy-mode 로 간다
        subprocess.run([TMUX,"-L",SOCK,"send-keys","-X","-t",tw,"cancel"], capture_output=True, timeout=3); time.sleep(0.05)
    before = _cap_pane(tw).lower()   # 판정은 **넣은 뒤 새로 나온 낱말**로만 — 앞 시도의 「invalid」가 화면에 남아 맞는 코드도 첫 초에 「거부」였다
    try:
        subprocess.run([TMUX,"-L",SOCK,"send-keys","-t",tw,"-l","--",code], capture_output=True, timeout=3)   # ⛔「--」: 코드가 「-」로 시작하면 tmux 가 옵션으로 읽어 안 들어갔다
        subprocess.run([TMUX,"-L",SOCK,"send-keys","-t",tw,"C-m"], capture_output=True, timeout=3)
    except Exception:
        return {"ok": False, "error": "코드 전송 실패"}
    ok = False; err = ""
    _d = _prof_dir(label)
    newer = lambda low, ws: any(low.count(w) > before.count(w) for w in ws)
    _rl = bool(_login_state.get("relogin")); _bf = _login_state.get("before"); _gi = globals().get("_prof_login_info")
    def _done_now():
        if not _rl: return bool(_auth_status_for(_d).get("loggedIn"))
        i = (_gi(label) or {}) if _gi else {}
        return i.get("state") == "ok" and bool(i.get("end")) and (not _bf or i["end"] > _bf + 60)
    for _i in range(12):
        time.sleep(1)
        low = _cap_pane(tw).lower()
        if newer(low, _LOGIN_OK):
            ok = True; break
        if newer(low, _LOGIN_BAD):
            err = "코드가 거부됨 — 다시 시도"; break
        if _login_pane(tw).get("dead"):   # 성공 문구 없이 CLI 가 끝났다 — 아래 실조회로 한 번 더 보고, 아니면 새로 시작해야 한다
            err = "로그인이 끝났어요(코드 거부 등) · 추가를 처음부터 다시 해 주세요"; break
        if _i >= 3 and _i % 3 == 0 and _done_now():
            ok = True; break
    if err and not ok and _login_pane(tw).get("dead") and _done_now():
        ok = True; err = ""   # 성공 문구를 못 읽었는데 실제로는 로그인됐다 — 시드까지 완주
    if (not ok) and (not err) and _done_now():
        ok = True   # 문구를 못 읽었어도 실제로 로그인됐으면 시드까지 완주시킨다
    if ok and _rl and not _done_now():
        time.sleep(1.5)   # 성공 문구는 떴는데 키체인을 아직 안 고쳤을 수 있다 — 한 번 더 보고, 그래도 그대로면 성공이라 하지 않는다
        if not _done_now(): ok = False; err = "로그인 끝이 바뀌지 않았어요 · 계정 목록을 새로고침해 확인해 주세요"
    if ok:
        _warn = ""
        if not _rl:   # 다시 로그인은 이미 쓰던 프로필이라 설정 · 플러그인을 다시 깔지 않는다(통째로 덮으면 그 프로필 설정이 사라진다)
            _seed_profile_config(label)   # 온보딩완료+bypass기본+hooks 이식(첫실행 프롬프트 없이)
            try: threading.Thread(target=_seed_plugins, args=(label,), daemon=True).start()   # 🔌 공통 플러그인(설치에 수십 초 — 응답을 붙잡지 않는다)
            except Exception: pass
        if _login_state.get("console"):                                          # 💳 콘솔 계정 표시(나만 읽게)
            try:
                _cf = os.path.join(_prof_dir(label), ".kkc-console"); open(_cf, "w").write("console\n"); os.chmod(_cf, 0o600)   # = CONSOLE_MARK(시험이 이 구간만 떼어 돌린다)
            except Exception: pass
        _m2 = _prof_meta(label, live=True)
        _exp = str(_login_state.get("expect") or "")
        if _rl and _exp and (_m2 or {}).get("email") and str(_m2.get("email")).lower() != _exp.lower():
            _warn = "다른 계정으로 로그인됐어요 — 이 이름을 쓰는 셀들이 그 계정으로 바뀝니다"   # 이메일은 화면 글에 넣지 않는다(허브가 목록에서 보여 준다)
        _acct_cache["data"] = None
        _pd = globals().get("_add_pending_done")
        if _pd: _pd(label)   # 🧹 진짜 프로필이 됐다 — 빈 폴더 치우기 기록에서 뺀다
        _gf = globals().get("_grants_forget")
        if _gf: _gf(label)
        _login_state["label"] = None; _login_state["win"] = None; _login_state["relogin"] = False; _login_state["tok"] = None; _login_state["console"] = False
        _login_win_close(tw)
        return {"ok": True, "label": label, "relogin": 1 if _rl else 0, "warn": _warn}
    _rs = 0
    if _login_pane(tw).get("dead"):   # 로그인 명령이 끝났다 — 이 시도로는 더 넣을 곳이 없다(다음 코드는 「진행 중인 로그인이 없어요」로 분명히)
        _login_state["label"] = None; _login_state["win"] = None; _rs = 1
        _login_win_close(tw)
    elif _login_state.get("cancel") and _login_state.get("cancel") == _login_state.get("tok"):
        _login_win_close(tw); _login_state["label"] = None; _login_state["win"] = None; _login_state["tok"] = None; _rs = 1
    return {"ok": False, "restart": _rs, "error": err or "확인 지연 — 잠시 후 계정 목록을 새로고침해 보세요"}
def _profile_email(pdir):
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return ((j.get("oauthAccount") or {}).get("emailAddress")) or ""
    except Exception: return ""
def _profile_uuid(pdir):
    # 계정 고유 UUID — 다른 프로필이 같은 계정에 로그인됐는지(중복) 판별용
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return ((j.get("oauthAccount") or {}).get("accountUuid")) or ""
    except Exception: return ""
def _profile_org_name(pdir):
    ""
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return str(((j.get("oauthAccount") or {}).get("organizationName")) or "")[:80]
    except Exception: return ""
def _profile_org(pdir):
    ""
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        return ((j.get("oauthAccount") or {}).get("organizationUuid")) or ""
    except Exception: return ""
_WF_RISKDIR = os.path.join(HOME, ".claude", "work-status")
_WF_HLOG = os.path.join(_WF_RISKDIR, ".wf-autoharvest.log")
def _wf_risk_note(name, win, sid, wf, why):
    """respawn 으로 죽을 워크플로의 복구정보를 **죽기 전에** 남긴다. 경로를 돌려준다."""
    fn = re.sub(r"[^\w.-]", "-", str(name or win or "cell"))[:40]
    p = os.path.join(_WF_RISKDIR, ".wf-risk-%s.json" % fn)
    try:
        os.makedirs(_WF_RISKDIR, exist_ok=True)
        tmp = p + ".tmp"
        open(tmp, "w", encoding="utf-8").write(json.dumps({
            "ts": int(time.time()), "when": time.strftime("%F %T"),
            "cell": name, "win": win, "sid": sid, "why": why,
            "workflow": wf,
            "harvest": "python3 ~/.kkc-code/wf-harvest.py --harvest " + (wf or {}).get("runId", ""),
            "resume": "Workflow({scriptPath: \"%s\", resumeFromRunId: \"%s\"})" % ((wf or {}).get("script") or "<그 런의 스크립트 — 대화 기록의 Workflow 결과 Script file:>", (wf or {}).get("runId", "")),
            "note": "이 런은 셀을 다시 띄우면서 멈췄다. 같은 세션으로 다시 뜬 셀에서 resume 대로 부르면 끝난 에이전트는 건너뛰고 이어 달린다"
                    "(시작만 한 에이전트는 처음부터 돈다). 그 에이전트들이 하던 조사는 harvest 명령으로 건진다(강행했으면 자동 수확도 예약돼 있다).",
        }, ensure_ascii=False, indent=1))
        os.replace(tmp, p)
    except Exception:
        return ""
    return p
def _wf_autoharvest(rid, why):
    """죽은 런을 **자동으로** 건진다. 배경 스레드라 respawn 을 지연시키지 않는다.

    respawn 이 프로세스를 죽이고 파일이 안정될 시간을 준 뒤 실행한다.
    결과는 `~/.claude/workflow-harvest/<runId>/RECOVERED.md` 에 착지하고,
    실행 기록은 `.wf-autoharvest.log` 에 남는다(성공·실패 모두)."""
    if not rid:
        return
    def _run():
        line = ""
        try:
            time.sleep(8)                                  # respawn 이 끝나고 파일이 안정될 때까지
            r = subprocess.run(["/usr/bin/python3",
                                os.path.join(HOME, ".kkc-code", "wf-harvest.py"),
                                "--harvest", rid],
                               capture_output=True, text=True, timeout=240)
            line = "%s %s why=%s rc=%s %s\n" % (
                time.strftime("%F %T"), rid, why, r.returncode,
                ((r.stdout or "") + (r.stderr or "")).strip().replace("\n", " | ")[:400])
        except Exception as e:
            line = "%s %s why=%s EXC %s\n" % (time.strftime("%F %T"), rid, why, e)
        try:
            open(_WF_HLOG, "a", encoding="utf-8").write(line)
        except Exception:
            pass
    try:
        threading.Thread(target=_run, daemon=True).start()
    except Exception:
        pass
def _respawn_safety(win, name, sid, force=False, why="respawn", pstart=None):
    ""
    try:
        wf = _wf_running(sid, pstart)
        if not wf:
            return True, None
        note = _wf_risk_note(name, win, sid, wf, why)
        lim = bool(wf.get("stalled") and wf.get("limit"))
        if not (force or lim):
            _left = max(0, wf["agents"] - wf["done"])
            if wf.get("stalled"):          # 조용한데 한도 표식은 없다 — 긴 명령이나 대기일 수 있다
                _err = ("이 셀에 조용한 워크플로가 있어요(에이전트 %d개 · 끝난 것 %d개 · %d분째 조용). 지금 %s 하면 그 런이 멈춰요 — "
                        "끝난 %d개는 다시 뜬 뒤 이어 달릴 수 있지만 하던 %d개는 처음부터 다시 돌아요"
                        % (wf["agents"], wf["done"], wf["idleSec"] // 60, why, wf["done"], _left))
            else:
                _err = ("이 셀에서 워크플로가 돌고 있어요(에이전트 %d개 · 끝난 것 %d개). 지금 %s 하면 그 런이 멈춰요 — "
                        "끝난 %d개는 다시 뜬 뒤 이어 달릴 수 있지만 하던 %d개는 처음부터 다시 돌아요"
                        % (wf["agents"], wf["done"], why, wf["done"], _left))
            return False, {
                "ok": 0, "blocked": "workflow",
                "err": _err,
                "workflow": {"runId": wf["runId"], "agents": wf["agents"], "done": wf["done"],
                             "idleSec": wf["idleSec"], "stalled": bool(wf.get("stalled")), "limit": bool(wf.get("limit")),
                             "script": wf["script"]},
                "recover": "python3 ~/.kkc-code/wf-harvest.py --harvest " + wf["runId"],
                "note": note,
                "hint": "끝난 뒤 다시 누르시거나, 그래도 지금 하려면 force=1 (하던 조사는 자동으로 건지고, 다시 뜬 셀이 이어 달리기 안내를 받습니다)",
                "name": name}
        _wf_autoharvest(wf["runId"], why + ("+force" if force else "+한도"))
        return True, {"wfResume": {"runId": wf["runId"], "script": wf["script"], "agents": wf["agents"], "done": wf["done"], "limit": lim}}
    except Exception:
        return True, None
def _cell_pin(win, prof, force=False, wid="", expect=""):
    tgt = wid if re.fullmatch(r"@\d+", wid or "") else ("claude:" + win)
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p", "#{window_name}\t#{pane_pid}\t#{pane_current_path}\t#{window_index}\t#{window_id}"], capture_output=True, text=True, timeout=4)
        if r.returncode != 0 or "\t" not in r.stdout: return 404, {"err": "창 없음"}
        name, ppid, cwd, gidx, gid = (r.stdout.rstrip("\n").split("\t") + ["", "", "", ""])[:5]
    except Exception: return 500, {"err": "tmux 실패"}
    if (wid and gid != wid) or (expect and name != expect):
        return 409, {"ok": 0, "err": "창이 바뀌었어요 · 목록을 새로 열어 다시 눌러 주세요", "name": name}
    if wid and gidx: win = gidx
    base = os.path.join(HOME, ".kkc-code", "cc-profiles")
    mapf = os.path.join(base, "cc-cell-profiles.map")
    if prof and prof != "default" and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", prof):
        return 400, {"err": "프로필 이름 꼴이 아님"}
    if prof and prof != "default" and not os.path.isdir(os.path.join(base, prof)):
        return 400, {"err": "프로필 없음: " + prof}
    _cs = _prof_cap_state(prof if (prof and prof != "default") else _active_prof())
    if _cs and _cs.get("over") and _cs.get("block", True): return 409, {"ok": 0, "err": "🧢 " + _cs["why"], "name": name}
    _capw = ("🧢 " + _cs["why"]) if (_cs and _cs.get("over")) else ""
    # ★워크플로 관문은 **맵을 바꾸기 전에** 본다 — 막을 거면 아무것도 안 바꾼 상태로 돌려주는 게 맞다.
    #   (맵만 바꿔 두고 거부하면 "바꿨는데 안 바뀐" 어중간한 상태가 남는다)
    _sid0 = _cell_sid(win, name, ppid, cwd)
    try:
        _r2 = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p", "#{window_name}\t#{pane_pid}\t#{pane_current_path}\t#{window_index}\t#{window_id}"], capture_output=True, text=True, timeout=4)
        _n2, _p2, _c2, _i2, _g2 = (_r2.stdout.rstrip("\n").split("\t") + ["", "", "", "", ""])[:5]
    except Exception: return 500, {"err": "tmux 실패"}
    if (_n2, _p2, _i2, _g2) != (name, ppid, gidx, gid):
        return 409, {"ok": 0, "err": "창이 바뀌었어요 · 목록을 새로 열어 다시 눌러 주세요", "name": name}
    _pass, _blk = _respawn_safety(win, name, _sid0, force, "계정 전환", _cell_claude_start(ppid))
    if not _pass:
        _blk["prof"] = prof or "default"
        return 409, _blk
    if not _sid0:
        _bl = globals().get("_bulk_live"); _lv = _bl() if _bl else None
        if _lv is None or gid in _lv:
            _now = (_lv or {}).get(gid) or ""
            return 409, {"ok": 0, "name": name, "prof": prof or "default", "live": _now,
                         "err": "이어 갈 대화를 못 찾아 다시 띄우지 않았어요 · 계정은 그대로 %s" % ((_now + " 예요") if _now else "예요")}
    # 🔒 맵 쓰기·다시 띄우기는 그 셀 입력줄 자물쇠 안에서 — 다른 보내기(대화 보기·여러 셀 바꾸기)가 입력줄을 확인하고 치는 사이에 셸로 바뀌지 않게(codex 2번)
    _lk = _tgt_lock(tgt)
    if not _lk.acquire(timeout=12): return 409, {"ok": 0, "err": "그 셀에 글을 넣는 중이에요 · 잠시 뒤 다시 눌러 주세요", "name": name}
    try: _pc, _pr = _cell_pin_go(win, name, prof, cwd, tgt, wid, _sid0, mapf)
    finally: _lk.release()
    # 🧵 워크플로를 멈추며 다시 띄웠으면(한도로 멈춘 런 · 강행) 이어 달릴 런을 응답에 싣는다 — 화면 알림과 여러 셀 바꾸기의 「이어서」 글이 쓴다
    if _blk and isinstance(_pr, dict) and _pr.get("ok") and _blk.get("wfResume"): _pr["wfResume"] = _blk["wfResume"]
    if _capw and _pc == 200 and isinstance(_pr, dict): _pr["capWarn"] = _capw
    return _pc, _pr
def _cell_pin_go(win, name, prof, cwd, tgt, wid, _sid0, mapf):
    """_cell_pin 의 뒤쪽(맵 쓰기 → 다시 띄우기) — 그 셀 자물쇠를 쥔 채로 부른다."""
    _saved = True
    with MAP_LOCK:                          # 계정 전환은 이 맵의 주 사용자다 — 겹치면 핀이 사라진다
        lines = []
        try:
            for l in open(mapf, encoding="utf-8"):
                if l.strip() and l.split("\t")[0].strip() != name: lines.append(l.rstrip("\n"))
        except Exception: pass
        if prof and prof != "default": lines.append(name + "\t" + prof)
        try:
            tmp = mapf + ".tmp"; open(tmp, "w", encoding="utf-8").write("\n".join(lines) + ("\n" if lines else "")); os.replace(tmp, mapf)
        except Exception: _saved = False
    if not _saved: return 500, {"err": "맵 저장 실패"}
    sid = _sid0                                   # 관문에서 이미 해결했다(두 번 재지 않는다)
    if not sid:
        return 200, {"ok": 0, "name": name, "prof": prof or "default", "note": "이 셀엔 claude 가 떠 있지 않아 다음에 띄울 때부터 %s 예요" % (prof if prof and prof != "default" else "기본 계정")}
    rc = os.path.join(HOME, ".kkc-code", "resume-cell.sh")
    try:
        from wt_pane import respawn as _rsp
        _rok, _nid, _rwhy = _rsp(TMUX, SOCK, tgt if wid else ("claude:" + win), cwd if cwd and os.path.isdir(cwd) else "", "/bin/zsh -l '%s' %s" % (rc, sid), run=subprocess.run, name=name)   # 이름까지 맞을 때만(번호로 겨냥하면 당겨진 옆 셀일 수 있다 · 2)
        if not _rok:
            return 500, {"ok": 0, "err": "respawn 실패: " + _rwhy[:120], "name": name}
    except Exception: return 500, {"err": "respawn 실패", "name": name}
    # 리밋 자동예약('이어서 해줘')은 2026-08-25에 기능째 삭제 — 여기서 취소할 것이 더는 없다.
    #   키는 응답 스키마 호환을 위해 0으로 남긴다(옛 허브가 cancelledAuto를 읽는다).
    cancelled = 0
    try: from wt_ac import _ac_lim_clear; _ac_lim_clear(name)      # 🚫 앞 계정 한도로 쉬던 압축을 바로 다시 본다
    except Exception: pass
    _o = {"ok": 1, "name": name, "prof": prof or "default", "sid": sid, "cancelledAuto": cancelled}
    if str(_nid or "").startswith("@"): _o["id"] = _nid
    return 200, _o
_ARCH_FILE = os.path.join(HOME, ".kkc-code", "cc-archived-cells.json")
_arch_lock = threading.Lock()
def _arch_load():
    try: return json.load(open(_ARCH_FILE))
    except Exception: return []
def _arch_save(lst):
    try:
        tmp = _ARCH_FILE + ".tmp"; open(tmp, "w", encoding="utf-8").write(json.dumps(lst, ensure_ascii=False, indent=1)); os.replace(tmp, _ARCH_FILE)
        return json.load(open(_ARCH_FILE)) == lst   # read-back 확인 — 저장 실패를 무시한 채 창을 죽이면 셀 증발
    except Exception: return False
def _bulk_live():
    ""
    try:
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=5)
        if ps.returncode != 0: return None
    except Exception: return None
    par = {}; cl = []
    for ln in ps.stdout.splitlines():
        f = ln.split(None, 2)
        if len(f) < 3: continue
        par[f[0]] = f[1]
        a0 = f[2].split(" ", 1)[0]
        if os.path.basename(a0) == "claude" or "/claude/versions/" in a0: cl.append(f[0])
    if not cl: return {}
    try:
        ev = subprocess.run(["ps", "eww", "-o", "pid=,command=", "-p", ",".join(cl)], capture_output=True, text=True, timeout=5)
    except Exception: return None
    if not re.search(r"(?:^|\s)HOME=/", ev.stdout or ""): return None
    lab = {}
    try:
        for l in os.listdir(_PROF_DIR):
            p = os.path.join(_PROF_DIR, l)
            if _acct_valid(l) and os.path.isdir(p): lab[os.path.realpath(p)] = l
    except Exception: pass
    panes = {}
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-s", "-t", SESS, "-F", "#{pane_pid}\t#{window_id}"], capture_output=True, text=True, timeout=4)
        for ln in (r.stdout or "").splitlines():
            f = ln.split("\t", 1)
            if len(f) == 2: panes[f[0]] = f[1]
    except Exception: return None
    best = {}
    for ln in ev.stdout.splitlines():
        f = ln.strip().split(None, 1)
        if len(f) != 2: continue
        m = re.search(r"(?:^|\s)CLAUDE_CONFIG_DIR=(\S+)", f[1])
        label = lab.get(os.path.realpath(m.group(1).rstrip("/")), "") if m else ""
        q = f[0]; wid = None
        for dep in range(8):                # 팬 셸(resume-cell.sh) → claude 몇 겹 위로
            if q in panes: wid = panes[q]; break
            q = par.get(q)
            if not q or q in ("0", "1"): break
        if wid and (wid not in best or dep < best[wid][0]): best[wid] = (dep, label)
    return {w: v[1] for w, v in best.items()}
