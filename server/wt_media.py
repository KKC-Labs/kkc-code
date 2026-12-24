"""파일 열기 · 미리보기 · 변환 묶음.
셀 작업 폴더의 파일 목록 · 받기 · 미리보기(이미지 · 영상 · 문서 · 자막) · 변환(포스터 · 웹용 영상 · 웹 자막) · 파일 프록시.
허브 인증 파일은 목록 · 받기에서 막고, 보호 폴더(바탕화면 · 문서 · 다운로드 · 외장 디스크)는 권한 창이 서버를 멈추지 않게 tmux 도우미를 거쳐 읽는다.
「# 📍wt_media:1」 표식은 서버에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다. 서버를 불러오지 않는다.
"""
import collections, glob, hashlib, json, os, re, shutil, subprocess, threading, time, urllib.parse
from wt_base import ALLOWED_ORIGINS, JOBS, SOCK, TMUX, _cookie_from

# 📍wt_media:1
# 📁 셀 작업폴더 파일 목록/다운로드 — 허브서 브라우저로 직접 받기(scp·테일스케일 불필요)
def _win_cwd(win):
    if not str(win).isdigit(): return ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", "claude:" + str(win), "-p", "#{pane_current_path}"], capture_output=True, text=True, timeout=4)
        return r.stdout.strip()
    except Exception: return ""
# 📁 TCC 우회 프록시 — webhub(python)는 Desktop/Downloads/Documents 접근이 macOS 개인정보 보호로 막히지만
#   tmux 에 전체 디스크 접근을 준 맥이면 그 권한을 물려받도록 tmux 의 자식으로 헬퍼를 돌려 결과만 받는다(권한이 없으면 평소처럼 막힌다).
#   ★직접 접근이 되는 경로(셀 폴더 등)에서는 이 경로를 타지 않는다 — 빠른 길을 유지하기 위함.
_FILEPROXY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wt-fileproxy.py")

_FP_DIR = [None]; _FP_DIR_LOCK = threading.Lock()
def _fp_dir():
    import stat as _st, tempfile
    with _FP_DIR_LOCK:
        d = _FP_DIR[0]
        if d:
            try:
                s = os.lstat(d)
                if _st.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and not (s.st_mode & 0o077): return d
            except OSError: pass
        try:   # 지난 실행이 남긴 내 폴더는 하루 지나면 치운다(재부팅 전까지 /tmp 에 쌓이지 않게)
            _now = time.time()
            for _p in glob.glob("/tmp/.wt-fpd-*"):
                try:
                    s = os.lstat(_p)
                    if _st.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and _now - s.st_mtime > 86400: shutil.rmtree(_p, ignore_errors=True)
                except OSError: pass
        except Exception: pass
        d = tempfile.mkdtemp(prefix=".wt-fpd-", dir="/tmp"); _FP_DIR[0] = d
        return d
def _tmux_proxy(op, arg, timeout=12.0, extra=()):
    """tmux 컨텍스트에서 헬퍼 실행 후 산출물 경로 반환(실패 시 (None, 사유)). extra = 헬퍼에 덧붙일 인자(slice 의 시작·길이)."""
    import shlex, tempfile, time as _t, glob as _g
    # 🧹제한 시간을 넘겨 늦게 생긴 산출물은 아무도 안 지운다 — 영상 조각(8MB)이면 /tmp 에 쌓인다. 10분 넘은 것만 치운다
    #   (내보내는 중인 파일을 지워도 이미 연 파일은 끝까지 읽힌다 — 유닉스 unlink 의미).
    try:
        _now = _t.time()
        for _p in _g.glob(os.path.join(_fp_dir(), ".wt-fp-*")) + _g.glob("/tmp/.wt-fp-*"):   # 뒤쪽은 옛 판이 남긴 것
            try:
                if _now - os.stat(_p).st_ctime > 600: os.remove(_p)
            except Exception: pass
    except Exception: pass
    fd, out = tempfile.mkstemp(prefix=".wt-fp-", dir=_fp_dir()); os.close(fd)
    try: os.remove(out)      # 헬퍼가 rename으로 만들어야 '완료'가 판정된다
    except Exception: pass
    cmd = "%s %s %s %s %s" % (shlex.quote("/usr/bin/python3"), shlex.quote(_FILEPROXY),
                              shlex.quote(op), shlex.quote(arg), shlex.quote(out))
    if extra: cmd += " " + " ".join(shlex.quote(str(x)) for x in extra)
    try:
        subprocess.run([TMUX, "-L", SOCK, "run-shell", cmd.replace("#", "##")], capture_output=True, timeout=timeout)
    except Exception as e:
        return None, "tmux: %s" % type(e).__name__
    dl = _t.time() + timeout
    while _t.time() < dl:                      # run-shell은 비동기 → 원자적 rename 완료를 기다린다
        if os.path.exists(out): return out, ""
        if os.path.exists(out + ".err"):
            try: msg = open(out + ".err", encoding="utf-8").read()[:200]
            except Exception: msg = "proxy error"
            try: os.remove(out + ".err")
            except Exception: pass
            return None, msg
        _t.sleep(0.005)
    return None, "timeout"

def _fix_fname(fn):
    """📁 파일명 UTF-8 복구. BaseHTTP는 요청 라인을 latin-1로 디코딩해 self.path에 넣으므로,
    브라우저가 한글을 %인코딩하지 않고 raw UTF-8로 보낸 경우(window.open 등 케이스) parse_qs 결과가
    'ê°...' 처럼 깨진다(실측: 한글 파일 다운로드 404·CF 502의 진짜 원인). latin-1→utf-8 재해석으로 복구.
    이미 정상(%인코딩 경로)이면 재해석이 실패하므로 원본을 그대로 둔다."""
    if not fn or fn.isascii(): return fn
    try:
        fn.encode("ascii")           # 여기 오면 ascii라 위에서 반환됨(방어)
    except Exception: pass
    try:
        rt = fn.encode("latin-1").decode("utf-8")   # 깨진 케이스만 성공
        return rt
    except (UnicodeEncodeError, UnicodeDecodeError):
        return fn                    # 이미 올바른 UTF-8이면 latin-1 인코딩이 실패 → 원본 유지
