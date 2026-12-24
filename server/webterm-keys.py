#!/usr/bin/env python3
import os, re, json, time, threading, subprocess, urllib.parse, hmac, shlex, socket, shutil, collections, glob
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sys as _sys_b
_sys_b.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wt_base import (PORT, STATIC, TMUX, SOCK, SESS, AGENT, MACHINE, FONTFILE, CLAUDE, GIT, UID, HOME,
                     JOBS, LAYOUT_F, AGENT_STATE_F, _PROJDIR, _ANSI, OPLOG, ALLOWED_ORIGINS, COOKIE_NAME, _cookie_from, _put_file)
from wt_sid import (_sids_in_use, _tail_text, _win_sid_from_cmd, _resolve_win_sid, _best_win_sid, _sid_kind, _sid_headless, _pane_start_ts, _follow_continued, _agent_state_load, _sid_for_win)
from wt_record import (_cell_record, _rec_wait, _newest_in_dir, _cell_says)
from wt_tmux import (tmux)
from wt_cell import (_cell_claude_start, _cell_sid, _PROF_DIR, _relay_load, _tgt_lock, _win_ident, _RL_FOLLOW, _worknote)
from wt_acct import (MAP_LOCK, _PROF_LINKS, _prof_console, _acct_add_cancel, _acct_add_code, _acct_add_start, _acct_cache, _acct_plan, _acct_remove, _acct_switch, _arch_load, _arch_lock, _arch_save, _archived_labels, _auth_status_for, _bulk_live, _cell_pin, _list_profiles, _prof_active_label, _prof_config_dir, _prof_dir, _prof_login_info, _prof_meta, _prof_meta_path, _profile_email, _profile_org, _profile_org_name, _removed_load, _respawn_safety)
from wt_credit import _credit_drop, _credit_info, _credit_login_code, _credit_login_start, _credit_set
from wt_usage import (_usage, _usage_all, _usage_relogin_mark, _sampler_kick)
from wt_bulk import (_bulk_acct, _bulk_acct_ok, _bulk_boot_busy, _bulk_drafts, _EFFORT_LV, _limit_buckets, _pick_do, _pick_nav, _pick_submit, _relay_get, _relay_held, _relay_list, _relay_return, _relay_tick, _relay_upd, _resv_armed, _resv_cancel, _resv_list, _resv_load, _RESV_LOCK, _resv_save, _resv_tick, _rl_pick_wait, _rl_when)
from wt_media import (_file_diag, _file_serve, _fileroot, _fix_fname, _loc_blocked, _loc_blocked_real, _subpath, _tcc_guarded, _tmux_proxy, froot_add, froot_del, froots_list, tcc_ask, tcc_fda_open, tcc_status)
from wt_say import (_copy_mode_off, _draft_block, _drafts_of, _ib_json, _ib_suggest, _input_box, _input_mode, _rl_modal, _say_long, _say_to, _TRUST_BLOCK, _trust_exit_armed, _unqueue, _WIN_MOVED, _win_name_ok)
from wt_models import (_cell_models, _cm_forget, _CM_CACHE)
from wt_browser import (_eb_act, _eb_cell_space, _eb_shot, _eb_take)
from wt_imgfetch import (_img_fetch)
from wt_ai import (_LA, _ai_flow, _ai_list, _ai_post, _la_load, _la_post, _la_tick)
from wt_ac import (_ac_cells_view, _ac_fast, _ac_load, _AC_LOCK, _ac_now, _AC_OFF, _ac_over_view, _ac_save, _ac_set, _ac_tick, _ac_view)

# --- 🩺 운영 가시성: 시작시각·ops 링버퍼·포트체크·로그 캡 ---
_START_TS = int(time.time())
def _port_open(p):
    try:
        s = socket.create_connection(("127.0.0.1", int(p)), timeout=0.6); s.close(); return True
    except Exception: return False
LOG_GLOBS = [os.path.join(HOME, "Library/Logs/kkc-code/webhub.log"), os.path.join(HOME, "Library/Logs/kkc-code/webterm.log"), os.path.join(HOME, "Library/Logs/webterm*.log")]
LOG_CAP   = 5 * 1024 * 1024                          # 로그 5MB 넘으면 비움(launchd StandardOutPath=O_APPEND → 다음 쓰기 0부터). 디스크 풀 → atomic write 실패 방지
def _rotate_logs():
    for g in LOG_GLOBS:
        for f in glob.glob(g):
            try:
                if os.path.getsize(f) > LOG_CAP: open(f, "w").close()
            except Exception: pass
_HEALTH_C = {"t": 0.0, "d": None}
def _health():
    ""
    now = time.time()
    if _HEALTH_C["d"] is not None and now - _HEALTH_C["t"] < 10:
        return dict(_HEALTH_C["d"], ts=int(now), up=int(now) - _START_TS)
    h = _health_calc(); _HEALTH_C["d"] = h; _HEALTH_C["t"] = now
    return h
_DC_C = {"t": 0.0, "d": None}; _DC_LOCK = threading.Lock()
def _deploy_cert():
    ""
    dc = os.path.join(HOME, ".kkc-code", "deploy-cert.py")
    if not os.path.isfile(dc): return {"ok": False, "absent": True, "err": "deploy-cert.py 없음"}
    if not _DC_LOCK.acquire(timeout=20): return {"ok": False, "err": "대조가 밀려 있음"}
    try:
        now = time.time()
        if _DC_C["d"] is not None and now - _DC_C["t"] < 10: return _DC_C["d"]
        try:
            r = subprocess.run([_sys_b.executable, dc, "check", "--json"], capture_output=True, text=True, timeout=15)
            b = json.loads(r.stdout or "null")
            if not isinstance(b, dict): raise ValueError("rc=%d %s" % (r.returncode, (r.stderr or "")[-160:]))
            b["ok"] = True
        except Exception as e:
            b = {"ok": False, "err": str(e)[:200]}
        if b.get("ok"): _DC_C["d"] = b; _DC_C["t"] = time.time()
        return b
    finally:
        _DC_LOCK.release()
_CH_C = {"t": 0.0, "d": None}; _CH_LOCK = threading.Lock()
_HO_DIR = os.path.join(HOME, ".claude", "tf", "all")
_HO_F = os.path.join(_HO_DIR, "msgs.jsonl")
_HO_LOCK = threading.Lock(); _HO_C = {"t": 0, "d": None}
def _ho_s(v, n):
    """문자열만 · 대리 문자(이모지 반쪽 등)는 바꿔 읽음 · 길이 제한."""
    if not isinstance(v, str): return ""
    return v.encode("utf-8", "replace").decode("utf-8", "replace")[:n]
def _ho_ws():
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display-message", "-p", "#{start_time}"], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception: return ""
def _handoff_note(frm, to, wid, txt):
    ""
    if "cell-send 로 보냄" not in (txt or ""): return
    txt = re.sub(r"\n\([^\n]*cell-send 로 보냄[^\n]*\)\s*$", "", txt or "")
    hm = re.match(r"^\s*\[([^\]\n→]*?)\s*(?:→|->)\s*([^\]\n]+)\]\s*", txt)
    body = txt[hm.end():] if hm else txt
    first = next((l.strip() for l in body.split("\n") if l.strip()), "")
    marks = list(re.finditer(r"답\s*(?:이\s*)?필요(\s*여부)?\s*[:：]?\s*(없|X|x|아님|불필요|안\s*함|하지\s*않|치\s*않|있음|O|o)?", txt))
    lm = marks[-1] if marks else None   # 훅과 같은 규칙 — 마지막 표지 · 「여부」만이면 0 · 「여부: 있음」이면 1
    need = 1 if (lm and ((re.fullmatch(r"있음|O|o", lm.group(2)) is not None) if lm.group(2) else not lm.group(1))) else 0
    tfm = re.search(r"#T[0-9]{4}-[0-9]+", txt)
    rec = {"t": round(time.time(), 3), "from": _ho_s(frm, 40) or "?", "fw": "", "to": _ho_s(to, 40), "tw": wid or "", "ws": _ho_ws() if wid else "", "head": _ho_s(first, 80),
           "need": need, "tf": tfm.group(0) if tfm else "", "m": "far", "via": "spool", "sub": 0}
    os.makedirs(_HO_DIR, exist_ok=True)
    pre = ""
    try:
        with open(_HO_F, "rb") as f:
            f.seek(0, 2)
            if f.tell() > 0: f.seek(-1, 2); pre = "" if f.read(1) == b"\n" else "\n"
    except Exception: pass
    with open(_HO_F, "a", encoding="utf-8") as f: f.write(pre + json.dumps(rec, ensure_ascii=False) + "\n")
def _ho_rows(since):
    ""
    for _try in range(3):
        fps = sorted(glob.glob(os.path.join(_HO_DIR, "msgs*.jsonl")))
        datas = []
        for fp in fps:
            try:
                if os.path.getmtime(fp) < since: continue
                with open(fp, "rb") as f: datas.append(f.read())
            except Exception: continue
        if sorted(glob.glob(os.path.join(_HO_DIR, "msgs*.jsonl"))) == fps: break
    rows = []
    for data in datas:
        for raw in data.split(b"\n"):
            try: o = json.loads(raw.decode("utf-8", "replace"))
            except Exception: continue
            if not isinstance(o, dict) or isinstance(o.get("t"), bool) or not isinstance(o.get("t"), (int, float)) or not (since <= o["t"] < 1e11): continue
            r = {"t": o["t"], "from": _ho_s(o.get("from"), 40), "to": _ho_s(o.get("to"), 40), "fw": _ho_s(o.get("fw"), 12), "tw": _ho_s(o.get("tw"), 12),
                 "ws": _ho_s(o.get("ws"), 16), "head": _ho_s(o.get("head"), 80), "need": 1 if o.get("need") == 1 else 0, "tf": _ho_s(o.get("tf"), 16), "m": _ho_s(o.get("m"), 8)}
            if r["from"] and r["to"]: rows.append(r)
    rows.sort(key=lambda o: o["t"])
    return rows
def _ho_tf():
    """tf 번호 → (팀, 마지막 상태 칸들) · 두 팀에 같은 번호가 있으면 None(상태를 안 붙인다)."""
    out = {}
    for tp in glob.glob(os.path.join(HOME, ".claude", "tf", "*", "tasks.jsonl")):
        team = os.path.basename(os.path.dirname(tp)); seen = {}
        try:
            with open(tp, "rb") as f: data = f.read()
        except Exception: continue
        for raw in data.split(b"\n"):
            try: o = json.loads(raw.decode("utf-8", "replace"))
            except Exception: continue
            if isinstance(o, dict) and isinstance(o.get("id"), str) and o["id"]: seen.setdefault(o["id"], {}).update({k: v for k, v in o.items() if v not in (None, "")})
        for k, v in seen.items(): out[k] = None if k in out else (team, v)
    return out
def _ho_judge(rows, now):
    """원본 순서로 답 판정 → 판정한 줄 목록(묶기 전)."""
    by_pair = {}
    for k, r in enumerate(rows): by_pair.setdefault((r["from"], r["to"]), []).append(k)
    by_id = {}
    for k, r in enumerate(rows):
        if r["fw"] and r["tw"] and r["ws"]: by_id.setdefault((r["m"], r["ws"], r["fw"], r["tw"]), []).append(k)
    out = []
    for k, o in enumerate(rows):
        st, at = ("알림" if not o["need"] else "답 없음"), 0
        if o["m"] == "far": st = "다른 기계" if o["need"] else "알림"
        elif o["need"]:
            idk = (o["m"], o["ws"], o["tw"], o["fw"]) if (o["fw"] and o["tw"] and o["ws"]) else None
            cand = sorted(set(by_id.get(idk, []) + by_pair.get((o["to"], o["from"]), [])))
            for c in cand:
                if c <= k or rows[c]["t"] <= o["t"]: continue
                r = rows[c]
                if r["m"] != o["m"]: continue
                if idk and r["fw"] and r["tw"] and r["ws"] == o["ws"]:
                    ok = (r["fw"] == o["tw"] and r["tw"] == o["fw"])
                else: ok = (r["from"] == o["to"] and r["to"] == o["from"])
                if ok: st, at = "답 받음", r["t"]; break
            if st == "답 없음" and now - o["t"] < 600: st = "기다리는 중"
        out.append(dict(o, st=st, at=at))
    return out
def _handoff_calc(now, days=3, cap=80):
    since = now - days * 86400
    J = _ho_judge(_ho_rows(since), now); tfs = _ho_tf()
    try: cur = _ho_ws()
    except Exception: cur = ""
    items = []
    for o in J:
        key = (o["m"], o["from"], o["fw"], o["to"], o["tw"], o["head"], o["need"], o["tf"], o["st"])
        last = items[-1] if items else None
        if last and last["_k"] == key and o["t"] - last["t"] <= 120:
            last["t"] = int(o["t"]); last["n"] = last.get("n", 1) + 1; continue
        tw = "" if (o["ws"] and cur and o["ws"] != cur) else o["tw"]
        it = {"t": int(o["t"]), "t0": int(o["t"]), "from": o["from"], "to": o["to"], "tw": tw, "m": o["m"], "head": o["head"],
              "need": o["need"], "tf": o["tf"], "st": o["st"], "at": int(o["at"]), "_k": key}
        tf = tfs.get(o["tf"]) if o["tf"] and o["m"] != "far" else None   # 다른 기계 글에 이 기계의 같은 번호 상태를 붙이지 않는다
        if tf and tf[1].get("state"):
            it["st"] = "끝" if tf[1]["state"] == "끝" else str(tf[1]["state"])[:10]
            if tf[1].get("total"): it["done"], it["total"] = tf[1].get("done") or 0, tf[1].get("total")
        items.append(it)
    for x in items: x.pop("_k", None)
    rank = {"답 없음": 0, "기다리는 중": 1, "질문": 1, "막힘": 1, "보냄": 2, "받음": 2, "하는 중": 2, "검토 대기": 2, "다른 기계": 3, "답 받음": 4, "끝": 5, "알림": 6}
    items.sort(key=lambda x: (rank.get(x["st"], 2), x["t0"] if x["st"] in ("답 없음", "기다리는 중") else -x["t"]))
    keep = [x for x in items if x["st"] in ("답 없음", "기다리는 중")]
    rest = [x for x in items if x["st"] not in ("답 없음", "기다리는 중")]
    shown = keep + rest[:max(0, cap - len(keep))]
    return {"ok": True, "at": int(now), "open": sum(1 for x in items if x["st"] == "답 없음"), "wait": sum(1 for x in items if x["st"] == "기다리는 중"),
            "n": len(items), "shown": len(shown), "items": shown}
def _handoff(now=None):
    """10초 기억 + 한 번에 하나(셀 건강판 _cell_health 와 같은 꼴)."""
    if now is not None: return _handoff_calc(now)
    if not _HO_LOCK.acquire(timeout=20): return {"ok": False, "err": "계산이 밀려 있음"}
    try:
        mt = time.monotonic()
        if _HO_C["d"] is not None and 0 <= mt - _HO_C["t"] < 10: return _HO_C["d"]
        try: d = _handoff_calc(time.time())
        except Exception as e: return {"ok": False, "err": "넘김 계산 실패(%s)" % type(e).__name__}
        _HO_C.update(t=mt, d=d); return d
    finally: _HO_LOCK.release()

