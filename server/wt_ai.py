"""codex · Antigravity(agy) 계정 여러 개. 계정마다 폴더를 따로 둔다(codex = CODEX_HOME · agy = HOME).
  ~/.kkc-code/ai-homes/<codex|agy>/<이름>/ 그 계정의 폴더(0700) · 「기본」은 원래 자리(~/.codex · ~)
  ~/.kkc-code/ai-homes/active.json 지금 쓰는 계정(빈 글 = 기본)
토큰은 화면 · 로그 · 응답에 싣지 않는다. 같은 계정을 두 폴더에 담지 않는다(갱신 토큰이 서로를 무효로 만든다)."""
import base64, json, os, pty, re, secrets, select, shutil, signal, subprocess, threading, time
from wt_base import HOME, OPLOG

_AI_ROOT = os.path.join(HOME, ".kkc-code", "ai-homes")
_AI_KINDS = ("codex", "agy")
_AI_NAME = {"codex": "Codex", "agy": "Antigravity"}
_AI_TTL = 900                    # 로그인 시도 하나의 상한(초) — codex 코드가 15분짜리다
_AI_FLOW = {}                    # 표(tok) → 진행 중인 로그인
_AI_LOCK = threading.RLock()      # 표 · 마지막 옮기기 · 지금 쓰는 계정 — 취소와 「로그인 끝남」이 엇갈리지 않게 한 자물쇠로
_AI_START_LK = threading.Lock()  # 로그인 시작은 한 번에 하나(같은 이름을 두 번 누른 것이 둘 다 뜨지 않게)
_AI_USE = {}                     # agy 폴더 → (잰 때, {"s","w","sr","wr"}) · codex 는 기록에서 바로 읽는다
_AI_CODEX_LINKS = ("config.toml", "AGENTS.md", "skills", "prompts", "rules")          # 새 codex 폴더가 원래 설정을 같이 쓰게(기록 · 로그인만 따로)
_AI_AGY_SSH = "127.0.0.1 0 127.0.0.1 0"                                                # agy 가 키체인 대신 파일에 담게 하는 표시(_ai_env 설명)
_AI_AGY_SKIP = ("Library", ".kkc-code", "Desktop", "Documents", "Downloads", "Pictures", "Movies", "Music", "Public", "Applications", "Google Drive", "gdrive")
#   새 agy 홈에는 **작업 폴더만** 잇는다 — 점으로 시작하는 것(설정 · 비밀 자리)은 하나도 잇지 않는다(그 홈에서 쓴 설정이 원래 설정을 덮는다) · .kkc-code 은 이 폴더를 품고 있어
#   이으면 제자리로 도는 고리가 된다 · 보호 폴더는 권한 창을 띄울 수 있다.