def _fileroot(win, loc=""):
    """📁 파일받기 루트. loc은 고정 허용목록에서만 고른다 — 임의 경로 열람을 열어주면 인증만 뚫리면
    전 파일시스템이 노출되므로, 셀 폴더 + 바탕화면/다운로드/문서로 한정한다."""
    h = os.path.expanduser("~")
    table = {"desktop": os.path.join(h, "Desktop"),
             "downloads": os.path.join(h, "Downloads"),
             "documents": os.path.join(h, "Documents"),
             "paste": os.environ.get("WT_PASTE_DIR") or os.path.join(h, "webterm-paste"),
             "shots": os.path.join(h, "webterm-shots"),
             "gdrive": os.path.join(h, "gdrive"),
             "dev": os.path.join(h, "dev"),
             "research": os.path.join(h, ".claude", "research-out")}
    if loc in table: return table[loc]
    if str(loc).startswith("u-"): return froot_path(loc)
    return _win_cwd(win)          # 기본 = 그 셀의 현재 폴더

# 🔒 코드 레포·보고서 폴더(dev·research)에서 막는 것 — 경로 조각 하나라도 숨김(.git·.wrangler·.env…)이거나 비밀처럼 보이는 이름이면 안 내준다.
#   기존 허용 폴더(사진·드라이브·다운로드…)는 그대로 둔다(「token-usage.png」 같은 캡처 이름이 걸리지 않게 — 새로 연 두 폴더에만).
_SECRET_LOCS = ("dev", "research")
_SECRET_NAME = re.compile(r"(^|[._-])(env|envrc|secrets?|credentials?|creds|tokens?|passwords?|passwd|passkeys?|apikeys?|api[_-]keys?|private)([._-]|$)"
                          r"|\.(pem|key|p12|pfx|keychain|keychain-db|kdbx|jks|keystore|der|cer|crt|asc|gpg|ovpn)$|^id_(rsa|dsa|ecdsa|ed25519)|^\.?dev\.vars$|^\.?npmrc$|^\.?netrc$", re.I)
_OK_DOT = {".audit"}
_HUB_SECRET = re.compile(r"^(webterm-(auth-secret|xauth-secret|passkey|allow-register|trusted-peers|push-token|revoked)|push-token\.txt$|vapid\.json$)", re.I)
def _loc_blocked(loc, sub, name=""):
    if name and _HUB_SECRET.search(os.path.basename(str(name))): return True   # 떼어 쓰는 시험(file-roots)은 _HUB_SECRET 도 함께 뽑는다 — 이 모듈은 globals().get 을 안 쓴다(wt-media ⑤)
    """새로 연 두 폴더(dev·research)에서 숨김 경로(.audit 빼고)·비밀 이름이면 True. 다른 허용 폴더는 늘 False(예전 동작)."""
    if loc not in _SECRET_LOCS and not str(loc).startswith("u-"): return False      # 등록한 폴더(u-…)도 dev 처럼 숨김 · 비밀 이름을 막는다
    parts = [x for x in str(sub or "").split("/") if x] + ([name] if name else [])
    return any((x.startswith(".") and x not in _OK_DOT) or _SECRET_NAME.search(x) for x in parts)

def _loc_blocked_real(loc, root, real):
    ""
    if (loc not in _SECRET_LOCS and not str(loc).startswith("u-")) or not root or not real: return False
    rr = os.path.realpath(root)
    if not real.startswith(rr + os.sep): return False
    return _loc_blocked(loc, os.path.relpath(real, rr))

_FROOTS_LOCK = threading.Lock()
_FROOTS_MAX = 50
_FROOT_DENY_TOP = {"Library", "Applications", ".kkc-code"}
_FROOT_SECRETISH = re.compile(r"secret|rescue|credential|passw|token|keychain|private", re.I)
_FROOT_FIXED = ("desktop", "downloads", "documents", "paste", "shots", "gdrive", "dev", "research")


def _froots_file():
    return os.path.join(os.path.dirname(JOBS) or os.path.expanduser("~"), "file-roots.json")


def froots_list():
    """등록한 폴더 [{k, p, t}] — 파일이 없거나 깨졌으면 [] · 꼴이 이상한 줄은 버린다."""
    try:
        d = json.load(open(_froots_file(), encoding="utf-8"))
    except Exception:
        return []
    out = []
    for x in (d.get("roots") if isinstance(d, dict) else None) or []:
        if isinstance(x, dict) and isinstance(x.get("p"), str) and isinstance(x.get("k"), str) and re.fullmatch(r"u-[0-9a-f]{10}", x["k"]) and x["p"].startswith("/"):
            out.append({"k": x["k"], "p": x["p"], "t": int(x.get("t") or 0)})
    return out


def froot_path(k):
    """등록 열쇠 → 실제 폴더. 없거나 · 지금은 바로가기 · 사라졌거나 · 등록 규칙에 다시 걸리면 "" — 열 때마다 다시 본다."""
    for x in froots_list():
        if x["k"] == k:
            p = x["p"]
            if froot_why(p, _for_open=True): return ""
            try:
                return p if os.path.realpath(p) == p and os.path.isdir(p) else ""
            except Exception:
                return ""
    return ""


def froot_why(p, _for_open=False):
    """등록할 수 없으면 까닭(글자 하나) · 되면 "". _for_open = 이미 등록된 것을 열 때(「이미 허용 폴더 안」은 막지 않는다)."""
    h = os.path.realpath(os.path.expanduser("~"))
    if not isinstance(p, str) or not p.startswith("/") or "\0" in p or len(p) > 1024: return "path"
    np = os.path.normpath(p); h0 = os.path.normpath(os.path.expanduser("~"))
    cf = lambda x: x.casefold()
    if h0 != h and (np == h0 or np.startswith(h0 + os.sep)): np = h + np[len(h0):]      # 홈 자체가 바로가기 아래일 때(/var → /private/var) 같은 꼴로 견준다
    if cf(np) == cf(h): return "home"
    if not cf(np).startswith(cf(h) + os.sep): return "outside"
    parts = os.path.relpath(cf(np), cf(h)).split(os.sep)
    if any(x.startswith(".") for x in parts): return "hidden"
    if parts[0] in {cf(x) for x in _FROOT_DENY_TOP}: return "system"
    if any(_SECRET_NAME.search(x) or _FROOT_SECRETISH.search(x) for x in parts): return "secret"
    if not _for_open:
        for loc in _FROOT_FIXED:
            r = os.path.normpath(_fileroot("", loc))
            if cf(np) == cf(r) or cf(np).startswith(cf(r) + os.sep): return "covered"          # 이미 허용 폴더(보호 폴더도 여기서 걸러 파일 시스템을 안 건드린다)
    st = os.path.realpath(os.path.dirname(JOBS) or h)
    try:
        rp = os.path.realpath(np)
    except Exception:
        return "path"
    if rp != np: return "link"                                                  # 바로가기가 낀 경로는 안 받는다(가리키는 곳이 바뀌면 다른 폴더가 열린다)
    if cf(rp) == cf(st) or cf(rp).startswith(cf(st) + os.sep) or cf(st).startswith(cf(rp) + os.sep): return "state"
    if not os.path.isdir(rp): return "notdir"
    return ""