def _git_top(d, _memo={}):
    """폴더 → 그 git 저장소의 맨 위(실제 경로 · 없으면 "") — 확실한 답(레포 · 레포 아님)만 60초 기억 · 시간 초과 · 실행 실패는 기억하지 않는다."""
    d = os.path.realpath(str(d or "/")); now = time.monotonic(); hit = _memo.get(d)
    if hit and 0 <= now - hit[0] < 60: return hit[1]
    if not os.path.isdir(d): return ""
    try: r = subprocess.run([GIT, "-C", d, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
    except Exception: return ""
    top = os.path.realpath(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else ""
    if len(_memo) > 500: _memo.clear()
    _memo[d] = (now, top); return top
def _git_secret(p):
    """비밀 꼴 경로(본문을 안 준다) — .env* · *.env · .dev.vars* · 열쇠 · 인증서 · 자격 · id_rsa* · .ssh · .gnupg · .aws 아래 · 이름이나 폴더에 secret."""
    parts = [x.lower() for x in str(p or "").rstrip("/").split("/") if x]
    if not parts: return False
    b = parts[-1]
    if any(x in (".ssh", ".gnupg", ".aws") or "secret" in x for x in parts[:-1]): return True
    return (b.startswith((".env", ".dev.vars", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials")) or b.endswith(".env")
            or b in (".npmrc", ".netrc", ".pypirc", ".htpasswd")
            or b.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".secret", ".mobileprovision", ".ppk")) or "secret" in b)
def _git_repos(win, cwd, maxb=8 << 20):
    ""
    import datetime as _dt
    out = {}
    def add(top, t, n, c=0):
        if not top: return
        o = out.setdefault(top, {"p": top, "t": 0, "n": 0, "cwd": 0})
        o["t"] = max(o["t"], int(t or 0)); o["n"] += n; o["cwd"] = o["cwd"] or c
    ct = _git_top(cwd) if cwd else ""
    if ct: add(ct, 0, 0, 1)
    try: sid = str(_sid_for_win(str(win)) or "")
    except Exception: sid = ""
    _nd = globals().get("_newest_in_dir")
    if sid and _nd:
        try: sid = str(_nd(sid) or sid)
        except Exception: pass
    tx = ""
    if re.fullmatch(r"[0-9A-Za-z-]{8,64}", sid):
        hit = glob.glob(os.path.join(_PROJDIR, "*", sid + ".jsonl")); tx = hit[0] if hit else ""
    data = b""
    if tx:
        try:
            with open(tx, "rb") as f:
                f.seek(0, 2); sz = f.tell(); f.seek(max(0, sz - maxb)); data = f.read()
        except Exception: data = b""
    dirs = {}
    for raw in data.split(b"\n"):
        if b'"tool_use"' not in raw or (b'_path"' not in raw and b'"Bash"' not in raw): continue
        try: o = json.loads(raw.decode("utf-8", "replace"))
        except Exception: continue
        cs = (o.get("message") or {}).get("content") if isinstance(o, dict) and isinstance(o.get("message"), dict) else None
        if not isinstance(cs, list): continue
        try: ts = int(_dt.datetime.fromisoformat(str(o.get("timestamp") or "").replace("Z", "+00:00")).timestamp())
        except Exception: ts = 0
        for c in cs:
            if not isinstance(c, dict) or c.get("type") != "tool_use": continue
            inp = c.get("input") if isinstance(c.get("input"), dict) else {}
            if c.get("name") == "Bash":
                cmd = str(inp.get("command") or "")[:4000]
                ds = [x[0] or x[1] or x[2] for x in re.findall(r"(?:^|[;&|(\n])\s*(?:cd|git\s+-C)\s+(?:\"(~?/[^\"\n]+)\"|'(~?/[^'\n]+)'|(~?/[^\s;&|\"'()]+))", cmd)]   # 명령 자리에서만(echo · grep 글 속은 아님) · 따옴표 경로는 공백 포함
            elif c.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                p = inp.get("file_path") or inp.get("notebook_path") or ""
                ds = [os.path.dirname(p)] if isinstance(p, str) and p.startswith("/") else []
            else: continue
            for dd in ds:
                if dd.startswith("~"): dd = HOME + dd[1:]
                k = dirs.setdefault(dd.rstrip("/") or "/", [0, 0]); k[0] = max(k[0], ts); k[1] += 1
    for d, (t, n) in dirs.items(): add(_git_top(d), t, n)
    return sorted(out.values(), key=lambda o: (-o["cwd"], -o["t"]))[:8]
def _git_run(top, *a, t=10):
    """git 한 번(그 레포 · 경로는 글자 그대로 · 바이트 → 글) → 글 또는 None(실패 · 시간 초과)."""
    try:
        r = subprocess.run([GIT, "--literal-pathspecs", "-C", top] + list(a), capture_output=True, timeout=t)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None
    except Exception: return None
def _git_base(top):
    """견줄 기준 — HEAD, 첫 커밋 전 레포면 빈 트리(스테이징한 새 파일도 보이게)."""
    if _git_run(top, "rev-parse", "--verify", "-q", "HEAD") is not None: return "HEAD"
    return (_git_run(top, "hash-object", "-t", "tree", "/dev/null") or "").strip() or "HEAD"
def _git_files(top, _memo={}):
    """레포의 바뀐 파일 → (브랜치, [{p, x, a, d, sec, bin, big, dir}] 또는 None(git 실패 · 시간 초과 — 「바뀐 것 없음」이 아니다)) ·
    status -z(새 파일 포함 · 이름 바꿈은 옛 이름이 비밀이면 새 이름도 비밀) + numstat -z · 새 파일은 400개 안에서만 줄 수를 셈(512KB 넘으면 big · NUL 이면 bin) ·
    파일을 누를 때마다 다시 돌지 않게 5초 기억(성공만)."""
    now = time.monotonic(); hit = _memo.get(top)
    if hit and 0 <= now - hit[0] < 5: return hit[1], [dict(x) for x in hit[2]]
    branch = (_git_run(top, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    st = _git_run(top, "status", "--porcelain=v1", "-z", "--untracked-files=all", t=15)
    if st is None: return branch, None
    files, order = {}, []
    parts = st.split("\0"); i = 0
    while i < len(parts):
        e = parts[i]; i += 1
        if len(e) < 4: continue
        x, p = e[:2], e[3:]; old = ""
        if x[0] in "RC" and i < len(parts): old = parts[i]; i += 1       # 이름 바꿈 · 복사는 다음 칸이 옛 이름
        if p not in files:
            files[p] = {"p": p, "x": x.strip() or "?", "a": 0, "d": 0}; order.append(p)
            if old and _git_secret(old): files[p]["sec"] = 1
    order = order[:400]
    ns = _git_run(top, "diff", _git_base(top), "--numstat", "-z", "--no-renames", t=15)
    for e in (ns or "").split("\0"):
        f3 = e.split("\t", 2)
        if len(f3) == 3 and f3[2] in files:
            if f3[0] == "-": files[f3[2]]["bin"] = 1
            elif f3[0].isdigit() and f3[1].isdigit(): files[f3[2]]["a"], files[f3[2]]["d"] = int(f3[0]), int(f3[1])
    for p in order:
        o = files[p]
        if _git_secret(p): o["sec"] = 1
        if o.get("sec") or o["x"] != "??": continue
        if p.endswith("/"): o["dir"] = 1; continue                # 추적 안 된 하위 레포 · 빈 폴더 표시
        fp = os.path.join(top, p)
        try:
            if os.path.islink(fp) or not os.path.isfile(fp): continue
            if os.path.getsize(fp) > (512 << 10): o["big"] = 1; continue
            with open(fp, "rb") as f: b = f.read()
            if b"\0" in b: o["bin"] = 1
            elif b"PRIVATE KEY-----" in b: o["sec"] = 1           # 이름이 평범해도 개인 열쇠 본문이면 안 보인다
            else: o["a"] = b.count(b"\n") + (1 if b and not b.endswith(b"\n") else 0)
        except Exception: pass
    res = [files[p] for p in order]
    if ns is None and any(f["x"] != "??" for f in res):
        for f in res: f["nostat"] = 1                             # 줄 수를 못 셈(0 으로 보이지 않게)
    if len(_memo) > 50: _memo.clear()
    _memo[top] = (now, branch, [dict(x) for x in res])
    return branch, res
def _git_file(top, rel, ch, cap=300 << 10):
    """한 파일의 diff → (code, dict) — 바뀐 파일 목록(ch)에 있는 것만 · 레포 밖(절대 · .. · 링크로 밖) 거절 · 비밀 꼴 · 개인 열쇠 본문은 본문 없음 ·
    새 파일은 전부 + 줄 · 머리 줄을 뗀 덩어리에만 300KB 상한 · git 실패는 503(빈 diff 로 말하지 않음)."""
    rel = str(rel or "")
    if not rel or rel.startswith("/") or "\0" in rel or any(x == ".." for x in rel.split("/")): return 400, {"err": "path"}
    o = next((x for x in ch if x.get("p") == rel), None)
    if not o: return 404, {"err": "notchanged"}
    if o.get("sec"): return 200, {"p": rel, "sec": 1}
    if o.get("dir"): return 200, {"p": rel, "dir": 1}
    if o.get("bin") or o.get("big"): return 200, {"p": rel, "bin": o.get("bin", 0), "big": o.get("big", 0)}
    raw = os.path.join(top, rel); fp = os.path.realpath(raw)
    if os.path.exists(raw) and not (fp == top or fp.startswith(top.rstrip("/") + "/")): return 403, {"err": "outside"}
    if o.get("x") == "??":
        if os.path.islink(raw): return 403, {"err": "link"}
        if os.path.isdir(raw): return 200, {"p": rel, "dir": 1}
        try:
            with open(fp, "rb") as f: b = f.read(cap + 1)
        except Exception: return 404, {"err": "read"}
        if b"PRIVATE KEY-----" in b: return 200, {"p": rel, "sec": 1}
        trunc = len(b) > cap; t = b[:cap].decode("utf-8", "replace")
        ls = t.split("\n")
        if ls and ls[-1] == "": ls.pop()
        return 200, {"p": rel, "patch": "@@ -0,0 +1,%d @@\n" % len(ls) + "".join("+" + l + "\n" for l in ls), "trunc": 1 if trunc else 0}
    d = _git_run(top, "diff", _git_base(top), "--no-color", "--no-ext-diff", "--no-renames", "-U3", "--", rel, t=15)
    if d is None: return 503, {"err": "git", "msg": "git 이 응답하지 않았어요(시간 초과 · 잠금) · 잠시 뒤 새로고침"}
    if "PRIVATE KEY-----" in d: return 200, {"p": rel, "sec": 1}
    k = d.find("\n@@ ")
    d = d[k + 1:] if k >= 0 else ("" if not d.startswith("@@") else d)
    trunc = len(d.encode("utf-8")) > cap
    if trunc: d = d.encode("utf-8")[:cap].decode("utf-8", "ignore").rsplit("\n", 1)[0] + "\n"
    return 200, {"p": rel, "patch": d, "trunc": 1 if trunc else 0}
def _git_summary(top, ch):
    ""
    import hashlib as _h
    d = os.path.join(HOME, ".claude", "review"); p = os.path.join(d, _h.sha1(str(top).encode("utf-8")).hexdigest()[:12] + ".json")
    out = {"p": p, "d": None, "newer": 0}
    try: os.makedirs(d, exist_ok=True)
    except Exception: pass
    try:
        import stat as _stm
        st = os.stat(p)
        if not _stm.S_ISREG(st.st_mode) or st.st_size > (256 << 10): return out   # 일반 파일만(FIFO 면 읽다 멈춘다)
        with open(p, "rb") as f: raw = f.read((256 << 10) + 1)                    # 재고 연 사이 커져도 상한까지만
        if len(raw) > (256 << 10): return out
        o = json.loads(raw.decode("utf-8"))
    except Exception: return out
    if not isinstance(o, dict) or not isinstance(o.get("items"), list): return out
    def s(v, n): return v.strip()[:n] if isinstance(v, str) else ""
    items = []
    for it in o["items"]:
        if len(items) >= 20: break   # 빈 제목 · 글 아닌 항목이 자리를 먹지 않게 — 거른 뒤 20개
        if not isinstance(it, dict): continue
        t = s(it.get("title"), 120)
        if not t: continue
        sh = it.get("shots") if isinstance(it.get("shots"), list) else []
        items.append({"title": t, "what": s(it.get("what"), 800), "risk": s(it.get("risk"), 500),
                      "shots": [x.strip()[:1024] for x in sh if isinstance(x, str) and x.strip().startswith(("/", "~"))][:4]})
    if not items: return out
    out["d"] = {"items": items, "at": int(st.st_mtime), "cell": s(o.get("cell"), 60)}
    for f in ch or []:
        try:
            fp = os.path.join(top, str(f.get("p", "")).rstrip("/"))
            if "D" in str(f.get("x", "")) and not os.path.lexists(fp): fp = os.path.dirname(fp)   # 지운 파일은 그 폴더 시각으로(지우면 폴더 시각이 바뀐다)
            if os.lstat(fp).st_mtime > st.st_mtime + 2: out["newer"] = 1; break
        except Exception: pass
    return out


def _cell_health():
    ""
    tool = os.path.join(HOME, ".kkc-code", "cell-health.py")
    if not os.path.isfile(tool): return {"ok": False, "absent": True, "err": "cell-health.py 없음"}
    if not _CH_LOCK.acquire(timeout=20): return {"ok": False, "err": "계산이 밀려 있음"}
    try:
        now = time.time()
        if _CH_C["d"] is not None and now - _CH_C["t"] < 10: return _CH_C["d"]
        try:
            r = subprocess.run([_sys_b.executable, tool, "--json"], capture_output=True, text=True, timeout=20)
            b = json.loads(r.stdout or "null")
            if not isinstance(b, dict): raise ValueError("rc=%d %s" % (r.returncode, (r.stderr or "")[-160:]))
            b["ok"] = b.get("lv") != "none"
            if not b["ok"]: b["err"] = "; ".join(str(n.get("text", "")) for n in (b.get("notes") or []) if isinstance(n, dict))[:200] or "판정 불가"
        except Exception as e:
            b = {"ok": False, "err": str(e)[:200]}
        if b.get("ok"): _CH_C["d"] = b; _CH_C["t"] = time.time()
        return b
    finally:
        _CH_LOCK.release()
_MAC = {"d": None, "th": None, "lk": threading.Lock()}   # 이 맥의 기종(허브 공개판 탭 아이콘 · 이름) — 뒤 스레드로 한 번 잰 값
def _mac_info():
    ""
    if _MAC["d"] is not None:
        return _MAC["d"]
    with _MAC["lk"]:
        if _MAC["th"] is None:
            def run():
                name = ""
                try:
                    r = subprocess.run([os.environ.get("WT_SYSPROF") or "/usr/sbin/system_profiler", "-json", "SPHardwareDataType"],
                                       capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
                    name = str(((json.loads(r.stdout or "{}").get("SPHardwareDataType") or [{}])[0] or {}).get("machine_name") or "").strip()[:40]
                except Exception:
                    name = ""
                n = name.lower()
                kind = ("laptop" if n.startswith("macbook") else "mini" if n == "mac mini" else "imac" if n.startswith("imac")
                        else "studio" if n.startswith("mac studio") else "tower" if n == "mac pro" else "")
                if not kind:
                    try:
                        b = subprocess.run([os.environ.get("WT_PMSET") or "/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True,
                                           timeout=10, stdin=subprocess.DEVNULL).stdout
                        kind = "laptop" if "InternalBattery" in (b or "") else "mac"
                    except Exception:
                        kind = "mac"
                _MAC["d"] = {"kind": kind, "name": name}
            _MAC["th"] = threading.Thread(target=run, daemon=True, name="mac-info")
            _MAC["th"].start()
    return {}


def _health_calc():
    h = {"ok": True, "ts": int(time.time()), "up": int(time.time()) - _START_TS}
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "x"], capture_output=True, text=True, timeout=4)
        h["tmux"] = (r.returncode == 0); h["windows"] = len([l for l in (r.stdout or "").split("\n") if l.strip()]) if r.returncode == 0 else 0
    except Exception: h["tmux"] = False; h["windows"] = 0
    h["ttyd"] = _ttyd_up()
    try:
        h["authOff"] = bool(STATIC) and (not WT_AUTH or WT_NOAUTH); h["authKeyLen"] = len(AUTH_SECRET); h["xauthKeyLen"] = len(XAUTH_SECRET)
        if h["authOff"] or (WT_AUTH and not WT_NOAUTH and len(AUTH_SECRET) < 32): h["ok"] = False
    except Exception: pass
    h["mac"] = _mac_info()                           # 🖥 이 맥의 기종(뒤에서 한 번 잼 · 처음엔 {})
    try: h["pushSubs"] = len(_push_load())
    except Exception: h["pushSubs"] = 0
    try: h["lastSend"] = json.load(open(os.path.join(PUSH_DIR, "last-send.json")))
    except Exception: h["lastSend"] = None
    try:
        du = shutil.disk_usage(HOME); h["diskFreePct"] = round(du.free * 100.0 / du.total, 1)
    except Exception: pass
    try: h["consistency"] = _consistency_check()   # 셀/계정 생명주기 저장소 정합성 — 어긋나면 사고 전에 상태점검 화면에 뜸
    except Exception: h["consistency"] = None
    try: h["drops7"] = _wsclose_week()           # 📶 지난 7일 끊김 요약(건강 점검 한 줄)
    except Exception: h["drops7"] = None
    return h


def _prof_login_end(label):
    i = _prof_login_info(label)
    return i.get("end") if i.get("state") == "ok" else None
_CELLLOAD = {"t": 0.0, "d": None}
_CELLLOAD_LOCK = threading.Lock()   # 캐시가 빈 순간 요청이 겹쳐도 ps 는 한 번(서버는 요청마다 스레드 · 셋 겹치면 세 번 돌았다)
_OS_NAMES = {"mediaanalysisd": "macOS 사진 분석", "photoanalysisd": "macOS 사진 분석", "textunderstandingd": "macOS 글 분석",
             "mds_stores": "Spotlight 색인", "mds": "Spotlight 색인", "mdworker_shared": "Spotlight 색인", "corespotlightd": "Spotlight 색인",
             "WindowServer": "화면 서버", "kernel_task": "커널", "backupd": "타임머신 백업", "cloudd": "iCloud 동기화", "bird": "iCloud Drive",
             "fileproviderd": "클라우드 파일 동기화", "softwareupdated": "macOS 업데이트"}
def _cell_load():
    with _CELLLOAD_LOCK:
        return _cell_load_in()
def _cell_load_in():
    now = time.monotonic()
    d0 = _CELLLOAD["d"]
    if d0 is not None and now - _CELLLOAD["t"] < (5 if d0.get("ok") else 2):   # 실패도 2초는 다시 안 잰다(새로고침 연타)
        return d0
    def fail(why):   # 시각은 **끝난 때** — 시간 초과(4 · 6초)로 실패하면 시작 시각 기준 2초 쉼이 이미 지나 있었다
        _CELLLOAD["t"] = time.monotonic(); _CELLLOAD["d"] = {"ok": 0, "err": why}
        return _CELLLOAD["d"]
    # ⛔실패를 0% 로 보이지 않는다 — ps 가 rc 1 · 빈 출력이면 모든 셀이 0% 인 「성공」이 5초 캐시됐다 · tmux 실패면 셀 일이 「셀 밖」으로 셌다
    #   창 이름은 맨 뒤 칸(이름에 탭이 있어도 pid 칸이 안 밀리게) · tmux 가 실패하면 ps 는 안 부른다
    try:
        r1 = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-s", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{pane_pid}\t#{window_name}"],
                            capture_output=True, text=True, timeout=4)
        if r1.returncode != 0 or not r1.stdout.strip(): return fail("셀 목록을 못 읽음")
        r2 = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,pcpu=,rss=,comm="], capture_output=True, text=True, timeout=6)
        if r2.returncode != 0 or not r2.stdout.strip(): return fail("프로세스 목록을 못 읽음")
    except Exception:
        return fail("측정 실패")
    pn, ps = r1.stdout, r2.stdout
    kids = {}; info = {}
    for l in ps.splitlines():
        f = l.split(None, 4)
        if len(f) < 5: continue
        try:
            pid, ppid, cpu = int(f[0]), int(f[1]), float(f[2])
            if cpu != cpu or cpu in (float("inf"), float("-inf")): cpu = 0.0   # NaN · 무한은 0 (JSON 이 깨지지 않게)
            info[pid] = (cpu, int(f[3]), os.path.basename(f[4].strip().rstrip("/")).lstrip("-") or "프로세스")   # 「-zsh」(로그인 셸)도 zsh 로
        except ValueError:
            continue
        kids.setdefault(ppid, []).append(pid)
    byw = {}; seen = set()
    for l in pn.splitlines():
        p = l.split("\t", 3)
        if len(p) < 4 or not p[2].isdigit(): continue
        w = byw.setdefault(p[1], {"i": int(p[0]) if p[0].isdigit() else p[0], "wid": p[1], "name": p[3], "cpu": 0.0, "kb": 0, "nm": {}})
        st = [int(p[2])]
        while st:
            q = st.pop()
            if q in seen: continue
            seen.add(q)
            if q in info:
                c, r, n = info[q]; w["cpu"] += c; w["kb"] += r; w["nm"][n] = w["nm"].get(n, 0.0) + c
            st += kids.get(q, [])
    cells = []
    for w in byw.values():
        top = [[n, round(c)] for n, c in sorted(w["nm"].items(), key=lambda kv: -kv[1])[:2] if c >= 1]
        cells.append({"i": w["i"], "wid": w["wid"], "name": w["name"], "cpu": round(w["cpu"], 1), "mb": w["kb"] // 1024, "top": top})
    out = {}
    for q, (c, r, n) in info.items():
        if q in seen: continue
        o = out.setdefault(_OS_NAMES.get(n, n), [0.0, 0]); o[0] += c; o[1] += r
    other = [[k, round(v[0]), v[1] // 1024] for k, v in sorted(out.items(), key=lambda kv: -kv[1][0])[:3] if v[0] >= 5]
    if not info or not byw: return fail("측정 실패")
    d = {"ok": 1, "t": int(time.time()), "ncpu": os.cpu_count() or 0, "cells": sorted(cells, key=lambda x: -x["cpu"]), "other": other}
    _CELLLOAD["t"] = time.monotonic(); _CELLLOAD["d"] = d
    return d
def _account_info(fresh=False):
    """이 기기가 실제로 쓰는 Claude 계정(활성 프로필의 키체인) + 등록 프로필 목록. 계정칩/시트/전환용.
    TTL 300s: 계정 변경 경로(switch/remove/addcode)가 전부 캐시를 무효화하므로 길어도 안전 — 짧으면 클라 30s 폴마다 claude CLI 풀 스폰."""
    now = time.time()
    if not fresh and _acct_cache["data"] is not None and now - _acct_cache["t"] < 300:
        return _acct_cache["data"]
    active_label = _prof_active_label()
    st = _auth_status_for(_prof_config_dir(active_label))     # 활성 프로필(없으면 기본 키체인) 실조회
    email = st.get("email"); sub = st.get("subscriptionType")
    if active_label and not email:
        m = _prof_meta(active_label); email = email or m.get("email"); sub = sub or m.get("subscriptionType")
    active = {"loggedIn": bool(st.get("loggedIn")), "email": email, "subscriptionType": sub,
              "authMethod": st.get("authMethod"), "label": active_label or "default"}
    accounts = []
    _li = globals().get("_prof_login_info"); _t0 = time.time()   # 시험이 이 함수만 떼어 돌릴 때도 깨지지 않게
    for label in _list_profiles():
        m = _prof_meta(label)
        li = _li(label) if (_li and m.get("email") and time.time() - _t0 < 5) else {"end": None, "state": "unknown"}
        accounts.append({"label": label, "email": m.get("email"),
                         "subscriptionType": m.get("subscriptionType"), "loggedIn": m.get("loggedIn"),
                         "loginEnd": li.get("end"), "loginState": li.get("state"), "console": 1 if _prof_console(label) else 0,
                         "org": (_profile_org(_prof_dir(label)) if _prof_console(label) else ""), "orgName": (_profile_org_name(_prof_dir(label)) if _prof_console(label) else "")})
    _here = {a["label"] for a in accounts}
    d = {"active": active, "accounts": accounts, "activeLabel": active_label or "default", "ts": int(now),
         "removed": [x for x in _removed_load() if x.get("label") not in _here][:10]}
    _acct_cache["t"] = now; _acct_cache["data"] = d
    return d




def _list_files(win, loc="", sub=""):
    if _loc_blocked(loc, sub): return {"cwd": "", "files": [], "sub": sub, "err": "blocked"}   # 🔒 코드 레포·보고서의 숨김 폴더
    cwd = _subpath(_fileroot(win, loc), sub)
    if _loc_blocked_real(loc, _fileroot(win, loc), cwd): return {"cwd": "", "files": [], "sub": sub, "err": "blocked"}
    if not cwd or not os.path.isdir(cwd): return {"cwd": cwd, "files": [], "sub": sub}
    out = []; err = ""
    if _tcc_guarded(cwd):        # ★직접 listdir 하면 모달이 떠 허브가 통째로 멈춘다 — 처음부터 프록시로.
        raise_direct = False
    else:
        raise_direct = True
    try:
        if not raise_direct: raise PermissionError("tcc-guarded: 프록시로")
        for n in os.listdir(cwd):
            if n.startswith(".") or _loc_blocked(loc, "", n): continue   # 🔒 코드 레포·보고서는 비밀 이름도 목록에서 뺀다
            p = os.path.join(cwd, n)
            try:
                isd = os.path.isdir(p)
                if not isd and not os.path.isfile(p): continue     # 소켓·FIFO 제외
                st = os.stat(p)
            except Exception: continue
            # 폴더도 포함한다 — 예전엔 isfile()로 걸러 하위 폴더에 들어갈 수 없었다
            out.append({"name": n, "size": 0 if isd else st.st_size,
                        "mtime": int(st.st_mtime), "dir": bool(isd)})
    except Exception as e:
        # 직접 읽기 실패(대개 TCC PermissionError) → tmux 프록시로 재시도. 사유는 끝내 실패할 때만 노출.
        err = "%s: %s" % (type(e).__name__, str(e)[:140])
        _op, _msg = _tmux_proxy("list", cwd)
        if _op:
            try:
                out = [x for x in json.load(open(_op, encoding="utf-8")) if not _loc_blocked(loc, "", str((x or {}).get("name", "")) if isinstance(x, dict) else "")]; err = ""
            except Exception as e2:
                err = "proxy parse: %s" % type(e2).__name__
            try: os.remove(_op)
            except Exception: pass
        elif _msg:
            err = err + " / proxy: " + _msg
    out.sort(key=lambda x: (not x.get("dir"), -x["mtime"]))   # 폴더 먼저(잘려나가지 않게), 그 안에서 최신순
    return {"cwd": cwd, "files": out[:400], "total": len(out), "err": err, "sub": sub}

_SELF_TS = {"t": 0.0, "ips": frozenset()}

def _self_ts_ips():
    """이 기계의 테일넷 IP(5분 기억) — 「지금 이 허브를 이 Mac 앞에서 보나」를 가리는 데만 쓴다."""
    now = time.time()
    if now - _SELF_TS["t"] > 300:
        ips = set()
        try:
            r = subprocess.run([TS_BIN, "ip"], capture_output=True, text=True, timeout=5)
            for w in (r.stdout or "").split():
                if w.startswith("100.") and w.count(".") == 3: ips.add(w.strip())
        except Exception: pass
        _SELF_TS["t"] = now; _SELF_TS["ips"] = frozenset(ips)
    return _SELF_TS["ips"]

def _client_is_self(h):
    hh = h.headers
    for k in _CF_MARKS:
        if hh.get(k): return False                     # 공개 경로(CF)를 거친 요청은 이 Mac 앞일 수 없다
    xff = (hh.get("X-Forwarded-For") or "").strip()
    if hh.get("Tailscale-User-Login"):                 # serve 경유 — XFF 는 serve 가 덮어쓴 진짜 피어 IP
        return bool(xff) and "," not in xff and (xff in _self_ts_ips() or xff in ("127.0.0.1", "::1"))
    try: ca = h.client_address[0]
    except Exception: ca = ""
    return (not xff) and ca in ("127.0.0.1", "::1")    # 이 Mac 브라우저의 127.0.0.1 직결

def _reveal(h, win, loc, sub):
    """→ (상태코드, 본문). ok:1=Finder 로 열었다 · why:remote=다른 기기라 안 열었다(허브가 파일 받기로)."""
    root = _fileroot(win, loc)
    if not root: return 404, json.dumps({"ok": 0, "why": "root"}).encode()
    if sub and (sub.startswith("/") or "\0" in sub or ".." in sub.split("/")): return 400, json.dumps({"ok": 0, "why": "sub"}).encode()
    if _loc_blocked(loc, sub): return 403, json.dumps({"ok": 0, "why": "blocked"}).encode()
    if not _client_is_self(h): return 200, json.dumps({"ok": 0, "why": "remote"}).encode()
    raw = os.path.join(root, sub) if sub else root
    if _tcc_guarded(raw):
        target = raw                                   # 보호 폴더는 이 프로세스가 들여다보지 않는다 — Finder 가 제 권한으로 연다
    else:
        target = _subpath(root, sub)
        if not target or not os.path.isdir(target): return 404, json.dumps({"ok": 0, "why": "nodir"}).encode()
    try:
        r = subprocess.run(["/usr/bin/open", "-a", "Finder", target], capture_output=True, text=True, timeout=8)
        if r.returncode != 0: return 500, json.dumps({"ok": 0, "why": "open"}).encode()
    except Exception:
        return 500, json.dumps({"ok": 0, "why": "open"}).encode()
    return 200, json.dumps({"ok": 1, "how": "finder"}).encode()

# 📌 셀별 계정 전환(/cellacct?win=N&prof=LABEL): 고정맵 갱신 + 해당 창만 respawn(--resume 유지).
#   prof 생략/default=고정 해제(active 따라감). sid는 agent-state(이름일치)→ps args 순.








# ════════════════════════════════════════════════════════════════════════════



# 🔄 셀 재시작(/cell-restart?win=N): 계정·맵은 건드리지 않고 **그 창만** respawn.
#   용도는 주로 **업데이트 적용**이다 — claude CLI 는 새 버전을 깔아둬도 실행 중 프로세스는
#   옛 버전을 계속 물고 있고, 스킬·훅도 세션 시작 때만 로드된다.
#   ★대화는 유지된다(--resume). 대화를 비우려면 이게 아니라 셀에서 /clear 를 쓴다.
def _cell_restart(win, wid="", expect="", force=False, draft=False):
    ""
    tgt = wid if re.fullmatch(r"@\d+", wid or "") else ("claude:" + win)
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p",
                            "#{window_id}\t#{window_index}\t#{window_name}\t#{pane_pid}\t#{pane_current_path}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0 or "\t" not in r.stdout: return 404, {"err": "창 없음"}
        gid, gidx, name, ppid, cwd = (r.stdout.strip().split("\t") + ["", "", "", ""])[:5]
    except Exception: return 500, {"err": "tmux 실패"}
    # ②의 방어: 겨냥한 것과 돌려받은 것이 다르면 멈춘다(엉뚱한 셀 재시작 방지)
    if wid and gid != wid:
        return 409, {"ok": 0, "err": "창이 바뀌었어요 — 목록을 새로고침해 주세요",
                     "want": wid, "got": gid, "name": name}
    if not wid and win and gidx != str(win):
        return 409, {"ok": 0, "err": "창 번호가 밀렸어요 — 목록을 새로고침해 주세요",
                     "want": str(win), "got": gidx, "name": name}
    if expect and name != expect:
        return 409, {"ok": 0, "err": "다른 셀이에요 — 목록을 새로고침해 주세요",
                     "want": expect, "got": name}
    if ppid.startswith("-"):
        _h = _pane_heal({"id": gid, "i": gidx})
        _hn, _hok, _hid, _hwhy = _h[0] if _h else (name, False, gid, "창이 사라짐")
        if not _hok: return 500, {"ok": 0, "err": "빈 창을 못 되살렸어요: " + _hwhy[:120], "name": name}
        return 200, {"ok": 1, "name": name, "win": gidx, "id": _hid or gid, "healed": 1}
    if not draft:
        _dt = _drafts_of([gid]).get(gid)
        if _dt: return 409, dict(_draft_block([(gid, name, _dt)]), name=name)
    sid = _cell_sid(gidx or win, name, ppid, cwd)
    try:
        _r2 = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p",
                              "#{window_id}\t#{window_index}\t#{window_name}\t#{pane_pid}\t#{pane_current_path}"],
                             capture_output=True, text=True, timeout=4)
        _g2, _i2, _n2, _p2 = ((_r2.stdout or "").rstrip("\n").split("\t") + ["", "", "", ""])[:4]
    except Exception: return 500, {"err": "tmux 실패"}
    if (_g2, _i2, _n2, _p2) != (gid, gidx, name, ppid):
        return 409, {"ok": 0, "err": "창이 바뀌었어요 — 목록을 새로고침해 주세요", "name": name}
    if not sid:
        # sid 를 모르면 재시작하지 않는다 — 빈 셀로 되살아나면 대화를 잃은 것처럼 보인다.
        return 200, {"ok": 0, "name": name, "note": "sid 불명 — 재시작 보류(대화 유실 방지)"}
    _pass, _blk = _respawn_safety(gidx or win, name, sid, force, "셀 재시작", _cell_claude_start(ppid))
    if not _pass:
        return 409, _blk
    rc = os.path.join(HOME, ".kkc-code", "resume-cell.sh")
    # 🔒 다시 띄우기는 그 셀 입력줄 자물쇠 안에서 — 진행 중인 보내기가 입력줄을 확인하고 치는 사이에 셸로 바뀌지 않게(_cell_pin 과 같게)
    _lk = _tgt_lock(gid or tgt)
    if not _lk.acquire(timeout=12): return 409, {"ok": 0, "err": "그 셀에 글을 넣는 중이에요 · 잠시 뒤 다시 눌러 주세요", "name": name}
    try:
        from wt_pane import respawn as _rsp
        _rok, _nid, _rwhy = _rsp(TMUX, SOCK, gid or tgt, cwd if cwd and os.path.isdir(cwd) else "", "/bin/zsh -l '%s' %s" % (rc, sid), run=subprocess.run, name=name)
        if not _rok:      # ③ 거짓 성공 차단
            return 500, {"ok": 0, "err": "respawn 실패: " + _rwhy[:120],
                         "name": name}
    except Exception: return 500, {"err": "respawn 실패", "name": name}
    finally: _lk.release()
    _out = {"ok": 1, "name": name, "win": gidx, "id": _nid or gid, "sid": sid}
    if _blk and _blk.get("wfResume"): _out["wfResume"] = _blk["wfResume"]      # 🧵 다시 뜬 셀이 이어 달릴 런(_cell_pin 과 같게)
    return 200, _out


_CL_URL = "https://raw.githubusercontent.com/anthropics/claude-code/refs/heads/main/CHANGELOG.md"
_CL_CACHE = os.path.join(HOME, ".claude", "cache", "changelog-live.md")
_cl_lock = threading.Lock()

def _vsort(v):
    try: return tuple(int(x) for x in v.split("."))
    except Exception: return (0,)

def _installed_versions():
    d = os.path.join(HOME, ".local", "share", "claude", "versions")
    try: out = [x for x in os.listdir(d) if re.fullmatch(r"[0-9]+(\.[0-9]+)*", x)]
    except Exception: return []
    return sorted(out, key=_vsort, reverse=True)

def _running_version(pid):
    try:
        r = subprocess.run(["lsof", "-p", str(pid), "-a", "-d", "txt"],
                           capture_output=True, text=True, timeout=6).stdout
        m = re.search(r"versions/([0-9][0-9.]*)", r)
        return m.group(1) if m else ""
    except Exception: return ""

def _changelog(max_age=1800):
    """릴리스 노트 본문. 신선하면 캐시, 아니면 받아서 캐시. 실패해도 옛 캐시를 돌려준다."""
    with _cl_lock:
        try:
            if os.path.exists(_CL_CACHE) and (time.time() - os.path.getmtime(_CL_CACHE)) < max_age:
                return open(_CL_CACHE, encoding="utf-8").read(), "cache"
        except Exception: pass
        try:
            import urllib.request
            txt = urllib.request.urlopen(_CL_URL, timeout=12).read().decode("utf-8", "replace")
            if "## " in txt:
                os.makedirs(os.path.dirname(_CL_CACHE), exist_ok=True)
                _put_file(_CL_CACHE, txt)
                return txt, "fresh"
        except Exception: pass
        try: return open(_CL_CACHE, encoding="utf-8").read(), "stale"
        except Exception: return "", "none"

_KO_CACHE = os.path.join(HOME, ".claude", "cache", "changelog-ko.json")

def _notes_ko():
    """버전 → 한국어 노트. changelog-ko.py 가 미리 번역해 둔 캐시를 읽기만 한다.
    ★여기서 **동기로** 번역하지 않는다 — 시트를 열 때마다 LLM 을 기다리면 느리고 실패 지점만 는다."""
    try: return json.load(open(_KO_CACHE, encoding="utf-8"))
    except Exception: return {}

_KO_FILL_MARK = os.path.join(HOME, ".claude", "work-status", ".changelog-ko-fill")
def _notes_ko_fill_async():
    ""
    try:
        now = time.time()
        try:
            if now - os.path.getmtime(_KO_FILL_MARK) < 600: return
        except Exception: pass
        _ko_py = os.path.join(HOME, ".kkc-code", "changelog-ko.py")
        if not os.path.exists(_ko_py): return          # 번역기가 없는 기계(다른 맥)에선 헛실행하지 않는다 — 시트는 영어로 보인다
        os.makedirs(os.path.dirname(_KO_FILL_MARK), exist_ok=True)
        open(_KO_FILL_MARK, "w").write(str(int(now)))
        subprocess.Popen(["/usr/bin/python3", _ko_py, "--n", "6"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass

def _notes_between(txt, newer_than, upto):
    """(newer_than, upto] 구간의 버전별 노트를 최신순으로 뽑는다. 한국어가 있으면 같이 준다."""
    ko = _notes_ko()
    out = []
    for m in re.finditer(r"^## (\d+(?:\.\d+)+)\s*\n(.*?)(?=^## |\Z)", txt, re.M | re.S):
        v, body = m.group(1), m.group(2).strip()
        if _vsort(v) > _vsort(upto): continue
        if newer_than and _vsort(v) <= _vsort(newer_than): continue
        e = {"v": v, "body": body}
        k = ko.get(v)
        if k and k.get("ko"): e["ko"] = k["ko"]
        out.append(e)
        if len(out) >= 25: break
    # 보여줄 노트 중 한국어가 없는 게 있으면 다음 열람을 위해 백그라운드로 채운다(응답은 안 기다림)
    if any(not n.get("ko") for n in out):
        _notes_ko_fill_async()
    return out

def _version_info(win=""):
    inst = _installed_versions()
    latest = inst[0] if inst else ""
    cells, oldest = [], ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-a", "-F",
                            "#{window_index}\t#{window_name}\t#{pane_pid}\t#{window_id}"],
                           capture_output=True, text=True, timeout=6).stdout
        snap = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=6).stdout
        kids = {}
        for ln in snap.splitlines():
            a = ln.split()
            if len(a) == 2: kids.setdefault(a[1], []).append(a[0])
        for ln in r.splitlines():
            f = ln.split("\t")
            if len(f) < 3: continue
            idx, nm, pp = f[0], f[1], f[2]
            wid = f[3] if len(f) > 3 else ""
            v = ""
            for pid in kids.get(pp, []) + [pp]:
                v = _running_version(pid)
                if v: break
            cells.append({"win": idx, "name": nm, "v": v, "id": wid})
            if v and (not oldest or _vsort(v) < _vsort(oldest)): oldest = v
    except Exception: pass
    mine = ""
    if win:
        for c in cells:
            if c["win"] == str(win): mine = c["v"]; break
    txt, src = _changelog()
    base = mine or oldest
    notes = _notes_between(txt, base, latest) if (txt and latest) else []
    return {"installed": latest, "installedAll": inst[:6], "cells": cells,
            "mine": mine, "oldest": oldest, "notes": notes, "src": src,
            "stale": bool(latest and base and _vsort(base) < _vsort(latest)),
            "probe": _ui_probe_brief()}


_UIP_OUT = os.path.join(HOME, ".claude", "work-status", ".cli-ui-probe.json")
_UIP_MARK = os.path.join(HOME, ".claude", "work-status", ".cli-ui-probe-run.json")
_UIP_BIN = os.path.join(HOME, ".kkc-code", "cli-ui-probe.py")

def _cli_link_version():
    try:
        m = re.search(r"/versions/([0-9]+(?:\.[0-9]+)+)$", os.path.realpath(os.path.join(HOME, ".local", "bin", "claude")))
        return m.group(1) if m else ""
    except Exception: return ""

def _ui_probe_last():
    try: d = json.load(open(_UIP_OUT, encoding="utf-8"))
    except Exception: return {}
    return d if isinstance(d, dict) else {}

def _ui_probe_tick():
    cur = _cli_link_version()
    if not cur or not os.path.exists(_UIP_BIN): return
    last = _ui_probe_last(); now = time.time()
    try: mk = json.load(open(_UIP_MARK, encoding="utf-8"))
    except Exception: mk = {}
    if not isinstance(mk, dict): mk = {}
    if now - float(mk.get("at", 0)) < 1800: return                      # 30분 쿨다운 — 도는 중이거나 막 돌았다
    retry = False
    if last.get("version") == cur:
        if not last.get("reason"): return                                  # 이 버전은 판정까지 끝났다
        if mk.get("v") == cur and int(mk.get("n", 0)) >= 2: return         # 판정 불가 재시도는 버전당 두 번까지
        if now - float(last.get("at", 0)) < 7200: return
        retry = True
    n = (int(mk.get("n", 0)) + 1) if (retry and mk.get("v") == cur) else 0
    os.makedirs(os.path.dirname(_UIP_MARK), exist_ok=True)
    if not _put_file(_UIP_MARK, json.dumps({"at": int(now), "v": cur, "n": n})): return   # 못 적으면 띄우지 않는다(쉬는 시간이 안 남아 바퀴마다 또 띄우지 않게)
    import sys as _s
    subprocess.Popen([_s.executable, _UIP_BIN] + (["--force"] if retry else []),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                     cwd=HOME, start_new_session=True)

def _ui_probe_brief():
    """업데이트 시트용 요약 — 판정 목록 원문은 빼고 이름만."""
    d = _ui_probe_last(); cur = _cli_link_version()
    if not os.path.exists(_UIP_OUT) and not os.path.exists(_UIP_BIN): return {}
    if not isinstance(d, dict) or not d: return {"cur": cur}
    try:                         # ★시트 전체가 이 한 칸 때문에 500 이 나면 안 된다 — 결과 파일이 깨져 있으면 없는 것으로 친다
        ck = [c for c in (d.get("checks") or []) if isinstance(c, dict)]
        return {"cur": cur, "version": str(d.get("version", "")), "ok": bool(d.get("ok")), "at": d.get("at", 0),
                "reason": str(d.get("reason", "")), "n": len(ck), "fails": [str(c.get("name", "")) for c in ck if not c.get("ok")][:6],
                "changed": [str(x) for x in (d.get("changed") or [])][:6], "base_version": str(d.get("base_version", ""))}
    except Exception:
        return {"cur": cur}


# 📦 셀 보관함: 진짜 보관 = tmux 창 종료 + {name,cwd,sid,prof} 레지스트리 저장, 복원 = 그 sid로 resume 재개. transcript는 항상 디스크 보존.
def _cell_archive(win, wid="", expect=""):
    tgt = wid if re.fullmatch(r"@\d+", wid or "") else ("claude:" + win)
    _fmt = "#{window_name}\t#{pane_current_path}\t#{window_index}\t#{window_id}"
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", tgt, "-p", _fmt], capture_output=True, text=True, timeout=4)
        if r.returncode != 0 or "\t" not in r.stdout: return 404, {"err": "창 없음"}
        name, cwd, gidx, gid = (r.stdout.rstrip("\n").split("\t") + ["", "", ""])[:4]
    except Exception: return 500, {"err": "tmux 실패"}
    if (wid and gid != wid) or (expect and name != expect):
        return 409, {"ok": 0, "err": "moved", "msg": "셀이 바뀌었어요 · 목록을 새로 열어 다시 눌러 주세요", "name": name}
    if gidx: win = gidx
    wm = _tmux_winmap() or {}
    if len(wm) <= 1: return 200, {"ok": 0, "err": "마지막 셀은 보관 불가(세션 소멸 → 재부팅 복원과 이중화)"}
    sid = _best_win_sid(win, name, cwd, exclude=_sids_in_use(win))
    if not sid: return 200, {"ok": 0, "err": "sid 확정 실패 — 보관 취소(창 유지)"}
    try:   # 확정 sid가 '다른' 라이브 셀의 sid면 오매칭 — 보관 거부(복원 시 남의 대화 포크 차단)
        for _w in (json.load(open(LAYOUT_F)) if os.path.exists(LAYOUT_F) else []):
            if isinstance(_w, dict) and _w.get("sid") == sid and str(_w.get("n", "")) != name:
                return 200, {"ok": 0, "err": "sid가 라이브 셀 '%s'와 중복 — 보관 취소(오매칭 방지)" % _w.get("n")}
    except Exception: pass
    prof = ""
    mapf = os.path.join(HOME, ".kkc-code", "cc-profiles", "cc-cell-profiles.map")
    try:
        for l in open(mapf, encoding="utf-8"):
            pp = l.rstrip("\n").split("\t")
            if len(pp) >= 2 and pp[0] == name: prof = pp[1]
    except Exception: pass
    with _arch_lock:
        lst = _arch_load()
        exist = set(e.get("name") for e in lst)
        aname = name; _k = 2
        while aname in exist: aname = "%s-%d" % (name, _k); _k += 1   # 동명 보관은 접미사로 보존 — 기존 항목(sid 포인터) 무통보 클로버 방지
        lst.append({"name": aname, "cwd": cwd, "sid": sid, "prof": prof, "ts": int(time.time())})
        saved = _arch_save(lst)
    if not saved: return 200, {"ok": 0, "err": "레지스트리 저장 실패 — 보관 취소(창 유지)"}
    def _unsave():                                          # 창을 못 닫았으면 방금 적은 항목을 도로 뺀다 — 안 빼면 「보관함에 넣음」인데 창은 살아 있어 복원 때 한 대화에 두 셀
        try:
            with _arch_lock: _arch_save([x for x in _arch_load() if not (x.get("name") == aname and x.get("sid") == sid)])
        except Exception: pass
    try:
        # 닫기 직전에 다시 본다 — sid 를 찾는 동안(평소 0.3초 · 부하 때 수 초) 창이 닫히거나 번호가 당겨졌으면 다른 셀이다
        r2 = subprocess.run([TMUX, "-L", SOCK, "display", "-t", gid or tgt, "-p", _fmt], capture_output=True, text=True, timeout=4)
        n2, _c2, i2, g2 = ((r2.stdout or "").rstrip("\n").split("\t") + ["", "", "", ""])[:4]
        if r2.returncode != 0 or (n2, i2, g2) != (name, gidx, gid):
            _unsave(); return 409, {"ok": 0, "err": "moved", "msg": "셀이 바뀌었어요 · 보관하지 않았어요", "name": name}
        kr = subprocess.run([TMUX, "-L", SOCK, "kill-window", "-t", gid or tgt], capture_output=True, text=True, timeout=5)
        if kr.returncode != 0:
            _unsave(); return 500, {"ok": 0, "err": "창 종료 실패 — 보관 취소: " + (kr.stderr or "").strip()[:80], "name": aname}
    except Exception:
        _unsave(); return 500, {"ok": 0, "err": "창 종료 실패 — 보관 취소", "name": aname}
    _layout_force_save()   # G4: 의도적 보관 → 레이아웃 축소를 즉시 확정(G3 지연 우회)
    _win_nums_sync(now=True)
    return 200, {"ok": 1, "name": aname, "sid": sid}
_RESTORE_BUSY = set(); _RESTORE_LOCK = threading.Lock()
def _cell_restore(name):
    ""
    with _RESTORE_LOCK:
        if name in _RESTORE_BUSY: return 409, {"err": "그 셀은 지금 복원하는 중이에요", "busy": 1}
        _RESTORE_BUSY.add(name)
    try:
        return _cell_restore_in(name)
    finally:
        with _RESTORE_LOCK: _RESTORE_BUSY.discard(name)
def _cell_restore_in(name):
    with _arch_lock:
        e = next((x for x in _arch_load() if x.get("name") == name), None)
    if not e: return 404, {"err": "보관 항목 없음"}
    cwd = e.get("cwd") or HOME; sid = e.get("sid") or ""; prof = e.get("prof") or ""
    # 띄우기 전에: 같은 이름의 창이 이미 열려 있거나, 그 대화(sid)를 다른 창이 쥐고 있으면 거절한다(보관은 그대로 둔다).
    #   못 읽으면(부하로 tmux · ps 가 늦을 때) 막지 않는다 — 복원 자체를 못 하게 되는 쪽이 더 나쁘다(위의 한 번에 하나는 그래도 지켜진다).
    try:
        _ls = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", "claude", "-F", "#{window_name}"], capture_output=True, text=True, timeout=6)
        if _ls.returncode == 0 and name in (_ls.stdout or "").split("\n"):
            return 409, {"err": "같은 이름의 셀이 이미 열려 있어요 — 보관은 그대로 뒀어요", "dup": "name"}
    except Exception: pass
    if sid:
        try:
            if sid in _sids_in_use(): return 409, {"err": "그 대화를 다른 셀이 이미 열고 있어요 — 보관은 그대로 뒀어요", "dup": "sid"}
        except Exception: pass
    base = os.path.join(HOME, ".kkc-code", "cc-profiles")
    if prof and not os.path.isdir(os.path.join(base, prof)): prof = ""   # 삭제된 프로필 핀 재기록 방지(죽은 핀 → 깨진 스폰)
    if prof:
        mapf = os.path.join(base, "cc-cell-profiles.map")
        try:
            with MAP_LOCK:                  # '맵에 있나' 검사와 추가 사이가 벌어지면 중복 핀이 생긴다
                lines = [l.rstrip("\n") for l in open(mapf, encoding="utf-8")] if os.path.exists(mapf) else []
                if not any(l.split("\t")[0] == name for l in lines if l.strip()):   # 현재 맵에 핀이 있으면 맵 우선 — 보관 시점 prof로 무조건 롤백하면 그 사이 바꾼 핀이 소리 없이 되돌아감(감사 적발)
                    lines.append(name + "\t" + prof)
                    _put_file(mapf, "\n".join(lines) + "\n")
        except Exception: pass
    rc = os.path.join(HOME, ".kkc-code", "resume-cell.sh")
    if not os.path.isfile(rc): return 500, {"err": "복원 실행기(resume-cell.sh)가 없어요 — 보관은 그대로 뒀어요"}
    try:
        args = [TMUX, "-L", SOCK, "new-window", "-d", "-P", "-F", "#{window_id}", "-t", "claude", "-n", name]
        if cwd and os.path.isdir(cwd): args += ["-c", cwd.replace("#", "##")]
        rr = subprocess.run(args + ["/bin/zsh -l '%s' %s" % (rc, sid)], capture_output=True, text=True, timeout=6)
        if rr.returncode != 0: return 500, {"err": "창 생성 실패 — 보관 유지"}   # rc 미확인 삭제=보관 셀 증발(감사 적발)
    except Exception: return 500, {"err": "창 생성 실패"}
    nwid = (rr.stdout or "").strip()
    if not sid:   # 이을 대화가 없는 항목(새 대화로 뜬다) — 확인할 것이 없다
        with _arch_lock:
            _arch_save([x for x in _arch_load() if x.get("name") != name])
        return 200, {"ok": 1, "name": name, "sid": sid}
    _tok = os.urandom(6).hex()   # 이 복원의 표 — 같은 이름을 곧바로 또 복원하면 앞 확인 스레드가 끝나며 뒤 복원의 표식을 지우지 않게
    with _RESTORE_LOCK: _RESTORE_PENDING[name] = (sid, _tok)
    threading.Thread(target=_restore_confirm, args=(name, sid, nwid if re.fullmatch(r"@\d+", nwid) else "claude:=" + name, _tok), daemon=True).start()
    return 200, {"ok": 1, "name": name, "sid": sid}
_RESTORE_PENDING = {}   # 이름 → (sid, 표) : 창은 띄웠고 그 대화가 이어졌는지 아직 모르는 복원(보관 목록에서 숨기고 파일에선 아직 안 지운다)
_RESTORE_HOLD_S = float(os.environ.get("WT_RESTORE_HOLD_S") or 6)      # `--resume <sid>` claude 가 이만큼 이어서 살아 있으면 이어진 것(실패는 2~3초 안에 끝난다)
_RESTORE_GIVEUP_S = float(os.environ.get("WT_RESTORE_GIVEUP_S") or 60)  # 이때까지 못 보면 이어지지 않은 것 — 보관을 목록에 되돌린다
def _resume_alive(target, sid):
    """그 창 아래에 `--resume <sid>` 로 뜬 프로세스가 있나(True/False) · 창이 없으면 None.
    resume-cell.sh 자신의 명령줄은 「resume-cell.sh <sid>」라 걸리지 않는다 — 실패 뒤 새 대화로 넘어간 창을 「이어짐」으로 읽지 않게."""
    r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", target, "-p", "#{pane_pid}"], capture_output=True, text=True, timeout=4)
    pp = (r.stdout or "").strip()
    if r.returncode != 0 or not pp.isdigit(): return None
    snap = subprocess.run(["ps", "-axo", "pid=,ppid=,args="], capture_output=True, text=True, timeout=8).stdout or ""
    kids, args = {}, {}
    for ln in snap.splitlines():
        f = ln.split(None, 2)
        if len(f) < 2: continue
        kids.setdefault(f[1], []).append(f[0]); args[f[0]] = f[2] if len(f) > 2 else ""
    pat = re.compile(r"--resume\s+" + re.escape(sid) + r"(?:\s|$)")
    todo, seen = [pp], set()
    while todo:
        p = todo.pop()
        if p in seen: continue
        seen.add(p)
        if pat.search(args.get(p, "")): return True
        todo += kids.get(p, [])
    return False
def _restore_confirm(name, sid, target, tok=""):
    t0 = time.time(); held = None; ok = False; why = "시간 초과"
    step = max(0.3, min(1.5, _RESTORE_HOLD_S / 3))
    try:
        while True:
            time.sleep(step)
            now = time.time()
            try: st = _resume_alive(target, sid)
            except Exception: st = False
            if st is None: why = "창이 닫힘"; break
            if st:
                held = held or now
                if now - held >= _RESTORE_HOLD_S: ok = True; break
            else: held = None
            if now - t0 >= _RESTORE_GIVEUP_S: break
    finally:
        if ok:
            with _arch_lock:
                _arch_save([x for x in _arch_load() if not (x.get("name") == name and (x.get("sid") or "") == sid)])
        with _RESTORE_LOCK:
            if _RESTORE_PENDING.get(name) == (sid, tok): _RESTORE_PENDING.pop(name, None)
        if not ok:
            try: print("[restore] %s 대화가 이어지지 않았다(%s) — 보관은 그대로 둔다" % (name, why), file=_sys_b.stderr, flush=True)
            except Exception: pass
def _arch_visible():
    """보관 목록 응답 — 복원을 눌러 확인 중인 항목은 뺀다(확인되면 지워지고, 안 되면 다시 보인다)."""
    with _RESTORE_LOCK: pend = dict(_RESTORE_PENDING)
    return [x for x in _arch_load() if not (x.get("name") in pend and (x.get("sid") or "") == pend[x.get("name")][0])]
def _cell_archive_forget(name):
    with _arch_lock:
        _arch_save([x for x in _arch_load() if x.get("name") != name])
    return 200, {"ok": 1, "name": name}

KEYS = {"up":"Up","down":"Down","left":"Left","right":"Right","esc":"Escape","tab":"Tab",
        "enter":"Enter","cc":"C-c","cd":"C-d","cu":"C-u","pgup":"PageUp","pgdn":"PageDown","bs":"BSpace","space":"Space",
        "1":"1","2":"2","3":"3","4":"4","5":"5","6":"6","7":"7","8":"8","9":"9"}
SCROLL = {"scrollup":"halfpage-up","scrolldn":"halfpage-down","scrolltop":"history-top","scrollbot":"history-bottom"}
WINOPS = {"new":"new-window","next":"next-window","prev":"previous-window"}
PROJ = {
    "home":       [""],
}

def _proj_dir(key):
    """실재하는 첫 후보의 절대경로. 없으면 None — NEVER 홈으로 조용히 폴백하지 않는다.
    폴백하면 '열리긴 했는데 엉뚱한 데'가 되어 사용자가 원인을 못 찾는다(구 동작이 정확히 그랬다)."""
    for rel in PROJ.get(key, []):
        if rel == "":
            return HOME
        d = os.path.join(HOME, rel)
        if os.path.isdir(d):
            return d
    return None

_PJ_TCC = frozenset(("Desktop", "Documents", "Downloads", "Library", "Movies", "Music", "Pictures", "Public", "Applications"))
_PJ_SKIP = (".bak", "bak-", ".prodstage", ".tmp")
_PJ_BASES = (("dev/", "dev"), ("", ""))          # (rel 접두어, HOME 아래 폴더)
def _pj_git(base, name, top):
    """base/name 이 목록에 올릴 git 폴더면 (절대경로, 최근 활동 시각), 아니면 None."""
    if (not name or name.startswith(".") or "/" in name or any(s in name for s in _PJ_SKIP)
            or (top and name in _PJ_TCC)):
        return None
    d = os.path.join(base, name)
    if os.path.islink(d) or not os.path.isdir(d):
        return None
    g = os.path.join(d, ".git")
    if not os.path.lexists(g):
        return None
    t = 0.0
    for f in ("index", "HEAD", os.path.join("logs", "HEAD")):
        try: t = max(t, os.path.getmtime(os.path.join(g, f)))
        except OSError: pass
    if not t:                                        # .git 이 파일(작업트리)이면 그 파일 시각
        try: t = os.path.getmtime(g)
        except OSError: return None
    return d, t

def _proj_list(limit=8):
    out = []
    for pre, sub in _PJ_BASES:
        base = os.path.join(HOME, sub) if sub else HOME
        try: names = os.listdir(base)
        except OSError: continue
        for n in names:
            r = _pj_git(base, n, not sub)
            if r: out.append({"rel": pre + n, "name": n, "t": int(r[1])})
    out.sort(key=lambda x: (-x["t"], x["rel"]))
    return out[:limit]

def _proj_rel_dir(rel):
    """클라가 돌려준 `d:<rel>` 을 목록과 **같은 규칙으로** 다시 검증한 절대경로(아니면 None).
    이름은 디스크의 실제 항목과 **글자 그대로** 같아야 한다 — 대소문자만 다른 이름도 APFS 에선 열리지만
    그러면 아래 '같은 폴더에 셀이 있나' 대조가 빗나가 --continue 가 남의 세션을 가져간다."""
    if not isinstance(rel, str) or len(rel) > 200:
        return None
    for pre, sub in _PJ_BASES:
        if pre and not rel.startswith(pre):
            continue
        name = rel[len(pre):]
        base = os.path.join(HOME, sub) if sub else HOME
        try:
            if name not in os.listdir(base): continue
        except OSError:
            continue
        r = _pj_git(base, name, not sub)
        if r: return r[0]
    return None

def _pj_winname(name):
    # 창 이름: tmux 대상 문법(세션:창.페인)과 부딪히는 ':'·'.' 은 '-' 로
    s = "".join(("-" if c in ":." else c) for c in name if c.isprintable() and c not in "\t\n")
    return s[:24].strip() or "proj"
CLAUDE_CMD = CLAUDE_CMD_FRESH = None   # 공개판은 열 때마다 _claude_cmds() 로 만든다(권한 모드를 바꾸면 다음 셀부터 바로)
_PERM_OK = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")
def _claude_cmds():
    """새 셀 명령 (이어 열기, 새로 열기). 권한 모드: WT_CLAUDE_PERM → 없으면 ~/.kkc-code/claude-perm 한 낱말(셸 실행기와 같은 파일)
       → 둘 다 없거나 모르는 값이면 보통 권한 모드(도구를 쓸 때마다 묻고 허브 선택창으로 답한다)."""
    p = os.environ.get("WT_CLAUDE_PERM", "").strip()
    if not p:
        try:
            with open(os.path.join(HOME, ".kkc-code", "claude-perm"), encoding="utf-8") as f:
                p = "".join(f.read(64).split())
        except OSError:
            p = ""
    a = (" --permission-mode " + p) if p in _PERM_OK else ""
    return ("clear; '%s'%s" % (CLAUDE, a),   # 공개판: 새 셀은 늘 새 대화(--continue 는 허브 밖에서 쓰던 세션 · 보관한 셀의 대화를 물었다 · 이어 열기는 sid 로 --resume 만)
            "clear; '%s'%s" % (CLAUDE, a))

def _proj_open(d, nm):
    """폴더 d 에 이름 nm 으로 새 창을 열고 claude 를 띄운다(옛 키 PROJ 와 자동 목록 d: 가 같이 쓴다). HTTP 코드를 돌려준다."""
    try:
        _wn = set(subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,"-F","#{window_name}"],capture_output=True,text=True,timeout=4).stdout.splitlines())
        if nm in _wn:
            _k = 2
            while ("%s %d" % (nm, _k)) in _wn: _k += 1
            nm = "%s %d" % (nm, _k)
    except Exception: pass
    _base, _fresh = _claude_cmds()
    try:   # 같은 cwd에 라이브 셀이 있으면 --continue가 그 셀 세션을 강탈 → 신규 세션으로
        _lp = subprocess.run([TMUX,"-L",SOCK,"list-panes","-s","-t",SESS,"-F","#{pane_current_path}"],capture_output=True,text=True,timeout=4).stdout
        if d in [x.strip() for x in (_lp or "").splitlines()]: _base = _fresh
    except Exception: pass
    _cmd = _base
    try:   # 이 이름이 계정 핀돼 있으면 생성 시점부터 그 프로필로(안 하면 active로 떠서 맵과 불일치 — guide 실사고 계열)
        _mf = os.path.join(HOME, ".kkc-code", "cc-profiles", "cc-cell-profiles.map")
        for _l in (open(_mf, encoding="utf-8") if os.path.exists(_mf) else []):
            _pp = _l.rstrip("\n").split("\t")
            if (len(_pp) >= 2 and _pp[0] == nm and 0 < len(_pp[1]) <= 40 and all(ch.isascii() and (ch.isalnum() or ch in "_-") for ch in _pp[1]) and _pp[1] not in _archived_labels()
                    and os.path.isdir(os.path.join(HOME, ".kkc-code", "cc-profiles", _pp[1]))):
                _cmd = "export CLAUDE_CONFIG_DIR='%s'; " % os.path.join(HOME, ".kkc-code", "cc-profiles", _pp[1]) + _base   # 이름은 위 정규식으로 거른 글자뿐(따옴표가 못 들어온다)
                break
    except Exception: pass
    _nw = subprocess.run([TMUX,"-L",SOCK,"new-window","-P","-F","#{window_index}","-t",SESS+":","-c",d.replace("#", "##"),"-n",nm],capture_output=True,text=True,timeout=5)
    _ni = (_nw.stdout or "").strip()
    if not _ni.isdigit():   # ★창을 못 만들었으면 아무 데도 치지 않는다 — 예전엔 SESS(=지금 보이는 셀)로 떨어져 그 셀 입력창에 명령줄을 쳤다
        return 500
    tmux("send-keys","-t",SESS+":"+_ni,_cmd,"Enter")   # 새 창을 명시 타겟 — '현재 창' 타겟은 동시 조작 시 남의 셀에 명령 텍스트 주입(감사 적발)
    return 200

RL_LOCK = threading.Lock()
RL = collections.defaultdict(collections.deque)   # 🚦 단순 슬라이딩윈도우 레이트리밋(테일넷 신뢰지만 폭주/감염기기 방어심화)
def _rl_ok(key, limit, window=10):
    now = time.time()
    with RL_LOCK:
        dq = RL[key]
        while dq and dq[0] < now - window: dq.popleft()
        if len(dq) >= limit: return False
        dq.append(now)
        if len(RL) > 4096:                       # 호출자별 버킷(_rl_caller)이 끝없이 늘지 않게 — 빈 것 · 오래된 것부터 치운다
            for k in [k for k, v in RL.items() if not v or v[-1] < now - 600]: RL.pop(k, None)
        return True
def _rl_who(h):
    """한도 버킷을 가를 호출자 표식 — 프록시가 붙인 진짜 주소(tailscale serve 는 X-Forwarded-For 를 피어 IP 하나로 덮고 · CF 는 Cf-Connecting-Ip 를 붙인다),
    없으면 소켓 주소. 이 값은 **한도 계산에만** 쓴다(신원 판정은 ts_peer_ok · cf_access_ok)."""
    try:
        hh = h.headers
        ip = (hh.get("Cf-Connecting-Ip") or "").strip() if hh.get("Cf-Ray") else ""
        if not ip:
            x = (hh.get("X-Forwarded-For") or "").strip()
            ip = x if x and "," not in x else ""
        return (ip or str(h.client_address[0]))[:45]
    except Exception:
        return "?"
def _rl_caller(h, key, limit, window=10, ceil=8):
    ""
    return _rl_ok(key + "|" + _rl_who(h), limit, window) and _rl_ok(key, limit * ceil, window)

# clipboard image paste: phone POSTs a screenshot blob -> saved here -> path typed into the prompt
PASTE_DIR   = os.environ.get("WT_PASTE_DIR") or os.path.join(HOME, "webterm-paste")
MAX_UPLOAD  = int(os.environ.get("WT_MAX_UPLOAD", str(2 * 1024 * 1024 * 1024)))
#   받는 대로 디스크에 흘려 쓴다(_paste_stream · 메모리에 안 모은다). 허브(index.html UP_MAX)와 같은 값 · 클라우드플레어 길은 그쪽 상한(100MB)이 먼저 막는다.
PASTE_CAP   = int(os.environ.get("WT_PASTE_CAP", str(20 * 1024 * 1024 * 1024)))   # 첨부 폴더 합계 상한 — 넘으면 오래된 것부터 지운다(_cleanup_pastes)
KEEP_PASTES = int(os.environ.get("WT_KEEP_PASTES", "1000"))
PASTE_RESERVE = int(os.environ.get("WT_PASTE_RESERVE", str(5 * 1024 * 1024 * 1024)))
_PASTE_INFLIGHT = {"n": 0}; _PASTE_INFLIGHT_LOCK = threading.Lock()
def _paste_hold(n):
    """n 바이트를 받을 자리가 있으면 잡고 True(→ 끝나면 꼭 _paste_release(n)) · 없으면 False. 디스크를 못 재면 잡아 준다(받기가 어차피 실패한다)."""
    with _PASTE_INFLIGHT_LOCK:
        cur = _PASTE_INFLIGHT["n"]
        if cur and cur + n > PASTE_CAP: return False
        try: free = shutil.disk_usage(PASTE_DIR).free
        except Exception: free = None
        if free is not None and free - cur - n < PASTE_RESERVE: return False
        _PASTE_INFLIGHT["n"] = cur + n
        return True
def _paste_release(n):
    with _PASTE_INFLIGHT_LOCK: _PASTE_INFLIGHT["n"] = max(0, _PASTE_INFLIGHT["n"] - n)
def _paste_drain(rfile, n, cap=256 * 1024 * 1024):
    ""
    if n > cap: return
    left = n
    try:
        while left > 0:
            ch = rfile.read(min(1 << 20, left))
            if not ch: break
            left -= len(ch)
    except Exception: pass
PASTE_TYPES = {                                  # content-type -> (ext, [magic-byte prefixes])
    "image/png":  ("png",  [b"\x89PNG\r\n\x1a\n"]),
    "image/jpeg": ("jpg",  [b"\xff\xd8\xff"]),
    "image/webp": ("webp", [b"RIFF"]),           # RIFF....WEBP (verified below)
    "image/gif":  ("gif",  [b"GIF87a", b"GIF89a"]),
}
def _ensure_paste_dir():
    os.makedirs(PASTE_DIR, mode=0o700, exist_ok=True)
    try: os.chmod(PASTE_DIR, 0o700)              # makedirs mode is umask-masked; force 0700
    except Exception: pass
def _paste_base(qn):
    ""
    import unicodedata
    b = unicodedata.normalize("NFC", os.path.basename(qn)); s, x = os.path.splitext(b)
    if len(x) > 16: s, x = b, ""                 # 확장자가 아니라 이름 속 마침표다
    return s[:80 - len(x)] + x
def _paste_name(safe, ext=""):
    """붙여넣기/드롭 파일 이름. `paste-` 접두사는 **유지해야 한다** — _cleanup_pastes 가 그걸로 대상을 고른다.
       safe: 이미 깎아 둔 원본 이름(없으면 빈 문자열) · ext: 이름이 없을 때 쓸 확장자."""
    for _ in range(8):
        n = ("paste-%s-%s" % (os.urandom(2).hex(), safe)) if safe \
            else ("paste-%s-%s.%s" % (time.strftime("%m%d-%H%M"), os.urandom(2).hex(), ext))
        if not os.path.exists(os.path.join(PASTE_DIR, n)): return n
    return "paste-%d-%s%s" % (int(time.time()*1000), os.urandom(3).hex(), ("-" + safe) if safe else ("." + ext))

def _paste_stream(rfile, n, fp):
    ""
    head = b""; got = 0; made = False
    try:
        fd = os.open(fp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); made = True   # 내가 만든 파일만 지운다(같은 이름이 이미 있으면 그건 남의 것이다)
        with open(fd, "wb") as f:
            while got < n:
                chunk = rfile.read(min(1 << 20, n - got))
                if not chunk: break
                if len(head) < 16: head += chunk[:16 - len(head)]
                f.write(chunk); got += len(chunk)
    except Exception:
        got = -1
    if got != n:
        if made:
            try: os.unlink(fp)
            except Exception: pass
        return -1, b""
    return got, head
def _cleanup_pastes():
    ""
    try:
        now = time.time(); files = []
        for f in os.listdir(PASTE_DIR):
            if not f.startswith("paste-"): continue
            p = os.path.join(PASTE_DIR, f)
            try: st = os.stat(p)
            except Exception: continue
            if f.endswith(".tmp"):
                if now - st.st_mtime > 6 * 3600:
                    try: os.unlink(p)
                    except Exception: pass
                continue
            files.append((st.st_mtime, st.st_size, p))
        files.sort(reverse=True)
        total = 0
        for i, (mt, sz, p) in enumerate(files):
            total += sz
            if i >= KEEP_PASTES or (i > 0 and total > PASTE_CAP):     # 가장 새 것(방금 받은 것)은 상한을 넘어도 남긴다
                try: os.unlink(p)
                except Exception: pass
    except Exception: pass

def _win_target(win):
    win = str(win or "")
    if win.startswith("@"): return win            # @paneid 직접 지정
    if win.isdigit(): return SESS + ":" + win      # 창 인덱스
    return SESS                                     # 기본=세션 현재 창
def _win_wh(tgt):
    ""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tgt, "#{window_width} #{window_height}"], capture_output=True, text=True, timeout=3)
        a, b = (r.stdout or "").split()[:2]
        return int(a), int(b)
    except Exception: return 0, 0

