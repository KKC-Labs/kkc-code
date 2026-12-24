"""여러 셀 바꾸기 · codex 맡기기 · 한도 예약 묶음.
여러 셀의 계정 · 모델 · effort 바꾸기(_bulk_* · /acct-bulk) · codex 이어받기와 돌려받기(_relay_* · /relay) ·
한도 예약(_resv_*) · 선택창 탭(_pick_* · /pick) · 한도 대기(_rl_*).
「# 📍wt_bulk:N」 표식은 서버에서 이 조각이 있던 자리를 가리킨다. 표식 줄을 지우거나 번호를 바꾸지 않는다. 서버를 불러오지 않는다(아래층 모듈에서 부른다).
"""
import glob, json, os, re, shlex, shutil, subprocess, threading, time
from wt_base import HOME, JOBS, OPLOG, SESS, SOCK, TMUX, _PROJDIR
from wt_sid import _agent_state_load
from wt_cell import (_BULK_LOCK, _RELAY_ACT, _RELAY_F, _RELAY_LOCK, _RESV_ERRS, _RL_FOLLOW, _cell_claude_start, _cell_sid, _cells_wf,
                     _map_pins, _relay_active, _relay_load, _relay_of_wid, _relay_srv, _tgt_lock)
from wt_acct import (_acct_valid, _archived_labels, _bulk_live, _cell_pin, _list_profiles, _prof_active_label, _prof_config_dir, _prof_dir,
                     _prof_has_oauth, _profile_email, _respawn_safety)
from wt_say import (_PICK_FOOT, _RL_PREFILL, _RL_WAIT, _bulk_rec, _bulk_screen, _bulk_state, _bulk_working, _draft_block, _drafts_of, _input_box, _input_clear, _rl_modal, _say_to)
from wt_models import _cell_models, _cm_forget
from wt_usage import _split_limits, _usage_all
def _tf_conf(): return {}                   # 공개판: TF 팀방 없음(부르는 곳은 모두 try 안)
def _tf_forget(clear=True): return None

# 📍wt_bulk:1
def _limit_buckets(pdir):
    """프로필 디렉토리 → _split_limits + fetchedAtMs. 못 읽으면 {}."""
    try:
        j = json.load(open(os.path.join(pdir, ".claude.json")))
        cu = j.get("cachedUsageUtilization") or {}
        d = _split_limits(cu.get("utilization") or {})
        d["fetchedAtMs"] = cu.get("fetchedAtMs") or 0
        return d
    except Exception:
        return {}

_PICK_TAB = re.compile(r"^\s*←.*→\s*$")

# 📍wt_bulk:3
def _pick_sig(lines):
    """(질문 탭 줄, ((번호, 이름), …), 커서가 있는 번호) — 화면이 「같은 질문인가」를 가르는 서명."""
    tab = next((l.strip() for l in lines if _PICK_TAB.match(l) and re.search(r"[☐☒☑✔✓]", l)), "") or next((l.strip() for l in lines if re.match(r"^\s*Ask\s{2,}\S", l)), "")
    rows = []                                                          # (번호, 이름, 번호가 시작하는 칸, 체크 칸인가, 커서 줄인가)
    for l in lines:
        if re.match(r"^\s{20,}\S", l): continue
        s = re.sub(r"^[\s│┃]+", "", l); foc = s.startswith("❯")
        s = re.split(r"\s{4,}|(?<=\s[✔✓])\s{2,}", s.rstrip())[0]
        m = re.match(r"^(\d)[.)](?:\s+|(?=\[))(\S.*)$", re.sub(r"^[❯›>↑↓\s]+", "", s))   # 여러 개 고르기는 「1. [ ] 이름」(체크 칸이 이름에 남는다 — 체크가 바뀌면 화면이 바뀐 것)
        if m: rows.append((int(m.group(1)), m.group(2).strip(), len(l) - len(re.sub(r"^[\s│┃❯›>↑↓]+", "", l)), bool(re.match(r"\[[ ✓✔xX]\]", m.group(2))), foc))
    at = next((i for i in range(len(rows) - 1, -1, -1) if rows[i][3] or rows[i][4]), -1)
    if at >= 0 and any(r[0] == 1 and r[2] < rows[at][2] + 3 for r in rows[at + 1:]): at = -1
    if at < 0: keep = [r for r in rows if len(r[1]) <= 80]
    else:
        keep = [rows[at]]
        for step, part in ((-1, rows[:at][::-1]), (1, rows[at + 1:])):
            for r in part:
                if abs(r[2] - rows[at][2]) > 1: continue
                if r[0] != keep[0 if step < 0 else -1][0] + step: break
                keep.insert(0, r) if step < 0 else keep.append(r)
    opts = tuple((r[0], re.sub(r"\s+[✔✓]$", "", r[1][:80].strip())) for r in keep)
    return tab, opts, next((r[0] for r in reversed(keep) if r[4]), 0)
def _pick_cap(tgt, n=30):
    r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", tgt], capture_output=True, text=True, timeout=3)
    return [l for l in (r.stdout or "").splitlines() if l.strip()][-n:]

_PICK_FREE = re.compile(r"^(type something( else)?\.?|other)$", re.I)
def _pick_lbn(s):
    """보기 이름 견주기 꼴 — 체크 칸 · 꾸밈 글자(* `) · 끝의 ✔ · 겹친 공백을 걷는다(허브 parseChoices 는 70자 · 여기 _pick_sig 는 80자에서 자른다)."""
    s = re.sub(r"^\[[ ✓✔xX]\]\s*", "", str(s or "")); s = re.sub(r"[*`]|\s+[✔✓]\s*$", "", s)
    return " ".join(s.split())
def _pick_has(lines, n, lb):
    """지금 화면에 n번 보기가 그 이름(lb · 앞 20자)으로 아직 있나 — 허브가 누른 바로 그 선택창인가. ⏺ · ● 로 시작하는 글 속 번호(글로 물은 질문)도 센다."""
    b = _pick_lbn(lb)[:20]
    if not b: return True
    for l in lines:
        m = re.match(r"^%d[.)\]]\s*(.+)$" % n, re.sub(r"^[\s│┃⏺●❯›>]+", "", l))
        if m:
            a = _pick_lbn(re.split(r"\s{4,}", m.group(1).rstrip())[0])[:20]
            if a and (a.startswith(b) or b.startswith(a)): return True
    return False
_PICK_SUBMIT = re.compile(r"^(❯)?\s*(Next|Submit)\s*$")
def _pick_submit_at(lines):
    """(맨 아래쪽 「Next/Submit」 줄이 있나, 그 줄에 커서가 있나, 그 줄 번호)."""
    for i in range(len(lines) - 1, -1, -1):
        m = _PICK_SUBMIT.match(re.sub(r"^[\s│┃]+", "", lines[i]).rstrip())
        if not m: continue
        tail = lines[i + 1:]
        if len(tail) > 8 or _PICK_FOOT.search("\n".join(tail[-3:])) or not re.search(r"esc\s+to\s+cancel", " ".join(l.strip() for l in tail), re.I) \
           or any(re.match(r"^[\s│┃]*❯", l) for l in tail): return False, False, -1
        return True, bool(m.group(1)), i
    return False, False, -1
_PICK_BOX = re.compile(r"^\[[ ✓✔xX]\]\s*")
_PICK_EDIT = re.compile(r"ctrl\+g to\s+edit")                            # 안내 줄 — 커서가 글 칸에 있을 때만 뜬다(2.1.346 실물)
def _pick_foot_edit(lines): return bool(_PICK_EDIT.search(" ".join(l.strip() for l in lines[-4:])))
def _pick_field(lines):
    """여러 개 고르기의 글 칸 번호(맨 끝 체크 칸 줄) — 화면이 낮아 접혀 보이는 끝 줄이 글 칸이 아니면(「↓ 4.」 · 「+1 more option」) 0."""
    _t, opts, cur = _pick_sig(lines); bx = [o[0] for o in opts if _PICK_BOX.match(o[1])]
    n = bx[-1] if bx else 0
    if n < 2 or any(re.match(r"^[\s│┃]*↓\s*%d[.)]" % n, l) for l in lines): return 0
    if cur == n and not _pick_foot_edit(lines) and any(re.search(r"\+\d+ more option", l) for l in lines[-6:]): return 0
    return n
def _pick_typed(lines, n):
    """n번이 「이미 글을 적은 칸」인가 — 글 칸(바로 아래가 Next/Submit)이 체크돼 있고 이름이 자유 입력 라벨이 아니다(체크가 풀린 글은 번호로 다시 체크하면 된다)."""
    if not _pick_submit_at(lines)[0] or n != _pick_field(lines): return False
    lab = dict(_pick_sig(lines)[1]).get(n, "")
    return not lab.startswith("[ ]") and not _PICK_FREE.match(_PICK_BOX.sub("", lab))
def _pick_infield(lines, opts, cur):
    """커서가 글을 받는 칸에 있나 — 커서 줄 이름이 자유 입력 라벨 · 여러 개 고르기의 글 칸 · 안내 줄의 「ctrl+g to edit」(글이 길어 번호 줄이 화면 밖이어도 안다)."""
    if cur and (_PICK_FREE.match(_PICK_BOX.sub("", dict(opts).get(cur, ""))) or cur == _pick_field(lines)): return True
    if cur and opts and cur != opts[-1][0]: return False   # 글 칸은 늘 맨 끝이다 — 계획 승인 창은 안내 줄에 「ctrl+g to edit」가 늘 있어 첫 줄 커서를 글 칸으로 읽으면 안 된다
    return _pick_foot_edit(lines)
def _pick_leave(tgt, lines, wait=2.0):
    """글 칸 · Next 줄에서 ↑ 로 나온다 → 나온 화면(줄 목록). 못 나오면 None(더 치지 않는다)."""
    stuck = lambda a, o, c: _pick_submit_at(a)[1] or _pick_infield(a, o, c)
    for _ in range(5):                                                       # 커서가 안 보이면 다시 그리는 도중일 수 있다(글을 막 넣은 직후) — 조금 기다려 다시 본다
        _t, opts, cur = _pick_sig(lines)
        if cur or stuck(lines, opts, cur): break
        time.sleep(0.15); lines = _pick_cap(tgt, 60)
    if not stuck(lines, opts, cur): return lines
    for _ in range(3):
        subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt, "Up"], timeout=4)
        t_end = time.time() + wait
        while True:                                                          # 번호 줄에 커서가 보여야 나온 것이다 — 다시 그리는 도중의 빈 화면을 「나왔다」로 읽지 않게
            time.sleep(0.15); a = _pick_cap(tgt, 60); _t, opts, cur = _pick_sig(a)
            if cur and not stuck(a, opts, cur): return a
            if a != lines and stuck(a, opts, cur): lines = a; break          # 아직 글 칸 · Next 줄 — 한 번 더
            if time.time() >= t_end: return None
    return None
def _pick_nav(tgt, key):
    """◀ 이전 질문 · 다음 질문 ▶ — 글 칸 · Next 줄에서는 ←/→ 가 질문을 안 옮기므로 먼저 나온다. 질문 탭 줄이 없는 화면(닫힌 뒤 · 권한 창 · 계획 승인 창)엔 아무 키도 안 친다."""
    lines = _pick_cap(tgt, 60)
    if _PICK_FOOT.search("\n".join(lines[-3:])) or not _pick_sig(lines)[0]: return {"mode": "gone", "enter": 0}
    if _pick_leave(tgt, lines) is None: return {"mode": "nav", "enter": 0, "err": "infield"}
    r = subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt, key], timeout=4)
    return {"mode": "nav", "enter": 0, "err": "send"} if r.returncode else {"mode": "nav", "enter": 0, "moved": 1}
def _pick_blocked(body):
    """번호를 못 보낸 까닭(_say_to 의 본문) → 허브에 줄 본문. 남은 글이면 번호를 누른 사람에게 맞는 말로 바꾼다."""
    try: o = json.loads((body or b"{}").decode("utf-8")) or {}
    except Exception: o = {}
    if o.get("err") == "leftover": o = {"ok": 0, "err": "leftover", "msg": "터미널 입력줄에 쓰던 글이 있어 안 눌렀어요 · 터미널 보기에서 확인해 주세요"}
    return json.dumps(o or {"ok": 0, "err": "send", "msg": "번호를 넣지 못했어요 · 다시 눌러 주세요"}, ensure_ascii=False).encode()
def _pick_do(tgt, n, wait=2.5, text="", lb="", ed=False):   # ed — 이미 적은 답을 고쳐 쓰기(text 가 비면 지우기만) · 2.5초 — 셀 화면이 느리게 다시 그려져도 바로 확정형을 커서형으로 오판하지 않게
    lines = _pick_cap(tgt, 60)
    k = lambda *a: subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt] + list(a), timeout=4)
    if lb and not _pick_has(lines, n, lb): return {"mode": "gone", "enter": 0}
    if _PICK_FOOT.search("\n".join(lines[-3:])):            # 입력창이 떠 있다 = 글로 물은 질문 → 번호를 쳐서 보낸다
        c, b = _say_to(tgt, "", str(n))
        return {"mode": "prompt", "enter": 1} if c == 200 else {"mode": "prompt", "enter": 0, "code": c, "body": _pick_blocked(b)}
    b_tab, b_opts, b_cur = _pick_sig(lines)
    _lab = dict(b_opts).get(n, ""); _bx = _PICK_BOX.match(_lab)   # ☑ 여러 개 고르기의 자유 입력 칸은 「[ ] Type something」
    _ty = _pick_typed(lines, n)
    if _ty and not ed: return {"mode": "free", "enter": 0, "need": "text", "typed": 1}   # 적은 글이 있는 칸 — 번호를 치면 체크가 풀리거나(커서 밖) 글에 섞인다(커서 안)
    if _ty or _PICK_FREE.match(_lab[_bx.end():] if _bx else _lab):
        text = " ".join(str(text or "").split())[:2000]      # 한 줄 입력칸이다 — 줄바꿈은 띄어쓰기로
        if not text and not _ty: return {"mode": "free", "enter": 0, "need": "text"}
        if text.endswith(";"): text = text[:-1] + "\\;"
        at = b_cur or (n + 1 if _pick_submit_at(lines)[1] else 0)
        if not at: return {"mode": "free", "enter": 0, "err": "cursor"}
        for _ in range(abs(n - at)): k("Down" if n > at else "Up"); time.sleep(0.06)
        others = lambda o: tuple(x for x in o if x[0] != n)   # 그 칸은 커서가 오면 모양이 바뀔 수 있어 비교에서 뺀다
        t_end, ok = time.time() + wait, False
        while time.time() < t_end:
            time.sleep(0.2); a = _pick_cap(tgt, 60); a_tab, a_opts, a_cur = _pick_sig(a)
            # 커서가 그 칸(n)에 보이거나 — 입력칸으로 바뀌며 번호·이름이 사라져 **번호 붙은 줄 중 커서 줄이 없으면**(0 · Next 줄도 아니면) 그 칸으로 본다.
            #   질문(탭)과 나머지 선택지가 그대로인 것까지 봐야 통과다 — 다른 질문·다른 화면이면 글을 넣지 않는다. 키는 순서대로 처리된다.
            if a_tab == b_tab and others(a_opts) == others(b_opts) and a_cur in (n, 0) and not _pick_submit_at(a)[1]: ok = True; break
        if not ok: return {"mode": "free", "enter": 0, "err": "moved"}
        if _ty:   # ✏️ 고쳐 쓰기 — 다 지워지면 이름이 자유 입력 라벨로 돌아온다(그걸 봐야 새 글을 넣는다)
            t_end = time.time() + 8; prev, idle = None, 0
            while True:
                k(*["C-u"] * 8); time.sleep(0.25); a = _pick_cap(tgt, 60)
                if _PICK_FREE.match(_PICK_BOX.sub("", dict(_pick_sig(a)[1]).get(n, ""))): break
                idle = idle + 1 if a == prev else 0; prev = a                # 눌러도 화면이 그대로면(글 칸이 아니었다) 1초쯤에서 그만둔다
                if idle >= 3 or time.time() >= t_end: return {"mode": "free", "enter": 0, "err": "clear"}
            if not text: return {"mode": "free", "enter": 0, "cleared": 1}
        if _bx:   # ☑ 여러 개 고르기 — 글을 적으면 그 칸이 저절로 체크된다. Enter 는 체크를 **뒤집으므로** 치지 않는다(넘기기는 「다음 ▶」 · _pick_submit)
            return {"mode": "free", "enter": 0, "err": "send"} if k("-l", "--", text).returncode else {"mode": "free", "enter": 0, "typed": 1}
        if k("-l", "--", text).returncode: return {"mode": "free", "enter": 0, "err": "send"}
        time.sleep(0.25); k("Enter")
        return {"mode": "free", "enter": 1}
    if _pick_infield(lines, b_opts, b_cur) or _pick_submit_at(lines)[1]:
        a = _pick_leave(tgt, lines)
        if a is None: return {"mode": "free", "enter": 0, "err": "infield"}
        b_tab, b_opts, b_cur = _pick_sig(a)
    k("-l", "--", str(n))
    changed = moved = False
    t_end = time.time() + wait
    while time.time() < t_end:
        time.sleep(0.2)
        a_tab, a_opts, a_cur = _pick_sig(_pick_cap(tgt, 60))
        if (a_tab, a_opts) != (b_tab, b_opts): changed = True; break      # 다른 화면 = 숫자가 확정했다
        if a_cur == n and b_cur != n: moved = True; break                  # 같은 질문에서 커서만 옮겨짐 = 미리보기형
    if not changed and not moved and b_cur == n and b_opts: moved = True   # 이미 그 번호에 커서 · 그대로 = 미리보기형(바로 확정형은 벌써 넘어갔다)
    if moved and not _bx:                                                  # ☑ 여러 개 고르기에서 Enter 는 체크를 뒤집는다 — 화면이 늦게 바뀐 것을 커서형으로 읽어 방금 한 체크를 풀지 않게
        time.sleep(0.25); a = _pick_sig(_pick_cap(tgt, 60))
        if (a[0], a[1]) == (b_tab, b_opts) and a[2] == n:
            k("Enter"); return {"mode": "cursor", "enter": 1}
    return {"mode": "select" if changed else "none", "enter": 0}
