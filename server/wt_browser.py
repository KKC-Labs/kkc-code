"""🌐 셀 브라우저 보기 · 이어받기 · 로그인 카드: 셀이 ego lite 로 일하는 브라우저 작업 공간을 허브가 보여 주고, 사용자가 누를 때만 이어받는다.
셀과 작업 공간은 그 셀 대화 기록 꼬리에서 ego-browser 를 부른 Bash 의 입력 · 결과로만 잇는다(남의 글을 읽은 결과는 보지 않는다).
⛔ 비밀값(비밀번호 · 인증 코드 · 사용자가 친 글)은 POST 본문 → 이 모듈 → 일회용 로컬 주소 → ego 스크립트 안에서만 쓴다.
   스크립트 소스 · 로그 · 파일 · 캡처에 남기지 않는다.
"""
import glob, http.client, http.server, json, os, re, secrets, shutil, socket, subprocess, threading, time, urllib.parse
from wt_base import AGENT_STATE_F, HOME, JOBS, SESS, SOCK, TMUX, _PROJDIR

_EB_CANDS = (os.environ.get("WT_EGO_BIN") or "", os.path.join(HOME, ".local", "bin", "ego-browser"), "/opt/homebrew/bin/ego-browser", "/usr/local/bin/ego-browser")
EB = next((p for p in _EB_CANDS if p and os.path.isfile(p) and os.access(p, os.X_OK)), "") or (shutil.which("ego-browser") or "")
_EB_LOCK = threading.Lock()      # ego 는 한 번에 하나
_EB_HLOCK = threading.Lock()     # 아래 상태 사전들(표 · 캡처 · 멈춤 · 셀 기억)
_EB_DIR = os.path.join(os.path.dirname(JOBS) if JOBS else HOME, "webterm-ebshot")
_EB_LIST = {"t": 0.0, "v": None}
_EB_SHOT = {}          # 공간 번호 → {"t", "path", "url", "title", "own", "vw"}
_EB_HELD = {}
_EB_GIVEN = {}         # 공간 번호 → 마지막 돌려준 시각(돌려준 뒤 늦게 끝난 되찾기가 표를 다시 쓰지 않게)
_EB_NOSHOT = {}        # 공간 번호 → 캡처 멈춤 끝 시각(로그인 · 인증 코드 · 글자를 넣는 동안)
_EB_SIDMAP = {}        # sid 앞 8자 → (공간 번호, 기록 파일 크기) — 한 번 찾은 공간을 기억(꼬리 밖으로 밀려도)
_EB_HOLD_TTL = int(os.environ.get("WT_EB_HOLD_TTL") or 600)     # 10분 손대지 않으면 놓는다(시험은 짧게)
_EB_OWN = ("agent", "agentDelegatedToUser", "user")
_EB_KEYS = ("Enter", "Backspace", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight")
_EB_RES_RE = re.compile(r'taskSpaceId["\']?\s*[:=]\s*(\d{1,6})')
_EB_CMD_RE = re.compile(r'(?:takeOverTaskSpace|claimTaskSpace|taskSpace)\(\s*(\d{1,6})\s*\)')


def _eb_once(values, wait):
    """비밀값을 ego 스크립트에 넘기는 일회용 로컬 주소 — 표가 맞는 첫 GET 한 번만 값을 주고 닫는다(ego 스크립트는 환경 변수를 못 받고 소스는 ego 가 남길 수 있다).
    _eb_run 이 **ego 잠금을 쥔 뒤** 만들고 실행이 끝나면 바로 버린다(잠금 밖에서 먼저 열면 기다리는 동안 닫혔다). 소켓은 3초에 끊는다(연결만 열고 안 보내도 안 선다)."""
    tok = secrets.token_urlsafe(18); box = {"v": dict(values), "done": False}
    class H(http.server.BaseHTTPRequestHandler):
        timeout = 3
        def do_GET(self):
            ok = (self.path == "/" + tok) and not box["done"]
            body = json.dumps(box["v"] if ok else {}).encode()
            if ok: box["done"] = True; box["v"] = {}
            self.send_response(200 if ok else 403); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *a): pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H); srv.timeout = 0.3
    end = time.time() + wait
    def loop():
        try:
            while not box["done"] and time.time() < end: srv.handle_request()
        finally:
            box["v"] = {}
            try: srv.server_close()
            except Exception: pass
    threading.Thread(target=loop, daemon=True).start()
    def drop(): box["done"] = True; box["v"] = {}
    return "http://127.0.0.1:%d/%s" % (srv.server_address[1], tok), drop


