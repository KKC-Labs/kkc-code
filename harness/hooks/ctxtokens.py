#!/usr/bin/env python3
"""ctxtokens.py: 세션 기록(transcript)에서 실제 컨텍스트 토큰 수를 읽는다(마지막 응답의 usage 기준 · 경고 훅 · 허브가 쓴다)."""
import sys, os, io, json

MAX_SCAN = 64 * 1024 * 1024      # 서브에이전트 레코드가 꼬리를 채운 경우까지 견딘다(0.03s/16MB)
CHUNK    = 256 * 1024
COMPACTED = object()             # 뒤로 훑다 새 기록보다 압축 경계를 먼저 만났다

def last_usage(path):
    size = os.path.getsize(path)
    if size == 0:
        return None
    f = io.open(path, "rb")
    end, tail, scanned = size, b"", 0
    while end > 0 and scanned < MAX_SCAN:
        start = max(0, end - CHUNK)
        f.seek(start)
        buf = f.read(end - start)
        scanned += len(buf)
        parts = (buf + tail).split(b"\n")
        # start>0이면 첫 조각은 잘린 줄이다 — 다음 청크와 이어 붙인다
        tail = parts.pop(0) if start > 0 else b""
        for raw in reversed(parts):
            # 경계 후보는 따옴표째 찾는다 — 도구 결과·대화 본문에 든 같은 글자는 JSON 안에서 `\"` 로
            # 적혀 이 패턴에 안 걸린다. 걸려도 아래에서 type·subtype 을 다시 보므로 경계로 오인하지 않는다.
            has_usage = b'"usage"' in raw
            maybe_cb = b'"compact_boundary"' in raw
            if not has_usage and not maybe_cb:
                continue
            try:
                d = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                continue
            if not isinstance(d, dict) or d.get("isSidechain"):
                continue
            if maybe_cb and d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                return COMPACTED
            if not has_usage:
                continue
            msg = d.get("message") or {}
            if str(msg.get("model") or "").startswith("<synthetic"):
                continue
            u = msg.get("usage") or {}
            if not isinstance(u, dict) or "input_tokens" not in u:
                continue
            tot = (int(u.get("input_tokens") or 0)
                   + int(u.get("cache_read_input_tokens") or 0)
                   + int(u.get("cache_creation_input_tokens") or 0))
            # 합계가 0인 레코드도 실제 컨텍스트가 아니다 — 계속 뒤로 훑는다(안전망).
            if tot <= 0:
                continue
            return tot
        end = start
    return None

def main():
    if len(sys.argv) < 2:
        return 1
    try:
        n = last_usage(sys.argv[1])
    except Exception:
        return 1
    if n is COMPACTED:
        return 3
    if not n or n <= 0:
        return 1
    print(n)
    return 0

if __name__ == "__main__":
    sys.exit(main())