def _pick_submit(tgt, wait=2.0):
    for _ in range(5):                                                       # 글을 막 넣은 직후엔 다시 그리는 도중이라 Next 줄이 잠깐 안 보일 수 있다 — 조금 기다려 다시 본다
        lines = _pick_cap(tgt, 60); has, foc, at = _pick_submit_at(lines)
        if has: break
        time.sleep(0.15)
    if not has: return {"mode": "submit", "enter": 0, "err": "nosubmit"}
    k = lambda *a: subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt] + list(a), timeout=4)
    if not foc:
        b_tab = _pick_sig(lines)[0]; a, ok = lines, False
        for _r in range(4):                                                  # 화면이 낮으면 선택지가 접혀(「↓ 4.」 · 「+1 more option」) 내려가며 더 나온다 — 다시 세어 이어 간다
            _t, opts, cur = _pick_sig(a[:_pick_submit_at(a)[2]])
            if opts and cur: n = opts[-1][0] - cur + 1
            elif _pick_infield(a, (), 0): n = 1
            elif _r == 0: return {"mode": "submit", "enter": 0, "err": "cursor"}
            else: break
            was = a
            for _ in range(n): k("Down"); time.sleep(0.06)
            t_end = time.time() + wait; prev = None
            while True:
                time.sleep(0.2); a = _pick_cap(tgt, 60); h2, f2, _ = _pick_submit_at(a); a_tab = _pick_sig(a)[0]
                if h2 and f2 and (a_tab == b_tab or not a_tab or not b_tab): ok = True; break   # 같은 질문에서 그 줄에 커서가 왔다(탭 줄은 화면 밖일 수 있다)
                if time.time() >= t_end or (h2 and a == prev and a != was): break               # 커서는 옮겨졌는데 아직 Next 가 아니다(접힌 보기가 더 있다)
                prev = a
            if ok or not h2 or a == was: break
        if not ok: return {"mode": "submit", "enter": 0, "err": "moved"}
    if k("Enter").returncode: return {"mode": "submit", "enter": 0, "err": "send"}
    return {"mode": "submit", "enter": 1}

# 📍wt_bulk:5
def _rl_pick_wait(tgt, md=None):
    """한도 선택창에서 「Wait here, then continue automatically」를 고른다 → (결과, 기다리기 선택지 이름).
    결과: "ok"(골랐고 자동 재개 문구가 보임) · "nomark"(창은 닫혔는데 문구가 안 보임) · "armed"(이미 대기 중 · 손대지 않음) · "nowait"(그 선택지가 없음) ·
    "moved"(커서를 그 줄로 못 옮김 · Enter 안 침) · "stay"(Enter 뒤에도 창 그대로) · "none"(선택창 아님)."""
    md = md or _rl_modal(tgt)
    if not md: return "none", ""
    if md["dont"]: return "armed", ""
    if not md["wait"]: return "nowait", ""
    sig, key = md["opts"], md["key"]
    k = lambda *a: subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt] + list(a), capture_output=True, timeout=4)
    for _ in range(len(sig) + 1):
        if md["cur"] == md["wait"]: break
        k("Down" if md["wait"] > md["cur"] else "Up")
        nx = None
        for _t in range(8):                                    # 다시 그려질 때까지(최대 2초) · 못 읽은 한 번은 다시 그리는 찰나일 수 있어 더 본다
            time.sleep(0.25); r_ = _rl_modal(tgt)
            if r_ is None: continue
            nx = r_
            if nx["opts"] != sig or nx["cur"] != md["cur"]: break
        if not nx or nx["opts"] != sig or nx["cur"] == md["cur"]: return "moved", key   # 창이 바뀌었거나 커서가 안 움직였다 — 더 누르지 않는다
        md = nx
    if md["cur"] != md["wait"]: return "moved", key
    k("Enter"); gone = 0
    for _t in range(14):                                       # 닫힘은 두 번 연속으로 본다(다시 그리는 찰나를 닫힘으로 읽지 않게)
        time.sleep(0.25)
        gone = gone + 1 if _rl_modal(tgt) is None else 0
        if gone >= 2: break
    else: return "stay", key
    time.sleep(0.4)
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", tgt], capture_output=True, text=True, timeout=3)
        tail = "\n".join([l for l in (r.stdout or "").splitlines() if l.strip()][-20:]).lower()
    except Exception: tail = ""
    return ("ok" if ("continue automatically" in tail or "continuing automatically" in tail) else "nomark"), key
def _rl_when(key):
    """기다리기 선택지 이름 → 결과 줄에 보일 말(「8am 에 자동 재개」·「곧 자동 재개」·「풀리면 자동 재개」)."""
    t = re.sub(r"^automatically\s*", "", _RL_WAIT.sub("", key or "").strip()).strip()
    if t.startswith("at "): return "%s 에 자동 재개" % t[3:].strip()[:40]
    return "곧 자동 재개" if t.startswith("shortly") else "풀리면 자동 재개"

# 📍wt_bulk:6
_EFFORT_LV   = ("low", "medium", "high", "xhigh", "max", "ultracode", "auto")

# 📍wt_bulk:7
_BULK = {"d": None, "gen": 0}
_BULK_DL = threading.Lock()   # 직전 결과(d)를 뒤 쓰레드가 고치는 동안 계획 응답이 그걸 JSON 으로 풀면 「크기가 바뀜」으로 죽는다 → 고칠 때·뜰 때 이 자물쇠
_BULK_WAIT = 180             # 다시 뜨는 셀·일 끝나는 셀을 기다리는 상한(초) — 무거운 대화는 여는 데 1~2분 걸린다
_BULK_WAIT_RESV = 900
_BULK_GAP = 0.8              # 셀 사이 쉼(초) — 무거운 대화를 한꺼번에 다시 열지 않게
_BULK_SETTLE = 6             # 다시 띄운 직후 화면을 믿지 않는 시간(초) — 셸이 먼저 떠 있다
_BULK_POLL = 2.0             # 입력줄 확인 간격(초) — 두 번 연속 준비여야 친다
_BULK_VERIFY = 12            # 친 /model·/effort 의 결과가 셀 기록에 적히길 기다리는 시간(초) — 넘으면 「보냄」(성공으로 적지 않는다)
_BULK_BOOT_MAX = 75          # resume-cell 의 effort 넣기 부속 셸을 못 잴 때 기다리는 상한(초) — 그 셸은 40번 보고 그만둔다
_BULK_MODELS = ("opus", "sonnet", "fable", "haiku")
_BULK_MLBL = {"opus": "Opus", "sonnet": "Sonnet", "fable": "Fable", "haiku": "Haiku"}
_BULK_WHY = {"moved": "셀이 바뀜", "trust-dialog": "확인창", "dialog": "선택창", "shell": "셸 모드", "leftover": "입력줄에 글", "notready": "입력줄이 안 보임"}
def _bulk_acct_ok(prof):
    """한번에 바꿀 수 있는 계정 — 이 기기에 있고 로그인돼 있고 보관 아님(기본 예약 이름 제외)."""
    try:
        return bool(_acct_valid(prof or "") and prof not in ("default", "active") and _prof_config_dir(prof)
                    and _prof_has_oauth(_prof_dir(prof)) and prof not in _archived_labels())
    except Exception:
        return False

# 📍wt_bulk:8
def _bulk_bg(a, nm, now):
    ""
    if not isinstance(a, dict) or (a.get("name") or "")[:40] != (nm or "")[:40] or a.get("state") == "working": return 0
    bg = a.get("bg")
    if not isinstance(bg, list) or not bg: return 0
    try:
        if now - float(a.get("ts") or 0) > 6 * 3600: return 0
    except Exception: return 0
    return len(bg)
def _bulk_cells():
    """이 기기의 Claude 셀 — 창마다 지금 계정(핀·실제)·모델·effort·상태 · TF 셀이면 짧은 이름(tf).
    claude 가 돌거나 resume-cell 로 뜬 창만(다시 뜨는 중인 셀도 목록에서 안 사라지게) · 셸 창·🔑 로그인 창은 뺀다.
    모델·effort 는 🧠 칸과 같은 값(_cell_models · 30초 기억) — 다시 뜬 뒤엔 이어받은 모델 · effort 는 다시 넣은 /effort 값(안 넣었으면 빈 값 = 기본)."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-s", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}\t#{pane_current_path}\t#{pane_start_command}"],
                           capture_output=True, text=True, timeout=4)
        rows = [l.split("\t", 4) for l in (r.stdout or "").splitlines()]
    except Exception: rows = []
    live = _bulk_live() or {}; pins = _map_pins(); act = _prof_active_label() or ""
    try:
        _srv = _relay_srv()
        rl = {x["wid"]: x for x in _relay_list() if x.get("st") in _RELAY_ACT and (not x.get("srv") or not _srv or x["srv"] == _srv)}
    except Exception: rl = {}
    try: st = _agent_state_load().get("win") or {}
    except Exception: st = {}
    try: tfs = {str(c.get("name") or ""): str(c.get("short") or c.get("name") or "")[:20] for c in (_tf_conf().get("cells") or [])}
    except Exception: tfs = {}
    try: cms = {(str(x.get("i")), str(x.get("n") or "")): x for x in (_cell_models() or []) if isinstance(x, dict)}
    except Exception: cms = {}
    try: rv = {x["name"]: x for x in _resv_list() if x.get("st") == "armed"}
    except Exception: rv = {}
    now = time.time(); out = []; seen = set()
    for f in rows:
        if len(f) != 5: continue
        i, wid, nm, cwd, sc = f
        if wid in seen or not nm or nm.startswith("🔑"): continue
        if wid not in live and "resume-cell.sh" not in sc and "codex-relay.py" not in sc: continue   # 🤖 codex 가 맡은 셀도 목록에 둔다(돌아오기·계정 바꾸기)
        seen.add(wid)
        e = {"name": nm, "i": int(i) if i.isdigit() else 0, "wid": wid, "pin": pins.get(nm) or "", "cur": pins.get(nm) or act,
             "live": live.get(wid, ""), "state": _bulk_state(st.get(i), nm, now), "model": "", "effort": ""}
        if nm in tfs: e["tf"] = tfs[nm]
        _nb = _bulk_bg(st.get(i), nm, now)
        if _nb: e["bg"] = _nb
        e["dir"] = cwd.replace(HOME, "~", 1) if cwd.startswith(HOME + "/") else cwd
        _fo, _fw = _relay_folder_ok(cwd)
        if not _fo: e["cxno"] = _fw                               # codex 에게 못 맡기는 까닭(작업 폴더)
        x = rl.get(wid)
        if x and x.get("name") != nm: x = None                    # 같은 창 ID 인데 이름이 다르면 남의 것(재부팅 뒤 번호 재사용) — 붙이지 않는다
        if x: e["relay"] = {k: x.get(k) for k in ("id", "st", "at", "back_at", "busy", "turn", "wait", "climit")}
        a = st.get(i)
        if not x and e["state"] != "working" and isinstance(a, dict) and (a.get("name") or "")[:40] == nm[:40] and str(a.get("err") or "") in _RESV_ERRS: e["lim"] = 1   # 한도에 걸려 기다리는 중(훅 신호) — codex 가 맡은 셀은 그 옛 신호를 안 본다
        if nm in rv: e["resv"] = {"id": rv[nm]["id"], "prof": rv[nm]["prof"], "model": rv[nm].get("model") or "", "effort": rv[nm].get("effort") or ""}
        cm = cms.get((i, nm))
        if cm and not cm.get("stale"): e["model"] = str(cm.get("short") or "")[:20]; e["effort"] = str(cm.get("effort") or "")[:12]
        out.append(e)
    return out
def _bulk_accounts():
    """고를 수 있는 계정 — 보관 제외 · 로그인 여부 · 5시간·주간 사용(%)."""
    try: ua = {a.get("label"): a for a in (_usage_all().get("accounts") or [])}
    except Exception: ua = {}
    try: arch = _archived_labels()
    except Exception: arch = set()
    out = []
    for l in _list_profiles():
        if l in arch: continue
        a = ua.get(l) or {}; e = {"label": l, "email": _profile_email(_prof_dir(l)) or "", "ok": 1 if _bulk_acct_ok(l) else 0}
        for k, kk in (("session", "s"), ("week", "w")):
            v = a.get(k)
            if isinstance(v, dict) and v.get("pct") is not None:
                try: e[kk] = int(round(float(v["pct"]))); e[kk + "r"] = str(v.get("reset") or "")[:40]
                except Exception: pass
        out.append(e)
    return out
def _bulk_drafts():
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_id}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        nm = dict(l.split("\t", 1) for l in (r.stdout or "").splitlines() if "\t" in l)
    except Exception: return []
    return [{"wid": w, "name": nm[w], "text": t} for w, t in _drafts_of(list(nm)).items()]
def _bulk_acct(prof, picks, go, force=False, model="", effort="", cont_all=False, why="", resv=False, dok=()):
    """GET /acct-bulk — go 없으면 계획(셀·계정·직전 결과·예약) · go=1 이면 고른 셀(창 ID·이름 짝)에 계정·모델·effort 를 **뒤에서** 차례로.
    셋 다 비우면(그대로) 할 일이 없다 → 400. 계정만 비우면 다시 띄우지 않고 모델·effort 만 넣는다. 결과 묶음은 gen 으로 가린다.
    resv 면 지금 바꾸지 않고 「한도 걸리면」 예약만 건다(계정 필수 · _resv_tick 이 걸리는 순간 cont_all 로 여기를 다시 부른다)."""
    cells = _bulk_cells()
    if not go:
        with _BULK_DL: last = json.loads(json.dumps(_BULK["d"])) if _BULK["d"] else None
        try: cx = _relay_codex(); cxp = {k: cx[k] for k in ("ok", "why", "model", "efforts", "def")}
        except Exception: cxp = {"ok": 0, "why": "확인하지 못했어요"}
        try: rls = _relay_list()
        except Exception: rls = []
        return 200, {"ok": 1, "cells": cells, "accounts": _bulk_accounts(), "last": last, "resv": _resv_list(),
                     "models": [[k, _BULK_MLBL[k]] for k in _BULK_MODELS], "efforts": list(_EFFORT_LV), "codex": cxp, "relays": rls}
    cdx = prof == "codex"                            # 🤖 계정 대신 codex 에게 맡기기(지금 · 한도 걸리면) — 모델은 codex 설정의 것, effort 는 codex 단계
    if resv and not prof: return 400, {"ok": 0, "err": "예약할 계정을 골라 주세요"}
    if cdx:
        cx = _relay_codex()
        if not cx["ok"]: return 400, {"ok": 0, "err": cx["why"] or "codex 를 쓸 수 없어요"}
        if model: return 400, {"ok": 0, "err": "codex 는 모델을 고르지 않아요"}
        if effort and effort not in cx["efforts"]: return 400, {"ok": 0, "err": "모르는 effort 예요"}
    else:
        if prof and not _bulk_acct_ok(prof): return 400, {"ok": 0, "err": "쓸 수 없는 계정이에요(없음·로그인 안 됨·보관)"}
        if model and model not in _BULK_MODELS: return 400, {"ok": 0, "err": "모르는 모델이에요"}
        if effort and effort not in _EFFORT_LV: return 400, {"ok": 0, "err": "모르는 effort 예요"}
    if not (prof or model or effort): return 400, {"ok": 0, "err": "바꿀 것을 골라 주세요"}
    if not picks: return 400, {"ok": 0, "err": "바꿀 셀을 골라 주세요"}
    by = {c["wid"]: c for c in cells}; pick = []; miss = []
    for wid, nm in picks:
        c = by.get(wid)
        if not c: miss.append({"name": nm or wid, "wid": wid, "ok": 0, "same": 0, "st": "끝", "msg": "창이 없어요 · 목록을 새로 열어 주세요"})
        elif c["name"] != nm: miss.append({"name": nm or wid, "wid": wid, "ok": 0, "same": 0, "st": "끝", "msg": "창 이름이 바뀌었어요 · 목록을 새로 열어 주세요"})
        elif cdx and (c.get("relay") or c.get("cxno")):
            miss.append({"name": nm, "wid": wid, "ok": 0, "same": 0, "st": "끝", "msg": "이미 codex 가 맡고 있어요" if c.get("relay") else ("codex 에게 못 맡겨요 · " + c["cxno"])})
        elif c not in pick: pick.append(c)
    if not pick: return 409, {"ok": 0, "err": "고른 셀 중 %s 셀이 없어요" % ("codex 에게 맡길 수 있는" if cdx else "지금 있는") + " · 목록을 새로 열어 주세요", "results": miss}
    if resv: return 200, {"ok": 1, "resv": _resv_add(pick, prof, model, effort), "n": len(pick), "results": miss}
    if why != "resv" and not _BULK_LOCK.locked():
        nd = [c for c in pick if (cdx or (prof and not (c["cur"] == prof and c["live"] == prof))) and not c.get("relay") and c["wid"] not in dok]
        dr = _drafts_of([c["wid"] for c in nd])
        if dr: return 409, _draft_block([(c["wid"], c["name"], dr[c["wid"]]) for c in nd if c["wid"] in dr])
    if not _BULK_LOCK.acquire(blocking=False):
        with _BULK_DL: cur = json.loads(json.dumps(_BULK["d"])) if _BULK["d"] else None
        return 409, {"ok": 0, "err": "다른 셀 바꾸기가 진행 중이에요", "busy": 1, "last": cur}   # 허브가 그 일을 따라 보게(codex 10번)
    _BULK["gen"] += 1
    d = {"at": int(time.time()), "gen": _BULK["gen"], "prof": prof, "model": model, "effort": effort, "run": 1, "end": 0, "why": why,
         "results": [{"name": c["name"], "wid": c["wid"], "st": "기다림", "ok": 0, "same": 0, "blocked": "", "msg": "차례 기다림"} for c in pick] + miss}
    with _BULK_DL: _BULK["d"] = d
    try:
        if cdx: threading.Thread(target=_bulk_run_codex, args=(pick, effort, force, d, dok), daemon=True).start()
        else: threading.Thread(target=_bulk_run, args=(pick, prof, force, d, model, effort, cont_all, dok), daemon=True).start()
    except Exception:
        with _BULK_DL:
            d["run"] = 0
            for x in d["results"]:
                if x.get("st") != "끝": x.update(ok=0, st="끝", msg="시작하지 못했어요")
        _BULK_LOCK.release()
        return 500, dict(d, ok=0, err="시작하지 못했어요")
    with _BULK_DL: snap = json.loads(json.dumps(d))
    return 200, dict(snap, ok=1)
def _bulk_set(x, **kw):
    with _BULK_DL: x.update(kw)
def _bulk_fresh(c):
    """그 셀을 바꾸기 바로 앞의 모습 — 계획은 요청 때 찍은 것이라 앞 셀들을 바꾸는 사이 상태·실제 계정이 바뀌었을 수 있다(codex 6번).
    창 ID 로 지금 번호·이름을 다시 읽고(창이 없거나 이름이 다르면 None) 실제 계정·핀·상태를 새로 잰다. 실제 계정을 못 재면 「」."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", c["wid"], "-p", "#{window_id}\t#{window_index}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t")
        if r.returncode != 0 or len(f) != 3 or f[0] != c["wid"] or f[2] != c["name"]: return None
    except Exception: return None
    live = _bulk_live(); act = _prof_active_label() or ""
    try: st = _agent_state_load().get("win") or {}
    except Exception: st = {}
    return {"i": int(f[1]) if f[1].isdigit() else c["i"], "cur": _map_pins().get(c["name"]) or act,
            "live": (live or {}).get(c["wid"], ""), "state": _bulk_state(st.get(f[1]), c["name"], time.time()), "bg": _bulk_bg(st.get(f[1]), c["name"], time.time())}