def _eb_run(src, timeout=8.0, pre=None, once=None, wait=True, after=None):
    """ego-browser nodejs 를 한 번(스크립트는 stdin) — 출력(stdout+stderr)의 마지막 JSON 줄. ego 가 없거나 실패하면 None.
    pre: 잠금을 쥔 뒤 다시 확인 — 거짓이면 실행하지 않고 {"skip": 1}(기다리는 동안 상황이 바뀐 것).
    once: 비밀값 묶음 — 잠금 안에서 일회용 주소를 만들어 스크립트의 __EB_ONCE__ 를 그 주소로 바꾸고, 끝나면 바로 버린다.
    wait=False: 보기 요청(목록 · 캡처) — ego 가 바쁘면 기다리지 않고 {"busy": 1}(로그인 25초 동안 허브 물음이 줄 서지 않게)."""
    if not EB: return None
    if not _EB_LOCK.acquire(blocking=wait): return {"busy": 1}
    try:
        if pre is not None and not pre(): return {"skip": 1}
        drop = None
        if once is not None:
            url, drop = _eb_once(once, timeout + 2)
            src = src.replace("__EB_ONCE__", json.dumps(url))
        try:
            env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "WEBTERM_NOTIFY")}
            r = subprocess.run([EB, "nodejs"], input=src, capture_output=True, text=True, timeout=timeout, env=env)
        except Exception:
            return None
        finally:
            if drop: drop()
            if after:   # 잠금을 놓기 **전에**(놓은 틈에 캡처가 끼지 않게)
                try: after()
                except Exception: pass
    finally:
        _EB_LOCK.release()
    for line in reversed(((r.stdout or "") + "\n" + (r.stderr or "")).splitlines()):
        line = line.strip()
        if line[:1] in "{[":
            try: return json.loads(line)
            except Exception: continue
    return None


def _eb_forget(alive_ids):
    """목록에서 사라진 공간의 표 · 캡처 · 멈춤 · 셀 기억을 치운다."""
    with _EB_HLOCK:
        for d in (_EB_HELD, _EB_SHOT, _EB_NOSHOT, _EB_GIVEN):
            for k in [k for k in d if k not in alive_ids and not _cb_is(k)]: d.pop(k, None)   # 크롬 엔진 공간(900000~)은 ego 목록에 없다 — 지우지 않는다
        for k in [k for k, v in _EB_SIDMAP.items() if v[0] not in alive_ids]: _EB_SIDMAP.pop(k, None)


def _eb_spaces(force=False):
    """작업 공간 목록 [{"id", "name", "own"}] — 3초 기억(잠금을 기다리는 동안 다른 요청이 새로 읽었으면 그것을 쓴다). 못 읽으면 None(「없음」과 가른다)."""
    t_ask = time.time()
    if not force and _EB_LIST["v"] is not None and t_ask - _EB_LIST["t"] < 3: return _EB_LIST["v"]
    v = _eb_run('const l = await listTaskSpaces(); console.log(JSON.stringify(l.map(s => ({ id: s.id, name: String(s.name || "").slice(0, 80), own: s.ownership }))));',
                pre=lambda: force or _EB_LIST["v"] is None or _EB_LIST["t"] < t_ask - 3, wait=force)
    if isinstance(v, dict) and (v.get("skip") or v.get("busy")): return _EB_LIST["v"]   # 바쁘면 기억된 목록(보기 요청)
    if not isinstance(v, list): return None
    out = []
    for s in v:
        try: out.append({"id": int(s.get("id")), "name": str(s.get("name") or "")[:80], "own": s.get("own") if s.get("own") in _EB_OWN else "agent"})
        except Exception: continue
    _EB_LIST.update(t=time.time(), v=out)
    _eb_forget({s["id"] for s in out})
    return out


def _eb_text(c):
    if isinstance(c, str): return c
    if isinstance(c, list): return "\n".join(_eb_text(x.get("text") if isinstance(x, dict) else x) for x in c)
    return ""


def _eb_space_of_sid(sid8):
    """그 세션(sid 앞 8자) 대화 기록 꼬리(2MB)에서 마지막 ego 작업 공간 번호. **명령에 ego-browser 가 든 Bash** 만 본다 —
    입력의 taskSpace(N) · takeOverTaskSpace(N) · claimTaskSpace(N) 와 그 결과의 taskSpaceId: N. 못 찾으면 전에 찾은 값(꼬리 밖으로 밀렸을 때). 없으면 None."""
    if not re.fullmatch(r"[0-9a-f]{8}", sid8 or ""): return None
    fs = glob.glob(os.path.join(_PROJDIR, "*", sid8 + "*.jsonl"))
    if not fs: return None
    f = max(fs, key=lambda p: os.path.getmtime(p))
    cap = 2 * 1024 * 1024
    try:
        size = os.path.getsize(f)
        with _EB_HLOCK: mem = _EB_SIDMAP.get(sid8)
        if mem and mem[1] == size: return mem[0]
        with open(f, "rb") as fh:
            fh.seek(max(0, size - cap)); tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    lines = tail.splitlines()
    if size > cap and lines: lines = lines[1:]   # 잘려 시작한 첫 줄은 버린다
    eb_ids, last = set(), None
    for ln in lines:
        if "ego-browser" not in ln and "tool_result" not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        content = ((o.get("message") or {}).get("content")) if isinstance(o, dict) else None
        if not isinstance(content, list): continue
        for c in content:
            if not isinstance(c, dict): continue
            if c.get("type") == "tool_use" and c.get("name") == "Bash":
                cmd = str((c.get("input") or {}).get("command") or "")
                if "ego-browser" in cmd:
                    eb_ids.add(c.get("id"))
                    for m in _EB_CMD_RE.finditer(cmd): last = int(m.group(1))
            elif c.get("type") == "tool_result" and c.get("tool_use_id") in eb_ids:
                for m in _EB_RES_RE.finditer(_eb_text(c.get("content"))): last = int(m.group(1))
    with _EB_HLOCK:
        if last is not None:
            _EB_SIDMAP[sid8] = (last, size)
            return last
        return mem[0] if mem else None


