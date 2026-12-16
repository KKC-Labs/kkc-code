"""🖼️ 웹 그림 주소 → 그림 바이트(허브에 브라우저 그림을 끌어 놓을 때).
크롬은 웹 페이지 그림을 끌면 파일이 아니라 주소만 넘긴다. 허브는 그 주소를 POST /img-fetch 로 보내고, 여기서 그림만 내려받아 돌려준다.
⛔ 서버가 남의 주소를 대신 여는 길이라 내부망을 못 건드리게 막는다(SSRF):
  · http · https 만 · 사용자 정보(user:pass@)가 든 주소 거절
  · 이름을 풀어 나온 IP 가 모두 공인 주소여야 한다(루프백 · 사설 · 링크 로컬 · CGNAT 100.64/10 · 예약 · 멀티캐스트 거절,
    IPv6 안에 IPv4 를 품은 꼴은 품은 IPv4 로 다시 본다)
  · 푼 IP 에 직접 붙는다(이름 바꿔치기 막기) · https 는 원래 이름으로 인증서를 확인한다
  · 리디렉트는 3번까지 · 매번 같은 검사 · 크기 상한 · 전체 시간 상한 · 앞 바이트가 그림이 아니면 바로 끊는다
  · 주소의 질의(토큰이 들 수 있음)는 기록에 남기지 않는다
"""
import http.client, ipaddress, os, socket, ssl, threading, time, urllib.parse

_ALLOW = {x.strip() for x in (os.environ.get("WT_IMGFETCH_ALLOW") or "").split(",") if x.strip()}
_MAXB = int(os.environ.get("WT_IMGFETCH_MAX") or 30 * 1024 * 1024)
_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
# (확장자, 매직, content-type) — 서버 /paste-image 의 PASTE_TYPES 와 같은 넷
_MAGIC = (("png", (b"\x89PNG\r\n\x1a\n",), "image/png"), ("jpg", (b"\xff\xd8\xff",), "image/jpeg"), ("gif", (b"GIF87a", b"GIF89a"), "image/gif"))
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _ok_ip(ip):
    if ip in _ALLOW: return True
    try: a = ipaddress.ip_address(str(ip).split("%", 1)[0])
    except ValueError: return False
    if a.version == 6:
        inner = a.ipv4_mapped or a.sixtofour or (a.teredo[1] if a.teredo else None)
        if inner is None and a in _NAT64: inner = ipaddress.IPv4Address(int(a) & 0xFFFFFFFF)
        if inner is not None: a = inner
    return a.is_global and not (a.is_multicast or a.is_reserved or a.is_loopback or a.is_private or a.is_link_local or a.is_unspecified)


def _resolve(host, port):
    """이름 → IP 목록 · 하나라도 공인 주소가 아니면 None(섞인 답으로 내부를 노리는 것 막기)."""
    try: infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError): return None
    ips = []
    for fam, _, _, _, sa in infos:
        if sa[0] not in ips: ips.append(sa[0])
    if not ips or not all(_ok_ip(x) for x in ips): return None
    return ips


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout); self._ip = ip
    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, ip, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context()); self._ip = ip
    def connect(self):
        s = self._raw = socket.create_connection((self._ip, self.port), self.timeout)   # _raw: 감시 타이머가 TLS 악수 도중에도 끊을 수 있게
        try: self.sock = self._context.wrap_socket(s, server_hostname=self.host)   # 인증서는 원래 이름으로 확인
        except Exception:
            s.close(); raise


def _cut(c):
    ""
    c._cut = True
    for sk in (getattr(c, "sock", None), getattr(c, "_raw", None)):
        try:
            if sk is not None: sk.shutdown(socket.SHUT_RDWR)
        except OSError: pass


def _kind(head):
    for ext, mags, ct in _MAGIC:
        if any(head.startswith(m) for m in mags): return ext, ct
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP": return "webp", "image/webp"
    return None


def _name(path, ext):
    b = os.path.basename(urllib.parse.unquote(path or ""))[:80]
    s = "".join(c if (c.isalnum() or c in "._-") else "_" for c in b).lstrip(".")
    if not s: s = "web-image"
    if not s.lower().endswith("." + ext): s += "." + ext
    return s


def _img_fetch(url, maxb=None, timeout=10.0, hops=3, total=25.0):
    """→ (http 코드, 바이트 또는 None, content-type, 이름, 거절 사유). 200 만 바이트가 있다.
    사유: bad · scheme · addr(내부 주소 · 못 푼 이름) · redirect · status N · big · notimage · net · slow · hops"""
    maxb = maxb or _MAXB
    end = time.monotonic() + total
    for _ in range(hops + 1):
        if not isinstance(url, str) or not url or len(url) > 4000: return 400, None, "", "", "bad"
        try:
            p = urllib.parse.urlsplit(url)
            port = p.port or (443 if p.scheme == "https" else 80)
        except ValueError: return 400, None, "", "", "bad"
        if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password: return 400, None, "", "", "scheme"
        ips = _resolve(p.hostname, port)
        if not ips: return 403, None, "", "", "addr"
        left = end - time.monotonic()
        if left <= 0: return 502, None, "", "", "slow"
        C = _PinnedHTTPS if p.scheme == "https" else _PinnedHTTP
        c = C(p.hostname, port, ips[0], min(timeout, left))
        dog = threading.Timer(left, _cut, (c,)); dog.daemon = True; dog.start()
        try:
            path = (p.path or "/") + (("?" + p.query) if p.query else "")
            c.request("GET", path, headers={"User-Agent": _UA, "Accept": "image/avif,image/webp,image/png,image/jpeg,image/*;q=0.8", "Accept-Encoding": "identity"})
            r = c.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                loc = r.getheader("Location") or ""
                if not loc: return 502, None, "", "", "redirect"
                url = urllib.parse.urljoin(url, loc.strip())
                continue
            if r.status != 200: return 502, None, "", "", "status %d" % r.status
            cl = r.getheader("Content-Length") or ""
            if cl.isdigit() and int(cl) > maxb: return 413, None, "", "", "big"
            buf = bytearray()
            while len(buf) <= maxb:
                if time.monotonic() > end: return 502, None, "", "", "slow"
                chunk = r.read1(min(65536, maxb + 1 - len(buf)))
                if not chunk: break
                buf += chunk
                if len(buf) >= 16 and len(buf) - len(chunk) < 16 and not _kind(bytes(buf[:16])):
                    return 415, None, "", "", "notimage"   # 앞 16바이트가 그림이 아니면 더 읽지 않는다
            if len(buf) > maxb: return 413, None, "", "", "big"
            k = _kind(bytes(buf[:16]))
            if not k: return 415, None, "", "", "notimage"
            return 200, bytes(buf), k[1], _name(p.path, k[0]), ""
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
            return 502, None, "", "", "slow" if getattr(c, "_cut", False) else "net"
        finally:
            dog.cancel()
            try: c.close()
            except Exception: pass
    return 508, None, "", "", "hops"
