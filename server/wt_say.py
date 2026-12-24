"""셀에 글 넣기 · 입력줄 판정 층.
셀 입력줄 읽기 · 비우기(_input_box · _input_clear) · 글 넣기(_say_to · _say_long) · 대기열 글 되돌리기(_unqueue) ·
선택창 · 한도 창 판정(_sel_dialog · _rl_modal) · 일하는 중 판정(_bulk_working · _cell_turn_running · _ac_busy_now).
「# 📍wt_say:N」 표식은 서버에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다.
화면 한 장 장치(_snap_get · _snap_clear · _with_snap)는 globals().get 으로 찾는다(없으면 오류 없이 꺼진다).
"""
import json, os, re, subprocess, threading, time
from wt_base import JOBS, SOCK, TMUX, _PROJDIR
from wt_sid import _agent_state_load, _sid_for_win
from wt_record import _SYSREM, _cell_record, _newest_in_dir, _unpaste
from wt_tmux import _snap_clear, _snap_get, _with_snap, tmux
from wt_cell import _active_prof, _claude_start_from_ps, _map_pins, _prof_cap_state, _tgt_lock, _win_ident

# 📍wt_say:1
def _win_name_ok(tgt, want):
    """이름을 안 주면(옛 허브) 통과. ★창 ID 로 가리켰으면 그 ID 가 **실제로** 있는지도 본다 — 없는 대상에 display 가
    현재 창을 돌려주는 일이 있다(번호 대상에서 실측). 번호 대상은 돌아온 번호가 같은지 본다."""
    if not want and not str(tgt).startswith("@"): return True
    wid, nm, wi = _win_ident(tgt)
    if str(tgt).startswith("@") and wid != tgt: return False
    if ":" in str(tgt) and wi != str(tgt).split(":", 1)[1]: return False
    return (not want) or nm == want or (len(want) >= 40 and nm.startswith(want))   # 훅이 이름을 40자로 자른다(agent-state)

# 📍wt_say:2
_WIN_MOVED = json.dumps({"ok": 0, "err": "moved", "msg": "셀이 바뀌었어요 · 다시 보내 주세요"}, ensure_ascii=False).encode()
_TRUST_NO = re.compile(r"❯\s*(?:\d[.)]\s*)?No, exit")
def _trust_exit_armed(tgt):
    try:
        _sg = globals().get("_snap_get"); _sv = _sg(tgt, "text") if _sg else None   # 📸 보내기 검사 중이면 떠 둔 장에서
        if _sv is None:
            r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", tgt], capture_output=True, text=True, timeout=3); _sv = r.stdout or ""
        lines = [l for l in _sv.splitlines() if l.strip()]
        tail, last = "\n".join(lines[-14:]), "\n".join(lines[-3:])
        # ★진짜 확인창은 맨 아래가 「Enter to confirm」이고 그 아래 Claude 입력창·푸터가 없다. 셀이 답장에서 이 창을
        #   **인용**하면 같은 글이 화면에 보이지만 그 뒤에 입력창·푸터가 온다 — 그걸로 가른다(대화 보기 가짜 피커 wt-v277 과 같은 병).
        return bool(_TRUST_NO.search(tail) and "enter to confirm" in last.lower()
                    and not re.search(r"bypass permissions|for agents|shift\+tab", last))
    except Exception:
        return False                                # 판단 못 하면 막지 않는다(fail-open)
_TRUST_BLOCK = json.dumps({"ok": 0, "err": "trust-dialog",
                           "msg": "확인창(선택이 No, exit)이 떠 있어 보내지 않았어요. 터미널 보기에서 「Yes」 쪽을 고르세요"},
                          ensure_ascii=False).encode()

_IB_CSI = re.compile(r"\x1b\[([0-9;?]*)([A-Za-z])")
_IB_RULE = re.compile(r"^\s*─{3,}")
_IB_TITLED = re.compile(r"\s─+\s*$")
_IB_HEADS = ("❯", "!")                 # 입력줄 머리 — 「!」는 셸 모드(빈 입력에서 ! 를 치거나 ↑ 가 셸 명령 대기 글을 꺼냈을 때 · 본체 kG). 거기 친 글은 셸에서 돈다
def _ib_sgr(params, st):
    """SGR 인자 → (옅음, 반전) 상태. 38/48/58 색 지정 뒤의 숫자(5;n · 2;r;g;b)는 건너뛴다 — 그 안의 2·7 을 옅음·반전으로 읽지 않게."""
    dim, inv = st
    ps = params.split(";") if params else ["0"]; k = 0
    while k < len(ps):
        p = ps[k] or "0"
        if p in ("38", "48", "58") and k + 1 < len(ps):
            k += 3 if ps[k + 1] == "5" else (5 if ps[k + 1] == "2" else 1); continue
        if p == "0": dim = inv = False
        elif p == "2": dim = True
        elif p == "22": dim = False
        elif p == "7": inv = True
        elif p == "27": inv = False
        k += 1
    return dim, inv
def _ib_nodim(raw):
    ""
    cells = []; st = (False, False); i = 0
    while i < len(raw):
        if raw[i] == "\x1b":
            m = _IB_CSI.match(raw, i)
            if m:
                if m.group(2) == "m": st = _ib_sgr(m.group(1), st)
                i = m.end(); continue
            i += 1; continue
        cells.append((raw[i], st[0], st[1])); i += 1
    out = []
    for j, (ch, dm, iv) in enumerate(cells):
        if dm: continue
        if iv and j + 1 < len(cells) and cells[j + 1][1]: continue      # 안내문·추천 문구의 첫 글자(커서 자리)
        out.append(ch)
    return "".join(out)
def _ib_dimtext(raw, head=""):
    ""
    cells = []; st = (False, False); i = 0
    while i < len(raw):
        if raw[i] == "\x1b":
            m = _IB_CSI.match(raw, i)
            if m:
                if m.group(2) == "m": st = _ib_sgr(m.group(1), st)
                i = m.end(); continue
            i += 1; continue
        cells.append((raw[i], st[0], st[1])); i += 1
    if head:
        k = next((j for j, c in enumerate(cells) if c[0] == head), -1)
        if k >= 0:
            cells = cells[k + 1:]
            while cells and cells[0][0] in (" ", "\xa0") and not cells[0][2]: cells = cells[1:]
    out = []
    for j, (ch, dm, iv) in enumerate(cells):
        if dm: out.append(ch); continue
        if iv and j + 1 < len(cells) and cells[j + 1][1]: out.append(ch); continue   # 추천 첫 글자(커서 자리 · 반전)
        if not ch.strip() or ch == "\xa0": out.append(" "); continue
        return None
    return "".join(out)