def _ai_bin(kind):
    if os.environ.get("WT_AI_BIN"): return shutil.which(kind, path=os.environ["WT_AI_BIN"]) or ""      # 시험용 가짜 CLI 폴더(진짜 로그인을 부르지 않게)
    return shutil.which(kind, path=os.pathsep.join(["/opt/homebrew/bin", "/usr/local/bin", os.path.join(HOME, ".local", "bin"), os.environ.get("PATH", "")] if kind == "codex"
                                                   else [os.path.join(HOME, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin", os.environ.get("PATH", "")])) or ""
def _ai_cfg():
    """active.json 통째(다른 열쇠 · agy_auto 까지) — 쓸 때 이것을 고쳐 쓴다(옛 판은 두 열쇠만 다시 써서 「알아서 고르기」 값을 지웠다)."""
    try: d = json.load(open(os.path.join(_AI_ROOT, "active.json"), encoding="utf-8"))
    except Exception: d = {}
    return d if isinstance(d, dict) else {}
def _ai_active():
    d = _ai_cfg()
    return {k: (str(d.get(k) or "") if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(d.get(k) or "")) else "") for k in _AI_KINDS}
def _ai_dir(kind, label):
    """그 계정의 폴더 — 이름이 빈 글이면 원래 자리."""
    if not label: return os.path.join(HOME, ".codex") if kind == "codex" else HOME
    return os.path.join(_AI_ROOT, kind, label)
def _ai_home(kind):
    """지금 쓰는 계정의 폴더 — 고른 계정의 로그인 파일이 없으면 원래 자리로(지운 계정을 가리킨 채 서지 않게)."""
    d = _ai_dir(kind, _ai_active()[kind])
    return d if _ai_in(kind, d) else _ai_dir(kind, "")
def _ai_agy_fs(d):
    ""
    b = os.path.join(d, ".gemini", "antigravity-cli", "antigravity-oauth-token"); return b, b + "-unified", b + "-unified-session"
def _ai_authf(kind, d):
    """그 폴더의 로그인 파일(지금 쓰는 자리)."""
    if kind == "codex": return os.path.join(d, "auth.json")
    old, new, mark = _ai_agy_fs(d); return new if os.path.exists(mark) else old
def _ai_in(kind, d):
    """그 폴더에 로그인이 있나. 원래 홈의 agy 는 키체인에 담으므로 표시만 있어도 있는 것이다."""
    return os.path.isfile(_ai_authf(kind, d)) or (kind == "agy" and os.path.realpath(d) == os.path.realpath(HOME) and os.path.exists(_ai_agy_fs(d)[2]))
def _ai_env(kind, d):
    """그 폴더로 CLI 를 띄울 환경값 — 셀 표시(TMUX 등)와 브라우저 열기는 뺀다."""
    e = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "WEBTERM_NOTIFY", "CODEX_HOME", "OPENAI_API_KEY", "GEMINI_API_KEY")}
    e["PATH"] = os.pathsep.join([os.path.join(HOME, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    e.update(KKC_NO_HOOKS="1", BROWSER="/usr/bin/true", TERM="dumb", NO_COLOR="1")
    if kind == "codex": e["CODEX_HOME"] = d; e["HOME"] = HOME; return e
    for k in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"): e.pop(k, None)
    e["HOME"] = d
    if os.path.realpath(d) != os.path.realpath(HOME): e["SSH_CONNECTION"] = _AI_AGY_SSH
    return e
def _ai_jwt(t):
    try: p = str(t).split(".")[1]; return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    except Exception: return {}
def _ai_who(kind, d):
    """그 폴더에 로그인한 계정 → (대조용 id, 메일). 못 읽으면 ("", ""). ★토큰이 든 파일이다 — 여기서 꺼낸 것 말고는 아무것도 밖으로 내지 않는다."""
    try: a = json.load(open(_ai_authf(kind, d), encoding="utf-8"))
    except Exception: a = {}
    if not isinstance(a, dict) or (not a and not _ai_in(kind, d)): return "", ""
    if kind == "codex":
        t = a.get("tokens") if isinstance(a.get("tokens"), dict) else {}
        j = _ai_jwt(t.get("id_token") or ""); i, em = str(t.get("account_id") or j.get("sub") or ""), str(j.get("email") or "")
        return (i + "|" + em if i or em else ""), em                                    # 둘 다 모르면 「모름」 — 모르는 계정끼리 같다고 하지 않는다
    em = str(a.get("id_token_email") or "") or _ai_agy_mail(d); return em.lower(), em
_AI_MAIL = {}                    # agy 폴더 → (로그인 파일들의 시각, 메일, 잰 때)
def _ai_agy_mail(d):
    """로그인 파일에 메일이 없을 때(새 방식 · 키체인) — agy 에게 묻는다(「Signed in as …」 · 1~2초). 로그인이 바뀌기 전까지 기억한다 · 못 얻으면 10분 뒤 다시."""
    st = tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in _ai_agy_fs(d)); v = _AI_MAIL.get(d)
    if v and v[0] == st and (v[1] or time.time() - v[2] < 600): return v[1]
    em = ""
    try:
        r = subprocess.run([_ai_bin("agy"), "login", "--status"], capture_output=True, text=True, timeout=20, env=_ai_env("agy", d), cwd="/", stdin=subprocess.DEVNULL, start_new_session=True)
        m = re.search(r"Signed in as (\S+@[^\s()]+)", r.stdout or ""); em = m.group(1).rstrip(".") if m else ""
        if not em and r.returncode == 0:                                     # 「Signed in (Google OAuth).」 로만 답하면 사용량을 한 번 물어 그 기록의 메일을 본다(그 기록은 바로 지운다)
            import tempfile
            fd, lf = tempfile.mkstemp(prefix="agymail-"); os.close(fd)
            try:
                subprocess.run([_ai_bin("agy"), "--log-file", lf, "-p", "/usage"], capture_output=True, timeout=40, env=_ai_env("agy", d), cwd="/", stdin=subprocess.DEVNULL, start_new_session=True)
                m = re.search(r"email=(\S+@[^\s,]+)", open(lf, encoding="utf-8", errors="replace").read()); em = m.group(1) if m else ""
            finally: os.remove(lf)
    except Exception: pass
    _AI_MAIL[d] = (tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in _ai_agy_fs(d)), em, time.time()); return em
def _ai_codex_use(d):
    """codex 사용량 — 그 폴더 기록의 마지막 한도 줄(앱이 쓴 것 포함) → {"s","w","sr","wr"}(쓴 % · 초기화 epoch). 지금 로그인한 계정이 만든 세션만 본다."""
    import datetime as _dt
    files = []
    for k in range(8):
        x = _dt.date.today() - _dt.timedelta(days=k); dd = os.path.join(d, "sessions", "%04d" % x.year, "%02d" % x.month, "%02d" % x.day)
        try: files += [os.path.join(dd, f) for f in os.listdir(dd) if f.endswith(".jsonl")]
        except Exception: pass
    try: files.sort(key=os.path.getmtime, reverse=True)
    except Exception: return {}
    me = _ai_who("codex", d)[0].split("|")[0]; now = time.time(); n = 0; out = {}
    for f in files[:60]:
        if n >= 12: break
        try:
            with open(f, "rb") as fh:
                ca = str((json.loads(fh.readline() or b"{}").get("payload") or {}).get("creator_account_id") or "")
                if me and ca and ca != me: continue
                n += 1; sz = os.path.getsize(f); fh.seek(max(0, sz - 400000)); buf = fh.read()
        except Exception: continue
        for ln in reversed(buf.split(b"\n")):
            if b"usage limit" in ln and b"try again at" in ln and not out.get("until"):
                from wt_bulk import _relay_codex_again
                t = _relay_codex_again(ln)
                if t > now: out["until"] = int(t)
                continue
            if b'"rate_limits"' not in ln: continue
            try: rl = (json.loads(ln).get("payload") or {}).get("rate_limits")
            except Exception: continue
            if not isinstance(rl, dict): continue
            for w in ("primary", "secondary"):
                x = rl.get(w) if isinstance(rl.get(w), dict) else {}
                try: up, ra, mn = float(x.get("used_percent")), float(x.get("resets_at") or 0), float(x.get("window_minutes") or 0)
                except Exception: continue
                k = ("s" if mn <= 1440 else "w") if mn > 0 else ("w" if ra - now > 86400 else "s")   # 창 길이를 모르면 초기화까지 남은 시간으로
                if k not in out: out[k] = 0 if (ra and ra < now) else int(round(up)); out[k + "r"] = int(ra) if ra > now else 0
            if "w" in out or ("s" in out and n >= 3): return out              # 5시간만 적힌 줄이면 주간이 적힌 더 옛 줄도 본다(세 기록까지)
    return out
def _ai_agy_use(d, wait=False):
    """Antigravity 사용량 — 「agy -p /usage」(묶음 · 한도 이름 · 남은 % · 초기화)를 5분 기억한다. 몇 초 걸려 목록을 부를 때는 뒤에서 잰다(wait=False → 지난 값)."""
    v = _AI_USE.get(d)
    if v and time.time() - v[0] < 300: return v[1]
    def go():
        old = dict(v[1]) if v else {}; new = {}
        try:
            r = subprocess.run([_ai_bin("agy"), "-p", "/usage"], capture_output=True, text=True, timeout=60, env=_ai_env("agy", d), cwd="/", stdin=subprocess.DEVNULL, start_new_session=True)
            new = _ai_agy_parse(r.stdout) if r.returncode == 0 else {}
            if new: new["raw"] = (r.stdout or "")[:8000]
        except Exception: pass
        # 못 재면 옛 값을 새로 잰 것처럼 두지 않는다 — 70초 뒤 다시 잰다
        _AI_USE[d] = (time.time(), new) if new else (time.time() - 230, old)
    if wait: go(); return _AI_USE[d][1]
    _AI_USE[d] = (time.time() - 230, v[1] if v else {})                     # 겹쳐 띄우지 않게 — 70초(조회 상한 60초보다 길게) 안에는 다시 안 띄운다
    threading.Thread(target=go, daemon=True).start(); return v[1] if v else {}
def _ai_agy_parse(txt):
    ""
    out = {}; g = {}
    for ln in str(txt or "").splitlines():
        f = [x.strip() for x in ln.split("\t")]
        if len(f) < 3: continue
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", f[2])
        if not m: continue
        k = "s" if re.search(r"5[ -]?h|five|hour|5시간", f[1], re.I) else ("w" if re.search(r"week|주간", f[1], re.I) else "")
        if not k: continue
        v = int(round(100 - float(m.group(1)))); out[k] = max(out.get(k, 0), v)
        gk = "cla" if re.search(r"claude|gpt", f[0], re.I) else ("gem" if re.search(r"gemini", f[0], re.I) else "")
        if gk: g.setdefault(gk, {})[k] = v
    if g: out["g"] = g
    return out
def _ai_pick_mod():
    """고르는 규칙(셀 도구 폴더의 agy 계정 고르기 파일) — 없으면 None(그 기기엔 「알아서 고르기」가 없다 · 공개판도). 바뀌면 다시 읽는다."""
    return None   # 공개판: 계정 고르기 도구가 없다(알아서 고르기 스위치도 안 보인다)
    try: mt = os.path.getmtime(p)
    except OSError: return None
    c = _AI_PICK.get("m")
    if c and c[0] == mt: return c[1]
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("agy_pick_hub", p); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
    except Exception: return None
    _AI_PICK["m"] = (mt, m); return m
_AI_PICK = {}
def _ai_auto():
    """「알아서 고르기」 — 안 정했으면 켬(agy_pick.auto 와 같은 규칙)."""
    return str(_ai_cfg().get("agy_auto", 1)) != "0"
def _ai_agy_next(rows, qs):
    ""
    m = _ai_pick_mod()
    if not m: return {}
    try: last = m._last()
    except Exception: last = {}
    ok = {}
    for r in rows:
        if r.get("in") and qs.get(r["key"]):
            try: ok[r["key"]] = bool(m.sync(r["key"]))
            except Exception: ok[r["key"]] = False
    out = {}
    for gk, grp in (("gem", "gemini models"), ("cla", "claude and gpt models")):
        sc = {}
        for r in rows:
            try: sc[r["key"]] = m.left(qs.get(r["key"]), grp) if ok.get(r["key"]) else None
            except Exception: sc[r["key"]] = None
        try: lb = m.choose(sc, last)
        except Exception: lb = None
        if lb is not None: out[gk] = lb
    return out
def _ai_labels(kind):
    try: return sorted(x for x in os.listdir(os.path.join(_AI_ROOT, kind)) if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", x) and _ai_in(kind, os.path.join(_AI_ROOT, kind, x)))
    except Exception: return []
def _ai_eff(kind):
    """실행기들이 실제로 쓰는 계정의 이름(_ai_home 과 같은 규칙) — 아무 로그인도 없으면 None."""
    a = _ai_active()[kind]
    if a and _ai_in(kind, _ai_dir(kind, a)): return a
    return "" if _ai_in(kind, _ai_dir(kind, "")) else None
def _ai_list():
    """허브 계정 시트가 그릴 목록(비밀값 없음). 「지금 씀」은 실행기가 실제로 쓸 계정에만 붙는다."""
    act = {k: _ai_eff(k) for k in _AI_KINDS}; out = {}; qs = {}
    for k in _AI_KINDS:
        b = _ai_bin(k); rows = []
        for lb in [""] + _ai_labels(k):
            d = _ai_dir(k, lb); on = _ai_in(k, d)
            if not lb and not on and (not b or _ai_labels(k)): continue          # 원래 자리에 로그인이 없으면 줄을 안 만든다(다른 계정만 쓰는 기기)
            u = (_ai_codex_use(d) if k == "codex" else (_ai_agy_use(d) if b else {})) if on else {}
            rows.append({"key": lb, "email": _ai_who(k, d)[1], "in": 1 if on else 0, "active": 1 if act[k] == lb else 0, "s": u.get("s"), "w": u.get("w"), "sr": u.get("sr") or 0, "wr": u.get("wr") or 0, "until": u.get("until") or 0})
            if k == "agy" and u.get("g"): rows[-1]["g"] = u["g"]
            if k == "agy" and u.get("raw") and _ai_pick_mod():
                try: qs[lb] = _ai_pick_mod().parse(u["raw"])
                except Exception: pass
        out[k] = {"bin": 1 if b else 0, "rows": rows}
    pm = _ai_pick_mod()
    if pm and out["agy"]["bin"]:
        try: last = pm._last()
        except Exception: last = {}
        for r in out["agy"]["rows"]:
            if last.get(r["key"]): r["last"] = int(last[r["key"]])
        out["agy"]["pick"] = 1; out["agy"]["auto"] = 1 if _ai_auto() else 0
        if out["agy"]["auto"] and len([r for r in out["agy"]["rows"] if r["in"]]) > 1: out["agy"]["next"] = _ai_agy_next(out["agy"]["rows"], qs)
    return out
def _ai_save_active(kind, label, key=None):
    """지금 쓰는 계정(또는 key 로 다른 열쇠 하나)을 적는다 — 나머지 열쇠는 그대로 둔다."""
    with _AI_LOCK:
        os.makedirs(_AI_ROOT, mode=0o700, exist_ok=True); d = _ai_cfg(); d[key or kind] = label
        t = os.path.join(_AI_ROOT, "active.json.tmp%d" % threading.get_ident())
        with open(t, "w", encoding="utf-8") as f: json.dump(d, f)
        os.replace(t, os.path.join(_AI_ROOT, "active.json"))
    try:
        from wt_bulk import _RELAY_CX; _RELAY_CX.update(t=0)                  # codex 이어받기 판정(60초 기억)도 새 계정으로
    except Exception: pass
def _ai_use_set(kind, label):
    if kind not in _AI_KINDS: return 400, {"err": "모르는 서비스예요"}
    if label and label not in _ai_labels(kind): return 404, {"err": "그 계정이 없어요"}
    if not label and not _ai_in(kind, _ai_dir(kind, "")): return 409, {"err": "원래 자리에 로그인이 없어요"}
    _ai_save_active(kind, label); return 200, {"ok": 1}
def _ai_prep(kind, d):
    """새 계정 폴더가 하던 일을 그대로 할 수 있게 채운다(로그인 · 기록만 따로). 이미 있으면 그대로. codex 는 원래 설정을 링크로, agy 는 작업 폴더만 링크 · 설정은 **복사**."""
    src = _ai_dir(kind, "")
    if kind == "codex": pairs = [(os.path.join(src, n), os.path.join(d, n)) for n in _AI_CODEX_LINKS]
    else:
        try: tops = [n for n in os.listdir(src) if not n.startswith(".") and n not in _AI_AGY_SKIP and os.path.isdir(os.path.join(src, n))]
        except Exception: tops = []
        pairs = [(os.path.join(src, n), os.path.join(d, n)) for n in tops]
        try:
            a, b = os.path.join(src, ".gemini", "config"), os.path.join(d, ".gemini", "config")
            if os.path.isdir(a) and not os.path.lexists(b): shutil.copytree(a, b, symlinks=True)
        except Exception: pass
        try:   # agy 설정(비밀 자리 읽기 거부 · 웹 읽기 허용) — 없으면 그 계정은 보호 없이 돈다 · 부를 때마다 agy_pick.sync 가 다시 맞춘다(바뀐 설정 따라가기)
            a, b = os.path.join(src, ".gemini", "antigravity-cli", "settings.json"), os.path.join(d, ".gemini", "antigravity-cli", "settings.json")
            if os.path.isfile(a) and not os.path.lexists(b):
                os.makedirs(os.path.dirname(b), mode=0o700, exist_ok=True); shutil.copyfile(a, b); os.chmod(b, 0o600)
        except Exception: pass
        try:
            if os.path.isfile(os.path.join(src, ".gitconfig")) and not os.path.lexists(os.path.join(d, ".gitconfig")): shutil.copyfile(os.path.join(src, ".gitconfig"), os.path.join(d, ".gitconfig"))
        except Exception: pass
    for a, b in pairs:
        try:
            if os.path.lexists(a) and not os.path.lexists(b): os.symlink(a, b)
        except Exception: pass
# ── 로그인 한 번 ── codex: 주소 + 일회용 코드를 보여 주고 사람이 넣으면 CLI 가 스스로 끝난다 · agy: 주소로 로그인한 뒤 나온 코드를 붙여 넣는다
_AI_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
def _ai_kill(f):
    """그 시도의 CLI 를 묶음째 끝낸다 — 이미 끝났으면 손대지 않는다(번호가 남에게 다시 쓰였을 수 있다). pty 는 읽는 실(_ai_read)이 닫는다."""
    p = f["p"]
    if p.poll() is not None: return
    for sg, w in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
        try: os.killpg(p.pid, sg)
        except Exception: pass
        try: p.wait(w); return
        except Exception: pass
def _ai_drop(tok):
    with _AI_LOCK:
        f = _AI_FLOW.pop(tok, None)
        if f and f["st"] not in ("ok", "fail"): f["st"] = "drop"                 # 이 뒤에 CLI 가 로그인을 마쳐도 자리로 옮기지 않는다(_ai_finish)
    if f:
        _ai_kill(f); shutil.rmtree(f["tmp"], ignore_errors=True)
def _ai_sweep():
    """15분 넘은 시도를 걷는다(창을 닫아 버린 것) — 끝난 것도 결과를 1분 보여 준 뒤 지운다. 서버가 다시 뜨며 주인을 잃은 임시 폴더도 30분 뒤 지운다."""
    now = time.time()
    for k in _AI_KINDS:
        try: olds = [x for x in os.listdir(os.path.join(_AI_ROOT, k)) if x.startswith(".new-") and x[5:] not in _AI_FLOW]
        except Exception: olds = []
        for x in olds:
            p = os.path.join(_AI_ROOT, k, x)
            try:
                if now - os.path.getmtime(p) > 1800: shutil.rmtree(p, ignore_errors=True)
            except Exception: pass
    for k, f in list(_AI_FLOW.items()):
        if now - f["t"] > _AI_TTL + 30 or (f["st"] in ("ok", "fail") and now - f.get("end", now) > 60): _ai_drop(k)
def _ai_start(kind, label, relogin=False):
    """로그인 시작 → (code, {"ok","tok","url","code"(codex),"exp","how"}). 새 로그인은 임시 폴더에서 하고, 성공한 뒤에만 자리로 옮긴다(그만둬도 쓰던 로그인이 안 다친다)."""
    if kind not in _AI_KINDS: return 400, {"err": "모르는 서비스예요"}
    label = str(label or "")
    if label and not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", label): return 400, {"err": "이름은 영문 · 숫자 · - · _ 만 (1~40자)"}
    if not _AI_START_LK.acquire(blocking=False): return 409, {"err": "로그인을 시작하는 중이에요 · 잠시만 기다려 주세요"}
    try: return _ai_start_in(kind, label, relogin)
    finally: _AI_START_LK.release()
def _ai_start_in(kind, label, relogin):
    if not label and not relogin: return 400, {"err": "이름이 필요해요"}
    if label and relogin and label not in _ai_labels(kind): return 404, {"err": "그 계정이 없어요"}
    if label and not relogin and label in _ai_labels(kind): return 409, {"err": "같은 이름이 있어요 · 다른 이름으로 해 주세요"}
    b = _ai_bin(kind)
    if not b: return 409, {"err": "이 기기에 %s 가 없어요" % _AI_NAME[kind]}
    _ai_sweep()
    for k, f in list(_AI_FLOW.items()):
        if f["kind"] == kind and f["st"] not in ("ok", "fail"): _ai_drop(k)          # 같은 서비스의 앞 시도는 접는다(시트를 닫고 다시 연 것)
    tok = secrets.token_hex(12); tmp = os.path.join(_AI_ROOT, kind, ".new-" + tok)
    os.makedirs(os.path.join(_AI_ROOT, kind), mode=0o700, exist_ok=True); os.mkdir(tmp, 0o700); os.chmod(_AI_ROOT, 0o700)
    if kind == "agy": os.makedirs(os.path.join(tmp, ".gemini", "antigravity-cli"), mode=0o700)
    home = _ai_dir(kind, "") if kind == "agy" and not label else tmp            # 「기본」 agy 를 다시 로그인할 땐 원래 홈에서 바로 — 로그인이 키체인에 있어 파일만 바꿔 끼워선 옛 로그인이 이긴다(성공해야 저장되므로 그만둬도 그대로)
    m, s = pty.openpty()
    try:
        import fcntl, struct, termios
        fcntl.ioctl(s, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 4000, 0, 0))          # 긴 주소가 줄바꿈으로 쪼개지지 않게
    except Exception: pass
    try: p = subprocess.Popen([b, "login", "--device-auth"] if kind == "codex" else [b, "login", "--no-browser"], stdin=s, stdout=s, stderr=s, env=_ai_env(kind, home), cwd="/", start_new_session=True, close_fds=True)
    except Exception as ex:
        os.close(m); os.close(s); shutil.rmtree(tmp, ignore_errors=True); return 500, {"err": "로그인을 시작하지 못했어요(%s)" % type(ex).__name__}
    os.close(s)
    f = {"kind": kind, "label": label, "re": bool(relogin), "tmp": tmp, "home": home, "p": p, "fd": m, "t": time.time(), "st": "start", "buf": "", "msg": ""}
    with _AI_LOCK: _AI_FLOW[tok] = f
    threading.Thread(target=_ai_read, args=(f,), daemon=True).start()
    t0 = time.time()
    while time.time() - t0 < 25:
        tx = _AI_ANSI.sub("", f["buf"]).replace("\r", "\n")
        u = re.search(r"https://(?:auth\.openai\.com|accounts\.google\.com)/\S+", tx); c = re.search(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b", tx)
        if u and (c or kind == "agy"):
            f["st"] = "wait"; return 200, {"ok": 1, "tok": tok, "url": u.group(0), "code": c.group(0) if kind == "codex" else "", "exp": int(f["t"] + _AI_TTL), "how": "wait" if kind == "codex" else "paste"}
        if p.poll() is not None: break
        time.sleep(0.2)
    _ai_drop(tok); return 502, {"err": "로그인 주소를 못 받았어요 · 잠시 뒤 다시 해 주세요"}
def _ai_read(f):
    """CLI 가 찍는 글을 모으고, 끝나면 마무리한다. pty 는 이 실만 닫는다(다른 실이 닫으면 그 번호를 받은 남의 파일을 읽게 된다)."""
    while True:
        try:
            r, _, _ = select.select([f["fd"]], [], [], 1.0)
            if r:
                d = os.read(f["fd"], 65536)
                if not d: break
                f["buf"] = (f["buf"] + d.decode("utf-8", "replace"))[-20000:]
        except (OSError, ValueError): break
        if f["p"].poll() is not None and not r: break
    with _AI_LOCK:
        try: os.close(f["fd"])
        except Exception: pass
        f["fd"] = -1
    try: f["p"].wait(5)
    except Exception: _ai_kill(f)
    _ai_finish(f)
def _ai_finish(f):
    """CLI 가 끝났다 — 로그인됐고 그사이 취소되지 않았으면 자리로 옮긴다(자물쇠 안에서 · 취소와 엇갈리지 않게)."""
    with _AI_LOCK:
        if f["st"] not in ("start", "wait"): shutil.rmtree(f["tmp"], ignore_errors=True); return
        try: st, msg = _ai_place(f)
        except Exception as ex: st, msg = "fail", "저장하지 못했어요(%s)" % type(ex).__name__
        _ai_log(f, st, msg)
        shutil.rmtree(f["tmp"], ignore_errors=True)                              # 로그인 정보를 임시 폴더에 남기지 않는다(성공 · 실패 · 같은 계정이라 거절한 것 모두)
        f.update(st=st, msg=msg, end=time.time(), link=_ai_link(f) if st != "ok" else "")
    if st != "ok": return
    _AI_USE.pop(_ai_dir(f["kind"], f["label"]), None)
    try: OPLOG.append({"t": int(time.time()), "m": "AI", "p": "%s 계정 %s · %s" % (_AI_NAME[f["kind"]], "다시 로그인" if f["re"] else "추가", f["label"] or "기본"), "c": 200})
    except Exception: pass
def _ai_put(src, dst):
    """로그인 파일을 자리에 — 처음부터 나만 읽는 파일로 쓰고 통째로 바꿔 끼운다."""
    os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True); t = "%s.new%d" % (dst, threading.get_ident())
    try:
        with open(src, "rb") as a: b = a.read()
        fd = os.open(t, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as w: w.write(b)
        os.replace(t, dst)
    finally:
        if os.path.exists(t): os.remove(t)
def _ai_put_login(kind, src, dst):
    """임시 폴더의 로그인을 자리에 — agy 는 쓰는 자리(옛 · 새)가 달라질 수 있어 한 벌로 맞추고 다른 쪽은 치운다(표시가 남으면 agy 가 빈 새 자리를 본다)."""
    if kind == "codex": _ai_put(_ai_authf(kind, src), _ai_authf(kind, dst)); return
    s, t = _ai_agy_fs(src), _ai_agy_fs(dst); new = os.path.exists(s[2])
    for i in ((1, 2) if new else (0,)): _ai_put(s[i], t[i])
    for i in ((0,) if new else (2, 1)):
        if os.path.exists(t[i]): os.remove(t[i])
_AI_WHY = ((r"no plan found", "이 구글 계정에는 쓸 수 있는 Antigravity 요금제가 없어요 · 요금제가 있는 구글 계정으로 다시 해 주세요"),
           (r"insufficient authentication scopes|insufficient scope", "구글 화면에서 권한을 다 허용하지 않으셨어요 · 다시 로그인하면서 권한 네모 칸을 모두 체크해 주세요"),
           (r"no refresh token", "구글이 로그인을 이어 쓸 권한을 안 줬어요 · 처음부터 다시 해 주세요"),
           (r"invalid_grant|token exchange failed|malformed auth", "코드가 맞지 않거나 이미 쓴 코드예요 · 처음부터 다시 해 주세요"),
           (r"login cancelled", "로그인을 그만뒀어요"), (r"couldn't save|failed to save", "로그인은 됐는데 저장하지 못했어요 · KKC CODE 셀에 알려 주세요"),
           (r"timed? ?out", "시간이 지났어요 · 처음부터 다시 해 주세요"), (r"verify your account", "구글이 이 계정의 본인 확인을 먼저 하라고 해요 · 아래에서 확인을 마친 뒤 「계정 추가」를 다시 해 주세요"),
           (r"ineligible|not eligible|blocked", "이 계정은 Antigravity 를 쓸 수 없는 계정이에요 · 다른 구글 계정으로 해 주세요"))
def _ai_said(f):
    ""
    L = [x.strip() for x in _AI_ANSI.sub("", f["buf"]).replace("\r", "\n").split("\n")]
    L = [x for x in L if re.match(r"(?i)error\b", x)] or [x for x in L if re.search(r"(?i)\bfail|denied|invalid", x)]
    return re.sub(r"[A-Za-z0-9_\-/+=.%]{24,}", "(가림)", re.sub(r"\S+@\S+", "(메일)", L[-1]))[:200] if L else ""
def _ai_link(f):
    """CLI 가 까닭과 함께 준 구글 주소(본인 확인 등) — 허브가 단추로 띄운다. 구글 주소만 · 기록(login.log)에는 안 남긴다(그 계정에 묶인 주소다)."""
    L = [x for x in _AI_ANSI.sub("", f["buf"]).replace("\r", "\n").split("\n") if re.match(r"(?i)\s*error\b", x)]
    m = re.search(r"https://(?:[a-z0-9-]+\.)*google\.com/[^\s()<>\"']*", L[-1]) if L else None
    return m.group(0) if m else ""
def _ai_why(f):
    s = _ai_said(f)
    for rx, ko in _AI_WHY:
        if re.search(rx, s, re.I): return ko
    return "로그인이 끝나지 않았어요 · " + ("로그인 프로그램의 말: " + s if s else "처음부터 다시 해 주세요")
def _ai_plans(f, n):
    """코드를 넣은 뒤(n 글자부터) agy 가 요금제를 고르라고 물으면 그 이름들 — 안 물었으면 []. (「Select a plan for …:」 번호 목록 「Enter plan number (1-2, or q to cancel):」 · 1.5.30 실물)"""
    m = re.search(r"Select a plan[^\n]*\n((?:[ \t]*\d+\.[^\n]*\n)+)\s*Enter plan number", _AI_ANSI.sub("", f["buf"][n:]).replace("\r\n", "\n").replace("\r", "\n"))
    return [re.sub(r"^\s*\d+\.\s*", "", x).strip()[:80] for x in m.group(1).strip("\n").split("\n")] if m else []
def _ai_log(f, st, msg):
    ""
    try:
        h = f["home"] if os.path.isdir(f["home"]) else _ai_dir(f["kind"], f["label"]); d = h if f["kind"] == "codex" else os.path.join(h, ".gemini", "antigravity-cli")
        fs = sorted(x for x in (os.listdir(d) if os.path.isdir(d) else []) if re.search(r"token|auth", x))
        ln = json.dumps({"t": time.strftime("%m-%d %H:%M:%S"), "kind": f["kind"], "label": f["label"] or "기본", "re": int(f["re"]), "st": st, "rc": f["p"].returncode, "files": fs, "msg": re.sub(r"\S+@\S+", "(메일)", msg) if st != "ok" else "", "said": _ai_said(f) if st != "ok" else ""}, ensure_ascii=False)
        p = os.path.join(_AI_ROOT, "login.log")
        try: old = open(p, encoding="utf-8").read().splitlines()[-99:]
        except Exception: old = []
        with open(p + ".tmp", "w", encoding="utf-8") as w: w.write("\n".join(old + [ln]) + "\n")
        os.replace(p + ".tmp", p)
    except Exception: pass
def _ai_place(f):
    k, tmp = f["kind"], f["home"]
    if f["p"].returncode != 0: return "fail", _ai_why(f)
    if not _ai_in(k, tmp): return "fail", "로그인은 됐는데 저장된 자리를 못 찾았어요 · KKC CODE 셀에 알려 주세요"   # 본체가 저장하는 자리를 또 바꾼 것이다(login.log 에 파일 이름이 남는다)
    who, em = _ai_who(k, tmp)
    if tmp == _ai_dir(k, ""): return "ok", em                                # 원래 홈에서 바로 로그인했다 — 옮길 것이 없다
    if who:                                                                  # 같은 계정이 다른 이름으로 있나(갱신 토큰 다툼)
        for lb in [""] + _ai_labels(k):
            if lb != f["label"] and _ai_who(k, _ai_dir(k, lb))[0] == who: return "fail", "이미 있는 계정이에요 · %s(%s)" % (lb or "기본", em or "메일 모름")
    dst = _ai_dir(k, f["label"]); none = _ai_eff(k) is None
    if f["re"]:
        if f["label"] and f["label"] not in _ai_labels(k): return "fail", "그사이 지운 계정이에요"
        _ai_put_login(k, tmp, dst)
    else:
        if os.path.lexists(dst): return "fail", "같은 이름이 있어요 · 다른 이름으로 해 주세요"
        os.rename(tmp, dst); _ai_prep(k, dst)
        if none: _ai_save_active(k, f["label"])                                  # 이 기기의 첫 로그인이다 — 바로 이 계정을 쓴다(안 고르면 실행기들이 로그인 없는 원래 자리를 본다)
    _AI_USE.pop(dst, None)
    return "ok", em
def _ai_flow(tok):
    _ai_sweep(); f = _AI_FLOW.get(str(tok or ""))
    if not f: return 404, {"st": "gone"}
    return 200, {"st": f["st"], "msg": f["msg"], "left": max(0, int(f["t"] + _AI_TTL - time.time()))}
def _ai_code(tok, code):
    """agy — 로그인 뒤 나온 코드(또는 돌아온 주소 전체)를 CLI 에 넣는다. 값은 어디에도 적지 않는다. 시도가 끝났으면 dead=1(허브가 목록으로 돌아간다)."""
    f = _AI_FLOW.get(str(tok or "")); code = str(code or "").strip()
    if not f or f["st"] != "wait": return 404, {"err": "로그인 시도가 끝났어요 · 처음부터 다시 해 주세요", "dead": 1}
    if not code or len(code) > 4000 or re.search(r"[\x00-\x1f\x7f]", code): return 400, {"err": "코드를 확인해 주세요"}
    r = _ai_type(f, code)
    if r is None: return 409, {"err": "로그인 시도가 끝났어요 · 처음부터 다시 해 주세요", "dead": 1}
    return _ai_after(f, r)
def _ai_type(f, s):
    """CLI 에 한 줄 넣는다 → 넣기 전 글자 수(그 뒤에 나온 말만 보려고) · 이미 끝났으면 None."""
    with _AI_LOCK:
        try:
            if f["fd"] < 0: return None
            n = len(f["buf"]); os.write(f["fd"], s.encode() + b"\n"); return n
        except Exception: return None
def _ai_after(f, n):
    """코드(또는 요금제 번호)를 넣은 뒤 — 끝남 · 요금제 고르기 · 틀린 코드 가운데 무엇인지 25초까지 본다. 요금제가 하나뿐이면 묻지 않고 고른다."""
    t0 = time.time()
    while time.time() - t0 < 25 and f["st"] == "wait":
        time.sleep(0.2); pl = _ai_plans(f, n)
        if len(pl) == 1:
            n = _ai_type(f, "1")
            if n is None: break
            continue
        if pl: f["plans"] = pl; return 200, {"ok": 1, "plans": pl}
        if re.search(r"(?i)invalid|incorrect|failed|try again", re.sub(r"(?m)^[IW]\d{4} .*$", "", _AI_ANSI.sub("", f["buf"][n:]))):   # 「W1214 … failed …」 같은 경고 줄은 틀린 코드가 아니다
            try: f["p"].wait(2)                                                  # 진짜 agy 는 틀린 코드에 곧 끝난다 — 끝났으면 아래에서 까닭을 말한다
            except Exception: return 409, {"err": "코드가 맞지 않아요 · 새 코드를 넣어 주세요"}
            for _ in range(20):
                if f["st"] != "wait": break
                time.sleep(0.1)
            break
    if f["st"] == "ok": return 200, {"ok": 1, "email": f["msg"]}
    if f["st"] == "wait": return 409, {"err": "확인이 늦어지고 있어요 · 새 코드로 다시 넣어 주세요"}
    return 409, {"err": f["msg"] or "로그인을 그만뒀어요", "dead": 1, "url": f.get("link") or ""}
def _ai_plan(tok, n):
    """요금제 고르기 — 사람이 고른 번호를 넣는다."""
    f = _AI_FLOW.get(str(tok or "")); pl = (f or {}).get("plans") or []
    if not f or f["st"] != "wait" or not pl: return 404, {"err": "로그인 시도가 끝났어요 · 처음부터 다시 해 주세요", "dead": 1}
    if not str(n).isdigit() or not 1 <= int(n) <= len(pl): return 400, {"err": "요금제를 골라 주세요"}
    f["plans"] = []; r = _ai_type(f, str(int(n)))
    if r is None: return 409, {"err": "로그인 시도가 끝났어요 · 처음부터 다시 해 주세요", "dead": 1}
    return _ai_after(f, r)
def _ai_remove(kind, label):
    """계정 지우기 — 로그인 정보는 지우고, codex 기록이 든 폴더는 이름만 바꿔 남긴다(.gone-…). 「기본」은 여기서 안 지운다."""
    if kind not in _AI_KINDS or not label or label not in _ai_labels(kind): return 404, {"err": "그 계정이 없어요"}
    d = _ai_dir(kind, label)
    for t, f in list(_AI_FLOW.items()):
        if f["kind"] == kind and f["label"] == label: _ai_drop(t)                # 이 계정을 다시 로그인하던 중이면 접는다(지운 계정이 되살아나지 않게)
    if _ai_active()[kind] == label:                                              # 쓰던 계정이면 기본으로 · 기본에 로그인이 없으면 남은 계정으로
        _o = [x for x in _ai_labels(kind) if x != label]
        _ai_save_active(kind, "" if _ai_in(kind, _ai_dir(kind, "")) or not _o else _o[0])
    _AI_USE.pop(d, None)
    try:
        # agy 는 logout 을 부르지 않는다 — 새 홈에는 원래 홈의 설정이 링크로 이어져 있다(파일만 지우면 이 기기에선 로그아웃이다)
        if kind == "codex": subprocess.run([_ai_bin(kind), "logout"], env=_ai_env(kind, d), capture_output=True, timeout=20, stdin=subprocess.DEVNULL, cwd="/", start_new_session=True)
    except Exception: pass
    try:
        for p in ([_ai_authf(kind, d)] if kind == "codex" else _ai_agy_fs(d)):
            if os.path.exists(p): os.remove(p)
    except FileNotFoundError: pass
    except Exception as ex: return 500, {"err": "로그인 정보를 못 지웠어요(%s)" % type(ex).__name__}
    try: os.rename(d, os.path.join(_AI_ROOT, kind, ".gone-%s-%d" % (label, int(time.time()))))
    except Exception: pass
    try: OPLOG.append({"t": int(time.time()), "m": "AI", "p": "%s 계정 지움 · %s" % (_AI_NAME[kind], label), "c": 200})
    except Exception: pass
    return 200, {"ok": 1}
def _ai_post(b):
    """POST /ai-acct — {op: start|code|plan|cancel|use|remove}. 인증 · Origin 은 서버 관문(GATED_POST)이 본다."""
    op, k, lb = str(b.get("op") or ""), str(b.get("kind") or ""), str(b.get("label") or "")
    if op == "start": return _ai_start(k, lb, bool(b.get("relogin")))
    if op == "code": return _ai_code(b.get("tok"), b.get("code"))
    if op == "plan": return _ai_plan(b.get("tok"), b.get("n"))
    if op == "cancel": _ai_drop(str(b.get("tok") or "")); return 200, {"ok": 1}
    if op == "use": return _ai_use_set(k, lb)
    if op == "auto":                                                         # 🔀 agy 알아서 고르기 켬/끔
        if k != "agy" or not _ai_pick_mod(): return 400, {"err": "이 기기엔 알아서 고르기가 없어요"}
        on = b.get("on") in (1, True, "1", "on", "true")                     # 문자열 "0" 을 켬으로 읽지 않게
        _ai_save_active(k, 1 if on else 0, key="agy_auto"); return 200, {"ok": 1, "auto": 1 if on else 0}
    if op == "remove": return _ai_remove(k, lb)
    return 400, {"err": "모르는 요청이에요"}

_LA_F = os.path.join(_AI_ROOT, "limit-ask.json")
_LA_ETA = 1800                   # 이만큼(초) 안에 찰 것 같으면 묻는다
_LA_MIN = 60                     # 이 %(쓴 양) 아래에선 속도가 빨라도 안 묻는다(막 초기화된 뒤의 몰아 쓰기)
_LA_H = {}                       # (계정, 종류) → {"k": 초기화 표, "p": [(잰 때, %)…]}
_LA = {"t": 0.0, "ask": None}
_LA_LK = threading.Lock()
_LA_KO = {"session": "5시간", "week": "주간"}
def _la_load():
    try: d = json.load(open(_LA_F, encoding="utf-8"))
    except Exception: d = {}
    return {"mute": d.get("mute") if isinstance(d.get("mute"), dict) else {}, "asked": d.get("asked") if isinstance(d.get("asked"), dict) else {}}
def _la_save(d):
    os.makedirs(_AI_ROOT, mode=0o700, exist_ok=True); now = time.time()
    d["asked"] = {k: v for k, v in d["asked"].items() if now - float(v or 0) < 9 * 86400}
    t = "%s.tmp%d" % (_LA_F, threading.get_ident())
    with open(t, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
    os.replace(t, _LA_F)
def _la_eta(h, now):
    """잰 값들 → 찰 때까지 남은 초(모르면 None). 마지막 45분에서 6분 넘게 벌어지고 2% 넘게 오른 구간의 속도로 본다. 마지막 값을 잰 뒤 지난 시간도 뺀다."""
    p = [x for x in h if now - x[0] <= 2700]
    if len(p) < 2 or now - p[-1][0] > 900: return None
    a, b = p[0], p[-1]
    if b[0] - a[0] < 360 or b[1] - a[1] < 2: return None
    return max(0.0, (100.0 - b[1]) / ((b[1] - a[1]) / (b[0] - a[0])) - (now - b[0]))
def _la_note(acc, now):
    """계정 하나의 새 값을 적는다 → [(종류, %, 남은 초, 초기화 표, 초기화 epoch)…] 가운데 곧 찰 것."""
    out = []
    for kd in ("session", "week"):
        v = acc.get(kd)
        if not isinstance(v, dict) or v.get("pct") is None: continue
        try: pct = float(v["pct"]); ts = float(acc.get("ts") or 0)
        except Exception: continue
        key = str(int(round(float(v.get("at") or 0) / 600.0)))                  # 초기화 시각(10분 단위) — 보이는 글은 하루 안으로 들면 날짜가 빠져 같은 한도가 다른 한도로 보인다
        h = _LA_H.setdefault((acc["label"], kd), {"k": key, "p": []})
        if h["p"] and (pct < h["p"][-1][1] - 1 or h["k"] != key): h["p"] = []                    # 초기화됐다 — 새로 잰다
        h["k"] = key
        if not h["p"] or ts > h["p"][-1][0]: h["p"].append((ts, pct)); h["p"] = h["p"][-60:]
        eta = _la_eta(h["p"], now)
        if pct < 100 and eta is not None and ((pct >= _LA_MIN and eta <= _LA_ETA) or (pct >= 97 and eta <= 4 * _LA_ETA)): out.append((kd, int(round(pct)), int(eta), key, int(v.get("at") or 0)))
    return out
def _la_usage():
    """계정마다 셀이 스스로 적어 둔 사용량(.claude.json · 일하는 동안 5분쯤마다 새로 적힌다)만 읽는다 — ⛔_usage_all 을 부르지 않는다:
    그건 값이 오래되면 계정마다 조회를 띄워, 1분마다 부르면 밤새 조회가 돈다(조회 제한에 걸린다)."""
    import datetime as _dt
    from wt_usage import _profiles_list, _read_cached_util
    out = []
    for lb, p in _profiles_list():
        cu = _read_cached_util(p)
        if not cu: continue
        e = {"label": lb, "ts": float(cu.get("fetchedAtMs") or 0) / 1000.0}
        try: u = (json.load(open(os.path.join(p, ".claude.json"), encoding="utf-8")).get("cachedUsageUtilization") or {}).get("utilization") or {}
        except Exception: u = {}
        for k, kk in (("session", "five_hour"), ("week", "seven_day")):
            v = cu.get(k)
            if not isinstance(v, dict) or v.get("pct") is None: continue
            try: at = int(_dt.datetime.fromisoformat(str((u.get(kk) or {}).get("resets_at") or "").replace("Z", "+00:00")).timestamp())
            except Exception: at = 0
            e[k] = {"pct": v["pct"], "at": at}
        out.append(e)
    return out
def _la_tick(now=None):
    """1분마다(_scheduler) — 곧 한도일 계정 하나를 골라 _LA["ask"] 에 둔다(허브가 /agent-state 로 받아 한 번 묻는다)."""
    real = now is None; now = now or time.time()
    if real and now - _LA["t"] < 55: return
    _LA["t"] = now
    _ai_sweep()                                                              # 닫아 버린 로그인 시도 · 주인 잃은 임시 폴더를 걷는다(시트를 안 열어도)
    near = []
    for a in _la_usage():
        if isinstance(a, dict) and a.get("label"):
            for kd, pct, eta, key, at in _la_note(a, now): near.append((eta, a["label"], kd, pct, key, at))
    if not near: _LA["ask"] = None; return
    d = _la_load(); near.sort(); ask = None; cells = None
    for eta, lb, kd, pct, key, at in near:
        rid = "%s|%s|%s" % (lb, kd, key)
        if d["mute"].get(lb) or d["asked"].get(rid): continue
        if cells is None:
            from wt_bulk import _bulk_cells
            cells = _bulk_cells()
        cs = [c for c in cells if c.get("live") == lb and not c.get("relay") and not c.get("resv") and (c.get("state") in ("working", "needs-input") or c.get("bg"))]
        if not cs: continue
        ask = {"id": rid, "label": lb, "kind": kd, "ko": _LA_KO[kd], "pct": pct, "eta": eta, "reset": at, "at": int(now), "cells": [{"name": c["name"], "wid": c["wid"]} for c in cs[:20]]}
        break
    with _LA_LK:                                                             # 셀 목록을 모으는 사이(tmux · ps) 닫거나 「묻지 않기」를 눌렀을 수 있다
        if ask:
            d = _la_load()
            if d["mute"].get(ask["label"]) or d["asked"].get(ask["id"]): ask = None
        _LA["ask"] = ask
def _la_post(b):
    """POST /limit-ask — {op: seen|mute|unmute, id, label}. seen = 이 한도에는 그만(닫음 · 예약함 둘 다)."""
    with _LA_LK: return _la_post_in(b)
def _la_post_in(b):
    op, lb = str(b.get("op") or ""), str(b.get("label") or "")[:40]; d = _la_load()
    if op in ("seen", "mute"):
        rid = str(b.get("id") or "")[:160]
        if rid: d["asked"][rid] = int(time.time())
        if op == "mute" and lb: d["mute"][lb] = int(time.time())
    elif op == "unmute": d["mute"].pop(lb, None)
    else: return 400, {"err": "모르는 요청이에요"}
    _la_save(d); a = _LA.get("ask")
    if a and (op != "unmute") and (a["id"] == b.get("id") or a["label"] == lb and op == "mute"): _LA["ask"] = None
    return 200, {"ok": 1, "mute": sorted(d["mute"])}