def _win_req(q, both=False, wk="win", ik="id", nk="name"):
    g = lambda k: str((q.get(k) or [""])[0] or "")
    wv, wid, nm = g(wk)[:24], g(ik)[:24], g(nk)[:60]
    if not re.fullmatch(r"@\d+", wid): wid = wv if re.fullmatch(r"@\d+", wv) else ""
    if wid:
        if both and not nm: return None
        return wid if _win_name_ok(wid, nm) else None
    if both or not nm or not wv.isdigit(): return None
    tgt = SESS + ":" + wv
    return tgt if _win_name_ok(tgt, nm) else None
_WIN_LAST = json.dumps({"ok": 0, "err": "last", "msg": "마지막 창은 못 닫아요"}, ensure_ascii=False).encode()
_SAY_CID = collections.OrderedDict(); _SAY_CID_LOCK = threading.Lock()
_SAY_CID_F = os.path.join(os.path.dirname(JOBS), "webterm-saycid.json") if JOBS else os.path.join(HOME, "webterm-saycid.json")
_SAY_CID_LD = [False]
def _say_fp(win, text):
    import hashlib as _h
    return _h.sha1(("%s\x00%s" % (win, text)).encode("utf-8", "replace")).hexdigest()[:16]
def _say_cid_load():
    if _SAY_CID_LD[0]: return
    _SAY_CID_LD[0] = True
    try:
        d = json.load(open(_SAY_CID_F, encoding="utf-8")); now = time.time()
        for k, v in sorted(d.items(), key=lambda kv: float(kv[1][0])):
            if now - float(v[0]) <= 600: _SAY_CID[k] = (float(v[0]), int(v[1]), str(v[2]).encode("utf-8"), str(v[3] if len(v) > 3 else ""))
    except Exception: pass
def _say_cid_save():
    try:
        d = {k: [v[0], v[1], v[2].decode("utf-8", "replace"), v[3]] for k, v in _SAY_CID.items() if v[1] is not None}
        tmp = "%s.tmp.%d" % (_SAY_CID_F, threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f)
        os.replace(tmp, _SAY_CID_F)
    except Exception: pass
def _say_once(cid, fn, fp=""):
    cid = "".join(c for c in str(cid or "") if c.isalnum() or c == "-")[:48]
    if len(cid) < 8: return fn()
    now = time.time()
    with _SAY_CID_LOCK:
        _say_cid_load()
        for k in [k for k, v in _SAY_CID.items() if now - v[0] > (600 if v[1] is not None else 1800)]: _SAY_CID.pop(k, None)
        v = _SAY_CID.get(cid)
        if v is not None:
            if fp and v[3] and fp != v[3]: return 409, _ib_json({"ok": 0, "err": "cid", "msg": "같은 번호로 다른 글이 이미 갔어요"})
            if v[1] is None: return 202, b'{"ok":0,"err":"inflight"}'
            return v[1], v[2]
        _SAY_CID[cid] = (now, None, None, fp)
        while len(_SAY_CID) > 2000: _SAY_CID.popitem(last=False)
    try: c, b = fn()
    except Exception:
        with _SAY_CID_LOCK: _SAY_CID.pop(cid, None)
        raise
    with _SAY_CID_LOCK:
        if c == 200: _SAY_CID[cid] = (now, c, b, fp); _say_cid_save()
        else: _SAY_CID.pop(cid, None)
    return c, b
_PICK_BUSY = threading.Lock()
def _scroll_to(tgt, target):
    """📜 세로 스크롤바: 목표 위치(하단에서 위로 N줄)로 이동.
    ★NEVER history-bottom으로 재앵커하지 말 것 — 화면이 최하단으로 튀었다가 올라와 드래그 중 '맨아래와 깜박임'
      플리커가 된다(실사용 보고). 현재 위치를 읽어 상대 이동 1회만 수행한다.
    copy-mode 재진입은 위치를 보존함(실측 400→400)이라 매번 호출해도 안전."""
    if target <= 0:
        tmux("send-keys", "-X", "-t", tgt, "cancel"); return   # 0 = 라이브 최하단 = copy-mode 이탈
    cur = 0
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tgt, "#{scroll_position}"],
                           capture_output=True, text=True, timeout=4).stdout.strip()
        cur = int(r) if r.isdigit() else 0    # copy-mode 아니면 빈 문자열 = 최하단(0)
    except Exception: pass
    tmux("copy-mode", "-e", "-t", tgt)
    d = target - cur                          # 서버가 매번 실제 위치를 읽으므로 클라 추정 오차가 누적되지 않음
    if d > 0:   tmux("send-keys", "-t", tgt, "-X", "-N", str(min(200000, d)), "scroll-up")
    elif d < 0: tmux("send-keys", "-t", tgt, "-X", "-N", str(min(200000, -d)), "scroll-down")

LAYOUT_PREV = LAYOUT_F + ".prev"          # LAYOUT_F 는 wt_base 에          # L1: 직전본 1세대(잘못 저장돼도 되돌릴 근거)
_LAYOUT_GLOG = LAYOUT_F + ".guard.log"    # 가드 발동 관측 로그(상태 변할 때만 기록)
_lay_hold  = {"sig": None, "ticks": 0}    # G3 급감 지연확정 상태
_lay_force = {"until": 0.0}               # G4: 명시적 축소(보관/kill) 직후 G3 우회 창
_lay_lastlog = {"why": ""}
def _layout_force_save(sec=90):
    """G4 — 사용자가 의도적으로 셀을 줄인 직후(보관·kill) 호출. G3 지연을 건너뛴다.
    ★G2(폴백 서명)는 절대 우회하지 않는다. 그건 어떤 경우에도 정상이 아니다."""
    try: _lay_force["until"] = time.time() + sec
    except Exception: pass
def _layout_glog(why):
    try:
        if _lay_lastlog.get("why") == why: return          # 같은 사유 반복은 안 남김(12초 주기 스팸 방지)
        _lay_lastlog["why"] = why
        with open(_LAYOUT_GLOG, "a") as f:
            f.write("%s %s%s" % (time.strftime("%m-%d %H:%M:%S"), why, chr(10)))
    except Exception: pass

REVIVE_LOG    = LAYOUT_F + ".revive.log"    # OPLOG는 메모리 200개 링이라 재기동 때 증발 → 디스크에 남긴다
REVIVE_LOGCAP = 256 * 1024                  # LOG_GLOBS 로테이터 대상이 아니므로 자체 캡
REVIVE_COOLDOWN = 120                       # 초. launchd ThrottleInterval(10s)만 믿으면 연타가 통과한다
_REVIVE = {"lock": threading.Lock(), "at": 0.0}
def _revive_log(msg):
    try:
        try:
            if os.path.getsize(REVIVE_LOG) > REVIVE_LOGCAP: os.replace(REVIVE_LOG, REVIVE_LOG + ".1")
        except Exception: pass
        with open(REVIVE_LOG, "a") as f:
            f.write("%s %s%s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg, chr(10)))
    except Exception: pass
def _tmux_probe():
    """(alive, 창수, 비고). alive=None은 '죽음'이 아니라 '판정불가'.
    ★_health()처럼 예외를 전부 False로 뭉개면 이 기계의 상시 높은 load에서 부하 스파이크가 곧 오발동이 된다."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "x"],
                           capture_output=True, text=True, timeout=4)
        return (r.returncode == 0), len([l for l in (r.stdout or "").split(chr(10)) if l.strip()]), "rc=%d" % r.returncode
    except subprocess.TimeoutExpired:
        return None, 0, "timeout"
    except Exception as e:
        return None, 0, "exc=%s" % type(e).__name__
def _tmux_dead_confirmed():
    """1.2초 간격 2연속 실패만 죽음으로 인정. 한 번이라도 판정불가면 판정불가."""
    a1, n1, s1 = _tmux_probe()
    if a1 is None: return None, n1, s1
    if a1:         return False, n1, s1
    time.sleep(1.2)
    a2, n2, s2 = _tmux_probe()
    if a2 is None: return None, n2, s1 + "," + s2
    if a2:         return False, n2, s1 + "," + s2
    return True, 0, s1 + "," + s2
_REVIVE_AGENTS = ("com.kkc-code.webterm", "com.kkc-code.webterm")
def _revive_go(who):
    """tmux 가 정말 죽었으면 런처(ttyd 잡)를 한 번 다시 띄운다 → (code, 본문). 「셀 복구」 단추(/revive)와 서버가 저절로 하는 복구(_tmux_watch)가 같이 쓴다."""
    # ★기계마다 ttyd 라벨이 다르다(이 맥 com.kkc-code.webterm · 다른 맥 com.kkc-code.webterm).
    #   이 맥 라벨을 하드코딩하면 다른 맥에선 늘 503 이다. 다만 "아무 라벨이나 kickstart 하지 않는다"는
    #   가드의 취지는 그대로 둔다 — 알려진 ttyd 라벨 두 개만 허용한다(라벨이 틀리면 조용히 무동작).
    if AGENT not in _REVIVE_AGENTS:
        _revive_log("REJECT agent=%r" % (AGENT,))   # 라벨이 틀리면 응답 중인 자기 자신(webhub)을 죽일 수 있다
        return 503, {"ok": False, "reason": "no-agent", "agent": AGENT}
    _left = int(REVIVE_COOLDOWN - (time.time() - _REVIVE["at"]))
    if _left > 0:
        return 429, {"ok": False, "reason": "cooldown", "retryIn": _left}
    if not _REVIVE["lock"].acquire(False):   # 재진입 락: 두 restore가 같은 소켓에 동시 발사되는 재크래시 경로 차단
        return 409, {"ok": False, "reason": "in-progress"}
    try:
        _dead, _wn, _note = _tmux_dead_confirmed()
        if _dead is None:
            _revive_log("REJECT undecidable %s" % _note)
            return 503, {"ok": False, "reason": "undecidable", "note": _note}
        if _dead is False:
            _revive_log("REJECT tmux-alive windows=%d %s" % (_wn, _note))
            return 409, {"ok": False, "reason": "tmux-alive", "windows": _wn}
        try:
            _cells = json.load(open(LAYOUT_F))
            if not isinstance(_cells, list) or not _cells: raise ValueError("empty")
        except Exception as _e:
            _revive_log("REJECT layout %s" % type(_e).__name__)   # 빈 layout이면 런처가 cc+shell 빈 2창만 만든다
            return 412, {"ok": False, "reason": "no-layout"}
        _bak = LAYOUT_F + time.strftime(".revive-%Y%m%d-%H%M%S")
        try: shutil.copy2(LAYOUT_F, _bak)
        except Exception: _bak = ""
        _REVIVE["at"] = time.time()
        try:
            _rc = subprocess.run(["launchctl", "kickstart", "-k", "gui/%d/%s" % (UID, AGENT)], timeout=5).returncode
        except Exception as _e:
            _rc = -1; _revive_log("KICK-FAIL %s" % type(_e).__name__)
        _revive_log("KICK %s agent=%s cells=%d %s bak=%s rc=%d" % (who, AGENT, len(_cells), _note, os.path.basename(_bak), _rc))
        if _rc != 0:
            return 500, {"ok": False, "reason": "kickstart-failed"}
        return 200, {"ok": True, "action": "kickstart", "agent": AGENT,
            "cells": len(_cells), "note": _note, "backup": os.path.basename(_bak),
            "cooldown": REVIVE_COOLDOWN, "ts": int(time.time())}
    finally:
        _REVIVE["lock"].release()
_AUTOREV_OFF = os.path.join(HOME, ".kkc-code", "auto-revive-off")
_AUTOREV = {"t0": time.time(), "alive": False, "since": 0.0, "kicks": [], "empty": set(), "tries": {}}
_HEAL_LOCK = threading.Lock()      # 셀 다시 시작 단추와 _pane_watch 가 같은 빈 창을 둘 다 새 창으로 바꾸지 않게
def _pane_heal(w):
    """빈 창 하나(w = {"id", "i"})를 되살린다(wt_pane.heal) → [(이름, 됐나, 창 ID, 글)] — 다른 창이 쥔 대화는 열지 않는다(제 창의 낡은 상태 줄은 뺀다)."""
    from wt_pane import heal
    with _HEAL_LOCK: return heal(TMUX, SOCK, SESS, LAYOUT_F, HOME, only={w["id"]}, used=set(_sids_in_use(w["i"])))
def _pane_watch():
    from wt_pane import rows, empty
    if os.path.exists(_AUTOREV_OFF): return
    W = rows(TMUX, SOCK, SESS)
    if W is None: _AUTOREV["empty"] = set(); return
    E = [w for w in W if empty(w)]
    ready = [w for w in E if w["id"] in _AUTOREV["empty"]]; _AUTOREV["empty"] = {w["id"] for w in E}
    now = time.time()
    for w in ready:
        tr = _AUTOREV["tries"][w["name"]] = [t for t in _AUTOREV["tries"].get(w["name"], []) if now - t < 3600]
        if len(tr) >= 4 or (tr and now - tr[-1] < (60, 300, 900)[len(tr) - 1]): continue
        tr.append(now)
        for n, ok, wid, why in _pane_heal(w): _layout_glog("빈 창 %s · %s: %s" % ("되살림" if ok else "⚠️ 못 되살림", n, why))
def _tmux_watch():
    if AGENT not in _REVIVE_AGENTS or os.path.exists(_AUTOREV_OFF): return
    alive, _n, _note = _tmux_probe(); S = _AUTOREV; now = time.time()
    if alive is None: S["since"] = 0.0; return
    if alive: S["alive"] = True; S["since"] = 0.0; S["run"] = 0; return
    if not S["since"]: S["since"] = now; return
    if now - S["since"] < 20 or (not S["alive"] and now - S["t0"] < 180): return
    S["kicks"] = [t for t in S["kicks"] if now - t < 3600]
    if len(S["kicks"]) >= 3 or S.get("run", 0) >= 6: return      # 한 시간에 셋 · 살아난 것을 한 번도 못 보면 여섯 번에서 그친다(끝없이 되풀이하지 않게)
    try: n = len(json.load(open(LAYOUT_F)))
    except Exception: n = 0
    if n < 3: return
    code, _b = _revive_go("저절로")
    if code in (200, 500): S["kicks"].append(now); S["since"] = 0.0; S["run"] = S.get("run", 0) + 1      # 부른 것은 실패해도 센다 — 2분마다 끝없이 부르지 않게
def _layout_guard(wins):
    ""
    names = [(w.get("n") or "") for w in wins]
    nameset = set(names)
    try:
        prev = json.load(open(LAYOUT_F))
        if not isinstance(prev, list): prev = []
    except Exception:
        prev = []
    pn = len(prev)
    if pn < 3:                                  # 원래 작은 구성이면 판단 근거가 약하다 → 가드 미적용
        _lay_hold["sig"] = None; _lay_hold["ticks"] = 0
        return True, ""
    if nameset and nameset.issubset({"cc", "shell"}):
        return False, "G2 폴백서명 거부(%s) prev=%d" % (",".join(sorted(nameset)), pn)
    shrink = len(wins) < pn
    # G1 — 신생 세션 유예. 갓 태어난 세션은 아직 복원 중일 수 있다(사고 시 폴백 세션이 이 상태였다).
    if shrink:
        try:
            _r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", SESS, "#{session_created}"],
                                capture_output=True, text=True, timeout=4)
            _c = int((_r.stdout or "0").strip() or 0)
            if _c and (time.time() - _c) < 120:
                return False, "G1 신생세션 %ds 축소보류 %d→%d" % (int(time.time() - _c), pn, len(wins))
        except Exception: pass
    # G3 — 급감 지연확정. 절반 이하 또는 3개 이상 감소는 같은 상태가 5분 유지될 때만 확정한다.
    #      진짜 정리는 5분 뒤에도 그대로다. 오탐 대가는 '유령 셀이 잠시 남음'으로 셀 증발보다 훨씬 가볍다.
    if shrink and (len(wins) <= pn // 2 or (pn - len(wins)) >= 3):
        if time.time() < _lay_force.get("until", 0):      # G4: 사용자가 방금 의도적으로 줄였다
            _lay_hold["sig"] = None; _lay_hold["ticks"] = 0
            return True, ""
        sig = "|".join(sorted(names))
        if _lay_hold.get("sig") == sig: _lay_hold["ticks"] = _lay_hold.get("ticks", 0) + 1
        else: _lay_hold["sig"] = sig; _lay_hold["ticks"] = 1
        if _lay_hold["ticks"] < 25:                        # 12초 × 25 ≈ 5분
            return False, "G3 급감보류 %d→%d (%d/25)" % (pn, len(wins), _lay_hold["ticks"])
        if len(wins) <= 2:
            return False, "G5 바닥거부 %d→%d (명시축소 아님)" % (pn, len(wins))
    else:
        _lay_hold["sig"] = None; _lay_hold["ticks"] = 0
    return True, ""
def _save_layout():
    # periodically dump the claude-web window layout (index/name/cwd) so a reboot can restore it.
    try:
        # tmux 1회 호출(구 3회): index/cwd/name을 탭 구분 단일 포맷으로 — 이름은 탭 포함 가능성 대비 맨 뒤 배치(maxsplit)
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{pane_current_path}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
        wins = []
        for _ln in r.stdout.splitlines():
            _pp = _ln.split("\t", 2)
            if len(_pp) < 2: continue
            if len(_pp) > 2 and _pp[2] == "🔑login": continue
            if _pp[1]: wins.append({"i": _pp[0], "n": (_pp[2] if len(_pp) > 2 else ""), "cwd": _pp[1]}); continue
            from wt_pane import saved as _wp_saved
            _pn = _pp[2] if len(_pp) > 2 else ""; _pe = _wp_saved(LAYOUT_F, _pn, _pp[0])
            if _pe and _pe.get("cwd"):
                _pw = {"i": _pp[0], "n": _pn, "cwd": _pe["cwd"], "_keep": 1}   # 저장돼 있던 줄 그대로 — 아래 갈래들이 낡은 상태 값으로 덮지 않게(9)
                if _pe.get("sid") and not _sid_headless(_pe["sid"]): _pw["sid"] = _pe["sid"]
                wins.append(_pw)
        try:
            _sd = _agent_state_load(); _sm = _sd.get("win") if isinstance(_sd.get("win"), dict) else {}
            for _w in wins:
                _e = _sm.get(_w["i"])
                if not _w.get("_keep") and isinstance(_e, dict) and _e.get("sid") and _e.get("name") == _w["n"] and _sid_kind(_e["sid"]) == "cli":
                    _w["sid"] = _e["sid"]
        except Exception:
            pass
        try:
            _prev = json.load(open(LAYOUT_F))                       # ★ 한번 잡은 sid 끈적이게: agent-state가 6h TTL로 잊어도 이전 layout의 sid를 같은 셀(index+name)에 유지 → 재부팅 복원이 --continue 충돌 대신 정확히 --resume
            _pm = {}
            for _p in (_prev if isinstance(_prev, list) else []):
                if isinstance(_p, dict) and _p.get("sid") and not _sid_headless(_p["sid"]): _pm[str(_p.get("i"))+"\t"+str(_p.get("n",""))] = _p["sid"]
            for _w in wins:
                if not _w.get("sid"):
                    _kk = str(_w["i"])+"\t"+str(_w.get("n",""))
                    if _kk in _pm: _w["sid"] = _pm[_kk]
            _on = [str(_p.get("n", "")) for _p in (_prev if isinstance(_prev, list) else []) if isinstance(_p, dict)]; _nn = [str(_w.get("n", "")) for _w in wins]
            for _p in (_prev if isinstance(_prev, list) else []):
                if not (isinstance(_p, dict) and _p.get("sid") and not _sid_headless(_p["sid"])): continue
                _pn1 = str(_p.get("n", ""))
                if not _pn1 or _on.count(_pn1) != 1 or _nn.count(_pn1) != 1: continue
                _w1 = wins[_nn.index(_pn1)]
                if not _w1.get("sid") and str(_w1.get("cwd", "")) == str(_p.get("cwd", "")): _w1["sid"] = _p["sid"]
            _pi = {str(_p.get("i")): _p for _p in (_prev if isinstance(_prev, list) else []) if isinstance(_p, dict)}
            _ni = {str(_w.get("i")): _w for _w in wins}
            if _pi and set(_pi) == set(_ni):
                _chg = [_k for _k in _ni if str(_pi[_k].get("n", "")) != str(_ni[_k].get("n", ""))]
                if len(_chg) == 1:
                    _k = _chg[0]; _pe = _pi[_k]; _ne = _ni[_k]
                    if _pe.get("sid") and not _ne.get("sid") and str(_pe.get("cwd", "")) == str(_ne.get("cwd", "")) and not _sid_headless(_pe["sid"]):
                        _ne["sid"] = _pe["sid"]
                        try: _layout_glog("RENAME-SID 창%s '%s'→'%s' sid 승계" % (_k, _pi[_k].get("n",""), _ni[_k].get("n","")))
                        except Exception: pass
        except Exception:
            pass
        try:
            _rsid = {}
            for _x in _relay_load():
                if _x.get("st") == "codex" and _x.get("sid") and _x.get("name"): _rsid.setdefault(_x["name"], []).append(_x["sid"])
            _nms = [str(_w.get("n", "")) for _w in wins]
            for _w in wins:
                _ss = _rsid.get(str(_w.get("n", "")))
                if _ss and len(_ss) == 1 and _nms.count(str(_w.get("n", ""))) == 1: _w["sid"] = _ss[0]
        except Exception:
            pass
        try:
            _cur = [_w.get("sid") for _w in wins if _w.get("sid")]
            for _w in wins:
                if not _w.get("sid"): continue
                _nf = _follow_continued(_w["sid"])
                if _nf != _w["sid"] and _nf not in _cur: _w["sid"] = _nf; _cur.append(_nf)   # ⛔다른 창이 이미 쥔 sid 로는 옮기지 않는다(아래 중복 제거가 둘 다 지운다)
        except Exception:
            pass
        _seen = {}
        for _w in wins:
            _s = _w.get("sid")
            if _s: _seen.setdefault(_s, []).append(_w)
        for _s, _ws in _seen.items():
            if len(_ws) > 1:
                _live = [x for x in _ws if not x.get("_keep")]
                _drop = [x for x in _ws if x.get("_keep")] if len(_live) == 1 else _ws   # 빈 창에 남겨 둔 줄과 산 셀 하나가 겹치면 산 셀 것이 맞다(9)
                for _w in _drop: _w.pop("sid", None)
                try: _layout_glog("DUP-SID %s ← %s (%s)"
                                  % (_s[:8], ",".join((x.get("n") or "?") for x in _ws), "빈 창 줄만 sid 제거" if _drop is not _ws else "전부 sid 제거: 틀린 resume보다 신규가 안전"))
                except Exception: pass
        for _w in wins: _w.pop("_keep", None)
        if wins:
            _new = json.dumps(wins)
            try:
                if open(LAYOUT_F).read() == _new: return   # 무변화면 디스크 재기록 스킵(12초 주기 상주 쓰기 제거)
            except Exception: pass
            _ok, _why = _layout_guard(wins)                # ★잘못된 저장은 영구 손실 → 의심스러우면 보류
            if not _ok:
                _layout_glog(_why); return
            if _why == "" and _lay_lastlog.get("why"):     # 보류가 풀린 순간도 남긴다(관측용)
                _layout_glog("정상저장 재개 %d창" % len(wins)); _lay_lastlog["why"] = ""
            try:
                if os.path.exists(LAYOUT_F): _put_file(LAYOUT_PREV, open(LAYOUT_F).read())   # L1: 직전본 1세대 보존
            except Exception: pass
            if not _put_file(LAYOUT_F, _new): _layout_glog("저장 실패(디스크?) · 옛 목록 그대로 둠")
    except Exception:
        pass

_RLPICK_OFF = os.path.join(HOME, ".kkc-code", "wt-ratelimit-pick-off")
_rlpick_seen = {}   # 창 ID -> 이미 처리한 기다리기 선택지 이름(실패해도 같은 창·같은 이름은 다시 안 누른다)

def _rlpick_tail(wi, n=20):
    try:
        cp = subprocess.run([TMUX, "-L", SOCK, "capture-pane", "-p", "-t", SESS + ":" + wi],
                            capture_output=True, text=True, timeout=4)
        if cp.returncode != 0: return ""
        return "\n".join(cp.stdout.split("\n")[-n:])
    except Exception: return ""

def _ratelimit_pick_wait():
    if os.path.exists(_RLPICK_OFF): return
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
    except Exception: return
    live = set()
    for _ln in r.stdout.splitlines():
        _pp = _ln.split("\t", 2)
        if len(_pp) != 3 or not _pp[0].isdigit(): continue
        wi, wid, wname = _pp; live.add(wid)
        if wid in _RL_FOLLOW: continue          # ⇄ 여러 셀 바꾸기가 따라가는 셀 — 그쪽이 고르고 남은 명령을 버린다(둘이 같은 창에 키를 보내지 않게)
        if _resv_armed(wname): continue        # ⏰ 한도 걸리면 바꾸기 예약이 걸린 셀 — 기다리지 말고 예약이 계정을 바꾼다(_resv_tick)
        if _relay_held(wname): continue        # 🤖 codex 가 판을 쥔 셀 — Claude 화면 문구를 볼 곳이 아니다(codex 출력에 같은 글이 나올 수 있다) · Claude 가 돌아온 뒤(인계 대기)엔 예전처럼
        try:
            md = _rl_modal(wid)
            if not md:
                _rlpick_seen.pop(wid, None); continue    # 창이 사라졌다 → 다음 번엔 다시 처리할 수 있다
            key = (md["key"] or "대기 중")[:80]
            if _rlpick_seen.get(wid) == key: continue    # 이 창은 이미 한 번 시도했다(실패해도 되풀이 금지)
            if md["dont"]: _rlpick_seen[wid] = key; continue   # 이미 기다리는 중(사람이 다시 연 창) — 손대지 않는다
            if _bulk_boot_busy(wid): continue          # 다시 띄운 셀 — resume-cell 의 effort 넣기 셸이 아직 돈다 · 끝난 뒤 다음 주기에(위 주석)
            _rlpick_seen[wid] = key
            res, _k = _rl_pick_wait(wid, md)
            ok = res == "ok"
            try: OPLOG.append({"t": int(time.time()), "m": "RL", "p": "창%s 한도 선택창 「기다렸다 자동 재개」 %s" % (wi, {"ok": "고름", "nomark": "고름(자동 재개 표시 안 보임)", "moved": "커서 이동 확인 실패 — Enter 안 침", "stay": "Enter 뒤에도 창 그대로", "nowait": "선택지 없음"}.get(res, res)), "c": 0 if ok else 1})
            except Exception: pass
            if ok:
                try: _alert_push("🔢 리밋 자동선택", "창%s %s — 「여기서 기다렸다 자동 재개」를 골랐어요 · %s" % (wi, wname[:20], _rl_when(key)), tag="kkc-rlpick-" + wi, url="/?m=%s&w=%s" % (MACHINE, wi))
                except Exception: pass
        except Exception: pass
    for w in [w for w in _rlpick_seen if w not in live]: _rlpick_seen.pop(w, None)
_FBSW_OFF = os.path.join(HOME, ".kkc-code", "wt-fable-switch-off")
_FBSW_TO  = os.path.join(HOME, ".kkc-code", "wt-fable-switch-to")    # 갈아탈 모델(기본 opus)
_FBSW_MSG = os.path.join(HOME, ".kkc-code", "wt-fable-switch-msg")   # 이어가기 문구(기본 '이어서 해줘')
_fbsw_seen = {}   # win -> 이미 처리한 키
_FB_LIMIT = re.compile(
    r"reached your Fable(?:\s*\d[\w.]*)? limit"      # 실측 본문(버전 표기 있든 없든)
    r"|used your included Fable(?:\s*\d[\w.]*)? usage"
    r"|Switch models to keep working"
    r"|switch models with /model")
# ★신용 소모 '선택지'만 잡는다. NEVER 여기에 `/usage-credits` 를 넣지 말 것 —
#   그 단어는 **평범한 안내문에도 들어 있어**("Run /usage-credits to continue or switch models with /model")
#   대화상자가 아닌데 Esc 를 보내게 되고, 작업 중인 셀이면 그 Esc 가 턴을 끊는다.
_FB_CREDIT = re.compile(r"Continue with Fable|Yes, re-enable and continue")
_FB_DIALOG = re.compile(r"(?i:Enter to confirm)|❯\s*\d\.\s")
_FB_SETOK  = re.compile(r"Set model to|Now using|model set to", re.I)   # 전환 성공의 긍정 증거

def _fbsw_target():
    v = ""
    try: v = open(_FBSW_TO, encoding="utf-8").read().strip()
    except Exception: pass
    return v if v in ("opus", "sonnet", "haiku", "fable") else "opus"

_FBSW_MIN_WEEK = 45    # 폴백(전 모델 주간): 이 미만이면 Fable 몫(주간 50%)이 남아 있다 = 한도일 리 없다
_FBSW_MIN_FABLE = 90   # ★정본(Fable 전용 주간): 그 통을 직접 보므로 임계를 높게 잡는다

def _fbsw_prof(wname):
    """그 창이 쓰는 프로필 라벨. 핀이 없으면 active. 모르면 ""."""
    base = os.path.join(HOME, ".kkc-code", "cc-profiles")
    mapf = os.path.join(base, "cc-cell-profiles.map")
    try:
        for l in (open(mapf, encoding="utf-8") if os.path.exists(mapf) else []):
            if l.startswith("#"): continue
            pp = l.rstrip("\n").split("\t")
            if len(pp) >= 2 and pp[0].strip() == wname: return pp[1].strip()
    except Exception: pass
    try: return open(os.path.join(base, "active"), encoding="utf-8").read().strip()
    except Exception: return ""

def _fbsw_stale_window(iso):
    """resets_at 이 이미 지났으면 그 퍼센트는 **지난 창의 값**이다(캐시가 리셋을 못 따라간 것).
    나이(분)로 자르지 않는 이유: 한도에 걸려 멈춘 셀은 요청을 못 보내 캐시가 늙는데,
    바로 그때가 이 게이트가 열려야 하는 순간이다. 나이 상한을 두면 필요한 순간에만 침묵한다."""
    try:
        import datetime as _dt
        return _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() < time.time()
    except Exception:
        return False

def _fbsw_gate(wname):
    ""
    prof = _fbsw_prof(wname)
    if not prof: return False, "프로필 불명"
    lb = _limit_buckets(os.path.join(HOME, ".kkc-code", "cc-profiles", prof))
    if not lb: return False, "%s 사용량 못 읽음" % prof
    age = int(max(0, time.time() - (lb.get("fetchedAtMs") or 0) / 1000.0) / 60)
    fb = lb.get("fable")
    if fb and fb.get("pct") is not None:
        if _fbsw_stale_window(fb.get("resets_at")):
            return False, "%s Fable주간 캐시가 리셋 이후 것(%d분 전 수집) — 판단 보류" % (prof, age)
        p = int(fb["pct"])
        if (fb.get("sev") or "normal") != "normal" or p >= _FBSW_MIN_FABLE:
            return True, "%s Fable주간 %d%%/%s (%d분 전 수집)" % (prof, p, fb.get("sev") or "?", age)
        return False, "%s Fable주간 %d%% < %d%% — 오탐" % (prof, p, _FBSW_MIN_FABLE)
    wa = lb.get("weekly_all") or {}
    if wa.get("pct") is None: return False, "%s 주간 통 없음" % prof
    p = int(wa["pct"])
    if p >= _FBSW_MIN_WEEK:
        return True, "%s 전모델주간 %d%% (Fable 통 없는 계정 · 폴백)" % (prof, p)
    return False, "%s 전모델주간 %d%% < %d%% — 오탐" % (prof, p, _FBSW_MIN_WEEK)

def _fbsw_msg():
    try:
        v = open(_FBSW_MSG, encoding="utf-8").read().strip()
        if v: return v
    except Exception: pass
    return "이어서 해줘 (한도로 모델을 바꾼 뒤 자동으로 보낸 말 · 사용자 답을 기다리던 일이면 진행하지 말고 그 질문만 다시)"

_CDX_PEND = os.path.expanduser("~/.claude/work-status/codex-pending")
_CDX_OFF  = os.path.expanduser("~/.claude/work-status/.codex-resume-off")

def _codex_resume_tick():
    if os.path.exists(_CDX_OFF): return
    try: files = [f for f in sorted(os.listdir(_CDX_PEND)) if f.endswith(".json")]
    except Exception: return
    for fn in files:
        fp = os.path.join(_CDX_PEND, fn)
        try:
            rec = json.load(open(fp, encoding="utf-8"))
            if not rec.get("auto") or not rec.get("sid"): continue          # 주간 한도·꺼짐은 손대지 않는다
            if time.time() < float(rec.get("resume_at") or 0): continue     # 아직 리셋 전
            if float(rec.get("launched_at") or 0) > time.time() - 3600: continue  # 이미 돌고 있다(최대 45분 작업)
            n = int(rec.get("tries") or 0) + 1
        except Exception: continue
        if n > 3:
            try: os.replace(fp, fp + ".gaveup")
            except Exception: pass
            try: OPLOG.append({"t": int(time.time()), "m": "CX", "p": "codex 이어받기 3회 실패 — 포기 %s" % fn, "c": 1})
            except Exception: pass
            continue
        rec["tries"] = n; rec["launched_at"] = time.time()
        if not _put_file(fp, json.dumps(rec, ensure_ascii=False, indent=1)): continue   # 먼저 적는다 — 죽어도 무한 재시도가 안 되게
        try:
            subprocess.Popen(["python3", os.path.expanduser("~/.kkc-code/detach-run.py"),
                              "python3", os.path.expanduser("~/.kkc-code/codex-resume.py"), fp],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            OPLOG.append({"t": int(time.time()), "m": "CX", "p": "codex 한도 보류분 이어받기 시작(%d회차) %s" % (n, (rec.get("sid") or "")[:8]), "c": 0})
        except Exception:
            try: OPLOG.append({"t": int(time.time()), "m": "CX", "p": "codex 이어받기 기동 실패 %s" % fn, "c": 1})
            except Exception: pass

def _fable_limit_switch():
    if os.path.exists(_FBSW_OFF): return
    tgt, msg = _fbsw_target(), _fbsw_msg()
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_id}\t#{window_name}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
    except Exception: return
    for _ln in r.stdout.splitlines():
        _pp = _ln.split("\t", 2)
        if not (len(_pp) >= 2 and _pp[0].isdigit() and re.fullmatch(r"@\d+", _pp[1])): continue
        wi, wid, wname = _pp[0], _pp[1], (_pp[2] if len(_pp) > 2 else "")
        tw = SESS + ":" + wid                  # tmux 대상 「세션:@창ID」 — 번호가 밀려도 그 창이다
        if _resv_armed(wname): continue        # ⏰ 예약이 걸린 셀은 예약이 계정째 바꾼다(둘이 같은 셀을 동시에 만지지 않게)
        if _relay_held(wname): continue        # 🤖 codex 가 판을 쥔 셀 — Claude 화면 문구를 볼 곳이 아니다(codex 출력에 같은 글이 나올 수 있다) · Claude 가 돌아온 뒤(인계 대기)엔 예전처럼
        try:
            tail = _rlpick_tail(wid, 28)
            if not _FB_LIMIT.search(tail):
                _fbsw_seen.pop(wid, None)         # 상태 사라짐 → 다음에 다시 처리 가능
                continue
            if "esc to interrupt" in tail: continue
            # ★독립 신호 게이트 — 화면 문자열만으로는 행동하지 않는다.
            #   내 대화에 한도 문구가 인용돼도 계정 사용량은 못 속인다.
            _ok, _why = _fbsw_gate(wname)
            if not _ok:
                try: OPLOG.append({"t": int(time.time()), "m": "FB", "p": "창%s 한도문구 보이나 %s — 무시" % (wi, _why), "c": 1})
                except Exception: pass
                continue
            key = (_FB_LIMIT.search(tail).group(0) or "")[:50]
            if _fbsw_seen.get(wid) == key: continue
            _copy_mode_off(tw)                    # 📜 위로 올려 둔 창이면 키가 copy-mode 로 간다
            if _input_box(tw):
                if _fbsw_seen.get(wid) != key + "|글":   # 기록은 한 번만(처리 표시가 아니다 — 글이 비면 바로 친다)
                    _fbsw_seen[wid] = key + "|글"
                    try: OPLOG.append({"t": int(time.time()), "m": "FB", "p": "창%s Fable한도 — 입력줄에 쓰던 글이 있어 기다림" % wi, "c": 1})
                    except Exception: pass
                continue
            _lk = _tgt_lock(wid)                  # 🔒 대화 보기 보내기(같은 창 ID 자물쇠)와 섞이지 않게 — 못 잡으면 다음 틱에
            if not _lk.acquire(timeout=0.5): continue
            try:
                _fbsw_seen[wid] = key
                _fbsw_type(wi, wid, wname, tw, tail, tgt, msg)
            finally: _lk.release()
        except Exception: pass

def _fbsw_type(wi, wid, wname, tw, tail, tgt, msg):
    """_fable_limit_switch 의 치는 부분 — 그 셀 자물쇠를 쥔 채, 전부 창 ID 대상(tw)으로."""
    K = lambda *a: subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tw] + list(a), timeout=4)
    # ② **대화상자가 실제로 열려 있을 때만** 고르지 않고 Esc로 닫는다(신용 소모 항목 오확정 방지).
    #    평범한 안내문에 Esc 를 보내면 작업 중인 턴을 끊는다 — 그래서 조건은 대화상자 앵커만.
    if _FB_DIALOG.search(tail) or _FB_CREDIT.search(tail):
        K("Escape")
        time.sleep(0.8)
        tail = _rlpick_tail(wid, 28)
        if _FB_DIALOG.search(tail):        # 안 닫혔으면 손대지 않는다
            try: OPLOG.append({"t": int(time.time()), "m": "FB", "p": "창%s Fable한도 대화상자 안 닫힘 — 손대지 않음" % wi, "c": 1})
            except Exception: pass
            return
    # ③ 모델 전환
    K("/model " + tgt)
    time.sleep(0.5)
    K("Enter")
    # 캐시 확인창("Switch model?")이 뜨면 기본 선택(1=Yes)으로 확정
    for _ in range(12):
        time.sleep(1)
        if "Switch model?" in _rlpick_tail(wid, 24):
            K("Enter")
            break
    time.sleep(1.5)
    after = _rlpick_tail(wid, 28)
    ok = bool(_FB_SETOK.search(after)) and not _FB_DIALOG.search(after)
    if not ok:
        try: OPLOG.append({"t": int(time.time()), "m": "FB", "p": "창%s /model %s 후에도 한도 화면 잔존 — 이어가기 안 넣음" % (wi, tgt), "c": 1})
        except Exception: pass
        return
    # ④ 전환이 확인된 뒤에만 이어가기 문구
    K("-l", "--", msg[:-1] + "\\;" if msg.endswith(";") else msg)
    time.sleep(0.5)
    K("Enter")
    try: OPLOG.append({"t": int(time.time()), "m": "FB", "p": "창%s Fable한도 → /model %s 전환 후 '%s'" % (wi, tgt, msg[:24]), "c": 0})
    except Exception: pass
    try: _alert_push("🎴 Fable 한도 — 모델 전환", "창%s %s — /model %s 로 바꾸고 이어가게 했어요" % (wi, wname[:20], tgt), tag="kkc-fbsw-" + wid,
                     url="/?m=%s&w=%s&wid=%s&n=%s" % (MACHINE, wi, urllib.parse.quote(wid, safe=""), urllib.parse.quote(wname, safe="")))
    except Exception: pass

def _tmux_winmap():
    """현재 tmux 창 index→name. 실패 시 None(청소 로직은 None이면 아무것도 안 지움 — tmux 일시 장애로 오삭제 방지)."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_index}\t#{window_name}"], capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return None
        out = {}
        for ln in r.stdout.splitlines():
            pp = ln.split("\t", 1)
            if pp and pp[0].isdigit(): out[pp[0]] = (pp[1] if len(pp) > 1 else "")
        return out
    except Exception: return None
