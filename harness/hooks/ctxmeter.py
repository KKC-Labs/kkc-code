#!/usr/bin/env python3
"""ctxmeter.py <transcript> <sid>: 마지막 압축 뒤 컨텍스트에 쌓인 글자 수를 이어서 잰다(근사치 · 경고 훅이 쓴다)."""
import json, os, sys
CAP = 20000
def main():
    tp, sid = sys.argv[1], sys.argv[2]
    cache = os.path.expanduser("~/.claude/work-status/.ctxmeter-%s.json" % sid)
    off = 0; metric = 0
    try:
        c = json.load(open(cache))
        off, metric = int(c.get("off", 0)), int(c.get("metric", 0))
    except Exception: pass
    size = os.path.getsize(tp)
    if size < off:                      # 파일이 줄었다(회전·교체) → 처음부터
        off = 0; metric = 0
    reset = 0
    with open(tp, "r", encoding="utf-8", errors="ignore") as f:
        f.seek(off)
        for l in f:
            try: d = json.loads(l)
            except Exception:
                metric += len(l); continue
            t = (d.get("type") or "").lower()
            if "compact" in t or d.get("isCompactSummary"):
                metric = 0; reset = 1     # ★압축 경계 → 0으로 되감는다
                continue
            m = d.get("message") or {}; c = m.get("content")
            if isinstance(c, str): metric += len(c)
            elif isinstance(c, list):
                for x in c:
                    if not isinstance(x, dict): continue
                    ty = x.get("type")
                    if ty == "text": metric += len(x.get("text") or "")
                    elif ty == "thinking": metric += len(x.get("thinking") or "")
                    elif ty == "tool_use":
                        metric += min(len(json.dumps(x.get("input") or {}, ensure_ascii=False)), CAP)
                    elif ty == "tool_result":
                        s = x.get("content")
                        s = s if isinstance(s, str) else json.dumps(s, ensure_ascii=False)
                        metric += min(len(s), CAP)
        newoff = f.tell()
    try:
        tmp = cache + ".tmp"
        with open(tmp, "w") as fh: fh.write(json.dumps({"off": newoff, "metric": metric}))
        os.replace(tmp, cache)
    except Exception: pass
    print("%d %d" % (metric, reset))
if __name__ == "__main__": main()
