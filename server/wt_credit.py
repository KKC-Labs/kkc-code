#!/usr/bin/env python3
import datetime, decimal, json, math, os, re, secrets, shlex, subprocess, threading, time, urllib.error, urllib.parse, urllib.request
from wt_base import HOME, SOCK, TMUX

ANT_DIR = os.environ.get("WT_ANT_DIR") or os.path.join(HOME, ".kkc-code", "ant-admin")
ANT_PROFILE = "kkc-admin"
ANT_API = os.environ.get("WT_ANT_API") or "https://api.anthropic.com"
CREDIT_F = os.path.join(ANT_DIR, "credit.json")    # (옛 판 · 한 조직) 기준 잔액 — 처음 읽을 때 credits/<조직>.json 으로 옮긴다
CREDITS_D = os.path.join(ANT_DIR, "credits")       # 조직마다 기준 잔액 {"base_cents", "base_at", "total_cents", "expires_at", "org", "org_name"} — 허브 「잔액 맞추기」가 쓴다
ADMINS_F = os.path.join(ANT_DIR, "admins.json")
_BETA = "analytics-usage-cost-2026-08-24,oauth-2025-04-20"
_TTL = 600                                         # 10분에 한 번(비용은 몇 시간 늦게 들어오므로 더 자주 물을 까닭이 없다 · 한 번에 요청 1~4개)
_RETRY = 120                                       # 실패한 뒤 다시 재기까지
_CREDIT = {"t": 0.0, "d": None, "busy": False, "ok_t": 0.0, "gen": 0}   # gen: 잔액 맞추기 · 로그인 때 올린다 — 그 전에 떠난 재기가 낡은 값을 10분 동안 굳히지 않게
_CREDIT_LOCK = threading.Lock()
_SET_LOCK = threading.Lock()                       # 잔액 맞추기는 한 번에 하나(허브 두 대가 같이 저장하면 임시 파일이 섞였다)
_FORCE_MIN = 30                                    # 허브 「새로고침」(fresh=1)으로 다시 재기는 30초에 한 번까지
_ANT_OK = {"p": None, "t": 0.0}