def _reconcile_state():
    ""
    wm = _tmux_winmap()
    if wm is None: return
    name_to_idx = {}
    for i, n in wm.items():
        name_to_idx.setdefault(n, []).append(i)
    with AGENT_STATE_LOCK:
        d = _agent_state_load()
        w = d.get("win") if isinstance(d.get("win"), dict) else None
        if w:
            new = {}; changed = False
            for wi, e in w.items():
                if not isinstance(e, dict): changed = True; continue
                nm = e.get("name") or ""
                if wm.get(wi) == nm and wi not in new:
                    new[wi] = e; continue
                cand = [i for i in name_to_idx.get(nm, []) if i not in new]
                if len(cand) == 1 and nm:
                    new[cand[0]] = e; changed = True   # 재번호 이동 — sid·상태가 셀을 따라감
                else:
                    changed = True                      # 사라진/모호한 창 — 유령 제거(훅이 살아있으면 곧 재기록)
            if changed:
                d["win"] = new; _agent_state_save(d)
_NUMS_LOCK = threading.Lock()   # 주기(_scheduler)와 요청 스레드가 같은 임시 파일을 함께 쓰지 않게
def _win_nums_sync(now=False):
    ""
    with _NUMS_LOCK:
        try: _reconcile_state()   # renumber-windows on: 창 하나 닫힐 때마다 index가 밀림 — index 키 저장소(훅상태)를 이름 기준으로 재매핑/청소(유령·오상속)
        except Exception: pass
        try: _save_layout()       # ★반드시 reconcile 뒤에 — 순서가 반대면 밀린 index의 남의 sid가 layout에 1틱 도장됨(감사 적발)
        except Exception: pass
    if now:
        try: _cm_forget()
        except Exception: pass
def _consistency_check():
    """생명주기 불변식 검사 → [{lv:'warn'|'bad', msg}] (상태점검 시트 표시용). 빈 리스트=정상.
    reconcile(12s)·자가치유(부팅)가 즉시 고치는 항목이 여기 지속 표시되면 그 자체가 버그 신호."""
    out = []
    base = _PROF_DIR
    profs = set(_list_profiles())
    wm = _tmux_winmap() or {}
    names = set(wm.values())
    try:
        al = _prof_active_label()
        if al and al not in profs: out.append({"lv": "bad", "msg": "활성 프로필 '%s' 디렉토리 없음" % al})
    except Exception: pass
    try:
        for _lb in sorted(profs):
            _miss = [_f for _f in ("CLAUDE.md", "skills")   # 공개판: 규칙집은 프로필에 잇지 않는다
                     if not os.path.exists(os.path.join(_prof_dir(_lb), _f))]
            if _miss:
                out.append({"lv": "bad", "msg": "프로필 '%s' 하네스 누락: %s (그 셀들이 헌장 없이 구동 — 부팅 자가치유가 복구)" % (_lb, ",".join(_miss))})
    except Exception: pass
    try:
        _ns = 0
        try: _ns = len(_push_load())
        except Exception: pass
        if not os.path.exists(PUSH_SEND_JS):   # 공개판: 텔레그램 없음 · 폰 알림은 웹푸시 하나라 없어도 경고까지만(쓰지 않는 사람도 있다)
            out.append({"lv": "warn", "msg": "웹푸시 발송기(push-send.mjs)가 없어 셀 완료 알림이 폰으로 안 간다. 설치 도구를 다시 돌릴 것"})
        elif _ns == 0:
            out.append({"lv": "warn", "msg": "웹푸시 구독 0: 셀 완료 알림을 폰에서 못 받는다. 받으려면 허브 설정에서 '알림 켜기'를 누를 것"})
    except Exception: pass
    arch_names = set()
    try:
        arch = _arch_load()
        for e in arch:
            arch_names.add(e.get("name", ""))
            if e.get("prof") and e["prof"] not in profs:
                out.append({"lv": "warn", "msg": "보관 '%s'의 계정 '%s' 없음(복원 시 활성 계정으로)" % (e.get("name"), e.get("prof"))})
    except Exception: pass
    try:
        mapf = os.path.join(base, "cc-cell-profiles.map")
        for l in (open(mapf, encoding="utf-8") if os.path.exists(mapf) else []):
            s = l.rstrip("\n")
            if s.lstrip().startswith("#"): continue
            pp = s.split("\t")
            if len(pp) < 2 or not pp[0]: continue
            if "#" in pp[1]:
                out.append({"lv": "bad", "msg": "핀 '%s' 줄 뒤 코멘트 — 프로필이 '%s' 로 통째로 읽힌다(코멘트를 지울 것)" % (pp[0], pp[1].strip())})
                continue
            if pp[1] not in profs: out.append({"lv": "bad", "msg": "핀 '%s'→'%s' 프로필 없음(재시작 시 깨짐)" % (pp[0], pp[1])})
            elif pp[0] not in names and pp[0] not in arch_names: out.append({"lv": "warn", "msg": "고아 핀 '%s'(창/보관에 없음)" % pp[0]})
    except Exception: pass
    try:
        d = _agent_state_load(); w = d.get("win") if isinstance(d.get("win"), dict) else {}
        for wi, e in (w or {}).items():
            if isinstance(e, dict) and wm and wm.get(wi) != (e.get("name") or ""):
                out.append({"lv": "warn", "msg": "훅상태 유령 win%s '%s'(reconcile 지연?)" % (wi, e.get("name", ""))})
    except Exception: pass
    try:
        g = json.load(open(os.path.join(HOME, ".claude", "settings.json")))
        if g.get("hooks"):
            for label in profs:
                try:
                    s = json.load(open(os.path.join(base, label, "settings.json")))
                    if "hooks" not in s: out.append({"lv": "warn", "msg": "프로필 '%s' hooks 없음(자가치유 실패?)" % label})
                except Exception: out.append({"lv": "warn", "msg": "프로필 '%s' settings.json 없음" % label})
    except Exception: pass
    try:
        cur = subprocess.run([TMUX, "-L", SOCK, "show-environment", "-g", "CLAUDE_CONFIG_DIR"], capture_output=True, text=True, timeout=4).stdout.strip()
        if cur.startswith("CLAUDE_CONFIG_DIR="):
            _p = cur.split("=", 1)[1]
            if _p and not os.path.isdir(_p): out.append({"lv": "bad", "msg": "tmux 전역 CONFIG_DIR이 없는 경로(새 셀 깨짐): " + _p[-30:]})
    except Exception: pass
    try:   # 보관 sid ↔ 라이브 layout sid 중복 = 복원 시 남의 대화 포크(실오염 실적발)
        lay = json.load(open(LAYOUT_F)) if os.path.exists(LAYOUT_F) else []
        live = {w.get("sid"): w.get("n") for w in lay if isinstance(w, dict) and w.get("sid")}
        for e in (_arch_load() or []):
            if e.get("sid") and e["sid"] in live and live[e["sid"]] != e.get("name"):
                out.append({"lv": "bad", "msg": "보관 '%s' sid가 라이브 '%s'와 중복(복원=대화 포크)" % (e.get("name"), live[e["sid"]])})
    except Exception: pass
    try:   # 반쪽 프로필(디렉토리는 있으나 미로그인) = switch 시 함대 마비
        for label in profs:
            m = _prof_meta(label)
            if not m.get("email"): out.append({"lv": "warn", "msg": "프로필 '%s' 미로그인(전환 시 로그아웃 claude로 재시작)" % label})
    except Exception: pass
    try:   # 메타 캐시 드리프트: 표시 email(메타) ≠ 실계정(oauthAccount) = 모니터/시트가 엉뚱한 계정 표시(자가치유가 부팅 때 고치지만 그 사이 표면화)
        for label in profs:
            pj = os.path.join(base, label, ".claude.json"); mp = _prof_meta_path(label)
            real = ((json.load(open(pj)).get("oauthAccount") or {}).get("emailAddress")) if os.path.exists(pj) else None
            try: meta = json.load(open(mp)).get("email")
            except Exception: meta = None
            if real and meta and meta != real: out.append({"lv": "warn", "msg": "'%s' 메타 드리프트(표시 %s ≠ 실계정 %s)" % (label, meta, real)})
    except Exception: pass
    try:
        import sys as _sv
        _mm = _sv.version_info[:2]
        if _mm < (3, 12):
            out.append({"lv": "warn", "msg": "webhub 런타임 %d.%d · 기대 3.12 이상(지원 끝난 버전) · 실행 파일 %s"
                                             % (_mm[0], _mm[1], _sv.executable)})
    except Exception: pass
    return out[:12]


_MODEL_ALIAS = ("opus", "sonnet", "fable", "haiku")          # `claude --help` 실측 별칭


_AG_CACHE = {"t": 0, "d": None}
_AG_WFNAME = {}            # 워크플로 실행 ID → (이름, 요약) · 못 찾으면 ("", "") — 한 번 찾은 것은 다시 안 찾는다
_AG_QUIET = 1800           # 이보다 오래 아무 기록이 없으면 끝났거나 죽은 것으로 본다(긴 명령 하나를 기다리는 에이전트를 빼지 않을 만큼)
_AG_WF_RE = re.compile(r'Workflow launched in background\. Task ID: \w+\\nSummary: (.*?)\\nTranscript dir: [^"\\]*/(wf_[0-9a-f]{8}-[0-9a-f]{3})\\n'
                       r'(?:Script file: [^"\\]*/([^/"\\]+?)-wf_[0-9a-f]{8}-[0-9a-f]{3}\.js)?')

def _ag_born(p):
    try:
        st = os.stat(p); return getattr(st, "st_birthtime", 0) or st.st_mtime
    except Exception: return 0

def _ag_tail(p, n=131072):
    """에이전트 기록 꼬리 → (끝났나, 컨텍스트 토큰). 끝 = 마지막 user·assistant 기록이 tool_use 없는 end_turn 응답."""
    try:
        sz = os.path.getsize(p)
        with open(p, "rb") as f:
            f.seek(max(0, sz - n)); t = f.read().decode("utf-8", "replace")
    except Exception: return False, 0
    fin = None; tok = 0
    for ln in reversed(t.split(chr(10))):
        if '"assistant"' not in ln and '"user"' not in ln: continue
        try: o = json.loads(ln)
        except Exception: continue
        ty = o.get("type")
        if ty not in ("user", "assistant"): continue
        m = o.get("message") or {}
        if fin is None:
            c = m.get("content")
            fin = (ty == "assistant" and m.get("stop_reason") == "end_turn"
                   and not (isinstance(c, list) and any(isinstance(x, dict) and x.get("type") == "tool_use" for x in c)))
        if ty == "assistant":
            u = m.get("usage") or {}
            if "input_tokens" in u:
                tok = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
                break
    return bool(fin), tok

def _ag_wf_names(tp, need):
    """본 기록(tp) 꼬리에서 워크플로 띄운 결과를 찾아 _AG_WFNAME 을 채운다 — 4MB 에서 못 찾으면 24MB 한 번 더, 그래도 없으면 ("","")로 남겨 다시 안 찾는다."""
    if len(_AG_WFNAME) > 5000: _AG_WFNAME.clear()
    left = set(need)
    try: sz = os.path.getsize(tp)
    except Exception: sz = 0
    for span in (4000000, 24000000):
        if not left or not sz: break
        try:
            with open(tp, "rb") as f:
                f.seek(max(0, sz - span)); t = f.read().decode("utf-8", "replace")
        except Exception: break
        for m in _AG_WF_RE.finditer(t):
            rid = m.group(2)
            if rid in left: _AG_WFNAME[rid] = ((m.group(3) or "")[:60], (m.group(1) or "")[:120]); left.discard(rid)
        if sz <= span: break
    for rid in left: _AG_WFNAME[rid] = ("", "")

def _cell_agents():
    """셀마다 지금 도는 하위 에이전트·워크플로 — [{i, n, sid, items:[…]}] (도는 것이 있는 셀만 · 5초 기억).
    item: k="ag"(하위 에이전트: name=설명·type·bg) | k="wf"(워크플로: name·sum=요약·step=지금 단계 이름·done/total=끝난/시작한 에이전트)
          · t0=시작 epoch · last=마지막 기록 epoch · tok=컨텍스트 토큰. 셀↔세션은 🧠 칸과 같은 판정(_cell_models)을 쓴다."""
    import glob as _g
    now = time.time()
    if now - _AG_CACHE["t"] < 5 and _AG_CACHE["d"] is not None: return _AG_CACHE["d"]
    try: cms = _cell_models()
    except Exception: cms = []
    try: pst = _pane_start_ts()
    except Exception: pst = {}
    out = []
    for r in cms:
        sid8 = str(r.get("sid") or "")
        if not re.fullmatch(r"[0-9a-f]{8}", sid8): continue
        sdirs = [d for d in _g.glob(os.path.join(HOME, ".claude", "projects", "*", sid8 + "-*")) if os.path.isdir(d)]
        if not sdirs: continue
        ps = pst.get(str(r.get("i"))) or 0
        items = []
        for sd in sdirs:
            need = []
            for mp in _g.glob(os.path.join(sd, "subagents", "agent-*.meta.json")):
                jp = mp[:-len(".meta.json")] + ".jsonl"
                try: last = os.path.getmtime(jp)
                except Exception: continue
                if now - last > _AG_QUIET or last < ps: continue
                fin, tok = _ag_tail(jp)
                if fin: continue
                try: meta = json.load(open(mp, encoding="utf-8"))
                except Exception: meta = {}
                items.append({"k": "ag", "id": os.path.basename(jp)[6:-6][:24], "name": str(meta.get("description") or "")[:80],
                              "type": str(meta.get("agentType") or "")[:40], "bg": 1 if meta.get("requestShape") == "background" else 0,
                              "t0": int(_ag_born(jp)), "last": int(last), "tok": tok})
            for wd in _g.glob(os.path.join(sd, "subagents", "workflows", "wf_*")):
                rid = os.path.basename(wd)
                if any(os.path.exists(os.path.join(s, "workflows", rid + ".json")) for s in sdirs): continue   # 끝남(completed·killed·failed)
                try: fs = os.listdir(wd)
                except Exception: continue
                last = 0
                for fn in fs:
                    try: last = max(last, os.path.getmtime(os.path.join(wd, fn)))
                    except Exception: pass
                if now - last > _AG_QUIET or last < ps: continue
                st, rs = [], set()
                try:
                    for ln in open(os.path.join(wd, "journal.jsonl"), encoding="utf-8"):
                        try: j = json.loads(ln)
                        except Exception: continue
                        if j.get("type") == "started": st.append(j)
                        elif j.get("type") == "result": rs.add(j.get("agentId"))
                except Exception: pass
                cur = [j for j in st if j.get("agentId") not in rs]
                tok = sum(_ag_tail(os.path.join(wd, fn), 65536)[1] for fn in fs if fn.startswith("agent-") and fn.endswith(".jsonl"))
                if rid not in _AG_WFNAME: need.append(rid)
                items.append({"k": "wf", "id": rid, "name": "", "sum": "", "step": str(((cur or st or [{}])[-1]).get("label") or "")[:60],
                              "done": sum(1 for j in st if j.get("agentId") in rs), "total": len(st),
                              "t0": int(_ag_born(wd)), "last": int(last), "tok": tok})
            if need: _ag_wf_names(sd + ".jsonl", need)
        for it in items:
            if it["k"] == "wf": it["name"], it["sum"] = _AG_WFNAME.get(it["id"], ("", ""))
        if items:
            items.sort(key=lambda x: x["t0"])
            out.append({"i": r.get("i"), "n": r.get("n"), "sid": sid8, "items": items})
    _AG_CACHE["t"] = time.time(); _AG_CACHE["d"] = out
    return out







def _rename_follow(old, new, wid=""):
    ""
    try:
        with _AC_LOCK:
            d = _ac_load(); ch = False
            if old in d["cells"]: d["cells"][new] = d["cells"].pop(old); ch = True
            seen = d.get("seen")
            if isinstance(seen, list) and old in seen:               # 끈 셀(cells 에 없고 seen 에만 있다)도 새 이름이 「이미 본 이름」이 돼야 다시 안 걸린다
                d["seen"] = [new if x == old else x for x in seen if x != new]; ch = True
            if ch: _ac_save(d)
    except Exception: pass
    try:
        with _RESV_LOCK:
            lst = _resv_load(); ch = False
            for x in lst:
                if x.get("st") == "armed" and x.get("name") == old and (not wid or not x.get("wid") or x.get("wid") == wid):
                    x["name"] = new; ch = True
            if ch: _resv_save(lst)
    except Exception: pass

_UC_D = os.path.join(os.path.dirname(JOBS), "webterm-uclick")
_UC_LOCK = threading.Lock()
_UC_KEY = re.compile(r"#[A-Za-z][A-Za-z0-9_-]{0,39}(?:>[a-z][a-z0-9]{0,15})?(?::(?:mini|mac|pro))?"
                     r"|ab:[A-Za-z][A-Za-z0-9_-]{0,39}(?::[a-z]{1,12}){0,3}|ac:[A-Za-z][A-Za-z0-9_-]{0,39}"
                     r"|lag:(?:rec|draw|vid|aud|sw|swc|swd|swx)-[a-z0-9]{2,12}"
                     r"|pk:(?:off|flip|redraw)-[a-z0-9]{2,12}"
                     r"|rot:(?:lk|fl|un|bk|bu)-(?:port|land)")
def _uc_add(k, dev="d", day=None):
    """허브가 묶어 보낸 {열쇠: 횟수} 를 그날 파일에 더한다. → 더한 열쇠 수(받을 것이 없으면 0)"""
    if not isinstance(k, dict) or not k: return 0
    dev = "p" if dev == "p" else "d"
    add = {}
    for key, n in list(k.items())[:200]:
        if not isinstance(key, str) or not _UC_KEY.fullmatch(key): continue
        if isinstance(n, bool) or not isinstance(n, int) or n < 1: continue
        add[key] = min(n, 500)
    if not add: return 0
    p = os.path.join(_UC_D, (day or time.strftime("%Y-%m-%d")) + ".json")
    with _UC_LOCK:
        try:
            d = json.load(open(p, encoding="utf-8"))
            if not isinstance(d, dict): d = {}
        except Exception: d = {}
        for x in ("d", "p"):
            if not isinstance(d.get(x), dict): d[x] = {}
        seen = set(d["d"]) | set(d["p"]); m = d[dev]; got = 0
        for key, n in add.items():
            if key not in seen:
                if len(seen) >= 1000: continue                  # 하루 열쇠 상한 — 넘으면 새 열쇠만 버린다(있던 열쇠는 계속 센다)
                seen.add(key)
            c = m.get(key)
            m[key] = (c if isinstance(c, int) and not isinstance(c, bool) else 0) + n; got += 1
        if not got: return 0
        os.makedirs(_UC_D, exist_ok=True)
        tmp = "%s.tmp%d-%d" % (p, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f: json.dump(d, f, ensure_ascii=False, sort_keys=True)
        os.replace(tmp, p)
    return got


_HIST_PREV = {}
def _hist_sample():
    """창별 history_size를 60초마다 표본 기록하고, **줄어들면** 그 사건만 남긴다.

    왜 필요한가: 사용자가 "특정 구간 히스토리가 사라진다"고 반복 보고했는데 원인을 못 잡았다.
    가설 두 개를 격리 실측으로 세웠다가 둘 다 틀렸다 — ①폭 리사이즈는 무해(200→50→200에
    400마커 전량 보존) ②리플로우가 history-limit를 넘겨도 폐기 안 함(1586>500인데 MK001 생존).
    그래서 추측을 멈추고 계측으로 전환한다. 히스토리는 정상 운용에서 단조 증가해야 하므로
    **감소는 그 자체가 사건**이다. 감소 시점의 폭·높이·창을 남겨 resize.log와 대조할 수 있게 한다.
    (감시자를 새로 만들지 않고 기존 12초 스케줄러에 얹는다 — /071)"""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-panes", "-a", "-F",
                            "#{window_index}\t#{window_name}\t#{history_size}\t#{cursor_y}\t#{window_width}x#{window_height}"],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
        for ln in r.stdout.strip().split("\n"):
            p = ln.split("\t")
            if len(p) < 5 or not p[2].isdigit() or not p[3].isdigit(): continue
            key, hs, cy, geo = p[1], int(p[2]), int(p[3]), p[4]
            prev = _HIST_PREV.get(key)
            _HIST_PREV[key] = (hs, cy, geo)
            if not prev: continue
            phs, pcy, pgeo = prev
            wipe = (pcy - cy) - (hs - phs)
            if wipe >= 8:
                with open(LAYOUT_F + ".hist.log", "a") as f:
                    f.write("%s WIPE  %s\t%s\tcursor %d->%d  hist %d->%d  (화면 -%d줄)  geo %s->%s%s"
                            % (time.strftime("%m-%d %H:%M:%S"), p[0], key[:22],
                               pcy, cy, phs, hs, wipe, pgeo, geo, chr(10)))
            elif hs < phs - 50:                               # 히스토리 자체가 줄면 그건 별개 사건
                with open(LAYOUT_F + ".hist.log", "a") as f:
                    f.write("%s HIST  %s\t%s\t%d -> %d  (-%d)  geo %s->%s%s"
                            % (time.strftime("%m-%d %H:%M:%S"), p[0], key[:22],
                               phs, hs, phs - hs, pgeo, geo, chr(10)))
    except Exception:
        pass

def _over_sync():
    ""
    rows = [r for r in _cell_models() if r.get("over")]
    if not rows: return 0
    n = 0
    with AGENT_STATE_LOCK:
        d = _agent_state_load(); wins = d.get("win") if isinstance(d.get("win"), dict) else {}
        for r in rows:
            e = wins.get(str(r.get("i")))
            if not isinstance(e, dict) or e.get("over") or not r.get("sid") or (e.get("name") or "")[:40] != str(r.get("n") or "")[:40] or str(e.get("sid") or "")[:8] != r["sid"]: continue
            try: late = int(e.get("ts") or 0) > int(r["over"]) + 2
            except Exception: late = False
            if late and not e.get("sub") and e.get("ev") != "Notification" and not (e.get("ev") == "SessionStart" and e.get("ss") == "resume"): continue
            e.update(over=1, err="invalid_request", mst="idle", ovt=int(r["over"]))
            if not e.get("sub"): e.update(state="idle", text="")          # 뒤에서 도는 에이전트의 보고 위라면 그 표시(작업 중)는 둔다
            n += 1
        if n: _agent_state_save({"win": wins, "ts": int(time.time())})
    return n
def _scheduler():
    _fc = 0
    while True:
        time.sleep(12)
        _fc += 1
        if _fc % 25 == 1:
            try:
                if _funnel_exposed(): _alert_push("⛔ KKC CODE 공개 노출 경보", "tailscale FUNNEL이 켜져 있습니다 — 즉시 serve로 되돌리세요(전 세계가 접근 가능).", kind="alarm")
            except Exception: pass
        try: _win_nums_sync()     # 훅 상태 · 셀 구성을 지금 창 번호에 맞춘다(reconcile → save 순서는 그 안에)
        except Exception: pass
        try: _pane_watch()
        except Exception: pass
        try: _tmux_watch()
        except Exception: pass
        try: _resv_tick()         # ⏰ 한도 걸리면 바꾸기 예약(훅 신호 · 예약이 없으면 파일 한 번 읽고 끝)
        except Exception: pass
        try: _relay_tick()        # 🤖 codex 이어받기 — 한도 풀리면 Claude 로 되돌리고 인계 글(맡긴 셀이 없으면 파일 한 번 읽고 끝)
        except Exception: pass
        try: _over_sync()
        except Exception: pass
        try: _ac_tick()
        except Exception: pass
        if _fc % 5 == 0:
            try: _hist_sample()
            except Exception: pass
        if _fc % 5 == 3:   # 🔢 ~60초마다 리밋 모달 스캔 → '2. 대기 후 자동 재개' 선택
            try: _ratelimit_pick_wait()
            except Exception: pass
            try: _la_tick()          # ⏳ 곧 한도일 계정이 있나 — 사용량은 이미 모아 둔 값 · 일하는 셀이 있을 때만 묻는다
            except Exception: pass
            try: _fable_limit_switch()   # 🎴 Fable 한도 소진 → /model opus 로 바꾸고 이어가기(자동재개가 없는 자리)
            except Exception: pass
            try: _codex_resume_tick()
            except Exception: pass
        if _fc % 25 == 7:
            _sk = globals().get("_sampler_kick")
            if _sk:
                try: _sk()
                except Exception: pass
        if _fc % 50 == 11:
            try: _ui_probe_tick()
            except Exception: pass
        try: _rotate_logs()
        except Exception: pass

