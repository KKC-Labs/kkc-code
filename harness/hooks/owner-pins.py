#!/usr/bin/env python3
"""owner-pins.py: 압축을 건너 사용자의 금지 · 제한 말을 원문 그대로 다시 넣는다.
압축 요약은 「하지 마」 같은 말을 순하게 줄이거나 빠뜨린다. 이 도구는 세션 기록에서 사용자가 쓴 금지 · 제한 문장을 원문으로 골라
압축 뒤 브리핑(cc-resume-brief.sh)에 넣는다. 뒤에 바뀐 말이 있으면 최신이 앞선다.
"""
import json, os, re, sys, time, glob

D = os.path.join(os.path.expanduser("~"), ".claude", "work-status", ".pins")
MARK = re.compile(r"([가-힣]지\s?말(?:고|아|라|것)|[가-힣]지\s?마(?:세요|라|요|십시오)?(?![가-힣])|면\s?안\s?(?:돼|된다|됩니다|되)|금지|그만|절대|건드리지|NEVER|[Nn]ever |[Dd]on'?t |[Dd]o not )")
SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[a-z]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16}|[A-Za-z0-9_\-+/=]{32,})")
AUTO = ("이어서 해줘", "Caveat:", "[Request interrupted")
CELLHDR = re.compile(r"^\s*\[[^\]\n]{1,40}(→|->|셀\s*\])")
SYSREM = re.compile(r"<system-reminder>[\s\S]*?(?:</system-reminder>|$)")   # 허브 wt_record._SYSREM 과 같은 규칙
PASTED = re.compile(r"</?pasted_content(?=[\s>])[^>]*>")
PASTED_HEAD = re.compile(r"^\s*<pasted_content(?=[\s>])[^>]*>")
SYSTAG = re.compile(r"^\s*<(?:task-notification|system-reminder|local-command-[\w-]+|command-(?:name|message|args)|bash-(?:input|stdout|stderr)|"
                    r"cross-session-message|artifact-content-authored-by-others|user-prompt-submit-hook|ide_[a-z_]+|persisted-output|teammate-message|channel|scheduled-task)(?=[\s>/])")   # 허브 wt_record._SYS_TAG 와 같은 목록
SNIP, MAXPINS, FIRST_WINDOW = 200, 40, 64 * 1024 * 1024
MAXASKS, ASK_HOURS, ASK_WIN, ASK_SNIP = 30, 48, 12, 160
ASK_REQ = re.compile(r"(해\s?줘|해\s?주(?:렴|세요|라|시)|하렴|하자|해라|[아어해]\s?봐|봐\s?줘|주렴|해야|하도록|되도록|있게|해\s?[두둬]|만들어|고쳐|넣어|바꿔|챙겨|올려|보내|정리|개선|좋을\s?듯|좋겠|좋을\s?것|필요|말고|지\s?마|하지\s?말|금지|부탁|진행|맡겨|넘겨)")
ASK_NAG = re.compile(r"(아직도|여전히|말했잖|얘기했|이야기했|안\s?했어|되어야지|해야지|돼야지|잊|까먹)")
# 질문 꼴 요청 — 「이것좀 개선못하니?」 · 「kkc code는 그런거 안되나?」 · 「준비해볼까?」 · 「할 수 있을까?」
ASK_QREQ = re.compile(r"(못\s?하니|못\s?해|못\s?\S{1,4}(니|나|냐)|안\s?되(나|니|냐)|안\s?돼|해\s?줄\s?(래|수)|할\s?수\s?있|개선|고칠|바꿀|만들어\s?줄|해\s?볼\s?(래|까)|볼래|할까|없을까)")
ASK_NAG_S = re.compile(r"(잖아|잖냐|잖니)[~!.\s]*$")
ASK_REPORT = re.compile(r"(했|뒀|됐|왔|났|었|였)(어|다|대|데|네|음|요)[~!.\s]*$")   # 「…로그인도 해뒀어」 — 한 일을 알리는 말


def is_ask(s):
    ""
    for x in re.split(r"(?<=[.!?？。…~])\s+|\n+", s):
        x = x.strip()
        if not x: continue
        q = x.rstrip("~ ").endswith(("?", "？"))
        if MARK.search(x) and not q: continue   # 금지 · 제한 문장은 📌 핀 갈래가 낸다 — 🧾 에 겹쳐 내지 않는다(질문 꼴은 핀이 안 내므로 여기서 본다)
        if q:
            if ASK_NAG.search(x) or ASK_QREQ.search(x): return True
            continue
        if ASK_REPORT.search(x) and not ASK_NAG.search(x): continue
        if ASK_REQ.search(x) or ASK_NAG.search(x) or ASK_NAG_S.search(x): return True
    return False