def froot_add(p):
    """등록 — {ok, k, p, roots} 또는 {ok:0, why}. 같은 폴더를 다시 누르면 그대로 ok."""
    with _FROOTS_LOCK:
        why = froot_why(p)
        if why: return {"ok": 0, "why": why}
        rp = os.path.realpath(os.path.normpath(p)); cur = froots_list()      # froot_why 가 「바로가기 아님」을 봤으니 실제 경로 = 넣은 경로(홈 바로가기만 풀림)
        for x in cur:
            if x["p"] == rp: return {"ok": 1, "k": x["k"], "p": rp, "roots": cur}
        if len(cur) >= _FROOTS_MAX: return {"ok": 0, "why": "full"}
        k = "u-" + hashlib.sha1(rp.encode("utf-8")).hexdigest()[:10]
        cur.append({"k": k, "p": rp, "t": int(time.time())})
        if not _froots_write(cur): return {"ok": 0, "why": "write"}
        return {"ok": 1, "k": k, "p": rp, "roots": cur}


def froot_del(k):
    with _FROOTS_LOCK:
        cur = froots_list(); nw = [x for x in cur if x["k"] != k]
        if len(nw) == len(cur): return {"ok": 0, "why": "none"}
        if not _froots_write(nw): return {"ok": 0, "why": "write"}
        return {"ok": 1, "roots": nw}


def _froots_write(rows):
    f = _froots_file(); tmp = "%s.%d.tmp" % (f, os.getpid())
    try:
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh: json.dump({"roots": rows}, fh, ensure_ascii=False)
        os.replace(tmp, f); return True
    except Exception:
        try: os.remove(tmp)
        except Exception: pass
        return False


def _subpath(root, sub):
    """root **아래로만** 내려가는 상대경로를 안전하게 해석한다(실패 시 "").

    폴더 진입을 열어주면서도 _fileroot의 고정 허용목록 경계는 그대로 유지하는 것이 이 함수의 전부다.
    realpath로 비교하므로 `../` 뿐 아니라 **밖을 가리키는 심링크로 탈출하는 것도 막힌다**.
    (인증만 뚫리면 전 파일시스템이 열리는 사고를 막는 지점이라 여기서 느슨해지면 안 된다)"""
    if not root: return ""
    rc = os.path.realpath(root)
    if not sub: return rc
    if sub.startswith("/") or "\0" in sub: return ""
    p = os.path.realpath(os.path.join(rc, sub))
    if p == rc or p.startswith(rc + os.sep): return p
    if rc == os.path.realpath(os.path.join(os.path.expanduser("~"), "webterm-shots")):
        a = os.path.realpath(os.environ.get("WT_SHOTS_ARCHIVE") or os.path.join(os.path.expanduser("~"), "webterm-shots-archive"))
        if p == a or p.startswith(a + os.sep): return p
    return ""

def _tcc_guarded(p):
    ""
    try:
        h = os.path.realpath(os.path.expanduser("~")).casefold()
        rp = os.path.realpath(p).casefold()
        for d in ("desktop", "documents", "downloads"):
            r = os.path.join(h, d)
            if rp == r or rp.startswith(r + os.sep): return True
        if rp.startswith("/volumes/"): return True
        if rp.startswith(os.path.join(h, "library", "cloudstorage") + os.sep): return True
    except Exception:
        pass
    return False

_MEDIA_SLICE = 8 * 1024 * 1024       # 프록시 조각 상한(재생용 inline 요청만) — 끝이 열린 요청(bytes=N-)에도 이만큼만 준다.
                                     #   브라우저는 모자라면 다음 조각을 또 달라고 한다. 받기(attachment)는 자르지 않는다(이어받기가 잘린 파일이 된다).
_FILE_MAX = 2 * 1024 * 1024 * 1024   # 한 응답 상한(예전 그대로 2GB)
_CONV_DIR = os.path.join(os.path.expanduser("~"), "Library", "Caches", "webterm-conv")
_MIME_FIX = {".m4v": "video/mp4", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".flac": "audio/flac",
             ".opus": "audio/ogg", ".aif": "audio/aiff", ".aiff": "audio/aiff"}   # 파이썬 표의 옛 이름(x-wav·mp4a-latm)은 Safari 가 가린다

_TCC_LOCK = threading.Lock()
_TCC_BUSY = [0.0]                    # 다시 받기가 돌기 시작한 때(0 = 안 돎) — 겹쳐 눌러도 한 번만
_TCC_ASK_S = 150                     # 다시 받기 한 번의 상한(폴더마다 사람이 누를 때까지 60초 · 넘으면 「안 됨」)
_TCC_HOME = (("desktop", "Desktop"), ("documents", "Documents"), ("downloads", "Downloads"))


def _tcc_file():
    return os.path.join(os.path.dirname(JOBS) or os.path.expanduser("~"), "tcc-status.json")


def _tcc_vols():
    """꽂힌 외장 · 네트워크 디스크의 자리(/Volumes/이름) — mount 출력만 읽는다(디스크를 열면 허락 창이 뜰 수 있다)."""
    try:
        r = subprocess.run([os.environ.get("WT_TCC_MOUNT") or "/sbin/mount"], capture_output=True, text=True, timeout=5)
        # 숨긴 시스템 볼륨(nobrowse · Recovery 등) · 내려받은 디스크 이미지(quarantine)는 뺀다 — 사람이 꽂은 디스크만
        return sorted({m.group(1) for m in re.finditer(r" on (/Volumes/[^\n]+?) \(([^)\n]*)\)", r.stdout or "")
                       if "nobrowse" not in m.group(2) and "quarantine" not in m.group(2)})
    except Exception:
        return []


