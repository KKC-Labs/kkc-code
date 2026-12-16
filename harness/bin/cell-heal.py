#!/usr/bin/env python3
""
import importlib.util, os, sys

SUP = os.path.join(os.path.expanduser("~"), "Library", "Application Support")


def load():
    """wt_pane 모듈 · 못 찾으면 None. 찾는 순서: KKC_WT_PANE(시험) → 허브 서버 옆(이 맥 · 다른 맥 · 공개판)."""
    for p in [os.environ.get("KKC_WT_PANE") or ""] + [os.path.join(SUP, d, "wt_pane.py") for d in ("kkc-code", "webterm", "kkc-code")]:
        if p and os.path.isfile(p):
            try:
                sp = importlib.util.spec_from_file_location("wt_pane", p); m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m
            except Exception: return None
    return None


if __name__ == "__main__":
    m = load()
    if not m: print("판정 불가 — wt_pane.py 를 못 찾음(허브 서버 옆에 있어야 한다)"); sys.exit(2)
    if sys.argv[1:] and sys.argv[1] in ("-h", "--help"): print("쓰는 법: cell-heal.py (보기) · heal(빈 창 되살리기) · respawn <창> <폴더> <명령>"); sys.exit(0)
    sys.exit(m.main(sys.argv[1:]))