def _ant_bin():
    """Anthropic 의 ant 경로 → "" 이면 없다. 같은 이름의 Apache Ant(자바 빌드 도구)는 「ant version」으로 시작하지 않아 거른다(한 시간 기억)."""
    if _ANT_OK["p"] is not None and time.time() - _ANT_OK["t"] < 3600: return _ANT_OK["p"]
    cands = [os.environ["WT_ANT"]] if os.environ.get("WT_ANT") else ["/opt/homebrew/bin/ant", "/usr/local/bin/ant", os.path.join(HOME, "go", "bin", "ant")]
    found = ""
    for c in cands:
        if not os.access(c, os.X_OK): continue
        try:
            r = subprocess.run([c, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
            if r.returncode == 0 and (r.stdout or "").lower().startswith("ant version"): found = c; break
        except Exception: pass
    _ANT_OK["p"] = found; _ANT_OK["t"] = time.time()
    return found

def _ant_env():
    """ant 를 부를 환경 — 다른 자격(키 · 토큰 · 프로필 · 연동 변수)이 이 로그인을 이기지 않게 ANTHROPIC_* 를 다 빼고 로그인 자리만 넣는다."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_") and k != "CLAUDE_CODE_OAUTH_TOKEN"}
    env["ANTHROPIC_CONFIG_DIR"] = ANT_DIR
    return env

def _default_dir(p):
    """그 경로가 ant 의 기본 로그인 자리(Claude Code 도 읽는 곳)인가 — 설정 실수로 WT_ANT_DIR 가 거기를 가리키면 쓰지 않는다."""
    try: rp = os.path.realpath(p)
    except Exception: return True
    bad = {os.path.realpath(os.path.join(HOME, ".config", "anthropic")), os.path.realpath(os.path.join(HOME, ".config")), os.path.realpath(HOME)}
    return rp in bad

def _ant_dir_ok():
    if _default_dir(ANT_DIR): return False
    try:
        os.makedirs(ANT_DIR, mode=0o700, exist_ok=True); os.chmod(ANT_DIR, 0o700)
        return os.path.isdir(ANT_DIR) and not os.path.islink(ANT_DIR)
    except Exception: return False

def _ant_run(args, profile=ANT_PROFILE, timeout=20):
    b = _ant_bin()
    if not b or not _PROF_RE.fullmatch(profile or ""): return None
    try: return subprocess.run([b] + list(args) + ["--profile", profile], env=_ant_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except Exception: return None

_PROF_RE = re.compile(r"kkc-admin(?:-[0-9]{1,2})?")
_ORG_RE = re.compile(r"[A-Za-z0-9_-]{1,80}")

def _ant_status(profile=ANT_PROFILE):
    """→ {"in": 로그인됐나, "exp": 토큰 끝} · 못 읽으면 None. ant auth status 는 요청을 보내지 않고 토큰도 찍지 않는다."""
    r = _ant_run(["auth", "status", "--format", "json"], profile)
    if r is None or r.returncode != 0: return None
    try: j = json.loads(r.stdout or "")
    except Exception: return None
    if not isinstance(j, dict): return None
    cd = str(j.get("config_dir") or "")
    if cd and os.path.realpath(cd) != os.path.realpath(ANT_DIR): return None   # 다른 자리의 로그인을 읽었다 — 판정하지 않는다
    oid = str(j.get("organization_id") or "")
    return {"in": bool(j.get("credential")), "exp": str(j.get("expires_at") or ""), "org": oid if _ORG_RE.fullmatch(oid) else ""}   # org: 로그인한 조직 id(관리 API 를 못 쓰는 로그인도 어느 조직인지는 안다)

def _ant_token(profile=ANT_PROFILE):
    """접근 토큰(필요하면 ant 가 새로 받는다) → "" 이면 로그인이 없거나 끝났다. ⛔돌려받은 값은 요청 머리에만 쓴다."""
    r = _ant_run(["auth", "print-credentials", "--access-token"], profile, timeout=30)
    if r is None or r.returncode != 0: return ""
    t = (r.stdout or "").strip()
    return t if (20 <= len(t) <= 4096 and not any(c in t for c in " \t\r\n\"'")) else ""

def _iso(ts): return datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def _ts(s):
    try: return datetime.datetime.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc).timestamp()
    except Exception: return None

def _jload(p):
    try:
        j = json.load(open(p))
        return j if isinstance(j, dict) else None
    except Exception: return None

def _jsave(p, obj):
    """나만 읽는 파일로 통째 바꾸기(요청마다 다른 임시 파일)."""
    if not _ant_dir_ok(): return False
    try: os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
    except Exception: return False
    tmp = "%s.%d.%s.tmp" % (p, os.getpid(), secrets.token_hex(4))
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w") as f: json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, p); return True
    except Exception:
        try: os.unlink(tmp)
        except Exception: pass
        return False

_ADM_LOCK = threading.Lock()

def _admins():
    """관리자 로그인 프로필 → {"org", "name", "t"} · 처음 판(프로필 하나 · admins.json 없음)은 kkc-admin 을 조직 모름으로 본다."""
    j = _jload(ADMINS_F) or {}
    p = j.get("profiles") if isinstance(j.get("profiles"), dict) else {}
    out = {k: v for k, v in p.items() if _PROF_RE.fullmatch(k) and isinstance(v, dict)}
    if not out and os.path.isfile(os.path.join(ANT_DIR, "configs", ANT_PROFILE + ".json")): out[ANT_PROFILE] = {"org": "", "name": "", "t": 0}
    return out

def _admin_set(profile, org, name):
    """그 프로필이 가리키는 조직을 적는다 — 같은 조직을 가리키던 다른 프로필은 목록에서 뺀다(같은 조직을 두 번 세지 않게)."""
    with _ADM_LOCK:
        a = _admins()
        for k in [k for k, v in a.items() if k != profile and org and v.get("org") == org]: a.pop(k, None)
        a[profile] = {"org": org or "", "name": (name or "")[:80], "t": int(time.time())}
        return _jsave(ADMINS_F, {"profiles": a})

def _new_profile():
    a = _admins()
    if ANT_PROFILE not in a: return ANT_PROFILE
    for n in range(2, 100):
        p = "%s-%d" % (ANT_PROFILE, n)
        if p not in a: return p
    return ""

class _CostErr(Exception):
    def __init__(self, code, why): Exception.__init__(self, why); self.code = code; self.why = why

def _api_get(tok, path, params=()):
    """관리 API GET 한 번 → dict · 실패는 _CostErr(HTTP 번호 · 짧은 까닭만 — 응답 본문 · 예외 글은 옮기지 않는다)."""
    url = ANT_API.rstrip("/") + path + (("?" + urllib.parse.urlencode(list(params))) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok, "anthropic-version": "2026-10-21",
                                               "anthropic-beta": _BETA, "accept": "application/json", "user-agent": "credit-meter/1"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r: j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e: raise _CostErr(e.code, "HTTP %d" % e.code)
    except Exception as e: raise _CostErr(0, "연결 실패(%s)" % type(e).__name__)
    if not isinstance(j, dict): raise _CostErr(0, "응답 꼴이 달라요")
    return j

def _cents(v):
    """금액 글(센트 · 십진 문자열) → Decimal · 빠졌거나 숫자가 아니거나 무한이면 오류(빈 칸을 0 으로 세지 않는다)."""
    try: d = decimal.Decimal(str(v))
    except Exception: raise _CostErr(0, "금액 꼴이 달라요")
    if not d.is_finite() or v is None or v == "": raise _CostErr(0, "금액 꼴이 달라요")
    return d

def _cost_get(tok, params):
    """한 범위의 비용(센트 Decimal)과 data_refreshed_at → (센트, 그 값 문자열|None). 쪽(next_page)을 따라가며 더한다 · 410(쪽 표가 낡음)은 처음부터 한 번 더."""
    for _again in range(2):
        total = decimal.Decimal(0); fresh = None; page = None; restart = False
        for _ in range(60):
            try: j = _api_get(tok, "/v1/organizations/analytics/cost", list(params) + ([("page", page)] if page else []))
            except _CostErr as e:
                if e.code == 410: restart = True; break
                raise
            rows = j.get("data")
            if rows is None: rows = []
            if not isinstance(rows, list): raise _CostErr(0, "응답 꼴이 달라요")
            for row in rows:
                if not isinstance(row, dict): raise _CostErr(0, "금액 꼴이 달라요")
                cst = row.get("cost") if isinstance(row.get("cost"), dict) else row
                if "amount" not in cst: raise _CostErr(0, "금액 꼴이 달라요")
                if str(cst.get("currency") or "USD").upper() != "USD": raise _CostErr(0, "달러가 아닌 금액이에요")
                total += _cents(cst.get("amount"))
            fresh = j.get("data_refreshed_at") or fresh
            if j.get("has_more"):
                if not j.get("next_page"): raise _CostErr(0, "다음 쪽 표가 없어요")   # 첫 쪽만 더해 「정상」으로 내지 않는다
                page = str(j["next_page"]); continue
            return total, fresh
        if not restart: raise _CostErr(0, "쪽이 너무 많아요")
    raise _CostErr(410, "HTTP 410")

def _spans(a, b):
    """[a, b) 를 비용 보고 요청 조각으로 → [(시작, 끝, 칸)] · 칸 없이 물으면 양 끝이 시(時)로 내려가므로 시 경계 밖은 1분 칸으로 묻는다
    (그냥 묻으면 기준 시각 앞 비용까지 빼거나 마지막 한 시간을 빠뜨린다) · 칸 없는 조각은 31일까지(보고 한도).
    1분 칸도 양 끝이 분으로 내려가므로 조각은 분 경계로 맞추고, 한 분을 다 못 채운 조각(내리면 시작 = 끝)은 묻지 않는다(그 분은 다음 재기에 든다)."""
    H = 3600; M = 60; out = []
    a = (int(a) // M) * M; b = (int(b) // M) * M      # 분 경계(기준은 저장할 때 이미 분으로 내린다 · _credit_set)
    if b <= a: return out
    h1 = -(-a // H) * H; h2 = (b // H) * H
    if h1 >= h2: return [(a, b, "1m")]
    if a < h1: out.append((a, h1, "1m"))
    s = h1
    while s < h2:
        e = min(s + 31 * 86400, h2); out.append((s, e, None)); s = e
    if h2 < b: out.append((h2, b, "1m"))
    return out

def _spent_cents(tok, a, b):
    total = decimal.Decimal(0); fresh = None
    for s, e, w in _spans(a, b):
        p = [("starting_at", _iso(s)), ("ending_at", _iso(e))]
        if w: p += [("time_bucket_width", w), ("limit", "1000")]
        c, f = _cost_get(tok, p)
        total += c
        if f and (w is None or not fresh): fresh = f   # 시 단위 조각의 값을 믿는다(1분 칸은 빈 범위면 null)
    return total, fresh

def _org_now(tok):
    """지금 로그인이 가리키는 조직 (id, 이름)(GET /v1/organizations/me) — 못 읽으면 ("", "") (기준 잔액이 다른 조직 비용으로 깎이지 않게)."""
    try: j = _api_get(tok, "/v1/organizations/me")
    except _CostErr as e:
        if e.code in (401, 403): raise
        return "", ""
    v = str(j.get("id") or "")
    return (v, str(j.get("name") or "")[:80]) if _ORG_RE.fullmatch(v) else ("", "")

def _base_path(org): return os.path.join(CREDITS_D, org + ".json")

def _base_migrate():
    """옛 판 credit.json(한 조직) → credits/<그 조직>.json · 조직을 모르면 그대로 둔다(관리자 조직을 알게 되면 그때 옮긴다)."""
    j = _jload(CREDIT_F)
    if not j: return
    org = str(j.get("org") or "")
    if not _ORG_RE.fullmatch(org): return
    if not os.path.exists(_base_path(org)) and not _jsave(_base_path(org), j): return
    try: os.replace(CREDIT_F, CREDIT_F + ".migrated")
    except Exception: pass

def _base_load(org):
    if not _ORG_RE.fullmatch(org or ""): return None
    j = _jload(_base_path(org))
    if not j: return None
    try:
        bc = float(j.get("base_cents")); ba = float(j.get("base_at")); tc = float(j.get("total_cents") or 0); ex = float(j.get("expires_at") or 0)
        if not all(math.isfinite(x) for x in (bc, ba, tc, ex)) or bc < 0 or ba <= 0: return None
        return {"base_cents": bc, "base_at": ba, "total_cents": max(tc, bc), "expires_at": ex, "org": org, "org_name": str(j.get("org_name") or "")[:80],
                "rolled": int(j.get("rolled") or 0), "day": int(j.get("day") or 0) or _month_day(ex)}
    except Exception: return None

def _base_save(org, base_cents, base_at, total_cents, expires_at, org_name="", rolled=0, day=0):
    if not _ORG_RE.fullmatch(org or ""): return False
    return _jsave(_base_path(org), {"base_cents": round(base_cents, 2), "base_at": int(base_at), "total_cents": round(total_cents, 2), "expires_at": int(expires_at),
                                    "org": org, "org_name": org_name or "", "rolled": int(rolled or 0), "day": int(day or _month_day(expires_at))})

def _month_day(ts): return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).day if ts else 0

def _add_month(ts, day=0):
    ""
    d = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc)
    y, m = (d.year + (1 if d.month == 12 else 0)), (1 if d.month == 12 else d.month + 1)
    import calendar as _cal
    return d.replace(year=y, month=m, day=min(day or d.day, _cal.monthrange(y, m)[1])).timestamp()

def _roll(base, now):
    """끝나는 날(만료 · 초기화)이 지났으면 새 달 전체 금액으로 넘긴다 → (기준, 넘겼나). 크레딧은 달마다 새로 들어오고 남은 것은 넘어가지 않는다(공식 안내).
    전체 금액을 모르면(0) 넘기지 않는다(expired 로 둔다)."""
    if not base or not base["expires_at"] or now < base["expires_at"] or base["total_cents"] <= 0: return base, False
    b = dict(base); n = 0
    while b["expires_at"] <= now and n < 24:
        b["base_cents"] = b["total_cents"]; b["base_at"] = b["expires_at"]; b["expires_at"] = _add_month(b["expires_at"], b.get("day") or 0); n += 1
    b["rolled"] = int(now)
    with _SET_LOCK:
        cur = _base_load(base["org"])
        if cur and cur["base_at"] == base["base_at"]:
            _base_save(b["org"], b["base_cents"], b["base_at"], b["total_cents"], b["expires_at"], b["org_name"], b["rolled"], b.get("day") or 0)
    return b, True

def _measure_one(profile, info):
    """관리자 로그인 하나(= 조직 하나)의 남은 금액 → {"profile", "org", "org_name", "state", …}."""
    now = time.time()
    out = {"profile": profile, "org": info.get("org") or "", "org_name": info.get("name") or "", "at": int(now)}
    st = _ant_status(profile)
    if st is None: out.update({"state": "error", "why": "로그인 상태를 못 읽었어요"}); return out
    if not st["in"]: out["state"] = "login"; return out
    if st.get("org") and not out["org"]: out["org"] = st["org"]
    tok = _ant_token(profile)
    if not tok: out.update({"state": "login", "why": "로그인이 끝났어요"}); return out
    try:
        org, name = _org_now(tok)
        if org:
            out["org"] = org; out["org_name"] = name or out["org_name"]
            if org != info.get("org") or (name and name != info.get("name")): _admin_set(profile, org, name)
            _base_migrate()
        if not out["org"]: out.update({"state": "error", "why": "조직을 못 읽었어요"}); return out
        base = _base_load(out["org"])
        if base: out.update(_base_view(base))
        if not base: out["state"] = "nobase"; return out
        base, rolled = _roll(base, now)
        if rolled: out.update(_base_view(base)); out["rolled"] = 1
        elif base.get("rolled"): out["rolled"] = 1
        if base["expires_at"] and now >= base["expires_at"]: out["state"] = "expired"; return out
        if base["base_at"] > now + 120: out.update({"state": "error", "why": "기준 시각이 지금보다 뒤예요(시계를 확인해 주세요)"}); return out
        spent, fresh = _spent_cents(tok, base["base_at"], now)
    except _CostErr as e:
        if e.code == 401: out.update({"state": "login", "why": "로그인이 끝났어요"})
        elif e.code == 403: out.update({"state": "noadmin", "why": "관리자 권한이 없어요"})
        else: out.update({"state": "error", "why": e.why})
        return out
    finally: tok = ""
    sc = spent.quantize(decimal.Decimal(1), rounding=decimal.ROUND_HALF_UP)        # 쓴 돈을 먼저 센트로 맞추고 남은 = 기준 − 그것(두 숫자가 1센트 어긋나지 않게)
    lc = decimal.Decimal(str(round(base["base_cents"], 2))) - sc
    fts = _ts(fresh) if fresh else None
    out.update({"state": "ok", "spent": float(sc / 100), "left": float((lc / 100).quantize(decimal.Decimal("0.01"), rounding=decimal.ROUND_HALF_UP)), "fresh": int(fts) if fts else 0})
    if not _spans(base["base_at"], now): out["short"] = 1                         # 기준 바로 뒤(한 분이 안 지남) — 비용을 한 번도 안 물었다 · 곧 다시 잰다
    return out

def _base_view(b):
    return {"base": round(b["base_cents"] / 100, 2), "base_at": int(b["base_at"]), "total": round(b["total_cents"] / 100, 2), "exp": int(b["expires_at"]) if b["expires_at"] else 0}

def _measure():
    """조직마다 남은 금액 → {"state": "none" · "login" · "ok", "orgs": [조직마다 dict]} — none = ant 없음 · login = 관리자 로그인이 하나도 없음."""
    now = time.time()
    if not _ant_bin(): return {"state": "none"}
    if _default_dir(ANT_DIR): return {"state": "error", "why": "로그인 자리가 기본 자리예요(허브 전용 폴더로 바꿔 주세요)", "at": int(now), "orgs": []}
    adm = _admins()
    if not adm: return {"state": "login", "at": int(now), "orgs": []}
    orgs = []; seen = set()
    for p, info in sorted(adm.items(), key=lambda kv: -int(kv[1].get("t") or 0)):   # 같은 조직이면 새로 로그인한 쪽
        d = _measure_one(p, info)
        if d.get("org") and d["org"] in seen: continue
        if d.get("org"): seen.add(d["org"])
        orgs.append(d)
    return {"state": "ok", "at": int(now), "orgs": orgs}

def _same_base(a, b):
    return bool(a and b) and a.get("base") == b.get("base") and a.get("base_at") == b.get("base_at")

def _refresh():
    with _CREDIT_LOCK: g0 = _CREDIT["gen"]
    try: d = _measure()
    except Exception as e: d = {"state": "error", "why": "재기 실패(%s)" % type(e).__name__, "at": int(time.time()), "orgs": []}
    with _CREDIT_LOCK:
        _CREDIT["busy"] = False
        if _CREDIT["gen"] != g0:              # 도는 사이 잔액 맞추기 · 로그인이 있었다 — 옛 기준으로 잰 값은 버리고 다음 부름에 바로 다시
            _CREDIT["t"] = 0.0; return
        old = {o.get("org") or o.get("profile"): o for o in ((_CREDIT["d"] or {}).get("orgs") or [])}
        orgs = []
        for o in (d.get("orgs") or []):       # 한 번 못 읽었다고 숫자를 지우지 않는다 — 같은 기준의 앞 값에만 「갱신 실패」
            k = old.get(o.get("org") or o.get("profile"))
            if o.get("state") == "error" and k and k.get("state") == "ok" and _same_base(k, o):
                k = dict(k); k["stale"] = 1; k["why"] = o.get("why") or ""; o = k
            orgs.append(o)
        if "orgs" in d: d = dict(d, orgs=orgs)
        _CREDIT["d"] = d; _CREDIT["t"] = time.time()
        if any(o.get("short") for o in orgs): _CREDIT["t"] -= (_TTL - 60)          # 1분 뒤 다시
        if orgs and all(o.get("state") == "ok" and not o.get("stale") for o in orgs): _CREDIT["ok_t"] = _CREDIT["t"]

def _login_busy():
    """관리자 로그인이 정말 도는 중인가 — 상태 dict 만 믿지 않고 그 창이 아직 살아 있는 🔑login 인지 · 10분 안인지 본다(창이 사라졌으면 상태를 비운다)."""
    try:
        import wt_acct as A
        S = A._login_state
        if S.get("kind") != "ant" or not S.get("win"): return False
        pn = A._login_pane(S["win"])
        if pn.get("name") == "🔑login" and not pn.get("dead") and time.time() - float(S.get("t0") or 0) < 600: return True
        if S.get("kind") == "ant": S["kind"] = None; S["win"] = None
        return False
    except Exception: return False

def _credit_info(force=False):
    """허브 /account 에 붙일 값 — 낡았으면 뒤에서 다시 재고 지금 가진 값을 바로 돌려준다(응답을 붙잡지 않는다). 처음이면 {"state": "busy"}."""
    now = time.time()
    if force:
        with _CREDIT_LOCK:
            if now - _CREDIT.get("ft", 0.0) < _FORCE_MIN: force = False
            else: _CREDIT["ft"] = now
    lb = _login_busy()
    with _CREDIT_LOCK:
        d = _CREDIT["d"]; age = now - _CREDIT["t"]
        good = bool(d) and bool(d.get("orgs")) and all(o.get("state") == "ok" and not o.get("stale") for o in d["orgs"])
        ttl = _TTL if good else _RETRY
        if (force or d is None or age >= ttl) and not _CREDIT["busy"] and not lb:   # 관리자 로그인 중엔 재지 않는다(토큰을 새로 받으면 「다시 로그인 됐나」 판정이 흔들린다)
            _CREDIT["busy"] = True
            threading.Thread(target=_refresh, daemon=True).start()
        if d is None: return {"state": "busy", "orgs": []}
        r = dict(d); r["orgs"] = [dict(o) for o in (d.get("orgs") or [])]
        if _CREDIT["busy"]: r["busy"] = 1
    for o in r["orgs"]:                        # 재 둔 값이 그 사이 끝나는 날을 지났으면 남은 금액으로 보이지 않게(다음 재기에 새 달로 넘긴다)
        if o.get("state") == "ok" and o.get("exp") and now >= o["exp"]:
            for k in ("left", "spent", "stale", "fresh", "short"): o.pop(k, None)
            o["state"] = "expired"
    return r

def _credit_forget():
    """로그인 · 잔액 맞추기 뒤 — 앞 값을 버리고 다음 부름에 바로 다시 잰다(도는 재기는 세대가 달라 결과를 버린다)."""
    with _CREDIT_LOCK: _CREDIT["t"] = 0.0; _CREDIT["gen"] += 1; _CREDIT["d"] = None

def _credit_drop(profile):
    """허브 「이 로그인 빼기」 — 남은 금액을 못 읽는 관리자 로그인(개인 콘솔 계정 · 관리자 아님 · 다른 조직)을 목록에서 빼고 그 로그인을 지운다(ant auth logout · 허브 전용 폴더 안만)."""
    if not _PROF_RE.fullmatch(profile or ""): return {"ok": False, "error": "어느 로그인인지 몰라요"}
    with _ADM_LOCK:
        a = _admins()
        if profile not in a and not os.path.isfile(os.path.join(ANT_DIR, "configs", profile + ".json")): return {"ok": False, "error": "그 로그인이 없어요"}
        r = _ant_run(["auth", "logout"], profile)
        try: os.unlink(os.path.join(ANT_DIR, "configs", profile + ".json"))   # 설정(비밀 아님)도 지운다 — 남으면 옛 판 대체(kkc-admin)로 다시 잡힌다
        except FileNotFoundError: pass
        except Exception: return {"ok": False, "error": "지우지 못했어요"}
        a.pop(profile, None)
        if not _jsave(ADMINS_F, {"profiles": a}): return {"ok": False, "error": "저장하지 못했어요"}
    _credit_forget()
    return {"ok": True, "logout": 1 if (r is not None and r.returncode == 0) else 0}

_AMT = re.compile(r"\$?(?:\d{1,3}(?:,\d{3})+|\d{1,6})(?:\.\d{1,2})?")   # 1234.5 · 1,234.50 · $199.70 (「199,70」 · 「1e2」 · 소수 셋째 자리는 받지 않는다)

def _credit_set(dollars, exp=None, org="", total=None):
    """허브 「잔액 맞추기」 — 그 조직 콘솔에 보이는 남은 크레딧(달러)을 지금 시각(분으로 내림)의 기준으로 · exp(초 · 선택)는 끝나는 날(만료 · 초기화).
    조직은 관리자 로그인으로 아는 조직만 · 하나뿐이면 안 줘도 된다. 만료를 안 주면 앞 만료를 지킨다 · 앞 만료가 이미 지났으면 새 만료를 받아야 한다 ·
    하루 안쪽 차이는 같은 달로 본다(초가 깎여 「새 달」로 읽던 것)."""
    s = str(dollars or "").strip()
    if not _AMT.fullmatch(s): return {"ok": False, "error": "금액을 숫자로 넣어 주세요 · 예: 199.70"}
    v = float(s.lstrip("$").replace(",", ""))
    if not (0 <= v <= 100000): return {"ok": False, "error": "금액이 너무 커요"}
    tv = None
    if total not in (None, ""):
        ts_ = str(total).strip()
        if not _AMT.fullmatch(ts_): return {"ok": False, "error": "한 달 크레딧을 숫자로 넣어 주세요 · 예: 200"}
        tv = float(ts_.lstrip("$").replace(",", ""))
        if not (0 < tv <= 100000): return {"ok": False, "error": "한 달 크레딧이 이상해요"}
    adm = _admins(); known = {i.get("org"): i.get("name") or "" for i in adm.values() if i.get("org")}
    org = str(org or "")
    if not org:
        if len(known) != 1: return {"ok": False, "error": "어느 조직인지 몰라요 · 그 조직 카드에서 맞춰 주세요"}
        org = next(iter(known))
    if org not in known: return {"ok": False, "error": "관리자 로그인한 조직이 아니에요"}
    now = time.time()
    with _SET_LOCK:
        old = _base_load(org) or {}
        oex = float(old.get("expires_at") or 0); ex = oex
        if exp not in (None, ""):
            try: ex = float(exp)
            except Exception: return {"ok": False, "error": "만료 날짜 꼴이 달라요"}
            if not math.isfinite(ex) or ex <= now or ex > now + 400 * 86400: return {"ok": False, "error": "끝나는 날짜는 오늘 뒤 · 400일 안으로 넣어 주세요"}
        elif oex and oex <= now: return {"ok": False, "error": "크레딧 기간이 끝났어요 · 새 끝나는 날짜를 넣어 주세요"}
        elif not oex: return {"ok": False, "error": "끝나는 날짜(만료 · 초기화)를 넣어 주세요"}
        same = bool(oex) and abs(ex - oex) < 86400
        if same: ex = oex
        tc = max(float(old.get("total_cents") or 0), v * 100) if (same and old) else v * 100   # 끝나는 날이 바뀌면(새 달) 전체도 새로
        if tv is not None: tc = max(tv * 100, v * 100)
        if not _base_save(org, v * 100, (int(now) // 60) * 60, tc, ex, known.get(org) or old.get("org_name") or "", day=(old.get("day") or 0) if same else 0): return {"ok": False, "error": "저장하지 못했어요"}
    _credit_forget()
    return {"ok": True}

# ── 관리자 로그인(허브 계정 시트 「관리자 로그인」) — 계정 추가와 같은 🔑login 창 · 같은 잠금(_ACCT_LOCK) · 같은 취소 표(tok) ──
_OK_WORDS = ("logged in", "login successful", "successfully")
_BAD_WORDS = ("invalid", "failed", "error")
_LOGIN_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"

def _credit_login_start(org=""):
    """관리자 로그인 시작 — org 를 주면 그 조직의 프로필로 다시 로그인(없으면 새 프로필 · 조직마다 하나)."""
    import wt_acct as A
    from wt_pane import respawn as _rsp
    b = _ant_bin()
    if not b: return {"ok": False, "error": "이 기기에는 ant 가 없어요"}
    if not A._ACCT_LOCK.acquire(blocking=False): return {"ok": False, "error": "다른 로그인이 진행 중이에요 · 잠시 뒤 다시 해 주세요"}
    try:
        if not _ant_dir_ok(): return {"ok": False, "error": "로그인 폴더를 쓸 수 없어요"}
        adm = _admins()
        prof = next((p for p, i in adm.items() if org and i.get("org") == org), "") or _new_profile()
        if not prof: return {"ok": False, "error": "관리자 로그인이 너무 많아요"}
        for _ in range(50):                  # 뒤에서 도는 재기가 끝난 뒤 앞 상태를 읽는다(그 재기가 토큰을 새로 받아 「바뀜」으로 읽히지 않게)
            with _CREDIT_LOCK:
                if not _CREDIT["busy"]: break
            time.sleep(0.5)
        st0 = _ant_status(prof)
        tw = A._login_win_target()
        if not tw or A._login_pane(tw).get("name") != "🔑login": return {"ok": False, "error": "로그인 창 생성 실패"}
        # env -i: tmux 전역 환경 · 서버 환경의 다른 자격(ANTHROPIC_* · 연동 변수)이 하나도 넘어가지 않게 필요한 것만 다시 넣는다
        # --no-browser: 주소만 찍는다(이 맥 크롬이 스스로 열리지 않게) · --admin: 기본 범위 + org:admin(비용 보고에 필요 · 콘솔 관리자일 때만 서버가 준다)
        cmd = ("clear; exec env -i HOME=%s PATH=%s TERM=xterm-256color LANG=en_US.UTF-8 BROWSER=true ANTHROPIC_CONFIG_DIR=%s %s auth login --no-browser --admin --profile %s"
               % (shlex.quote(HOME), _LOGIN_PATH, shlex.quote(ANT_DIR), shlex.quote(b), prof))
        ok, tw, _why = _rsp(TMUX, SOCK, tw, HOME, cmd, run=subprocess.run, name="🔑login")
        if not ok: return {"ok": False, "error": "로그인 시작 실패"}
        S = A._login_state
        S["label"] = None; S["win"] = tw; S["tok"] = secrets.token_hex(8); S["relogin"] = False; S["console"] = False; S["cancel"] = None
        S["kind"] = "ant"; S["t0"] = time.time(); S["profile"] = prof; S["before"] = (st0 or {}).get("exp") if (st0 or {}).get("in") else None
        S["was_in"] = bool((st0 or {}).get("in")) or st0 is None             # 앞 상태를 못 읽었으면 「이미 로그인돼 있었다」 쪽으로 본다(성공은 종료 코드 0 이 정한다)
        url = ""
        for _ in range(10):
            time.sleep(1)
            url = A._extract_auth_url(A._cap_pane(tw))
            if url: break
        if not url:                          # 주소를 못 읽었으면 그 창을 닫고 상태를 비운다(남겨 두면 뒤 재기가 계속 멈췄다)
            A._login_win_close(tw)
            S["win"] = None; S["tok"] = None; S["kind"] = None; S["before"] = None
            return {"ok": False, "error": "인증 URL을 못 읽음 — 다시 시도해 주세요"}
        return {"ok": True, "url": url, "tok": S["tok"], "credit": 1}
    finally: A._ACCT_LOCK.release()

def _credit_login_code(code, tok=""):
    import wt_acct as A
    code = (code or "").strip()
    if not code or len(code) > 500 or any(c in code for c in " \t\r\n;|&`$'\"<>"):
        return {"ok": False, "error": "코드 형식 오류"}
    if not A._ACCT_LOCK.acquire(blocking=False): return {"ok": False, "error": "코드를 확인하는 중이에요 · 잠시만 기다려 주세요"}
    try:
        S = A._login_state; tw = S.get("win"); prof = S.get("profile") or ANT_PROFILE
        if S.get("kind") != "ant" or not tw: return {"ok": False, "restart": 1, "error": "진행 중인 관리자 로그인이 없어요 · 처음부터 다시 해 주세요"}
        if not tok or tok != S.get("tok"): return {"ok": False, "restart": 1, "error": "다른 곳에서 새 로그인을 시작했어요 · 처음부터 다시 해 주세요"}   # 허브 두 대가 겹칠 때
        def end(msg, close=True):
            if close: A._login_win_close(tw)
            S["win"] = None; S["kind"] = None; S["tok"] = None; S["before"] = None; S["cancel"] = None
            return {"ok": False, "restart": 1, "error": msg}
        pn = A._login_pane(tw)
        if pn.get("name") != "🔑login": return end("로그인 창이 닫혔어요 · 처음부터 다시 해 주세요", close=False)
        if pn.get("dead"): return end("로그인이 끝나 있어요(시간 초과·거부) · 처음부터 다시 해 주세요")
        if pn.get("panes", 1) != 1: return end("로그인 창이 나뉘어 있어요 · 처음부터 다시 해 주세요")   # 나눈 창이면 코드가 다른 칸에 들어간다
        if pn.get("mode"): subprocess.run([TMUX, "-L", SOCK, "send-keys", "-X", "-t", tw, "cancel"], capture_output=True, timeout=3); time.sleep(0.05)
        bf = S.get("before")
        try:
            subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tw, "-l", "--", code], capture_output=True, timeout=3)
            subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tw, "C-m"], capture_output=True, timeout=3)
        except Exception: return {"ok": False, "error": "코드 전송 실패"}
        def dead_rc():   # 끝난 로그인 창의 종료 코드(ant 는 성공 0 · 거부 1) — 살아 있거나 못 읽으면 None
            try:
                r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tw, "#{window_id}\t#{pane_dead}\t#{pane_dead_status}"], capture_output=True, text=True, timeout=4)
                f = (r.stdout or "").strip().split("\t")
                return int(f[2]) if (r.returncode == 0 and len(f) == 3 and f[0] == tw and f[1] == "1" and f[2].lstrip("-").isdigit()) else None
            except Exception: return None
        # ★성공 = ant 가 종료 코드 0 으로 끝남 + 상태가 로그인됨(+ 다시 로그인이면 토큰 끝이 바뀜) — 살아 있는 동안의 상태 변화만으로는 성공이라 하지 않는다
        ok = False; err = ""
        for i in range(30):
            time.sleep(1)
            pn = A._login_pane(tw)
            if pn.get("name") != "🔑login": err = "로그인 창이 닫혔어요 · 처음부터 다시 해 주세요"; break
            if not pn.get("dead"): continue
            rc = dead_rc()
            if rc is None: continue
            if rc != 0: err = "코드가 거부됐어요 · 처음부터 다시 해 주세요"; break
            st = _ant_status(prof) or {}
            if st.get("in") and (not bf or st.get("exp") != bf or not S.get("was_in")): ok = True
            else: err = "로그인이 확인되지 않아요 · 처음부터 다시 해 주세요"
            break
        if ok:
            S["win"] = None; S["tok"] = None; S["kind"] = None; S["before"] = None; S["cancel"] = None
            A._login_win_close(tw)
            org = name = ""
            t = _ant_token(prof)                 # 이 로그인이 어느 조직인가 — 조직마다 하나로 적는다(같은 조직을 가리키던 앞 프로필은 목록에서 뺀다)
            if t:
                try: org, name = _org_now(t)
                except _CostErr: org = name = ""
                finally: t = ""
            _admin_set(prof, org, name)
            _base_migrate()
            _credit_forget()
            return {"ok": True, "credit": 1, "org_name": name}
        if err: return end(err, close=(err.find("닫혔") < 0))
        if S.get("cancel") and S.get("cancel") == S.get("tok"): return end("취소했어요")   # 확인 중에 온 취소
        return {"ok": False, "error": "확인이 늦어요 · 잠시 뒤 다시 눌러 주세요"}
    finally: A._ACCT_LOCK.release()