def _tcc_read():
    try:
        d = json.load(open(_tcc_file(), encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _tcc_put(key, val):
    with _TCC_LOCK:
        d = _tcc_read(); dd = d.get("dirs") if isinstance(d.get("dirs"), dict) else {}
        dd[key] = val; d["dirs"] = dd; d["ts"] = int(time.time())
        tmp = _tcc_file() + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
            os.replace(tmp, _tcc_file())
        except Exception: pass


def tcc_status():
    """{ts, busy, rows:[{k, name, vol, st}]} — st: ok(허락됨) · no(안 됨) · ""(확인 전)."""
    d = _tcc_read(); st = d.get("dirs") if isinstance(d.get("dirs"), dict) else {}
    rows = [{"k": k, "name": n, "vol": 0, "st": st.get(k, "")} for k, n in _TCC_HOME]
    for v in _tcc_vols():
        nm = os.path.basename(v); rows.append({"k": "vol:" + nm, "name": nm, "vol": 1, "st": st.get("vol:" + nm, "")})
    return {"ts": int(d.get("ts") or 0), "busy": bool(_TCC_BUSY[0]) and time.time() - _TCC_BUSY[0] < _TCC_ASK_S, "rows": rows}


def tcc_ask():
    """다시 받기 — 뒤에서 한 곳씩 연다 · 이미 돌고 있으면 False(겹쳐 누름)."""
    with _TCC_LOCK:
        if _TCC_BUSY[0] and time.time() - _TCC_BUSY[0] < _TCC_ASK_S: return False
        _TCC_BUSY[0] = time.time()
    def run():
        try:
            h = os.path.expanduser("~")
            for k, p in [(k, os.path.join(h, n)) for k, n in _TCC_HOME] + [("vol:" + os.path.basename(v), v) for v in _tcc_vols()]:
                out, why = _tmux_proxy("list", p, timeout=60.0)
                _tcc_put(k, "ok" if out else "no")
                if out:
                    try: os.remove(out)
                    except Exception: pass
        finally:
            _TCC_BUSY[0] = 0.0
    threading.Thread(target=run, daemon=True).start()
    return True


def tcc_fda_open():
    """「전체 디스크 접근」 설정 화면을 연다(이 맥 앞일 때만 부른다 — 판정은 서버 쪽 _client_is_self)."""
    try:
        r = subprocess.run([os.environ.get("WT_OPEN") or "/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"],
                           capture_output=True, text=True, timeout=8)
        return r.returncode == 0
    except Exception:
        return False


def _proxy_meta(out):
    try: return json.load(open(out + ".meta", encoding="utf-8"))
    except Exception: return {}

def _proxy_drop(out):
    for p in (out, out + ".meta"):
        try: os.remove(p)
        except Exception: pass

def _range_spec(hv):
    """Range 헤더에서 한 구간만 읽는다 → (시작, 끝) 문자열 쌍(빈 문자열 = 생략) 또는 None(범위 요청 아님 → 통째로).
    여러 구간·다른 단위·거꾸로 된 구간은 **무시하고 통째로** 보낸다(RFC 7233 이 허용하는 쪽이 가장 안전하다)."""
    m = re.match(r"^\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*$", hv or "")
    if not m or (not m.group(1) and not m.group(2)): return None
    if m.group(1) and m.group(2) and int(m.group(2)) < int(m.group(1)): return None
    return (m.group(1), m.group(2))

def _range_fit(spec, size, cap=0):
    """구간을 파일 크기에 맞춘다 → (시작, 끝 포함) 또는 None(만족 불가 → 416). cap 이 있으면 그 길이까지만."""
    a, b = spec
    if size <= 0: return None
    if a == "":                          # bytes=-N : 끝에서 N 바이트
        n = int(b)
        if n <= 0: return None
        s, e = max(0, size - n), size - 1
    else:
        s = int(a)
        if s >= size: return None
        e = size - 1 if b == "" else min(int(b), size - 1)
    if cap and e - s + 1 > cap: e = s + cap - 1
    return (s, e)

def _file_ctype(fn):
    import mimetypes as _mt
    return _MIME_FIX.get(os.path.splitext(fn)[1].lower()) or _mt.guess_type(fn)[0] or "application/octet-stream"

def _file_head(h, code, ctype, length, fn, inline, extra=(), cache="no-store"):
    h.send_response(code); h._cors()
    h.send_header("Content-Type", ctype); h.send_header("Content-Length", str(length))
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Disposition", ("inline" if inline else "attachment") + "; filename*=UTF-8''" + urllib.parse.quote(fn))
    h.send_header("X-Content-Type-Options", "nosniff")
    _ct = ctype.split(";")[0].strip().lower()
    if "xml" in _ct or "html" in _ct:
        h.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:")
        h.send_header("Referrer-Policy", "no-referrer")
    for k, v in extra: h.send_header(k, v)
    h.send_header("Cache-Control", cache); h.end_headers()

_FP_MOD = [None]
def _fp_mod():
    """wt-fileproxy.py 를 모듈로 — 허브가 직접 읽을 수 있는 파일은 tmux 를 거치지 않고 **같은 함수**를 부른다(구현은 그 파일 하나)."""
    if _FP_MOD[0] is None:
        import importlib.util as _iu
        sp = _iu.spec_from_file_location("wt_fileproxy", _FILEPROXY)
        m = _iu.module_from_spec(sp); sp.loader.exec_module(m); _FP_MOD[0] = m
    return _FP_MOD[0]

def _file_derive(fp, direct, op, timeout=60.0, extra=()):
    """op(stat·poster·probe·ql)를 직접(읽히는 파일) 또는 tmux 프록시로(보호 폴더) 돌린다 → (out, 사유). out·meta 는 호출측이 _proxy_drop."""
    if not direct: return _tmux_proxy(op, fp, timeout, extra)
    import tempfile
    fd, out = tempfile.mkstemp(prefix=".wt-fp-", dir=_fp_dir()); os.close(fd)
    try: os.remove(out)
    except Exception: pass
    try:
        getattr(_fp_mod(), "do_" + op)(fp, out, *extra)
        return out, ""
    except Exception as e:
        for p in (out, out + ".meta", out + ".part"):
            try: os.remove(p)
            except Exception: pass
        return None, "%s: %s" % (type(e).__name__, str(e)[:120])

_STAT_CACHE = {}
def _file_stat(fp, direct):
    """(크기, 시각). 보호 폴더는 stat 도 프록시로 — 시도가 곧 모달이다.
    화면이 미리보기 상태를 1초마다 묻는데 그때마다 tmux 를 부르지 않게 5초 기억한다."""
    now = time.time(); c = _STAT_CACHE.get(fp)
    if c and now - c[0] < 5: return c[1]
    if direct:
        st = os.stat(fp); r = (st.st_size, int(st.st_mtime))
    else:
        t, msg = _tmux_proxy("stat", fp, 20.0)
        if not t: return None
        md = _proxy_meta(t); _proxy_drop(t); r = (md.get("size"), md.get("mtime"))
    if len(_STAT_CACHE) > 500: _STAT_CACHE.clear()
    _STAT_CACHE[fp] = (now, r)
    return r

def _file_key(fp, direct, kind):
    """캐시 열쇠 = 경로+크기+시각(+종류) — 원본이 바뀌면 열쇠도 바뀐다."""
    import hashlib as _hl
    st = _file_stat(fp, direct)
    if not st: return None
    return _hl.sha1(("%s|%s|%s|%s" % (fp, st[0], st[1], kind)).encode("utf-8", "replace")).hexdigest()

def _json_reply(h, d, cache="no-store"):
    b = json.dumps(d, ensure_ascii=False).encode()
    h.send_response(200); h._cors()
    h.send_header("Content-Type", "application/json"); h.send_header("Content-Length", str(len(b)))
    h.send_header("Cache-Control", cache); h.end_headers(); h.wfile.write(b)

def _move_in(t, out):
    try: os.replace(t, out)
    except OSError:                      # 다른 볼륨이면 rename 이 안 된다 — 복사 뒤 원자 교체
        shutil.copyfile(t, out + ".mv"); os.replace(out + ".mv", out)

def _file_poster(h, fp, fn, direct):
    """🎬영상 첫 화면 JPEG — 대화에는 영상 대신 이것만 그린다(폰 데이터). 캐시는 변환 캐시와 같은 자리·같은 상한."""
    try:
        key = _file_key(fp, direct, "poster")
        if not key: return h._done(404, b'{"err":"not found"}')
        os.makedirs(_CONV_DIR, exist_ok=True)
        out = os.path.join(_CONV_DIR, key + ".jpg")
        if not os.path.exists(out):
            t, msg = _file_derive(fp, direct, "poster", 60.0)
            if not t: return h._done(415, json.dumps({"err": "poster", "detail": msg[:120]}).encode())
            try: _move_in(t, out)
            finally: _proxy_drop(t)
            _conv_prune()
        else:
            try: os.utime(out, None)
            except Exception: pass
        sz = os.path.getsize(out)
        _file_head(h, 200, "image/jpeg", sz, os.path.splitext(fn)[0] + ".jpg", True, cache="private, max-age=60")
        _file_pipe(h, out, 0, sz)
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"poster"}')
        except Exception: return

_INFO_CACHE = collections.OrderedDict()
def _info_get(fp, direct):
    """ffprobe 결과(캐시) → (dict, 사유). 없는 파일이면 (None, 사유)."""
    key = _file_key(fp, direct, "info")
    if not key: return None, "not found"
    d = _INFO_CACHE.get(key)
    if d is None:
        t, msg = _file_derive(fp, direct, "probe", 40.0)
        if not t: return None, msg or "probe"
        try: d = json.load(open(t, encoding="utf-8"))
        finally: _proxy_drop(t)
        _INFO_CACHE[key] = d
        while len(_INFO_CACHE) > 500: _INFO_CACHE.popitem(last=False)
    return d, ""

def _file_info(h, fp, fn, direct):
    """길이·코덱 JSON — 화면이 「브라우저가 못 트는 형식」을 누르기 전에 알린다."""
    try:
        d, msg = _info_get(fp, direct)
        if d is None:
            return h._done(404 if msg == "not found" else 415, json.dumps({"err": "probe", "detail": msg[:120]}).encode())
        _json_reply(h, d, "private, max-age=60")
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"info"}')
        except Exception: return

