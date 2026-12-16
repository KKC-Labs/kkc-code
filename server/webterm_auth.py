# webterm-auth.py — WebAuthn (passkey) + signed-cookie helpers for the KKC CODE keysend gate.
# Pure stdlib + openssl shell-out for ES256 verify. Imported by webterm-keys.py.
import os, json, time, hmac, hashlib, base64, subprocess, struct, tempfile

# ---------- base64url ----------
def b64u_enc(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")
def b64u_dec(s):
    if isinstance(s, str): s = s.encode("ascii")
    pad = b"=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)

# ---------- minimal CBOR decoder (enough for attestationObject + COSE key) ----------
def _cbor(buf, i):
    b = buf[i]; mt = b >> 5; ai = b & 0x1f; i += 1
    def rdlen(ai, i):
        if ai < 24: return ai, i
        if ai == 24: return buf[i], i+1
        if ai == 25: return struct.unpack(">H", buf[i:i+2])[0], i+2
        if ai == 26: return struct.unpack(">I", buf[i:i+4])[0], i+4
        if ai == 27: return struct.unpack(">Q", buf[i:i+8])[0], i+8
        raise ValueError("cbor len")
    if mt == 0:  v, i = rdlen(ai, i); return v, i                       # uint
    if mt == 1:  v, i = rdlen(ai, i); return -1 - v, i                  # negint
    if mt == 2:  n, i = rdlen(ai, i); return buf[i:i+n], i+n            # bytes
    if mt == 3:  n, i = rdlen(ai, i); return buf[i:i+n].decode("utf-8","replace"), i+n  # text
    if mt == 4:                                                          # array
        n, i = rdlen(ai, i); out = []
        for _ in range(n): v, i = _cbor(buf, i); out.append(v)
        return out, i
    if mt == 5:                                                          # map
        n, i = rdlen(ai, i); out = {}
        for _ in range(n):
            k, i = _cbor(buf, i); v, i = _cbor(buf, i); out[k] = v
        return out, i
    if mt == 7:                                                          # simple/float
        if ai == 20: return False, i
        if ai == 21: return True, i
        if ai == 22: return None, i
        raise ValueError("cbor simple")
    raise ValueError("cbor mt %d" % mt)
def cbor_decode(buf):
    v, _ = _cbor(buf, 0); return v

# ---------- COSE EC2 P-256 pubkey -> PEM (SubjectPublicKeyInfo) ----------
_P256_SPKI_PREFIX = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
def cose_ec2_to_pem(cose):
    # cose is a dict (CBOR map). kty(1)=2 EC2, alg(3)=-7 ES256, crv(-1)=1 P-256, x(-2), y(-3)
    if cose.get(1) != 2 or cose.get(3) != -7 or cose.get(-1) != 1:
        raise ValueError("unsupported COSE key (need EC2/ES256/P-256)")
    x = cose.get(-2); y = cose.get(-3)
    if not (isinstance(x, (bytes, bytearray)) and isinstance(y, (bytes, bytearray)) and len(x) == 32 and len(y) == 32):
        raise ValueError("bad COSE x/y")
    der = _P256_SPKI_PREFIX + b"\x04" + bytes(x) + bytes(y)
    b64 = base64.b64encode(der).decode("ascii")
    lines = "\n".join(b64[i:i+64] for i in range(0, len(b64), 64))
    return "-----BEGIN PUBLIC KEY-----\n" + lines + "\n-----END PUBLIC KEY-----\n"

# ---------- authenticatorData parse ----------
def parse_auth_data(ad):
    if len(ad) < 37: raise ValueError("authData too short")
    rp_hash = ad[0:32]; flags = ad[32]; sign_count = struct.unpack(">I", ad[33:37])[0]
    res = {"rpIdHash": rp_hash, "flags": flags, "up": bool(flags & 1), "uv": bool(flags & 4),
           "at": bool(flags & 0x40), "signCount": sign_count, "credId": None, "cose": None}
    i = 37
    if flags & 0x40:  # attested credential data present
        i += 16  # aaguid
        cl = struct.unpack(">H", ad[i:i+2])[0]; i += 2
        res["credId"] = ad[i:i+cl]; i += cl
        cose, _ = _cbor(ad, i)  # remaining starts with the COSE key (CBOR)
        res["cose"] = cose
    return res

# ---------- ES256 verify via openssl ----------
def verify_es256(pubkey_pem, signed_data, der_sig):
    try:
        td = tempfile.mkdtemp(prefix="wauth_")
        pk = os.path.join(td, "k.pem"); sg = os.path.join(td, "s.der"); dt = os.path.join(td, "d.bin")
        open(pk, "w").write(pubkey_pem); open(sg, "wb").write(der_sig); open(dt, "wb").write(signed_data)
        r = subprocess.run(["openssl", "dgst", "-sha256", "-verify", pk, "-signature", sg, dt],
                           capture_output=True, timeout=6)
        ok = (r.returncode == 0 and b"Verified OK" in (r.stdout or b""))
        for f in (pk, sg, dt):
            try: os.unlink(f)
            except Exception: pass
        try: os.rmdir(td)
        except Exception: pass
        return ok
    except Exception:
        return False

# ---------- signed session cookie ----------
def cookie_make(secret, ttl=86400*7, sid=""):
    exp = int(time.time()) + ttl
    payload = b64u_enc((str(exp) + ("." + sid if sid else "")).encode())
    sig = b64u_enc(hmac.new(secret, payload.encode(), hashlib.sha256).digest())
    return payload + "." + sig
def cookie_parts(cookie):
    """쿠키 → (만료 시각, 세션 번호). 서명은 보지 않는다(cookie_valid 가 본다). 꼴이 아니면 (0, "")."""
    try:
        raw = b64u_dec(cookie.rsplit(".", 1)[0]).decode()
        exp, _, sid = raw.partition(".")
        return int(exp), sid
    except Exception:
        return 0, ""
def cookie_valid(secret, cookie):
    try:
        if not cookie or "." not in cookie: return False
        payload, sig = cookie.rsplit(".", 1)
        good = b64u_enc(hmac.new(secret, payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good): return False
        exp = int(b64u_dec(payload).decode().partition(".")[0])
        return time.time() < exp
    except Exception:
        return False

# ---------- cross-machine token (HMAC shared secret) ----------
def xtoken_make(xsecret, ttl=120):
    exp = int(time.time()) + ttl
    p = b64u_enc(str(exp).encode())
    s = b64u_enc(hmac.new(xsecret, p.encode(), hashlib.sha256).digest())
    return p + "." + s
def xtoken_valid(xsecret, tok):
    return cookie_valid(xsecret, tok)  # same structure

# ---------- clientDataJSON validation ----------
def check_client_data(cdj_bytes, expect_type, expect_challenge_b64u, allowed_origins):
    try:
        d = json.loads(cdj_bytes.decode("utf-8"))
        if d.get("type") != expect_type: return False
        if d.get("challenge") != expect_challenge_b64u: return False
        if d.get("origin") not in allowed_origins: return False
        return True
    except Exception:
        return False

# ================= self-test =================
if __name__ == "__main__":
    import sys
    ok_all = True
    def chk(name, cond):
        global ok_all
        print(("PASS " if cond else "FAIL ") + name); ok_all = ok_all and cond

    # 1) cookie round-trip
    sec = os.urandom(32)
    c = cookie_make(sec, 100)
    chk("cookie valid", cookie_valid(sec, c))
    chk("cookie wrong-secret rejected", not cookie_valid(os.urandom(32), c))
    chk("cookie tamper rejected", not cookie_valid(sec, c[:-2] + ("AA" if not c.endswith("AA") else "BB")))
    chk("cookie expired rejected", not cookie_valid(sec, cookie_make(sec, -10)))
    c2 = cookie_make(sec, 100, "ab12cd34")
    chk("cookie with sid valid · sid 읽힘 · 옛 꼴은 sid 없음", cookie_valid(sec, c2) and cookie_parts(c2)[1] == "ab12cd34" and cookie_parts(c)[1] == "" and cookie_parts(c)[0] > 0)

    # 2) ES256 verify via openssl (gen key, sign, verify)
    td = tempfile.mkdtemp()
    priv = os.path.join(td, "priv.pem"); pub = os.path.join(td, "pub.pem")
    subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", priv], check=True, capture_output=True)
    subprocess.run(["openssl", "ec", "-in", priv, "-pubout", "-out", pub], check=True, capture_output=True)
    data = b"hello-webauthn-test-data"
    dfile = os.path.join(td, "d"); open(dfile, "wb").write(data)
    sigfile = os.path.join(td, "sig")
    subprocess.run(["openssl", "dgst", "-sha256", "-sign", priv, "-out", sigfile, dfile], check=True, capture_output=True)
    der_sig = open(sigfile, "rb").read()
    pub_pem = open(pub).read()
    chk("ES256 verify good", verify_es256(pub_pem, data, der_sig))
    chk("ES256 verify tampered-data rejected", not verify_es256(pub_pem, data + b"x", der_sig))
    chk("ES256 verify tampered-sig rejected", not verify_es256(pub_pem, data, der_sig[:-1] + bytes([der_sig[-1] ^ 1])))

    # 3) COSE EC2 -> PEM : extract x,y from the generated pub key, build COSE, derive PEM, verify it works
    # get raw point from pub.pem
    raw = subprocess.run(["openssl", "ec", "-pubin", "-in", pub, "-text", "-noout"], capture_output=True).stdout.decode()
    import re
    hexpart = re.search(r"pub:\s*([0-9a-f:\s]+)", raw)
    pts = bytes.fromhex(hexpart.group(1).replace(":", "").replace(" ", "").replace("\n", ""))
    chk("point is 65B uncompressed", len(pts) == 65 and pts[0] == 4)
    x = pts[1:33]; y = pts[33:65]
    cose = {1: 2, 3: -7, -1: 1, -2: x, -3: y}
    pem2 = cose_ec2_to_pem(cose)
    chk("COSE->PEM verifies same sig", verify_es256(pem2, data, der_sig))

    # 4) CBOR decode a crafted map {1:2, 3:-7, -1:1}
    cb = bytes([0xa3, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01])  # map(3): 1->2, 3->-7, -1->1
    dec = cbor_decode(cb)
    chk("CBOR map decode", dec == {1: 2, 3: -7, -1: 1})

    # 5) xtoken
    xs = os.urandom(32)
    chk("xtoken valid", xtoken_valid(xs, xtoken_make(xs, 100)))
    chk("xtoken wrong-secret rejected", not xtoken_valid(os.urandom(32), xtoken_make(xs, 100)))

    print("\nALL PASS" if ok_all else "\nSOME FAILED")
    sys.exit(0 if ok_all else 1)