# ---- web push (sender lives on the mac mini; macbook helper just won't have the push dir) ----
PUSH_DIR     = os.path.expanduser("~/Library/Application Support/kkc-code/push")
PUSH_VAPID   = os.path.join(PUSH_DIR, "secrets", "vapid.json")
PUSH_SUBS    = os.path.join(PUSH_DIR, "secrets", "push-subs.json")
PUSH_TOKEN_F = os.path.join(PUSH_DIR, "secrets", "push-token.txt")
PUSH_SEND_JS = os.path.join(PUSH_DIR, "push-send.mjs")
PUSH_LOG_F   = os.path.join(PUSH_DIR, "push-log.jsonl")    # 📜 보낸 것·막은 것 기록 — 발송기(push-send.mjs)가 주로 쓰고, 음소거·방해금지로 여기서 멈춘 것만 서버가 쓴다(자르기는 발송기 몫)
def _push_log(rec):
    try:
        with open(PUSH_LOG_F, "a") as f: f.write(json.dumps(dict({"ts": int(time.time() * 1000)}, **rec), ensure_ascii=False) + chr(10))
    except Exception: pass
_GZ_CACHE = {}
def _accepts_gzip(accept):
    for t in (accept or "").split(","):
        parts = [x.strip() for x in t.split(";")]
        if parts[0].lower() != "gzip": continue
        q = 1.0
        for x in parts[1:]:
            if x.lower().startswith("q="):
                try: q = float(x[2:])
                except Exception: q = 0.0
        if q > 0: return True
    return False
def _static_body(fp, ct, accept):
    """(보낼 바이트, gzip 여부) — 글자 파일(HTML·JS·CSS·manifest)만, 1KB 이상, 받는 쪽이 gzip 을 받을 때만 압축한다."""
    with open(fp, "rb") as f:
        st = os.fstat(f.fileno()); data = f.read()
    try:
        if len(data) < 1024 or not _accepts_gzip(accept) or not ct.startswith(("text/", "application/javascript", "application/manifest+json")):
            return data, False
        key = (st.st_mtime_ns, st.st_size); hit = _GZ_CACHE.get(fp)
        if hit and hit[0] == key: return hit[1], True
        import gzip as _gzip
        z = _gzip.compress(data, compresslevel=6, mtime=0)
        if len(_GZ_CACHE) > 32: _GZ_CACHE.clear()
        _GZ_CACHE[fp] = (key, z)
        return z, True
    except Exception:
        return data, False
def _push_token():
    try: return open(PUSH_TOKEN_F).read().strip()
    except Exception: return ""
def _push_load():
    try: return json.load(open(PUSH_SUBS))
    except Exception: return []
def _push_save(s):
    try:
        os.makedirs(os.path.dirname(PUSH_SUBS), mode=0o700, exist_ok=True)
        return _put_file(PUSH_SUBS, json.dumps(s))
    except Exception: return False
PUSH_DND_F   = os.path.join(PUSH_DIR, "dnd.json")          # 🌙 방해 금지 설정(조용한 시간엔 push-send 보류)
def _dnd_load():
    try:
        d=json.load(open(PUSH_DND_F))
        if isinstance(d, dict): return d
    except Exception: pass
    return {"enabled": False, "start": 22, "end": 7, "urgentBypass": True}
def _dnd_save(d):
    try:
        os.makedirs(os.path.dirname(PUSH_DND_F), exist_ok=True)
        return _put_file(PUSH_DND_F, json.dumps(d))
    except Exception: return False
def _in_quiet_hours(d, hr):
    if not d.get("enabled"): return False
    try: s=int(d.get("start",22)) % 24; e=int(d.get("end",7)) % 24
    except Exception: return False
    if s==e: return False               # 같은 시각=구간 없음
    if s < e:  return s <= hr < e        # 같은 날 (예: 09~17)
    return hr >= s or hr < e             # 자정 넘김 (예: 22~07)
PUSH_MUTE_F  = os.path.join(PUSH_DIR, "mutes.json")        # 🔕 셀별 음소거(태그 집합). push-send가 해당 태그면 보류
def _mute_load():
    try:
        d=json.load(open(PUSH_MUTE_F))
        if isinstance(d, list): return set(str(x) for x in d)
    except Exception: pass
    return set()
def _mute_save(s):
    try:
        os.makedirs(os.path.dirname(PUSH_MUTE_F), exist_ok=True)
        return _put_file(PUSH_MUTE_F, json.dumps(sorted(s)))
    except Exception: return False


# --- 🟢 Agent Pulse: 창별 Claude 상태(훅 -> /agent-event -> 파일 -> /agent-state) ---
AGENT_STATE_LOCK = threading.Lock()   # AGENT_STATE_F(파일 경로)는 wt_base 에
AGENT_TOKEN_F   = os.path.join(HOME, ".kkc-code", "webterm-push-token.txt")   # 훅이 보내는 토큰과 동일 파일(양쪽 머신 공통)
def _agent_token():
    try: return open(AGENT_TOKEN_F).read().strip()
    except Exception: return ""
def _tok_eq(got, want):
    ""
    try: return bool(want) and hmac.compare_digest(str(got).encode("utf-8", "replace"), str(want).encode("utf-8", "replace"))
    except Exception: return False
def _agent_state_save(d):
    try: _put_file(AGENT_STATE_F, json.dumps(d))
    except Exception: pass

ACKS_F = os.path.join(os.path.dirname(AGENT_STATE_F), "webterm-acks.json")
_ACKS_LOCK = threading.Lock()
def _acks_load():
    try:
        with open(ACKS_F) as f: d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception: return {}
def _ack_at(v):
    try: return int(v.get("at") or 0) if isinstance(v, dict) else 0
    except Exception: return 0
def _acks_merge(items):
    """들어온 확인을 합친다 — 키마다 at 이 큰 것만 남긴다. 합친 개수를 돌려준다."""
    now = int(time.time()); cut = now - 7 * 86400; n = 0
    if not isinstance(items, dict): return 0
    with _ACKS_LOCK:
        d = _acks_load()
        for k, v in list(items.items())[:300]:
            if not isinstance(k, str) or not (0 < len(k) <= 120) or not isinstance(v, dict): continue
            try: at = min(int(v.get("at") or 0), now + 60); tu = int(v.get("turn") or 0)
            except Exception: continue
            if at < cut or _ack_at(d.get(k)) >= at: continue
            d[k] = {"t": str(v.get("t") or "")[:200], "turn": tu, "at": at}; n += 1
        stale = [k for k, v in d.items() if _ack_at(v) < cut]
        for k in stale: d.pop(k, None)
        if n or stale:
            tmp = ACKS_F + ".tmp"
            with open(tmp, "w") as f: json.dump(d, f, ensure_ascii=False)
            os.replace(tmp, ACKS_F)
    return n

_VIEWED = {}   # 창 이름 → 마지막으로 본 시각(epoch)

def _agent_turn(pv, entry):
    if entry.get("state") == "working": return 0
    if (entry.get("ev") == "Notification" and isinstance(pv, dict) and entry.get("sid") and pv.get("sid") == entry.get("sid")
            and pv.get("ev") in ("Stop", "StopFailure", "Notification") and pv.get("state") in ("idle", "needs-input")):
        try: t = int(pv.get("turn") or 0)
        except Exception: t = 0
        if t > 0: return t
    try: return int(entry.get("ts") or 0)
    except Exception: return 0
_ASKP_BIN = os.path.join(HOME, ".kkc-code", "ask-probe.py")
_ASKP = {"busy": 0, "seen": {}}          # 한 번에 하나만 · 같은 대화 · 같은 꼴은 6시간에 한 번(이미 본 판인지는 도구가 그 셀의 판으로 정한다)
_ASKP_LOCK = threading.Lock()
def _ask_probe_due(entry, asks, now=None):
    """이 보고로 점검을 띄울 차례면 {"n","m","o"}, 아니면 None — 메인 대화의 질문 도구만(asks 는 훅이 구조로 준 보기). 띄우기로 했으면 자리를 잡는다."""
    if not isinstance(asks, dict) or not isinstance(asks.get("o"), list): return None
    if entry.get("ev")!="PreToolUse" or entry.get("state")!="needs-input" or entry.get("sub") or not entry.get("sid") or not os.path.exists(_ASKP_BIN): return None
    o=[str(x)[:60] for x in asks["o"][:9] if str(x).strip()]; n=int(asks.get("n") or 0)
    if not o or n<1: return None
    now=now or time.time(); key=(entry["sid"], "many" if n>1 else "one")
    with _ASKP_LOCK:
        if _ASKP["busy"] or now-_ASKP["seen"].get(key,-1e12)<6*3600: return None
        _ASKP["busy"]=1; _ASKP["seen"][key]=now
        if len(_ASKP["seen"])>200: _ASKP["seen"]={k:v for k,v in _ASKP["seen"].items() if now-v<6*3600}
    return {"n": n, "m": 1 if asks.get("m") else 0, "o": o}
def _ask_probe_run(wi, entry, asks):
    rc=2
    try:
        wid, name, _i = _win_ident(SESS+":"+wi)
        if wid and name[:40]==entry.get("name"):                  # 그 사이 창이 밀렸으면 하지 않는다
            import sys as _s, signal as _g
            p=subprocess.Popen([_s.executable, _ASKP_BIN, "--win", wid, "--sid", entry["sid"], "--ask", "-"],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=HOME, start_new_session=True)
            try: p.communicate(json.dumps(asks, ensure_ascii=False).encode("utf-8"), timeout=200); rc=p.returncode
            except subprocess.TimeoutExpired:
                try: os.killpg(p.pid, _g.SIGTERM); p.wait(15)     # 도구가 크롬 · 임시 폴더를 치우고 끝낸다
                except Exception:
                    try: os.killpg(p.pid, _g.SIGKILL); p.wait(5)
                    except Exception: pass
    except Exception: pass
    finally:
        with _ASKP_LOCK:
            _ASKP["busy"]=0
            if rc==2: _ASKP["seen"].pop((entry["sid"], "many" if asks["n"]>1 else "one"), None)   # 판정 불가(벌써 닫힘 등) — 다음 질문 때 다시
def _ask_probe_tick(wi, entry, asks):
    """⛔/agent-event 는 모든 셀의 모든 도구 호출이 지나는 길이다 — 여기서 무슨 일이 나도 그 길을 막거나 깨지 않는다."""
    try:
        a=_ask_probe_due(entry, asks)
        if a: threading.Thread(target=_ask_probe_run, args=(wi, dict(entry), a), daemon=True).start()
    except Exception: pass

def _agent_event_apply(wi, entry):
    ""
    if _sid_headless(entry.get("sid")):
        with AGENT_STATE_LOCK:
            d=_agent_state_load(); wins=d.get("win") if isinstance(d.get("win"),dict) else {}
            if isinstance(wins.get(wi),dict) and wins[wi].get("sid")==entry.get("sid"):
                wins.pop(wi,None); _agent_state_save({"win":wins,"ts":int(time.time())})
        return False
    with AGENT_STATE_LOCK:
        d=_agent_state_load(); wins=d.get("win") if isinstance(d.get("win"),dict) else {}
        pv=wins.get(wi); pts=0
        try: pts=int(pv.get("ts",0)) if isinstance(pv,dict) else 0
        except Exception: pts=0
        entry["turn"]=_agent_turn(pv,entry)                   # 끝난 턴 번호 — 60초 뒤 유휴 알림은 같은 턴(허브 확인이 이어진다)
        _inn=entry.pop("inn",0); _cd=pv.get("code") if isinstance(pv,dict) and isinstance(pv.get("code"),dict) else None
        if _cd and not (entry.get("sid") and _cd.get("sid")==entry["sid"]): _cd=None
        if not entry.get("sub"):
            if entry.get("tool")=="REPL" and entry.get("cmd") and entry.get("sid"): _cd={"sid":entry["sid"],"cmd":entry["cmd"]}
            elif _inn and entry.get("state")=="working":
                if _cd: entry["tool"]="REPL"; entry["cmd"]=_cd["cmd"]
            elif entry.get("ev") in ("UserPromptSubmit","Stop","StopFailure","SessionStart") or (entry.get("ev")=="PreToolUse" and entry.get("state")=="working"): _cd=None
        if _cd: entry["code"]=_cd
        if entry.get("sub") and isinstance(pv,dict):
            entry["mst"]=pv.get("mst") or pv.get("state") or entry["state"]; entry["over"]=1 if pv.get("over") else 0
        elif not entry.get("sub"): entry["mst"]=entry["state"]
        _ovk=isinstance(pv,dict) and pv.get("over") and entry.get("sid") and pv.get("sid")==entry.get("sid")
        if _ovk and not entry.get("sub") and not entry.get("over") and (entry.get("ev")=="Notification" or (entry.get("ev")=="SessionStart" and entry.get("ss")=="resume")):
            entry["over"]=1; entry["err"]=str(pv.get("err") or "invalid_request"); entry["state"]=entry["mst"]="idle"; entry["text"]=""   # 앞 칸을 베끼지 않는다 — 사이에 낀 하위 보고가 state 를 「작업 중」으로 · err 를 빈칸으로 덮어 둔 것일 수 있다(배포 전 검토 1)
        if entry.get("sub") and _ovk: entry["err"]=str(pv.get("err") or "invalid_request")
        if entry.get("over"): entry["ovt"]=int((pv.get("ovt") if _ovk else 0) or entry.get("ts") or 0)   # 막힌 때 — 허브가 「14분」을 보인다(알림이 와도 안 흔들리게)
        if not entry.get("sub") and entry.get("state")=="needs-input" and (entry.get("ev") in ("PreToolUse","PermissionRequest")
                or (entry.get("ev")=="Notification" and isinstance(pv,dict) and (pv.get("ask") or isinstance(pv.get("mq"),dict)))):
            entry["ask"]=1
        if entry.get("sub") and isinstance(pv,dict) and entry.get("mst")=="needs-input":
            _mq = pv.get("mq") if isinstance(pv.get("mq"),dict) else None
            if _mq is None and not pv.get("sub") and pv.get("state")=="needs-input" and pv.get("ask"):
                _mq = {"text":str(pv.get("text",""))[:1200],"ts":int(pv.get("ts",0) or 0),"turn":int(pv.get("turn",0) or 0),"ev":str(pv.get("ev",""))[:24]}
            if _mq: entry["mq"]=_mq
        _ppq = pv.get("pq") if isinstance(pv,dict) and isinstance(pv.get("pq"),dict) else None
        if entry["state"]=="needs-input" or entry.get("src")=="owner" or (entry.get("ev")=="SessionStart" and entry.get("ss") in ("startup","clear")): _ppq=None
        elif entry.get("src")=="other" and isinstance(pv,dict) and pv.get("state")=="needs-input":
            _ppq={"text":str(pv.get("text",""))[:1200],"ts":int(pv.get("ts",0) or 0),"turn":int(pv.get("turn",0) or 0)}
        if _ppq and int(time.time())-int(_ppq.get("ts",0) or 0)>24*3600: _ppq=None
        if _ppq: entry["pq"]=_ppq
        _pbg = pv.get("bg") if isinstance(pv,dict) and isinstance(pv.get("bg"),list) else []
        if isinstance(entry.get("bg"),list):
            _bt0 = {x.get("id"): x.get("t0") for x in _pbg if isinstance(x,dict)}
            for _x in entry["bg"]:
                if not _x.get("t0"): _x["t0"] = int(_bt0.get(_x.get("id")) or entry["ts"])
            if not entry["bg"]: entry.pop("bg",None)
        elif _pbg and (entry.get("sub") or (entry.get("ev")=="Notification" and entry.get("sid") and pv.get("sid")==entry.get("sid"))):
            entry["bg"] = _pbg
        else: entry.pop("bg",None)
        if pts<=entry["ts"]: wins[wi]=entry                 # ts 단조 가드: 락 밖서 잡은 더 오래된 이벤트가 최신 상태를 덮지 않게
        cutoff=int(time.time())-6*3600                       # 6시간 넘게 무소식인 창(닫힌 셀) 정리(손상된 ts는 0 취급)
        wins={k:v for k,v in wins.items() if isinstance(v,dict) and str(v.get("ts","0")).isdigit() and int(v["ts"])>=cutoff-(7*86400 if v.get("over") else 0)}   # 꽉 차 멈춘 셀은 더 보낼 훅이 없다 — 6시간 뒤 사라지면 밤사이 막힌 셀이 또 안 보인다(닫힌 창은 _reconcile_state 가 지운다)
        _agent_state_save({"win":wins,"ts":int(time.time())})
    return True


# === KKC-AUTH-BLOCK v1 ===  passkey(WebAuthn) gate + ttyd WS proxy. WT_AUTH unset => fully inert.
import sys as _sys, hashlib, base64, select, io as _io
_sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import webterm_auth as wauth
except Exception:
    wauth = None
WT_AUTH   = os.environ.get("WT_AUTH", "1") != "0"     # master switch (0 => no gating)
WT_NOAUTH = False
WT_RPID   = os.environ.get("WT_RPID", "")
WT_WAORIG = set(o for o in (os.environ.get("WT_WAORIGINS", "") or (next(iter(ALLOWED_ORIGINS)) if ALLOWED_ORIGINS else "")).split(",") if o)
WT_TTYD   = int(os.environ.get("WT_TTYD_PORT", "7681"))
_SECDIR   = os.path.dirname(JOBS) or HOME
WT_TTYD_SOCK = os.environ.get("WT_TTYD_SOCK") or os.path.join(_SECDIR, "webterm-ttyd.sock")
def _ttyd_connect(timeout=4):
    if os.path.exists(WT_TTYD_SOCK):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(timeout)
        try: s.connect(WT_TTYD_SOCK); return s
        except Exception:
            try: s.close()
            except Exception: pass
    raise OSError("ttyd 소켓에 못 붙었다")
def _ttyd_up():
    try: _ttyd_connect(0.6).close(); return True
    except Exception: return False
GATED_GET  = {"/cellload","/worknote","/k","/win","/font","/layout","/agent-state","/say","/pick","/suggest","/health","/ops-log","/tf","/acct-bulk",
              "/git","/panic","/usage","/usage-all","/cellacct","/cell-archive","/cell-archived","/cell-restore","/cell-archive-forget","/clients","/tcc-status","/froots",
              "/push-dnd","/push-mute","/account","/files","/file","/revive","/cellmodel","/record",
              "/rescue-list","/rescue-rollback","/cell-restart","/version-info","/agents","/cell-says","/autocompact","/deploy-cert","/cell-health","/handoff","/cellbrowser","/ai-acct"}   # 신규 GET은 여기 추가만 하면 인증+CSRF 자동(중복 4항목 정리)
PUBLIC_GET = {"/push-vapid"}                                   # 푸시 공개 키(이름 그대로 공개 값) — 로그인 전에도 받는다
TOKEN_POST = {"/agent-event", "/cell-viewed", "/push-send"}   # 훅 → 서버(같은 기계 · 다른 맥→이 맥) · Origin 이 없고 본문의 토큰으로 가린다
STATIC_EXT = ("html", "js", "css", "json", "png", "ico", "woff2")
LAYOUT_KEYS = ("favs", "uchip", "qp", "keypad", "cfold")       # /layout?k= 로 읽고 쓰는 화면 설정(hub/index.html 의 사용처 다섯)
def _static_like(path):
    """정적 파일을 달라는 꼴인가 — 「/」이거나, 숨김 이름이 아니고 허용 확장자로 끝난다. 처리부 라우트는 확장자가 없다."""
    if path == "/": return True
    bn = path.rsplit("/", 1)[-1]
    return bool(bn) and not bn.startswith(".") and "." in bn and bn.rsplit(".", 1)[-1].lower() in STATIC_EXT
def _get_gated(path):
    """이 GET 이 인증 · 출처 검사를 받아야 하나 — 기본은 「받는다」."""
    return path in GATED_GET or (path not in PUBLIC_GET and not _static_like(path))
GATED_POST = {"/paste-image","/img-fetch","/paste-file","/push-subscribe","/push-unsubscribe","/push-dnd","/push-mute",
              "/say-long","/ack","/unqueue","/tf-close","/reveal",
              "/uclick","/cellbrowser","/tcc-ask","/tcc-fda","/froots-add","/froots-del","/ai-acct","/limit-ask"}

def _load_or_make_secret(name):
    p = os.path.join(_SECDIR, name)
    try:
        b = open(p, "rb").read()
        if len(b) >= 32: return b
    except Exception: pass
    b = os.urandom(32)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); os.write(fd, b); os.close(fd)
    except FileExistsError:
        b2 = b""
        try: b2 = open(p, "rb").read()
        except Exception: pass
        if len(b2) >= 32: return b2
        try:
            tmp = "%s.new.%d" % (p, os.getpid())
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, b); os.close(fd); os.replace(tmp, p)
            import sys as _s5; print("[webterm] WARNING: %s 가 %d바이트라 새 값으로 바꿨다(옛 쿠키는 무효 — 다시 로그인)" % (name, len(b2)), file=_s5.stderr, flush=True)
        except Exception: pass
    except Exception: pass
    return b
AUTH_SECRET = _load_or_make_secret("webterm-auth-secret")      # cookie HMAC (per machine)
try: XAUTH_SECRET = open(os.path.join(_SECDIR, "webterm-xauth-secret"), "rb").read()   # cross-machine (provisioned identical)
except Exception: XAUTH_SECRET = b""
if 0 < len(XAUTH_SECRET) < 32 and WT_AUTH and not WT_NOAUTH:
    import sys as _s2; print("[webterm] WARNING: webterm-xauth-secret is too short (len=%d) -> cross-machine auth disabled" % len(XAUTH_SECRET), file=_s2.stderr, flush=True)
if len(XAUTH_SECRET) < 32: XAUTH_SECRET = b""
if not WT_AUTH:
    import sys as _s4; print("[webterm] WARNING: WT_AUTH=0 -- 인증이 꺼져 있다: 이 포트에 닿는 누구나 전 셀을 조종한다. 시험이 아니면 WT_AUTH 를 지우거나 1 로.", file=_s4.stderr, flush=True)
if WT_NOAUTH:
    import sys as _s3; print("[webterm] WARNING: WT_NOAUTH=1 -- 비상 바이패스 ACTIVE: 모든 인증 게이트 꺼짐(타일넷/루프백 누구나 도달). 복구 끝나면 즉시 끄고 재kickstart.", file=_s3.stderr, flush=True)
CRED_PATH = os.path.join(_SECDIR, "webterm-passkey.json")
REGISTER_FLAG = os.path.join(_SECDIR, "webterm-allow-register")   # 첫 패스키(TOFU) 등록은 이 플래그 파일이 있을 때만 허용 — 락아웃 창 선점 차단
def _reg_flag_ok(ttl=900):
    ""
    try: age = time.time() - os.stat(REGISTER_FLAG).st_mtime
    except OSError: return False
    if 0 <= age <= ttl: return True
    try: os.unlink(REGISTER_FLAG)
    except OSError: pass
    return False
def _reg_flag_left(ttl=900):
    ""
    try: age = time.time() - os.stat(REGISTER_FLAG).st_mtime
    except OSError: return 0
    return int(ttl - age) if 0 <= age <= ttl else 0
def _reg_code():
    ""
    try:
        with open(REGISTER_FLAG, "rb") as f: return f.read(512).decode("utf-8", "replace").strip()
    except OSError: return ""
def _reg_code_ok(given):
    """표식에 번호가 있으면 같은 번호를 댄 요청만 · 없으면(옛 방식) 그대로 통과."""
    want = _reg_code()
    if not want: return True
    return isinstance(given, str) and hmac.compare_digest(given.strip().encode("utf-8", "replace"), want.encode("utf-8", "replace"))
CRED_LOCK = threading.Lock()
class _CredBroken(Exception):
    pass
def _cred_load(strict=False):
    ""
    try:
        with open(CRED_PATH) as f: v = json.load(f)
        if not isinstance(v, list): raise ValueError("not a list")
        return v
    except FileNotFoundError:
        return []
    except Exception:
        if strict: raise _CredBroken()
        return []
def _cred_save(c):
    ""
    try:
        tmp = CRED_PATH + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            v = memoryview(json.dumps(c).encode())
            while v: v = v[os.write(fd, v):]
            os.fsync(fd)
        finally: os.close(fd)
        os.replace(tmp, CRED_PATH)
        return True
    except Exception:
        return False
PEND = {}; PEND_LOCK = threading.Lock()
def _pend_add(ch):
    now = time.time()
    with PEND_LOCK:
        for k in [k for k, v in PEND.items() if v < now]: PEND.pop(k, None)
        if len(PEND) > 50:
            for k in sorted(PEND, key=lambda k: PEND[k])[:25]: PEND.pop(k, None)
        PEND[ch] = now + 300
def _pend_take(ch):
    with PEND_LOCK: exp = PEND.pop(ch, None)
    return exp is not None and exp > time.time()
_REVOKED_F = os.path.join(_SECDIR, "webterm-revoked.json")
_REVOKED = {}; _REVOKED_LOCK = threading.Lock()
try:
    _rv0 = json.load(open(_REVOKED_F))
    if isinstance(_rv0, dict): _REVOKED.update({str(k): int(v) for k, v in _rv0.items() if isinstance(v, (int, float)) and v > time.time()})
except Exception: pass
def _revoke_cookie(ck):
    """그 쿠키의 세션 번호를 폐기한다 → 번호가 있었으면 True."""
    exp, sid = wauth.cookie_parts(ck) if wauth else (0, "")
    if not sid: return False
    with _REVOKED_LOCK:
        now = time.time()
        for k in [k for k, v in _REVOKED.items() if v <= now]: _REVOKED.pop(k, None)
        if len(_REVOKED) < 5000: _REVOKED[sid] = int(exp)
        try:
            tmp = "%s.tmp.%d" % (_REVOKED_F, os.getpid())
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f: json.dump(_REVOKED, f)
            os.replace(tmp, _REVOKED_F)
        except Exception: pass
    return True
def _cookie_ok(ck):
    """서명 · 만료가 맞고 폐기되지 않은 쿠키인가(쿠키를 보는 모든 자리가 이것을 쓴다 — 한 곳만 wauth.cookie_valid 를 직접 부르면 폐기가 거기서 샌다)."""
    if not (ck and wauth and wauth.cookie_valid(AUTH_SECRET, ck)): return False
    sid = wauth.cookie_parts(ck)[1]
    return not (sid and sid in _REVOKED)
def _mkcookie(ttl):
    return "%s=%s; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=%d" % (COOKIE_NAME, wauth.cookie_make(AUTH_SECRET, ttl, os.urandom(8).hex()), ttl)
def _clearcookie():
    return "%s=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0" % COOKIE_NAME
# ===== Cloudflare Access(Zero Trust) JWT 검증 — CF 경로(구글 로그인) 인증. 순수 stdlib RS256. env 미설정이면 비활성(무영향) =====
import urllib.request as _urlreq
CF_TEAM  = os.environ.get("WT_CFACCESS_TEAM", "").strip().rstrip("/")
CF_AUD   = os.environ.get("WT_CFACCESS_AUD", "").strip()
CF_EMAIL = os.environ.get("WT_CFACCESS_EMAIL", "").strip().lower()
_CF_JWKS = {"keys": None, "ts": 0.0}; _CF_JWKS_LOCK = threading.Lock()
_CF_ASN1 = bytes.fromhex("3031300d060960864801650304020105000420")   # SHA-256 DigestInfo prefix (PKCS#1 v1.5)
def _cf_b64u(s):
    if isinstance(s, str): s = s.encode()
    return base64.urlsafe_b64decode(s + b"=" * (-len(s) % 4))
def _cf_jwks(fresh=False):
    ""
    with _CF_JWKS_LOCK:
        if (fresh or _CF_JWKS["keys"]) and time.time() - (_CF_JWKS.get("try", 0.0) if fresh else _CF_JWKS["ts"]) < (60 if fresh else 3600): return _CF_JWKS["keys"] or []
        _CF_JWKS["try"] = time.time()
        try:
            with _urlreq.urlopen("https://%s/cdn-cgi/access/certs" % CF_TEAM, timeout=5) as _r:
                _CF_JWKS["keys"] = json.load(_r).get("keys", []); _CF_JWKS["ts"] = time.time()
        except Exception: pass
        return _CF_JWKS["keys"] or []
def _cf_rs256(si, sig, n, e):
    try:
        k = (n.bit_length() + 7) // 8
        em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
        if em[0] != 0 or em[1] != 1: return False
        i = 2
        while i < len(em) and em[i] == 0xff: i += 1
        if i < 10 or i >= len(em) or em[i] != 0x00: return False   # >=8B FF 패딩 필수
        return hmac.compare_digest(em[i+1:], _CF_ASN1 + hashlib.sha256(si).digest())
    except Exception: return False
def cf_access_ok(h):
    return False
TRUST_PATH = os.path.join(_SECDIR, "webterm-trusted-peers.txt")
_TRUST = {"mtime": -1.0, "ips": frozenset()}
_CF_MARKS = ("Cf-Ray", "Cf-Connecting-Ip", "Cf-Visitor", "Cf-Ipcountry", "Cf-Access-Jwt-Assertion", "Cf-Worker")

def _trusted_peers():
    """목록을 mtime 으로만 다시 읽는다 — 기기 추가에 재시작이 필요 없다."""
    try: mt = os.path.getmtime(TRUST_PATH)
    except Exception:
        _TRUST["mtime"] = -1.0; _TRUST["ips"] = frozenset(); return _TRUST["ips"]
    if mt != _TRUST["mtime"]:
        ips = set()
        try:
            with open(TRUST_PATH) as f:
                for ln in f:
                    v = ln.split("#", 1)[0].strip()
                    if v.startswith("100.") and v.count(".") == 3: ips.add(v)   # 테일넷 CGNAT 대역만
        except Exception: ips = set()
        _TRUST["mtime"] = mt; _TRUST["ips"] = frozenset(ips)
    return _TRUST["ips"]

def _host_ok(h):
    ""
    host = (h.headers.get("Host") or "").strip().lower()
    if not host: return False
    if host in ("127.0.0.1:%d" % PORT, "localhost:%d" % PORT, "[::1]:%d" % PORT): return True
    return host in set(urllib.parse.urlparse(o).netloc.lower() for o in ALLOWED_ORIGINS)

def ts_peer_ok(h):
    """tailscale serve 로 들어온 **목록에 적힌** 기기인가. 하나라도 어긋나면 False(잠금 그대로)."""
    return False

def is_authed(h, allow_xt=True):
    if not WT_AUTH or WT_NOAUTH: return True
    if cf_access_ok(h): return True   # CF Access(구글 로그인) 통과 = 인증(CF 경로). env 미설정이면 즉시 False라 무영향
    if ts_peer_ok(h): return True
    if wauth is None: return False
    ck = _cookie_from(h.headers)
    if _cookie_ok(ck): return True
    xt = h.headers.get("X-WT-XT", "")
    if not xt:
        try: xt = urllib.parse.parse_qs(urllib.parse.urlparse(h.path).query).get("xt", [""])[0]
        except Exception: xt = ""
    if allow_xt and xt and XAUTH_SECRET and wauth.xtoken_valid(XAUTH_SECRET, xt): return True
    return False


def _plain_loopback(h):
    """이 맥 브라우저가 http://localhost(127.0.0.1 · [::1]) 로 바로 연 요청인가 — 테일스케일 · 터널을 거친 https 요청이 아니다."""
    if h.headers.get("Tailscale-User-Login") or h.headers.get("X-Forwarded-Proto") or any(h.headers.get(k) for k in _CF_MARKS): return False
    return (h.headers.get("Host") or "").strip().lower() in ("localhost:%d" % PORT, "127.0.0.1:%d" % PORT, "[::1]:%d" % PORT)
def _respond_cookie(h, code, body=b"", cookie=None):
    try: OPLOG.append({"t": int(time.time()), "m": h.command, "p": urllib.parse.urlparse(h.path).path[:60], "c": code})
    except Exception: pass
    h.send_response(code); h._cors()
    if cookie is not None and _plain_loopback(h): cookie = cookie.replace("; Secure", "")
    if cookie is not None: h.send_header("Set-Cookie", cookie)
    h.send_header("Content-Length", str(len(body)))
    if body: h.send_header("Content-Type", "application/json")
    h.end_headers()
    if body: h.wfile.write(body)

def cf_access_why(h):
    ""
    if not (CF_TEAM and CF_AUD): return {"s": "off"}          # CF Access 미설정(테일넷 전용 구성)
    tok = h.headers.get("Cf-Access-Jwt-Assertion", "")
    if not tok or tok.count(".") != 2: return {"s": "none"}   # CF 경로가 아니거나 아직 로그인 안 됨
    try:
        hb, pb, sb = tok.split(".")
        pl = json.loads(_cf_b64u(pb))
        aud = pl.get("aud"); aud = aud if isinstance(aud, list) else [aud]
        if CF_AUD not in aud: return {"s": "aud"}
        if pl.get("iss") != ("https://%s" % CF_TEAM): return {"s": "iss"}
        if float(pl.get("exp", 0)) < time.time(): return {"s": "expired"}
        em = str(pl.get("email", ""))
        if CF_EMAIL and em.lower() != CF_EMAIL: return {"s": "email", "email": em}
        if not _cf_jwks(): return {"s": "jwks"}                # 공개키를 못 받아옴(외부망 문제)
        return {"s": "ok"} if cf_access_ok(h) else {"s": "sig"}
    except Exception:
        return {"s": "bad"}
def cookie_why(h):
    ""
    if wauth is None: return "off"
    ck = _cookie_from(h.headers)
    if not ck: return "none"
    if "." not in ck: return "malformed"
    payload, sig = ck.rsplit(".", 1)
    try:
        good = wauth.b64u_enc(hmac.new(AUTH_SECRET, payload.encode(), hashlib.sha256).digest())
    except Exception:
        return "bad"
    if not _tok_eq(sig, good): return "sig"
    try: exp = int(wauth.b64u_dec(payload).decode().partition(".")[0])
    except Exception: return "malformed"
    if time.time() >= exp: return "expired:%d" % int(time.time() - exp)
    if not _cookie_ok(ck): return "revoked"
    return "ok"
def auth_status(h):
    _broken = False
    try: creds = _cred_load(strict=True) if wauth else []
    except _CredBroken: creds, _broken = [], True
    _why = cookie_why(h)
    _st = {"enabled": bool(WT_AUTH and not WT_NOAUTH), "registered": bool(creds) or _broken,
           "authed": is_authed(h), "rpId": WT_RPID, "ck": _why,
           "ts": bool(ts_peer_ok(h)), "cf": cf_access_why(h)}
    if _broken: _st["credbroken"] = True   # 패스키 파일을 못 읽음 — 첫 등록 안내를 내지 않는다(덮어쓰기 막기) · 화면은 잠금 해제 실패로 보인다
    if not creds and not _broken:
        _st["regleft"] = _reg_flag_left()
        if _st["regleft"] and _reg_code(): _st["regcode"] = True   # 번호가 든 주소로 열어야 한다(값은 싣지 않는다)
        _hp = os.path.realpath(HOME); _fp = os.path.realpath(REGISTER_FLAG)
        _st["regcmd"] = ('touch ~/"%s"' % _fp[len(_hp) + 1:]) if _fp.startswith(_hp + os.sep) else ('touch "%s"' % _fp)   # ★물결표는 따옴표 밖(안에 두면 셸이 홈으로 안 풀어 엉뚱한 곳에 만든다)
        if os.path.isfile(os.path.join(HOME, ".kkc-code", "reg-open.py")): _st["regcmd"] = "python3 ~/.kkc-code/reg-open.py"   # 공개판: 번호를 새로 만들고 주소를 찍는 도구
    if _st["authed"] and globals().get("PASTE_DIR"): _st["paste"] = PASTE_DIR
    if _st["authed"]: _st["home"] = HOME
    body = json.dumps(_st, ensure_ascii=False).encode()
    # 테일넷 지정 기기인데 쿠키가 없거나 죽었으면 **여기서 새로 발급한다.**
    #   왜: 그 뒤 경로(WS·xtoken)는 원래 쿠키로 돈다. 쿠키를 한 장 쥐어 주면 손으로 잠금 해제한 것과
    #   **완전히 같은 상태**가 되어 새 예외 경로가 안 생긴다. 브라우저가 앱을 닫을 때 또 지워도
    #   다음에 열 때 이 줄이 조용히 다시 준다 — 그게 "매번 로그인"의 실제 해소다.
    if _why != "ok" and ts_peer_ok(h):
        return _respond_cookie(h, 200, body, _mkcookie(86400 * 7))
    return h._done(200, body)
