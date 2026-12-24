#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ws-curate.py: WORK_STATUS 의 BRIEF(압축 뒤 늘 넣는 구간)를 순위 · 예산 · 포인터로 다시 고른다.
까닭: 훅이 BRIEF 를 파일 순서대로 앞에서 자르면, 위에 있다는 이유만으로 큰 절이 예산을 먹고
「하지 말 것」 같은 절이 상한에 밀린다.
설계:
  · 관련도로 순위를 매긴 뒤 예산에 맞는 가장 큰 묶음을 고른다(순서대로 자르지 않는다).
  · 복원 가능한 압축: 밖으로 낸 절은 경로(포인터) 한 줄만 남긴다.
  · 갈래마다 따로 상한을 둔다. 넘치면 그 갈래를 고치는 것이지 뒤가 잘리는 것이 아니다.
  · 갈래는 kkc-checkpoint 스킬이 정한 네 가지를 그대로 쓴다.
안전: 내용을 한 줄도 옮기거나 지우지 않는다. BRIEF 마커만 절 단위로 다시 두르고,
  밖으로 나간 절에는 한 줄짜리 포인터를 남긴다(훅이 BRIEF 구간 여럿을 받는다).
  검증은 「원본의 모든 줄이 결과에도 있는가」로 한다.
사용:
  python3 ws-curate.py <WORK_STATUS.md>            # 진단만(파일 안 건드림)
  python3 ws-curate.py <파일> --apply              # 마커 재배치 적용(백업 남김)
  python3 ws-curate.py <파일> --budget 3500        # 총 예산 조정(기본 3,500자)
  python3 ws-curate.py <파일> --measure            # 훅 전용: BRIEF 크기(자 · 📦 목록 제외)만 출력
  python3 ws-curate.py <파일> --emit-brief --budget 7500   # 훅 전용: 주입할 BRIEF 본문(📦 목록은 끝에 한 줄)