ASK_SHORT = re.compile(r"^(승인|예|네|응|ㅇㅇ|좋아|좋다|오케이|ok|추천대로.*|이어서.*|이어 ?가.*|이어하렴|다음 ?할 ?일.*|계속.*|배포.*|커밋.*|진행.*|고마워.*|수고.*)$", re.I)   # 15자 이하일 때만 — 「추천대로 커밋하고 배포해」(13)는 짧은 답 · 「추천대로 진행하고 추가로 다크모드 글자색도 바꿔줘」(27)는 지시
ASK_AUTO = re.compile(r"계정을 \S+ ?바꿨어요")   # 허브가 계정을 바꾸고 대신 보내는 글 — 길이와 상관없이


def queued_user(o):
    """도중에 보낸 글(attachment · queued_command) → user 기록 꼴(timestamp · isMeta · origin 그대로) · 아니면 None.
    작업 알림(commandMode task-notification)은 사람 글이 아니다 — 남기지 않는다(그래도 <task-notification> 태그라 human_text 가 거른다)."""
    if not isinstance(o, dict) or o.get("type") != "attachment": return None
    a = o.get("attachment")
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") not in (None, "prompt"): return None
    p = a.get("prompt")
    if not isinstance(p, (str, list)): return None
    ts = o.get("timestamp") or a.get("timestamp") or ""
    return {"type": "user", "timestamp": ts if isinstance(ts, str) else "", "isMeta": bool(a.get("isMeta") or o.get("isMeta")),
            "origin": a.get("origin") if a.get("origin") is not None else o.get("origin"), "isSidechain": o.get("isSidechain"), "queued": True,
            "message": {"role": "user", "content": p}}


def norm(s):
    return re.sub(r"[\s\W_]+", "", str(s or "")).lower()


HANGUL = re.compile(r"[가-힣]")


def covered(n, doc, w=ASK_WIN):
    ""
    n = n[:300]
    if len(n) <= w: return bool(n) and n in doc
    starts = list(range(0, len(n) - w + 1, 3)) + [len(n) - w]   # 끝 조각까지
    if any(n[i:i + w] in doc for i in starts if len(HANGUL.findall(n[i:i + w])) >= 6): return True
    runs = re.findall(r"[가-힣]{8,}", n)   # 영문 경로 뒤 한글이 12자 미만이라 조각이 없던 꼴(「tools/convo-find.py 에 기간 옵션도 넣어줘」) — 가장 긴 한글 토막이 통째로 있으면
    if runs: return max(runs, key=len) in doc
    return n[:60] in doc


def hook_in():
    try: return json.loads(sys.stdin.read() or "{}")
    except Exception: return {}


def sfile(sid):
    sid = re.sub(r"[^A-Za-z0-9_-]", "", str(sid or ""))[:64]
    return os.path.join(D, sid + ".json") if sid else ""