def auth_register_begin(h):
    if wauth is None: return h._done(503)
    try: creds = _cred_load(strict=True)
    except _CredBroken: return h._done(503, json.dumps({"err": "credbroken"}).encode())   # 패스키 파일을 못 읽음 — 새로 등록해 덮지 않는다
    if ((not is_authed(h, allow_xt=False)) if creds else (not _reg_flag_ok())): return h._done(403)
    if not creds and not _reg_code_ok(h.headers.get("X-WT-Reg", "")): return h._done(403, json.dumps({"err": "regcode"}).encode())   # 첫 등록 번호 — 허브는 주소의 #reg= 를 머리글로만 보낸다
    ch = wauth.b64u_enc(os.urandom(32)); _pend_add(ch)
    sel = {"userVerification": "required", "residentKey": "preferred"}
    try:
        if urllib.parse.parse_qs(urllib.parse.urlparse(h.path).query).get("platform", [""])[0] == "1":
            sel["authenticatorAttachment"] = "platform"
    except Exception:
        pass
    out = {"challenge": ch, "rp": {"id": WT_RPID, "name": "KKC CODE"},
           "user": {"id": wauth.b64u_enc(b"kkc-code-owner"), "name": "kkc", "displayName": "KKC CODE"},
           "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
           "authenticatorSelection": sel,
           "timeout": 60000, "attestation": "none",
           "excludeCredentials": [{"type": "public-key", "id": c["id"]} for c in creds]}
    return h._done(200, json.dumps(out).encode())
def auth_register_finish(h, b):
    if wauth is None: return h._reject_post(503)
    try: creds = _cred_load(strict=True)
    except _CredBroken: return h._reject_post(503)
    first = not creds
    if ((not is_authed(h, allow_xt=False)) if creds else (not _reg_flag_ok())): return h._reject_post(403)
    if first and not _reg_code_ok(b.get("reg", "") if isinstance(b, dict) else ""): return h._reject_post(403)   # 첫 등록 번호
    try:
        cdj = wauth.b64u_dec(b["clientDataJSON"]); d = json.loads(cdj.decode())
        if d.get("type") != "webauthn.create": return h._reject_post(400)
        if d.get("origin") not in WT_WAORIG: return h._reject_post(400)
        if not _pend_take(d.get("challenge", "")): return h._reject_post(400)
        att = wauth.cbor_decode(wauth.b64u_dec(b["attestationObject"]))
        info = wauth.parse_auth_data(att["authData"])
        if info["rpIdHash"] != hashlib.sha256(WT_RPID.encode()).digest(): return h._reject_post(400)
        if not info["up"] or not info["uv"] or not info["cose"]: return h._reject_post(400)   # UV(생체) 강제
        pem = wauth.cose_ec2_to_pem(info["cose"]); cid = wauth.b64u_enc(info["credId"])
        with CRED_LOCK:
            try: cur = _cred_load(strict=True)
            except _CredBroken: return h._reject_post(503)
            if first and cur: return h._reject_post(409)
            cs = [c for c in cur if c.get("id") != cid]
            cs.append({"id": cid, "pem": pem, "signCount": info["signCount"], "ts": int(time.time())})
            if not _cred_save(cs): return h._reject_post(500)   # 저장 못 했으면 쿠키를 주지 않고 창도 닫지 않는다(다시 하면 된다)
        try: os.unlink(REGISTER_FLAG)                          # 1회성: 첫 등록 성공 즉시 플래그 제거(TOFU 창 닫힘)
        except Exception: pass
        return _respond_cookie(h, 200, b'{"ok":true}', _mkcookie(86400 * 7))
    except Exception:
        return h._reject_post(400)
def auth_login_begin(h):
    if wauth is None: return h._done(503)
    creds = _cred_load()
    if not creds: return h._done(400, b'{"registered":false}')
    ch = wauth.b64u_enc(os.urandom(32)); _pend_add(ch)
    out = {"challenge": ch, "rpId": WT_RPID, "timeout": 60000, "userVerification": "required",
           "allowCredentials": [{"type": "public-key", "id": c["id"]} for c in creds]}
    return h._done(200, json.dumps(out).encode())
def auth_login_finish(h, b):
    if wauth is None: return h._reject_post(503)
    try:
        cdj = wauth.b64u_dec(b["clientDataJSON"]); d = json.loads(cdj.decode())
        if d.get("type") != "webauthn.get": return h._reject_post(400)
        if d.get("origin") not in WT_WAORIG: return h._reject_post(400)
        if not _pend_take(d.get("challenge", "")): return h._reject_post(400)
        cid = b["id"]; cred = next((c for c in _cred_load() if c.get("id") == cid), None)
        if not cred: return h._reject_post(400)
        ad = wauth.b64u_dec(b["authenticatorData"]); info = wauth.parse_auth_data(ad)
        if info["rpIdHash"] != hashlib.sha256(WT_RPID.encode()).digest(): return h._reject_post(400)
        if not info["up"] or not info["uv"]: return h._reject_post(400)   # UV(생체) 강제
        signed = ad + hashlib.sha256(cdj).digest()
        if not wauth.verify_es256(cred["pem"], signed, wauth.b64u_dec(b["signature"])): return h._reject_post(403)
        nc = info["signCount"]
        _old = cred.get("signCount") if isinstance(cred.get("signCount"), int) else 0
        if (nc or _old) and nc <= _old:
            print("[auth] 서명 횟수 역행 — 거절(저장 %d · 받은 %d)" % (_old, nc), flush=True)
            return h._reject_post(403)
        _race = False
        with CRED_LOCK:
            try:
                cs = _cred_load(strict=True)
                for c in cs:
                    if c.get("id") == cid:
                        _cur = c.get("signCount") if isinstance(c.get("signCount"), int) else 0
                        if (nc or _cur) and nc <= _cur: _race = True; break
                        c["signCount"] = nc; c["last"] = int(time.time())
                if cs and not _race: _cred_save(cs)   # 빈 목록으로 덮지 않는다(그사이 못 읽었으면 갱신만 건너뛴다)
            except _CredBroken: pass
        if _race:
            print("[auth] 서명 횟수 역행(겹친 로그인) — 거절(받은 %d)" % nc, flush=True)
            return h._reject_post(403)
        return _respond_cookie(h, 200, b'{"ok":true}', _mkcookie(86400 * 7))
    except Exception:
        return h._reject_post(400)
def auth_xtoken(h):
    # xtoken은 패스키 세션(쿠키)으로만 발급 — 유출된 xtoken이 자기복제로 무한 갱신하는 체인 차단.
    # 인증 비활성(WT_AUTH off/NOAUTH)일 땐 기존대로 발급(mac 탭 호환).
    if not (XAUTH_SECRET and wauth): return h._done(401)
    ck = _cookie_from(h.headers)
    cookie_ok = _cookie_ok(ck)
    if cookie_ok or cf_access_ok(h) or ts_peer_ok(h) or not WT_AUTH or WT_NOAUTH:   # CF Access(구글) 세션도 xtoken 발급 허용(다른 맥 교차출처용). CF JWT는 자기복제 체인 아님(CF 발급)이라 안전.
        return h._done(200, wauth.xtoken_make(XAUTH_SECRET, 2 * 3600).encode())   # 12h->2h: 클라가 50분마다 갱신하므로 무손실, 유출시 노출창 축소
    return h._done(401)

_WSCLOSE_F = os.path.join(HOME, "Library/Logs/kkc-code/wt-reconnect.log")
def _wsclose_write(h, q):
    try:
        hh = h.headers
        via = "cf" if (hh.get("Cf-Ray") or hh.get("Cf-Connecting-Ip")) else ("ts" if hh.get("Tailscale-User-Login") else "local")
        line = "%s code=%s up=%s m=%s via=%s vis=%s r=%s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"),
            str(q.get("code", ["?"])[0])[:6], str(q.get("up", ["?"])[0])[:8], str(q.get("m", ["?"])[0])[:12],
            via, str(q.get("vis", ["?"])[0])[:8], str(q.get("r", [""])[0])[:60].replace("\n", " "))
        os.makedirs(os.path.dirname(_WSCLOSE_F), exist_ok=True)
        if os.path.exists(_WSCLOSE_F) and os.path.getsize(_WSCLOSE_F) > 2_000_000:
            os.replace(_WSCLOSE_F, _WSCLOSE_F + ".1")      # 2MB 넘으면 1세대만 남기고 회전
        with open(_WSCLOSE_F, "a") as f:
            f.write(line)
    except Exception:
        pass

_WSC_WEEK = {"key": None, "at": 0.0, "v": None}
def _wsclose_week():
    try:
        key = tuple((int(os.stat(p).st_mtime), os.stat(p).st_size) if os.path.exists(p) else None for p in (_WSCLOSE_F + ".1", _WSCLOSE_F))
    except Exception:
        key = None
    now = time.time()
    if _WSC_WEEK["v"] is not None and _WSC_WEEK["key"] == key and now - _WSC_WEEK["at"] < 600:
        return _WSC_WEEK["v"]
    out = {"n": 0, "vis": 0, "hid": 0, "unk": 0, "via": {}, "codes": {}, "days": 7}
    cut = now - 7 * 86400
    for p in (_WSCLOSE_F + ".1", _WSCLOSE_F):
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for ln in fh:
                    try: t = time.mktime(time.strptime(ln[:19], "%Y-%m-%d %H:%M:%S"))
                    except Exception: continue
                    if t < cut: continue
                    kv = dict(x.split("=", 1) for x in ln[20:].split(" ")[:6] if "=" in x)
                    out["n"] += 1
                    v = kv.get("vis", "?")
                    if v == "hidden": out["hid"] += 1
                    elif v == "visible": out["vis"] += 1
                    else: out["unk"] += 1
                    for fk, fv in (("via", kv.get("via", "?")), ("codes", kv.get("code", "?"))):
                        out[fk][fv[:8]] = out[fk].get(fv[:8], 0) + 1
        except Exception:
            pass
    _WSC_WEEK.update({"key": key, "at": now, "v": out})
    return out

_IMEDBG_F = os.path.join(HOME, ".kkc-code", "wt-imedebug")
_imedbg = {"at": 0.0, "on": False}
def _IMEDBG_ON():
    """진단 플래그. 프레임마다 stat 하면 키 입력 경로에 부담이라 5초 캐시."""
    n = time.time()
    if n - _imedbg["at"] > 5:
        _imedbg["at"] = n
        try: _imedbg["on"] = os.path.exists(_IMEDBG_F)
        except Exception: _imedbg["on"] = False
    return _imedbg["on"]

TERM_SEM = threading.BoundedSemaphore(6)   # 동시 활성 /term 연결 상한(단일 사용자: mini+mac 탭+재연결 여유). 초과=503 → 폭주 재연결의 스레드/FD 고갈 방지
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
def _ws_accept(key):
    return base64.b64encode(hashlib.sha1((key + _WS_GUID).encode()).digest()).decode()
def _ws_recv_frame(sock):
    # 클라(브라우저)→서버 마스킹 WS 프레임 1개 읽어 payload 반환. close/에러=None. 제어용(작은 텍스트)만.
    def _rd(n):
        b = b""
        while len(b) < n:
            try: c = sock.recv(n - len(b))
            except Exception: return None
            if not c: return None
            b += c
        return b
    hd = _rd(2)
    if not hd: return None
    op = hd[0] & 0x0f; masked = hd[1] & 0x80; ln = hd[1] & 0x7f
    if ln == 126:
        e = _rd(2); ln = int.from_bytes(e, "big") if e else -1
    elif ln == 127:
        e = _rd(8); ln = int.from_bytes(e, "big") if e else -1
    if ln < 0 or ln > 4096: return None          # 제어 메시지는 작음 — 비정상 크기면 종료
    mk = _rd(4) if masked else b""
    if masked and mk is None: return None
    pl = _rd(ln) if ln else b""
    if pl is None: return None
    if op == 0x8: return None                     # close
    if op == 0x9: return b""                       # ping → 무시
    if masked and pl: pl = bytes(pl[i] ^ mk[i % 4] for i in range(len(pl)))
    return pl
def _ws_origin_ok(h):
    o = (h.headers.get("Origin") or "").strip()
    if not o: return False
    if o in ALLOWED_ORIGINS: return True
    try: return urllib.parse.urlparse(o).netloc.lower() == (h.headers.get("Host") or "").strip().lower() != "" and _host_ok(h)
    except Exception: return False
def ctl_proxy(h, q):
    # 컨트롤 WS(/ctl): 스크롤 등 제어를 이미 인증된 웜 WS로 — 스크롤마다 HTTP+CF Access 재검증/왕복 회피.
    if not _ws_origin_ok(h): return h._done(403)   # 🌐 인증보다 먼저 — 남의 출처는 인증 가지를 타 보지도 못한다
    if WT_AUTH and not WT_NOAUTH:
        ok = False; ck = _cookie_from(h.headers)
        if _cookie_ok(ck): ok = True
        if not ok:
            t = q.get("t", [""])[0]
            if t and XAUTH_SECRET and wauth and wauth.xtoken_valid(XAUTH_SECRET, t): ok = True
        if not ok and cf_access_ok(h): ok = True
        if not ok and ts_peer_ok(h): ok = True   # 테일넷 지정 기기. ★WS 도 같이 고쳐야 한다 — is_authed 만 고치면 화면은 열리고 터미널만 401 이 된다
        if not ok: return h._done(401)
    key = h.headers.get("Sec-WebSocket-Key", "")
    if not key: return h._done(400)
    resp = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Accept: %s\r\n\r\n") % _ws_accept(key)
    cli = h.connection
    try: h.wfile.flush()
    except Exception: pass
    try: cli.sendall(resp.encode())
    except Exception: return
    h.close_connection = True; h.wfile = _io.BytesIO()
    try: cli.setblocking(True); cli.settimeout(330)
    except Exception: pass
    while True:
        pl = _ws_recv_frame(cli)
        if pl is None: break
        if not pl: continue
        try:
            p = pl.decode("utf-8", "ignore").strip().split(":")
            cmd = p[0]; n = int(p[1]) if len(p) > 1 and p[1].isdigit() else 40
            raw = int(p[1]) if len(p) > 1 and p[1].isdigit() else 0   # pos는 스크롤백 전체 범위라 200 클램프를 쓰면 안 됨
            n = min(200, max(1, n)); tgt = _win_target(p[2] if len(p) > 2 else "")
            if cmd == "pos":   # 📜 세로 스크롤바 절대 위치 이동(플리커 없는 상대 이동으로 수행)
                _scroll_to(tgt, raw)
            elif cmd in ("up", "dn"):
                tmux("copy-mode", "-e", "-t", tgt)
                tmux("send-keys", "-t", tgt, "-X", "-N", str(n), "scroll-up" if cmd == "up" else "scroll-down")
            elif cmd == "top":
                tmux("copy-mode", "-e", "-t", tgt); tmux("send-keys", "-X", "-t", tgt, "history-top")
            elif cmd == "bot":
                tmux("send-keys", "-X", "-t", tgt, "cancel")
        except Exception: pass