def _eb_cell_space(sid8):
    """대화 보기 카드용 — 그 셀의 공간이 지금 목록에 있으면 {"id", "name", "own"} · 없으면 None · 목록을 못 읽으면 {"err": "ego"}(허브는 그대로 둔다)."""
    cb = _cb_cell_space(sid8)   # 크롬 엔진 탭이 있으면 그것 — 없으면 ego 공간을 본다(셀을 하나씩 옮기는 동안 둘 다)
    if cb: return cb
    sp = _eb_space_of_sid(sid8)
    if sp is None: return None
    lst = _eb_spaces()
    if lst is None: return {"err": "ego"}
    return next((s for s in lst if s["id"] == sp), None)


def _eb_held_live(space_id):
    """살아 있는 표(10분 안) — 지난 것은 치운다. _EB_HLOCK 을 쥐고 부를 것."""
    h = _EB_HELD.get(space_id)
    if h and time.time() - h["t"] > _EB_HOLD_TTL:
        _EB_HELD.pop(space_id, None); h = None
    return h


def _eb_shot(space_id):
    """그 공간 활성 탭 캡처 → {"path", "url", "title", "own", "t", "vw", "held"} · 1초 기억. 넘김 · 사용자 공간 · 값을 넣는 동안은 **찍지 않고** 마지막 것.
    공간이 없으면 None."""
    try: space_id = int(space_id)
    except Exception: return None
    if _cb_is(space_id): return _cb_shot(space_id)
    now = time.time()
    with _EB_HLOCK:
        old = _EB_SHOT.get(space_id); held = 1 if _eb_held_live(space_id) else 0
    base = dict(old or {"path": "", "url": "", "title": "", "t": 0, "vw": [0, 0]})
    if old and now - old["t"] < 1.0: return dict(base, held=held)
    def quiet():
        with _EB_HLOCK: return _EB_NOSHOT.get(space_id, 0) > time.time()
    if quiet() and old: return dict(base, own=base.get("own") or "agent", held=held)   # 값을 넣는 중 — 목록도 묻지 않고 마지막 것(ego 차례를 기다리지 않는다)
    lst = _eb_spaces() or []
    sp = next((s for s in lst if s["id"] == space_id), None)
    if not sp: return None
    if sp["own"] != "agent" or quiet(): return dict(base, own=sp["own"], held=held)
    os.makedirs(_EB_DIR, exist_ok=True)
    path = os.path.join(_EB_DIR, "%d.jpg" % space_id); tmp = path + ".%s.tmp" % secrets.token_hex(4)   # 요청마다 다른 임시 이름
    def pre():   # 잠금을 쥔 뒤: 그 사이 값을 넣기 시작했거나 다른 요청이 방금 찍었으면 건너뛴다
        with _EB_HLOCK:
            if _EB_NOSHOT.get(space_id, 0) > time.time(): return False
            s = _EB_SHOT.get(space_id)
            return not (s and s["t"] > now)
    src = ("const fs = await import('node:fs'); const t = await taskSpace(%d); const tabs = await t.tabs(); const a = tabs.find(x => x.active) || tabs[0];"
           "if (!a) { console.log(JSON.stringify({ ok: 0 })); } else { const vw = await a.page.evaluate(() => [innerWidth, innerHeight]);"
           "const d = await a.page.cdp('Page.captureScreenshot', { format: 'jpeg', quality: 55, clip: { x: 0, y: 0, width: vw[0], height: vw[1], scale: Math.min(1, 960 / Math.max(1, vw[0])) } });"
           "fs.writeFileSync(%s, Buffer.from(d.data, 'base64'));"
           "console.log(JSON.stringify({ ok: 1, url: String(a.url || '').slice(0, 300), title: String(a.title || '').slice(0, 120), vw: vw })); }") % (space_id, json.dumps(tmp))
    r = _eb_run(src, pre=pre, wait=False)
    def fail():
        try: os.unlink(tmp)
        except OSError: pass
        with _EB_HLOCK: cur = _EB_SHOT.get(space_id)
        return dict(cur or base, own=sp["own"], held=held)
    if not isinstance(r, dict) or r.get("skip") or not r.get("ok") or not os.path.isfile(tmp): return fail()
    try: os.replace(tmp, path)
    except OSError: return fail()
    vw = r.get("vw") if isinstance(r.get("vw"), list) and len(r.get("vw")) == 2 else [0, 0]
    cur = {"path": path, "url": str(r.get("url") or ""), "title": str(r.get("title") or ""), "own": "agent", "t": time.time(), "vw": vw}
    with _EB_HLOCK: _EB_SHOT[space_id] = cur
    return dict(cur, held=held)