# 💡 추천이 아닌 고정 안내문(같은 「첫 글자 반전 + 나머지 옅게」로 그려진다) — 대화 보기에 추천으로 띄우지 않는다.
_IB_HINTS = re.compile(r"^(Press up to edit queued messages|Try \"|Type a message|Waiting|Queued messages?)", re.I)
def _ib_suggest(tgt):
    ""
    m, rows = _ib_scan(tgt, dim=True)
    if m != "prompt" or not rows: return ""
    s = re.sub(r"\s+", " ", " ".join(r.strip() for r in rows)).strip()
    if not s or _IB_HINTS.match(s): return ""
    if s[:1] == "!": return ""
    return s[:500]
def _ib_scan(tgt, dim=False):
    """그 창 Claude Code 입력줄 → (모드, 친 글 줄 목록). dim=True 면 친 글 대신 옅은 글(추천 문구) 줄 목록 · 친 글이 섞이면 목록 자리에 None(💡 _ib_suggest). 모드: "prompt"(「❯」 보통 입력) · "bash"(「!」 셸 모드) · None(입력줄을 못 찾음 —
       선택창·확인창·셸 화면이다). 모양: 가로줄(위 줄에 세션 제목이 끼기도 한다) · 머리(❯ 또는 !) · 가로줄 · 상태줄."""
    _sg = globals().get("_snap_get"); _sv = _sg(tgt, "cap") if _sg else None   # 📸 보내기 검사 중이면 떠 둔 장에서(-e 그대로)
    if _sv is None:
        try:
            r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-e", "-t", tgt], capture_output=True, text=True, timeout=3)
        except Exception:
            return "err", None
        if r.returncode != 0: return "err", None
        _sv = r.stdout or ""
    raw = _sv.split("\n")
    vis = [_IB_CSI.sub("", l) for l in raw]
    bot = None
    le = next((i for i in range(len(vis) - 1, -1, -1) if vis[i].strip()), -1)
    for i in range(le, -1, -1):
        s = vis[i].strip()
        if not s: continue
        if len(s) >= 6 and set(s) <= {"─"}: bot = i; break
        if le - i > 14: return None, None    # 맨 아래 상태줄 몇 줄 안에 바닥 가로줄이 있어야 한다
    if bot is None: return None, None
    top = next((i for i in range(bot - 1, max(-1, bot - 80), -1)
                if _IB_RULE.match(vis[i]) or (_IB_TITLED.search(vis[i]) and vis[i + 1].lstrip()[:1] in _IB_HEADS)), None)
    if top is None or top + 1 >= bot: return None, None
    hd = vis[top + 1].lstrip()[:1]
    if hd not in _IB_HEADS: return None, None
    out = []
    if dim:                                               # 💡 추천 문구 — 친 글이 한 줄이라도 섞이면 추천이 아니다(None)
        for k, i in enumerate(range(top + 1, bot)):
            t = _ib_dimtext(raw[i], hd if k == 0 else "")
            if t is None: return ("bash" if hd == "!" else "prompt"), None
            out.append(t.strip())
        while out and not out[-1]: out.pop()
        return ("bash" if hd == "!" else "prompt"), out
    for k, i in enumerate(range(top + 1, bot)):
        t = _ib_nodim(raw[i])
        if k == 0: t = t.split(hd, 1)[1] if hd in t else t
        out.append(t.strip())
    while out and not out[-1]: out.pop()
    return ("bash" if hd == "!" else "prompt"), (out if any(out) else [])
def _input_box(tgt):
    """그 창 Claude Code 입력줄에 **친 글** → 줄 목록(빈 입력이면 []). 입력줄을 못 찾거나 셸 모드면 None
       (그때는 부르는 쪽이 예전처럼 동작한다 · fail-open — 셸 모드는 보내는 쪽이 _input_mode 로 따로 막는다)."""
    m, out = _ib_scan(tgt)
    return out if m == "prompt" else None
def _input_mode(tgt): return _ib_scan(tgt)[0]
_RL_PREFILL = ["continue"]   # 한도에 걸리면 Claude Code 가 빈 입력줄에 미리 채우는 글(본체 2.1.296 armRateLimitAutoContinue · 5시간 한도+깃발) — 사람이 친 글이 아니다
def _drafts_of(tgts):
    ""
    def one(t):
        try: m, rows = _ib_scan(t)
        except Exception: return ""
        if not rows or rows == _RL_PREFILL: return ""
        s = re.sub(r"\s+", " ", " ".join(r.strip() for r in rows)).strip()
        return ("! " + s) if s and m == "bash" else s
    had = [t for t in tgts if one(t)]
    if not had: return {}
    time.sleep(0.6)
    got = {t: one(t) for t in had}
    return {t: (s[:60] + "…" if len(s) > 60 else s) for t, s in got.items() if s}
def _draft_block(items):
    """쓰던 글이 있어 멈춘 응답(409 본문) — items = [(창 ID, 셀 이름, 글 앞부분)]. 허브가 이 목록으로 묻고, 하겠다면 draft=1(한 셀) · d=창ID(여러 셀)로 다시 보낸다."""
    nm = ", ".join(n for _w, n, _t in items[:4]) + (" 외 %d개" % (len(items) - 4) if len(items) > 4 else "")
    return {"ok": 0, "blocked": "draft", "drafts": [{"wid": w, "name": n, "text": t} for w, n, t in items],
            "err": "터미널에 보내지 않은 글이 있어요(%s) · 보내거나 지운 뒤 다시 눌러 주세요" % nm}
def _copy_mode_off(tgt):
    _sg = globals().get("_snap_get"); _sv = _sg(tgt, "mode") if _sg else None
    if _sv == "0": return                                # 📸 떠 둔 장에서 copy-mode 아님 — tmux 를 안 띄운다(「1」이면 아래에서 풀고 장은 tmux() 가 버린다)
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tgt, "#{pane_in_mode}"], capture_output=True, text=True, timeout=3)
        if (r.stdout or "").strip() == "1":
            tmux("send-keys", "-X", "-t", tgt, "cancel"); time.sleep(0.05)
    except Exception: pass
def _input_clear(tgt, rounds=5):
    """입력줄을 비운다 — 커서 **뒤**는 Ctrl+K, 커서 **앞**은 Ctrl+U 로 화면 줄 수의 두 배만큼 지우고, 화면으로 확인하며 되풀이한다.
       비웠으면 True · 입력줄을 못 읽으면 False(모르는 화면엔 키를 더 보내지 않는다).
       ★본체 2.1.287 코드로 확인한 동작(기본 키 묶음에 C-k·C-u·C-e 는 없다 — 입력줄 편집으로만 간다):
         Ctrl+U = 커서에서 **화면 줄(감긴 줄)** 앞까지 · 줄 첫 칸이면 윗줄 통째 · 바로 앞이 줄바꿈이면 그것 하나
         Ctrl+K = 커서에서 화면 줄 끝까지 · 줄 끝이면 다음 줄 통째 · 바로 뒤가 줄바꿈이면 그것 하나
         Ctrl+E = **논리 줄** 끝 — 그래서 옛 판(C-e+C-u)은 커서가 첫 논리 줄에 있고 뒤에 줄바꿈 글이 있으면 영영 못 지웠다."""
    for _ in range(rounds):
        box = _input_box(tgt)
        if box is None: return False
        if not box: return True
        n = 2 * len(box) + 1                  # 화면 줄 + 줄바꿈(빈 입력에서 C-k·C-u 는 아무 일도 안 한다)
        for _l in range(n): tmux("send-keys", "-t", tgt, "C-k")
        for _l in range(n): tmux("send-keys", "-t", tgt, "C-u")
        time.sleep(0.2)
    return _input_box(tgt) == []
