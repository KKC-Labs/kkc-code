#!/usr/bin/env python3
import re, subprocess, threading
from wt_base import SOCK, TMUX

def tmux(*a):
    _sc = globals().get("_snap_clear")
    if _sc: _sc()                                        # 📸 키를 보낸다 — 떠 둔 장은 이제 낡았다
    return subprocess.run([TMUX, "-L", SOCK] + list(a), timeout=4)
_SNAP_TL = threading.local()
_SNAP_FMT = "#{window_id}\t#{window_name}\t#{window_index}\t#{pane_in_mode}"
def _snap_take(tgt):
    """그 창의 화면 한 장을 이 스레드에 떠 둔다. 못 뜨면 장 없음(검사가 예전처럼 하나씩 읽는다)."""
    _SNAP_TL.s = None
    try:
        r = subprocess.run([TMUX, "-L", SOCK, "display", "-p", "-t", tgt, _SNAP_FMT, ";", "capture-pane", "-p", "-e", "-t", tgt],
                           capture_output=True, text=True, timeout=4)
        if r.returncode != 0: return
        head, _, cap = (r.stdout or "").partition("\n")
        f = head.split("\t")
        if len(f) != 4 or not f[0].startswith("@"): return
        _SNAP_TL.s = {"tgt": str(tgt), "ident": (f[0], f[1], f[2]), "mode": f[3].strip(), "cap": cap}
    except Exception:
        _SNAP_TL.s = None
def _snap_clear():
    try: _SNAP_TL.s = None
    except Exception: pass
def _snap_get(tgt, key):
    """이 스레드가 떠 둔 그 창의 장에서 key(ident · mode · cap · text)를 준다. 없으면 None."""
    sn = getattr(_SNAP_TL, "s", None)
    if not sn or sn.get("tgt") != str(tgt): return None
    if key == "text": return _IB_CSI_ANY.sub("", sn["cap"])
    return sn.get(key)
_IB_CSI_ANY = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")   # SGR 등 CSI + OSC(하이퍼링크) — 장의 -e 글을 capture-pane -p 와 같은 글로
def _with_snap(tgt, fn, *a):
    """셀 자물쇠 안에서: 장을 뜨고 fn 을 돌린 뒤 버린다."""
    _snap_take(tgt)
    try: return fn(*a)
    finally: _snap_clear()