def _eb_kick(space_id):
    """조작 뒤 다음 그림을 바로 받게 기억을 비운다."""
    with _EB_HLOCK:
        for d in (_EB_SHOT, _CB_SHOT):
            s = d.get(space_id)
            if s: s["t"] = 0
    _EB_LIST["t"] = 0


# 지금 탭의 원산지 — 페이지 안 location.origin(브라우저가 정규화: 소문자 · 기본 포트 없음 · 사용자 정보 없음 · IDN 은 xn--) · about:blank · data: 는 "null" → ""
_EB_ORIGIN_JS = "let o = ''; try { o = await a.page.evaluate(() => location.origin); } catch (e) {} if (!/^https?:\\/\\//.test(o || '')) o = '';"


def _eb_take(space_id):
    ""
    try: space_id = int(space_id)
    except Exception: return {"ok": 0, "err": "bad"}
    if _cb_is(space_id): return _cb_take(space_id)
    lst = _eb_spaces(force=True)
    if lst is None: return {"ok": 0, "err": "ego"}
    sp = next((s for s in lst if s["id"] == space_id), None)
    if not sp: return {"ok": 0, "err": "gone"}
    with _EB_HLOCK: live = _eb_held_live(space_id)
    if sp["own"] == "agentDelegatedToUser": head = "const t = await takeOverTaskSpace(%d);" % space_id
    elif sp["own"] == "agent" and live: head = "const t = await taskSpace(%d);" % space_id   # 이미 허브가 쥐고 있음 — 다시 연 폰에 새 표
    else: return {"ok": 0, "err": "busy"}
    t0 = time.time()
    r = _eb_run(head + " const tabs = await t.tabs(); const a = tabs.find(x => x.active) || tabs[0]; if (!a) { console.log(JSON.stringify({ ok: 0 })); } else { "
                + _EB_ORIGIN_JS + " console.log(JSON.stringify({ ok: 1, url: String(a.url || ''), origin: o })); }")
    if not isinstance(r, dict) or not r.get("ok"): return {"ok": 0, "err": "take"}
    with _EB_HLOCK:
        if _EB_GIVEN.get(space_id, 0) >= t0: return {"ok": 0, "err": "gone"}   # 되찾는 사이 다른 폰이 돌려줬다(b)
        tok = secrets.token_hex(8); origin = str(r.get("origin") or "")[:200]
        _EB_HELD[space_id] = {"tok": tok, "t": time.time(), "origin": origin}
    _eb_kick(space_id)
    return {"ok": 1, "tok": tok, "url": str(r.get("url") or "")[:300], "origin": origin}


def _eb_held(space_id, tok):
    with _EB_HLOCK:
        h = _eb_held_live(space_id)
        if not h or not tok or not secrets.compare_digest(str(h["tok"]), str(tok)): return None
        h["t"] = time.time()
        return dict(h)


def _eb_quiet(space_id, secs):
    with _EB_HLOCK: _EB_NOSHOT[space_id] = time.time() + secs


_CB_SOCK = os.environ.get("WT_BROWSERD_SOCK") or os.path.join(HOME, "Library", "Application Support", "kkc-browser", "browserd.sock")
_CB_BASE = 900000
_CB_SHOT = {}      # 공간 번호 → {"t", "path", "url", "title", "vw"}
_CB_WIDS = {}      # sid 앞 8자 → (창 번호, 창 id, 잰 시각)
_CB_SEEN = {}      # 공간 번호 → 마지막으로 탭이 보인 시각(잠깐 오류와 「탭 없음」을 가른다)


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout); self._sock_path = path
    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(self.timeout); s.connect(self._sock_path); self.sock = s


def _cb_req(method, path, body=None, timeout=8.0):
    """데몬 소켓에 한 번 → (코드, 바이트). 데몬이 없거나 실패하면 (0, b"")."""
    if not os.path.exists(_CB_SOCK): return 0, b""
    c = _UnixHTTP(_CB_SOCK, timeout)
    try:
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, path, body=data, headers={"Content-Type": "application/json"} if data else {})
        r = c.getresponse(); return r.status, r.read()
    except Exception:
        return 0, b""
    finally:
        data = None
        try: c.close()
        except Exception: pass


def _cb_json(method, path, body=None, timeout=8.0):
    code, b = _cb_req(method, path, body, timeout)
    try: j = json.loads(b) if b else {}
    except Exception: j = {}
    return code, (j if isinstance(j, dict) else {})