def _bulk_wf_msg(prof, wr):
    """계정을 바꾸며 멈춘 워크플로가 있던 셀에 넣는 「이어서」 글 — 한 줄(입력줄에 친다). 런 번호를 적어 다시 뜬 셀이 그 런을 이어 달리게 한다.
    (스크립트 경로는 길고 재개 브리핑 ⓪절에 있다 — 여기선 런 번호만.)"""
    rid = re.sub(r"[^A-Za-z0-9_-]", "", str((wr or {}).get("runId") or ""))[:40]
    return ("계정을 %s(으)로 바꿨어요. 멈춘 워크플로 %s 는 처음부터 새로 돌리지 말고 이어 달려 주세요"
            "(Workflow 의 resumeFromRunId · 끝난 에이전트는 건너뜁니다). 하던 일 이어서 해 주세요." % (prof, rid))
def _bulk_run(pick, prof, force, d, model="", effort="", cont_all=False, dok=()):
    """go=1 의 뒤쪽 — ① 계정은 셀마다 바로 앞에서 다시 재고 _cell_pin 을 차례로(조금씩 쉬며) ② 그다음 셀마다 모델·effort·「이어서」를
    입력줄에 넣고 확인한다(다 끝날 때까지 자물쇠를 쥔다)."""
    fu = []
    try:
        for k, c in enumerate(pick):
            x = d["results"][k]; cmds = []
            if model: cmds.append(("모델", "/model " + model, _BULK_MLBL[model]))      # (무엇, 칠 글, 확인 못 했을 때 보일 말)
            if effort: cmds.append(("effort", "/effort " + effort, "effort " + effort))
            f = _bulk_fresh(c)
            if f is None:
                _bulk_set(x, ok=0, st="끝", msg="창이 없거나 이름이 바뀌었어요 · 목록을 새로 열어 주세요"); continue
            head = ""; resp = False
            rlo = _relay_of_wid(c["wid"], c["name"])          # 🤖 codex 가 맡은 셀(창 ID·이름 · 같은 tmux 서버) — 판이 codex 라 /model·/effort 를 칠 곳이 없다. 계정을 고르면 Claude 로 돌아온다
            rly = bool(rlo)
            if rly and not prof:
                _bulk_set(x, ok=0, st="끝", msg="codex 가 맡은 셀이라 건너뜀 · 계정을 고르면 Claude 로 돌아와요"); continue
            if prof:
                if f["cur"] == prof and f["live"] == prof:       # 핀도 실제도 이미 그 계정 — 다시 띄우지 않는다(하던 일을 괜히 끊지 않게)
                    head = "이미 이 계정"
                else:
                    _bulk_set(x, st="진행", msg="계정 바꾸는 중")
                    try:
                        if rlo and rlo.get("st") == "codex": code, r = _relay_return(rlo["id"], "acct", prof)   # codex 가 하던 턴을 끊고 그 계정으로 Claude 를
                        else: code, r = _cell_pin(str(f["i"]), prof, force, wid=c["wid"], expect=c["name"], draft=c["wid"] in dok)
                    except Exception as ex: code, r = 500, {"err": "%s" % type(ex).__name__}
                    if not (code == 200 and r.get("ok")):
                        blk = str(r.get("blocked") or "")
                        _wfs = (r.get("workflow") or {}) if blk == "workflow" else {}      # 막힌 까닭: 일하는 중이거나, 한도 표식 없이 조용하거나(한도로 멈춘 런은 막히지 않는다)
                        _bulk_set(x, ok=0, st="끝", blocked=blk, code=code, msg="터미널에 쓰던 글이 있어 건너뜀" if blk == "draft" else (("조용한 워크플로가 있어 건너뜀" if _wfs.get("stalled") else "워크플로 실행 중이라 건너뜀") if blk == "workflow" else str(r.get("err") or r.get("note") or "못 바꿈")[:140]))
                        if k < len(pick) - 1: time.sleep(_BULK_GAP)
                        continue
                    head = "바꿈"; resp = True
                    _wr = r.get("wfResume") if isinstance(r, dict) else None
                    if rly: head = "바꿈 · Claude 로 돌아옴(인계 글은 곧)"     # 「이어서」 대신 _relay_tick 이 codex 인계 글을 넣는다(둘 다 넣으면 두 번 시킨다)
                    elif _wr and _wr.get("runId"):
                        head = "바꿈 · 워크플로는 이어 달리기로"
                        cmds.append(("이어서", _bulk_wf_msg(prof, _wr), "이어서 보냄"))
                    elif f["state"] == "working" or f.get("bg") or cont_all: cmds.append(("이어서", "계정을 %s(으)로 바꿨어요. 하던 일 이어서 해 주세요." % prof, "이어서 보냄"))   # cont_all = 한도 예약(하던 일 도중 한도에 걸렸다)
                    if isinstance(r, dict) and r.get("capWarn"): head += " · 🧢 우리 한도 넘음(알림만)"
                    if k < len(pick) - 1: time.sleep(_BULK_GAP)
            if not cmds and not resp:
                _bulk_set(x, ok=1, st="끝", same=1, msg=head or "바뀔 것 없음"); continue
            _bulk_set(x, st="진행", msg=((head + " · ") if head else "") + ("다시 뜨기 기다림" if resp else "넣을 차례 기다림"))
            _nw = r.get("id") if resp and isinstance(r, dict) and str(r.get("id") or "").startswith("@") else c["wid"]   # 계정 바꾸기가 창을 바꿔 끼웠으면 새 ID 로(12)
            fu.append({"k": k, "name": c["name"], "wid": _nw, "t": time.time() if resp else 0, "resp": resp, "want": prof if resp else "",
                       "head": head, "cmds": cmds, "done": []})
        _resv_settle(d)                                      # ⏰ 예약으로 시작한 것이면 셀마다 바뀌었는지 예약 줄에(「이어서」 넣기를 기다리지 않고 바로)
        if fu: _bulk_follow(fu, d, wait=_BULK_WAIT_RESV if cont_all else None)
    finally:
        try: _resv_settle(d)                                 # 도중에 예외로 끝나도 예약이 붕 뜨지 않게(한 번만 적는다)
        except Exception: pass
        with _BULK_DL:
            for x in d["results"]:                         # 도중에 멈췄으면 남은 셀을 「기다림」으로 두지 않는다
                if x.get("st") != "끝": x.update(ok=0, st="끝", msg=(x.get("msg") or "") + " · 멈춤")
            d["run"] = 0; d["end"] = int(time.time())
        try: _cm_forget()                                    # 🧠 칸 먼저(모델·effort 를 바로 다시 읽게) — 팀방이 새로 모을 때 옛 칸 값을 다시 담지 않게
        except Exception: pass
        try: _tf_forget(clear=False)                         # 팀방 기억을 비운다(계정 칸이 바로 바뀌게 · 모으던 옛 값도 다시 기억되지 않게)
        except Exception: pass
        _BULK_LOCK.release()
def _bulk_run_codex(pick, effort, force, d, dok=()):
    """go=1 · prof=codex 의 뒤쪽 — 고른 셀을 차례로 codex 에게 맡긴다(_relay_start · 셀 사이 조금 쉰다). 결과는 d 의 셀 줄에."""
    try:
        for k, c in enumerate(pick):
            x = d["results"][k]
            if c["wid"] not in dok and _drafts_of([c["wid"]]):       # 물은 뒤에 새로 쓴 글 — 넘기면 사라진다
                _bulk_set(x, ok=0, st="끝", blocked="draft", msg="터미널에 쓰던 글이 있어 건너뜀"); continue
            _bulk_set(x, st="진행", msg="codex 에게 넘기는 중")
            try: code, r = _relay_start(c["wid"], c["name"], "now", effort, force)
            except Exception as ex: code, r = 500, {"err": "%s" % type(ex).__name__}
            if code == 200: _bulk_set(x, ok=1, st="끝", msg="codex 가 맡음 · Claude 로는 직접 되돌림")
            else:
                blk = str(r.get("blocked") or "")
                _bulk_set(x, ok=0, st="끝", blocked=blk, msg=("워크플로 실행 중이라 건너뜀" if blk == "workflow" else str(r.get("err") or "못 맡김")[:140]))
            if k < len(pick) - 1: time.sleep(_BULK_GAP)
    finally:
        with _BULK_DL:
            for x in d["results"]:
                if x.get("st") != "끝": x.update(ok=0, st="끝", msg=(x.get("msg") or "") + " · 멈춤")
            d["run"] = 0; d["end"] = int(time.time())
        try: _tf_forget(clear=False)
        except Exception: pass
        _BULK_LOCK.release()

# 📍wt_bulk:9
def _bulk_boot_busy(wid):
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", wid, "-p", "#{window_id}\t#{pane_pid}"], capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").strip().split("\t")
        if r.returncode != 0 or len(f) != 2 or f[0] != wid or not f[1].isdigit(): return None
        ps = subprocess.run(["ps", "-axo", "pid=,ppid=,command="], capture_output=True, text=True, timeout=5)
        if ps.returncode != 0 or not (ps.stdout or "").strip(): return None
        for ln in ps.stdout.splitlines():
            g = ln.split(None, 2)
            if len(g) == 3 and g[1] == f[1] and "resume-cell.sh" in g[2]: return True
        return False
    except Exception: return None

# 📍wt_bulk:10
def _bulk_cmd_seen(p, off, cmd):
    ""
    name = cmd.split(" ", 1)[0]
    try:
        with open(p, "rb") as f:
            f.seek(off); buf = f.read(4000000)
    except Exception: return False, ""
    want = False
    for ln in buf.split(b"\n"):
        if b"command-name" not in ln and b"local-command-stdout" not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict): continue
        if o.get("type") == "user": c = (o.get("message") or {}).get("content")
        elif o.get("type") == "system" and o.get("subtype") == "local_command": c = o.get("content")
        else: continue
        t = c if isinstance(c, str) else (" ".join(x.get("text", "") for x in c if isinstance(x, dict)) if isinstance(c, list) else "")
        if "<command-name>%s</command-name>" % name in t: want = True; continue
        if want and "<local-command-stdout>" in t:
            out = t.split("<local-command-stdout>", 1)[1].split("</local-command-stdout>", 1)[0]
            return True, re.sub(r"\x1b\[[0-9;]*m", "", out).strip()
    return False, ""
def _bulk_cmd_label(kind, cmd, out):
    """확인된 결과 → 결과 줄에 보일 말. 성공이면 (True, 실제 이름) · 아니면 (False, 「모델 안 바뀜(CLI 말 앞부분)」)."""
    if kind == "모델":
        m = re.match(r"Set model to\s+`?([^`]+?)`?(?:\s+and\s|\s*$)", out)
        if m: return True, m.group(1).strip()[:40]
    elif out.startswith("Set effort level to"):
        return True, "effort " + cmd.split(" ", 1)[1]
    return False, "%s 안 바뀜(%s)" % (kind, (out.split("\n", 1)[0] or "결과 없음")[:70])
def _bulk_switch_yes(w, kind):
    """/model·/effort 가 띄운 바꾸기 확인창이면 「Yes, switch to …」 선택지 번호 · 아니면 0. 제목(Switch model? · Change effort level?)과
    그 선택지가 **둘 다** 보일 때만 — 다른 선택창(권한 묻기·질문)은 0(손대지 않는다)."""
    try: lines = _pick_cap(w)
    except Exception: return 0
    title = "Switch model?" if kind == "모델" else "Change effort level?"
    if not any(title in l for l in lines): return 0
    try: _tab, opts, _cur = _pick_sig(lines)
    except Exception: return 0
    for n, t in opts:
        if str(t).strip().startswith("Yes, switch to"): return int(n)
    return 0