def human_text(o):
    if not isinstance(o, dict) or o.get("type") != "user" or o.get("isMeta") or o.get("isCompactSummary") or o.get("isSidechain"): return ""
    _org = o.get("origin")
    if isinstance(_org, dict) and _org.get("kind") not in (None, "human"): return ""
    c = (o.get("message") or {}).get("content")
    tur = o.get("toolUseResult")
    if isinstance(c, list) and isinstance(tur, dict) and isinstance(tur.get("answers"), dict) and isinstance(tur.get("questions"), list):
        ops = {str(op.get("label") or "").strip() for q in (tur.get("questions") or []) if isinstance(q, dict) for op in (q.get("options") or []) if isinstance(op, dict)}
        out = [a.strip() for a in tur["answers"].values() if isinstance(a, str) and a.strip() and not all(x.strip() in ops for x in a.split(","))]
        out += [n["notes"].strip() for n in (tur.get("annotations") or {}).values() if isinstance(n, dict) and isinstance(n.get("notes"), str) and n["notes"].strip()]
        tb = [x for x in c if isinstance(x, dict) and x.get("type") == "text" and str(x.get("text") or "").strip()]
        if tb:   # 같은 기록에 글 블록이 따로 있으면 그 글은 평소 규칙대로(도구 결과 · 선택창 칸을 뺀 기록으로 다시 판정)
            o2 = {k: v for k, v in o.items() if k != "toolUseResult"}; o2["message"] = dict(o.get("message") or {}, content=tb)
            t2 = human_text(o2)
            if t2: out.append(t2)
        return "\n".join(out)
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c): return ""
        c = "\n".join(str(x.get("text") or "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    t = SYSREM.sub("", str(c or "")).strip(); head = False   # 🏷 시스템 안내문을 먼저 뗀다 — 앞 블록 안내문이 붙여넣은 지시를 「< 로 시작」으로 통째로 버리게 했다(대화 보기 · 팀방과 같은 순서)
    if PASTED.search(t): head = bool(PASTED_HEAD.match(t)); t = PASTED.sub("", t).strip()
    if not t or t.startswith(AUTO) or CELLHDR.match(t): return ""
    if not head and t.startswith("/"): return ""                          # 명령(맨 앞이 붙여넣기면 본문이 / 로 시작해도 명령이 아니다)
    _human = isinstance(o.get("origin"), dict) and o["origin"].get("kind") == "human"
    if not head and t.startswith("<") and not (_human and not SYSTAG.match(t)): return ""
    return t


def snippets(t):
    """표식이 든 문장 + 앞 한 문장 · 200자 · 비밀값 가림."""
    sents = [SECRET.sub("‹가림›", s.strip()) for s in re.split(r"(?<=[.!?。…])\s+|\n+", t) if s.strip()]
    out = []
    for i, s in enumerate(sents):
        m = MARK.search(s)
        if not m or s.rstrip().endswith(("?", "？")): continue      # 질문은 금지가 아니다
        x = (sents[i - 1] + " " + s) if i > 0 and len(sents[i - 1]) + len(s) < SNIP else s
        if len(x) > SNIP:   # 표식 주변으로 자른다
            p = x.find(m.group(0)); a = max(0, p - SNIP // 2); x = ("…" if a else "") + x[a:a + SNIP] + "…"
        out.append(x)
    return out


def kst(ts):
    """기록의 timestamp 는 UTC(…Z) — timegm 으로 그대로 epoch 로 바꾼 뒤 이 맥의 지역 시각(KST)으로 찍는다(이중 +9 금지)."""
    try:
        import calendar
        return time.strftime("%m-%d %H:%M", time.localtime(calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))))
    except Exception: return ""


def _epoch(ts):
    try:
        import calendar
        return calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception: return 0


def extract(d):
    sid, tp = d.get("session_id"), d.get("transcript_path")
    f = sfile(sid)
    if not f or not tp or not os.path.isfile(tp): return
    os.makedirs(D, exist_ok=True)
    try:
        for g in glob.glob(os.path.join(D, "*.json")):
            if time.time() - os.path.getmtime(g) > 14 * 86400: os.remove(g)
    except Exception: pass
    st = {"off": 0, "pins": []}
    try: st = json.load(open(f, encoding="utf-8"))
    except Exception: pass
    size = os.path.getsize(tp); off = int(st.get("off") or 0)
    if off > size: off = 0                                   # 기록이 갈아끼워졌다
    if st.get("v") != 2: off = max(0, min(off, size - FIRST_WINDOW))
    if off == 0 and size > FIRST_WINDOW: off = size - FIRST_WINDOW   # 처음 보는 거대 기록은 끝 64MB 만(첫 압축 지연 상한)
    pins = st.get("pins") or []; seen = {p.get("x") for p in pins}
    asks = st.get("asks") or []; aseen = {a.get("n"): a.get("e", 0) for a in asks}
    with open(tp, "rb") as fh:
        if off:                                              # 줄 한가운데서 시작할 때만 그 조각을 버린다
            fh.seek(off - 1)
            if fh.read(1) != b"\n": fh.readline()
        else:
            fh.seek(0)
        for raw in fh:
            if b'"user"' not in raw and b'"queued_command"' not in raw: continue   # 빠른 거르기 — 띄어쓰기 모양(`"type": "user"`)에 기대지 않는다 · 도중 글도
            try:
                o = json.loads(raw)
                o = queued_user(o) or o
                t = human_text(o)
                if not t: continue
                s = t.strip(); ts = o.get("timestamp") if isinstance(o.get("timestamp"), str) else ""
                if len(s) > 12 and not ASK_AUTO.search(s) and not (len(s) <= 15 and ASK_SHORT.match(s)) and is_ask(s):
                    sm = SECRET.sub("‹가림›", s)
                    n, e = norm(SECRET.sub(" ", s))[:300], _epoch(ts)   # 대조용 글엔 비밀값 자리를 아예 뺀다(「가림」 글자가 인용과 안 맞던 것)
                    if n and not (n in aseen and abs(e - aseen[n]) < 1800):   # 같은 글 30분 안 두 번(도중 글 + user 기록)은 하나
                        aseen[n] = e
                        x = sm if len(sm) <= ASK_SNIP else sm[:ASK_SNIP - 40] + " … " + sm[-36:]
                        asks.append({"t": kst(ts), "e": e, "x": x.replace("\n", " ⏎ "), "n": n})
                if not MARK.search(t): continue
                for x in snippets(t):
                    if x in seen: continue
                    seen.add(x); pins.append({"t": kst(ts), "x": x})
            except Exception:
                continue
    st = {"v": 2, "off": size, "pins": pins[-MAXPINS:], "asks": asks[-MAXASKS:], "at": int(time.time())}
    tmp = f + ".tmp%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as w: json.dump(st, w, ensure_ascii=False)
    os.replace(tmp, f)


def show(d, limit):
    f = sfile(d.get("session_id"))
    try: pins = json.load(open(f, encoding="utf-8")).get("pins") or []
    except Exception: return
    if not pins: return
    head = "--- 📌 압축 전 사용자 말씀 원문(금지·제한 · 최신순 · 자동 추출 — 질문이 섞일 수 있고, 뒤에 바뀐 말씀이 있으면 최신이 우선) ---"
    lines, used = [], len(head)
    for p in reversed(pins):
        l = "- [%s] 「%s」" % (p.get("t") or "?", p.get("x", ""))
        if used + len(l) + 1 > limit: break
        lines.append(l); used += len(l) + 1
    if lines: sys.stdout.write(head + "\n" + "\n".join(lines) + "\n")


def show_asks(d, docs, limit, now=None):
    """🧾 압축 전 지시 중 문서(상태 파일 · 이력 · ROADMAP)에 안 보이는 것 — 최신순 · 최대 5개 · limit 글자. 문서를 하나도 못 읽으면 아무것도 안 낸다(판정 불가 · 늘 같은 경고를 내지 않게)."""
    f = sfile(d.get("session_id"))
    try: asks = json.load(open(f, encoding="utf-8")).get("asks") or []
    except Exception: return
    text = ""
    for p in docs:   # 폴더면 최신 .md 3개(프로젝트 셀의 <레포>-archive/YYYY-MM-DD.md · kkc-checkpoint 2-1) · 파일마다 끝 300KB(이력은 끝에 붙는다 · 훅 지연 상한)
        try: fs = sorted((os.path.join(p, x) for x in os.listdir(p) if x.endswith(".md")), key=os.path.getmtime)[-3:] if os.path.isdir(p) else [p]
        except Exception: fs = []
        for f in fs:
            try:
                with open(f, "rb") as fh:
                    sz = os.fstat(fh.fileno()).st_size
                    if sz > 300 * 1024: fh.seek(sz - 300 * 1024)
                    text += fh.read().decode("utf-8", "replace") + "\n"
            except Exception: pass
    if not text.strip(): return
    doc = norm(text); now = now or time.time()
    miss = [a for a in asks if now - int(a.get("e") or 0) < ASK_HOURS * 3600 and not covered(a.get("n") or norm(a.get("x")), doc)]
    if not miss: return
    head = "--- 🧾 압축 전 사용자 지시 중 상태 파일 · 이력 · ROADMAP 에 안 보이는 것(최신순 · %d시간 · 자동 대조 — 끝났으면 상태 파일에 한 줄, 아니면 이어서) ---" % ASK_HOURS
    lines, used = [], len(head)
    for a in reversed(miss[-5:]):
        l = "- [%s] 「%s」" % (a.get("t") or "?", a.get("x", ""))
        if used + len(l) + 1 > limit: break
        lines.append(l); used += len(l) + 1
    if lines: sys.stdout.write(head + "\n" + "\n".join(lines) + "\n")


if __name__ == "__main__":
    try:
        cmd = sys.argv[1] if len(sys.argv) > 1 else ""
        d = hook_in()
        if cmd == "extract": extract(d)
        elif cmd == "show": show(d, int(os.environ.get("KKC_PINS_MAX", "1200")))
        elif cmd == "asks": show_asks(d, sys.argv[2:], int(os.environ.get("KKC_ASKS_MAX", "600")))
    except Exception:
        pass
    sys.exit(0)