_PV_MAX_DUR = 3 * 3600               # 3시간 넘는 영상은 만들지 않는다
_PV_CAP = 3 * 1024 * 1024 * 1024     # 미리보기 캐시 상한(오래 안 본 것부터 지운다)
_PV_IDLE = 7 * 86400
_PV_STALE = 120                      # 진행 파일이 이만큼 안 바뀌면 죽은 변환(큰 파일은 여는 데만 수십 초가 걸린다)
_PV_LOCK = threading.Lock()

def _pv_paths(key):
    out = os.path.join(_CONV_DIR, key + ".pv.mp4")
    return out, out + ".prog", out + ".err"

def _pv_running():
    n = 0; now = time.time()
    for p in glob.glob(os.path.join(_CONV_DIR, "*.pv.mp4.prog")):
        try:
            if now - os.path.getmtime(p) < _PV_STALE: n += 1
        except Exception: pass
    return n

def _pv_pct(prog, dur):
    t = 0
    try:
        with open(prog, encoding="utf-8", errors="replace") as f:
            for l in f:
                if l.startswith(("out_time_us=", "out_time_ms=")):   # ffmpeg 는 둘 다 마이크로초다(이름이 틀린 쪽이 ms)
                    try: t = int(l.split("=", 1)[1].strip())
                    except Exception: pass
    except Exception:
        return -1
    return max(0, min(99, int(t / 1e6 / dur * 100))) if dur else -1

def _pv_prune():
    ""
    try:
        now = time.time(); fs = []
        for p in glob.glob(os.path.join(_CONV_DIR, "*.pv.mp4*")):
            try: st = os.stat(p)
            except Exception: continue
            if p.endswith(".pv.mp4"):
                if now - st.st_mtime > _PV_IDLE and not os.path.exists(p + ".prog"):
                    try: os.remove(p)
                    except Exception: pass
                    continue
                fs.append((st.st_mtime, st.st_size, p))
            elif now - st.st_mtime > 86400:
                try: os.remove(p)
                except Exception: pass
        fs.sort(reverse=True); tot = 0
        for i, (mt, sz, p) in enumerate(fs):   # ★남긴 것만 센다 — 지운 것까지 세면 큰 것 하나 뒤로는 전부 지워진다
            if i and tot + sz > _PV_CAP and not os.path.exists(p + ".prog"):
                try: os.remove(p)
                except Exception: pass
            else:
                tot += sz                    # 가장 최근 것(방금 만든 것)은 상한을 넘어도 남긴다
    except Exception:
        pass

def _pv_ready(fp, direct):
    """이미 만든 미리보기 경로(없으면 "")."""
    key = _file_key(fp, direct, "pv")
    out = _pv_paths(key)[0] if key else ""
    return out if out and os.path.exists(out) else ""