def _bulk_follow(items, d, wait=None, gap=None):
    ""
    wait = _BULK_WAIT if wait is None else wait; gap = _BULK_POLL if gap is None else gap
    left = {it["wid"]: it for it in items}; seen = {}; why = {}
    _RL_FOLLOW.update(left)
    def line(it, tail=""):
        return " · ".join(([it["head"]] if it["head"] else []) + [z[2] for z in it["done"]] + ([tail] if tail else []))
    def stop(w, it, tail):
        it["bad"] = 1; _bulk_set(d["results"][it["k"]], ok=0, st="끝", msg=line(it, tail)); left.pop(w, None); _RL_FOLLOW.discard(w)
    def settle(it, got, out):
        ck = it.pop("chk"); kd, cm, lb = it["done"][-1]
        if got:
            good, lbl = _bulk_cmd_label(kd, cm, out)
            if not good: it["bad"] = 1
        else:
            lbl = lb + " 보냄(확인 못 함)"
            if kd in ("모델", "effort"): it["bad"] = 1
        it["done"][-1] = (kd, cm, lbl)
    def finish(w, it):
        x = d["results"][it["k"]]
        if it["want"]:                                                  # 다시 띄운 셀 — 실제 계정이 고른 계정인가
            lv = _bulk_live()
            if lv is not None and lv.get(w, "") != it["want"]:
                it["bad"] = 1; it["done"].append(("계정", "", "계정이 안 바뀜(지금 %s)" % (lv.get(w, "") or "기본")))
        _bulk_set(x, ok=0 if it.get("bad") else 1, st="끝", msg=line(it)); left.pop(w, None); _RL_FOLLOW.discard(w)
    def rl_wait(w, it):
        """그 셀이 한도 선택창에 서 있으면 「Wait here…」를 고르고 끝낸다 → True · 한도 선택창이 아니면 False."""
        md = _rl_modal(w)
        if not md: return False
        skip = [z[0] for z in it["cmds"] if z[0] in ("모델", "effort")]   # 「이어서」는 Claude Code 의 자동 재개가 대신한다
        it["cmds"] = []
        res, key = _rl_pick_wait(w, md)
        if res == "ok":
            it["done"].append(("한도", "", "한도 · %s%s" % (_rl_when(key), (" · %s 안 넣음" % "·".join(skip)) if skip else "")))
            finish(w, it)
        else:
            stop(w, it, {"armed": "한도 · 이미 자동 재개 대기 중(선택창은 사람이 닫기)", "nomark": "한도 선택창은 닫았는데 자동 재개 표시가 안 보임(사람이 확인)",
                         "nowait": "한도 선택창에 기다리기가 없음(사람이 골라야 함)"}.get(res, "한도 선택창에서 못 고름(사람이 골라야 함)"))
        return True
    try:
        t0 = time.time()
        while left and time.time() - t0 < wait:
            for w, it in list(left.items()):
                x = d["results"][it["k"]]
                ck = it.get("chk")
                if ck:                                                       # 앞 명령의 결과를 기다린다
                    got, out = _bulk_cmd_seen(ck["p"], ck["off"], ck["cmd"])
                    if not got:
                        n = _bulk_switch_yes(w, ck["kind"])
                        if n and not ck.get("yes"):
                            ck["yes"] = 1
                            try: _pick_do(w, n)
                            except Exception: pass
                            _bulk_set(x, msg=line(it, "확인창에 Yes")); continue
                        if not n and _bulk_screen(w) in ("trust", "dialog"):     # 확인 못 한 채 멈추면 그 명령은 「보냄」(바뀐 것처럼 적지 않는다)
                            settle(it, False, "")
                            if rl_wait(w, it): continue                     # 그 사이 한도 선택창이 떴다 — 골라 주고 남은 명령은 버린다
                            stop(w, it, "%s 뒤에 선택창이 떠 멈춤(사람이 골라야 함)" % ck["kind"]); continue
                        if time.time() < ck["until"]: continue
                    settle(it, got, out)
                    if not it["cmds"]: finish(w, it)                        # 친 명령이 처리됐다 = 입력줄이 다시 보였다 — 계정 확인만 남았다
                    else: _bulk_set(x, msg=line(it, "넣는 중"))
                    continue
                if it["resp"] and not it.get("booted"):
                    if time.time() - it["t"] < _BULK_SETTLE: continue       # 다시 띄운 직후엔 화면을 믿지 않는다
                    b = _bulk_boot_busy(w)
                    if b or (b is None and time.time() - it["t"] < _BULK_BOOT_MAX):   # resume-cell 이 effort 를 넣는 중(못 재면 상한까지)
                        seen.pop(w, None); why[w] = "boot"; continue
                    it["booted"] = 1
                scr = _bulk_screen(w)
                if scr in ("dialog", "none") and rl_wait(w, it): continue   # 한도 선택창(새 계정도 한도) — 골라 주고 남은 명령은 버린다(⛔치지 않는다)
                if scr in ("trust", "dialog", "shell"):
                    stop(w, it, {"trust": "확인창이 떠 멈춤(사람이 골라야 함)", "dialog": "선택창이 떠 멈춤(사람이 골라야 함)", "shell": "셸 모드라 멈춤"}[scr]); continue
                if scr == "busy" and it["resp"] and it.get("pref", 0) < 2:
                    try: pb = _input_box(w)
                    except Exception: pb = None
                    if pb == _RL_PREFILL:                                   # 다시 띄운 셀 입력줄에 Claude Code 가 채운 「continue」(한도) — 사람 글이 아니다 · 비우고 원래대로
                        it["pref"] = it.get("pref", 0) + 1
                        try: _input_clear(w)
                        except Exception: pass
                        seen.pop(w, None); why[w] = "busy"; continue
                if scr != "ready": seen.pop(w, None); why[w] = scr; continue
                if not it["resp"] and it["cmds"] and _bulk_working(w, it["name"]):
                    seen.pop(w, None); why[w] = "working"; continue
                if not seen.get(w): seen[w] = 1; continue                   # 한 번 더 보고(2초 뒤) 친다
                seen.pop(w, None)                                           # 다음 명령도 두 번 확인한 뒤에(앞 명령이 처리되도록)
                if not it["cmds"]: finish(w, it); continue                  # 칠 것 없이 다시 띄운 셀 — 다시 뜬 것까지 봤다
                kd, cm, lb = it["cmds"][0]
                p = off = None
                if kd in ("모델", "effort"):
                    if "p" not in it: it["p"] = _bulk_rec(w, it["name"])
                    p = it["p"]
                    try: off = os.path.getsize(p) if p else None
                    except Exception: off = None
                try: code, body = _say_to(w, it["name"], cm, strict=True)
                except Exception: code, body = 500, b""
                if code == 200:
                    it["done"].append(it["cmds"].pop(0))
                    if off is not None:
                        it["chk"] = {"p": p, "off": off, "cmd": cm, "kind": kd, "until": time.time() + _BULK_VERIFY}
                        _bulk_set(x, msg=line(it, "확인 중")); continue
                    if kd in ("모델", "effort"): it["done"][-1] = (kd, cm, lb + " 보냄(확인 못 함)"); it["bad"] = 1   # 기록을 못 찾았다 — 성공으로 적지 않는다
                    if not it["cmds"]: finish(w, it)
                    else: _bulk_set(x, msg=line(it, "넣는 중"))
                    continue
                err = ""
                try: err = str((json.loads((body or b"{}").decode("utf-8", "replace")) or {}).get("err") or "")
                except Exception: err = ""
                if code == 409 and err in _BULK_WHY and err != "notready":
                    stop(w, it, "%s 못 넣음(%s)" % (kd, _BULK_WHY[err])); continue
                why[w] = err or "send"                                       # 입력줄이 막 사라짐·잠깐 바쁨 — 다음 바퀴에 다시 본다
            if left: time.sleep(gap)
        for w, it in list(left.items()):
            if it.get("chk"): settle(it, False, "")
            if not it["cmds"] and not it["resp"]: finish(w, it); continue
            rs = {"boot": "다시 뜨지 않음", "none": "다시 뜨지 않음" if it["resp"] else "입력줄이 안 보임", "busy": "입력줄에 글", "working": "일하는 중"}.get(why.get(w), "다시 뜨지 않음" if it["resp"] else "입력줄이 안 보임")
            stop(w, it, ("%s 못 넣음(%s)" % (it["cmds"][0][0], rs)) if it["cmds"] else rs)   # 칠 것 없이 다시 띄운 셀 — 「바꿈 · 다시 뜨지 않음」
    finally:
        _RL_FOLLOW.difference_update(it_["wid"] for it_ in items)

_RESV_F = os.path.join(os.path.dirname(JOBS), "webterm-acct-resv.json")
_RESV_LOCK = threading.Lock()

# 📍wt_bulk:11
_RESV_KEEP = 86400                             # 끝난 예약을 목록에 남겨 두는 시간(초)
def _resv_load():
    try:
        d = json.load(open(_RESV_F, encoding="utf-8"))
        return [x for x in d if isinstance(x, dict) and x.get("id") and x.get("name")] if isinstance(d, list) else []
    except Exception: return []
def _resv_save(lst):
    tmp = "%s.tmp%d-%d" % (_RESV_F, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f: json.dump(lst, f, ensure_ascii=False)
    os.replace(tmp, _RESV_F)
def _resv_list():
    """허브에 보일 예약 — 걸어 둔 것 + 하루 안에 끝난 것."""
    now = time.time()
    with _RESV_LOCK: lst = _resv_load()
    return [x for x in lst if x.get("st") == "armed" or now - float(x.get("done") or x.get("at") or 0) < _RESV_KEEP][-40:]
def _resv_armed(name):
    """그 셀(이름)에 걸린 예약이 있나 — 한도 자동 처리 둘(주간 기다리기·Fable→Opus)이 그 셀을 건너뛰게. 못 읽으면 False(예전처럼)."""
    try:
        with _RESV_LOCK: return any(x.get("st") == "armed" and x.get("name") == name for x in _resv_load())
    except Exception: return False
def _resv_add(cells, prof, model, effort):
    """고른 셀마다 예약 — 같은 셀에 걸어 둔 옛 예약은 새것으로 바꾼다. 오래된 끝난 예약은 함께 치운다."""
    now = int(time.time()); names = set(c["name"] for c in cells)
    with _RESV_LOCK:
        lst = [x for x in _resv_load() if not (x.get("st") == "armed" and x.get("name") in names)]
        lst = [x for x in lst if x.get("st") == "armed" or now - float(x.get("done") or x.get("at") or 0) < _RESV_KEEP]
        for k, c in enumerate(cells):
            lst.append({"id": "r%d-%d" % (now, k), "name": c["name"], "wid": c["wid"], "prof": prof, "model": model, "effort": effort,
                        "at": now, "st": "armed", "done": 0, "msg": ""})
        _resv_save(lst)
    return _resv_list()
def _resv_cancel(rid):
    with _RESV_LOCK:
        lst = _resv_load(); hit = False
        for x in lst:
            if x.get("id") == rid and x.get("st") == "armed": x.update(st="cancel", done=int(time.time()), msg="취소함"); hit = True
        if hit: _resv_save(lst)
    return hit
_RESV_TRIES = 5                        # 잠깐 막힌 것(tmux 가 바쁨 · 그 셀에 글 넣는 중)을 다시 해 보는 횟수 — 30초 · 1 · 2 · 4분 간격
def _resv_settle(d):
    ""
    if d.get("why") != "resv": return
    with _BULK_DL:
        if d.get("settled"): return
        d["settled"] = 1; by = {x["name"]: dict(x) for x in d["results"]}
    now = int(time.time())
    with _RESV_LOCK:
        lst = _resv_load()
        for x in lst:
            r = by.get(x.get("name"))
            if r is None or x.get("st") != "armed" or x.get("prof") != d.get("prof"): continue
            msg = str(r.get("msg") or "")
            if r.get("st") == "진행" or r.get("ok"): x.update(st="fired", done=now, gen=d["gen"], msg="한도라 바꿈"); continue
            n = int(x.get("n") or 0) + (0 if r.get("blocked") in ("workflow", "draft") else 1)      # 워크플로가 돌거나 쓰던 글이 있어 막힌 것은 횟수로 안 센다(끝나면 바꾼다)
            if "🧢" in msg or r.get("code") == 400 or n >= _RESV_TRIES: x.update(st="fail", done=now, gen=d["gen"], n=n, msg=(msg or "못 바꿈")[:120])
            else: x.update(n=n, nx=now + 30 * 2 ** max(0, n - 1), msg=("다시 해 봄 · " + msg)[:120])
        _resv_save(lst)
def _resv_modal(wid):
    ""
    return bool(_rl_modal(wid))
def _resv_tick():
    """12초마다(_scheduler) — 예약이 걸린 셀이 한도에 걸려 있으면(훅 신호 · 이름 대조) 같은 계정·모델·effort 끼리 묶어 여러 셀 바꾸기로 넘기고
    「이어서」까지 넣게 한다. 예약 줄은 셀마다 **실제 결과**가 나온 뒤에 끝난다(_resv_settle · 바꾸는 동안은 _BULK_LOCK 이 두 번 시작하는 것을 막는다)."""
    with _RESV_LOCK: armed = [x for x in _resv_load() if x.get("st") == "armed" and float(x.get("nx") or 0) <= time.time()]
    if not armed or _BULK_LOCK.locked(): return               # 진행 중인 바꾸기가 있으면 다음 주기에
    try: st = _agent_state_load().get("win") or {}
    except Exception: return
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
    except Exception: return
    byname = {}; dup = set()
    for ln in (r.stdout or "").splitlines():
        f = ln.split("\t", 2)
        if len(f) != 3: continue
        if f[2] in byname: dup.add(f[2])
        byname[f[2]] = (f[0], f[1])
    hits = []
    for x in armed:
        nm = x["name"]
        if nm in dup or nm not in byname: continue               # 같은 이름 창이 둘이거나 창이 없으면 손대지 않는다
        if _relay_active(nm): continue                           # 🤖 codex 가 맡은 셀 — 훅의 한도 신호는 맡기기 전 것이다. 예약은 Claude 가 돌아온 뒤 다시 걸릴 때 쓴다
        i, wid = byname[nm]; a = st.get(i)
        if not isinstance(a, dict) or (a.get("name") or "")[:40] != nm[:40]: continue   # 번호가 밀린 남의 상태
        lim = a.get("state") != "working" and str(a.get("err") or "") in _RESV_ERRS
        if not lim and _resv_modal(wid): lim = True              # 주간 한도 선택창 — 그 답을 기다리는 동안엔 훅 신호가 아직 안 왔을 수 있다
        if not lim: continue
        try: box = _input_box(wid)
        except Exception: box = None
        if box and box != _RL_PREFILL: continue                  # 사람이 치던 글 — 다시 띄우면 지워진다(한도로 Claude Code 가 채운 「continue」는 사람 글이 아니다)
        hits.append((x, wid, nm))
    if not hits: return
    try: wf = set(_cells_wf([{"wid": h[1], "name": h[2]} for h in hits]))
    except Exception: wf = set()
    hits = [h for h in hits if h[2] not in wf]          # 워크플로가 도는 셀 — 예약은 그대로 두고 다음 주기에(한도면 곧 멈춰 5분 뒤 관문이 풀린다 · 예약을 헛되이 쓰지 않게)
    if not hits: return
    g = (hits[0][0]["prof"], hits[0][0].get("model") or "", hits[0][0].get("effort") or "")
    grp = [h for h in hits if (h[0]["prof"], h[0].get("model") or "", h[0].get("effort") or "") == g]
    if g[0] == "codex":                                  # 🤖 계정 대신 codex 에게 — 셀마다 맡긴다(_relay_start · 여러 셀 바꾸기 길을 쓰지 않는다)
        now = int(time.time()); rs = {}
        for h in grp:
            try: rs[h[0]["id"]] = _relay_start(h[1], h[2], "resv", g[2])
            except Exception as ex: rs[h[0]["id"]] = (500, {"err": "%s" % type(ex).__name__})
        with _RESV_LOCK:
            lst = _resv_load()
            for x in lst:
                if x.get("id") in rs and x.get("st") == "armed":
                    c2, r2 = rs[x["id"]]
                    if c2 != 200 and r2.get("retry"): continue  # 그 셀에 다른 글을 넣는 중 — 다음 주기에 다시
                    x.update(st="fired" if c2 == 200 else "fail", done=now, msg="codex 가 맡음" if c2 == 200 else str(r2.get("err") or "못 맡김")[:120])
            _resv_save(lst)
        try: OPLOG.append({"t": now, "m": "RESV", "p": "한도 예약 → codex · %s" % ", ".join(h[2] for h in grp)[:80], "c": 200 if all(v[0] == 200 for v in rs.values()) else 409})
        except Exception: pass
        return
    code, res = _bulk_acct(g[0], [(h[1], h[2]) for h in grp], True, False, g[1], g[2], cont_all=True, why="resv")
    if code == 409 and res.get("busy"): return                    # 그사이 다른 바꾸기가 시작됐다 — 다음 주기에
    now = int(time.time())
    if code != 200:                                               # 시작도 못 했다(계정이 없어짐 · 창 목록을 못 읽음) · 시작한 것은 _bulk_run 이 셀마다 적는다
        _resv_settle({"why": "resv", "prof": g[0], "gen": 0, "results": [{"name": h[2], "st": "끝", "ok": 0, "code": code, "msg": str(res.get("err") or "못 바꿈")} for h in grp]})
    try: OPLOG.append({"t": now, "m": "RESV", "p": "한도 예약 → %s · %s" % (g[0], ", ".join(h[2] for h in grp)[:80]), "c": code})
    except Exception: pass

_RELAY_ROOT = os.path.join(HOME, ".claude", "codex-relay")
_RELAY_LAUNCH = os.path.join(HOME, ".kkc-code", "codex-relay.py")
_RELAY_KEEP = 86400                  # 끝난 이어받기를 시트에 남겨 두는 시간(초)
_RELAY_HAND_MAX = 1800               # 돌아온 뒤 인계 글을 넣으려고 기다리는 상한(초)
_RELAY_EFF = ("low", "medium", "high", "xhigh", "max", "ultra")
_RELAY_EFF_DEF = "high"
_RELAY_DENY = (".claude", ".codex", ".ssh", ".config", ".local", ".cache", "Library", ".kkc-code", "Desktop", "Documents", "Downloads")
_RELAY_CX = {"t": 0, "v": None}
def _relay_save(lst):
    tmp = "%s.tmp%d-%d" % (_RELAY_F, os.getpid(), threading.get_ident())
    with open(tmp, "w", encoding="utf-8") as f: json.dump(lst, f, ensure_ascii=False)
    os.replace(tmp, _RELAY_F)
def _relay_get(rid):
    with _RELAY_LOCK:
        for x in _relay_load():
            if x.get("id") == rid: return x
    return None
def _relay_upd(rid, **kw):
    with _RELAY_LOCK:
        lst = _relay_load(); hit = None
        for x in lst:
            if x.get("id") == rid: x.update(kw); hit = x
        if hit is not None: _relay_save(lst)
    return hit

# 📍wt_bulk:13
def _relay_held(name):
    """그 이름으로 codex 가 판을 쥔 셀이 있나(st codex) — 건너뛰기용(이름이 같은 Claude 셀도 건너뛴다 · 손대지 않는 쪽이 안전)."""
    try:
        with _RELAY_LOCK: return any(x.get("st") == "codex" and x.get("name") == name for x in _relay_load())
    except Exception: return False
def _relay_hm(t, day=True):
    try:
        lt = time.localtime(float(t))
        return time.strftime("%m-%d %H:%M" if (day and time.strftime("%Y%m%d", lt) != time.strftime("%Y%m%d")) else "%H:%M", lt)
    except Exception: return ""
def _relay_jdump(p, obj):
    tmp = "%s.tmp%d" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f: json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, p)