크기 단위는 UTF-16 글자 수다(Claude Code 가 훅 출력을 그 단위로 1만 자에서 자른다).
"""
import os, re, shutil, sys, time


def ulen(s):
    """UTF-16 코드 단위 수 — Claude Code 가 훅 출력 길이를 재는 단위(JS 문자열 .length · 🔴 같은 이모지는 2).
       ★바이트로 재면 같은 상한이 한글 비율에 따라 흔들린다."""
    return len(s.encode("utf-16-le")) // 2


CAPS = {"DONT": 1300, "NOW": 1050, "OPEN": 700, "MAP": 225, "DONE": 225}
ORDER = ["DONT", "NOW", "OPEN", "MAP", "DONE"]     # 예산 배정 우선순위(=랭킹)
LABEL = {"DONT": "하지 말 것·되돌린 것", "NOW": "지금 상태·다음",
         "OPEN": "미해결·주의", "MAP": "지도·포인터", "DONE": "완료·이력"}

RULES = [
    ("DONE", r"끝낸 것|배포분|✅"),
    ("OPEN", r"미해결|⚠️|함정|주의|막힌|블로커"),
    ("DONT", r"하지\s*말|말 것|다시 만들지|건드리면|금지|NEVER|⛔|🔴|되돌린"),
    ("NOW",  r"지금\s*상태|^지금(?!까지)|^현재\s*상태|여기서 이어|이어서|다음|대기|남은|대기열|▶|TODO|할 일"),
    ("DONE", r"20\d\d-\d\d-\d\d"),
    ("MAP",  r"정본|지도|상세는|상세·|참조|문서 위치|어디에|색인"),
    ("DONE", r"완료|처리함|해결 [①-⑳0-9]"),
]
MK_LINES = ("<!-- BRIEF:START -->", "<!-- BRIEF:END -->")   # 표식만 있는 줄(앞뒤 공백 뺀 꼴)
HEAD = re.compile(r"^(#{2,4})\s+(.*)$")

# 예산을 넘겨서라도 반드시 상시로 남길 것 — 빠지면 사고가 나는 종류.
MUST = re.compile(r"🔴|사고가|사고 나|미해결|지금\s*상태|^지금(?!까지)|^현재\s*상태"
                  r"|여기서 이어|다음에 할 일|▶ 다음|다음 단계"
                  r"|남은 것|남은 일|남은 백로그|확인할 것|다음 아침")
DEMOTE = re.compile(r"^\(이전\)|^\(머리말\)|\(이전\)")
# 제목의 강조 신호로 중요도를 잰다(사람이 이미 별·색으로 표시해 둔 것을 신호로 쓴다).
def score(title):
    s = 0
    for pat, w in ((r"🔴", 40), (r"⛔", 25), (r"NEVER|절대", 25), (r"★★", 20), (r"★", 10), (r"⚠️", 15)):
        if re.search(pat, title): s += w
    if DEMOTE.search(title): s -= 30
    return s


_NUM_HEAD = re.compile(r"^[\s①-⑳⑴-⒇❶-❿0-9.)\]·-]+")
def norm_title(title):
    return _NUM_HEAD.sub("", title)

def is_must(title):
    return bool(MUST.search(title) or MUST.search(norm_title(title)))

def classify(title):
    """(갈래, 규칙에 실제로 걸렸나). 두 번째 값이 필요한 이유는 아래 부모 상속 때문이다."""
    for t in (title, norm_title(title)):
        for cat, pat in RULES:
            if re.search(pat, t):
                return cat, True
    return "NOW", False   # 애매하면 KEEP 쪽(NOW)으로 — 첫 판에서는 보수적으로 남긴다


def parent_cats(lines):
    """줄 번호 → 그 줄을 감싸는 **최상위(##) 절의 갈래**.
       ★왜: `### 원인 A`·`### 원인 B`처럼 제목만으론 아무 규칙에도 안 걸리는 하위 절이 기본값 NOW로
         떨어지면, 부모(이미 끝난 사건 기록)와 **다른 갈래**가 되어 같은 사건의 두 반쪽이
         하나는 부분유지·하나는 탈락으로 갈린다.
         제목이 스스로 말하지 않으면 **문맥(부모)이 말한다** — 그게 사람이 읽는 방식이다."""
    out, cur = {}, "NOW"
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if m and len(m.group(1)) == 2:
            cur = classify(m.group(2).strip())[0]
        out[i] = cur
    return out


PTR_A, PTR_B = "<!-- WSCURATE:PTR:START -->", "<!-- WSCURATE:PTR:END -->"
def strip_generated(lines):
    """이전 실행이 만든 포인터 블록을 걷어내고, 거기 적힌 **강등된 절 제목**을 돌려준다.
       ★없으면 멱등이 깨진다 — 2회차가 자기 산출물을 다시 절로 읽어 브리핑이 쪼그라든다.
       ★강등 제목을 기억해야 하는 이유: 한 번 BRIEF 밖으로 나간 절은 다음 실행에서 후보에조차
         못 들어와, 압축을 몇 번 돌면 브리핑이 말라붙고 나중에 중요해진 절도 못 돌아온다(실측)."""
    out, skip, demoted, user = [], False, [], []
    for l in lines:
        if PTR_A in l: skip = True; user = []; continue
        if PTR_B in l:
            skip = False
            while user and not user[-1].strip(): user.pop()
            if user: out += ["<!-- BRIEF:START -->", *user, "<!-- BRIEF:END -->"]
            user = []; continue
        if skip:
            if is_generated_ptr_line(l):
                m = GEN_PTR.match(l)
                if m: demoted.append(m.group(1).rstrip("…"))
                if l.strip() == "" and user: user.append(l)     # 셀 글 사이의 빈 줄은 남긴다
                continue
            user.append(l)
            continue
        out.append(l)
    if skip and user: out += user                            # 끝 표시가 없는 블록 — 셀 글은 그대로 둔다
    return out, demoted


GEN_PTR = re.compile(r"^- \S+ \*\*(.+?)\*\* — .*BRIEF 밖 \([\d,]+자\)\. 관련 작업 전에 이 절을 연다\.$")
def is_generated_ptr_line(l):
    """포인터 블록 안의 줄이 이 도구가 render() 로 만든 꼴인가 — 아니면 셀이 써 넣은 글이다."""
    s = l.strip()
    return (s == "" or s in (PTR_A, PTR_B, "<!-- BRIEF:START -->", "<!-- BRIEF:END -->")
            or l.startswith("## 📦 BRIEF 밖으로 내린 절") or l.startswith("> 상시 주입에서 뺐을 뿐") or bool(GEN_PTR.match(l)))


def parse(path):
    return parse_text(open(path, encoding="utf-8").read())


def parse_text(text):
    """★파일이 아니라 문자열을 받는다 — main이 **자기 산출물을 다시 파싱해** 고정점인지
       확인해야 하기 때문이다. 그 자가검사가 없으면 '한 번 더 돌리면 달라지는' 산출물을 쓴다."""
    raw = text.split("\n")
    lines, demoted = strip_generated(raw)
    inb, brief = False, set()
    for i, l in enumerate(lines):
        if "BRIEF:START" in l: inb = True;  continue
        if "BRIEF:END"   in l: inb = False; continue
        if inb: brief.add(i)
    # 후보 = 지금 BRIEF 안 + **이전에 이 도구가 강등한 절**(포인터 블록이 그 기억이다)
    cand = set(brief)
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if not m: continue
        title = m.group(2).strip()
        if any(title.startswith(d) or d.startswith(title[:40]) for d in demoted):
            lvl = len(m.group(1))
            j = i
            while j < len(lines) - 1:
                j += 1
                m2 = HEAD.match(lines[j])
                if m2 and len(m2.group(1)) <= lvl: break
                cand.add(j)
            cand.add(i)
    secs, cur = [], None
    for i, l in enumerate(lines):
        if i not in cand:
            cur = None; continue
        m = HEAD.match(l)
        if m or cur is None:
            title = m.group(2).strip() if m else "(머리말)"
            cur = {"title": title, "start": i, "end": i, "size": 0, "has_head": bool(m),
                   "lvl": len(m.group(1)) if m else 0}
            secs.append(cur)
        cur["end"] = i
        cur["size"] += ulen(l) + 1
    pcat = parent_cats(lines)
    for s_ in secs:
        cat, matched = classify(s_["title"])
        # 하위 절(###·####)이 **자기 제목만으론 아무 규칙에도 안 걸리면** 부모 절의 갈래를 물려받는다.
        # 자기 제목에 신호가 있으면(matched) 그건 존중한다 — 부모가 완료여도 그 안의 🔴는 위험이다.
        if (not matched) and s_["lvl"] >= 3:
            cat = pcat.get(s_["start"], cat)
        s_["cat"] = cat
    return lines, secs


def pick(secs, budget, lines):
    """랭킹 후 예산에 맞는 최대 부분집합(Aider식) — 단 세 가지를 지킨다.
       ① MUST(🔴·사고·미해결·지금 상태)는 예산을 넘겨서라도 먼저 넣는다.
          '작은 것부터' 담으면 개수만 늘고 정작 큰 위험 절이 밀려난다(실측 결함).
       ② 갈래 안 정렬은 크기가 아니라 **중요도 점수**(제목의 🔴/⛔/★ 신호) 우선.
       ③ 한 절이 갈래 상한을 넘으면 통째 버리지 않고 **앞부분만** 마커로 남긴다(줄 경계에서 자름).
          내용은 그대로 두고 마커만 나누므로 무손실은 유지된다."""
    for s in secs:
        s["must"] = is_must(s["title"])
        s["score"] = score(s["title"])
        s["keep_until"] = s["end"]          # 기본은 절 전체
    used, total, keep = {c: 0 for c in CAPS}, 0, []

    if sum(s["size"] for s in secs) <= HOOK_MAX - 500:
        for s in secs:
            used[s["cat"]] += s["size"]; total += s["size"]; keep.append(s)
        return keep, total, used

    for s in [x for x in secs if x["must"]]:            # ① MUST 먼저, 무조건
        used[s["cat"]] += s["size"]; total += s["size"]; keep.append(s)

    for cat in ORDER:                                    # ② 나머지를 우선순위·점수 순으로
        pool = [x for x in secs if x["cat"] == cat and not x["must"]]
        for s in sorted(pool, key=lambda x: (-x["score"], x["size"])):
            room = min(CAPS[cat] - used[cat], budget - total)
            if room <= 0: break
            if s["size"] <= room:
                used[cat] += s["size"]; total += s["size"]; keep.append(s)
            elif room >= 120:                            # ③ 앞부분만 남기기(너무 잘면 의미 없으니 120자(옛 300B) 이상일 때만)
                acc, cut = 0, s["start"]
                for i in range(s["start"], s["end"] + 1):
                    b = ulen(lines[i]) + 1
                    if acc + b > room: break
                    acc += b; cut = i
                if cut > s["start"]:
                    s["keep_until"] = cut; s["partial"] = True
                    used[cat] += acc; total += acc; keep.append(s)
    return keep, total, used


def render(lines, secs, keep):
    """마커만 재배치한다 — 원본 줄은 그대로 두고, 나간 절엔 포인터 한 줄을 남긴다."""
    keepset = {id(s) for s in keep}
    out, ptr = [], []
    for s in secs:
        if s["title"] == "(머리말)":
            continue          # 제목이 없으면 포인터로 찾아갈 수 없다
        if id(s) not in keepset or s.get("partial"):
            ptr.append("- %s **%s** — %s이 파일 안 BRIEF 밖 (%s자). 관련 작업 전에 이 절을 연다."
                       % ({"MAP": "📍", "DONE": "✅⛔", "OPEN": "⚠️", "DONT": "⛔", "NOW": "▶"}[s["cat"]],
                          (s["title"][:48] + ("…" if len(s["title"]) > 48 else "")), ("뒷부분이 " if s.get("partial") else ""), format(s["size"], ",")))
    starts = {s["start"]: s for s in keep}
    ends   = {s["keep_until"]: s for s in keep}
    for i, l in enumerate(lines):
        is_marker = l.strip() in MK_LINES
        if i in starts: out.append("<!-- BRIEF:START -->")
        if not is_marker: out.append(l)                # 옛 마커 본문만 버리고 새로 두른다
        if i in ends:   out.append("<!-- BRIEF:END -->")
    if ptr:                                            # 포인터 묶음도 BRIEF 안에(복원 가능한 압축)
        head = [PTR_A, "", "<!-- BRIEF:START -->",
                "## 📦 BRIEF 밖으로 내린 절 (내용은 이 파일에 그대로 있다)",
                "> 상시 주입에서 뺐을 뿐 지운 것이 아니다. 관련 작업을 시작하면 그 절을 먼저 연다.",
                *ptr, "<!-- BRIEF:END -->", "", PTR_B]
        # 첫 BRIEF 시작 지점 앞에 넣는다(주입 시 맨 앞에 오게)
        first = out.index("<!-- BRIEF:START -->") if "<!-- BRIEF:START -->" in out else len(out)
        out = out[:first] + head + out[first:]
    return out


HOOK_MAX = 7500
                      # 머리·꼬리를 더한 훅 출력 전체가 1만 자(Claude Code 한도) 안에 들어야 해서 정한 값이다 — 늘리는 값이 아니다.
MAX_PASS = 6          # 고정점 반복 상한

def marker_balance(lines):
    """BRIEF 마커가 짝이 맞는가. **무손실 검증이 절대 못 잡는 고장**이라 따로 본다 —
       내용은 한 글자도 안 없어졌는데 END 하나가 빠지면 브리핑이 파일 끝까지 열린다."""
    depth, bad = 0, []
    for i, l in enumerate(lines):
        if "BRIEF:START" in l:
            depth += 1
            if depth > 1: bad.append("줄%d 중첩 START(depth %d)" % (i, depth))
        elif "BRIEF:END" in l:
            depth -= 1
            if depth < 0: bad.append("줄%d 짝 없는 END" % i)
    if depth != 0:
        bad.append("최종 depth %d — 닫히지 않은 START가 있어 파일 끝까지 BRIEF로 읽힌다" % depth)
    return (not bad), bad


def brief_chars(lines):
    """BRIEF 구간 크기(UTF-16 자). ★📦 포인터 목록(WSCURATE:PTR 블록)은 **세지 않는다** — 훅이 그 목록을
       주입하지 않고 끝에 한 줄 요약으로 바꾸기 때문이다. 세면 목록이 「🔴 지금」을 뒤로 밀고,
       출력이 1만 자를 넘으면 Claude Code 가 앞 2KB 미리보기만 넣어 「🔴 지금」이 통째로 빠진다."""
    inb = inp = False
    t = 0
    for l in lines:
        if PTR_A in l: inp = True;  continue
        if PTR_B in l: inp = False; continue
        if "BRIEF:START" in l: inb = True;  continue
        if "BRIEF:END"   in l: inb = False; continue
        if inb and not inp: t += ulen(l) + 1
    return t


def ptr_titles(lines):
    """📦 포인터 블록에 적힌 절 제목들(파일 순서). 요약 한 줄과 「이번에 더 뺀 절」 계산에 쓴다."""
    out, inp = [], False
    for l in lines:
        if PTR_A in l: inp = True;  continue
        if PTR_B in l: inp = False; continue
        if inp and l.startswith("- "):
            m = re.search(r"\*\*(.+?)\*\*", l)
            out.append(m.group(1) if m else l[2:50])
    return out


def emit_brief(path, budget):
    """★훅 전용 — 파일을 **건드리지 않고**, 주입할 BRIEF 본문만 stdout으로 낸다.
       상한 이하면 파일에 표시된 그대로(옛 awk 경로와 같은 결과), 넘으면 재단했다면 나왔을 본문이다.
       왜 이 모드가 필요한가: 훅은 BRIEF가 상한을 넘으면 **파일 순서대로 앞에서** 잘라 뒤를 버린다.
       그때 이 모드를 부르면 '자르기' 대신 '고르기'가 된다. 랭킹 로직을 훅에 **복제하지 않는** 것이
       핵심이다 — 같은 규칙이 두 곳에 갈라지면 조용히 어긋나고, 어긋난 쪽이 게이트를 통과한다.
       ★📦 포인터 목록은 본문에서 빼고 **끝에 한 줄**로만 알린다(brief_chars 주석 참조)."""
    text = open(path, encoding="utf-8").read()
    raw = text.split("\n")
    lines, secs = parse_text(text)
    if not secs:
        return 1
    if brief_chars(raw) <= budget:
        new = raw
    else:
        keep, _total, _used = pick(secs, budget, lines)
        new = render(lines, secs, keep)
        ok, _bad = marker_balance(new)
        if not ok:                   # 깨진 결과를 훅에 흘리느니 폴백시킨다
            return 1
    inb = inp = False
    out = []
    for l in new:
        if PTR_A in l: inp = True;  continue
        if PTR_B in l: inp = False; continue
        if "BRIEF:START" in l: inb = True;  continue
        if "BRIEF:END" in l:   inb = False; continue
        if inb and not inp: out.append(l)
    if not out:
        return 1
    have, now = ptr_titles(raw), ptr_titles(new)
    extra = [t for t in now if t not in have]
    tail = []
    if have:
        tail.append("📦 BRIEF 밖으로 내린 절 %d개 — 제목·크기 목록은 이 파일의 「📦 BRIEF 밖으로 내린 절」에 있다"
                    "(관련 작업 전에 그 절을 연다)." % len(have))
    if extra:
        more = (" 외 %d개" % (len(extra) - 6)) if len(extra) > 6 else ""
        tail.append("%s★이번엔 길어서 BRIEF 에서 더 뺀 절 %d개(파일엔 그대로): %s%s"
                    % ("" if have else "📦 ", len(extra), " · ".join(t[:36] for t in extra[:6]), more))
    if tail:
        out.append(" ".join(tail))
    sys.stdout.write("\n".join(out) + "\n")
    return 0


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__); return 2
    path = os.path.expanduser(args[0])
    budget = int(sys.argv[sys.argv.index("--budget") + 1]) if "--budget" in sys.argv else sum(CAPS.values())
    # 갈래 상한은 기본 예산(3,500자) 기준이라, 예산을 바꾸면 **함께 비례로 늘려야** 실제로 더 담긴다.
    # 안 그러면 --budget 7500을 줘도 갈래 상한에 막혀 3,500자까지만 담긴다(조용한 무효).
    base = sum(CAPS.values())
    if budget != base and base:
        for k in CAPS: CAPS[k] = max(1, int(CAPS[k] * budget / base))
    apply_ = "--apply" in sys.argv
    if not os.path.isfile(path):
        print("없는 파일:", path); return 2
    if "--measure" in sys.argv:      # 훅 전용 — 지금 파일 그대로의 BRIEF 크기(📦 목록 제외). 훅이 경고·고르기 여부를 정한다
        print(brief_chars(open(path, encoding="utf-8").read().split("\n"))); return 0
    if "--emit-brief" in sys.argv:
        return emit_brief(path, budget)

    orig_text = open(path, encoding="utf-8").read()
    lines, secs = parse_text(orig_text)
    if not secs:
        print("BRIEF 구간이 없다 — 훅은 이 파일의 앞 3,500B만 주입한다(87% 잘림 유형).")
        print("먼저 살아남아야 할 절을 <!-- BRIEF:START --> … <!-- BRIEF:END -->로 감쌀 것.")
        return 1
    before = brief_chars(lines)

    text, stable, passes = orig_text, False, 0
    keep = used = None
    new = lines
    while passes < MAX_PASS:
        passes += 1
        l2, s2 = parse_text(text)
        if not s2: break
        k2, t2, u2 = pick(s2, budget, l2)
        n2 = render(l2, s2, k2)
        nxt = "\n".join(n2)
        secs, keep, total, used, new = s2, k2, t2, u2, n2
        if nxt == text:
            stable = True; break
        text = nxt
    after = brief_chars(new)

    print("── %s" % path.replace(os.path.expanduser("~"), "~"))
    print("   BRIEF %s자 → %s자  (훅 상한 %s자 · 목표 예산 %s자 · 📦 목록 제외 · UTF-16)"
          % (format(before, ","), format(after, ","), format(HOOK_MAX, ","), format(budget, ",")))
    print("   갈래별: " + " · ".join("%s %s/%s" % (c, format(used[c], ","), format(CAPS[c], ",")) for c in ORDER))
    print("   ── 유지 ──")
    for s in sorted(keep, key=lambda x: ORDER.index(x["cat"])):
        mark = "★필수" if s.get("must") else ("~앞부분" if s.get("partial") else "     ")
        print("     %-4s %6s자 %s %s" % (s["cat"], format(s["size"], ","), mark, s["title"][:60]))
    out = [s for s in secs if s not in keep]
    if out:
        print("   ── BRIEF 밖으로(포인터만 남김) ──")
        for s in sorted(out, key=lambda x: -x["size"]):
            print("     %-4s %6s자  %s" % (s["cat"], format(s["size"], ","), s["title"][:66]))

    for i, l in enumerate(lines):
        s = l.strip()
        if ("BRIEF:START" in l or "BRIEF:END" in l) and s not in ("<!-- BRIEF:START -->", "<!-- BRIEF:END -->"):
            print("   ⚠️ 줄 %d이 마커 문자열을 본문에 품고 있다 — 이 줄에서 구간이 끊긴다:" % (i + 1))
            print("      %s" % s[:90])
            print("      → 설명에 쓸 때는 '종료 마커'처럼 풀어쓸 것.")

    inside = set()
    for s_ in secs:
        for i in range(s_["start"], s_["end"] + 1): inside.add(i)
    orphan = []
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if not m or i in inside: continue
        t = m.group(2).strip()
        cat, _ = classify(t)
        if is_must(t) or cat in ("DONT", "NOW"):
            orphan.append((cat, t))
    if orphan:
        print("   ⚠️ **BRIEF 마커 밖이라 후보조차 아닌 중요 절 %d개** — 재단으로는 못 넣는다:" % len(orphan))
        for cat, t in orphan[:8]:
            print("      %-4s %s" % (cat, t[:66]))
        print("      → 이 절들을 <!-- BRIEF:START --> … <!-- BRIEF:END -->로 감싸면 다음 실행부터 후보가 된다.")

    # ── 게이트 4종. **하나라도 실패하면 쓰지 않는다.**
    #    ①만 있던 시절, 마커가 깨져 BRIEF가 15배로 폭발한 산출물이 ✅를 받고 적용됐다.
    fails = []

    # ① 무손실 — 원본의 모든 줄이 결과에도 있는가(마커·포인터만 추가되므로 성립해야 정상)
    import collections
    _raw, _on = [], False
    for l in orig_text.split("\n"):
        if PTR_A in l: _on = True; continue
        if PTR_B in l: _on = False; continue
        if _on and is_generated_ptr_line(l): continue
        _raw.append(l)
    a = collections.Counter(l for l in _raw if l.strip() not in MK_LINES and l.strip())
    b = collections.Counter(l for l in new  if l.strip() not in MK_LINES and l.strip())
    lost = a - b
    if lost:
        fails.append("무손실 실패 — 사라진 줄 %d종: %s" % (len(lost), list(lost)[0][:60]))
    else:
        print("   ✅ 무손실 (원본 줄 %d개 보존 · 추가 %d개)"
              % (sum(a.values()), sum(b.values()) - sum(a.values())))

    # ② 마커 균형 — 내용이 멀쩡해도 END 하나가 빠지면 브리핑이 파일 끝까지 열린다(①이 못 잡는 고장)
    ok_m, bad_m = marker_balance(new)
    if not ok_m:
        fails.append("마커 균형 실패 — " + " / ".join(bad_m[:3]))
    else:
        print("   ✅ 마커 균형 (START/END 짝 맞음)")

    # ③ 훅 상한 — 넘으면 훅이 고르거나(재단기 호출) 끝에서 줄인다. 재단기가 낼 결과가 아니다.
    if after > HOOK_MAX:
        fails.append("훅 상한 초과 — BRIEF %s자 > %s자" % (format(after, ","), format(HOOK_MAX, ",")))
    else:
        print("   ✅ 훅 상한 이내 (%s자 / %s자)" % (format(after, ","), format(HOOK_MAX, ",")))

    # ④ 고정점 — 한 번 더 돌려도 바이트가 같은가. checkpoint마다 도는 도구의 필수 성질이다.
    if not stable:
        fails.append("고정점 미수렴 — %d회 반복해도 결과가 계속 바뀐다(진동 의심)" % passes)
    else:
        print("   ✅ 고정점 수렴 (%d회 · 재실행해도 바이트 동일)" % passes)

    if fails:
        print("   ❌ 게이트 실패 %d건 — **적용하지 않는다**" % len(fails))
        for f in fails: print("      ·", f)
        return 1

    if apply_:
        import glob as _g
        snap = os.environ.get("WS_SNAP_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "work-status", ".snapshots")
        os.makedirs(snap, exist_ok=True)
        stem = os.path.join(snap, os.path.abspath(path).replace("/", "%").lstrip("%"))
        for _o in _g.glob(_g.escape(path) + ".bak-curate-*"):
            try: shutil.move(_o, stem + _o[len(path):])
            except Exception: pass
        bak = stem + ".bak-curate-" + time.strftime("%Y%m%d-%H%M%S")
        _k = 1
        while os.path.exists(bak): _k += 1; bak = stem + ".bak-curate-" + time.strftime("%Y%m%d-%H%M%S") + "-%d" % _k
        shutil.copy2(path, bak)
        _real = os.path.realpath(path); _tp = _real + ".tmp-curate"
        try:
            with open(_tp, "w", encoding="utf-8") as fh: fh.write("\n".join(new))
            shutil.copymode(_real, _tp); os.replace(_tp, _real)
        except OSError as e:
            try: os.remove(_tp)
            except OSError: pass
            print("   ❌ 못 썼다(%s) — 상태 파일은 그대로 · 백업 %s" % (e, bak.replace(os.path.expanduser("~"), "~"))); return 1
        try:
            for _old in sorted(_g.glob(_g.escape(stem) + ".bak-curate-*"))[:-10]: os.remove(_old)
        except Exception: pass
        print("   적용함 · 백업 %s" % bak.replace(os.path.expanduser("~"), "~"))
    else:
        print("   (진단만 — 적용하려면 --apply)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
