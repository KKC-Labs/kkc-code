#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mem-check.py: 자동 메모리 색인(MEMORY.md)과 토픽 파일이 맞는지 검사한다(고아 · 끊긴 링크 · 로드 컷).
고아(파일은 있는데 색인에 없음)는 검색이 안 되니 사실상 사라진 것이다. 색인은 25,000B · 200줄에서 런타임이 잘라
넘은 줄은 조용히 안 읽힌다. 둘 다 여기서 잡는다.
사용:
  python3 mem-check.py           # 요약(문제 있는 스토어만)
  python3 mem-check.py --list    # 고아 파일 이름까지
  python3 mem-check.py --fix-hint  # 더할 색인 줄을 만든다(파일은 안 건드림 · 덧붙이기용)
종료코드: 고아 또는 로드 컷 초과가 있으면 1(게이트용) · 볼 스토어가 0개면 2(판정 불가)
"""
import os, re, sys, glob

BASE = os.path.expanduser("~/.kkc-code/cc-profiles")
LINK = re.compile(r'\]\(([^)]+\.md)\)')
# '자동메모리 아님 — 실파일 ...' 처럼 의도적으로 외부를 가리키는 포인터는 dangling이 아니다
POINTER = re.compile(r'자동메모리\s*아님|실파일')


def stores():
    """inode -> MEMORY.md 경로 (프로필 하드링크 중복 제거)"""
    out = {}
    for md in glob.glob(BASE + "/*/projects/*/memory/MEMORY.md"):
        try: out.setdefault(os.stat(md).st_ino, md)
        except Exception: pass
    return out


ARCHIVE = "MEMORY-ARCHIVE.md"   # 종료·대체된 토픽의 인덱스. 자동로드되지 않는다(그게 목적)
# MEMORY-<도메인>.md 도 같은 성격이다 — 살아 있는 도메인 인덱스를 상시 로드에서 내린 것.
# 둘 다 files 에 남겨 둔다: MEMORY.md 에 포인터 줄이 없으면 고아로 잡혀,
# '내려놓고 길을 안 남기는' 실수를 검사기가 대신 막는다.


def scan(md):
    d = os.path.dirname(md)
    try: body = open(md, encoding="utf-8").read()
    except Exception: return d, set(), set(), set()
    for ap in sorted(glob.glob(os.path.join(d, "MEMORY-*.md"))):
        try: body += "\n" + open(ap, encoding="utf-8").read()
        except Exception: pass
    # ARCHIVE는 files에 남겨둔다 — MEMORY.md에 포인터 줄이 없으면 고아로 잡혀서
    # '내려놓고 길을 안 남기는' 실수를 검사기가 대신 막아준다.
    files = {os.path.basename(f) for f in glob.glob(d + "/*.md")} - {"MEMORY.md"}
    idx, ptr = set(), set()
    for ln in body.split("\n"):
        for m in LINK.findall(ln):
            (ptr if POINTER.search(ln) else idx).add(m)
    return d, files, idx, ptr


def line_for(path, fname):
    """토픽 파일의 frontmatter로 인덱스 한 줄을 만든다."""
    try: s = open(os.path.join(path, fname), encoding="utf-8").read()
    except Exception: return None
    n = re.search(r'^name:\s*(.+)$', s, re.M)
    d = re.search(r'^description:\s*(.+)$', s, re.M)
    t = (n.group(1) if n else fname[:-3]).strip().strip('"').strip("'")
    if t.replace("_", "-") == fname[:-3].replace("_", "-"):
        t = re.sub(r'^(feedback|project|reference)[_-]', '', t).replace("_", " ").replace("-", " ")
    dsc = (d.group(1) if d else "").strip().strip('"').strip("'")
    return "- [%s](%s) — %s" % (t, fname, dsc[:150])


LIMIT_BYTES = 25000          # 런타임 로드 컷(바이트). 초과분은 조용히 버려진다
LIMIT_LINES = 200            # 런타임 로드 컷(줄). 바이트보다 먼저 걸릴 수도 있다
WARN_RATIO  = 0.90           # 90% 넘으면 미리 경고 — 다음 append가 꼬리를 자른다
LIMIT_LINE  = 200            # 인덱스 한 줄(훅) 상한 자수 (위 LIMIT_LINES와 다른 축이다)


def size_report(md):
    ""
    try: body = open(md, encoding="utf-8").read()
    except Exception: return []
    lines = [l for l in body.split("\n") if l.startswith("- [")]
    raw = body.encode()
    out, tot, nline = [], len(raw), body.count("\n") + 1

    # ── 로드 컷: 바이트·줄 중 먼저 걸리는 쪽에서 잘린다. 잘리면 '무엇이' 사라지는지까지 말해준다.
    #    (숫자만 보여주면 사람이 심각도를 못 잰다 — 잃는 항목 이름이 곧 행동 근거다)
    cut = None
    if tot > LIMIT_BYTES:
        cut = raw[:LIMIT_BYTES].decode("utf-8", "ignore")
        out.append(("bad", "MEMORY.md %dB > 로드 컷 %dB (%.1f%%) — 초과분은 **매 세션 로드되지 않는다**"
                    % (tot, LIMIT_BYTES, 100.0 * tot / LIMIT_BYTES)))
    elif nline > LIMIT_LINES:
        cut = "\n".join(body.split("\n")[:LIMIT_LINES])
        out.append(("bad", "MEMORY.md %d줄 > 로드 컷 %d줄 — 초과분은 **매 세션 로드되지 않는다**"
                    % (nline, LIMIT_LINES)))
    elif tot > LIMIT_BYTES * WARN_RATIO or nline > LIMIT_LINES * WARN_RATIO:
        # ★남은 여유를 '줄 수'로 환산해 말한다 — 90%에서도 "다음 줄이 잘린다"고 하면 거짓 경보가 되고,
        #   거짓 경보는 진짜 경고까지 무시하게 만든다. 평균 줄 길이로 실제 여유를 계산한다.
        avg = max(1, tot // max(1, len(lines)))
        room = (LIMIT_BYTES - tot) // avg
        out.append(("warn", "MEMORY.md %dB/%d줄 — 컷의 %.0f%%. 남은 여유 %dB ≈ 인덱스 %d줄%s"
                    % (tot, nline, 100.0 * tot / LIMIT_BYTES, LIMIT_BYTES - tot, room,
                       " — **다음 항목 추가가 꼬리를 자른다**" if room < 1 else "")))

    if cut is not None:
        lost, pos = [], 0
        for l in body.split("\n"):
            end = pos + len(l.encode())
            if l.startswith("- [") and end > len(cut.encode()):
                lost.append(l)
            pos = end + 1
        out.append(("bad", "   → 잘리는 인덱스 항목 %d개 (검색 불가 = 사실상 소실):" % len(lost)))
        for l in lost[:10]:
            import re as _re
            m = _re.match(r'- \[([^\]]*)\]', l)
            out.append(("bad", "     ✂︎ %s" % (m.group(1) if m else l[:60])))
        if len(lost) > 10:
            out.append(("bad", "     … 외 %d개" % (len(lost) - 10)))
    over = [l for l in lines if len(l) > LIMIT_LINE]
    if over:
        saved = sum(len(l) - LIMIT_LINE for l in over)
        out.append(("warn", "%d자 초과 줄 %d개 — 훅으로 줄이면 %d자 절감. 상세는 토픽 파일로"
                    % (LIMIT_LINE, len(over), saved)))
        for l in sorted(over, key=len, reverse=True)[:5]:
            import re as _re
            m = _re.match(r'- \[([^\]]*)\]', l)
            out.append(("info", "   %4d자  %s" % (len(l), (m.group(1) if m else "?")[:44])))
    return out


def main():
    show = "--list" in sys.argv
    hint = "--fix-hint" in sys.argv
    S = stores()
    tot_o = tot_d = 0
    print("고유 메모리 스토어 %d개 (프로필 하드링크 중복 제거)" % len(S))
    for _, md in sorted(S.items(), key=lambda x: x[1]):
        d, files, idx, ptr = scan(md)
        orph = sorted(files - idx - ptr)
        dang = sorted(idx - files)
        tot_o += len(orph); tot_d += len(dang)
        if not (orph or dang):
            continue
        store = md.split("/projects/")[1].split("/memory")[0]
        print("\n  ★%-30s 파일%3d 인덱스%3d → 고아%d dangling%d"
              % (store[:30], len(files), len(idx), len(orph), len(dang)))
        print("     %s" % d.replace(os.path.expanduser("~"), "~"))
        if show or hint:
            for f in orph:
                if hint:
                    l = line_for(d, f)
                    if l: print("     " + l)
                else:
                    print("       고아: %s" % f)
        for f in dang:
            print("       dangling: %s" % f)
    print("\n합계: 고아 %d · dangling %d" % (tot_o, tot_d))
    # 크기 축 — 정합만 보고 크기를 안 보면 인덱스가 조용히 고정비를 키운다
    tot_cut = 0                     # 로드 컷을 넘겨 실제로 잘리고 있는 스토어 수
    for _, md in sorted(S.items(), key=lambda x: x[1]):
        rep = size_report(md)
        if not rep: continue
        if any(lv == "bad" for lv, _ in rep): tot_cut += 1
        store = md.split("/projects/")[1].split("/memory")[0]
        print("\n  ★크기 %s" % store[:30])
        for lv, msg in rep:
            print("     %s %s" % ({"bad": "❌", "warn": "⚠️", "info": "  "}[lv], msg))
    if tot_cut:
        print("\n★로드 컷 초과 스토어 %d개 — 잘린 인덱스 항목은 검색이 안 되므로 고아와 같다." % tot_cut)
        print("  긴 줄부터 훅으로 축약하거나(상세는 토픽 파일로), 종료된 토픽을 내릴 것.")
    if tot_o:
        print("★고아 = 인덱스에 없어 검색 불가 = 사실상 소실.")
        print("  `--fix-hint`로 줄을 생성한 뒤 ALWAYS 셸 append로 추가할 것:")
        print("  printf '%s\\n' '<줄>' >> <스토어>/MEMORY.md   (Edit 도구는 동시세션 lost update)")
    # ⛔검사한 스토어가 0개면 「고아 없음」이 아니라 **판정 불가**다(경로 변경·권한으로 통째로 빌 수 있다).
    if not S:
        print("\n메모리 점검: **스토어를 하나도 못 찾았다 — 판정할 수 없다**")
        print("  cc-profiles 경로나 권한을 확인할 것. '고아 0건'이 아니다.")
        return 2
    return 1 if (tot_o or tot_cut) else 0   # 잘린 인덱스도 소실이므로 게이트를 통과시키지 않는다


if __name__ == "__main__":
    sys.exit(main())