def _relay_codex_acct(cdir):
    """지금 이 기기 codex 에 로그인한 계정 id(auth.json 의 tokens.account_id) — 없거나 못 읽으면 「」. ★그 파일엔 토큰이 있다 — id 만 읽고 아무 데도 적지 않는다."""
    try:
        a = json.load(open(os.path.join(cdir, "auth.json"), encoding="utf-8"))
        t = a.get("tokens") if isinstance(a.get("tokens"), dict) else {}
        return str(t.get("account_id") or "")
    except Exception: return ""
def _relay_codex_again(ln):
    """codex 한도 안내 줄(bytes)의 「try again at Dec 19th, 2026 1:02 PM」 → epoch(이 기기 현지 시각으로 읽는다) · 못 읽으면 0."""
    import datetime as _dt
    m = re.search(r"try again at ([A-Z][a-z]{2})[a-z]* (\d{1,2})(?:st|nd|rd|th)?,? (\d{4}),? (\d{1,2}):(\d{2}) ?([AP]M)", ln.decode("utf-8", "replace"))
    if not m: return 0
    try: return int(_dt.datetime.strptime("%s %s %s %s:%s %s" % m.groups(), "%b %d %Y %I:%M %p").timestamp())
    except Exception: return 0
def _relay_codex_limit(cdir):
    ""
    import datetime as _dt
    files = []
    for k in range(3):
        d = _dt.date.today() - _dt.timedelta(days=k)
        dd = os.path.join(cdir, "sessions", "%04d" % d.year, "%02d" % d.month, "%02d" % d.day)
        try: files += [os.path.join(dd, f) for f in os.listdir(dd) if f.endswith(".jsonl")]
        except Exception: pass
    try: files.sort(key=os.path.getmtime, reverse=True)
    except Exception: return 0, None
    acct = _relay_codex_acct(cdir); n = 0
    for f in files[:40]:
        if n >= 8: break
        try:
            with open(f, "rb") as fh:
                ca = str((json.loads(fh.readline() or b"{}").get("payload") or {}).get("creator_account_id") or "")
                if acct and ca and ca != acct: continue            # 다른 계정이 만든 세션 — 그 계정의 한도다
                n += 1
                sz = os.path.getsize(f); fh.seek(max(0, sz - 400000)); buf = fh.read()
        except Exception: continue
        for ln in reversed(buf.split(b"\n")):
            if b'"response_item"' in ln[:200]: continue
            if b"usage limit" in ln and b"try again at" in ln:
                ta = _relay_codex_again(ln)
                if ta > time.time(): return int(ta), 100.0
                continue
            if b'"rate_limits"' not in ln: continue
            try: rl = ((json.loads(ln).get("payload") or {}).get("rate_limits"))
            except Exception: continue
            if not isinstance(rl, dict): continue
            cr = rl.get("credits") if isinstance(rl.get("credits"), dict) else {}
            if not any(isinstance(rl.get(w), dict) for w in ("primary", "secondary")) and not (cr.get("has_credits") or cr.get("unlimited")): continue   # 빈 한도 줄 — 더 옛 줄 · 파일로
            until, pct = 0, None
            for w in ("primary", "secondary"):
                x = rl.get(w) if isinstance(rl.get(w), dict) else {}
                try: up = float(x.get("used_percent")); ra = float(x.get("resets_at") or 0)
                except Exception: continue
                pct = up if pct is None else max(pct, up)
                if up >= 100 and ra > time.time(): until = max(until, ra)
            if cr.get("has_credits") or cr.get("unlimited"): until = 0
            return int(until), pct
    return 0, None
