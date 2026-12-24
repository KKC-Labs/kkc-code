"""자동 압축 묶음: 셀이 압축을 부탁하거나(compact-ask) 컨텍스트가 문턱을 넘으면 허브가 그 셀에 /compact 와 「이어서 해줘」를 넣는다.
설정표(_AC_F) · 판정(_ac_why) · 넣기(_ac_run) · 스케줄러 틱(_ac_tick · _ac_fast).
「# 📍wt_ac:N」 표식은 서버(webterm-keys.py)에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다.
"""
import json, os, re, subprocess, threading, time
from wt_base import HOME, JOBS, OPLOG, SESS, SOCK, TMUX
from wt_sid import _agent_state_load
from wt_cell import _BULK_LOCK, _cells_wf, _relay_active, _RESV_ERRS, _RL_FOLLOW
from wt_say import _ac_hook_redo, _bulk_rec, _bulk_screen, _bulk_working, _cell_turn_running, _input_box, _input_clear, _locked, _rl_modal, _say_long, _say_to, _unqueue
from wt_models import _cell_models

_AC_F = os.path.join(os.path.dirname(JOBS), "webterm-autocompact.json")
_AC_OFF = os.path.join(HOME, ".kkc-code", "autocompact.off")
_AC_LOCK = threading.Lock()
_AC_RUN = set()                 # 지금 압축을 따라가는 셀 이름
_AC_SEEN = {}                   # 셀 이름 → 처음 「칠 때가 됐다」를 본 시각(두 틱 연속 확인)
_AC_TICK_LOCK = threading.Lock() # 12초 주기와 부탁 셀 빠른 길(_ac_fast · 3초)이 같은 셀을 두 번 치지 않게
_AC_WHY = {}
_AC_FOLLOW = "이어서 해줘 (자동 압축 뒤 자동으로 보낸 말 · 사용자 답을 기다리던 일이면 진행하지 말고 그 질문만 다시)"
_AC_COOL = 600                  # 같은 셀에 다시 칠 수 있기까지(초)
_AC_COOL_SOFT = 60
_AC_SOFT_MAX = 3
_AC_WAIT = 720
_AC_ASK = os.path.join(HOME, ".claude", "work-status", ".compact-ask-")   # + 셀 이름(compact-ask.py 와 같은 꼴)
_AC_ASK_TTL = 12 * 3600
_AC_LIM_HOLD = 1800
_AC_FAIL = {}                   # 셀 이름 → (때, 까닭) 마지막으로 안 된 압축 — 예약이 끝나 표에서 빠진 셀(단추로 시킨 한 번)도 허브가 「압축이 안 됐어요」를 보이게
_AC_T0 = {}                     # 셀 이름 → 지금 따라가는 압축을 친 시각(허브가 걸린 시간을 보인다)
_AC_LCT = {}                    # 기록 파일 → (읽은 끝 바이트, 마지막 압축 경계 시각)
def _ac_load():
    try:
        d = json.load(open(_AC_F, encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("on", True); d.setdefault("follow", "")
            if not isinstance(d.get("cells"), dict): d["cells"] = {}
            if not isinstance(d.get("log"), list): d["log"] = []
            return d
    except Exception: pass
    return {"on": True, "follow": "", "cells": {}, "log": []}
def _ac_save(d):
    tmp = "%s.tmp%d-%d" % (_AC_F, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False)
    os.replace(tmp, _AC_F)
def _ac_set(name="", left=None, on=None, follow=None):
    """허브에서: 셀 하나의 횟수(-1 = 계속 · 0 = 끔 · 1~99) · 전체 켜기/끄기 · 이어가는 말(빈 값 = 기본). → 저장한 상태"""
    with _AC_LOCK:
        d = _ac_load()
        if on is not None: d["on"] = bool(on)
        if follow is not None: d["follow"] = str(follow).strip()[:300]
        if name and left is not None:
            n = max(-1, min(99, int(left)))
            if n == 0: d["cells"].pop(name, None)
            else:
                c = d["cells"].get(name) or {}
                c.update(left=n, at=int(time.time())); c.pop("once", None); d["cells"][name] = c
        _ac_save(d)
        return d
def _ac_marker(sid8):
    """그 세션에 경보 훅 표식이 있나(정리 지시가 이미 갔다) — 세션 id 앞 8자로 찾는다(/cellmodel 은 8자만 준다)."""
    if not re.fullmatch(r"[0-9a-f]{8}", sid8 or ""): return False
    import glob as _g
    try: return bool(_g.glob(os.path.join(HOME, ".claude", "work-status", ".context-warned-" + sid8 + "*")))
    except Exception: return False
def _ac_boundary(p, off):
    """기록 파일 off 바이트 뒤에 새 압축 경계 줄이 생겼나(두 문자열을 둘 다 요구 — 화면을 캡처한 줄에 속지 않게)."""
    try:
        with open(p, "rb") as f:
            f.seek(off); tail = f.read(16 << 20).decode("utf-8", "replace")
        return any('"compactMetadata"' in ln and '"postTokens"' in ln for ln in tail.split(chr(10)))
    except Exception: return False
def _ac_comp_err(p, off):
    """off 뒤에 압축이 실패했다는 줄(<local-command-stderr>Error during compaction: …)이 적혔나 → 그 글(없으면 빈 글). 셀이 도구로 읽은 글에 같은 말이
    있어도 속지 않게, 사용자 자리의 글이 그 표시로 **시작할 때만** 본다."""
    try:
        with open(p, "rb") as f:
            f.seek(off); tail = f.read(16 << 20)
    except Exception: return ""
    out = ""
    for ln in tail.split(b"\n"):
        if b"Error during compaction" not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict) or o.get("type") not in ("system", "user") or o.get("isSidechain"): continue
        m = o.get("message") if isinstance(o.get("message"), dict) else o
        c = m.get("content") if isinstance(m, dict) else ""
        if isinstance(c, str) and c.startswith("<local-command-stderr>Error during compaction"):
            out = re.sub(r"</?local-command-stderr>", "", c).split(":", 1)[-1].strip()[:200]
    return out
def _ac_lim_left(c, now=None):
    """한도로 압축이 안 된 셀인가 → 풀리는 시각(초 · 모르면 1) 또는 0. 쉬는 시간(until)이 지났으면 0(다시 쳐 본다)."""
    l = (c or {}).get("lim")
    if not isinstance(l, dict): return 0
    try: return (int(l.get("at") or 0) or 1) if float(l.get("until") or 0) > (now or time.time()) else 0
    except Exception: return 0
def _ac_when(t):
    """풀리는 시각 → 「 · 15:00 에 풀림」 · 오늘이 아니면 날짜까지(주간 한도) · 모르면 빈 글."""
    if not t or t <= 1: return ""
    lt = time.localtime(t); return time.strftime((" · %H:%M" if lt[:3] == time.localtime(time.time())[:3] else " · %m-%d %H:%M") + " 에 풀림", lt)
def _ac_lim_clear(nm):
    """그 셀의 계정이 바뀌었다(_cell_pin_go) — 앞 계정의 한도로 쉬던 것과 방금 친 뒤 쉬는 시간을 지운다."""
    with _AC_LOCK:
        d = _ac_load(); c = d["cells"].get(nm)
        if isinstance(c, dict) and c.pop("lim", None) is not None:
            c.pop("tried", None); _ac_save(d)
def _ac_enqueued(p, off):
    ""
    try:
        with open(p, "rb") as f:
            f.seek(off); tail = f.read(16 << 20)
    except Exception: return False
    for ln in tail.split(b"\n"):
        if b'"queue-operation"' not in ln or b"/compact" not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        if o.get("operation") == "enqueue" and str(o.get("content") or "").strip() == "/compact": return True
    return False
def _ac_cn(nm):
    """셀 이름 → 표식 파일 이름 조각(경보 훅·_ctx_lim 과 같은 꼴: 공백·/·[] → '-' · 연속 '-' 하나로 · 양끝 '-' 제거)."""
    return re.sub(r"-{2,}", "-", re.sub(r"[ /\[\]]", "-", str(nm or ""))).strip("-")
def _ac_back_scan(p, n, since):
    ""
    import datetime as _dt
    end, last, blk = n, 0, 8 << 20
    with open(p, "rb") as f:
        while end > 0 and n - end < (512 << 20):
            start = max(0, end - blk)
            f.seek(start); buf = f.read(end - start)
            if start > 0:
                cut = buf.find(b"\n")
                if cut < 0: end = start; continue
                buf, end = buf[cut + 1:], start + cut + 1            # 잘린 첫 줄은 다음 덩어리에서 온전히 읽는다
            else: end = 0
            oldest = None
            for ln in buf.split(b"\n"):
                if b'"timestamp"' not in ln: continue
                try: ts = _dt.datetime.fromisoformat(json.loads(ln)["timestamp"].replace("Z", "+00:00")).timestamp()
                except Exception: continue
                if b'"compactMetadata"' in ln and b'"postTokens"' in ln: last = max(last, ts)
                oldest = ts if oldest is None else min(oldest, ts)
            if last or (since and oldest is not None and oldest < since): break
    return last
def _ac_last_compact_t(p, since=0):
    """기록 파일의 마지막 압축 경계 줄 시각(초) — 없거나 못 읽으면 0. 처음엔 끝에서 거꾸로(_ac_back_scan · since 보다 옛 줄까지),
    그 뒤로는 늘어난 곳만 읽는다(_AC_LCT · 12초마다 다시 안 읽게)."""
    import datetime as _dt
    try:
        n = os.path.getsize(p)
        off, last = _AC_LCT.get(p, (None, 0))
        if off is None or n < off:                                         # 처음 · 파일이 줄었다(다른 파일) → 끝에서 거꾸로
            last = _ac_back_scan(p, n, since)
            with open(p, "rb") as f:                                       # 다음엔 끝의 덜 쓴 줄 머리부터 읽는다(그 줄이 경계일 수 있다)
                f.seek(max(0, n - 65536)); tl = f.read(n - max(0, n - 65536))
            _AC_LCT[p] = (n - (len(tl) - tl.rfind(b"\n") - 1) if b"\n" in tl else max(0, n - 65536), last); return last
        if n == off: return last
        with open(p, "rb") as f:
            f.seek(off); buf = f.read(n - off)
    except Exception: return 0
    cut = buf.rfind(b"\n")                                                # 끝의 덜 쓴 줄은 다음에 본다
    if cut < 0: return last
    for ln in buf[:cut].split(b"\n"):
        if b'"compactMetadata"' in ln and b'"postTokens"' in ln:
            try: last = max(last, _dt.datetime.fromisoformat(json.loads(ln)["timestamp"].replace("Z", "+00:00")).timestamp())
            except Exception: pass
    _AC_LCT[p] = (off + cut + 1, last)
    return last
def _ac_asked(nm, wid):
    """셀이 compact-ask.py 로 남긴 압축 부탁이 살아 있나 → 남긴 시각(초) 또는 None. 12시간 넘었거나 그 뒤 이미 압축됐으면 지우고 None."""
    cn = _ac_cn(nm)
    if not cn: return None
    f = _AC_ASK + cn
    if not os.path.exists(f): return None
    try: t = float(json.load(open(f, encoding="utf-8")).get("t") or 0)
    except Exception: t = 0
    stale = not t or time.time() - t > _AC_ASK_TTL
    if not stale:
        p = _bulk_rec(wid, nm)
        if p and _ac_last_compact_t(p, t) > t: stale = True
    if stale:
        try: os.remove(f)
        except Exception: pass
        return None
    return t
def _ac_ask_clear(nm):
    try: os.remove(_AC_ASK + _ac_cn(nm))
    except Exception: pass
def _ac_cells_view(d=None):
    """셀마다 걸린 횟수·도는 중·마지막 결과(허브 시트·/cellmodel 칩에 붙인다)."""
    d = d or _ac_load(); now = time.time()
    def _w(nm):
        w = _AC_WHY.get(nm)
        return w[0] if w and now - w[1] < 90 else ""                  # 90초 넘게 안 갱신된 까닭은 버린다(주기가 안 돌았다 = 모름)
    return {nm: {"left": int(c.get("left") or 0), "run": 1 if nm in _AC_RUN else 0, "last": c.get("last") or None, "why": _w(nm), "t0": int(_AC_T0.get(nm) or 0) if nm in _AC_RUN else 0, "lim": _ac_lim_left(c, now)}
            for nm, c in d["cells"].items()}
def _ac_over_view(entries):
    """🧱 꽉 차 멈춘 셀의 상태 칸마다 압축 상황(acx)을 붙인다 — run · t0(친 시각) · lim(한도가 풀리는 시각 · 1 = 모름) · left · fail(막힌 뒤 마지막 압축이 안 됐다).
    상태 칸의 이름은 40자까지라 앞 40자로 맞춘다."""
    v = {}
    for nm, x in _ac_cells_view().items(): v.setdefault(nm[:40], x)
    run = {n[:40] for n in _AC_RUN}; fail = {n[:40]: t for n, (t, _w) in list(_AC_FAIL.items())}; t0 = {n[:40]: t for n, t in list(_AC_T0.items())}
    for e in entries:
        nm = str(e.get("name") or "")[:40]; x = v.get(nm) or {}; r = 1 if nm in run else 0
        e["acx"] = {"run": r, "t0": int(t0.get(nm) or 0) if r else 0, "lim": 0 if r else (x.get("lim") or 0), "left": x.get("left") or 0,
                    "fail": 1 if not r and fail.get(nm, 0) > float(e.get("ovt") or e.get("ts") or 0) else 0}
def _ac_view():
    d = _ac_load()
    return {"on": bool(d.get("on")), "off_file": os.path.exists(_AC_OFF), "follow": d.get("follow") or _AC_FOLLOW,
            "follow_default": _AC_FOLLOW, "cells": _ac_cells_view(d), "log": (d.get("log") or [])[-12:]}
def _ac_why(nm, row, byname, dup, st):
    """그 셀에 지금 /compact 를 칠 수 없는 까닭(빈 글 = 칠 때가 됐다). 셀이 부탁을 남겼으면(_ac_asked) 문턱·경보 표식 대신 그것을 본다."""
    if nm in dup or nm not in byname: return "같은 이름 둘" if nm in dup else "창 없음"
    i, wid = byname[nm]
    a = st.get(i)
    if not isinstance(a, dict) or (a.get("name") or "")[:40] != nm[:40]: a = None   # 번호가 밀린 남의 상태 — 아래에서 「훅 상태 모름」
    pre = "부탁 받음 · " if _ac_asked(nm, wid) else ("넘침 · " if a and a.get("over") else "")
    if not pre:
        if a and row and a.get("sid") and row.get("sid") and str(a["sid"])[:8] != row["sid"]: return "대화가 서로 다름(다시 확인)"
        if not row or not row.get("ctx") or not row.get("ctxlim") or row["ctx"] < row["ctxlim"]: return "문턱 아래"
        if not _ac_marker(row.get("sid") or ""): return "경보 훅 표식 없음(정리 지시 전)"
    if a is None: return pre + "훅 상태 모름"
    if (a.get("mst") or a.get("state")) == "working": return pre + "일하는 중"
    try:
        if _ac_hook_redo(_bulk_rec(wid, nm)): return pre + "훅이 턴을 되돌림(다시 쓰는 중)"   # 🔁 _ac_hook_redo 주석
    except Exception: pass
    _asked = pre.startswith("부탁 받음")   # 메인 대화 기준 — 뒤에서 도는 하위 에이전트는 압축을 막지 않는다(공식 문서: 메인 압축은 하위 기록에 영향 없음)
    if str(a.get("err") or "") in _RESV_ERRS: return pre + "한도"
    if wid in _RL_FOLLOW: return pre + "여러 셀 바꾸기가 따라가는 중"
    if _relay_active(nm): return pre + "codex 가 맡음"
    if not _asked:
        try:
            if _cells_wf([{"wid": wid, "name": nm}]): return pre + "워크플로 도는 중"
        except Exception: pass
    if _rl_modal(wid): return pre + "한도 선택창"
    scr = _bulk_screen(wid)
    if scr == "busy" and _ac_leftover(wid): scr = "ready"
    if scr == "ready" and _cell_turn_running(wid): return pre + "일하는 중(화면)"
    return "" if scr == "ready" else (pre + "화면 " + scr)

# 📍wt_ac:2
def _ac_cool(c):
    """그 셀이 방금 친 뒤 쉬는 시간(초) — 보통 10분 · 실행된 것이 없던 때(_ac_run 의 soft)는 1분."""
    try: return float(c.get("cool") or _AC_COOL)
    except Exception: return float(_AC_COOL)
def _ac_leftover(wid):
    ""
    try: b = _input_box(wid)
    except Exception: return False
    return bool(b) and [x.strip() for x in b if x.strip()] == ["/compact"]
def _ac_clear_left(wid):
    ""
    c, b = _locked(wid, lambda: (200, b"1") if (not _ac_leftover(wid) or _input_clear(wid)) else (200, b"0"))
    return c == 200 and b == b"1"
def _ac_requeue(wid, nm, texts):
    ""
    bad = 0
    for t in texts:
        try: c, _b = (_say_long(wid, nm, t) if ("\n" in t or len(t) > 1500) else _say_to(wid, nm, t))
        except Exception: c = 500
        if c != 200: bad += 1
    if not texts: return ""
    return " · 함께 꺼낸 글 %d개 도로 넣음" % (len(texts) - bad) + (" · %d개 못 넣음(터미널에서 확인)" % bad if bad else "")
_AC_WHYLOG = _AC_F[:-5] + ".why.log"   # webterm-autocompact.why.log
_AC_WHYLAST = {}
def _ac_whylog(nm, why):
    ""
    w = why or "칠 때"
    if _AC_WHYLAST.get(nm) == w: return
    _AC_WHYLAST[nm] = w
    try:
        if os.path.exists(_AC_WHYLOG) and os.path.getsize(_AC_WHYLOG) > 256 * 1024: os.replace(_AC_WHYLOG, _AC_WHYLOG + ".1")
        with open(_AC_WHYLOG, "a", encoding="utf-8") as f: f.write("%s\t%s\t%s\n" % (time.strftime("%m-%d %H:%M:%S"), nm, w))
    except Exception: pass
def _ac_tick(only=None):
    """12초마다(_scheduler) — 걸어 둔 셀이 압축할 때가 됐고 쉬는 중이면(두 틱 연속) 따라가기 실을 띄운다. 한 주기에 한 셀만.
    only = 셀 이름 모음이면 그 셀들만 본다(부탁을 남긴 셀을 3초마다 보는 빠른 길 · _ac_fast). 두 길이 겹치면 늦게 온 쪽은 건너뛴다."""
    if not _AC_TICK_LOCK.acquire(blocking=False): return
    try: return _ac_tick_in(only)
    finally: _AC_TICK_LOCK.release()
def _ac_enroll_new(d, names):
    _AC_JUNK = re.compile(r"^(?:\d+(?:\.\d+)+|zsh|bash|sh|sudo|login|ssh|tmux|node|python3?|claude|🔑.*)$")   # 잠깐 뜬 창 이름(판 번호 · 셸 · 서버용 🔑 창)
    now = int(time.time()); ch = False; live = set(names)
    for nm in list(d["cells"]):
        c = d["cells"][nm] if isinstance(d["cells"].get(nm), dict) else {}
        if nm in live:
            if "gone" in c: c.pop("gone", None); ch = True
            continue
        junk = bool(_AC_JUNK.match(nm))
        if "gone" not in c and not junk: c["gone"] = now; ch = True; continue
        if junk or now - int(c.get("gone") or now) >= 7 * 86400:
            d["cells"].pop(nm, None); ch = True
            if isinstance(d.get("seen"), list) and nm in d["seen"]: d["seen"] = [x for x in d["seen"] if x != nm]
    seen = d.get("seen")
    if not isinstance(seen, list):
        d["seen"] = sorted(set(names))[-300:]; return True
    new = [n for n in dict.fromkeys(names) if n not in seen]
    if not new: return ch
    for n in new:
        if n not in d["cells"]: d["cells"][n] = {"left": -1, "at": now, "auto": 1}
    d["seen"] = (seen + new)[-300:]
    return True

# 📍wt_ac:3
def _ac_tick_in(only=None):
    if os.path.exists(_AC_OFF): return
    with _AC_LOCK: d = _ac_load()
    on = bool(d.get("on"))                                               # 통째로 꺼 두었어도 단추로 시킨 한 번(once)은 본다 — 한도라 못 친 것을 계정을 바꾸면 이어서 친다
    if not d["cells"] or not (on or any(c.get("once") for c in d["cells"].values())) or _BULK_LOCK.locked(): return
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}\t#{automatic-rename}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
    except Exception: return
    byname = {}; dup = set(); autonm = set()
    for ln in (r.stdout or "").splitlines():
        f = ln.split("\t", 2)
        if len(f) != 3: continue
        nm = f[2]
        if re.search(r"\t[01]$", nm):                                   # 넷째 칸 = tmux 가 이름을 스스로 붙였나(1 = 「zsh」 · 판 번호처럼 실행 중 프로그램 이름)
            nm, _, au = nm.rpartition("\t")
            if au == "1": autonm.add(nm)
        if nm in byname: dup.add(nm)
        byname[nm] = (f[0], f[1])
    if byname and on:
        with _AC_LOCK:
            d = _ac_load()
            if _ac_enroll_new(d, [n for n in byname if n not in autonm and not n.startswith("🔑")]): _ac_save(d)
    now = time.time()
    for nm, c in d["cells"].items():                                     # 방금 친 셀은 쉬는 중이라고 적어 둔다(시트 「대기: …」)
        if c.get("left") and nm not in _AC_RUN and now - float(c.get("tried") or 0) < _ac_cool(c):
            _AC_WHY[nm] = ("셀이 일하던 중 · 1분 뒤 다시 봄" if c.get("cool") else "방금 침 · 10분 쉼", now)
    todo = [nm for nm, c in d["cells"].items() if c.get("left") and (on or c.get("once")) and nm not in _AC_RUN and now - float(c.get("tried") or 0) >= _ac_cool(c)]
    if only is not None: todo = [nm for nm in todo if nm in only]
    if not todo: return
    try: rows = {r.get("n"): r for r in _cell_models()}
    except Exception: return
    try: st = _agent_state_load().get("win") or {}
    except Exception: return
    for nm in todo:
        _a1 = st.get((byname.get(nm) or ("", ""))[0]) if nm not in dup else None
        if d["cells"][nm].get("once") and isinstance(_a1, dict) and (_a1.get("name") or "")[:40] == nm[:40] and not _a1.get("over"):   # 단추로 시킨 한 번(_ac_now)이 남았는데 그사이 풀렸다 — 예약을 안 남긴다
            with _AC_LOCK:
                _d1 = _ac_load()
                if (_d1["cells"].get(nm) or {}).get("once"): _d1["cells"].pop(nm, None); _ac_save(_d1)
            continue
        _lm = _ac_lim_left(d["cells"].get(nm), now)                      # 🚫 앞 압축이 계정 한도로 안 됐다 — 풀릴 때까지 되풀이하지 않는다
        if _lm:
            _AC_SEEN.pop(nm, None); _AC_WHY[nm] = ("계정이 한도라 압축 못 함" + _ac_when(_lm), now)
            _ac_whylog(nm, _AC_WHY[nm][0]); continue
        _why = _ac_why(nm, rows.get(nm), byname, dup, st)
        _AC_WHY[nm] = (_why or "곧 침(한 번 더 확인)", now); _ac_whylog(nm, _why)
        if _why: _AC_SEEN.pop(nm, None); continue
        if not _AC_SEEN.get(nm): _AC_SEEN[nm] = now; continue        # 다음 틱에 한 번 더 보고 친다
        _AC_SEEN.pop(nm, None); _AC_RUN.add(nm)
        threading.Thread(target=_ac_run, args=(byname[nm][1], nm), daemon=True).start()
        _AC_WHY[nm] = ("방금 침 · 10분 쉼", now)                       # 도는 동안은 시트가 「압축 중」 · 끝나면 이 글(다음 주기를 기다리지 않게)
        return