def term_proxy(h, q):
    # auth: cookie (same-origin) or xtoken (?t= cross-origin). 바깥 기기는 여기로만 ttyd 에 닿는다(이 Mac 안에서의 직결은 ttyd 쪽에서 막는다 — claude-webterm.sh).
    if not _ws_origin_ok(h): return h._done(403)
    if WT_AUTH and not WT_NOAUTH:
        ok = False
        ck = _cookie_from(h.headers)
        if _cookie_ok(ck): ok = True
        if not ok:
            t = q.get("t", [""])[0]
            if t and XAUTH_SECRET and wauth and wauth.xtoken_valid(XAUTH_SECRET, t): ok = True
        if not ok and cf_access_ok(h): ok = True   # CF Access(구글) 통과 = 인증(CF 경로 WS /term). 테일넷은 헤더 없어 False라 무영향
        if not ok and ts_peer_ok(h): ok = True   # 테일넷 지정 기기. ★WS 도 같이 고쳐야 한다 — is_authed 만 고치면 화면은 열리고 터미널만 401 이 된다
        if not ok: return h._done(401)
    key = h.headers.get("Sec-WebSocket-Key", "")
    if not key: return h._done(400)
    try:
        up = _ttyd_connect(4)
    except Exception:
        return h._done(502)
    if not TERM_SEM.acquire(blocking=False):       # 동시 /term 상한 초과 → 거부(자원고갈 방지)
        try: up.close()
        except Exception: pass
        return h._done(503)
    try:
        ck2 = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /ws HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: tty\r\n"
               "Origin: http://127.0.0.1:%d\r\n\r\n") % (WT_TTYD, ck2, WT_TTYD)
        up.sendall(req.encode()); up.settimeout(4); buf = b""
        while b"\r\n\r\n" not in buf:
            d = up.recv(4096)
            if not d: up.close(); return h._done(502)
            buf += d
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            up.close(); return h._done(502)
        resp = ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Accept: %s\r\nSec-WebSocket-Protocol: tty\r\n\r\n") % _ws_accept(key)
        cli = h.connection
        try: h.wfile.flush()
        except Exception: pass
        cli.sendall(resp.encode())
        if rest:
            cli.sendall(rest)
        h.close_connection = True
        h.wfile = _io.BytesIO()                 # detach buffered writer so framework's post-flush is harmless
        cli.setblocking(True); up.setblocking(True); cli.settimeout(120); up.settimeout(120)   # KKC-AUTH-FIX v1: bounded send -> stuck client unwinds (no infinite-block thread/fd leak)
        socks = [cli, up]
        while True:
            try: r, _, e = select.select(socks, [], socks, 300)
            except Exception: break
            if e: break
            if not r: continue                      # idle terminal stays connected (was: break = 5min disconnect)
            stop = False
            for s in r:
                try: data = s.recv(65536)
                except Exception: data = b""
                if not data: stop = True; break
                if s is cli and _IMEDBG_ON():
                    try:
                        _f = os.path.join(HOME, "Library/Logs/kkc-code/wt-imedebug.log")
                        if os.path.exists(_f) and os.path.getsize(_f) > 2_000_000: os.replace(_f, _f + ".1")
                        with os.fdopen(os.open(_f, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as _fh:
                            _fh.write("%s C>U %s\n" % (time.strftime("%H:%M:%S"), data[:300].hex()))
                    except Exception: pass
                try: (up if s is cli else cli).sendall(data)
                except Exception: stop = True; break
            if stop: break
    except Exception:
        pass
    finally:
        try: up.close()
        except Exception: pass
        TERM_SEM.release()
    return
# === /KKC-AUTH-BLOCK v1 ===

class H(BaseHTTPRequestHandler):
    timeout = float(os.environ.get("WT_READ_TIMEOUT") or 30)      # 환경값은 시험이 줄일 때만 쓴다
    _WRITE_TIMEOUT = 600
    def send_response(self, code, message=None):
        # 🩺 /file 응답마다 한 줄(_file_diag) — 인증·CSRF 거절, 없음, 조각(206)까지 모든 응답이 여기를 한 번 지난다
        try:
            if getattr(self, "command", None) == "GET" and str(getattr(self, "path", "")).startswith("/file?"): _file_diag(self, code)
        except Exception:
            pass
        return BaseHTTPRequestHandler.send_response(self, code, message)
    def _read_json(self, maxn=65536):
        try:
            n=int(self.headers.get("Content-Length","0"))
            if n<=0 or n>maxn: return None
            return json.loads(self.rfile.read(n))
        except Exception: return None
    def _cors(self):
        o = self.headers.get("Origin")
        if o in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", o)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-WT-XT, X-WT")
        self.send_header("Access-Control-Max-Age", "7200")
        self.send_header("Vary", "Origin")
    def _done(self, code, body=b""):
        try: OPLOG.append({"t":int(time.time()),"m":self.command,"p":urllib.parse.urlparse(self.path).path[:60],"c":code})
        except Exception: pass
        self.send_response(code); self._cors()
        if body and len(body) >= 1400 and body[:1] in (b"{", b"[") and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            try:
                import gzip as _gz
                _z = _gz.compress(body, compresslevel=5, mtime=0)
                if len(_z) < len(body):
                    body = _z; self.send_header("Content-Encoding", "gzip"); self.send_header("Vary", "Accept-Encoding")
            except Exception: pass
        self.send_header("Content-Length", str(len(body)))
        if body: self.send_header("Content-Type", "text/plain"); self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if body: self.wfile.write(body)
    def do_OPTIONS(self): self._done(204)
    def _csrf_ok(self):
        # 상태변경 GET(/win select·kill·proj·new, /k 등)의 CSRF/루프백 방어.
        # cross-origin <img>/<form> GET은 Origin이 없고 Referer도 우리 출처가 아님 → 거부.
        o = self.headers.get("Origin")
        if o is not None:
            return o in ALLOWED_ORIGINS                  # 명시적 cross-origin: 허용 출처만(mac 탭 등)
        if self.headers.get("X-WT") == "1":
            return True                                  # 신규 클라이언트의 명시 동일출처 신호(보강)
        r = self.headers.get("Referer") or ""            # same-origin GET은 Origin 없음 → Referer로 판정
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site" and r:
            try:
                if urllib.parse.urlparse(r).netloc == (self.headers.get("Host") or ""): return False
            except Exception: pass
        if any(r == a or r.startswith(a + "/") for a in ALLOWED_ORIGINS):
            return True
        host = self.headers.get("Host")                  # 진짜 same-origin(예: 이 맥 로컬 localhost/127.0.0.1로 연 경우)도 허용 — evil은 Referer host≠Host라 여전히 차단
        if host and r:
            try:
                if urllib.parse.urlparse(r).netloc == host: return True
            except Exception: pass
        return False
    def _reject_post(self, code):
        # close the connection on POST errors so unread body can't desync keep-alive
        self.close_connection = True
        self.send_response(code); self._cors()
        self.send_header("Content-Length", "0"); self.send_header("Connection", "close")
        self.end_headers()
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path == "/wsclose":
                _q = urllib.parse.parse_qs(u.query or "")
                if not _ws_origin_ok(self): return self._reject_post(403)
                if WT_AUTH and not WT_NOAUTH:
                    _ok = False
                    _ck = _cookie_from(self.headers)
                    if _cookie_ok(_ck): _ok = True
                    if not _ok:
                        _t = _q.get("t", [""])[0]
                        if _t and XAUTH_SECRET and wauth and wauth.xtoken_valid(XAUTH_SECRET, _t): _ok = True
                    if not _ok and cf_access_ok(self): _ok = True
                    if not _ok and ts_peer_ok(self): _ok = True
                    if not _ok: return self._reject_post(401)
                if not _rl_ok("wsclose", 60, 60): return self._reject_post(429)
                try:
                    _n = int(self.headers.get("Content-Length") or 0)
                    if _n > 0: self.rfile.read(min(_n, 4096))   # 본문은 안 쓴다(주소에 다 있다) — 읽어 두지 않으면 연결이 꼬인다
                except Exception:
                    pass
                _wsclose_write(self, _q)
                return self._reject_post(204)
            if u.path == "/auth/login-finish":
                if not _rl_caller(self, "authfin", 20, 30): return self._reject_post(429)
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                return auth_login_finish(self, self._read_json() or {})
            if u.path == "/auth/register-finish":
                if not _rl_caller(self, "authfin", 20, 30): return self._reject_post(429)
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                return auth_register_finish(self, self._read_json() or {})
            if u.path == "/imelog":
                if not _ws_origin_ok(self): return self._reject_post(403)
                if WT_AUTH and not WT_NOAUTH:
                    _ok = False
                    _ck = _cookie_from(self.headers)
                    if _cookie_ok(_ck): _ok = True
                    if not _ok:
                        _q = urllib.parse.parse_qs(u.query or "")
                        _t = _q.get("t", [""])[0]
                        if _t and XAUTH_SECRET and wauth and wauth.xtoken_valid(XAUTH_SECRET, _t): _ok = True
                    if not _ok and cf_access_ok(self): _ok = True
                    if not _ok and ts_peer_ok(self): _ok = True
                    if not _ok: return self._reject_post(401)
                if not _IMEDBG_ON(): return self._reject_post(204)
                if not _rl_ok("imelog", 20, 60): return self._reject_post(429)
                try:
                    _n = int(self.headers.get("Content-Length") or 0)
                    _b = self.rfile.read(min(_n, 200000)) if _n > 0 else b""
                    _f = os.path.join(HOME, "Library/Logs/kkc-code/wt-imeclient.log")
                    if os.path.exists(_f) and os.path.getsize(_f) > 2_000_000: os.replace(_f, _f + ".1")
                    with os.fdopen(os.open(_f, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as _fh:   # 🔒 나만 읽게(위와 같게)
                        _fh.write("==== %s ====\n%s\n" % (time.strftime("%H:%M:%S"), _b.decode("utf-8", "replace")))
                except Exception: pass
                return self._reject_post(204)
            if u.path == "/auth/logout":
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                _lck = _cookie_from(self.headers)
                if _cookie_ok(_lck): _revoke_cookie(_lck)   # 서명이 맞는 쿠키일 때만(남이 지어낸 번호로 목록을 채우지 못하게)
                return _respond_cookie(self, 200, b'{"ok":true}', _clearcookie())
            _gated = u.path not in TOKEN_POST
            if WT_AUTH and not WT_NOAUTH and _gated and not is_authed(self):
                return self._reject_post(401)
            if _gated:   # CSRF 중앙 게이트(GET과 대칭): POST는 Origin 필수 — 라우트별 복붙 체크의 누락 구멍 봉인(push-subscribe no-Origin 통과·push-unsubscribe 무체크였음). 신규 POST는 GATED_POST에만 넣으면 인증+Origin 자동.
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
            if u.path == "/cellbrowser":
                if not _rl_ok("cellbrowser", 40, 10): return self._reject_post(429)
                b = self._read_json(maxn=8000)
                if not isinstance(b, dict): return self._reject_post(400)
                _act = str(b.get("act") or "")
                if _act == "take": _r = _eb_take(b.get("space"))
                elif _act in ("click", "type", "key", "back", "reload", "give", "rebind", "login", "otp"): _r = _eb_act(b.get("space"), str(b.get("tok") or ""), _act, b)
                else: return self._reject_post(400)
                b = None   # 값이 든 본문을 바로 놓는다
                return self._done(200, json.dumps(_r, ensure_ascii=False).encode())
            if u.path == "/uclick":
                if not _rl_ok("uclick", 30, 60): return self._reject_post(429)
                b = self._read_json(maxn=16000)
                if not isinstance(b, dict): return self._reject_post(400)
                try: _uc_add(b.get("k"), str(b.get("d", "")))
                except Exception: return self._reject_post(500)
                return self._reject_post(204)
            if u.path == "/say-long":
                if not _rl_ok("saylong", 10, 10): return self._reject_post(429)
                b = self._read_json(maxn=400000) or {}
                _lt = _win_req({"win": [str(b.get("win", ""))], "id": [str(b.get("id", ""))], "name": [str(b.get("name", ""))]})
                if _lt is None: return self._done(409, _WIN_MOVED)
                try: _c, _b = _say_once(b.get("cid", ""), lambda: _say_long(_lt, str(b.get("name", ""))[:60], b.get("text", ""), bool(b.get("clear")), bool(b.get("merge"))), _say_fp(str(b.get("win", ""))[:24], str(b.get("text", ""))))   # 📮 cid
                except Exception: return self._reject_post(500)
                return self._done(_c, _b)
            if u.path == "/unqueue":
                if not _rl_ok("unqueue", 10, 10): return self._reject_post(429)
                b = self._read_json(maxn=200000) or {}
                _ut = _win_req({"win": [str(b.get("win", ""))], "id": [str(b.get("id", ""))], "name": [str(b.get("name", ""))]})
                if _ut is None: return self._done(409, _WIN_MOVED)
                try: _c, _b = _unqueue(_ut, str(b.get("name", ""))[:60], str(b.get("text", ""))[:8000], bool(b.get("clear")))
                except Exception: return self._reject_post(500)
                return self._done(_c, _b)
            if u.path in ("/froots-add", "/froots-del"):
                # 📌 미리보기 폴더 등록 · 빼기(wt_media.froot_* 주석) — 등록 못 하는 곳은 그쪽이 까닭으로 거절한다. 인증·Origin 은 GATED_POST 가 본다.
                if not _rl_ok("froots", 20, 60): return self._reject_post(429)
                b = self._read_json(maxn=4000) or {}
                r = froot_add(str(b.get("p", ""))) if u.path == "/froots-add" else froot_del(str(b.get("k", "")))
                return self._done(200, json.dumps(r, ensure_ascii=False).encode())
            if u.path in ("/tcc-ask", "/tcc-fda"):
                if not _rl_ok("tcc", 6, 60): return self._reject_post(429)
                if u.path == "/tcc-ask": return self._done(200, json.dumps({"started": bool(tcc_ask())}).encode())
                if not _client_is_self(self): return self._done(200, json.dumps({"ok": 0, "why": "remote"}).encode())
                return self._done(200, json.dumps({"ok": 1 if tcc_fda_open() else 0}).encode())
            if u.path == "/reveal":
                if not _rl_ok("reveal", 20, 60): return self._reject_post(429)
                _q = urllib.parse.parse_qs(u.query or "")
                try: _c, _b = _reveal(self, (_q.get("win") or [""])[0][:24], (_q.get("loc") or [""])[0][:24], _fix_fname((_q.get("sub") or [""])[0])[:1024])
                except Exception: return self._reject_post(500)
                return self._done(_c, _b)
            if u.path == "/ack":
                if not _rl_ok("ack", 120, 60): return self._reject_post(429)
                b = self._read_json(maxn=200000) or {}
                try: _n = _acks_merge(b.get("acks") if isinstance(b.get("acks"), dict) else {})
                except Exception: return self._reject_post(500)
                return self._done(200, json.dumps({"ok": 1, "n": _n}).encode())
            if u.path == "/cell-viewed":
                b=self._read_json() or {}; want=_agent_token()
                if not want or not _tok_eq(b.get("token",""), want): return self._reject_post(403)
                return self._done(200, json.dumps({"at": int(_VIEWED.get(str(b.get("name",""))[:40], 0))}).encode())
            if u.path == "/agent-event":
                # Claude Code 훅(agent-hook.js) -> 창별 상태 기록. 토큰 게이트(루프백 서버-서버, Origin 없음).
                b=self._read_json() or {}; want=_agent_token()
                if not want or not _tok_eq(b.get("token",""), want): return self._reject_post(403)
                wi=str(b.get("wi",""))[:8]
                if not wi.isdigit(): return self._reject_post(400)
                st=str(b.get("state","")).lower()
                if st not in ("idle","working","needs-input"): st="idle"
                entry={"state":st,"ev":str(b.get("ev",""))[:24],"name":str(b.get("wn",""))[:40],
                       "tool":str(b.get("tool",""))[:40],"cmd":str(b.get("cmd",""))[:160],
                       "sid":"".join(c for c in str(b.get("sid",""))[:64] if c.isalnum() or c in "._-"),"cwd":str(b.get("cwd",""))[:300],"text":str(b.get("text",""))[:1200],"ts":int(time.time()),
                       "err":"".join(c for c in str(b.get("err",""))[:40] if c.isalnum() or c in "_-"),   # D5: StopFailure 오류 종류(rate_limit 등)
                       "sub":1 if b.get("sub") in (1,True,"1") else 0,
                       "over":1 if b.get("over") in (1,True,"1") else 0,
                       "src":str(b.get("src","")) if str(b.get("src","")) in ("owner","other") else "",
                       "ss":"".join(c for c in str(b.get("ss",""))[:16] if c.isalnum())}               # SessionStart 까닭(startup·resume·clear·compact)
                if b.get("inn") in (1,True,"1"): entry["inn"]=1
                _bgr=b.get("bg")
                if isinstance(_bgr,list):
                    _bg=[]
                    for _x in _bgr[:8]:
                        if not isinstance(_x,dict): continue
                        _bi="".join(c for c in str(_x.get("id",""))[:40] if c.isalnum() or c in "._-")
                        if not _bi: continue
                        _bo={"id":_bi,"k":"".join(c for c in str(_x.get("k",""))[:16] if c.isalnum() or c in "_-"),"d":str(_x.get("d",""))[:120]}
                        try:
                            _bt=int(_x.get("t0") or 0)
                            if 0<_bt<=int(time.time())+60: _bo["t0"]=_bt
                        except Exception: pass
                        _bg.append(_bo)
                    entry["bg"]=_bg
                if _agent_event_apply(wi, entry): _ask_probe_tick(wi, entry, b.get("asks"))
                return self._done(200, b"ok")
            if u.path == "/push-subscribe":
                o=self.headers.get("Origin")
                if o is not None and o not in ALLOWED_ORIGINS: return self._reject_post(403)
                b=self._read_json() or {}; sub=b.get("sub")
                if not isinstance(sub,dict) or not sub.get("endpoint"): return self._reject_post(400)
                subs=[x for x in _push_load() if x.get("sub",{}).get("endpoint")!=sub["endpoint"]]
                subs=subs[-19:]+[{"sub":sub,"ua":str(b.get("ua",""))[:200],"label":str(b.get("label",""))[:40],"ts":int(time.time())}]
                return self._done(200, b"ok") if _push_save(subs) else self._reject_post(500)
            if u.path == "/push-unsubscribe":
                b=self._read_json() or {}; ep=b.get("endpoint")
                if ep: _push_save([x for x in _push_load() if x.get("sub",{}).get("endpoint")!=ep])
                return self._done(200, b"ok")
            if u.path == "/push-send":
                if not _rl_caller(self, "pushsend", 30, 10): return self._reject_post(429)   # 알림 스팸/DoS 방어(다른 맥->이 맥 크로스머신 호출이라 토큰게이트는 유지)
                b=self._read_json() or {}; want=_push_token()      # token-gated (constant-time); NOT origin-gated (server-to-server hook)
                if not want or not _tok_eq(b.get("token",""), want): return self._reject_post(403)
                ri=bool(b.get("requireInteraction",False))
                tag=str(b.get("tag","kkc-claude"))[:40]
                kind=str(b.get("kind",""))[:12]
                if tag in _mute_load():                              # 🔕 이 셀 음소거됨 → 보류
                    _push_log({"kind": kind or "?", "tag": tag, "title": str(b.get("title",""))[:80], "res": "muted"})
                    return self._done(200, b'{"sent":0,"skipped":"muted"}')
                dnd=_dnd_load()                                      # 🌙 조용한 시간이면 보류(긴급+예외설정이면 통과)
                if _in_quiet_hours(dnd, time.localtime().tm_hour) and not (ri and dnd.get("urgentBypass", True)):
                    _push_log({"kind": kind or "?", "tag": tag, "title": str(b.get("title",""))[:80], "res": "dnd"})
                    return self._done(200, b'{"sent":0,"skipped":"dnd"}')
                _acts=b.get("actions",[]); _acts=_acts[:3] if isinstance(_acts,list) else []
                _acts=[dict({"action":str(a.get("action",""))[:24],"title":str(a.get("title",""))[:20]},
                            **({"type":"text","placeholder":str(a.get("placeholder",""))[:60]} if a.get("type")=="text" else {}))
                       for a in _acts if isinstance(a,dict) and a.get("action")]
                payload=json.dumps({"title":str(b.get("title","Claude Code"))[:80],"body":str(b.get("body",""))[:300],
                    "url":str(b.get("url","/"))[:200],"tag":tag,"kind":kind,
                    "requireInteraction":ri,"renotify":bool(b.get("renotify",False)),"actions":_acts})
                try:
                    p=subprocess.run(["/bin/bash","-lc",'node "$0"',PUSH_SEND_JS], input=payload, capture_output=True, text=True, timeout=25)
                    return self._done(200, (p.stdout or "").encode())
                except Exception:
                    return self._reject_post(500)
            if u.path in ("/ai-acct", "/limit-ask"):     # 🔑 계정 추가 · 고르기 · 지우기 / ⏳ 한도 묻기에 답함 — 인증 · Origin 은 위 관문
                if not _rl_ok("aiacct-post", 60, 20): return self._reject_post(429)
                _pc1, _pr1 = (_ai_post if u.path == "/ai-acct" else _la_post)(self._read_json() or {})
                return self._done(_pc1, json.dumps(_pr1, ensure_ascii=False).encode())
            if u.path == "/push-dnd":
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                b=self._read_json() or {}
                try: s=int(b.get("start",22))%24
                except Exception: s=22
                try: e=int(b.get("end",7))%24
                except Exception: e=7
                d={"enabled":bool(b.get("enabled")),"start":s,"end":e,"urgentBypass":b.get("urgentBypass",True) is not False}
                if not _dnd_save(d): return self._reject_post(500)
                return self._done(200, json.dumps(d).encode())
            if u.path == "/push-mute":
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                b=self._read_json() or {}; tag=str(b.get("tag","")).strip()[:40]
                if not tag: return self._reject_post(400)
                s=_mute_load()
                if b.get("muted"):
                    if tag not in s and len(s)>=200: return self._done(429, json.dumps(sorted(s)).encode())   # 무한 증식 방지(구독20·예약30처럼 캡)
                    s.add(tag)
                else: s.discard(tag)
                if not _mute_save(s): return self._reject_post(500)
                return self._done(200, json.dumps(sorted(s)).encode())
            if u.path == "/paste-file":
                # 드롭/첨부한 일반 파일(텍스트·코드 등)을 맥에 저장 → 절대경로 반환(Claude가 Read로 읽게). 이미지는 /paste-image.
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                if not _rl_ok("paste", 30, 30): return self._reject_post(429)
                raw = self.headers.get("Content-Length", "")
                if not raw.isdigit(): return self._reject_post(411)
                n = int(raw)
                if n <= 0 or n > MAX_UPLOAD:
                    print("[paste-file] 413 크기거부 %d B (상한 %d)" % (n, MAX_UPLOAD), flush=True)
                    return self._reject_post(413)
                qn = urllib.parse.parse_qs(u.query).get("name", ["file"])[0]
                base = _paste_base(qn)
                safe = "".join(c if (c.isalnum() or c in "._-") else "_" for c in base).lstrip(".") or "file"
                _ensure_paste_dir()
                name = _paste_name(safe)
                fp = os.path.join(PASTE_DIR, name)
                if os.path.dirname(os.path.realpath(fp)) != os.path.realpath(PASTE_DIR): return self._reject_post(400)
                tmp = fp + ".tmp"
                if not _paste_hold(n):
                    print("[paste-file] 507 자리 모자람 %d B" % n, flush=True)
                    _paste_drain(self.rfile, n)
                    return self._reject_post(507)
                try: got, _h = _paste_stream(self.rfile, n, tmp)     # 받는 대로 디스크에(2 GiB 까지 · 메모리에 안 모은다)
                finally: _paste_release(n)
                if got < 0:
                    print("[paste-file] 400 덜 받음(끊김) %d B 예정" % n, flush=True)
                    return self._reject_post(400)
                os.replace(tmp, fp)
                _cleanup_pastes()
                return self._done(200, fp.encode())
            if u.path == "/img-fetch":
                if self.headers.get("Origin") not in ALLOWED_ORIGINS: return self._reject_post(403)
                if not _rl_ok("imgfetch", 20, 60): return self._reject_post(429)
                b = self._read_json(16384) or {}
                url = b.get("url") if isinstance(b, dict) and isinstance(b.get("url"), str) else ""
                code, data, ct, _nm, why = _img_fetch(url)
                if code != 200 or not data:
                    try: _h = (urllib.parse.urlsplit(url).hostname or "?")[:80]
                    except Exception: _h = "?"
                    print("[img-fetch] %d %s host=%s" % (code, why, _h), flush=True)
                    return self._reject_post(code if code in (400, 403, 413, 415, 502, 508) else 502)
                try: OPLOG.append({"t":int(time.time()),"m":"POST","p":"/img-fetch","c":200})
                except Exception: pass
                self.send_response(200); self._cors()
                self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Content-Type-Options", "nosniff"); self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Disposition", "attachment")   # 이 응답을 주소로 열어도 화면에 그리지 않고 내려받기로
                self.end_headers(); self.wfile.write(data)
                return
            if u.path != "/paste-image":
                return self._reject_post(404)
            if self.headers.get("Origin") not in ALLOWED_ORIGINS:   # POST -> Origin 필수(curl 차단)
                return self._reject_post(403)
            if not _rl_ok("paste", 30, 30): return self._reject_post(429)
            ct = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if ct not in PASTE_TYPES:
                print("[paste-image] 415 타입거부 ct=%r ua=%r" % (ct, (self.headers.get("User-Agent") or "")[:70]), flush=True)
                return self._reject_post(415)
            ext, magics = PASTE_TYPES[ct]
            raw = self.headers.get("Content-Length", "")
            if not raw.isdigit():
                return self._reject_post(411)
            n = int(raw)
            if n <= 0 or n > MAX_UPLOAD:
                print("[paste-image] 413 크기거부 %d B (상한 %d) ct=%r" % (n, MAX_UPLOAD, ct), flush=True)
                return self._reject_post(413)
            _ensure_paste_dir()
            tmpi = os.path.join(PASTE_DIR, "paste-in-%s.tmp" % os.urandom(4).hex())   # 받는 대로 디스크에 — 이름은 아래에서 정한 뒤 옮긴다
            if not _paste_hold(n):
                print("[paste-image] 507 자리 모자람 %d B" % n, flush=True)
                _paste_drain(self.rfile, n)
                return self._reject_post(507)
            try: got, data = _paste_stream(self.rfile, n, tmpi)     # data = 앞 16바이트(형식 확인용)
            finally: _paste_release(n)
            if got < 0:
                print("[paste-image] 400 덜 받음(끊김) %d B 예정" % n, flush=True)
                return self._reject_post(400)
            ok = any(data.startswith(m) for m in magics)
            if ct == "image/webp":
                ok = data[:4] == b"RIFF" and data[8:12] == b"WEBP"
            if not ok:
                print("[paste-image] 415 매직불일치 ct=%r head=%r" % (ct, data[:8]), flush=True)
                try: os.unlink(tmpi)
                except Exception: pass
                return self._reject_post(415)
            _qn = urllib.parse.parse_qs(u.query).get("name", [""])[0]
            _b = _paste_base(_qn)
            _safe = "".join(c if (c.isalnum() or c in "._-") else "_" for c in _b).lstrip(".")
            if _safe and not _safe.lower().endswith("." + ext): _safe += "." + ext
            #   이름이 없는 스크린샷만 시각을 남긴다 — 그때는 그게 유일한 단서다(있으면 파일 날짜로 족하다).
            name = _paste_name(_safe) if _safe else _paste_name("", ext)
            fp = os.path.join(PASTE_DIR, name)
            if os.path.dirname(os.path.realpath(fp)) != os.path.realpath(PASTE_DIR):
                try: os.unlink(tmpi)
                except Exception: pass
                return self._reject_post(400)
            os.replace(tmpi, fp)
            _cleanup_pastes()
            return self._done(200, fp.encode())
        except Exception:
            return self._reject_post(500)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        try: self.connection.settimeout(self._WRITE_TIMEOUT)   # 읽기는 끝났다(GET 은 본문이 없다) — 여기서부터는 보내는 시간이다(위 timeout 설명)
        except Exception: pass
        try:
            if u.path == "/term" and self.headers.get("Upgrade", "").lower() == "websocket":
                if not _rl_caller(self, "term", 30, 30): return self._done(429)
                return term_proxy(self, q)
            if u.path == "/ctl" and self.headers.get("Upgrade", "").lower() == "websocket":
                if not _rl_caller(self, "ctl", 30, 30): return self._done(429)
                return ctl_proxy(self, q)   # 스크롤 등 제어 WS(웜 연결로 /k HTTP 왕복 회피)
            if u.path == "/wsclose":
                if not self._csrf_ok(): return self._done(403)
                if WT_AUTH and not WT_NOAUTH:
                    _ok = False
                    _ck = _cookie_from(self.headers)
                    if _cookie_ok(_ck): _ok = True
                    if not _ok:
                        _t = q.get("t", [""])[0]
                        if _t and XAUTH_SECRET and wauth and wauth.xtoken_valid(XAUTH_SECRET, _t): _ok = True
                    if not _ok and cf_access_ok(self): _ok = True
                    if not _ok and ts_peer_ok(self): _ok = True
                    if not _ok: return self._done(401)
                if not _rl_ok("wsclose", 60, 60): return self._done(429)   # 분당 60건 상한
                _wsclose_write(self, q)
                return self._done(204)
            if u.path == "/auth/status":
                return auth_status(self)
            if u.path == "/auth/register-begin":
                if not self._csrf_ok(): return self._done(403)
                if not _rl_caller(self, "authbegin", 20, 30): return self._done(429)
                return auth_register_begin(self)
            if u.path == "/auth/login-begin":
                if not self._csrf_ok(): return self._done(403)
                if not _rl_caller(self, "authbegin", 20, 30): return self._done(429)
                return auth_login_begin(self)
            if u.path == "/auth/xtoken":
                return auth_xtoken(self)
            _gated = _get_gated(u.path)
            if WT_AUTH and not WT_NOAUTH and _gated and not is_authed(self):
                return self._done(401)
            if _gated:                                    # CSRF 게이트 = 인증 게이트와 같은 판정
                if not self._csrf_ok():
                    return self._done(403)
                if (self.headers.get("Sec-Fetch-Mode") or "").lower() == "navigate" and u.path != "/file":
                    return self._done(403)
            if u.path == "/cellload":
                return self._done(200, json.dumps(_cell_load(), ensure_ascii=False).encode())
            if u.path == "/agent-state":
                # limitAt(리밋 대기 칩) 동봉은 자동예약과 함께 2026-08-25에 삭제했다.
                _st = _agent_state_load()
                _st["acks"] = _acks_load()
                try:                                        # 🧱 꽉 차서 멈춘 셀에만 압축 상황을 붙인다(도는 중 · 친 시각 · 계정 한도) — 허브가 모든 기계의 이 응답을 5초마다 본다
                    _ovs = [e for e in (_st.get("win") or {}).values() if isinstance(e, dict) and e.get("over")]
                    if _ovs: _ac_over_view(_ovs)
                except Exception: pass
                if _LA.get("ask"): _st["limask"] = _LA["ask"]             # ⏳ 곧 한도일 계정 하나 — 허브가 예약할지 한 번 묻는다
                return self._done(200, json.dumps(_st).encode())
            if u.path == "/ai-acct":                   # 🔑 codex · Antigravity 계정 목록(flow= 이면 진행 중인 로그인 하나 · 비밀값 없음)
                if not _rl_ok("aiacct", 60, 20): return self._done(429)
                if q.get("flow"): _fc1, _fr1 = _ai_flow(q["flow"][0]); return self._done(_fc1, json.dumps(_fr1, ensure_ascii=False).encode())
                return self._done(200, json.dumps(dict(_ai_list(), mute=sorted(_la_load()["mute"])), ensure_ascii=False).encode())
            if u.path == "/health":
                return self._done(200, json.dumps(_health()).encode())
            if u.path == "/deploy-cert":
                return self._done(200, json.dumps(_deploy_cert(), ensure_ascii=False).encode())
            if u.path == "/handoff":
                return self._done(200, json.dumps(_handoff(), ensure_ascii=False).encode())
            if u.path == "/cell-health":
                return self._done(200, json.dumps(_cell_health(), ensure_ascii=False).encode())
            if u.path in ("/rescue-list", "/rescue-rollback"):
                _rb = os.path.join(HOME, ".kkc-code", "hub-rollback.sh")
                if not os.path.isfile(_rb):
                    return self._done(500, json.dumps({"ok": False, "err": "hub-rollback.sh 없음"}, ensure_ascii=False).encode())
                if u.path == "/rescue-rollback":
                    if not _rl_ok("rescue", 5, 60):   # 연타 방지(60초에 5회)
                        return self._done(429, json.dumps({"ok": False, "err": "너무 잦음 — 잠시 후"}, ensure_ascii=False).encode())
                    _a = ["/bin/bash", _rb, "--last-good"]
                else:
                    _a = ["/bin/bash", _rb]
                try:
                    _r = subprocess.run(_a, capture_output=True, text=True, timeout=60)
                    return self._done(200, json.dumps({
                        "ok": _r.returncode == 0, "rc": _r.returncode,
                        "out": (_r.stdout or "")[-4000:], "err": (_r.stderr or "")[-1000:],
                    }, ensure_ascii=False).encode())
                except Exception as e:
                    return self._done(500, json.dumps({"ok": False, "err": str(e)[:300]}, ensure_ascii=False).encode())
            if u.path == "/revive":
                if not _rl_ok("revivechk", 10, 30):
                    return self._done(429, json.dumps({"ok": False, "reason": "probe-rate"}).encode())
                _c, _b = _revive_go("단추")
                return self._done(_c, json.dumps(_b, ensure_ascii=False).encode())
            if u.path == "/usage":
                return self._done(200, json.dumps(_usage()).encode())
            if u.path == "/worknote":
                _c, _b = _worknote()
                return self._done(_c, json.dumps(_b, ensure_ascii=False).encode())
            if u.path == "/usage-all":
                return self._done(200, json.dumps(_usage_all()).encode())
            if u.path == "/files":
                return self._done(200, json.dumps(_list_files((q.get("win") or [""])[0], (q.get("loc") or [""])[0],
                                                              _fix_fname((q.get("sub") or [""])[0])), ensure_ascii=False).encode())
            if u.path == "/file":
                return _file_serve(self, q)     # 🎬 사진·영상·소리 — Range(206)·보호 폴더 조각·HEIC 변환은 _file_serve 에
            if u.path == "/cell-restart":
                _w = (q.get("win") or [""])[0]
                if not _w.isdigit(): return self._done(400, b'{"err":"win"}')
                _id = (q.get("id") or [""])[0]; _nm = (q.get("name") or [""])[0]
                _f = (q.get("force") or [""])[0] in ("1", "true", "yes")
                if not (re.fullmatch(r"@\d+", _id or "") or _nm): return self._done(409, _WIN_MOVED)
                _c, _b = _cell_restart(_w, _id, _nm, _f, (q.get("draft") or [""])[0] == "1")
                return self._done(_c, json.dumps(_b, ensure_ascii=False).encode())
            if u.path == "/froots":   # 📌 등록한 미리보기 폴더 — 허브가 경로를 누를 때 · 설정에서 본다
                return self._done(200, json.dumps({"roots": froots_list(), "home": os.path.realpath(os.path.expanduser("~"))}, ensure_ascii=False).encode())
            if u.path == "/tcc-status":   # 🔐 미리보기 폴더 허락 — 마지막 확인 결과만(보기만으로 허락 창을 안 띄운다 · wt_media.tcc_status)
                return self._done(200, json.dumps(tcc_status(), ensure_ascii=False).encode())
            if u.path == "/version-info":
                _w = (q.get("win") or [""])[0]
                _b = _version_info(_w if _w.isdigit() else "")
                return self._done(200, json.dumps(_b, ensure_ascii=False).encode())
            if u.path == "/cellacct":
                _w = (q.get("win") or [""])[0]; _p = (q.get("prof") or [""])[0]
                if not _w.isdigit(): return self._done(400, b'{"err":"win"}')
                if not _p:
                    # 조회 전용(변경 없음): 창이름 + 현재 고정 프로필 + active. 해제는 prof=default로만.
                    try:
                        _r = subprocess.run([TMUX, "-L", SOCK, "display", "-t", "claude:" + _w, "-p", "#{window_name}\t#{window_id}"], capture_output=True, text=True, timeout=4)
                        _nm, _, _gw = _r.stdout.rstrip("\n").partition("\t")
                        _pin = ""
                        _mapf = os.path.join(HOME, ".kkc-code", "cc-profiles", "cc-cell-profiles.map")
                        if os.path.exists(_mapf):
                            for _l in open(_mapf, encoding="utf-8"):
                                _pp = _l.rstrip("\n").split("\t")
                                if len(_pp) >= 2 and _pp[0] == _nm: _pin = _pp[1]
                        _act = ""
                        try: _act = open(os.path.join(HOME, ".kkc-code", "cc-profiles", "active"), encoding="utf-8").read().strip()
                        except Exception: pass
                        _pl = []
                        try:
                            _pbase = os.path.join(HOME, ".kkc-code", "cc-profiles")
                            for _d in _list_profiles():
                                _pl.append({"label": _d, "email": _profile_email(os.path.join(_pbase, _d)), "console": 1 if _prof_console(_d) else 0})
                        except Exception: _pl = []
                        _lr = {"name": _nm, "pin": _pin, "active": _act, "profiles": _pl}
                        try:
                            _lvm = _bulk_live()
                            if _lvm is not None and _gw in _lvm: _lr["live"] = _lvm[_gw]
                        except Exception: pass
                        return self._done(200, json.dumps(_lr, ensure_ascii=False).encode())
                    except Exception:
                        return self._done(500, b'{"err":"query"}')
                _fc = (q.get("force") or [""])[0] in ("1", "true", "yes")
                _pid = (q.get("id") or [""])[0]; _pnm = (q.get("name") or [""])[0][:60]
                if not re.fullmatch(r"@\d+", _pid or ""): _pid = ""
                if not (_pid or _pnm): return self._done(409, _WIN_MOVED)
                _code, _res = _cell_pin(_w, _p, _fc, wid=_pid, expect=_pnm, draft=(q.get("draft") or [""])[0] == "1")
                return self._done(_code, json.dumps(_res, ensure_ascii=False).encode())
            if u.path == "/cell-archived":
                return self._done(200, json.dumps(_arch_visible(), ensure_ascii=False).encode())
            if u.path == "/cell-archive":
                _w = (q.get("win") or [""])[0]
                if not _w.isdigit(): return self._done(400, b'{"err":"win"}')
                _at = _win_req(q, both=True)
                if _at is None: return self._done(409, _WIN_MOVED)
                _c, _r = _cell_archive(_w, _at, (q.get("name") or [""])[0][:60]); return self._done(_c, json.dumps(_r, ensure_ascii=False).encode())
            if u.path == "/cell-restore":
                _nm = (q.get("name") or [""])[0]
                if not _nm: return self._done(400, b'{"err":"name"}')
                _c, _r = _cell_restore(_nm); return self._done(_c, json.dumps(_r, ensure_ascii=False).encode())
            if u.path == "/cell-archive-forget":
                _nm = (q.get("name") or [""])[0]
                if not _nm: return self._done(400, b'{"err":"name"}')
                _c, _r = _cell_archive_forget(_nm); return self._done(_c, json.dumps(_r, ensure_ascii=False).encode())
            if u.path == "/clients":
                try:
                    rc=subprocess.run([TMUX,"-L",SOCK,"list-clients","-F","#{client_width}x#{client_height}\t#{client_activity}\t#{client_flags}"],capture_output=True,text=True,timeout=4)
                    now=int(time.time()); cl=[]
                    for ln in (rc.stdout or "").strip().split("\n"):
                        if "\t" in ln:
                            pp=ln.split("\t"); sz=pp[0]
                            try: idle=now-int(pp[1])
                            except Exception: idle=-1
                            cl.append({"size":sz,"idle":idle,"flags":(pp[2] if len(pp)>2 else "")})
                    return self._done(200, json.dumps({"n":len(cl),"clients":cl}).encode())
                except Exception:
                    return self._done(200, json.dumps({"n":0,"clients":[]}).encode())
            if u.path == "/account":
                _sw = q.get("switch", [None])[0]; _rm = q.get("remove", [None])[0]
                _as = q.get("addstart", [None])[0]; _ac = q.get("addcode", [None])[0]
                if _sw: return self._done(200, json.dumps(_acct_switch(_sw)).encode())
                if _rm: return self._done(200, json.dumps(_acct_remove(_rm, q.get("moveto", [""])[0], q.get("newdef", [""])[0], q.get("go", [""])[0] == "1")).encode())
                _pl = q.get("plan", [None])[0]
                if _pl: return self._done(200, json.dumps(_acct_plan(_pl)).encode())
                if _as is not None: return self._done(200, json.dumps(_acct_add_start(_as, q.get("relogin", [""])[0] == "1", q.get("console", [""])[0] == "1")).encode())
                if q.get("addcancel", [""])[0] == "1": return self._done(200, json.dumps(_acct_add_cancel(q.get("tok", [""])[0])).encode())
                # 💳 API 크레딧(둘째) — 관리자 로그인 시작 · 코드 · 잔액 맞추기(취소는 위 addcancel 이 같은 표로 닫는다)
                if q.get("creditlogin", [""])[0] == "1": return self._done(200, json.dumps(_credit_login_start(q.get("org", [""])[0])).encode())   # org: 그 조직 관리자로 다시 로그인(없으면 새 조직)
                _cc = q.get("creditcode", [None])[0]
                if _cc is not None: return self._done(200, json.dumps(_credit_login_code(_cc, q.get("tok", [""])[0])).encode())
                _cd = q.get("creditdrop", [None])[0]
                if _cd is not None: return self._done(200, json.dumps(_credit_drop(_cd)).encode())
                _cs = q.get("creditset", [None])[0]
                if _cs is not None: return self._done(200, json.dumps(_credit_set(_cs, q.get("exp", [None])[0], q.get("org", [""])[0], q.get("total", [None])[0])).encode())
                if _ac is not None:
                    _r = _acct_add_code(_ac)
                    if isinstance(_r, dict) and _r.get("ok") and _r.get("label"): _usage_relogin_mark(_r["label"])
                    return self._done(200, json.dumps(_r).encode())
                _ad = dict(_account_info(fresh=q.get("fresh",[None])[0]=="1"))
                try: _ad["credit"] = _credit_info(force=q.get("fresh",[None])[0]=="1")   # 💳 남은 금액(뒤에서 10분마다 · 「새로고침」은 30초에 한 번까지 바로 다시 · 응답을 붙잡지 않는다 · ant 가 없는 기기는 state none)
                except Exception: pass
                return self._done(200, json.dumps(_ad).encode())
            if u.path == "/ops-log":
                return self._done(200, json.dumps(list(OPLOG)).encode())
            if u.path == "/push-vapid":
                try: return self._done(200, json.load(open(PUSH_VAPID)).get("publicKey","").encode())
                except Exception: return self._done(404)
            if u.path == "/push-dnd":
                return self._done(200, json.dumps(_dnd_load()).encode())
            if u.path == "/push-mute":
                return self._done(200, json.dumps(sorted(_mute_load())).encode())
            if u.path == "/k":
                name = (q.get("key",[""])[0]).lower()
                wv = (q.get("win",[""])[0])
                if name in ("bottom", "scrollpos") or name in SCROLL:
                    tgt = _win_target(wv)                    # 📜 보기만 바꾼다 — 「지금 보는 창」 그대로
                    if not _win_name_ok(tgt, (q.get("name",[""])[0])[:60]): return self._done(409, _WIN_MOVED)
                else:
                    tgt = _win_req(q)
                    if tgt is None: return self._done(409, _WIN_MOVED)
                if name in ("continue", "enter") and _trust_exit_armed(tgt): return self._done(409, _TRUST_BLOCK)   # 🔐 No, exit 위의 Enter
                if name == "continue":
                    _c, _b = _say_to(tgt, (q.get("name",[""])[0])[:60], "계속")
                    return self._done(_c, _b)
                if name == "bottom":
                    tmux("send-keys","-X","-t",tgt,"cancel"); return self._done(200)
                if name == "scrollpos":   # 📜 세로 스크롤바 HTTP 폴백(컨트롤 WS 없을 때). n=하단에서 위로 N줄, 0=라이브 복귀
                    nq=(q.get("n",[""])[0])
                    _scroll_to(tgt, int(nq) if nq.isdigit() else 0)
                    return self._done(200)
                if name in SCROLL:
                    tmux("copy-mode","-e","-t",tgt)
                    nq=(q.get("n",[""])[0])
                    if nq.isdigit() and name in ("scrollup","scrolldn"):
                        tmux("send-keys","-t",tgt,"-X","-N",str(min(200,max(1,int(nq)))),"scroll-up" if name=="scrollup" else "scroll-down")
                    else:
                        tmux("send-keys","-X","-t",tgt,SCROLL[name])
                    return self._done(200)
                if name in KEYS:
                    _copy_mode_off(tgt)
                    _kr = subprocess.run([TMUX, "-L", SOCK, "send-keys", "-t", tgt, KEYS[name]], capture_output=True, timeout=4)
                    return self._done(200 if _kr.returncode == 0 else 409, b"" if _kr.returncode == 0 else _WIN_MOVED)   # rc 를 본다 — 없는 창에 실패해도 200 이라 알림이 「전송됨」을 띄웠다
                return self._done(400)
            if u.path == "/pick":
                if not _rl_ok("pick", 20, 10): return self._done(429)
                # 🎯 선택창 탭 — 숫자만 보낼지 Enter 까지 칠지는 그 순간 화면으로 가른다(_pick_do 설명). csrf 게이트(GATED_GET).
                _act = (q.get("act",[""])[0]); _sub = _act == "submit"; _ed = _act == "edit"; nv = (q.get("e" if _ed else "n",[""])[0])
                _nav = {"left": "Left", "right": "Right"}.get(_act)
                if not _sub and not _nav and not (len(nv) == 1 and nv in "123456789"): return self._done(400)
                tgt = _win_req(q)
                if tgt is None: return self._done(409, _WIN_MOVED)
                if _trust_exit_armed(tgt): return self._done(409, _TRUST_BLOCK)   # 🔐 번호를 숨긴 확인창에선 1 이 「No, exit」일 수 있다
                _copy_mode_off(tgt)
                _pt = "".join(c for c in (q.get("t",[""])[0]) if c.isprintable())[:2000].strip()   # ✍️ 자유 입력 칸에 넣을 글(/say 와 같은 거르기)
                if not _PICK_BUSY.acquire(blocking=False): return self._done(429)   # 앞 누름을 처리하는 중(키를 치고 화면을 기다린다 · 2~3초)
                _plb = "".join(c for c in (q.get("lb",[""])[0]) if c.isprintable())[:200]
                try: _pr = _pick_submit(tgt) if _sub else _pick_nav(tgt, _nav) if _nav else _pick_do(tgt, int(nv), text=_pt, lb=_plb, ed=_ed)
                except Exception: return self._done(500)
                finally: _PICK_BUSY.release()
                if _pr.get("code"): return self._done(_pr["code"], _pr["body"])
                _pr["ok"] = 1
                return self._done(200, json.dumps(_pr).encode())
            if u.path == "/suggest":
                if not _rl_ok("suggest", 60, 20): return self._done(429)
                tgt = _win_req(q)
                if tgt is None: return self._done(409, _WIN_MOVED)
                try: _sg = _ib_suggest(tgt)
                except Exception: _sg = ""
                return self._done(200, _ib_json({"ok": 1, "s": _sg}))
            if u.path == "/say":
                if not _rl_ok("say", 20, 10): return self._done(429)
                # 자유 텍스트를 특정 창에 입력+Enter (대기 중 에이전트에 답장). literal send-keys -l. csrf 게이트(허브/SW만).
                wv=(q.get("win",[""])[0]); tgt = _win_req(q)
                txt="".join(c for c in (q.get("t",[""])[0]) if c.isprintable())[:2000].strip()
                if not txt: return self._done(400)
                if tgt is None: return self._done(409, _WIN_MOVED)
                _c, _b = _say_once(q.get("cid",[""])[0], lambda: _say_to(tgt, (q.get("name",[""])[0])[:60], txt, q.get("clear",[""])[0] == "1", q.get("merge",[""])[0] == "1"), _say_fp(wv, txt))   # 🎯 이름 대조 · 🔐 확인창 · 🗳 선택창 · ⌨️ 남은 글(clear=1 이면 비우고) · 인자 없는 슬래시 명령 공백 · 📮 cid 두 번 넣지 않기
                return self._done(_c, _b)
            if u.path == "/record":
                _rwq = (q.get("wait",[""])[0])
                if not (_rl_ok("recwait", 60, 20) if _rwq else _rl_ok("record", 90, 20)): return self._done(429)
                _rsid = "".join(c for c in (q.get("sid",[""])[0]) if c in "0123456789abcdef-")[:40]
                _rsg = "".join(c for c in (q.get("sig",[""])[0]) if c in "0123456789abcdef")[:16]
                _rw = (q.get("win",[""])[0])
                _rq = (q.get("q",[""])[0]); _rn = (q.get("n",[""])[0]); _rvis = q.get("vis",[""])[0] == "1"
                _rold = "".join(c for c in (q.get("older",[""])[0]) if c.isdigit())[:15]; _rpg = "".join(c for c in (q.get("pg",[""])[0]) if c.isdigit())[:15]
                _rec = _cell_record(_rw, _rq, _rn, _rsid, _rsg, _rold, _rpg) if _rold else _cell_record(_rw, _rq, _rn, _rsid, _rsg)
                def _rid(_r):   # 🎯 대화 보기가 보낼 곳을 못 박는다 — 이 기록의 창 ID·이름 + 지금 터미널이 보는 창(cur)
                    try:
                        if _rw.isdigit():
                            _wid, _wn, _wi = _win_ident(SESS + ":" + _rw)
                            if _wi == _rw:
                                _r["wid"], _r["wname"] = _wid, _wn
                                _r["ww"], _r["wh"] = _win_wh(_wid)
                        _r["cur"] = _win_ident(SESS)[0]
                        if _rvis and _r.get("wname"): _VIEWED[_r["wname"][:40]] = time.time()   # 👀 지금 이 셀을 보고 있다(알림 훅이 묻는다)
                    except Exception: pass
                    return _r
                _rid(_rec)
                try: _rwt = int(_rwq or 0)
                except Exception: _rwt = 0
                if _rwt > 0 and _rsg and _rec.get("same") and not _rq:   # ⏳ 바뀔 때까지 기다렸다 준다(_rec_wait)
                    _wn0 = (_rec.get("wname") or "")[:40]
                    _r2 = _rec_wait(_rw, _rn, _rsid, _rsg, _rwt, (lambda: _VIEWED.__setitem__(_wn0, time.time())) if (_rvis and _wn0) else None)
                    if _r2 is not None: _rec = _rid(_r2)
                if _rwt > 0: _rec["w"] = 1   # 이 서버는 기다리기를 안다(허브가 옛 서버를 가려 헛돌지 않게 · 바로 답했어도 붙인다)
                _rec["st"] = int(time.time() * 1000)
                return self._done(200, json.dumps(_rec, ensure_ascii=False).encode())
            if u.path == "/acct-bulk":                  # 🔁 여러 셀 한번에 바꾸기 — 계정·모델·effort(go 없으면 계획 · go=1 이면 고른 셀에 뒤에서 차례로 · 대화는 이어짐)
                if not _rl_ok("acctbulk", 60, 20): return self._done(429)   # 진행을 2초마다 본다 — 화면 넷이면 40회/20초(codex 11번)
                _bgo = (q.get("go",[""])[0]) == "1"; _bpf = (q.get("prof",[""])[0])[:40]; _bfc = (q.get("force",[""])[0]) == "1"
                _bpk = []
                for _bx in (q.get("c") or [])[:60]:          # c=@창ID:셀이름 (여러 개) — 창 ID 로 겨냥하고 이름으로 한 번 더 대조한다
                    _bw, _bs, _bn = _bx.partition(":")
                    if re.fullmatch(r"@\d+", _bw) and _bs: _bpk.append((_bw, _bn[:80]))
                if (q.get("drafts",[""])[0]) == "1": return self._done(200, json.dumps({"ok": 1, "drafts": _bulk_drafts()}, ensure_ascii=False).encode())   # ✍️ 쓰던 글이 있는 셀만
                _bdk = [x for x in (q.get("d") or [])[:60] if re.fullmatch(r"@\d+", x)]   # 쓰던 글이 지워져도 된다고 답한 창
                _bm = (q.get("model",[""])[0])[:12]; _be = (q.get("effort",[""])[0])[:12]
                _brd = (q.get("resvdel",[""])[0])[:40]
                if _brd: return self._done(200 if _resv_cancel(_brd) else 404, json.dumps({"ok": 1, "resv": _resv_list()}, ensure_ascii=False).encode())
                _bbk = (q.get("relayback",[""])[0])[:40]   # 🤖 codex 가 맡은 셀을 지금 Claude 로(계정을 주면 그 계정으로) — codex 턴을 끊는 데 몇 초 걸려 뒤에서
                if _bbk:
                    _bx0 = _relay_get(_bbk)
                    if not _bx0 or _bx0.get("st") != "codex": return self._done(404, json.dumps({"ok": 0, "err": "codex 가 맡은 셀이 아니에요", "relays": _relay_list()}, ensure_ascii=False).encode())
                    if _bpf and _bpf != "codex" and not _bulk_acct_ok(_bpf): return self._done(400, json.dumps({"ok": 0, "err": "쓸 수 없는 계정이에요"}, ensure_ascii=False).encode())
                    _relay_upd(_bbk, wait="Claude 로 돌아오는 중")
                    threading.Thread(target=_relay_return, args=(_bbk, "manual", "" if _bpf == "codex" else _bpf), daemon=True).start()
                    return self._done(200, json.dumps({"ok": 1, "relays": _relay_list()}, ensure_ascii=False).encode())
                _bc, _br = _bulk_acct(_bpf, _bpk, _bgo, _bfc, _bm, _be, resv=(q.get("resv",[""])[0]) == "1", dok=_bdk)
                return self._done(_bc, json.dumps(_br, ensure_ascii=False).encode())
            if u.path == "/autocompact":
                if not _rl_ok("autocompact", 30, 20): return self._done(429)
                _an = (q.get("cell",[""])[0])[:80]; _al = (q.get("left",[""])[0]); _ao = (q.get("on",[""])[0]); _af = q.get("follow")
                if (q.get("now",[""])[0]) == "1":               # 🧱 꽉 차서 멈춘 셀의 단추 「압축하고 이어서」 — 예약과 상관없이 지금 한 번
                    _nc, _nr = _ac_now(_an)
                    return self._done(_nc, json.dumps(_nr, ensure_ascii=False).encode())
                try:
                    if _an == "*" and _al != "":                # 「모든 셀에 같이」 — 지금 창 이름 전부(같은 이름 둘이면 하나로)
                        _aw = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_name}"], capture_output=True, text=True, timeout=4)
                        if _aw.returncode != 0: return self._done(503)
                        for _anm in sorted(set(x for x in (_aw.stdout or "").splitlines() if x.strip())): _ac_set(name=_anm[:80], left=int(_al))
                    elif _an and _al != "": _ac_set(name=_an, left=int(_al))
                    if _ao in ("0", "1"): _ac_set(on=(_ao == "1"))
                    if _af is not None: _ac_set(follow=_af[0])
                except ValueError: return self._done(400)
                return self._done(200, json.dumps(_ac_view(), ensure_ascii=False).encode())
            if u.path == "/agents":
                if not _rl_ok("agents", 30, 20): return self._done(429)
                return self._done(200, json.dumps(_cell_agents(), ensure_ascii=False).encode())
            if u.path == "/cell-says":                  # 🗣 셀이 마지막에 한 말 한 줄(셀 목록 · 읽기 전용 · 4초 기억 · ②)
                if not _rl_ok("cellsays", 40, 20): return self._done(429)
                return self._done(200, json.dumps(_cell_says(), ensure_ascii=False).encode())
            if u.path == "/cellmodel":
                if not _rl_ok("cellmodel", 30, 20): return self._done(429)
                _cs = (q.get("set",[""])[0]); _cv = (q.get("v",[""])[0])
                if _cs:                                  # 적용: /model · /effort 슬래시 커맨드를 그 창에 타이핑
                    if _cs not in ("model","effort"): return self._done(400)
                    if _cv not in _MODEL_ALIAS and _cv not in _EFFORT_LV: return self._done(400)
                    if _cs=="model" and _cv not in _MODEL_ALIAS: return self._done(400)
                    if _cs=="effort" and _cv not in _EFFORT_LV: return self._done(400)
                    tgt = _win_req(q)
                    if tgt is None: return self._done(409, _WIN_MOVED)
                    _c, _b = _say_to(tgt, (q.get("name",[""])[0])[:60], "/%s %s" % (_cs, _cv))
                    if _c != 200: return self._done(_c, _b)
                    _CM_CACHE["hot"] = time.time() + 20
                    return self._done(200, json.dumps({"ok":1,"sent":"/%s %s"%(_cs,_cv)}).encode())
                try:
                    _acd = _ac_load()
                    _acv = _ac_cells_view(_acd)
                    if not _acd.get("on") or os.path.exists(_AC_OFF): _acv = {k: dict(v, left=0) for k, v in _acv.items() if v.get("run") or v.get("lim")}   # 전체를 껐으면 「자동」을 안 붙인다(단추로 시킨 압축 · 한도 표시는 남긴다)
                except Exception: _acv = {}
                return self._done(200, json.dumps([dict(r, ac=_acv[r.get("n")]) if r.get("n") in _acv else r for r in _cell_models()], ensure_ascii=False).encode())
            if u.path == "/git":
                if not _rl_ok("git", 60, 30): return self._done(429)
                wv=(q.get("win",[""])[0])
                if (q.get("id",[""])[0]) or (q.get("name",[""])[0]):
                    tw = _win_req(q)
                    if tw is None: return self._done(409, _WIN_MOVED)
                else: tw = SESS+":"+wv if wv.isdigit() else (wv if wv.startswith("@") else SESS)
                try:
                    cp=subprocess.run([TMUX,"-L",SOCK,"display-message","-p","-t",tw,"#{window_index}\t#{pane_current_path}"],capture_output=True,text=True,timeout=4)
                    _rc = cp.returncode
                    _wix, _, cwd = (cp.stdout or "").rstrip("\n").partition("\t")   # rstrip("\n") — 경로 끝 공백은 지킨다
                except Exception: _rc, _wix, cwd = 1, "", ""
                if (q.get("repos",[""])[0]) == "1":
                    if _rc != 0 or not _wix: return self._done(409, _WIN_MOVED)   # 창이 닫혔거나 tmux 를 못 읽음 — 「레포 없음」으로 말하지 않는다
                    try: repos = _git_repos(_wix, cwd)
                    except Exception: repos = []
                    want = os.path.realpath((q.get("repo",[""])[0]) or "") if (q.get("repo",[""])[0]) else ""
                    if want and want not in [r["p"] for r in repos]: return self._done(403, json.dumps({"err": "repo", "msg": "이 셀이 고친 레포가 아니에요"}, ensure_ascii=False).encode())
                    top = want or (repos[0]["p"] if repos else "")
                    if not top: return self._done(200, json.dumps({"repo": False, "cwd": cwd, "repos": []}, ensure_ascii=False).encode())
                    fq = (q.get("file",[""])[0])
                    branch, ch = _git_files(top)
                    if ch is None: return self._done(503, json.dumps({"err": "git", "msg": "git 이 응답하지 않았어요(시간 초과 · 잠금) · 잠시 뒤 새로고침"}, ensure_ascii=False).encode())
                    if fq:
                        _c, _o = _git_file(top, fq, ch)
                        return self._done(_c, json.dumps(_o, ensure_ascii=False).encode())
                    try: _sm = _git_summary(top, ch)
                    except Exception: _sm = {"p": "", "d": None, "newer": 0}
                    return self._done(200, json.dumps({"repo": True, "cwd": cwd, "top": top, "repos": repos, "branch": branch, "files": ch,
                                                       "summary": _sm["d"], "sumpath": _sm["p"], "sumnewer": _sm["newer"]}, ensure_ascii=False).encode())
                if not cwd or not os.path.isdir(cwd): return self._done(200, json.dumps({"repo":False,"cwd":cwd}).encode())
                def _g(*a):
                    try:
                        r=subprocess.run([GIT,"-C",cwd]+list(a),capture_output=True,text=True,timeout=8)
                        return r.stdout if r.returncode==0 else ""
                    except Exception: return ""
                if _g("rev-parse","--is-inside-work-tree").strip()!="true":
                    return self._done(200, json.dumps({"repo":False,"cwd":cwd}).encode())
                branch=_g("rev-parse","--abbrev-ref","HEAD").strip()
                files=[{"x":l[:2],"p":l[3:]} for l in _g("status","--porcelain").splitlines() if l.strip()][:300]
                return self._done(200, json.dumps({"repo":True,"cwd":cwd,"branch":branch,"files":files,"diff":"(이 응답은 본문을 주지 않아요 · 허브를 새로 고치세요)"}, ensure_ascii=False).encode())
            if u.path == "/panic":
                # 🛑 패닉: 세션 모든 창에 Esc(Claude 현재 작업/도구 중단). 폰 패닉 버튼.
                try:
                    r=subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,"-F","#{window_index}"],capture_output=True,text=True,timeout=4)
                    n=0
                    for wi in (r.stdout or "").split():
                        try: tmux("send-keys","-t",SESS+":"+wi,"Escape"); n+=1
                        except Exception: pass
                    return self._done(200, json.dumps({"sent":n}).encode())
                except Exception: return self._done(500)
            if u.path == "/win":
                op = (q.get("op",[""])[0]).lower()
                if op == "redraw":
                    wv = (q.get("win",[""])[0])
                    tw = SESS+":"+wv if wv.isdigit() else (wv if wv.startswith("@") else SESS)
                    try:
                        _cur = subprocess.run([TMUX,"-L",SOCK,"display","-p","-t",tw,
                                               "#{window_width}\t#{window_height}\t#{alternate_on}\t#{pane_tty}"],
                                              capture_output=True,text=True,timeout=3).stdout.strip()
                        _pf = _cur.split("\t")
                        if len(_pf) < 2 or not (_pf[0].isdigit() and _pf[1].isdigit()): return self._done(404)
                        _w=int(_pf[0]); _h=int(_pf[1])
                        _escaped = False
                        if len(_pf) > 3 and _pf[2] == "1" and _pf[3].startswith("/dev/"):
                            try:
                                with open(_pf[3], "wb", buffering=0) as _tf: _tf.write(b"\x1b[?1049l")
                                _escaped = True
                            except Exception: pass
                        # ±1 후 원복 — 두 번의 SIGWINCH로 앱이 전체를 다시 그린다. 최종 크기는 불변이라
                        # 레이아웃·다른 클라이언트에 영향이 없다.
                        subprocess.run([TMUX,"-L",SOCK,"resize-window","-t",tw,"-x",str(max(20,_w-1)),"-y",str(_h)],
                                       capture_output=True,timeout=4)
                        time.sleep(0.35)
                        subprocess.run([TMUX,"-L",SOCK,"resize-window","-t",tw,"-x",str(_w),"-y",str(_h)],
                                       capture_output=True,timeout=4)
                        return self._done(200, json.dumps({"redraw":"%dx%d"%(_w,_h),"altEscaped":_escaped}).encode())
                    except Exception:
                        return self._done(500)
                if q.get("projlist",[""])[0] == "1":   # 설정 「프로젝트 새 창」 자동 목록 — 읽기만 한다
                    return self._done(200, json.dumps({"items": _proj_list()}, ensure_ascii=False).encode())
                _rawp = q.get("proj",[""])[0]          # ★d: 는 소문자로 바꾸기 전 원문으로 — 폴더 이름은 글자 그대로 대조한다
                proj = _rawp.lower()
                sel = (q.get("select",[""])[0])
                rsz = (q.get("resize",[""])[0])
                if rsz and "x" in rsz:                       # 보고 있는 기기 폭으로 tmux 창 강제(멀티클라 latest 충돌 해결)
                    a,_x,b = rsz.partition("x")
                    if a.isdigit() and b.isdigit():
                        cc=max(20,min(600,int(a))); rr=max(5,min(200,int(b)))
                        try:
                            _rzcur = subprocess.run([TMUX,"-L",SOCK,"display","-p","-t",SESS,"#{window_index}\t#{window_name}\t#{window_width}x#{window_height}"],
                                                    capture_output=True,text=True,timeout=3).stdout.strip()
                            _rzua = (self.headers.get("User-Agent","") or "")[:60]
                            _rzip = (self.headers.get("X-Forwarded-For") or self.client_address[0] if self.client_address else "?")
                            if _rzcur.split("\t")[-1] != ("%dx%d" % (cc,rr)):    # 변화가 있을 때만 기록(스팸 방지)
                                try:
                                    if os.path.getsize(LAYOUT_F + ".resize.log") > 1_000_000: os.replace(LAYOUT_F + ".resize.log", LAYOUT_F + ".resize.log.1")
                                except OSError: pass
                                with open(LAYOUT_F + ".resize.log","a") as _rf:
                                    # why= 는 클라가 붙이는 호출자 라벨(resizeObserver·composeBar·refitAll…).
                                    # 없으면 '?' — 구버전 클라이거나 SW 캐시가 안 갱신된 것이다.
                                    _rzwhy = (q.get("why",[""])[0] or "?")[:24]
                                    _rf.write("%s %s -> %dx%d  why=%s from=%s ua=%s%s" % (time.strftime("%m-%d %H:%M:%S"), _rzcur, cc, rr, _rzwhy, _rzip, _rzua, chr(10)))
                        except Exception: pass
                        _cw = _rzcur.split("\t")[-1] if _rzcur else ""
                        if "x" in _cw:
                            _pa, _, _pb = _cw.partition("x")
                            if _pa.isdigit() and _pb.isdigit() and abs(int(_pa)-cc) <= 2 and abs(int(_pb)-rr) <= 2:
                                return self._done(200)      # 잔떨림 — 재그림을 유발할 값이 아니다
                        subprocess.run([TMUX,"-L",SOCK,"resize-window","-t",SESS,"-x",str(cc),"-y",str(rr)],capture_output=True,timeout=4)
                        return self._done(200)
                    return self._done(400)
                if q.get("list",[""])[0]=="1":
                    r = subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,
                        "-F","#{window_index}\t#{window_name}\t#{window_active}\t#{window_id}\t#{pane_current_command}\t#{alternate_on}\t#{pane_current_path}"],
                        capture_output=True,text=True,timeout=4)
                    pinmap = {}
                    try:   # 셀 고정맵(창이름→프로필) 동봉 — 대시보드 계정 뱃지용(추가 요청 0)
                        for _l in open(os.path.join(HOME, ".kkc-code", "cc-profiles", "cc-cell-profiles.map"), encoding="utf-8"):
                            _pp = _l.rstrip("\n").split("\t")
                            if len(_pp) >= 2 and _pp[0]: pinmap[_pp[0]] = _pp[1]
                    except Exception: pass
                    wins=[]
                    for line in (r.stdout or "").strip().split("\n"):
                        if line and "\t" in line:
                            pp=line.split("\t")
                            try: wins.append({"i":int(pp[0]),"name":pp[1],"active":pp[2]=="1","wid":(pp[3] if len(pp)>3 else ""),"cmd":(pp[4] if len(pp)>4 else ""),"prof":pinmap.get(pp[1],""),"alt":(len(pp)>5 and pp[5]=="1"),"cwd":(pp[6] if len(pp)>6 else "")})
                            except Exception: pass
                    return self._done(200, json.dumps(wins).encode())
                if "marks" in q:   # 📍 스크롤바 눈금: 사용자 발화(❯ 로 시작하는 행) 위치를 스크롤 좌표로 환산
                    try: mi=int(q.get("marks",[""])[0])
                    except Exception: mi=-1
                    mt = SESS+":"+str(mi) if mi>=0 else SESS
                    hist=ph=0; marks=[]
                    try:
                        r=subprocess.run([TMUX,"-L",SOCK,"display","-p","-t",mt,"#{history_size}\t#{pane_height}"],
                                         capture_output=True,text=True,timeout=4).stdout.strip().split("\t")
                        hist=int(r[0]) if r and r[0].isdigit() else 0
                        ph=int(r[1]) if len(r)>1 and r[1].isdigit() else 0
                        # ★-J(줄 잇기) 쓰지 말 것: 접힌 행이 합쳐져 행 인덱스가 실제 스크롤 좌표와 어긋난다
                        cap=subprocess.run([TMUX,"-L",SOCK,"capture-pane","-p","-S","-"+str(hist),"-t",mt],
                                           capture_output=True,text=True,timeout=8).stdout.split("\n")
                        if cap and cap[-1]=="": cap.pop()   # split 꼬리 빈 원소 제거(안 하면 위치가 1줄 밀림)
                        # 좌표 유도(실측): 스크롤 위치 k의 화면 = 캡처 [hist-k, hist-k+ph-1].
                        #   k=0에서 화면이 캡처 인덱스 hist에서 시작함을 블록매칭으로 확인했고, 스크롤은 k만큼 정확히 이동한다.
                        #   ★검증 시 주의: `capture-pane -p`는 copy-mode로 스크롤한 화면이 아니라 항상 라이브 하단을 준다.
                        #     이걸로 "보이나?"를 확인하면 항상 실패로 나온다(오진 유발).
                        for i,line in enumerate(cap):
                            if not line.startswith("❯ "): continue
                            tx=line[2:].strip()
                            # /명령어 제외(/effort 등 탐색 가치 없음). 단 파일경로(/Users/…)는 첫 토큰에 / 가 또 있으므로 남긴다
                            ft=tx.split()[0] if tx.split() else ""
                            if ft.startswith("/") and ft.count("/")==1: continue
                            if not tx: continue
                            marks.append({"p":max(0,min(hist,hist-i+2)), "t":tx[:70]})   # +2 = 질문 위로 2줄 여유
                        marks=marks[-300:]
                    except Exception: pass
                    return self._done(200, json.dumps({"hist":hist,"h":ph,"marks":marks}).encode())
                if "sstate" in q:   # 📜 세로 스크롤바용 상태: 스크롤백 총량·현재 위치(하단에서 위로 N줄)·pane 높이
                    try: si=int(q.get("sstate",[""])[0])
                    except Exception: si=-1
                    stt = SESS+":"+str(si) if si>=0 else SESS
                    hist=pos=ph=0; inm=False
                    try:
                        r=subprocess.run([TMUX,"-L",SOCK,"display","-p","-t",stt,
                            "#{history_size}\t#{scroll_position}\t#{pane_height}\t#{?pane_in_mode,1,0}"],
                            capture_output=True,text=True,timeout=4).stdout.strip().split("\t")
                        hist=int(r[0]) if r and r[0].isdigit() else 0
                        pos=int(r[1]) if len(r)>1 and r[1].isdigit() else 0   # copy-mode 아니면 빈 문자열 = 최하단(0)
                        ph=int(r[2]) if len(r)>2 and r[2].isdigit() else 0
                        inm=(len(r)>3 and r[3]=="1")
                    except Exception: pass
                    return self._done(200, json.dumps({"hist":hist,"pos":pos,"h":ph,"mode":inm}).encode())
                grab=(q.get("grab",[""])[0])
                if "grab" in q:
                    try: gi=int(grab)
                    except Exception: gi=-1
                    gt = SESS+":"+str(gi) if gi>=0 else SESS
                    try: gn=min(2000,max(10,int(q.get("n",["400"])[0])))
                    except Exception: gn=400
                    try:
                        gc=subprocess.run([TMUX,"-L",SOCK,"capture-pane","-p","-J","-S","-"+str(gn),"-t",gt],capture_output=True,text=True,timeout=5)
                        glines=[l.rstrip() for l in (gc.stdout or "").split("\n")]
                        while glines and glines[-1]=="": glines.pop()
                        return self._done(200, json.dumps({"text":"\n".join(glines)}).encode())
                    except Exception: return self._done(200, json.dumps({"text":""}).encode())
                prev=(q.get("preview",[""])[0])
                if prev:                                             # 🪟 라이브 프리뷰: 그 창의 현재 화면 마지막 몇 줄
                    _pvid = prev if (prev.startswith("@") and prev[1:].isdigit()) else ""
                    try: pv=int(prev) if not _pvid else 0            # isdigit()+int() 분리 시 유니코드숫자('²')가 500 → 정수파싱으로 일원화
                    except Exception: pv=-1
                    if pv>=0:
                        try: nlines=min(60,max(1,int(q.get("n",["10"])[0])))
                        except Exception: nlines=10
                        if _pvid and _win_ident(_pvid)[0] != _pvid: return self._done(200, json.dumps({"i":pv,"text":"","gone":True}).encode())
                        cp=subprocess.run([TMUX,"-L",SOCK,"capture-pane","-p","-t",(_pvid or SESS+":"+str(pv))],capture_output=True,text=True,timeout=4)
                        if cp.returncode!=0:                         # 닫힌/없는 창 → 빈 화면과 구분
                            return self._done(200, json.dumps({"i":pv,"text":"","gone":True}).encode())
                        lines=[l.rstrip() for l in (cp.stdout or "").split("\n")]
                        while lines and lines[-1]=="": lines.pop()
                        _pw, _ph = _win_wh(_pvid or SESS+":"+str(pv))
                        return self._done(200, json.dumps({"i":pv,"text":"\n".join(lines[-nlines:]),"w":_pw,"h":_ph}).encode())
                if sel.isdigit():
                    _sw = str((q.get("id") or [""])[0] or "")
                    rr=subprocess.run([TMUX,"-L",SOCK,"select-window","-t",(_sw if re.fullmatch(r"@\d+", _sw) else SESS+":"+sel)],capture_output=True,timeout=4)
                    return self._done(200 if rr.returncode==0 else 409)
                rn=(q.get("rename",[""])[0]); nm=(q.get("name",[""])[0])
                if rn.isdigit() and nm:
                    safe="".join(c for c in nm if c.isprintable() and c not in "\t\n")[:24].strip()
                    if safe:
                        _rt = _win_req(q, both=True, wk="rename", nk="old")
                        if _rt is None: return self._done(409, _WIN_MOVED)
                        _rid, _old, rn = _win_ident(_rt)             # 지금 번호(아래 agent-state 열쇠) · 옛 이름
                        if not _rid: return self._done(409, _WIN_MOVED)
                        try:
                            _ls = subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,"-F","#{window_id}\t#{window_name}"],capture_output=True,text=True,timeout=4)
                            if _ls.returncode == 0 and any(l.split("\t",1)[-1] == safe and l.split("\t",1)[0] != _rid for l in (_ls.stdout or "").splitlines()):
                                return self._done(409, json.dumps({"ok": False, "err": "같은 이름의 셀이 이미 있어요", "dup": "name"}, ensure_ascii=False).encode())
                        except Exception: pass
                        rr=subprocess.run([TMUX,"-L",SOCK,"rename-window","-t",_rt,safe],capture_output=True,timeout=4)
                        if rr.returncode==0 and _old and _old!=safe:   # agent-state의 그 창 이름도 동기 — 안 하면 reconcile이 '이름 불일치 유령'으로 프룬해 sid가 증발(rename 직후 전환/재부팅 롤백)
                            try:
                                with AGENT_STATE_LOCK:
                                    _d=_agent_state_load(); _w2=_d.get("win") if isinstance(_d.get("win"),dict) else {}
                                    if isinstance(_w2.get(rn),dict) and _w2[rn].get("name")==_old:
                                        _w2[rn]["name"]=safe; _agent_state_save(_d)
                            except Exception: pass
                        if rr.returncode==0 and _old and _old!=safe:   # 이름 변경은 셀 정체성 변경 — name 키 저장소(고정맵) 동반 마이그레이션(고아 핀 방지)
                            try:
                                mapf=os.path.join(HOME,".kkc-code","cc-profiles","cc-cell-profiles.map")
                                with MAP_LOCK:                  # 이름변경도 맵을 통째로 다시 쓴다 — 계정전환과 겹치면 한쪽이 사라진다
                                    lines=[l.rstrip("\n") for l in open(mapf,encoding="utf-8")] if os.path.exists(mapf) else []
                                    out2=[]; mig=False
                                    for l in lines:
                                        pp=l.split("\t")
                                        if len(pp)>=2 and pp[0]==_old: out2.append(safe+"\t"+pp[1]); mig=True
                                        elif len(pp)>=2 and pp[0]==safe: mig=True
                                        elif l.strip(): out2.append(l)
                                    if mig:
                                        _put_file(mapf, "\n".join(out2)+"\n")
                            except Exception: pass
                        if rr.returncode==0 and _old and _old!=safe: _rename_follow(_old, safe, _rid)
                        return self._done(200 if rr.returncode==0 else 409)
                    return self._done(400)
                kill=(q.get("kill",[""])[0])
                if kill.isdigit():
                    _kt = _win_req(q, both=True, wk="kill")
                    if _kt is None: return self._done(409, _WIN_MOVED)
                    lw=subprocess.run([TMUX,"-L",SOCK,"list-windows","-t",SESS,"-F","x"],capture_output=True,text=True,timeout=4)
                    if len([l for l in (lw.stdout or "").split("\n") if l.strip()])<=1:
                        return self._done(409, _WIN_LAST)
                    rr=subprocess.run([TMUX,"-L",SOCK,"kill-window","-t",_kt],capture_output=True,timeout=4)
                    if rr.returncode==0: _layout_force_save(); _win_nums_sync(now=True)
                    return self._done(200 if rr.returncode==0 else 409, b"" if rr.returncode==0 else _WIN_MOVED)
                sw=(q.get("swap",[""])[0]); wj=(q.get("with",[""])[0])
                if sw.isdigit() and wj.isdigit():
                    _sa = (q.get("id",[""])[0]); _sb = (q.get("id2",[""])[0])
                    if not (re.fullmatch(r"@\d+", _sa or "") and re.fullmatch(r"@\d+", _sb or "") and _sa != _sb
                            and _win_name_ok(_sa, (q.get("name",[""])[0])[:60]) and _win_name_ok(_sb, (q.get("name2",[""])[0])[:60])):
                        return self._done(409, _WIN_MOVED)
                    rr=subprocess.run([TMUX,"-L",SOCK,"swap-window","-d","-s",_sa,"-t",_sb],capture_output=True,timeout=4)
                    if rr.returncode==0: _win_nums_sync(now=True)
                    return self._done(200 if rr.returncode==0 else 409, b"" if rr.returncode==0 else _WIN_MOVED)
                if op in WINOPS:
                    tmux(WINOPS[op],"-t",SESS); return self._done(200)
                if _rawp.startswith("d:"):   # 자동 목록에서 고른 폴더 — 목록을 만든 것과 같은 규칙으로 다시 검증한 뒤에만 연다
                    if not _rl_ok("winnew", 15, 30): return self._done(429)
                    d = _proj_rel_dir(_rawp[2:])
                    if d is None:
                        return self._done(404, json.dumps({
                            "err": "no-dir", "proj": _rawp[2:][:80],
                            "msg": "'%s' 폴더를 열 수 없습니다(옮겨졌거나 목록에 없는 폴더)" % _rawp[2:].split("/")[-1][:40],
                        }, ensure_ascii=False).encode())
                    return self._done(_proj_open(d, _pj_winname(os.path.basename(d))))
                if proj in PROJ:
                    if not _rl_ok("winnew", 15, 30): return self._done(429)
                    d = _proj_dir(proj)
                    if d is None:   # 후보가 하나도 없다 — 조용히 홈에서 열지 말고 왜인지 알린다
                        return self._done(404, json.dumps({
                            "err": "no-dir", "proj": proj, "tried": PROJ.get(proj, []),
                            "msg": "'%s' 폴더를 찾을 수 없습니다(옮겨졌거나 이 기기엔 없음)" % proj,
                        }, ensure_ascii=False).encode())
                    nm = proj if proj!="home" else "home"
                    return self._done(_proj_open(d, nm))
                if proj:   # 화이트리스트에 없는 키 — 허브 버튼과 서버 맵이 어긋난 것이다
                    return self._done(404, json.dumps({
                        "err": "unknown-proj", "proj": proj, "known": sorted(PROJ.keys()),
                        "msg": "'%s'는 서버 프로젝트 목록에 없습니다" % proj,
                    }, ensure_ascii=False).encode())
                return self._done(400)
            if u.path == "/font":
                cur = 16
                if FONTFILE and os.path.isfile(FONTFILE):
                    try: cur = int(open(FONTFILE).read().strip() or "16")
                    except: cur = 16
                try: delta = int(q.get("delta",["0"])[0])
                except Exception: delta = 0
                newsz = max(10, min(28, cur + delta))
                if FONTFILE and newsz != cur: _put_file(FONTFILE, str(newsz))
                if AGENT and newsz != cur:                  # 실제 크기변화 있을 때만 ttyd 재시작(클램프 상태 연타가 라이브 터미널 끊던 버그)
                    subprocess.run(["launchctl","kickstart","-k","gui/%d/%s"%(UID,AGENT)], timeout=5)
                return self._done(200, str(newsz).encode())
            if u.path == "/cellbrowser":
                _sid8 = (q.get("sid", [""])[0] or "")[:8]
                if _sid8:
                    _sp = _eb_cell_space(_sid8)
                    return self._done(200, json.dumps({"ok": 1, "space": _sp}, ensure_ascii=False).encode())
                _shot = (q.get("shot", [""])[0] or "")
                if _shot.isdigit():
                    _r = _eb_shot(int(_shot))
                    if not _r: return self._done(404)
                    if (q.get("info", [""])[0] or "") == "1":
                        return self._done(200, json.dumps({"ok": 1, "own": _r.get("own"), "url": _r.get("url"), "title": _r.get("title"), "t": int(_r.get("t") or 0), "img": 1 if _r.get("path") else 0, "vw": _r.get("vw") or [0, 0], "held": 1 if _r.get("held") else 0}, ensure_ascii=False).encode())
                    try: _b = open(_r["path"], "rb").read() if _r.get("path") else b""
                    except OSError: _b = b""
                    if not _b: return self._done(204)
                    try: OPLOG.append({"t": int(time.time()), "m": "GET", "p": "/cellbrowser", "c": 200})
                    except Exception: pass
                    self.send_response(200); self._cors()
                    self.send_header("Content-Type", "image/jpeg"); self.send_header("Cache-Control", "no-store"); self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(_b))); self.end_headers(); self.wfile.write(_b)
                    return
                return self._done(400)
            if u.path == "/layout":
                key = q.get("k", [""])[0] or ""
                if key not in LAYOUT_KEYS: return self._done(400)
                lf = os.path.join(os.path.dirname(JOBS), "webterm-"+key+".json")
                setv = q.get("set",[""])[0]
                if setv:
                    try:
                        arr = json.loads(setv)
                        if isinstance(arr, list) and len(arr) <= 64 and all(isinstance(x, str) and 0 < len(x) <= 200 for x in arr):
                            tmp = "%s.tmp.%d" % (lf, threading.get_ident())
                            with open(tmp, "w") as _lfw: json.dump(arr, _lfw)
                            os.replace(tmp, lf)
                            return self._done(200)
                    except Exception: pass
                    return self._done(400)
                try:
                    return self._done(200, json.dumps(json.load(open(lf))).encode())
                except Exception:
                    return self._done(200, b"[]")
            if STATIC:
                path = "/index.html" if u.path == "/" else u.path
                if ".bak" in path or path.endswith(".tmp"): return self._done(404)   # 배포 백업/임시 파일은 인증 없이 소스 전체가 새는 통로 — 서빙 금지
                if not _static_like(u.path): return self._done(404)
                fp = os.path.realpath(os.path.join(STATIC, path.lstrip("/")))
                if (fp == os.path.realpath(STATIC) or fp.startswith(os.path.realpath(STATIC) + os.sep)) and os.path.isfile(fp):   # KKC-AUTH-FIX v1: path-boundary
                    ct = "text/html; charset=utf-8" if fp.endswith(".html") else \
                         "application/javascript" if fp.endswith(".js") else \
                         "text/css" if fp.endswith(".css") else \
                         "application/manifest+json" if fp.endswith(".json") else \
                         "image/png" if fp.endswith(".png") else \
                         "font/woff2" if fp.endswith(".woff2") else \
                         "image/x-icon" if fp.endswith(".ico") else "application/octet-stream"
                    body, gz = _static_body(fp, ct, self.headers.get("Accept-Encoding") or "")
                    _et = None
                    if fp.endswith(".html"):
                        try: _st = os.stat(fp); _et = '"%x-%x%s"' % (_st.st_size, _st.st_mtime_ns, "-gz" if gz else "")
                        except Exception: _et = None
                        _inm = [x.strip()[2:] if x.strip().startswith("W/") else x.strip() for x in (self.headers.get("If-None-Match") or "").split(",")]
                        if _et and _et in _inm:
                            self.send_response(304); self.send_header("ETag", _et); self.send_header("Cache-Control", "no-cache, must-revalidate")
                            self.send_header("Content-Security-Policy", "frame-ancestors 'self'"); self.send_header("X-Frame-Options", "SAMEORIGIN")
                            self.send_header("Vary", "Accept-Encoding"); self.end_headers(); return
                    self.send_response(200)
                    self.send_header("Content-Type", ct)
                    self.send_header("X-Content-Type-Options", "nosniff")
                    if fp.endswith(".html"):
                        self.send_header("Content-Security-Policy", "frame-ancestors 'self'"); self.send_header("X-Frame-Options", "SAMEORIGIN")
                    if _et:
                        self.send_header("ETag", _et); self.send_header("Cache-Control", "no-cache, must-revalidate")
                    elif os.path.basename(fp) == "sw.js" or fp.endswith(".html"):
                        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")   # ★SW·HTML 절대 캐시금지 → 브라우저가 항상 최신 sw.js를 받아 SW를 갱신(옛 SW가 옛 index.html 계속 서빙 = 검색 프리즈 정체의 근본원인)
                    if gz: self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            return self._done(404)
        except Exception:
            return self._done(500)
    def log_message(self,*a): pass