def _ib_json(d): return json.dumps(d, ensure_ascii=False).encode()
_SEND_FAIL = _ib_json({"ok": 0, "err": "send", "msg": "셀에 글을 넣지 못했어요 · 다시 보내 주세요"})
_MERGE_STUCK = _ib_json({"ok": 0, "err": "stuck", "msg": "새 글을 붙이지 못했어요 · 꺼낸 대기 글은 터미널 입력줄에 있어요(터미널 보기에서 확인해 주세요)"})
def _rc0(r): return r is None or getattr(r, "returncode", 1) == 0   # None = 결과를 모름(옛 wt_tmux · 시험 대역) → 예전처럼 성공으로 본다(섞인 판에서 전 셀 보내기가 막히지 않게)
_SEND_UNSURE = _ib_json({"ok": 0, "err": "screen", "unsure": 1, "msg": "글이 들어갔는지 확인하지 못했어요 · 다시 보내기 전에 터미널 보기에서 확인해 주세요"})   # err 는 허브가 이미 아는 이름이라 저절로 다시 보내지 않는다 · unsure = 이미 들어갔을 수 있다(서버 안 다시 보내기도 이 표시를 본다)
def _send(*a):
    ""
    if "-l" in a and str(a[-1]).endswith(";"): a = a[:-1] + (str(a[-1])[:-1] + "\\;",)
    try: return _rc0(tmux(*a))
    except Exception: return False
def _enter_seen(tgt, back=12.0, hold=6.0):
    ""
    t0 = time.time(); seen = 0
    while True:
        m, box = _ib_scan(tgt)
        if m == "prompt" and not box: return True
        now = time.time()
        if m != "err":
            seen = seen or now
            if now - seen >= hold: return False if m == "prompt" else None
        if now - t0 >= (back + hold if seen else back): return None
        time.sleep(0.4)
def _enter(tgt):
    ""
    try: ok = _rc0(tmux("send-keys", "-t", tgt, "Enter"))
    except subprocess.TimeoutExpired: ok = _enter_seen(tgt)
    except Exception: ok = False
    if ok: return None
    return (409, _SEND_UNSURE) if ok is None else _sent_fail(tgt)
def _sent_fail(tgt):
    ""
    try:
        for _ in range(20):
            if _ib_scan(tgt)[0] != "err": break
            time.sleep(0.4)
        _ic = globals().get("_input_clear")
        if _ic: _ic(tgt)
    except Exception: pass
    return 500, _SEND_FAIL