def _file_pv_status(h, fp, fn, direct, go):
    """미리보기 상태 JSON — state: ready·running(pct)·queued·error(err)·none. go=1 이면 없을 때 만든다."""
    try:
        key = _file_key(fp, direct, "pv")
        if not key: return h._done(404, b'{"err":"not found"}')
        os.makedirs(_CONV_DIR, exist_ok=True)
        out, prog, err = _pv_paths(key)
        if os.path.exists(out):
            try: os.utime(out, None)           # 최근에 본 것이 오래 남게
            except Exception: pass
            return _json_reply(h, {"state": "ready", "size": os.path.getsize(out)})
        d, _m = _info_get(fp, direct)
        dur = float((d or {}).get("dur") or 0)
        if os.path.exists(prog) and time.time() - os.path.getmtime(prog) < _PV_STALE:
            return _json_reply(h, {"state": "running", "pct": _pv_pct(prog, dur)})
        if os.path.exists(err) and not go:
            try: m = open(err, encoding="utf-8").read()[:160]
            except Exception: m = ""
            return _json_reply(h, {"state": "error", "err": m})
        if not go: return _json_reply(h, {"state": "none"})
        if dur > _PV_MAX_DUR: return _json_reply(h, {"state": "error", "err": "3시간 넘는 영상은 미리보기를 만들지 않아요"})
        with _PV_LOCK:
            if _pv_running() >= 1: return _json_reply(h, {"state": "queued"})
            for p in (err, prog):
                try: os.remove(p)
                except Exception: pass
            open(prog, "w").close()            # 바로 「도는 중」으로 보이게 — 두 번 눌러도 두 벌 돌지 않는다
            _pv_prune()
            import shlex as _sh
            cmd = "%s %s preview %s %s" % (_sh.quote("/usr/bin/python3"), _sh.quote(_FILEPROXY), _sh.quote(fp), _sh.quote(out))
            r = subprocess.run([TMUX, "-L", SOCK, "run-shell", "-b", (cmd + " >/dev/null 2>&1 || true").replace("#", "##")], capture_output=True, timeout=8)   # # → ##(위 _tmux_proxy 와 같은 까닭)
            if r.returncode != 0:
                try: os.remove(prog)
                except Exception: pass
                return _json_reply(h, {"state": "error", "err": "변환을 시작하지 못했어요"})
        return _json_reply(h, {"state": "running", "pct": 0})
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"pv"}')
        except Exception: return

# 🔤 자막 같이 보기(②) — 영상과 같은 폴더에서 **영상 이름 + 언어 표시**인 .srt·.vtt 만 고른다.
#   「인터뷰_v3.srt」「인터뷰_v3.ko.srt」「인터뷰_v3_en.vtt」는 되고, 「인터뷰_v3_final.srt」처럼 언어가 아닌 꼬리는 남의 자막일 수 있어 뺀다.
_SUB_LANG = {"ko": "한국어", "kr": "한국어", "kor": "한국어", "en": "English", "eng": "English", "ja": "日本語", "jp": "日本語", "jpn": "日本語",
             "zh": "中文", "cn": "中文", "chi": "中文", "zho": "中文", "es": "Español", "spa": "Español", "fr": "Français", "fra": "Français",
             "fre": "Français", "de": "Deutsch", "deu": "Deutsch", "ger": "Deutsch", "ru": "Русский", "rus": "Русский", "pt": "Português",
             "por": "Português", "vi": "Tiếng Việt", "vie": "Tiếng Việt", "th": "ไทย", "tha": "ไทย", "id": "Indonesia", "ind": "Indonesia",
             "it": "Italiano", "ita": "Italiano", "한국어": "한국어", "영어": "English", "일본어": "日本語", "중국어": "中文", "자막": "자막"}
_SUB_ISO = {"kor": "ko", "kr": "ko", "eng": "en", "jpn": "ja", "jp": "ja", "chi": "zh", "zho": "zh", "cn": "zh", "spa": "es", "fra": "fr", "fre": "fr",
            "deu": "de", "ger": "de", "rus": "ru", "por": "pt", "vie": "vi", "tha": "th", "ind": "id", "ita": "it",
            "한국어": "ko", "영어": "en", "일본어": "ja", "중국어": "zh"}

def _sub_match(stem, n):
    """자막 파일 이름이 이 영상 것인가 → (표시 이름, 언어 코드) 또는 None."""
    low = n.lower()
    if n.startswith(".") or not low.endswith((".srt", ".vtt")) or not n.startswith(stem): return None
    mid = n[len(stem):-4]
    if mid and mid[0] not in "._- ": return None          # 「인터뷰_v3」 영상에 「인터뷰_v30.srt」가 붙지 않게
    mid = mid.strip("._- ")
    if not mid: return ("자막", "und")
    ml = mid.lower(); base = re.split(r"[-_]", ml)[0]
    if ml in _SUB_LANG: return (_SUB_LANG[ml], _SUB_ISO.get(ml, ml if len(ml) == 2 else "und"))
    if re.match(r"^[a-z]{2,3}[-_][a-z0-9]{2,4}$", ml) and base in _SUB_LANG:   # ko-KR · zh_Hans · en-US
        return (_SUB_LANG[base] + " (" + mid.split("-")[-1].split("_")[-1] + ")", _SUB_ISO.get(base, base if len(base) == 2 else "und"))
    return None

def _file_subs(h, fp, fn, direct):
    try:
        d = os.path.dirname(fp); stem = os.path.splitext(fn)[0]
        if direct:
            names = os.listdir(d)
        else:
            t, msg = _tmux_proxy("list", d, 20.0)
            if not t: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
            try: names = [x.get("name", "") for x in json.load(open(t, encoding="utf-8"))]
            finally: _proxy_drop(t)
        out = []
        for n in names:
            m = _sub_match(stem, n)
            if m: out.append({"name": n, "label": m[0], "lang": m[1]})
        out.sort(key=lambda x: (x["lang"] != "ko", x["label"], x["name"]))
        _json_reply(h, {"subs": out[:12]}, "private, max-age=30")
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"subs"}')
        except Exception: return

def _file_vtt(h, fp, fn, direct):
    """자막 → WebVTT(UTF-8). SRT 는 시각의 쉼표를 점으로 바꾸고, 윈도우에서 만든 한글(CP949)·UTF-16 도 읽는다."""
    if not fn.lower().endswith((".srt", ".vtt")): return h._done(400, b'{"err":"not a subtitle"}')
    tmp = ""
    try:
        if direct: src = fp
        else:
            tmp, msg = _tmux_proxy("copy", fp, 20.0)
            if not tmp: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
            src = tmp
        if os.path.getsize(src) > 5 * 1024 * 1024: return h._done(413, b'{"err":"too large"}')
        raw = open(src, "rb").read()
        encs = ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp949", "latin-1")
        t = None
        for enc in encs:
            try: t = raw.decode(enc); break
            except Exception: continue
        if t is None: t = raw.decode("utf-8", "replace")
        t = t.replace("\r\n", "\n").replace("\r", "\n")
        if not t.lstrip("﻿ \n").startswith("WEBVTT"):
            t = re.sub(r"(\d{1,2}:\d{2}:\d{2}),(\d{3})", r"\1.\2", t)
            t = re.sub(r"\{\\[^}]*\}", "", t)              # {\an8} 같은 ASS 꼬리표는 VTT 가 모른다
            t = "WEBVTT\n\n" + t.lstrip("﻿")
        b = t.encode("utf-8")
        h.send_response(200); h._cors()
        h.send_header("Content-Type", "text/vtt; charset=utf-8"); h.send_header("Content-Length", str(len(b)))
        h.send_header("Cache-Control", "private, max-age=30"); h.end_headers(); h.wfile.write(b)
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"vtt"}')
        except Exception: return
    finally:
        if tmp: _proxy_drop(tmp)