def _relay_codex():
    """codex 로 이어받을 수 있나 + 모델·effort(60초 기억). 실행기·codex·로그인 중 하나라도 없거나 codex 가 사용 한도면 ok 0 과 까닭.
    ★config.toml 은 맨 위 표만 읽는다(어떤 [절]보다 앞) — 플러그인·MCP 절의 같은 이름 키를 집지 않게. 실행기는 이 설정을 읽지 않고(--ignore-user-config)
      여기서 고른 모델·등급만 넘긴다."""
    v0 = _RELAY_CX.get("v")
    if v0 is not None and time.time() - _RELAY_CX["t"] < 60: return v0
    v = {"ok": 0, "why": "", "bin": "", "model": "", "tier": "", "efforts": list(_RELAY_EFF), "def": _RELAY_EFF_DEF}
    cdir = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
    if not os.environ.get("CODEX_HOME"):                  # 🔑 허브에서 고른 codex 계정의 폴더(규칙은 wt_ai._ai_home 과 같다) — 고른 것이 없거나 그 로그인이 없으면 ~/.codex
        try:
            _ar = os.path.join(HOME, ".kkc-code", "ai-homes"); _al = str(json.load(open(os.path.join(_ar, "active.json"), encoding="utf-8")).get("codex") or "")
            if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", _al) and os.path.isfile(os.path.join(_ar, "codex", _al, "auth.json")): cdir = os.path.join(_ar, "codex", _al)
        except Exception: pass
    v["home"] = cdir
    b = shutil.which("codex", path=os.pathsep.join([os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", os.path.join(HOME, ".local", "bin")])) or ""
    if not os.path.isfile(_RELAY_LAUNCH): v["why"] = "이 기기에 이어받기 실행기가 없어요"
    elif not b: v["why"] = "이 기기에 codex 가 없어요"
    elif not os.path.isfile(os.path.join(cdir, "auth.json")): v["why"] = "이 기기 codex 가 로그인돼 있지 않아요"
    else: v.update(ok=1, bin=b)
    try:
        lu, pct = _relay_codex_limit(cdir); v["used"] = pct; v["lim"] = lu
        if v["ok"] and lu: v.update(ok=0, why="codex 도 사용 한도예요 · %s 풀림" % _relay_hm(lu))
    except Exception: pass
    try:
        top = open(os.path.join(cdir, "config.toml"), encoding="utf-8").read().split("\n[", 1)[0]
        m = re.search(r'^model\s*=\s*"([A-Za-z0-9._-]{1,60})"', top, re.M); v["model"] = m.group(1) if m else ""
        m = re.search(r'^service_tier\s*=\s*"([a-z_-]{1,20})"', top, re.M); v["tier"] = m.group(1) if m else ""
    except Exception: pass
    try:
        mc = json.load(open(os.path.join(cdir, "models_cache.json"), encoding="utf-8"))
        for m in (mc.get("models") or []):
            if isinstance(m, dict) and v["model"] and m.get("slug") == v["model"]:
                ef = [(e.get("effort") if isinstance(e, dict) else e) for e in (m.get("supported_reasoning_levels") or [])]
                ef = [e for e in ef if isinstance(e, str) and re.fullmatch(r"[a-z]{2,12}", e)]
                if ef: v["efforts"] = ef
    except Exception: pass
    if v["def"] not in v["efforts"]: v["def"] = v["efforts"][-1]
    _RELAY_CX.update(t=time.time(), v=v)
    return v
def _relay_folder_ok(p):
    """codex 에게 맡길 작업 폴더인가 → (됨, 까닭). 격리는 이 폴더 **전체**에 쓰기를 열어 주므로 넓은 폴더·하네스·설정 폴더는 안 된다.
    바탕화면·문서·다운로드는 macOS 보호 폴더라 읽기만 해도 권한 창이 떠 그 프로세스가 선다."""
    if not p: return False, "작업 폴더를 몰라요"
    try: rp = os.path.realpath(p)
    except Exception: return False, "작업 폴더를 몰라요"
    if not os.path.isdir(rp): return False, "작업 폴더를 몰라요"
    hm = os.path.realpath(HOME)
    rl, hl = rp.lower().rstrip("/"), hm.lower().rstrip("/")
    if rl == hl: return False, "작업 폴더가 홈이에요"
    if rl.startswith(hl + "/"):
        top = rl[len(hl) + 1:].split("/", 1)[0]
        if top in [x.lower() for x in _RELAY_DENY]: return False, "하네스·설정·보호 폴더(%s)예요" % rp[len(hm) + 1:].split("/", 1)[0]
        if rl == hl + "/dev": return False, "여러 프로젝트를 담은 폴더(~/dev)예요"
        return True, ""
    if rl.startswith("/volumes/") and rl.count("/") >= 3: return True, ""
    return False, "작업 폴더가 %s 예요" % rp
def _relay_pane(wid):
    """창 ID → (번호, 이름, 판 pid, 판 폴더, 판 시작 명령) · 없거나 다른 창이면 None."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", wid, "-p", "#{window_id}\t#{window_index}\t#{window_name}\t#{pane_pid}\t#{pane_current_path}\t#{pane_start_command}"],
                           capture_output=True, text=True, timeout=4)
        f = (r.stdout or "").rstrip("\n").split("\t", 5)
        if r.returncode != 0 or len(f) != 6 or f[0] != wid: return None
        return f[1], f[2], f[3], f[4], f[5]
    except Exception: return None
def _relay_gone(r):
    ""
    try: o = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-a", "-F", "#{pid} #{window_id}"], capture_output=True, text=True, timeout=4)
    except Exception: return False
    ids = [l.split() for l in (o.stdout or "").splitlines() if len(l.split()) == 2]
    if o.returncode != 0 or not ids or (r.get("srv") and ids[0][0] != r["srv"]): return False
    return r.get("wid") not in [x[1] for x in ids]
def _relay_tx(sid):
    try:
        hit = glob.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl")) if sid else []
        return hit[0] if hit else ""
    except Exception: return ""
_RELAY_SKIP = ("<command-name>", "<command-message>", "<local-command-stdout>", "<local-command-caveat>", "<local-command-stderr>", "<bash-input>", "<bash-stdout>", "<bash-stderr>")
def _relay_ep(ts):
    try:
        import datetime as _dt
        return int(_dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp())
    except Exception: return 0
def _relay_text(c, user=False):
    """기록 한 줄의 본문 글 — 도구 결과·그림은 빼고, 슬래시 명령·셸 출력 줄은 통째로 건너뛴다(user). <system-reminder> 덩어리는 지운다."""
    if isinstance(c, str): t = c
    elif isinstance(c, list): t = "\n".join(str(x.get("text") or "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    else: t = ""
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t, flags=re.S).strip()
    if user and any(t.startswith(s) for s in _RELAY_SKIP): return ""
    return t
# 🔒 지시서는 codex(OpenAI)로 나간다 — 셀 기록의 비밀값처럼 보이는 것을 가린다(hooks/secret-print-guard.js 와 같은 무늬 + 긴 무작위 문자열).
_RELAY_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----")
_RELAY_KV = re.compile(r"(?i)(\b(?:token|secret|password|passwd|pwd|api_?key|access_?key|private_?key|client_?secret|refresh_?token|access_?token|auth_?token|authorization)\b[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{6,}")
_RELAY_BEARER = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{12,}")
_RELAY_KNOWN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|xox[abpr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|V1:[A-Za-z0-9+/]{40,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|\d{8,10}:[A-Za-z0-9_-]{35})")
_RELAY_URLPW = re.compile(r"(://)[^/\s:@]+:[^/\s@]+@")
_RELAY_LONG = re.compile(r"[A-Za-z0-9_+/=-]{32,}")
def _relay_mask(s):
    s = _RELAY_PEM.sub("[가린 키]", str(s))
    s = _RELAY_BEARER.sub(r"\1…", s)
    s = _RELAY_KV.sub(r"\1…", s); s = _RELAY_KNOWN.sub("…", s); s = _RELAY_URLPW.sub(r"\1…@", s)
    def lg(m):
        t = m.group(0)
        if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", t): return t                      # git 커밋·해시(16진 소문자)
        if re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", t): return t   # 세션 UUID
        if "/" in t and not re.search(r"[A-Z]", t): return t                                # 경로 조각
        return "…" if (re.search(r"\d", t) and re.search(r"[A-Za-z]", t)) else t
    return _RELAY_LONG.sub(lg, s)
def _relay_digest(sid):
    ""
    dg = {"user": [], "asst": [], "todos": [], "files": [], "cmds": [], "compact": "", "limit": "", "path": _relay_tx(sid)}
    p = dg["path"]
    if not p: return dg
    try:
        sz = os.path.getsize(p)
        with open(p, "rb") as f:
            f.seek(max(0, sz - 6000000)); buf = f.read()
    except Exception: return dg
    lines = buf.split(b"\n")
    if sz > 6000000: lines = lines[1:]
    qd = {}   # 도중 글 → 시각(그 user 사본을 한 번만 넣으려고)
    for ln in lines:
        if not ln.strip(): continue
        try: o = json.loads(ln)
        except Exception: continue
        if not isinstance(o, dict): continue
        t = o.get("type"); m = o.get("message") if isinstance(o.get("message"), dict) else {}
        c = m.get("content"); ts = str(o.get("timestamp") or "")
        if t == "attachment":
            a = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
            org = a.get("origin") if isinstance(a.get("origin"), dict) else (o.get("origin") if isinstance(o.get("origin"), dict) else {})
            if a.get("type") == "queued_command" and a.get("commandMode") in (None, "prompt") and not (a.get("isMeta") or o.get("isMeta")) and org.get("kind") in (None, "human"):
                s = _relay_mask(_relay_text(a.get("prompt"), user=True))
                if s: dg["user"].append((ts, s)); qd[s] = _relay_ep(ts)
            continue
        if t == "user":
            if o.get("isCompactSummary"): dg["compact"] = _relay_mask(_relay_text(c))[:8000]; continue
            if o.get("isMeta"): continue
            org = o.get("origin") if isinstance(o.get("origin"), dict) else {}
            if org.get("kind") not in (None, "human"): continue
            s = _relay_mask(_relay_text(c, user=True))
            if s and s in qd and 0 <= _relay_ep(ts) - qd[s] < 1800: qd.pop(s); continue   # 도중 글의 user 사본(30분 안) — 한 번만(최근 6건에서 앞 지시가 밀리지 않게)
            if s: dg["user"].append((ts, s))
        elif t == "assistant":
            if o.get("isApiErrorMessage"):
                s = _relay_text(c)
                if s and re.search(r"limit", s, re.I): dg["limit"] = _relay_mask(s)[:300]
                continue
            for it in (c if isinstance(c, list) else []):
                if not isinstance(it, dict): continue
                k = it.get("type")
                if k == "text":
                    s = _relay_mask(re.sub(r"<system-reminder>.*?</system-reminder>", "", str(it.get("text") or ""), flags=re.S).strip())
                    if s: dg["asst"].append((ts, s))
                elif k == "tool_use":
                    nm = str(it.get("name") or ""); inp = it.get("input") if isinstance(it.get("input"), dict) else {}
                    if nm == "TodoWrite" and isinstance(inp.get("todos"), list):
                        dg["todos"] = [{"status": str(t_.get("status") or ""), "content": _relay_mask(t_.get("content") or t_.get("activeForm") or "")} for t_ in inp["todos"][:40] if isinstance(t_, dict)]
                    fp = inp.get("file_path") or inp.get("notebook_path")
                    if fp and nm in ("Edit", "Write", "MultiEdit", "NotebookEdit"): dg["files"].append(str(fp))
                    if nm == "Bash" and inp.get("command"): dg["cmds"].append(_relay_mask(inp["command"])[:240])
    dg["user"] = dg["user"][-6:]; dg["asst"] = dg["asst"][-6:]; dg["cmds"] = dg["cmds"][-10:]
    seen = []
    for fp in reversed(dg["files"]):
        if fp not in seen: seen.append(fp)
    dg["files"] = list(reversed(seen[:25]))
    return dg
_RELAY_IMP_READ = 12000000          # 대화 사본을 만들 때 기록 끝에서 읽는 양(바이트)
_RELAY_IMP_MAX = 1500000            # 대화 사본 상한(바이트) — 넘으면 오래된 말부터 버린다(압축 요약은 남긴다)
def _relay_clean_input(v, depth=0):
    """도구 입력을 사본에 넣을 꼴로 — 글은 가리고(_relay_mask) 400자에서 자른다 · 목록은 30개까지 · 너무 깊으면 버린다."""
    if depth > 4: return None
    if isinstance(v, str):
        s = _relay_mask(v)
        return s if len(s) <= 400 else s[:400] + "…(줄임)"
    if isinstance(v, dict): return {str(k)[:60]: _relay_clean_input(x, depth + 1) for k, x in list(v.items())[:40]}
    if isinstance(v, list): return [_relay_clean_input(x, depth + 1) for x in v[:30]]
    if isinstance(v, (int, float, bool)) or v is None: return v
    return None
def _relay_session_copy(sid, folder, dst):
    ""
    p = _relay_tx(sid)
    if not p: return 0
    try:
        sz = os.path.getsize(p)
        with open(p, "rb") as f:
            f.seek(max(0, sz - _RELAY_IMP_READ)); buf = f.read()
    except Exception: return 0
    lines = buf.split(b"\n")
    if sz > _RELAY_IMP_READ: lines = lines[1:]
    objs = []
    for ln in lines:
        if not ln.strip(): continue
        try: o = json.loads(ln)
        except Exception: continue
        if isinstance(o, dict): objs.append(o)
    start = 0
    for i, o in enumerate(objs):
        if o.get("type") == "user" and o.get("isCompactSummary"): start = i
    rows = []; qd = {}; n = 0
    def row(t, o, msg):
        return {"type": t, "uuid": str(o.get("uuid") or "") or "kkc-%d" % len(rows), "parentUuid": None, "sessionId": sid, "cwd": folder,
                "timestamp": str(o.get("timestamp") or ""), "version": str(o.get("version") or ""), "entrypoint": "cli", "gitBranch": str(o.get("gitBranch") or ""),
                "isSidechain": False, "userType": "external", "message": msg}
    for o in objs[start:]:
        t = o.get("type"); m = o.get("message") if isinstance(o.get("message"), dict) else {}
        c = m.get("content"); ts = str(o.get("timestamp") or "")
        if o.get("isSidechain"): continue
        if t == "attachment":
            a = o.get("attachment") if isinstance(o.get("attachment"), dict) else {}
            org = a.get("origin") if isinstance(a.get("origin"), dict) else (o.get("origin") if isinstance(o.get("origin"), dict) else {})
            if a.get("type") == "queued_command" and a.get("commandMode") in (None, "prompt") and not (a.get("isMeta") or o.get("isMeta")) and org.get("kind") in (None, "human"):
                s = _relay_mask(_relay_text(a.get("prompt"), user=True))
                if s: rows.append(row("user", o, {"role": "user", "content": s})); qd[s] = _relay_ep(ts)
            continue
        if t == "user":
            if o.get("isCompactSummary"):
                s = _relay_mask(_relay_text(c))[:20000]
                if s: rows.append(row("user", o, {"role": "user", "content": "[이 셀 앞부분 대화의 압축 요약]\n" + s}))
                continue
            if o.get("isMeta"): continue
            org = o.get("origin") if isinstance(o.get("origin"), dict) else {}
            if org.get("kind") not in (None, "human"): continue
            res = []
            for it in (c if isinstance(c, list) else []):
                if isinstance(it, dict) and it.get("type") == "tool_result":
                    if not it.get("is_error"): continue          # 결과는 옮기지 않는다(자리 표시도 — 실측 한 기록에 130번 반복돼 군더더기) · 짧은 지시서가 한 번 알린다
                    e = it.get("content")
                    e = e if isinstance(e, str) else "\n".join(str(x.get("text") or "") for x in (e or []) if isinstance(x, dict))
                    res.append({"type": "tool_result", "tool_use_id": str(it.get("tool_use_id") or ""), "content": "[도구 오류] " + _relay_mask(e)[:300]})
            s = _relay_mask(_relay_text(c, user=True))
            if s and s in qd and 0 <= _relay_ep(ts) - qd[s] < 1800: qd.pop(s); s = ""   # 도중 글의 user 사본(30분 안) — 한 번만
            if res: rows.append(row("user", o, {"role": "user", "content": res + ([{"type": "text", "text": s}] if s else [])}))
            elif s: rows.append(row("user", o, {"role": "user", "content": s})); n += 1
        elif t == "assistant":
            if o.get("isApiErrorMessage"): continue
            out_ = []
            for it in (c if isinstance(c, list) else []):
                if not isinstance(it, dict): continue
                k = it.get("type")
                if k == "text":
                    s = _relay_mask(re.sub(r"<system-reminder>.*?</system-reminder>", "", str(it.get("text") or ""), flags=re.S).strip())
                    if s: out_.append({"type": "text", "text": s})
                elif k == "tool_use":
                    inp = _relay_clean_input(it.get("input") if isinstance(it.get("input"), dict) else {})
                    out_.append({"type": "tool_use", "id": str(it.get("id") or ""), "name": str(it.get("name") or "")[:80], "input": inp or {}})
            if out_:
                rows.append(row("assistant", o, {"id": str(m.get("id") or ""), "type": "message", "role": "assistant", "model": str(m.get("model") or ""),
                                                  "content": out_, "stop_reason": m.get("stop_reason")}))
                n += 1
    if not n: return 0
    enc = [json.dumps(x, ensure_ascii=False) for x in rows]
    keep0 = 1 if rows and isinstance(rows[0]["message"].get("content"), str) and rows[0]["message"]["content"].startswith("[이 셀 앞부분") else 0
    tot = sum(len(e.encode("utf-8")) + 1 for e in enc)
    while tot > _RELAY_IMP_MAX and len(rows) > keep0 + 1:
        tot -= len(enc[keep0].encode("utf-8")) + 1; del rows[keep0]; del enc[keep0]
    prev = None
    for x in rows: x["parentUuid"] = prev; prev = x["uuid"]
    tmp = "%s.tmp%d" % (dst, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for x in rows: f.write(json.dumps(x, ensure_ascii=False) + "\n")
    os.replace(tmp, dst)
    return n
def _relay_lim(prof):
    """그 계정이 언제 풀리나 → (풀리는 epoch 또는 0, 찬 통 이름들). 사용량(그 계정 .claude.json)에서 100% 인 5시간·주간 통의 초기화 시각 중 가장 늦은 것.
    Fable 통은 보지 않는다 — Fable 이 아닌 모델을 쓰는 셀은 그 통이 차도 막히지 않는다."""
    at, what = 0, []
    try: lb = _limit_buckets(_prof_dir(prof)) if prof else {}
    except Exception: lb = {}
    import datetime as _dt
    for k, nm in (("session", "5시간"), ("weekly_all", "주간")):
        b = lb.get(k) or {}
        try:
            if b.get("pct") is not None and float(b["pct"]) >= 100 and b.get("resets_at"):
                e = _dt.datetime.fromisoformat(str(b["resets_at"]).replace("Z", "+00:00")).timestamp()
                if e > time.time() - 3600: at = max(at, e); what.append(nm)
        except Exception: pass
    return int(at), what
_RELAY_MON = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
def _relay_full_until(prof):
    """그 계정 사용량에 아직 100% 인 통(5시간·주간)이 있으면 그 초기화 epoch(가장 늦은 것) · 없거나 모르면 0. 초기화가 지난 통은 안 본다."""
    try: lb = _limit_buckets(_prof_dir(prof)) if prof else {}
    except Exception: return 0
    import datetime as _dt
    at = 0
    for k in ("session", "weekly_all"):
        b = lb.get(k) or {}
        try:
            if b.get("pct") is not None and float(b["pct"]) >= 100 and b.get("resets_at"):
                e = _dt.datetime.fromisoformat(str(b["resets_at"]).replace("Z", "+00:00")).timestamp()
                if e > time.time(): at = max(at, e)
        except Exception: pass
    return int(at)
def _relay_parse_reset(txt):
    """「You've hit your weekly limit · resets Oct 9 at 11am (Asia/Seoul)」·「… resets 3pm」 → epoch(이 기기 시각대) · 못 읽으면 0."""
    m = re.search(r"resets?\s+(?:on\s+)?(?:([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(?:at\s+)?)?(\d{1,2})(?::(\d{2}))?\s*([ap]m)", str(txt or ""), re.I)
    if not m: return 0
    import datetime as _dt
    mon, day, hh, mm, ap = m.groups()
    try:
        h = int(hh) % 12 + (12 if ap.lower() == "pm" else 0); mi = int(mm or 0); base = _dt.datetime.now()
        if mon:
            d = _dt.datetime(base.year, _RELAY_MON.index(mon.lower()[:3]) + 1, int(day), h, mi)
            if d < base - _dt.timedelta(days=60): d = d.replace(year=base.year + 1)
        else:
            d = base.replace(hour=h, minute=mi, second=0, microsecond=0)
            if d <= base - _dt.timedelta(hours=1): d += _dt.timedelta(days=1)
        return int(d.timestamp())
    except Exception: return 0
def _relay_hashes(top, rels, cap=300, big=4000000):
    """파일들의 sha1(작은 것만 · 상한) → {상대경로: sha1 또는 "big"}."""
    import hashlib as _hl
    out = {}
    for rel in rels[:cap]:
        fp = os.path.join(top, rel)
        try:
            if os.path.getsize(fp) > big: out[rel] = "big"; continue
            with open(fp, "rb") as f: out[rel] = _hl.sha1(f.read()).hexdigest()
        except Exception: pass
    return out
def _relay_git(folder):
    """맡기기 직전 작업 사본의 기준점 — git 이면 {top, head, branch, base(커밋 안 한 변경까지 담은 stash 커밋 · 깨끗하면 HEAD), dirty, untracked}.
    `git stash create` 는 작업 사본·색인·stash 목록을 건드리지 않고 커밋 개체만 만든다 — Claude 가 돌아와 `git diff <base>` 로 codex 가 바꾼 것만 본다."""
    gb = shutil.which("git", path=os.pathsep.join([os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/bin"])) or "/usr/bin/git"
    def g(*a):
        r = subprocess.run([gb, "-C", folder] + list(a), capture_output=True, text=True, timeout=20)
        return r.stdout if r.returncode == 0 else None
    try:
        top = (g("rev-parse", "--show-toplevel") or "").strip()
        if not top: return {"git": 0}
        head = (g("rev-parse", "HEAD") or "").strip(); br = (g("rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        st = g("status", "--porcelain") or ""
        base = (g("stash", "create") or "").strip() or head
        unt = [l for l in (g("ls-files", "--others", "--exclude-standard") or "").splitlines() if l][:500]
        uh = _relay_hashes(top, unt)          # 맡기기 전부터 있던 추적 안 된 파일의 내용 — codex 가 고쳐도 git diff·새 파일 목록에 안 잡힌다
        return {"git": 1, "top": top, "head": head, "branch": br, "base": base, "dirty": len([l for l in st.splitlines() if l.strip()]), "untracked": unt, "uh": uh, "gb": gb}
    except Exception: return {"git": 0}
def _relay_handoff(r, dg, imported=False):
    """codex 에게 주는 지시서(첫 턴 · 실행기가 stdin 으로 넘긴다). imported = 대화 사본을 codex 세션으로 옮긴 뒤에 줄 짧은 판(handoff-imp.md) —
    사람 말 · Claude 말 · 명령 · 압축 요약은 옮긴 대화에 이미 있으니 빼고, 할 일 목록 · 고친 파일만 남긴다."""
    g = r.get("git") or {}
    lim = (" (%s)" % dg["limit"]) if dg.get("limit") else ""
    back = _relay_hm(r["back_at"]) if r.get("back_at") else "알 수 없음"
    L = ["# Claude Code 셀 「%s」 이어받기 지시서" % r["name"], "",
         "당신(codex)은 Claude Code 셀 「%s」의 일을 잠시 이어받습니다. 이 셀의 Claude 가 사용 한도에 걸렸습니다%s." % (r["name"], lim),
         "사람이 이 셀을 Claude 로 되돌리면(Claude 한도 풀림 예정: %s) Claude 가 돌아와 당신이 한 일을 검토하고 이어서 합니다. 그때까지 Claude 가 하던 일을 이어서 해 주세요." % back, "",
         "## 작업 폴더", r["folder"],
         "- 이 폴더 안의 파일만 고칩니다. 밖은 격리 장치가 막습니다(읽기는 됩니다).",
         "- 이 폴더에 CLAUDE.md · PLAYBOOK.md · WORK_STATUS.md · AGENTS.md 가 있으면 먼저 읽고 그 규칙을 따르세요."]
    if g.get("git"):
        L.append("- git: 가지 %s · 커밋 안 한 변경 %d개 — 맡기 직전 Claude 가 하던 것입니다. 되돌리거나 지우지 마세요." % (g.get("branch") or "?", int(g.get("dirty") or 0)))
    L += ["", "## 지켜야 할 것",
          "- 커밋·푸시·배포·계정 바꾸기·결제·외부 게시·메시지 보내기를 하지 않습니다. 인터넷도 막혀 있습니다.",
          "- 사람에게 묻지 않습니다(답할 사람이 없습니다). 판단이 갈리거나 되돌리기 어려운 일은 하지 말고 끝에 「Claude 에게 넘김」으로 적습니다.",
          "- 지우기·덮어쓰기는 되돌릴 수 있을 때만 합니다.",
          "- 할 일이 끝났거나 더는 진행할 수 없으면 멈춥니다. 새 일을 만들지 않습니다.",
          "- 답은 한국어로 씁니다.", "",
          "## 턴을 마칠 때 마지막 답에 남길 것 (Claude 가 이것을 읽고 이어받습니다)",
          "1. 한 일  2. 바꾼 파일(경로)  3. 확인한 것(실행·시험 결과)  4. 못 한 것·막힌 것  5. Claude 가 이어서 할 일", "",
          "## 맡기 직전 Claude 가 하던 일 (셀 기록에서 뽑음)"]
    if imported:
        L += ["- 이 codex 세션의 앞부분이 이 셀 Claude 대화를 옮긴 것입니다(비밀값처럼 보이는 것은 가렸고 도구 결과는 뺐습니다). 마지막 사람 말과 Claude 의 마지막 답부터 이어 가세요.",
              "- 파일 내용 · 명령 결과가 필요하면 직접 다시 읽거나 실행하세요."]
        if dg.get("todos"):
            L += ["", "### Claude 의 할 일 목록(마지막 상태)"]
            for x in dg["todos"]:
                if isinstance(x, dict): L.append("- [%s] %s" % (x.get("status") or "", str(x.get("content") or x.get("activeForm") or "")[:200]))
        if dg.get("files"): L += ["", "### Claude 가 최근에 고친 파일"] + ["- " + x for x in dg["files"]]
        return "\n".join(L) + "\n"
    if dg.get("user"):
        L += ["### 사용자(사람)가 최근에 시킨 말 — 마지막이 가장 최근"]
        for ts, s in dg["user"]: L += ["- [%s] %s" % (ts[5:16].replace("T", " "), s[:1500].replace("\n", "\n  "))]
    if dg.get("asst"):
        L += ["", "### Claude 의 최근 말 — 마지막이 가장 최근"]
        for ts, s in dg["asst"]: L += ["- [%s] %s" % (ts[5:16].replace("T", " "), s[:1800].replace("\n", "\n  "))]
    if dg.get("todos"):
        L += ["", "### Claude 의 할 일 목록(마지막 상태)"]
        for x in dg["todos"]:
            if isinstance(x, dict): L.append("- [%s] %s" % (x.get("status") or "", str(x.get("content") or x.get("activeForm") or "")[:200]))
    if dg.get("files"): L += ["", "### Claude 가 최근에 고친 파일"] + ["- " + x for x in dg["files"]]
    if dg.get("cmds"): L += ["", "### Claude 의 최근 명령"] + ["- `%s`" % x.replace("`", "'") for x in dg["cmds"]]
    if dg.get("compact"): L += ["", "### 대화 압축 요약(이 셀의 앞부분 맥락)", dg["compact"]]
    L += ["", "### 더 필요하면", "- 위 작업 폴더의 문서(WORK_STATUS.md · PLAYBOOK.md 등)와 코드를 읽으세요. Claude 의 대화 기록 원문은 주지 않습니다(비밀값이 섞여 있을 수 있어서)."]
    return "\n".join(L) + "\n"
def _relay_start(wid, name, why, effort="", force=False):
    """그 셀을 codex 에게 맡긴다 → (code, 본문). 확인: codex 쓸 수 있음 · 같은 창(ID·이름) · Claude 셀 · 맡길 수 있는 작업 폴더 · 대화(sid) 앎 · 워크플로 없음.
    지시서·설정을 이어받기 폴더에 쓰고, 그 셀 자물쇠 안에서 창을 다시 확인한 뒤 판을 실행기로 다시 띄운다."""
    cx = _relay_codex()
    if not cx["ok"]: return 400, {"ok": 0, "err": cx["why"] or "codex 를 쓸 수 없어요", "name": name}
    if effort and effort not in cx["efforts"]: return 400, {"ok": 0, "err": "모르는 effort 예요", "name": name}
    pn = _relay_pane(wid)
    if not pn and not _relay_gone({"wid": wid}): return 409, {"ok": 0, "err": "셀을 확인하지 못했어요 · 잠시 뒤 다시", "name": name, "retry": 1}
    if not pn or pn[1] != name: return 409, {"ok": 0, "err": "창이 바뀌었어요 · 목록을 새로 열어 주세요", "name": name}
    idx, _nm, ppid, cwd, sc = pn
    srv = _relay_srv()
    if "codex-relay.py" in sc or _relay_of_wid(wid, "", srv): return 409, {"ok": 0, "err": "이미 codex 가 맡고 있어요", "name": name}
    if "resume-cell.sh" not in sc and wid not in (_bulk_live() or {}): return 409, {"ok": 0, "err": "Claude 셀이 아니에요", "name": name}
    fok, fwhy = _relay_folder_ok(cwd)
    if not fok: return 409, {"ok": 0, "err": "codex 에게 못 맡겨요 · " + fwhy, "name": name}
    sid = _cell_sid(idx, name, ppid, cwd)
    if not sid: return 409, {"ok": 0, "err": "이 셀 대화를 못 찾아 맡기지 않아요(돌아올 대화를 잃지 않게)", "name": name}
    # ★sid 는 창 **번호**로 찾는다 — 찾는 사이 앞 창이 닫혀 번호가 당겨지면 남의 대화를 고른다(_cell_pin 과 같은 규칙).
    #   고른 뒤 같은 창(번호·이름·판 pid·시작 명령)인지 다시 보고, 다르면 아무것도 안 하고 멈춘다.
    if _relay_pane(wid) != pn: return 409, {"ok": 0, "err": "창이 바뀌었어요 · 목록을 새로 열어 주세요", "name": name}
    _pass, _blk = _respawn_safety(idx, name, sid, force, "codex 이어받기", _cell_claude_start(ppid))
    if not _pass:
        _blk["name"] = name; return 409, _blk
    prof = _map_pins().get(name) or _prof_active_label() or ""
    lim_at, lim_what = _relay_lim(prof)
    dg = _relay_digest(sid)
    if not lim_at and dg.get("limit"): lim_at = _relay_parse_reset(dg["limit"])
    folder = os.path.realpath(cwd)
    now = int(time.time()); rid = "x%d-%s" % (now, wid.lstrip("@"))
    d = os.path.join(_RELAY_ROOT, rid)
    r = {"id": rid, "name": name, "wid": wid, "srv": srv, "folder": folder, "sid": sid, "prof": prof, "at": now, "why": why, "model": cx["model"],
         "effort": effort or cx["def"], "tier": cx["tier"], "st": "codex", "dir": d, "back_at": int(lim_at or 0), "lim": "·".join(lim_what),
         "git": _relay_git(folder), "msg": "", "wait": ""}
    lk = _tgt_lock(wid)
    if not lk.acquire(timeout=12): return 409, {"ok": 0, "err": "그 셀에 글을 넣는 중이에요 · 잠시 뒤 다시", "name": name, "retry": 1}
    try:
        if _relay_pane(wid) != pn or _relay_srv() != srv: return 409, {"ok": 0, "err": "창이 바뀌었어요 · 목록을 새로 열어 주세요", "name": name}
        try:
            os.makedirs(_RELAY_ROOT, mode=0o700, exist_ok=True)
            try: os.chmod(_RELAY_ROOT, 0o700)               # 지시서·요약·codex 사건이 들어간다 — 나만 읽게
            except Exception: pass
            os.makedirs(d, mode=0o700, exist_ok=True)
            with open(os.path.join(d, "handoff.md"), "w", encoding="utf-8") as f: f.write(_relay_handoff(r, dg))
            try: n_imp = _relay_session_copy(sid, folder, os.path.join(d, "session.jsonl"))
            except Exception: n_imp = 0
            if n_imp:
                with open(os.path.join(d, "handoff-imp.md"), "w", encoding="utf-8") as f: f.write(_relay_handoff(r, dg, imported=True))
            _relay_jdump(os.path.join(d, "relay.json"), {"id": rid, "name": name, "folder": folder, "model": r["model"], "effort": r["effort"], "tier": r["tier"],
                                                          "codex": cx["bin"], "home": cx.get("home") or "", "back": _relay_hm(lim_at) if lim_at else "",
                                                          "imp": "session.jsonl" if n_imp else ""})
        except Exception as ex:
            shutil.rmtree(d, ignore_errors=True); return 500, {"ok": 0, "err": "지시서를 못 썼어요(%s)" % type(ex).__name__, "name": name}
        cmd = "/bin/zsh -l -c %s" % shlex.quote("exec python3 -u %s %s" % (shlex.quote(_RELAY_LAUNCH), shlex.quote(d)))
        from wt_pane import respawn as _rsp
        _rok, _nid, _rwhy = _rsp(TMUX, SOCK, wid, folder, cmd, run=subprocess.run)
        if not _rok:
            shutil.rmtree(d, ignore_errors=True); return 500, {"ok": 0, "err": "다시 띄우기 실패: " + _rwhy[:120], "name": name}
        r["wid"] = _nid or wid
        with _RELAY_LOCK:                                  # 판을 바꾼 바로 그 자물쇠 안에서 적는다 — 틱이 「실행기가 아닌 판」으로 잘못 보지 않게
            lst = [x for x in _relay_load() if x.get("st") in _RELAY_ACT or now - float(x.get("done") or x.get("at") or 0) < _RELAY_KEEP]
            lst.append(r); _relay_save(lst)
    finally: lk.release()
    try: OPLOG.append({"t": now, "m": "RELAY", "p": "codex 이어받기 %s · %s" % (name[:24], why), "c": 200})
    except Exception: pass
    return 200, {"ok": 1, "id": rid, "name": name, "folder": folder, "back_at": r["back_at"]}
def _relay_state(r):
    try: return json.load(open(os.path.join(r.get("dir") or "", "state.json"), encoding="utf-8"))
    except Exception: return {}
def _relay_codex_pid(r):
    """실행기 상태의 codex pid — 살아 있고 **codex 프로세스일 때만**(재사용된 남의 pid 에 신호를 보내지 않게). 아니면 0."""
    s = _relay_state(r)
    try: pid = int(s.get("pid") or 0)
    except Exception: pid = 0
    if s.get("phase") != "run" or pid <= 1: return 0
    try:
        c = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=4).stdout or ""
        return pid if "codex" in c else 0
    except Exception: return 0
def _relay_busy(r): return _relay_codex_pid(r) > 0
def _relay_return(rid, how, prof=""):
    """codex → Claude — 판을 resume-cell.sh <맡길 때 sid> 로 되돌린다(_cell_pin 길 · 계정을 주면 그 계정으로). 인계 글은 _relay_tick 이 넣는다.
    how: manual(시트 「Claude 로」) · cell(셀에서 /claude) · acct(⇄ 계정 바꾸기 · prof 가 그 계정). codex 가 일하는 중이면 그 턴을 끊고 20초 안에.
    ★한 이어받기에 하나씩 — 단추·셀·계정 바꾸기가 겹치면 Claude 를 두 번 다시 띄운다."""
    with _RELAY_LOCK:
        if rid in _RELAY_RET: return 409, {"ok": 0, "err": "이미 돌아오는 중이에요"}
        _RELAY_RET.add(rid)
    try: return _relay_return_in(rid, how, prof)
    finally:
        with _RELAY_LOCK: _RELAY_RET.discard(rid)
_RELAY_RET = set()
def _relay_return_in(rid, how, prof):
    r = _relay_get(rid)
    if not r or r.get("st") != "codex": return 409, {"ok": 0, "err": "codex 가 맡은 셀이 아니에요"}
    if r.get("srv") and _relay_srv() not in ("", r["srv"]):   # tmux 가 다시 떴다 — 창 ID 가 다른 셀일 수 있다(틱이 다시 짝을 찾는다)
        _relay_upd(rid, wait="돌아오지 못함 · tmux 가 다시 떴어요(잠시 뒤 다시)"); return 409, {"ok": 0, "err": "tmux 가 다시 떠 셀을 다시 찾는 중이에요"}
    pn = _relay_pane(r["wid"])
    if not pn and not _relay_gone(r):
        _relay_upd(rid, wait="돌아오지 못함 · 셀을 확인하지 못했어요(다시 눌러 주세요)"); return 409, {"ok": 0, "err": "셀을 확인하지 못했어요 · 잠시 뒤 다시"}
    if not pn:
        _relay_upd(rid, st="gone", done=int(time.time()), msg="창이 없어졌어요"); return 404, {"ok": 0, "err": "창이 없어졌어요"}
    idx, nm, ppid, cwd, sc = pn
    if "codex-relay.py" not in sc:
        _relay_upd(rid, st="back", back_t=int(time.time()), how="other", name=nm); return 200, {"ok": 1, "already": 1}
    if _relay_busy(r):                                    # 사람이 돌아오기를 골랐다 — codex 가 하던 턴을 끊는다(실행기가 끊긴 턴으로 적고 쉼으로)
        pid = _relay_codex_pid(r)
        try:
            if pid: os.kill(pid, 2)          # SIGINT — 실행기가 그 턴만 끊고 쉼으로 돌아간다(이 파일은 signal 을 가져오지 않는다)
        except Exception: pass
        for _i in range(40):
            if not _relay_busy(r): break
            time.sleep(0.5)
        if _relay_busy(r):
            _relay_upd(rid, wait="돌아오지 못함 · codex 턴을 끊지 못했어요(다시 눌러 주세요)")   # 「돌아오는 중」으로 남겨 두지 않는다
            return 202, {"ok": 0, "wait": 1, "err": "codex 턴을 끊지 못했어요 · 잠시 뒤 다시"}
    p = prof or _map_pins().get(nm) or "default"
    code, res = _cell_pin(idx, p, True, wid=r["wid"], expect=nm, draft=True)      # 판이 codex 화면이라 Claude 입력줄이 없다
    if code == 200 and res.get("ok"):
        _relay_upd(rid, st="back", back_t=int(time.time()), how=how, name=nm, back_prof=p if p != "default" else "", wait="Claude 가 다시 뜨는 중",
                   **({"wid": res["id"]} if str(res.get("id") or "").startswith("@") else {}))   # 창을 바꿔 끼웠으면 새 ID(12)
        try: OPLOG.append({"t": int(time.time()), "m": "RELAY", "p": "Claude 로 돌아옴 %s · %s" % (nm[:24], how), "c": 200})
        except Exception: pass
        return 200, {"ok": 1}
    e_ = str(res.get("err") or res.get("note") or "돌아오지 못했어요")[:140]
    _relay_upd(rid, msg=e_, wait="돌아오지 못함 · " + e_)
    return (code if code != 200 else 409), dict(res, ok=0)
def _relay_events(r):
    out = []
    try:
        with open(os.path.join(r.get("dir") or "", "events.jsonl"), encoding="utf-8") as f:
            for ln in f:
                try: o = json.loads(ln)
                except Exception: continue
                if isinstance(o, dict): out.append(o)
    except Exception: pass
    return out
def _relay_summary(r):
    """인계 요약(summary.md) → 경로. codex 에게 간 말 · 턴마다 명령 수·실패·바꾼 파일·마지막 답 · 기준점 대비 바뀐 파일(git diff --stat)."""
    turns = []; cur = None
    for o in _relay_events(r):
        t = o.get("type")
        if t == "relay.turn":
            cur = {"n": o.get("n"), "t0": o.get("t") or 0, "t1": 0, "input": str(o.get("input") or ""), "auto": bool(o.get("auto", not o.get("resume"))), "cmds": 0, "bad": [], "files": [], "last": "", "err": "", "rc": None}
            turns.append(cur); continue
        if cur is None: continue
        if t == "relay.end": cur["t1"] = o.get("t") or 0; cur["rc"] = o.get("rc")
        elif t in ("turn.failed", "error"):
            e = o.get("error") if isinstance(o.get("error"), dict) else {}
            cur["err"] = str(e.get("message") or o.get("message") or "")[:300]
        elif t == "item.completed" and isinstance(o.get("item"), dict):
            it = o["item"]; k = it.get("type")
            if k == "agent_message": cur["last"] = str(it.get("text") or "")
            elif k == "command_execution":
                cur["cmds"] += 1
                if it.get("exit_code") not in (0, None): cur["bad"].append(str(it.get("command") or "")[:160])
            elif k == "file_change":
                for ch in (it.get("changes") or []):
                    if isinstance(ch, dict) and ch.get("path") and ch["path"] not in cur["files"]: cur["files"].append(str(ch["path"]))
    st = _relay_state(r); g = r.get("git") or {}
    end = float(r.get("back_t") or time.time())
    L = ["# codex 이어받기 인계 — %s" % r["name"], "",
         "- 맡은 때: %s ~ %s (%d분)" % (_relay_hm(r["at"]), _relay_hm(end), max(0, int((end - float(r["at"])) / 60))),
         "- 까닭: Claude 한도%s · 돌아온 길: %s" % ((" (" + r["lim"] + ")") if r.get("lim") else "", {"manual": "허브에서 「Claude 로」", "cell": "셀에서 /claude", "acct": "계정 바꾸기(%s)" % (r.get("back_prof") or ""), "other": "셀 재시작·재부팅"}.get(r.get("how") or "", r.get("how") or "")),
         "- 작업 폴더: %s" % r["folder"],
         "- codex: %s · %s · 세션 %s" % (r.get("model") or "기본", r.get("effort") or "기본", (st.get("thread") or "없음")),
         "- codex 사건 원문(명령·출력): %s" % os.path.join(r["dir"], "events.jsonl"),
         "- codex 에게 준 지시서: %s" % os.path.join(r["dir"], "handoff-imp.md" if st.get("imported") else "handoff.md")]
    if st.get("imported"): L.append("- 대화 옮기기: 됨 — codex 가 이 셀 Claude 대화(가린 사본)를 세션 %s 로 가져와 이어 썼음" % str(st["imported"])[:36])
    elif st.get("imp_err"): L.append("- 대화 옮기기: 안 됨(%s) — 요약 지시서로 시작" % str(st["imp_err"])[:120])
    if st.get("limit"): L.append("- ⚠️ codex 도 한도에 걸렸음: %s" % st["limit"][:200])
    if not turns: L += ["", "codex 가 한 일이 없습니다(턴 기록 없음)."]
    for x in turns:
        L += ["", "## 턴 %s · %s~%s · 명령 %d개%s · 바꾼 파일 %d개%s" % (x["n"], _relay_hm(x["t0"], False), _relay_hm(x["t1"], False) if x["t1"] else "끊김", x["cmds"],
                                                                (" (실패 %d)" % len(x["bad"])) if x["bad"] else "", len(x["files"]), "" if x["t1"] and x["rc"] in (0, None) else " · ⚠️ 끝나지 않았거나 실패")]
        L.append("- 받은 말: " + ("지시서(자동)" if x["auto"] else x["input"][:600].replace("\n", " ⏎ ")))
        if x["files"]: L.append("- codex 가 고친 파일: " + ", ".join(x["files"][:40]))
        if x["bad"]: L.append("- 실패한 명령: " + " · ".join("`%s`" % b.replace("`", "'") for b in x["bad"][:6]))
        if x["err"]: L.append("- 오류: " + x["err"])
        if x["last"]: L += ["- codex 의 마지막 답:", "", x["last"][:4000]]
    L += ["", "## 바뀐 파일 — 맡기기 직전과 비교"]
    if g.get("git"):
        try:
            r1 = subprocess.run([g.get("gb") or "git", "-C", g["top"], "diff", "--stat", g["base"]], capture_output=True, text=True, timeout=30)
            ds = [l for l in (r1.stdout or "").splitlines() if l.strip()][-60:]
            r2 = subprocess.run([g.get("gb") or "git", "-C", g["top"], "ls-files", "--others", "--exclude-standard"], capture_output=True, text=True, timeout=30)
            new = [l for l in (r2.stdout or "").splitlines() if l and l not in set(g.get("untracked") or [])][:100]
        except Exception: ds, new = [], []
        L.append("- 기준점: `git -C %s diff %s` (맡기기 직전 작업 사본 그대로 · 커밋 안 한 Claude 변경 포함)" % (g["top"], g["base"][:12]))
        L += (["```"] + ds + ["```"]) if ds else ["- 추적 중인 파일 변경 없음"]
        if new: L += ["- 새로 생긴 파일(추적 안 됨):"] + ["  - " + x for x in new]
        uh = g.get("uh") or {}
        if uh:                                                   # 맡기기 전부터 있던 추적 안 된 파일 — git diff 에 안 잡힌다
            now_h = _relay_hashes(g["top"], list(uh.keys()))
            ch_ = [("지움" if k not in now_h else "고침") + " " + k for k, v in uh.items() if v != "big" and now_h.get(k) != v]
            if ch_: L += ["- 맡기기 전부터 있던 추적 안 된 파일 중 바뀐 것:"] + ["  - " + x for x in ch_[:100]]
    else:
        new = []
        try:
            t0 = float(r["at"])
            for root, dirs, files in os.walk(r["folder"]):
                dirs[:] = [x for x in dirs if x not in (".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build")]
                for fn in files:
                    fp = os.path.join(root, fn)
                    try:
                        if os.path.getmtime(fp) > t0: new.append(os.path.relpath(fp, r["folder"]))
                    except Exception: pass
                if len(new) > 200: break
        except Exception: pass
        L += (["- git 이 아니라 맡긴 뒤 고친 파일을 적습니다:"] + ["  - " + x for x in new[:200]]) if new else ["- 맡긴 뒤 고친 파일 없음"]
    p = os.path.join(r["dir"], "summary.md")
    with open(p, "w", encoding="utf-8") as f: f.write("\n".join(L) + "\n")
    return p
def _relay_back_msg(r, sp):
    g = r.get("git") or {}
    why = {"manual": "허브에서 「Claude 로」를 눌러", "cell": "셀에서 /claude 를 쳐", "acct": "%s 계정으로 바꿔" % (r.get("back_prof") or "다른"), "other": "셀이 다시 떠"}.get(r.get("how") or "", "Claude 가 돌아와")
    diff = (" 바뀐 내용은 git -C %s diff %s 로 보세요(맡기기 직전 작업 사본이 기준)." % (g["top"], g["base"][:12])) if g.get("git") else ""
    return ("[codex → Claude 인계] %s 다시 맡습니다. %s~%s 동안 codex(%s · %s)가 이 셀 일을 이어서 했습니다. 먼저 %s 를 읽고 codex 가 한 일과 바꾼 파일을 검토하세요.%s"
            " 틀린 것은 바로잡고, 원래 하던 일을 이어서 하세요. codex 는 커밋·배포를 하지 않았습니다."
            % (why, _relay_hm(r["at"]), _relay_hm(r.get("back_t") or time.time()), r.get("model") or "codex", r.get("effort") or "", sp, diff))
# ★지금 떠 있는 한도 화면만 — 「You've hit your … limit」 같은 글은 다시 뜬 Claude 가 **옛 대화**로 다시 그려 화면에 남아 있다(맡기기 직전 마지막 글이 그것이다).
#   그 글로 막으면 멀쩡한 Claude 에 인계 글을 영영 못 넣는다 — 기다리는 막대(continuing automatically · esc or type to cancel)와 주간 선택창만 본다.
_RELAY_LIMTXT = re.compile(r"continuing automatically|esc or type to cancel", re.I)
_RELAY_HB_WAIT = 120                  # 보낸 인계 글이 셀 기록에 안 보이면 다시 넣기까지 기다리는 시간(초) — 두 번까지
_RELAY_HB = {}                        # 이어받기 → 인계 글을 보낸 기록 {t, p(셀 기록 파일), off, n} — 레지스트리 저장이 실패해도 두 번 보내지 않게
def _relay_hb_seen(hb, tok):
    ""
    p, off = (hb or {}).get("p") or "", int((hb or {}).get("off") or 0)
    if not p: return False
    try:
        with open(p, "rb") as f:
            f.seek(off); buf = f.read(8000000)
    except Exception: return False
    tk = tok.encode("utf-8")
    return any(tk in ln and (b'"user"' in ln or b'"enqueue"' in ln or b'"queued_command"' in ln) for ln in buf.split(b"\n"))
def _relay_handback(r):
    """Claude 가 돌아온 셀에 인계 글을 넣는다 → (상태, 글). 상태: done(넣었고 셀 기록에서 확인) · wait(기다림) · defer(계정이 아직 한도 — 시간 상한을 미룸) ·
    gone(창 없음) · fail(다른 대화로 떴음 · 두 번 넣어도 기록에 안 보임).
    넣는 조건: 판이 맡길 때의 대화(sid)로 뜬 Claude · 입력줄이 2초 사이 두 번 다 준비 · resume-cell 의 effort 넣기 끝 · 여러 셀 바꾸기 진행 중 아님 ·
    한도 막대·주간 선택창 아님 · 그 계정 사용량에 100%·초기화 전 통이 없음. 보낸 뒤엔 셀 기록에 올랐는지 본다(tmux 가 실패해도 200 이 온다)."""
    if _BULK_LOCK.locked(): return "wait", "다른 바꾸기가 끝나길 기다림"
    pn = _relay_pane(r["wid"])
    if not pn: return ("gone", "창이 없어졌어요") if _relay_gone(r) else ("wait", "셀을 확인하지 못함")
    idx, nm, ppid, cwd, sc = pn
    if "codex-relay.py" in sc: return "wait", "아직 codex 판"
    tok = os.path.join(r["dir"], "summary.md")
    if r.get("sid") and r["sid"] not in sc:                  # 맡길 때의 대화가 아닌 판(새 대화로 떴다 · 남의 셀) — 인계 글을 넣지 않는다(4번)
        return "fail", "Claude 가 다른 대화로 떠 인계 글을 넣지 않았어요 · 요약: %s" % tok
    hb = _RELAY_HB.get(r["id"]) or ({"t": r.get("hb_t"), "p": r.get("hb_p"), "off": r.get("hb_off"), "n": r.get("hb_n")} if r.get("hb_t") else None)
    if hb:
        if _relay_hb_seen(hb, tok): return "done", tok
        if time.time() - float(hb.get("t") or 0) < _RELAY_HB_WAIT: return "wait", "인계 글이 기록에 오르길 기다림"
        if int(hb.get("n") or 0) >= 2: return "fail", "인계 글이 셀 기록에 안 보여요(두 번 넣음) · 요약: %s" % tok
    up = time.time() - float(r.get("back_t") or 0)
    if up < _BULK_SETTLE: return "wait", "Claude 가 다시 뜨는 중"           # 다시 띄운 직후엔 화면을 믿지 않는다(셸이 먼저 떠 있다)
    b = _bulk_boot_busy(r["wid"])
    if b or (b is None and up < _BULK_BOOT_MAX): return "wait", "Claude 가 다시 뜨는 중"   # resume-cell 이 effort 를 넣는 중(못 재면 상한까지 · _bulk_follow 와 같은 규칙)
    try:
        tail = "\n".join([l for l in (subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", r["wid"]], capture_output=True, text=True, timeout=4).stdout or "").splitlines() if l.strip()][-6:])
    except Exception: tail = ""
    if _resv_modal(r["wid"]) or _RELAY_LIMTXT.search(tail): return "wait", "Claude 가 아직 한도 화면"   # 화면 글은 옛 대화 인용일 수 있다 — 시간 상한은 그대로 센다
    full = _relay_full_until(_map_pins().get(nm) or _prof_active_label() or r.get("prof") or "")
    if full: return "defer", "Claude 가 아직 한도(%s 풀림)" % _relay_hm(full)   # 지금 넣으면 한도 오류로 그 글만 써 버린다
    for k in range(2):
        if _bulk_screen(r["wid"]) != "ready": return "wait", "Claude 입력줄 기다림"
        if k == 0: time.sleep(2.0)
    sp = _relay_summary(r)
    rec = ""
    try: rec = _bulk_rec(r["wid"], nm) or _relay_tx(r.get("sid") or "")
    except Exception: rec = ""
    try: off = os.path.getsize(rec) if rec else 0
    except Exception: off = 0
    hb = {"t": time.time(), "p": rec, "off": off, "n": int((hb or {}).get("n") or 0) + 1}
    _RELAY_HB[r["id"]] = hb
    try: _relay_upd(r["id"], hb_t=hb["t"], hb_p=rec, hb_off=off, hb_n=hb["n"])
    except Exception: pass
    try: code, _b = _say_to(r["wid"], nm, _relay_back_msg(r, sp), strict=True)
    except Exception: code, _b = 500, b""
    if code != 200 and b'"unsure": 1' not in (_b or b""):
        _RELAY_HB.pop(r["id"], None)
        try: _relay_upd(r["id"], hb_t=0, hb_n=hb["n"] - 1)
        except Exception: pass
        return "wait", "인계 글을 넣지 못함(%s) · 다시 시도" % code
    if not rec: return "done", sp                              # 셀 기록을 못 찾았다 — 확인할 길이 없어 넣은 것으로 친다(두 번 넣지 않는다)
    for _i in range(12):                                       # 6초까지 셀 기록에 오르는지 본다(보통 바로 오른다)
        if _relay_hb_seen(hb, tok): return "done", sp
        time.sleep(0.5)
    return "wait", "인계 글이 기록에 오르길 기다림"
_RELAY_REMAP_S = 600                   # tmux 가 다시 뜬 뒤 그 셀을 찾는 상한(초) — 복원이 창을 다 만들고 하나씩 띄운다(부팅 직후엔 몇 분)
def _relay_remap(r):
    ""
    try:
        o = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-s", "-t", SESS, "-F", "#{window_id}\t#{window_name}\t#{pane_start_command}"],
                           capture_output=True, text=True, timeout=4)
    except Exception: return None
    if o.returncode != 0: return None
    c = [f for f in (l.split("\t", 2) for l in (o.stdout or "").splitlines()) if len(f) == 3 and f[1] == r.get("name")]
    if not c or (len(c) == 1 and not c[0][2].strip()): return None
    if len(c) != 1: return ""
    sc = c[0][2]
    return c[0][0] if ((r.get("dir") and r["dir"] in sc) or (r.get("sid") and r["sid"] in sc)) else ""
def _relay_tick():
    """12초마다(_scheduler) — 맡긴 셀마다: ⓪tmux 가 다시 떴으면 새 창 ID 를 찾는다(못 찾으면 그만) · 이름이 바뀌었으면 따라간다
    ①판이 실행기가 아니면(다른 길로 Claude 가 돌아옴) 인계 대기로 ②셀에서 /claude 를 쳤으면 되돌리기 ③돌아왔으면 인계 글."""
    with _RELAY_LOCK: act = [dict(x) for x in _relay_load() if x.get("st") in _RELAY_ACT]
    if not act: return
    srv = _relay_srv()
    for r in act:
        try:
            now = int(time.time())
            if srv and r.get("srv") and r["srv"] != srv:
                w2 = _relay_remap(r)
                if w2 is None and now - int(r.get("lost") or now) < _RELAY_REMAP_S:
                    _relay_upd(r["id"], lost=int(r.get("lost") or now), wait="tmux 가 다시 떠 셀을 찾는 중"); continue
                if not w2:
                    _relay_upd(r["id"], st="gone", done=now, msg="tmux 가 다시 떠 그 셀을 못 찾았어요 · 요약: %s" % os.path.join(r["dir"], "summary.md"))
                    try: _relay_summary(r)
                    except Exception: pass
                    continue
                _relay_upd(r["id"], wid=w2, srv=srv, lost=0, wait=""); r.update(wid=w2, srv=srv)
            elif srv and not r.get("srv"):
                _relay_upd(r["id"], srv=srv); r["srv"] = srv
            pn = _relay_pane(r["wid"])
            if not pn and not _relay_gone(r): continue
            if not pn:
                _relay_upd(r["id"], st="gone", done=now, msg="창이 없어졌어요 · 요약: %s" % os.path.join(r["dir"], "summary.md"))
                try: _relay_summary(r)                           # 다른 끝(못 찾음 · 실패)과 같게 — codex 가 한 일을 볼 길을 남긴다
                except Exception: pass
                continue
            if pn[1] != r.get("name"):                           # 같은 tmux 서버의 같은 창 — 사람이 이름을 바꿨다
                _relay_upd(r["id"], name=pn[1]); r["name"] = pn[1]
            if r["st"] == "codex":
                if "codex-relay.py" not in pn[4]:
                    _relay_upd(r["id"], st="back", back_t=now, how="other"); r.update(st="back", back_t=now, how="other")
                else:
                    if not os.path.exists(os.path.join(r.get("dir") or "", "want-back")): continue   # 돌아오기는 사람이 고른다 — 한도가 풀려도 저절로 안 돌아온다
                    code, _res = _relay_return(r["id"], "cell")
                    if code != 200: continue
                    r = _relay_get(r["id"]) or r
            if r.get("st") == "back":
                st_, info = _relay_handback(r)
                if st_ == "done":
                    _relay_upd(r["id"], st="done", done=now, msg="인계 글 넣음", summary=info, wait=""); _RELAY_HB.pop(r["id"], None)
                elif st_ == "gone": _relay_upd(r["id"], st="gone", done=now, msg=info); _RELAY_HB.pop(r["id"], None)
                elif st_ == "fail":
                    _relay_upd(r["id"], st="fail", done=now, msg=info); _RELAY_HB.pop(r["id"], None)
                    try: _relay_summary(r)
                    except Exception: pass
                elif st_ == "defer": _relay_upd(r["id"], wait=info, back_t=now)   # 계정이 한도인 동안은 시간 상한을 세지 않는다(풀리는 시각까지만 이어진다)
                elif now - float(r.get("back_t") or now) > _RELAY_HAND_MAX:
                    _relay_upd(r["id"], st="fail", done=now, msg="인계 글을 넣지 못했어요(%s) · 요약: %s" % (info, os.path.join(r["dir"], "summary.md")))
                    _RELAY_HB.pop(r["id"], None)
                    try: _relay_summary(r)
                    except Exception: pass
                else: _relay_upd(r["id"], wait=info)
        except Exception: pass
def _relay_list():
    """허브에 보일 이어받기 — 진행 중 + 하루 안에 끝난 것 · codex 가 맡은 셀은 실행기 상태(일하는 중·턴 수·codex 한도)를 붙인다."""
    now = time.time()
    with _RELAY_LOCK: lst = _relay_load()
    out = []
    for x in lst:
        if not (x.get("st") in _RELAY_ACT or now - float(x.get("done") or x.get("at") or 0) < _RELAY_KEEP): continue
        e = {k: x.get(k) for k in ("id", "name", "wid", "srv", "st", "at", "back_at", "back_t", "done", "effort", "model", "msg", "wait", "how", "lim")}
        e["folder"] = (x.get("folder") or "").replace(HOME, "~", 1)
        if x.get("st") == "codex":
            s = _relay_state(x); e["turn"] = int(s.get("turn") or 0); e["busy"] = 1 if _relay_busy(x) else 0; e["climit"] = 1 if s.get("limit") else 0
            try: e["acct"] = _map_pins().get(x["name"]) or _prof_active_label() or ""   # 「Claude 로」를 누르면 돌아올 계정(지금 그 셀 핀)
            except Exception: e["acct"] = ""
            e["full"] = _relay_full_until(e["acct"])                                    # 그 계정에 아직 100% 인 통이 있으면 풀리는 시각(0 = 안 찼거나 모름)
        out.append(e)
    return out[-40:]