_IB_STUCK = _ib_json({"ok": 0, "err": "stuck", "msg": "터미널 입력줄을 비우지 못했어요 · 터미널 보기에서 확인해 주세요"})
_IB_BUSY = _ib_json({"ok": 0, "err": "busy", "msg": "이 셀에 다른 보내기가 진행 중이에요 · 잠시 뒤 다시 보내 주세요"})
_IB_NOTREADY = _ib_json({"ok": 0, "err": "notready", "msg": "Claude 입력줄이 안 보여요 · 잠시 뒤 다시 보내 주세요"})
_IB_WORKING = _ib_json({"ok": 0, "err": "working", "msg": "셀이 일하는 중이에요"})   # idle 보내기(자동 압축)만 — 대화 보기 보내기는 일하는 중에도 넣는다(대기 글)
_SEL_BLOCK = _ib_json({"ok": 0, "err": "dialog", "msg": "선택창이 떠 있어요 · 터미널 보기에서 골라 주세요"})   # 판정은 아래 /pick 구간의 _sel_dialog
_SHELL_BLOCK = _ib_json({"ok": 0, "err": "shell", "msg": "터미널 입력줄이 셸(!) 모드예요 · 터미널 보기에서 확인해 주세요"})
_CLAUDE_OFF = _ib_json({"ok": 0, "err": "shell", "msg": "이 셀의 Claude 가 꺼져 있어요 · 셀을 다시 시작해 주세요"})
def _claude_down(tgt, young=180, fresh=60):
    """입력줄이 안 보이는 셀이 지금 글을 못 받나 → "off"(Claude 가 꺼진 맨 셸) · "boot"(판이 뜬 지 fresh 초 · claude 가 뜬 지 young 초 안) · ""(보내도 된다 · 모름)."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tgt, "#{pane_pid}\t#{window_index}\t#{window_name}\t#{pane_current_command}\t#{pane_start_command}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t", 4)
        if r.returncode != 0 or len(f) != 5 or not f[0].isdigit() or "codex-relay.py" in f[4]: return ""
        a = (_agent_state_load().get("win") or {}).get(f[1])            # 허브 「새 셀」로 연 창은 시작 명령이 비어 있다 — 훅이 보고한 셀이면 Claude 셀이다
        if "resume-cell.sh" not in f[4] and not (isinstance(a, dict) and a.get("sid") and (a.get("name") or "")[:40] == f[2][:40]): return ""
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,lstart=,comm="], capture_output=True, text=True, timeout=8, env=dict(os.environ, LC_ALL="C", LANG="C")).stdout or ""
        ln = next((x.split() for x in ps.splitlines() if x.split()[:1] == [f[0]]), None)
        if not ln: return ""
        now = time.time(); cl = _claude_start_from_ps(ps, f[0])
        if cl: return "boot" if now - cl < young else ""
        age = now - time.mktime(time.strptime(" ".join(ln[2:7]), "%a %b %d %H:%M:%S %Y"))
        if age < fresh: return "boot"
        if os.path.basename(f[3]).lstrip("-") not in ("zsh", "bash", "sh", "fish"): return ""
        if age < young and "resume-cell.sh" in (subprocess.run(["ps", "-o", "args=", "-p", f[0]], capture_output=True, text=True, timeout=4).stdout or ""): return "boot"   # 바쁜 기계에선 claude 가 뜨기까지 1분을 넘는다(끝나면 판이 맨 zsh 로 바뀐다)
        return "off"
    except Exception: return ""
def _locked(tgt, fn, *a):
    lk = _tgt_lock(tgt)
    if not lk.acquire(timeout=12): return 409, _IB_BUSY
    try: return fn(*a)
    finally: lk.release()
def _ib_check(tgt, clear):
    """보내기 전 입력줄 — 남은 글이 있으면 (409, 본문) 을 돌려준다(clear 면 비우고 None). 비었거나 입력줄이 아닌 화면이면 None."""
    box = _input_box(tgt)
    if not box: return None
    if not clear:
        return 409, _ib_json({"ok": 0, "err": "leftover", "text": " ".join(box)[:240], "msg": "터미널 입력줄에 남은 글이 있어요"})
    return None if _input_clear(tgt) else (409, _IB_STUCK)
_SAY_SLOWLOG = (os.path.join(os.path.dirname(JOBS), "webterm-say-slow.log") if JOBS else "") if globals().get("__file__") else ""
class _SayT:
    def __init__(self): self.t0 = self.t = time.time(); self.st = []
    def mark(self, nm):
        n = time.time(); self.st.append("%s %.1f" % (nm, n - self.t)); self.t = n
    def done(self, kind, tgt, r):
        tot = time.time() - self.t0
        if tot < 2.0 or not _SAY_SLOWLOG: return
        try:
            la = "%.0f" % os.getloadavg()[0]
            if os.path.exists(_SAY_SLOWLOG) and os.path.getsize(_SAY_SLOWLOG) > 256 * 1024: os.replace(_SAY_SLOWLOG, _SAY_SLOWLOG + ".1")
            with open(_SAY_SLOWLOG, "a", encoding="utf-8") as f:
                f.write("%s\t%s\t%s\t%s\t%.1f초\t부하 %s\t%s\n" % (time.strftime("%m-%d %H:%M:%S"), kind, tgt, (r or [""])[0], tot, la, " · ".join(self.st)))
        except Exception: pass
def _cap_block_for(tgt):
    """그 셀이 쓰는 계정(고정표 · 없으면 기본 계정)이 이번 주 한도를 넘었으면 (409, 본문) · 아니면 None."""
    try:
        _wid, wn, _wi = _win_ident(tgt)
        st = _prof_cap_state(_map_pins().get(wn or "") or _active_prof())
        if st and st.get("over") and st.get("block", True): return 409, _ib_json({"ok": 0, "err": "cap", "msg": "🧢 " + st["why"]})
    except Exception: return None
    return None
def _say_to(tgt, want, txt, clear=False, merge=False, strict=False, idle=False):
    """🎯 그 창에 한 줄 + Enter → (code, body). 이름이 다르면 409 moved · 확인창이면 409 trust · 선택창이면 409 dialog ·
       입력줄에 남은 글이 있으면 409 leftover. merge 면 아직 안 읽은 대기 글과 합쳐 한 덩어리로 넣는다(_merge_queued · 대화 보기만 켠다).
       strict 면 Claude 입력줄이 **보이고 비었을 때만** 친다(못 찾으면 409 notready · 여러 셀 바꾸기 — 보통은 못 찾으면 통과다).
       idle 이면 **치기 바로 앞에서** 셀이 턴을 도는지 한 번 더 보고, 돌면 안 친다(409 working · 자동 압축 — _ac_busy_now).
       셀마다 하나씩(_tgt_lock)."""
    _ws = globals().get("_with_snap")                   # 📸 화면 한 장(장치가 없으면 — 시험이 함수만 떼어 돌릴 때 — 예전처럼)
    T = _SayT(); r = (_locked(tgt, _ws, tgt, _say_to_in, tgt, want, txt, clear, merge, strict, T, idle) if _ws else _locked(tgt, _say_to_in, tgt, want, txt, clear, merge, strict, T, idle)); T.done("say", tgt, r); return r
def _say_to_in(tgt, want, txt, clear, merge, strict=False, T=None, idle=False):
    mk = T.mark if T else (lambda n: None); mk("잠금")
    if not _win_name_ok(tgt, want): return 409, _WIN_MOVED
    _cb = _cap_block_for(tgt)
    if _cb: return _cb                                   # 🧢 계정 주간 한도(위 주석)
    _copy_mode_off(tgt)                                  # 📜 스크롤해 둔 창이면 빠져나온다(키가 copy-mode 로 가지 않게)
    if _trust_exit_armed(tgt): return 409, _TRUST_BLOCK   # 🔐 확인창의 No, exit 를 누르지 않게
    mk("이름·확인창")
    _sd = _sel_dialog(tgt)
    if _sd: return 409, _SEL_BLOCK
    _md = _input_mode(tgt)
    if _sd is None or _md == "err": return 409, _IB_NOTREADY
    if _md == "bash": return 409, _SHELL_BLOCK           # 🐚 셸 모드 입력줄에 쳐 넣지 않는다(위 주석)
    _dn = _claude_down(tgt) if _md is None else ""
    if _dn: return 409, (_IB_NOTREADY if _dn == "boot" else _CLAUDE_OFF)
    if strict and _input_mode(tgt) != "prompt": return 409, _IB_NOTREADY
    _lo = _ib_check(tgt, clear)
    (globals().get("_snap_clear") or (lambda: None))()   # 📸 읽기 검사 끝 — 합치기 · 치기 직전 확인(idle)은 새로 읽는다
    mk("선택창·입력줄")
    if _lo: return _lo
    if merge:
        _mg = _merge_queued(tgt, txt, False, mk); mk("합치기")
        if _mg: return _mg
    if txt.startswith("/") and " " not in txt: txt += " "   # /compact 처럼 인자 없는 명령 — 자동완성 팝업이 Enter 를 먹지 않게
    if idle and _ac_busy_now(tgt, want): mk("일하는 중"); return 409, _IB_WORKING
    if not _send("send-keys", "-t", tgt, "-l", "--", txt): return _sent_fail(tgt)   # 일부만 들어갔을 수 있다 — 비운다
    time.sleep(0.12)
    _en = _enter(tgt)
    if _en: return _en
    return 200, b""

# 📍wt_say:4
def _say_long(tgt, want, txt, clear=False, merge=False):
    """📋 그 창에 여러 줄·긴 글을 괄호 붙여넣기 + Enter → (code, body). merge 는 _say_to 와 같다. 셀마다 하나씩(_tgt_lock)."""
    _ws = globals().get("_with_snap")
    T = _SayT(); r = (_locked(tgt, _ws, tgt, _say_long_in, tgt, want, txt, clear, merge, T) if _ws else _locked(tgt, _say_long_in, tgt, want, txt, clear, merge, T)); T.done("say-long", tgt, r); return r
def _say_long_in(tgt, want, txt, clear, merge, T=None):
    mk = T.mark if T else (lambda n: None); mk("잠금")
    txt = str(txt).replace("\r\n", "\n").replace("\r", "\n")
    txt = "".join(c for c in txt if c in "\n\t" or c.isprintable())[:200000]
    if not txt.strip(): return 400, b""
    if not _win_name_ok(tgt, want): return 409, _WIN_MOVED
    _cb = _cap_block_for(tgt)
    if _cb: return _cb                                   # 🧢 계정 주간 한도
    _copy_mode_off(tgt)
    if _trust_exit_armed(tgt): return 409, _TRUST_BLOCK
    mk("이름·확인창")
    _sd = _sel_dialog(tgt)
    if _sd: return 409, _SEL_BLOCK
    _md = _input_mode(tgt)
    if _sd is None or _md == "err": return 409, _IB_NOTREADY
    if _md == "bash": return 409, _SHELL_BLOCK
    _dn = _claude_down(tgt) if _md is None else ""       # 🔌 위 _say_to_in 과 같다
    if _dn: return 409, (_IB_NOTREADY if _dn == "boot" else _CLAUDE_OFF)
    _lo = _ib_check(tgt, clear)
    (globals().get("_snap_clear") or (lambda: None))()   # 📸 읽기 검사 끝(위 _say_to_in 과 같다)
    mk("선택창·입력줄")
    if _lo: return _lo
    if merge:
        _mg = _merge_queued(tgt, txt, True, mk); mk("합치기")
        if _mg: return _mg
    bn = "kkcsay%d" % threading.get_ident()
    lr = subprocess.run([TMUX, "-L", SOCK, "load-buffer", "-b", bn, "-"], input=txt.encode("utf-8"), capture_output=True, timeout=6)
    if lr.returncode != 0: return 500, b""
    if not _send("paste-buffer", "-p", "-d", "-b", bn, "-t", tgt):
        _send("delete-buffer", "-b", bn); return _sent_fail(tgt)     # 붙이지 못하면 -d 가 안 지운 버퍼도 치운다 · 일부 붙었으면 비운다
    time.sleep(0.25)
    _en = _enter(tgt)
    if _en: return _en
    return 200, b'{"ok":1}'
def _ib_norm(s): return re.sub(r"\s+", "", str(s or ""))
def _ib_same(row_x, ex):
    ""
    rx = _ib_norm(row_x)
    return rx == ex or (len(str(row_x or "")) >= 8000 and len(rx) >= 1000 and ex.startswith(rx))
def _rec_file(win):
    """그 셀 기록 파일(_cell_record 와 같은 해석) — 못 찾으면 ""."""
    try:
        sid = _newest_in_dir(_sid_for_win(win))
        if not sid: return ""
        import glob as _g
        hit = _g.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl"))
        return hit[0] if hit else ""
    except Exception: return ""
def _rec_popped(p, off):
    """기록 파일 off 바이트 뒤에 적힌 ↑ 꺼냄(popAll) 글 — 꺼낸 순서. 본체가 꺼낸 글마다 한 줄씩 남긴다(내용 = 펼친 원문).
       글이 문자열이 아니면(그림이 붙은 대기 글 · 본체: value 가 문자열일 때만 content) 내용 없이 남는다 — 그 자리는 None."""
    out = []
    try:
        with open(p, "rb") as f:
            f.seek(off); buf = f.read(8000000)
        for ln in buf.split(b"\n"):
            if b'"popAll"' not in ln: continue
            try: o = json.loads(ln)
            except Exception: continue
            if isinstance(o, dict) and o.get("operation") == "popAll": out.append(o["content"] if isinstance(o.get("content"), str) else None)
    except Exception: pass
    return out
_REC_HUB_N = "150"
def _queued_rows(wi, mk=None):
    ""
    try:
        sid = _newest_in_dir(_sid_for_win(wi))
        if mk: mk("합치기·세션 찾기")
        if not sid: return []                                           # 세션을 못 찾았다 — 예전과 같다(_cell_record 가 빈 행을 줬다)
        rows = _cell_record(wi, n=_REC_HUB_N, want=sid).get("rows", [])
    except Exception: return None
    return [str(r.get("x", "")) for r in rows if r.get("r") == "user" and r.get("mid")]
def _rec_after(p, off, needle):
    """기록 파일 off 뒤에 needle(공백 무시)을 담은 대기열 넣기·사람 메시지가 적혔는가 — 합친 글이 실제로 들어갔는지(화면은 확인창이 뜨거나 큰 붙여넣기면 늦다)."""
    nd = _ib_norm(needle)
    if not nd: return False
    try:
        with open(p, "rb") as f:
            f.seek(off); buf = f.read(8000000)
    except Exception: return False
    for ln in buf.split(b"\n"):
        if not ln.strip(): continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict): continue
        if o.get("type") == "queue-operation" and o.get("operation") == "enqueue" and isinstance(o.get("content"), str) and nd in _ib_norm(o["content"]): return True
        m = o.get("message") if isinstance(o.get("message"), dict) else {}
        if m.get("role") == "user":
            c = m.get("content")
            t = c if isinstance(c, str) else "".join(b.get("text", "") for b in (c or []) if isinstance(b, dict) and b.get("type") == "text")
            if nd in _ib_norm(t): return True
    return False
_MG_SCREEN = _ib_json({"ok": 0, "err": "screen", "msg": "터미널 입력줄을 확인하지 못해 보내지 않았어요 · 터미널 보기에서 확인해 주세요"})
def _merge_queued(tgt, txt, long=False, mk=None):
    """합쳤으면 (200, 본문) · 합칠 수 없거나 확인이 안 되면 (409, 본문) · 합치지 않을 때는 None(부르는 쪽이 평소대로).
       ①입력줄이 **보이고 비어 있을 때만** ↑ — 선택창·확인창이면 ↑ 가 선택 커서를 옮긴다(검토 3a) ②꺼냄 기록은 대기 글 수만큼 모일 때까지(검토 6)
       ③꺼냄 기록이 없으면 기록을 다시 읽어 대기 글이 그 사이 전달됐는지 본다 — 전달됐으면 ↑ 가 부른 입력 기록을 지우고 평소대로,
         확인이 안 되면(입력줄이 화면보다 길거나 기록이 늦다) **지우지 않고** 멈춘다(검토 1·3b — 지우면 꺼낸 대기 글이 사라진다)
       ④그림이 붙은 대기 글은 합친 글을 맞게 못 보여 주니 입력줄에 둔 채 멈춘다(검토 4) ⑤Enter 뒤에는 **기록**으로 들어갔는지 본다(검토 2)."""
    mk = mk or (lambda n: None)
    t0 = str(txt or "").strip()
    import re as _re
    _cmd = lambda s: bool(_re.match(r"^(?:!|/[A-Za-z][\w:.\-]*(?:\s|$))", s))
    if not t0 or _cmd(t0): return None
    if _input_box(tgt) != []: return None
    _wid, _wn, _wi = _win_ident(tgt)
    if not _wi: return None
    try:
        _st = ((_agent_state_load() or {}).get("win") or {}).get(str(_wi)) or {}
        if _st.get("state") == "idle" and (_st.get("mst") or "idle") == "idle" and time.time() - float(_st.get("ts") or 0) < 6 * 3600: return None
    except Exception: pass
    mk("합치기·상태"); q = _queued_rows(_wi, mk); mk("합치기·대기 글 읽기")
    if not q or any(_cmd(x.lstrip()) for x in q): return None
    p = _rec_file(_wi)
    if not p: return None
    try: off = os.path.getsize(p)
    except Exception: return None
    tmux("send-keys", "-t", tgt, "Up")
    pop = []; deadline = time.time() + 2.1
    while time.time() < deadline:
        time.sleep(0.15)
        pop = _rec_popped(p, off)
        if len(pop) >= len(q): break
    if pop and len(pop) < len(q):
        time.sleep(0.4); pop = _rec_popped(p, off)
    if not pop:
        time.sleep(0.6); pop = _rec_popped(p, off)
    mk("합치기·꺼냄")
    if not pop:
        if _input_mode(tgt) == "bash":                                  # 🐚 ↑ 가 입력 기록의 「!명령」을 셸 모드로 불러왔다 — 지우지도 잇지도 않는다
            return 409, _ib_json({"ok": 0, "err": "shell", "msg": "입력줄에 셸 명령(!)이 불려 와 보내지 않았어요 · 터미널 보기에서 확인해 주세요"})
        after = _input_box(tgt)
        if after == []: return None                                     # 아무것도 안 올라왔다 — 평소대로
        q2 = _queued_rows(_wi)
        delivered = q2 is not None and not any(x in q2 for x in q)      # 대기 중이던 글이 이제 대기 중이 아니다 = 그 사이 전달됐다
        if after is None or not delivered: return 409, _MG_SCREEN
        if not _input_clear(tgt): return 409, _IB_STUCK
        return None                                                      # ↑ 가 불러온 입력 기록을 지웠다 — 새 글만 평소대로
    if any(c is None for c in pop):
        return 409, _ib_json({"ok": 0, "err": "interm", "msg": "그림이 붙은 대기 글이 있어 합치지 않았어요 · 터미널 입력줄로 꺼냈어요(터미널 보기에서 확인해 주세요)"})
    for _ in range(8):                         # 꺼낸 글이 입력줄에 그려진 뒤에 잇는다
        if _input_box(tgt): break
        time.sleep(0.1)
    if _input_mode(tgt) == "bash":
        return 409, _ib_json({"ok": 0, "err": "shell", "msg": "대기 글이 셸 명령(!)이라 합치지 않았어요 · 꺼낸 명령은 터미널 입력줄에 있어요(터미널 보기에서 확인해 주세요)"})
    if not _input_box(tgt):
        return 409, _ib_json({"ok": 0, "err": "screen", "msg": "꺼낸 대기 글을 터미널 입력줄에서 확인하지 못해 합치지 않았어요 · 터미널 보기에서 확인해 주세요"})
    try: off2 = os.path.getsize(p)
    except Exception: off2 = off
    tmux("send-keys", "-t", tgt, "C-j"); time.sleep(0.08)
    if long:
        bn = "kkcmrg%d" % threading.get_ident()
        lr = subprocess.run([TMUX, "-L", SOCK, "load-buffer", "-b", bn, "-"], input=str(txt).encode("utf-8"), capture_output=True, timeout=6)
        if lr.returncode != 0: return 409, _ib_json({"ok": 0, "err": "stuck", "msg": "새 글을 붙이지 못했어요 · 꺼낸 대기 글은 터미널 입력줄에 있어요(터미널 보기에서 확인해 주세요)"})
        if not _send("paste-buffer", "-p", "-d", "-b", bn, "-t", tgt):
            _send("delete-buffer", "-b", bn)
            return 409, _MERGE_STUCK
        time.sleep(0.25)
    else:
        if not _send("send-keys", "-t", tgt, "-l", "--", str(txt)): return 409, _MERGE_STUCK
        time.sleep(0.12)
    try: _en = _rc0(tmux("send-keys", "-t", tgt, "Enter"))
    except subprocess.TimeoutExpired: _en = None
    except Exception: _en = False
    if _en is False: return 409, _MERGE_STUCK
    mk("합치기·잇기")
    sent = False
    for _ in range(20 if _en else 80):
        time.sleep(0.15)
        if _rec_after(p, off2, txt): sent = True; break
    if not sent and _input_box(tgt) == []: sent = True               # 기록이 늦어도 입력줄이 비었으면 들어갔다
    mk("합치기·들어감 확인")
    if not sent:
        _bx = _input_box(tgt)
        return 409, _ib_json({"ok": 0, "err": "stuck" if _bx else "screen", "unsure": 0 if _bx else 1,
                              "msg": "합친 글이 입력줄에 남았어요 · 터미널 보기에서 확인해 주세요" if _bx else "합친 글이 들어갔는지 확인하지 못했어요 · 다시 보내기 전에 터미널 보기에서 확인해 주세요"})
    texts = _pop_texts(pop)
    return 200, _ib_json({"ok": 1, "merged": len(pop), "text": "\n".join(texts + [str(txt)])})
def _pop_texts(pop):
    """꺼낸 대기 글(popAll 기록 원문) → 입력창에 되돌릴 글 · 합쳐 보낼 글. 안내문(system-reminder)을 떼고 붙여넣기 태그를 벗기고 빈 글 · None 은 뺀다.
    붙여넣은 글의 태그 원문이 입력창에 들어가고, 허브가 보낸 본문(대화 보기의 글)과 안 맞아 「이미 전달됐어요」라고 틀리게 알리던 결함."""
    out = []
    for c in pop:
        if c is None: continue
        t = _SYSREM.sub("", c).strip() if "<system-reminder>" in c else c
        t = _unpaste(t)[0]
        if t.strip(): out.append(t)
    return out
def _pop_mine(texts, ex):
    """꺼낸 글 중에 되돌리려던 글(ex · _ib_norm 한 것)이 있나. 서버 진입부가 되돌릴 글을 8,000자로 자르므로 꺼낸 전문과 완전히 같지 않을 수 있다 —
    1,000자 넘게 앞부분이 같으면 같은 글로 본다(_ib_same 과 같은 기준 · 8,000자 넘는 글을 되돌리면 「이미 전달됐어요」라고 틀리게 알리던 것)."""
    for t in texts:
        tn = _ib_norm(t)
        if tn == ex or (len(ex) >= 1000 and tn.startswith(ex)): return True
    return False
def _unqueue(tgt, want, expect, clear=False, only=False):
    ""
    return _locked(tgt, _unqueue_in, tgt, want, expect, clear, only)
def _unqueue_in(tgt, want, expect, clear, only=False):
    if not _win_name_ok(tgt, want): return 409, _WIN_MOVED
    _copy_mode_off(tgt)
    ex = _ib_norm(expect)
    _wid, _wn, _wi = _win_ident(tgt)
    try: rows = _cell_record(_wi, n=_REC_HUB_N).get("rows", []) if _wi else []   # 허브와 같은 줄 수(_REC_HUB_N 주석 · 되돌릴 글은 허브가 보이는 그 행이다)
    except Exception: rows = []
    st = None
    if ex:
        for r in reversed(rows):
            if r.get("r") == "user" and _ib_same(r.get("x", ""), ex): st = "q" if r.get("mid") else "done"; break
    elif any(r.get("r") == "user" and r.get("mid") for r in rows): st = "q"
    if st != "q":
        return 200, _ib_json({"ok": 0, "err": "gone" if st == "done" else "none",
                              "msg": "이미 Claude 에게 전달돼 되돌릴 수 없어요" if st == "done" else
                                     ("되돌릴 글을 기록에서 못 찾았어요" if ex else "되돌릴 대기 글이 없어요")})
    if only and ex and any(r.get("r") == "user" and r.get("mid") and not _ib_same(r.get("x", ""), ex) for r in rows):
        return 200, _ib_json({"ok": 0, "err": "others", "msg": "대기열에 다른 글도 있어 꺼내지 않았어요"})
    p = _rec_file(_wi)
    if not p: return 200, _ib_json({"ok": 0, "err": "none", "msg": "되돌릴 글을 기록에서 못 찾았어요"})
    box = _input_box(tgt)
    if box is None: return 200, _ib_json({"ok": 0, "err": "screen", "msg": "터미널이 입력줄 화면이 아니에요 · 터미널 보기에서 확인해 주세요"})
    if box:
        if not clear: return 200, _ib_json({"ok": 0, "err": "leftover", "text": " ".join(box)[:240], "msg": "터미널 입력줄에 남은 글이 있어요"})
        if not _input_clear(tgt): return 200, _IB_STUCK
    try: off = os.path.getsize(p)
    except Exception: return 200, _ib_json({"ok": 0, "err": "none", "msg": "되돌릴 글을 기록에서 못 찾았어요"})
    tmux("send-keys", "-t", tgt, "Up")
    pop = []
    for _ in range(14):
        time.sleep(0.15)
        pop = _rec_popped(p, off)
        if pop: break
    after = None
    for _ in range(8):            # 올라온 글이 입력줄에 그려진 뒤에 비운다(먼저 비우면 뒤늦게 그려진 글이 남는다)
        after = _input_box(tgt)
        if after: break
        time.sleep(0.1)
    if not pop:
        time.sleep(0.5); pop = _rec_popped(p, off)    # 기록이 늦게 적힌 경우
    if pop and not after:
        for _ in range(30):
            time.sleep(0.1); after = _input_box(tgt)
            if after: break
    if any(c is None for c in pop):   # 내용을 모르는 대기 글(그림 등)까지 꺼냈다 — 지우면 그 글이 사라진다. 터미널 입력줄에 둔다.
        return 200, _ib_json({"ok": 0, "err": "interm", "msg": "터미널 입력줄로 꺼냈어요 · 터미널 보기에서 고쳐 보내 주세요"})
    if pop and after is None:
        return 200, _ib_json({"ok": 0, "err": "stuck", "msg": "꺼낸 글이 터미널 입력줄에 남았을 수 있어요 · 터미널 보기에서 확인해 주세요"})
    if after and not _input_clear(tgt):   # 터미널 입력줄은 비워 둔다 — 안 비우면 다음 보내기 글이 그 사이에 섞인다(13:17 사고)
        return 200, _ib_json({"ok": 0, "err": "stuck", "msg": "꺼낸 글이 터미널 입력줄에 남았어요 · 터미널 보기에서 확인해 주세요"})
    if not pop:
        if after: return 200, _ib_json({"ok": 0, "err": "gone", "msg": "이미 Claude 에게 전달돼 되돌릴 수 없어요"})   # ↑ 가 이전 입력 기록을 불렀다
        return 200, _ib_json({"ok": 0, "err": "none", "msg": "되돌리지 못했어요 · 다시 눌러 보세요"})               # 아무것도 안 올라왔다(대기열 그대로)
    texts = _pop_texts(pop)
    mine = (not ex) or _pop_mine(texts, ex)
    return 200, _ib_json({"ok": 1, "text": "\n".join(texts), "n": len(texts), "mine": 1 if mine else 0, "texts": texts})   # texts: 꺼낸 글 하나하나(자동 압축이 도로 넣는다)

_PICK_FOOT = re.compile(r"(?m)bypass permissions on|accept edits on|plan mode on|auto mode on|manual mode on|for agents|shift\+tab to cycle|\? for shortcuts|^\s*(?:⏵⏵|⏸)\s")

_SEL_OPT = re.compile(r"^[\s│┃]*(❯\s*)?\d[.)]\s+\S")
_DLG_FOOT = re.compile(r"(?i)Esc to cancel|Enter to (?:select|confirm)|to navigate")
def _sel_dialog(tgt):
    try:
        _sg = globals().get("_snap_get"); _sv = _sg(tgt, "text") if _sg else None   # 📸 보내기 검사 중이면 떠 둔 장에서
        if _sv is None:
            _r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", tgt], capture_output=True, text=True, timeout=3)
            if _r.returncode != 0: return None
            _sv = _r.stdout or ""
        lines = [l for l in _sv.splitlines() if l.strip()][-30:]
    except Exception: return None
    last = "\n".join(lines[-3:])
    if _PICK_FOOT.search(last): return False
    opts = [m for m in (_SEL_OPT.match(l) for l in lines) if m]
    if not (len(opts) >= 2 and any(m.group(1) for m in opts)):
        if not (_DLG_FOOT.search(last) and any(re.match(r"^[\s│┃]*❯\s*\S", l) for l in lines)): return False
    return _input_box(tgt) is None

# 📍wt_say:7
_RL_LINE = re.compile(r"^[\s│┃]*([❯›>]\s*)?(\d{1,2})[.)]\s+(\S.*?)[\s│┃]*$")
_RL_STOP = re.compile(r"^Stop(?: and wait\b.*)?$")
_RL_WAIT = re.compile(r"^Wait here, then continue\b")
_RL_DONT = re.compile(r"^Don[’']t continue automatically")
_RL_FOOT = "Enter to confirm"
def _rl_modal(tgt, lines=None):
    """그 셀에 한도 선택창(/rate-limit-options)이 **실제로** 떠 있으면 {"opts": [(번호, 이름)…], "cur": 커서 번호, "wait": 「Wait here…」 번호(없으면 0),
    "dont": 이미 대기 중(「Don’t continue automatically」), "key": 기다리기 선택지 이름} · 아니면 None.
    넷 다 맞을 때만: ①맨 아래 네 줄 안에 「Enter to confirm」 ②그 위로 번호 1..N 이 차례로 이어지는 선택지 묶음(감긴 줄 둘까지 허용)과 커서(❯) 하나
    ③그 묶음에 Stop 선택지와 「Wait here…」(또는 「Don’t continue…」) ④입력줄 없음(대화에 인용된 글이면 그 아래에 입력줄이 있다)."""
    try:
        if lines is None:
            r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", tgt], capture_output=True, text=True, timeout=3)
            if r.returncode != 0: return None
            lines = [l for l in (r.stdout or "").splitlines() if l.strip()][-30:]
        fi = next((i for i in range(len(lines) - 1, max(-1, len(lines) - 5), -1) if _RL_FOOT.lower() in lines[i].lower()), -1)
        if fi < 0: return None
        opts = []; gap = 0; i = fi - 1
        while i >= 0:                                          # 안내 줄에서 위로 — 번호가 하나씩 줄어드는 묶음만(위쪽 대화의 다른 목록과 섞이지 않게)
            m = _RL_LINE.match(lines[i])
            if m:
                n = int(m.group(2))
                if opts and n != opts[0][0] - 1: break
                opts.insert(0, (n, m.group(3).strip(), bool(m.group(1)))); gap = 0
                if n == 1: break
            else:
                gap += 1
                if gap > 2: break
            i -= 1
        if len(opts) < 2 or opts[0][0] != 1: return None
        foc = [o[0] for o in opts if o[2]]
        if len(foc) != 1: return None
        if not any(_RL_STOP.match(o[1]) for o in opts): return None
        wait = next((o[0] for o in opts if _RL_WAIT.match(o[1])), 0)
        dont = any(_RL_DONT.match(o[1]) for o in opts)
        if not wait and not dont: return None
        if _input_box(tgt) is not None: return None
        return {"opts": [(o[0], o[1]) for o in opts], "cur": foc[0], "wait": wait, "dont": dont,
                "key": next((o[1] for o in opts if o[0] == wait), "")}
    except Exception: return None

# 📍wt_say:8
def _bulk_state(a, nm, now):
    """훅이 남긴 셀 상태 → working·needs-input·idle·「」 — 이름이 다르면 남의 상태다(번호가 밀린 창) · 허브 effState 와 같은 20분 규칙."""
    if not isinstance(a, dict) or (a.get("name") or "")[:40] != (nm or "")[:40]: return ""
    s = a.get("state") or ""
    try: age = now - float(a.get("ts") or 0)
    except Exception: age = 1e9
    return s if (s == "needs-input" or age <= 1200) else "idle"

# 📍wt_say:9
def _bulk_screen(w):
    """그 셀 화면이 지금 무엇인가 — ready(입력줄 보이고 빔) · busy(입력줄에 글) · trust(폴더 확인창) · dialog(선택창) · shell(! 셸 모드) ·
    none(입력줄 없음 — 뜨는 중·로딩·맨 셸). 확인창·선택창·셸은 기다려도 저절로 안 풀린다(사람이 고른다) — 그래서 따로 가른다(codex 5번)."""
    try:
        if _trust_exit_armed(w): return "trust"
        if _sel_dialog(w): return "dialog"
        m, box = _ib_scan(w)
    except Exception: return "none"
    if m == "bash": return "shell"
    if m == "prompt": return "ready" if box == [] else "busy"
    return "none"
def _cell_turn_running(w):
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", w], capture_output=True, text=True, timeout=3)
        if r.returncode != 0: return False
    except Exception: return False
    vis = [_IB_CSI.sub("", l) for l in (r.stdout or "").split("\n")]
    le = next((i for i in range(len(vis) - 1, -1, -1) if vis[i].strip()), -1)
    for i in range(le, -1, -1):
        s = vis[i].strip()
        if not s: continue
        if len(s) >= 6 and set(s) <= {"─"}: return any("esc to interrupt" in l for l in vis[i + 1:])
        if le - i > 14: return False                         # 맨 아래 몇 줄 안에 입력줄 바닥 가로줄이 있어야 한다(_ib_scan 과 같은 꼴)
    return False

# 📍wt_say:10
def _bulk_working(w, name):
    """그 셀이 지금 답을 쓰는 중인가(훅 상태 · 이름 대조 · 20분 규칙) — 안 띄운 셀에 /model 을 일하는 중에 치면 대기열에 들어가
    나중에 확인창을 띄운 채 서 있게 된다. 못 재면 False(막지 않는다)."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", w, "-p", "#{window_id}\t#{window_index}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").strip().split("\t")
        if r.returncode != 0 or len(f) != 2 or f[0] != w: return False
        return _bulk_state((_agent_state_load().get("win") or {}).get(f[1]), name, time.time()) == "working"
    except Exception: return False