# 📄 문서 첫 장(④) — 맥 Quick Look(qlmanage)으로 PDF·키노트·워드·엑셀의 첫 장을 PNG 로. 카드는 작게(s), 큰 창은 크게(l).
_QLX = (".pdf", ".key", ".pages", ".numbers", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rtf")
def _file_ql(h, fp, fn, direct, size):
    if not fn.lower().endswith(_QLX): return h._done(400, b'{"err":"not a document"}')
    px = "480" if size == "s" else "1400"
    try:
        key = _file_key(fp, direct, "ql" + px)
        if not key: return h._done(404, b'{"err":"not found"}')
        os.makedirs(_CONV_DIR, exist_ok=True)
        out = os.path.join(_CONV_DIR, key + ".ql.png")
        if not os.path.exists(out):
            t, msg = _file_derive(fp, direct, "ql", 60.0, (px,))
            if not t: return h._done(415, json.dumps({"err": "ql", "detail": (msg or "")[:120]}).encode())
            try: _move_in(t, out)
            finally: _proxy_drop(t)
            _conv_prune()
        else:
            try: os.utime(out, None)
            except Exception: pass
        sz = os.path.getsize(out)
        _file_head(h, 200, "image/png", sz, os.path.splitext(fn)[0] + ".png", True, cache="private, max-age=60")
        _file_pipe(h, out, 0, sz)
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"ql"}')
        except Exception: return

def _file_pipe(h, path, start, n):
    with open(path, "rb") as f:
        f.seek(start); left = n
        while left > 0:
            ch = f.read(min(65536, left))
            if not ch: break
            h.wfile.write(ch); left -= len(ch)