def _ac_fast():
    ""
    while True:
        time.sleep(3)
        try:
            if os.path.exists(_AC_OFF): continue
            d0, pre = os.path.dirname(_AC_ASK), os.path.basename(_AC_ASK)
            fs = {f[len(pre):] for f in os.listdir(d0) if f.startswith(pre)}
            if not fs: continue
            with _AC_LOCK: cells = list((_ac_load().get("cells") or {}).keys())
            only = {nm for nm in cells if _ac_cn(nm) in fs}
            if only: _ac_tick(only)
        except Exception: pass
def _ac_run(wid, nm):
    """/compact → 그 셀 기록에 새 압축 경계 → 입력줄이 두 번 연속 준비되면 이어가는 말. 결과는 그 셀 last·기록 끝에."""
    t0 = time.time(); res = None; _AC_T0[nm] = t0
    lim = None           # 🚫 계정 한도로 압축이 안 됐으면 {"at": 풀리는 시각, "until": 쉬는 끝} — 실행된 압축이 없으니 횟수도 돌려준다
    soft = ""            # 🔄 실행된 것이 없이 끝났나 — "skip"(치기 직전에 셀이 턴을 열어 안 침 · 횟수도 돌려준다) · "bounce"(친 것이 대기열에 들어 도로 뺌) → 1분만 쉰다
    spent = None
    try:
        p = _bulk_rec(wid, nm)
        try: off = os.path.getsize(p) if p else None
        except Exception: off = None
        with _AC_LOCK:                                                  # 칠 수 있을 때만 횟수 하나를 쓴다(친 뒤 실패해도 — 끝없이 다시 치지 않게)
            d = _ac_load(); c = d["cells"].get(nm)
            if not c or not c.get("left"): return
            c["tried"] = int(t0); c.pop("cool", None)                   # 못 쳐도 10분은 쉰다(같은 까닭으로 12초마다 두드리지 않게)
            if off is not None and c["left"] > 0: c["left"] -= 1; spent = c["left"]
            _ac_save(d)
        if off is None: res = ("fail", "기록 파일을 못 찾음(안 침 · 횟수 그대로)"); return
        if not _ac_clear_left(wid): res = ("fail", "입력줄에 남은 /compact 를 못 지움"); return
        try: code, _b = _say_to(wid, nm, "/compact", strict=True, idle=True)
        except Exception: code, _b = 500, b""
        if code == 409 and b'"err": "working"' in (_b or b""):
            soft = "skip"; res = ("fail", "셀이 그사이 일을 시작해 안 침(횟수 그대로)"); return
        if code != 200 and b'"unsure": 1' not in (_b or b""):
            res = ("fail", "/compact 못 넣음(%s)" % code); return
        for _ in range(4):
            time.sleep(0.75)
            if _ac_enqueued(p, off):
                try: _uc, _ub = _unqueue(wid, nm, "/compact", only=True)
                except Exception: _uc, _ub = 500, b""
                _ok = _uc == 200 and b'"ok": 1' in (_ub or b"")
                _oth = _uc == 200 and b'"err": "others"' in (_ub or b"")
                _back = ""
                if _ok:
                    for _w in range(10):
                        time.sleep(0.5)
                        if _ac_leftover(wid): _ac_clear_left(wid); break
                    try: _tx = [t for t in (json.loads((_ub or b"{}").decode("utf-8", "replace")).get("texts") or []) if str(t).strip() != "/compact"]
                    except Exception: _tx = []
                    _back = _ac_requeue(wid, nm, _tx)                   # 그래도 함께 꺼낸 글이 있으면 도로 넣는다(기록이 늦어 미리 못 본 경우)
                    soft = "bounce"                                     # 도로 뺐다 = 실행된 것이 없다 → 1분만 쉰다(못 뺀 것은 대기열에 남았으니 10분 그대로)
                res = ("fail", "셀이 일하는 중이라 " + (("넣은 /compact 를 대기열에서 도로 뺌" + _back) if _ok else
                       ("/compact 가 대기열에 듦(사용자 글과 함께라 안 뺌 · 터미널에서 확인)" if _oth else "/compact 가 대기열에 듦(못 뺌 · 터미널에서 확인)"))); return
        done = False
        while time.time() - t0 < _AC_WAIT:
            time.sleep(1.5)
            if _ac_boundary(p, off): done = True; break
            _ce = _ac_comp_err(p, off)
            if _ce and "limit" in _ce.lower():
                try: from wt_bulk import _relay_parse_reset; _at = int(_relay_parse_reset(_ce) or 0)
                except Exception: _at = 0
                _nw = time.time(); _at = _at if _at > _nw else 0                   # 이미 지난 시각이면 「모름」(시계 차이)
                lim = {"at": _at, "until": int(min(_at, _nw + _AC_LIM_HOLD) if _at else _nw + _AC_LIM_HOLD)}
                res = ("fail", "계정이 한도라 압축 못 함" + _ac_when(_at)); return
            if _ce: res = ("fail", "압축 실패: " + _ce[:60]); return
            if _rl_modal(wid): lim = {"at": 0, "until": int(time.time() + _AC_LIM_HOLD)}; res = ("fail", "압축 중 한도 선택창"); return
        if not done: res = ("fail", "%d분 안에 압축이 안 끝남" % (_AC_WAIT // 60)); return
        _ac_ask_clear(nm)                                               # 셀의 압축 부탁(있었다면)은 이걸로 끝났다
        with _AC_LOCK: fl = _ac_load().get("follow") or _AC_FOLLOW
        seen = 0; t1 = time.time(); busy = False
        while time.time() - t1 < 180:
            time.sleep(1)
            scr = _bulk_screen(wid)
            if scr in ("trust", "dialog", "shell"): res = ("half", "압축함 · 이어가는 말 못 넣음(화면이 %s)" % scr); return
            if wid in _RL_FOLLOW: res = ("half", "압축함 · 여러 셀 바꾸기가 이어서 보냄"); return      # 계정 바꾸기가 이 셀을 따라가는 중 — 둘이 같이 치지 않는다
            if _BULK_LOCK.locked(): seen = 0; continue                  # 바꾸기가 셀을 차례로 다시 띄우는 중이다(이 셀 차례가 올 수 있다)
            busy = _bulk_working(wid, nm) or (scr == "ready" and _cell_turn_running(wid))
            if scr != "ready" or busy: seen = 0; continue
            seen += 1
            if seen < 2: continue
            try: code, _b = _say_to(wid, nm, fl, strict=True, idle=True)
            except Exception: code, _b = 500, b""
            if code == 409 and b'"err": "working"' in (_b or b""):
                seen = 0; busy = True; continue
            res = ("ok", "압축 → 이어서 보냄") if code == 200 else ("half", "압축함 · 이어가는 말 못 넣음(%s)" % code)
            return
        res = ("half", "압축함 · 셀이 스스로 이어서 일함" if busy else "압축함 · 입력줄이 3분 안에 안 비어 이어가는 말 안 넣음")
    finally:
        _AC_RUN.discard(nm); _AC_T0.pop(nm, None)
        if res and res[0] == "fail" and not lim: _AC_FAIL[nm] = (time.time(), res[1])
        else: _AC_FAIL.pop(nm, None)
        if res:
            try:
                with _AC_LOCK:
                    d = _ac_load(); c = d["cells"].get(nm); t = int(time.time())
                    if c is not None:
                        c["last"] = {"t": t, "st": res[0], "msg": res[1], "secs": int(t - t0)}
                        if soft:                                                # 🔄 실행된 것이 없다 — 1분만 쉰다(잇달아 _AC_SOFT_MAX 번을 넘으면 평소대로 10분)
                            _n = int(c.get("soft") or 0) + 1
                            if _n <= _AC_SOFT_MAX: c["soft"] = _n; c["cool"] = _AC_COOL_SOFT
                            else: c.pop("soft", None); c.pop("cool", None)
                            if soft == "skip" and spent is not None and c.get("left") == spent: c["left"] = spent + 1   # 안 쳤으니 횟수를 돌려준다
                        else: c.pop("soft", None); c.pop("cool", None)
                        if lim: c["lim"] = lim; c.pop("tried", None)               # 쉬는 시간은 lim.until 이 정한다(10분 쉼과 겹치지 않게)
                        else: c.pop("lim", None)
                        if lim and spent is not None and c.get("left") == spent: c["left"] = spent + 1   # 압축된 것이 없다 — 횟수를 돌려준다(단추로 시킨 한 번도 · 계정을 바꾸면 이어서 친다)
                        if not c.get("left"): d["cells"].pop(nm, None)          # 다 쓴 예약은 끝 — 결과는 기록 끝에 남는다
                    d["log"] = (d.get("log") or [])[-29:] + [{"t": t, "name": nm, "st": res[0], "msg": res[1]}]
                    _ac_save(d)
                OPLOG.append({"t": int(time.time()), "m": "AC", "p": ("자동 압축 · %s · %s" % (nm, res[1]))[:80], "c": 200 if res[0] == "ok" else 409})
            except Exception: pass
_AC_NOW_WHY = (("같은 이름 둘", "같은 이름의 셀이 둘이에요 · 이름을 바꾼 뒤 눌러 주세요"), ("일하는 중", "셀이 일하는 중이에요"), ("한도 선택창", "셀에 한도 선택창이 떠 있어요 · 계정을 바꿔 주세요"), ("한도", "계정이 한도에 걸렸어요 · 계정을 바꿔 주세요"), ("codex", "codex 가 맡은 셀이에요"),
               ("여러 셀 바꾸기", "계정을 바꾸는 중이에요 · 잠시 뒤 다시 눌러 주세요"), ("워크플로", "워크플로가 도는 중이에요"), ("화면 busy", "입력줄에 쓰던 글이 있어요 · 보내거나 지운 뒤 눌러 주세요"),
               ("창 없음", "그 셀을 못 찾았어요"), ("화면", "셀 화면에 열린 창이 있어요 · 터미널 보기에서 닫아 주세요"))
def _ac_now(nm):
    ""
    nm = str(nm or "")
    if not nm: return 400, {"err": "셀 이름이 없어요"}
    if os.path.exists(_AC_OFF): return 409, {"err": "자동 압축이 통째로 꺼져 있어요"}
    if nm in _AC_RUN: return 200, {"ok": 1, "run": 1}
    if _BULK_LOCK.locked(): return 409, {"err": dict(_AC_NOW_WHY)["여러 셀 바꾸기"]}
    if not _AC_TICK_LOCK.acquire(timeout=6): return 409, {"err": "허브가 바빠요 · 잠시 뒤 다시 눌러 주세요"}
    try:
        if nm in _AC_RUN: return 200, {"ok": 1, "run": 1}
        if _BULK_LOCK.locked(): return 409, {"err": dict(_AC_NOW_WHY)["여러 셀 바꾸기"]}      # 기다리는 사이 시작됐을 수 있다
        byname = {}; dup = set()
        try:
            r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}"], capture_output=True, text=True, timeout=4)
            for ln in (r.stdout or "").splitlines() if r.returncode == 0 else []:
                f = ln.split("\t", 2)
                if len(f) != 3: continue
                if f[2] in byname: dup.add(f[2])
                byname[f[2]] = (f[0], f[1])
        except Exception: pass
        if nm not in byname and len(nm) == 40:                         # 상태 칸의 이름은 40자까지 — 긴 이름이면 앞 40자가 맞는 하나
            _c = [x for x in byname if x[:40] == nm]
            if len(_c) == 1: nm = _c[0]
        if nm not in byname: return 409, {"err": "그 셀을 못 찾았어요"}
        st = _agent_state_load().get("win") or {}
        a = st.get(byname[nm][0])
        if nm not in dup:
            if not isinstance(a, dict) or (a.get("name") or "")[:40] != nm[:40]: return 409, {"err": "셀 번호가 막 바뀌었어요 · 잠시 뒤 다시 눌러 주세요"}
            if not a.get("over"): return 409, {"err": "이미 풀렸어요"}
        why = _ac_why(nm, None, byname, dup, st)
        if why: return 409, {"err": next((t for k, t in _AC_NOW_WHY if k in why), "지금은 압축할 수 없어요"), "why": why}
        with _AC_LOCK:
            d = _ac_load(); c = d["cells"].get(nm)
            if not isinstance(c, dict) or not c.get("left"): c = {"left": 1, "once": 1, "at": int(time.time())}
            c.pop("lim", None); c.pop("tried", None); d["cells"][nm] = c; _ac_save(d)
        _AC_SEEN.pop(nm, None); _AC_RUN.add(nm); _AC_T0[nm] = time.time()
        threading.Thread(target=_ac_run, args=(byname[nm][1], nm), daemon=True).start()
        return 200, {"ok": 1, "run": 1}
    finally: _AC_TICK_LOCK.release()