def _bulk_rec(wid, name):
    """그 셀(창 ID·이름)의 지금 기록 파일 — 대화 보기와 같은 해석(_rec_file) · 창 번호는 지금 값으로. 못 정하면 ""."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", wid, "-p", "#{window_id}\t#{window_index}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if r.returncode != 0 or len(f) != 3 or f[0] != wid or f[2] != name: return ""
        return _rec_file(f[1]) or ""
    except Exception: return ""

# 📍wt_say:11
def _ac_hook_redo(p, maxage=600):
    ""
    if not p: return False
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); sz = f.tell(); f.seek(max(0, sz - 1048576)); tail = f.read().decode("utf-8", "replace")
    except Exception: return False
    import datetime as _dt
    for ln in reversed(tail.split(chr(10))):
        if '"isApiErrorMessage"' in ln:                          # 되돌린 뒤 다시 쓰던 턴이 API 오류(「Prompt is too long」 등)로 끝났다 — 새 Stop 이 없어 10분 동안 「다시 쓰는 중」으로 막혔다(배포 전 검토 4)
            try: o = json.loads(ln)
            except Exception: continue
            if isinstance(o, dict) and o.get("isApiErrorMessage") is True and not o.get("isSidechain"): return False
        if '"stop_hook_summary"' not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict) or o.get("isSidechain") or o.get("subtype") != "stop_hook_summary": continue
        if not (isinstance(o.get("hookErrors"), list) and o["hookErrors"]): return False
        try: t = _dt.datetime.fromisoformat(str(o.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
        except Exception: return False
        return time.time() - t < maxage
    return False
def _ac_busy_now(wid, nm):
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", wid, "-p", "#{window_id}\t#{window_index}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").strip().split("\t")
        if r.returncode == 0 and len(f) == 2 and f[0] == wid:
            a = (_agent_state_load().get("win") or {}).get(f[1])
            if isinstance(a, dict) and (a.get("name") or "")[:40] == nm[:40] and (a.get("mst") or a.get("state")) == "working": return True
    except Exception: pass
    try:
        if _ac_hook_redo(_bulk_rec(wid, nm)): return True                     # 🔁 훅이 Stop 을 되돌려 다시 쓰는 중
    except Exception: pass
    return _cell_turn_running(wid)