_FDIAG_F = os.path.join(os.path.expanduser("~"), "Library/Logs/kkc-code/webhub-file.log")
_FDIAG_CAP = 512 * 1024
_fdiag_lock = threading.Lock()
def _file_diag(h, code):
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(h.path).query)
        kind = next((k for k in ("poster", "info", "pvs", "pv", "subs", "vtt", "ql", "conv") if (q.get(k) or [""])[0]), "")
        if not kind: kind = "play" if (q.get("inline") or [""])[0] else "dl"
        hd = h.headers; o = hd.get("Origin"); r = hd.get("Referer") or ""
        if not r: ref = "-"
        elif any(r == a or r.startswith(a + "/") for a in ALLOWED_ORIGINS): ref = "ok"
        else: ref = "same" if urllib.parse.urlparse(r).netloc == (hd.get("Host") or "") else "other"
        ln = "%s %s %s range=%s o=%s ref=%s x=%s sfs=%s sfd=%s xt=%s ck=%s name=%s ua=%s\n" % (
            time.strftime("%m-%d %H:%M:%S"), code, kind, (hd.get("Range") or "-")[:32],
            "-" if o is None else ("ok" if o in ALLOWED_ORIGINS else "other"), ref, "1" if hd.get("X-WT") == "1" else "-",
            (hd.get("Sec-Fetch-Site") or "-")[:16], (hd.get("Sec-Fetch-Dest") or "-")[:16],
            "1" if (q.get("xt") or [""])[0] else "-", "1" if _cookie_from(hd) else "-",
            os.path.basename((q.get("name") or [""])[0])[:60], re.sub(r"[\r\n\t]", " ", hd.get("User-Agent") or "-")[:140])
        with _fdiag_lock:
            try:
                if os.path.getsize(_FDIAG_F) > _FDIAG_CAP:
                    s = open(_FDIAG_F, encoding="utf-8", errors="replace").read()
                    open(_FDIAG_F, "w", encoding="utf-8").write(s[len(s) // 2:].split("\n", 1)[-1])
            except OSError:
                pass
            with open(_FDIAG_F, "a", encoding="utf-8") as f: f.write(ln)
    except Exception:
        pass

def _file_serve(h, q):
    fw = (q.get("win") or [""])[0]; fn = _fix_fname((q.get("name") or [""])[0])
    # sub = 허용목록 루트 아래의 하위 폴더. _subpath가 realpath containment로 탈출을 막는다
    cwd = _subpath(_fileroot(fw, (q.get("loc") or [""])[0]), _fix_fname((q.get("sub") or [""])[0]))
    if not cwd or not fn or "/" in fn or "\\" in fn or fn.startswith("."):
        return h._done(400, b'{"err":"bad name"}')
    if _loc_blocked((q.get("loc") or [""])[0], _fix_fname((q.get("sub") or [""])[0]), fn):   # 🔒 코드 레포·보고서의 숨김 경로·비밀 이름
        return h._done(403, b'{"err":"blocked"}')
    fp = os.path.realpath(os.path.join(cwd, fn)); rc = os.path.realpath(cwd)
    _loc = (q.get("loc") or [""])[0]
    if not (fp == rc or fp.startswith(rc + os.sep)) and not (_loc == "shots" and _subpath(cwd, fn) == fp):
        return h._done(404, b'{"err":"not found"}')
    if _loc_blocked_real(_loc, _fileroot(fw, _loc), fp):   # 🔒 바로가기를 푼 실제 경로도 숨김 · 비밀 이름이면 막는다
        return h._done(403, b'{"err":"blocked"}')
    inline = bool((q.get("inline") or [""])[0])      # 🖼미리보기·재생은 inline(브라우저가 바로 그린다)
    # ★TCC 함정: os.path.isfile()은 True를 주지만(존재는 보임) 실제 open()은 PermissionError로 막힌다 — '실제로 읽히는가'로 가른다.
    direct = False
    if not _tcc_guarded(fp):     # ★보호 폴더면 **시도조차 하지 않는다** — 시도가 곧 모달이다.
        try:
            with open(fp, "rb") as tf: tf.read(1); direct = True
        except Exception:
            direct = False
    if (q.get("conv") or [""])[0] == "jpg" and fn.lower().endswith((".heic", ".heif")):
        return _file_conv(h, fp, fn, direct)
    if (q.get("poster") or [""])[0]: return _file_poster(h, fp, fn, direct)
    if (q.get("info") or [""])[0]: return _file_info(h, fp, fn, direct)
    if (q.get("pvs") or [""])[0]: return _file_pv_status(h, fp, fn, direct, bool((q.get("go") or [""])[0]))
    if (q.get("subs") or [""])[0]: return _file_subs(h, fp, fn, direct)
    if (q.get("vtt") or [""])[0]: return _file_vtt(h, fp, fn, direct)
    if (q.get("ql") or [""])[0]: return _file_ql(h, fp, fn, direct, (q.get("ql") or [""])[0])
    if (q.get("pv") or [""])[0]:                 # 만들어 둔 미리보기를 보낸다 — 여기서부터는 캐시 파일을 보통 파일처럼(조각 포함)
        pv = _pv_ready(fp, direct)
        if not pv: return h._done(404, b'{"err":"no preview"}')
        fp, direct, fn = pv, True, os.path.splitext(fn)[0] + "_720p.mp4"
    spec = _range_spec(h.headers.get("Range"))
    tmp = ""
    try:
        if spec is not None:
            if direct:
                size = os.path.getsize(fp); r = _range_fit(spec, size); src, base = fp, 0
            else:
                cap = _MEDIA_SLICE if inline else 0
                if spec[0] == "":            # 끝에서 N 바이트 — 크기를 먼저 알아야 한다(드물다)
                    t0, msg = _tmux_proxy("slice", fp, 20.0, ("0", "0"))
                    if not t0: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
                    size = int(_proxy_meta(t0).get("size", -1)); _proxy_drop(t0)
                    r0 = _range_fit(spec, size, cap)
                    start, want = (r0[0], r0[1] - r0[0] + 1) if r0 else (0, 0)
                else:
                    start = int(spec[0])
                    want = (int(spec[1]) - start + 1) if spec[1] else (cap or _FILE_MAX)
                    if cap: want = min(want, cap)
                if want > _FILE_MAX: return h._done(413, b'{"err":"too large (>2GB)"}')
                tmp, msg = _tmux_proxy("slice", fp, 60.0, (str(start), str(want)))
                if not tmp: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
                size = int(_proxy_meta(tmp).get("size", -1))
                if size < 0: return h._done(500, b'{"err":"read"}')
                got = os.path.getsize(tmp)
                r = (start, start + got - 1) if (0 <= start < size and got > 0) else None
                src, base = tmp, start
            if r is None:                    # 만족 불가 — 파일 크기를 알려 준다
                h.send_response(416); h._cors()
                h.send_header("Content-Range", "bytes */%d" % max(size, 0)); h.send_header("Content-Length", "0"); h.end_headers()
                return
            s, e = r
            _file_head(h, 206, _file_ctype(fn), e - s + 1, fn, inline, (("Content-Range", "bytes %d-%d/%d" % (s, e, size)),))
            _file_pipe(h, src, s - base, e - s + 1)
            return
        if direct: src = fp
        else:
            tmp, msg = _tmux_proxy("copy", fp, timeout=60.0)
            if not tmp: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
            src = tmp
        sz = os.path.getsize(src)
        if sz > _FILE_MAX: return h._done(413, b'{"err":"too large (>2GB)"}')
        _file_head(h, 200, _file_ctype(fn), sz, fn, inline)
        _file_pipe(h, src, 0, sz)
        return
    except (BrokenPipeError, ConnectionResetError):
        return                               # 재생기는 필요한 만큼 받으면 끊는다 — 정상이다
    except Exception:
        try: return h._done(500, b'{"err":"read"}')
        except Exception: return
    finally:
        if tmp: _proxy_drop(tmp)             # 프록시 임시본은 항상 정리(디스크 누수 방지)

def _conv_prune(keep=300, cap=400 * 1024 * 1024):
    """변환 캐시 상한 — 최근에 본 것부터 남기고(적중하면 시각을 갱신한다) 개수·용량을 넘는 옛것을 지운다."""
    try:
        now = time.time(); fs = []
        for n in os.listdir(_CONV_DIR):
            p = os.path.join(_CONV_DIR, n)
            try: st = os.stat(p)
            except Exception: continue
            if ".pv.mp4" in n: continue       # 미리보기 영상은 _pv_prune 몫(여기서 「1시간 지난 조각」으로 지우면 안 된다)
            if not n.endswith((".jpg", ".ql.png")):
                if now - st.st_mtime > 3600:  # 죽은 변환이 남긴 조각
                    try: os.remove(p)
                    except Exception: pass
                continue
            fs.append((st.st_mtime, st.st_size, p))
        fs.sort(reverse=True); tot = 0
        for i, (mt, sz, p) in enumerate(fs):
            tot += sz
            if i >= keep or tot > cap:
                try: os.remove(p)
                except Exception: pass
    except Exception:
        pass
    _pv_prune()

def _file_conv(h, fp, fn, direct):
    """🖼HEIC·HEIF → JPEG(긴 변 2048). 원본(경로·크기·시각)이 같으면 캐시를 쓴다. 보호 폴더는 프록시 복제본을 변환한다."""
    import hashlib as _hl
    tmp = ""
    try:
        if direct:
            st = os.stat(fp); src, size, mt = fp, st.st_size, int(st.st_mtime)
        else:
            tmp, msg = _tmux_proxy("copy", fp, timeout=60.0)
            if not tmp: return h._done(404, json.dumps({"err": "not found", "detail": msg[:120]}).encode())
            md = _proxy_meta(tmp); src, size, mt = tmp, md.get("size"), md.get("mtime")
        key = _hl.sha1(("%s|%s|%s" % (fp, size, mt)).encode("utf-8", "replace")).hexdigest()
        os.makedirs(_CONV_DIR, exist_ok=True)
        out = os.path.join(_CONV_DIR, key + ".jpg")
        if not os.path.exists(out):
            part = "%s.%d.part" % (out, threading.get_ident())
            r = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "82", "-Z", "2048", src, "--out", part],
                               capture_output=True, timeout=45)
            if r.returncode != 0 or not os.path.exists(part) or os.path.getsize(part) == 0:
                try: os.remove(part)
                except Exception: pass
                return h._done(415, b'{"err":"convert"}')
            os.replace(part, out); _conv_prune()
        else:
            try: os.utime(out, None)
            except Exception: pass
        sz = os.path.getsize(out)
        _file_head(h, 200, "image/jpeg", sz, os.path.splitext(fn)[0] + ".jpg", True, cache="private, max-age=60")
        _file_pipe(h, out, 0, sz)
    except (BrokenPipeError, ConnectionResetError):
        return
    except Exception:
        try: return h._done(500, b'{"err":"convert"}')
        except Exception: return
    finally:
        if tmp: _proxy_drop(tmp)