TS_BIN = next((b for b in ["/usr/local/bin/tailscale","/opt/homebrew/bin/tailscale","/Applications/Tailscale.app/Contents/MacOS/Tailscale"] if os.path.exists(b)), "tailscale")
def _funnel_exposed():
    # True iff tailscale Funnel (public internet) is enabled on any port — catastrophic for this tool.
    try:
        r = subprocess.run([TS_BIN,"serve","status","--json"], capture_output=True, text=True, timeout=6)
        if r.returncode != 0: return False
        d = json.loads(r.stdout or "{}"); af = d.get("AllowFunnel") or {}
        return any(bool(v) for v in af.values())
    except Exception: return False
def _alert_push(title, body, tag=None, url=None, kind="info"):
    try:   # tag 미지정=구 funnel 태그(하위호환). 리밋 알림은 셀별 고유 tag+딥링크로 — funnel 경보와 태그 공유하면 서로 덮어씀
        payload = json.dumps({"title":title,"body":body,"tag":(tag or "kkc-funnel-alert"),"requireInteraction":True,"renotify":True,"url":(url or "/"),"kind":kind})
        subprocess.run(["/bin/bash","-lc",'node "$0"',PUSH_SEND_JS], input=payload, capture_output=True, text=True, timeout=20)
    except Exception: pass
def _selfheal_profiles():
    ""
    healed = []
    try:
        g = {}
        try: g = json.load(open(os.path.join(HOME, ".claude", "settings.json")))
        except Exception: pass
        for label in _list_profiles():
            d = _prof_dir(label)
            try:
                sf = os.path.join(d, "settings.json"); s = {}
                if os.path.exists(sf):
                    try: s = json.load(open(sf))
                    except Exception: s = None
                if not isinstance(s, dict):
                    healed.append(label + ":unreadable"); raise ValueError("unreadable settings")
                ch = False
                if g.get("hooks") and "hooks" not in s:
                    s["hooks"] = g["hooks"]; ch = True
                    healed.append(label + ":hooks")
                if s and "cleanupPeriodDays" not in s:
                    s["cleanupPeriodDays"] = 365; ch = True
                    healed.append(label + ":cleanup")
                if ch:
                    tmp = sf + ".tmp"
                    with open(tmp, "w") as _fh: json.dump(s, _fh, indent=2, ensure_ascii=False)
                    json.load(open(tmp))                     # 유효성 확인 뒤에만 바꿔 넣는다
                    try: os.chmod(tmp, os.stat(sf).st_mode & 0o777)   # 원래 권한 그대로(0600 이던 것을 644 로 만들지 않게)
                    except OSError: pass
                    os.replace(tmp, sf)
            except Exception: pass
            for link in _PROF_LINKS:
                try:
                    lp = os.path.join(d, link)
                    if not os.path.islink(lp) and not os.path.exists(lp):
                        os.symlink(os.path.join(HOME, ".claude", link), lp)
                        healed.append(label + ":" + link)
                except Exception: pass
            try:
                pj = os.path.join(d, ".claude.json"); prof = json.load(open(pj))
                _fix = []
                if not prof.get("hasCompletedOnboarding"):
                    prof["hasCompletedOnboarding"] = True; _fix.append("onboarding")   # 공개판: 권한 생략 모드 동의는 사용자가 직접 한다
                _pjs = prof.get("projects") if isinstance(prof.get("projects"), dict) else {}
                if "trust" in _fix: prof["projects"] = _pjs
                if _fix:   # 권한은 원본 그대로(로그인이 만든 600 · 바꿔 쓰다 644 가 되지 않게)
                    tmp = "%s.tmp-heal-%d" % (pj, os.getpid())
                    try: os.remove(tmp)   # 남은 같은 이름이 있으면 그 파일의 권한이 그대로 쓰인다 — 지우고 새로(O_EXCL)
                    except OSError: pass
                    _fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, os.stat(pj).st_mode & 0o777)
                    try:
                        with os.fdopen(_fd, "w") as _f: json.dump(prof, _f)
                        os.replace(tmp, pj)
                    except Exception:
                        try: os.remove(tmp)
                        except OSError: pass
                        raise
                    healed += [label + ":" + _x for _x in _fix]
            except Exception: pass
            try:
                mp = _prof_meta_path(label)
                real = ((json.load(open(pj)).get("oauthAccount") or {}).get("emailAddress")) if os.path.exists(pj) else None
                meta = None
                try: meta = json.load(open(mp)).get("email")
                except Exception: meta = None
                if real and meta and meta != real:
                    os.remove(mp); _acct_cache["data"] = None; healed.append(label + ":meta드리프트")
            except Exception: pass
    except Exception: pass
    if healed:
        try: OPLOG.append({"t": int(time.time()), "m": "HEAL", "p": ("프로필 자가치유: " + ",".join(healed))[:60], "c": 0})
        except Exception: pass
    return healed
_BAK_KEEP = 5                                        # 계열(원본 파일)당 남길 백업 수
_BAK_SKIP = ("webterm-passkey", "webterm-layout")    # 자격증명·레이아웃은 제외 — layout은 .prev를 가드가 실제로 읽는다
def _prune_backups():
    ""
    try:
        if os.path.realpath(_SECDIR) == os.path.realpath(HOME): return 0
        fams = {}
        for n in os.listdir(_SECDIR):
            if ".bak" not in n:                     continue     # 라이브 파일 보호: .bak 없는 이름은 절대 손대지 않음
            if any(n.startswith(s) for s in _BAK_SKIP): continue
            p = os.path.join(_SECDIR, n)
            if not os.path.isfile(p):               continue
            fams.setdefault(n.split(".bak")[0], []).append(p)
        gone = 0
        for _fam, ps in fams.items():
            if len(ps) <= _BAK_KEEP: continue
            ps.sort(key=os.path.getmtime, reverse=True)
            for x in ps[_BAK_KEEP:]:
                try: os.remove(x); gone += 1
                except Exception: pass
        if gone:
            try: OPLOG.append({"t": int(time.time()), "m": "PRUNE",
                               "p": "백업 %d개 정리(계열당 %d개 유지)" % (gone, _BAK_KEEP), "c": 0})
            except Exception: pass
        return gone
    except Exception:
        return 0
_SPOOL = os.path.join(HOME, ".claude", "work-status", ".say-spool")
_SPOOL_RETRY, _SPOOL_TTL = 10, 600
_SPOOL_NEXT = {}                                       # 부탁 id → 다음에 볼 시각(막혔을 때)
_SPOOL_LAST = {}                                       # 부탁 id → 지난번에 막힌 (code, 까닭) — 10분이 지나 그만둘 때 그 까닭을 적는다
def _spool_wid(name):
    """창 이름 → (창 ID, 못 찾은 까닭). 같은 이름 창이 둘이면 넣지 않는다(틀린 셀에 넣느니 안 넣는다)."""
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "list-windows", "-t", SESS, "-F", "#{window_id}\t#{window_name}"], capture_output=True, text=True, timeout=4)
    except Exception: return "", "tmux 를 못 읽음"
    if r.returncode != 0: return "", "tmux 를 못 읽음"
    hit = [l.split("\t", 1)[0] for l in (r.stdout or "").splitlines() if "\t" in l and l.split("\t", 1)[1] == name]
    if not hit: return "", "그 이름의 셀이 없음"
    if len(hit) > 1: return "", "같은 이름의 셀이 둘 이상"
    return hit[0], ""
def _spool_why(code, body):
    try: return "%s(%s)" % (json.loads(body.decode("utf-8")).get("msg") or "보내기 검사에 막힘", code)
    except Exception: return "보내기 검사에 막힘(%s)" % code
def _spool_done(rid, code, why):
    p = os.path.join(_SPOOL, rid + ".done"); tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f: json.dump({"code": code, "why": why, "t": time.time()}, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception: pass
    try: os.remove(os.path.join(_SPOOL, rid + ".json"))
    except Exception: pass
    _SPOOL_NEXT.pop(rid, None); _SPOOL_LAST.pop(rid, None)
def _spool_once(now=None):
    """부탁 파일을 한 번 훑는다 → 끝낸(넣음·못 넣음) 수."""
    now = now or time.time(); n = 0
    try: names = sorted(os.listdir(_SPOOL))
    except Exception: return 0
    for fn in names:
        p = os.path.join(_SPOOL, fn)
        if fn.endswith(".done"):
            try:
                if now - os.path.getmtime(p) > 2 * 86400: os.remove(p)
            except Exception: pass
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}\.json", fn): continue   # 쓰는 중(.json.tmp)·엉뚱한 이름은 안 본다
        rid = fn[:-5]
        if _SPOOL_NEXT.get(rid, 0) > now: continue
        try:
            with open(p, encoding="utf-8") as f: req = json.load(f)
            to, txt = str(req.get("to") or "")[:60], str(req.get("text") or "")
            t0 = float(req.get("t") or os.path.getmtime(p))
        except Exception:
            _spool_done(rid, 400, "부탁 파일을 못 읽음"); n += 1; continue
        if not to or not txt.strip(): _spool_done(rid, 400, "받는 셀·글이 비었음"); n += 1; continue
        if len(txt) > 20000: _spool_done(rid, 413, "글이 너무 김(2만 자 넘음) — 결과는 파일로 두고 경로만"); n += 1; continue
        wid, why = _spool_wid(to); code, body = 404, b""
        if wid and now - t0 >= _SPOOL_TTL: code, why = _SPOOL_LAST.get(rid) or (409, "그동안 이 맥의 허브가 못 봄"); wid = ""
        _im = globals().get("_input_mode")
        if wid and _im:
            try: _ready = _im(wid)
            except Exception: _ready = "err"
            if _ready is None: code, why = 409, "입력줄이 아직 안 보임(셀이 뜨는 중)"; wid = ""
        if wid:
            try: code, body = _say_long(wid, to, txt)
            except Exception: code, body = 500, b""
            why = "" if code == 200 else _spool_why(code, body)
            if b'"unsure": 1' in (body or b""): _spool_done(rid, code, why); n += 1; continue
        if code == 200:
            _spool_done(rid, 200, "넣음"); n += 1
            _hn = globals().get("_handoff_note")   # 📮 D4: 다른 기계에서 온 글도 넘김 판에 한 줄(시험이 이 구간을 떼어 가므로 globals().get)
            if _hn:
                try: _hn(str(req.get("from") or "?"), to, wid, txt)
                except Exception: pass
            continue
        if now - t0 >= _SPOOL_TTL: _spool_done(rid, code, why + " · 10분 동안 못 넣어 그만둠"); n += 1; continue
        _SPOOL_NEXT[rid] = now + _SPOOL_RETRY; _SPOOL_LAST[rid] = (code, why)
    return n
def _spool_loop():
    while True:
        time.sleep(3)
        try:
            if os.path.isdir(_SPOOL): _spool_once()
        except Exception: pass
# <<< SAY-SPOOL
try: _selfheal_profiles()
except Exception: pass
try: _prune_backups()
except Exception: pass
threading.Thread(target=_scheduler, daemon=True).start()
threading.Thread(target=_ac_fast, daemon=True).start()
threading.Thread(target=_spool_loop, daemon=True).start()
class _HubServer(ThreadingHTTPServer):
    request_queue_size = 128
    def handle_error(self, request, client_address):
        import sys as _sys_he
        if isinstance(_sys_he.exc_info()[1], (BrokenPipeError, ConnectionResetError)): return
        super().handle_error(request, client_address)
_srv = _HubServer(("127.0.0.1", PORT), H)
_srv.daemon_threads = True     # 종료 시 좀비 릴레이 스레드가 프로세스 종료를 막지 않게
class _HubServer6(_HubServer):
    address_family = socket.AF_INET6
try:
    _srv6 = _HubServer6(("::1", PORT), H)
except OSError as _e6:
    import errno as _errno6
    if _e6.errno == _errno6.EADDRINUSE: raise
    _srv6 = None
if _srv6:
    _srv6.daemon_threads = True
    threading.Thread(target=_srv6.serve_forever, daemon=True).start()
_srv.serve_forever()