def _cb_is(space_id):
    try: return int(space_id) >= _CB_BASE
    except Exception: return False


def _cb_wid(space_id): return "@%d" % (int(space_id) - _CB_BASE)


def _cb_states():
    """셀 상태(agent-state)의 창 사전 · 못 읽으면 None(「상태 없음」과 가른다 — 못 읽으면 이어받기를 닫는다)."""
    try:
        d = json.load(open(AGENT_STATE_F)); w = d.get("win") if isinstance(d, dict) else None
        return w if isinstance(w, dict) else {}
    except Exception:
        return None


def _cb_tmux_ident(target):
    """tmux 창 → (번호, id) · ★없는 대상이면 tmux 가 rc 0 으로 지금 창을 돌려주므로 부른 쪽이 대조한다 · 다른 세션 창이면 None."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", target, "-p", "#{session_name}\t#{window_index}\t#{window_id}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").strip().split("\t")
        return (f[1], f[2]) if len(f) == 3 and f[0] == SESS else None
    except Exception:
        return None


def _cb_wid_of_sid(sid8):
    """그 세션을 쥔 셀 → (창 번호, 창 id @N). 셀이 훅으로 보고한 sid(agent-state)로 찾고 tmux 로 id 를 묻는다 · 5초 기억."""
    if not re.fullmatch(r"[0-9a-f]{8}", sid8 or ""): return None
    now = time.time()
    with _EB_HLOCK:
        m = _CB_WIDS.get(sid8)
        if m and now - m[2] < 5: return m[0], m[1]
    win = next((str(k) for k, v in (_cb_states() or {}).items() if isinstance(v, dict) and str(v.get("sid") or "").startswith(sid8)), None)
    if win is None: return None
    ident = _cb_tmux_ident(SESS + ":" + win)
    if not ident or ident[0] != win or not re.fullmatch(r"@\d{1,6}", ident[1]): return None
    with _EB_HLOCK:
        for k in [k for k, v in _CB_WIDS.items() if now - v[2] > 60]: _CB_WIDS.pop(k, None)   # 오래된 기억은 버린다(쌓이지 않게)
        _CB_WIDS[sid8] = (win, ident[1], now)
    return win, ident[1]


def _cb_own(wid, win=None, held=False):
    ""
    if held: return "agent"
    w = _cb_states()
    if w is None: return "agent"
    if win is None:
        ident = _cb_tmux_ident(wid)
        win = ident[0] if ident and ident[1] == wid else None
    st = (w.get(win) or {}) if win is not None else {}
    s = st.get("state") or "idle"
    try: age = time.time() - float(st.get("ts") or 0)
    except Exception: age = 1e9
    return "agent" if (s == "working" and age <= 1200) else "agentDelegatedToUser"


def _cb_forget(space_id):
    """탭이 사라진 크롬 공간의 표 · 그림 · 멈춤 · 파일을 치운다(설계 2절 「공간이 사라지면」)."""
    with _EB_HLOCK:
        for d in (_CB_SHOT, _EB_HELD, _EB_NOSHOT, _EB_GIVEN, _CB_SEEN): d.pop(space_id, None)
    try: os.unlink(os.path.join(_EB_DIR, "%d.jpg" % space_id))
    except OSError: pass


def _cb_cell_space(sid8):
    """대화 보기 카드용 — 그 셀이 크롬 엔진 탭을 갖고 있으면 {"id", "name", "own"} · 탭 없음이면 None(ego 쪽을 본다) ·
    데몬이 잠깐 대답을 못 하면 {"err": "ego"}(허브가 그대로 둔다 — 열린 크게 보기 · 로그인 시트를 닫지 않게)."""
    if not os.path.exists(_CB_SOCK): return None   # 데몬이 없는 기계(다른 맥 등) — 셀 상태 · tmux 를 묻지 않고 바로 ego 쪽
    m = _cb_wid_of_sid(sid8)
    if not m: return None
    sp = _CB_BASE + int(m[1][1:])
    code, j = _cb_json("GET", "/info?cell=" + urllib.parse.quote(m[1]), timeout=3)
    if code == 404: return None
    if code != 200 or not j.get("ok"):
        # 잠깐 오류는 최근(10분 안)에 크롬 탭을 보였던 셀만 「그대로 둠」 — 데몬이 죽어 소켓만 남았을 때 모든 셀이 ego 카드를 잃지 않게
        with _EB_HLOCK: seen = time.time() - _CB_SEEN.get(sp, 0) < 600
        return {"err": "ego"} if seen else None
    with _EB_HLOCK: _CB_SEEN[sp] = time.time()
    with _EB_HLOCK: held = bool(_eb_held_live(sp))
    return {"id": sp, "name": str(j.get("title") or j.get("url") or "")[:80], "own": _cb_own(m[1], m[0], held)}


def _cb_write_img(path, img):
    """그림을 0600 으로(폴더 0700) — 화면엔 로그인 화면이 담길 수 있다."""
    os.makedirs(_EB_DIR, mode=0o700, exist_ok=True)
    tmp = path + ".%s.tmp" % secrets.token_hex(4)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f: f.write(img)
        os.replace(tmp, path)
    except OSError:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def _cb_shot(space_id):
    """크롬 엔진 셀의 지금 탭 그림 → _eb_shot 과 같은 꼴. 0.3초 기억(데몬은 화면 전송으로 마지막 장을 들고 있어 싸다). 탭이 없으면 None."""
    space_id = int(space_id); wid = _cb_wid(space_id); now = time.time()
    with _EB_HLOCK:
        old = _CB_SHOT.get(space_id); held = 1 if _eb_held_live(space_id) else 0
    own = _cb_own(wid, held=bool(held))
    base = dict(old or {"path": "", "url": "", "title": "", "t": 0, "vw": [0, 0]})
    if old and now - old["t"] < 0.3: return dict(base, own=own, held=held)
    code, j = _cb_json("GET", "/info?cell=" + urllib.parse.quote(wid), timeout=3)
    if code == 404: _cb_forget(space_id); return None
    if code != 200 or not j.get("ok"): return dict(base, own=own, held=held)   # 데몬이 잠깐 대답을 못 함 — 마지막 것
    vw = j.get("vw") if isinstance(j.get("vw"), list) and len(j.get("vw")) == 2 else [0, 0]
    info = {"url": str(j.get("url") or "")[:300], "title": str(j.get("title") or "")[:120], "vw": vw}
    def quiet():
        with _EB_HLOCK: return _EB_NOSHOT.get(space_id, 0) > time.time()
    if quiet(): return dict(base, **info, own=own, held=held)   # 값을 넣는 중 — 그림은 새로 받지 않는다
    c2, img = _cb_req("GET", "/shot?cell=%s&w=960" % urllib.parse.quote(wid), timeout=4)
    if c2 != 200 or img[:2] != b"\xff\xd8" or quiet(): return dict(base, **info, own=own, held=held)   # 받는 사이 값을 넣기 시작했으면 버린다
    path = os.path.join(_EB_DIR, "%d.jpg" % space_id)
    try: _cb_write_img(path, img)
    except OSError: return dict(base, **info, own=own, held=held)
    cur = dict(info, path=path, t=time.time())
    with _EB_HLOCK: _CB_SHOT[space_id] = cur
    return dict(cur, own=own, held=held)


def _cb_take(space_id):
    ""
    space_id = int(space_id); wid = _cb_wid(space_id)
    with _EB_HLOCK: live = _eb_held_live(space_id)
    if _cb_own(wid) == "agent" and not live: return {"ok": 0, "err": "busy"}
    t0 = time.time()
    c2, j2 = _cb_json("POST", "/hold", {"cell": wid, "on": True, "ttl": _EB_HOLD_TTL}, timeout=5)
    if c2 == 404: return {"ok": 0, "err": "gone"}
    if c2 != 200 or not j2.get("hold") or not re.fullmatch(r"[0-9a-f]{16}", str(j2.get("holdId") or "")): return {"ok": 0, "err": "take"}
    hid = j2["holdId"]
    def unhold(): _cb_json("POST", "/hold", {"cell": wid, "on": False, "holdId": hid}, timeout=5)
    code, j = _cb_json("POST", "/act", {"cell": wid, "act": "origin"}, timeout=5)
    if code != 200 or not j.get("ok"):
        unhold(); return {"ok": 0, "err": "gone" if j.get("err") == "tab" else "take"}
    with _EB_HLOCK:
        given = _EB_GIVEN.get(space_id, 0) >= t0
        if not given:
            tok = secrets.token_hex(8); origin = str(j.get("origin") or "")[:200]
            _EB_HELD[space_id] = {"tok": tok, "t": time.time(), "origin": origin, "hid": hid}
    if given:   # 잡는 사이 다른 폰이 돌려줬다 — 방금 건 잡힘을 푼다(b) · 번호로 푸니 다른 폰의 새 잡힘은 안 풀린다
        unhold(); return {"ok": 0, "err": "gone"}
    _eb_kick(space_id)
    return {"ok": 1, "tok": tok, "url": str(j.get("url") or "")[:300], "origin": origin}


def _cb_give(space_id, h):
    """돌려주기 — 데몬 잡힘을 **먼저** 푼다(실패하면 표를 그대로 두고 실패를 알린다). 번호로 풀어 다른 폰의 새 잡힘은 건드리지 않는다."""
    code, _ = _cb_json("POST", "/hold", {"cell": _cb_wid(space_id), "on": False, "holdId": h.get("hid") or ""}, timeout=5)
    return code in (200, 404)   # 404 = 데몬이 그 셀을 모른다(다시 떴음) — 풀 잡힘도 없다


def _cb_act(space_id, h, act, b):
    ""
    wid = _cb_wid(space_id)
    req = {"cell": wid, "act": act, "holdId": h.get("hid") or "", "ttl": _EB_HOLD_TTL}; quiet = 0; to = 8.0
    if act == "click":
        try: req["x"] = min(1.0, max(0.0, float(b.get("x")))); req["y"] = min(1.0, max(0.0, float(b.get("y"))))
        except Exception: return {"ok": 0, "err": "bad"}
    elif act == "type":
        req["text"] = str(b.get("text") or "")[:500]
        if not req["text"]: return {"ok": 0, "err": "bad"}
        quiet = 3
    elif act == "key":
        if str(b.get("key") or "") not in _EB_KEYS: return {"ok": 0, "err": "bad"}
        req["key"] = str(b.get("key"))
    elif act in ("back", "reload"): pass
    elif act == "rebind": req["act"] = "origin"
    elif act in ("login", "otp"):
        if not h.get("origin"): return {"ok": 0, "err": "origin", "now": ""}   # 웹 주소가 아닌 화면에는 넣지 않는다(a)
        req["origin"] = h["origin"]; to = 25.0
        if act == "login":
            req["user"] = str(b.get("user") or "")[:200]; req["pass"] = str(b.get("pass") or "")[:200]
            if not req["pass"]: return {"ok": 0, "err": "bad"}
            quiet = 30
        else:
            req["code"] = re.sub(r"\D", "", str(b.get("code") or ""))[:10]
            if not req["code"]: return {"ok": 0, "err": "bad"}
            quiet = 20
    else:
        return {"ok": 0, "err": "bad"}
    if quiet: _eb_quiet(space_id, quiet)
    try:
        code, r = _cb_json("POST", "/act", req, timeout=to)
    finally:
        req = None
        if quiet: _eb_quiet(space_id, 1.0)
    if code == 404: _cb_forget(space_id); return {"ok": 0, "err": "gone"}
    if code != 200: return {"ok": 0, "err": "ego"}
    if act == "rebind" and r.get("ok"): r = {"ok": 1, "origin": str(r.get("origin") or "")[:200], "url": str(r.get("url") or "")[:300]}
    return r


_EB_VIS = "const vis = e => !!(e && (e.offsetParent || e.getClientRects().length)); const usable = e => vis(e) && !e.disabled && !e.readOnly;"
# 값 넣기는 **한 evaluate 안에서** 원산지를 다시 보고 넣는다(대조와 넣기 사이 이동 · 고정 표식을 막는다) — 제어형 칸도 받도록 원래 setter + input · change
_EB_SET_JS = "const setv = (el, x) => { const d = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value'); d.set.call(el, x); el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); };"


def _eb_act(space_id, tok, act, b):
    ""
    try: space_id = int(space_id)
    except Exception: return {"ok": 0, "err": "bad"}
    h = _eb_held(space_id, tok)
    if not h: return {"ok": 0, "err": "tok"}
    if act == "give":
        if _cb_is(space_id) and not _cb_give(space_id, h): return {"ok": 0, "err": "give"}   # 데몬이 못 풀었으면 표를 두고 실패(셀이 막힌 채 「돌려줬다」가 되지 않게)
        with _EB_HLOCK:
            _EB_HELD.pop(space_id, None); _EB_NOSHOT.pop(space_id, None); _EB_GIVEN[space_id] = time.time()
        _eb_kick(space_id)
        return {"ok": 1}
    if _cb_is(space_id):
        r = _cb_act(space_id, h, act, b)
        if act == "rebind" and r.get("ok"):
            with _EB_HLOCK:
                hh = _EB_HELD.get(space_id)
                if hh: hh["origin"] = r.get("origin") or ""
        _eb_kick(space_id)
        return r
    head = ("const t = await taskSpace(%d); const tabs = await t.tabs(); const a = tabs.find(x => x.active) || tabs[0];"
            "if (!a) { console.log(JSON.stringify({ ok: 0, err: 'tab' })); } else { const p = a.page; ") % space_id
    once = None; to = 12.0; quiet = 0
    if act == "click":
        try: x = min(1.0, max(0.0, float(b.get("x")))); y = min(1.0, max(0.0, float(b.get("y"))))
        except Exception: return {"ok": 0, "err": "bad"}
        body = "const vw = await p.evaluate(() => [innerWidth, innerHeight]); await p.mouse.click(%.5f * vw[0], %.5f * vw[1]); console.log(JSON.stringify({ ok: 1 }));" % (x, y)
    elif act == "type":
        text = str(b.get("text") or "")[:500]
        if not text: return {"ok": 0, "err": "bad"}
        once = {"t": text}; quiet = 3
        body = ("const r = await fetch(__EB_ONCE__); if (!r.ok) { console.log(JSON.stringify({ ok: 0, err: 'once' })); } else {"
                " const j = await r.json(); await p.keyboard.insertText(j.t || ''); console.log(JSON.stringify({ ok: 1 })); }")
    elif act == "key":
        k = str(b.get("key") or "")
        if k not in _EB_KEYS: return {"ok": 0, "err": "bad"}
        body = "await p.keyboard.press(%s); console.log(JSON.stringify({ ok: 1 }));" % json.dumps(k)
    elif act == "back":
        body = "await p.evaluate(() => history.back()); console.log(JSON.stringify({ ok: 1 }));"
    elif act == "reload":
        body = "await p.reload(); console.log(JSON.stringify({ ok: 1 }));"
    elif act == "rebind":
        body = _EB_ORIGIN_JS + " console.log(JSON.stringify({ ok: 1, origin: o, url: String(a.url || '') }));"
    elif act in ("login", "otp"):
        if not h.get("origin"): return {"ok": 0, "err": "origin", "now": ""}   # 웹 주소가 아닌 화면(about:blank · data:)에는 넣지 않는다(a)
        want = json.dumps(h["origin"])
        if act == "login":
            user = str(b.get("user") or "")[:200]; pw = str(b.get("pass") or "")[:200]
            if not pw: return {"ok": 0, "err": "bad"}
            once = {"u": user, "p": pw}; to = 25.0; quiet = 30
            find = (_EB_VIS + " const pw = [...document.querySelectorAll('input[type=password]')].filter(usable)[0]; if (!pw) return { ok: 0, err: 'nopw' };"
                    " const all = [...document.querySelectorAll('input')].filter(e => usable(e) && /^(text|email|tel|)$/i.test(e.getAttribute('type') || 'text'));"
                    " let u = null; for (const e of all) { if ((!pw.form || e.form === pw.form) && (e.compareDocumentPosition(pw) & 4)) u = e; }")
            fill = _EB_SET_JS + " if (u && v.u) setv(u, v.u); setv(pw, v.p || ''); pw.focus(); return { ok: 1, user: !!u };"
            after = (" let otp = false; try { await p.waitForTimeout(2500); otp = await p.evaluate(() => { " + _EB_VIS +
                     " return !![...document.querySelectorAll('input[autocomplete=one-time-code], input[inputmode=numeric]')].find(usable); }); } catch (e) {}"
                     " console.log(JSON.stringify({ ok: 1, user: f.user, otp: otp }));")
        else:
            code = re.sub(r"\D", "", str(b.get("code") or ""))[:10]
            if not code: return {"ok": 0, "err": "bad"}
            once = {"c": code}; to = 20.0; quiet = 20
            find = (_EB_VIS + " const c = [...document.querySelectorAll('input[autocomplete=one-time-code], input[inputmode=numeric], input[type=tel], input[type=number], input[type=text]')].filter(usable)[0];"
                    " if (!c) return { ok: 0, err: 'nootp' };")
            fill = _EB_SET_JS + " setv(c, v.c || ''); c.focus(); return { ok: 1 };"
            after = " try { await p.waitForTimeout(1500); } catch (e) {} console.log(JSON.stringify({ ok: 1 }));"
        # ① 값 없이 원산지 · 칸만 먼저 본다(다르면 값을 꺼내지도 않는다) ② 값을 받는다 ③ 한 evaluate 안에서 원산지를 다시 보고 넣는다 ④ 엔터
        body = ("const want = " + want + "; const pre = await p.evaluate((w) => { if (location.origin !== w) return { ok: 0, err: 'origin', now: location.origin }; " + find + " return { ok: 1 }; }, want);"
                "if (!pre.ok) { console.log(JSON.stringify(pre)); } else { const r = await fetch(__EB_ONCE__); if (!r.ok) { console.log(JSON.stringify({ ok: 0, err: 'once' })); } else {"
                " const got = await r.json(); const f = await p.evaluate((arg) => { const w = arg[0], v = arg[1]; if (location.origin !== w) return { ok: 0, err: 'origin', now: location.origin }; " + find + " " + fill + " }, [want, got]);"
                " if (!f.ok) { console.log(JSON.stringify(f)); } else { await p.keyboard.press('Enter');" + after + " } } }")
    else:
        return {"ok": 0, "err": "bad"}
    if quiet: _eb_quiet(space_id, quiet)   # 실행 **전에** 캡처를 멈춘다(캡처 쪽도 잠금을 쥔 뒤 다시 본다)
    try:
        r = _eb_run(head + body + " }", timeout=to, once=once, after=(lambda: _eb_quiet(space_id, 1.0)) if quiet else None)   # 끝나고 1초만 더 멈춘다(잠금 안에서)
    finally:
        if quiet: _eb_quiet(space_id, 1.0)
    if act == "rebind" and isinstance(r, dict) and r.get("ok"):
        o = str(r.get("origin") or "")[:200]
        with _EB_HLOCK:
            hh = _EB_HELD.get(space_id)
            if hh: hh["origin"] = o
        r = {"ok": 1, "origin": o, "url": str(r.get("url") or "")[:300]}
    _eb_kick(space_id)
    return r if isinstance(r, dict) else {"ok": 0, "err": "ego"}
