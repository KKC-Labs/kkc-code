#!/usr/bin/env python3
""
import json, os, shutil, sys

MAX_ENTRIES = 20000


def do_list(d, out):
    items = []
    for n in os.listdir(d):
        if n.startswith("."):
            continue
        p = os.path.join(d, n)
        try:
            isd = os.path.isdir(p)
            if not isd and not os.path.isfile(p):
                continue                      # 소켓·FIFO 등은 제외
            st = os.stat(p)
        except Exception:
            continue
        # 폴더도 내보낸다 — 예전엔 isfile()로 걸러 폴더가 아예 안 보였다(하위 폴더 진입 불가의 원인)
        items.append({"name": n, "size": 0 if isd else st.st_size,
                      "mtime": int(st.st_mtime), "dir": bool(isd)})
    items.sort(key=lambda x: (not x["dir"], -x["mtime"]))   # 폴더 먼저, 그 안에서 최신순
    with open(out + ".part", "w", encoding="utf-8") as f:
        json.dump(items[:MAX_ENTRIES], f, ensure_ascii=False)
    os.replace(out + ".part", out)


def _meta(src, out):
    st = os.stat(src)
    with open(out + ".meta", "w", encoding="utf-8") as f:
        json.dump({"size": st.st_size, "mtime": int(st.st_mtime)}, f)


def _clone(src, dst):
    """APFS clonefile(2) — 같은 볼륨이면 크기와 상관없이 즉시 끝나고 디스크를 더 쓰지 않는다(바뀐 블록만 따로 쓴다).
    다른 볼륨(외장 드라이브)이면 실패하므로 호출측이 복사로 넘어간다."""
    try:
        import ctypes, ctypes.util
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        fn = libc.clonefile
        fn.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
        fn.restype = ctypes.c_int
        return fn(os.fsencode(src), os.fsencode(dst), 0) == 0
    except Exception:
        return False


def do_copy(src, out):
    if not _clone(src, out + ".part"):
        shutil.copyfile(src, out + ".part")
    _meta(src, out)
    os.replace(out + ".part", out)


def do_stat(src, out):
    """원본 크기·시각만(캐시 열쇠용) — 빈 <out> + meta."""
    open(out + ".part", "wb").close()
    _meta(src, out)
    os.replace(out + ".part", out)


def _ffbin(name):
    # tmux run-shell·launchd 의 PATH 는 믿지 않는다(비대화형 PATH 함정) — 절대경로로 찾는다
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise OSError("%s 없음" % name)


def do_poster(src, out):
    """🎬영상 첫 화면(1초 지점, 짧으면 0초) → JPEG(가로 최대 640). 영상은 받지 않고 이것만 대화에 그린다(폰 데이터)."""
    import subprocess
    for ss in ("1", "0"):
        try:
            os.remove(out + ".part")
        except Exception:
            pass
        subprocess.run([_ffbin("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-ss", ss, "-protocol_whitelist", "file", "-i", src,
                        "-frames:v", "1", "-vf", "scale='min(640,iw)':-2", "-q:v", "5", "-f", "image2", "-c:v", "mjpeg",
                        out + ".part"], capture_output=True, timeout=40)
        if os.path.exists(out + ".part") and os.path.getsize(out + ".part") > 0:
            break
    else:
        raise OSError("첫 화면을 못 뽑았다")
    _meta(src, out)
    os.replace(out + ".part", out)


def do_probe(src, out):
    ""
    import subprocess
    r = subprocess.run([_ffbin("ffprobe"), "-v", "error", "-protocol_whitelist", "file", "-show_entries",
                        "format=duration,bit_rate,size:stream=codec_type,codec_name,width,height:stream_disposition=attached_pic",
                        "-of", "json", src], capture_output=True, text=True, timeout=30)
    d = json.loads(r.stdout or "{}")
    info = {}
    fm = d.get("format") or {}
    try:
        info["dur"] = round(float(fm.get("duration") or 0), 2)
    except Exception:
        info["dur"] = 0
    try:
        info["size"] = int(fm.get("size") or 0)
    except Exception:
        info["size"] = 0
    try:
        info["br"] = int(fm.get("bit_rate") or 0)
    except Exception:   # "N/A" 처럼 숫자가 아니면
        info["br"] = 0
    if not info["br"] and info["dur"]:   # 비트레이트가 비어 있는 형식도 있다 — 크기·길이로 셈한다
        info["br"] = int(info["size"] * 8 / info["dur"])
    for s in d.get("streams") or []:
        t = s.get("codec_type")
        if t == "video" and "v" not in info and not (s.get("disposition") or {}).get("attached_pic"):   # 음악 파일의 앨범 표지는 영상이 아니다
            info["v"] = s.get("codec_name") or ""
            info["w"] = s.get("width") or 0
            info["h"] = s.get("height") or 0
        elif t == "audio" and "a" not in info:
            info["a"] = s.get("codec_name") or ""
    with open(out + ".part", "w", encoding="utf-8") as f:
        json.dump(info, f)
    _meta(src, out)
    os.replace(out + ".part", out)


def do_preview(src, out):
    """🎞ProRes·DNxHD 등 → 720p H.264 미리보기. 맥 하드웨어 변환기(h264_videotoolbox)가 먼저, 안 되면 libx264.
    진행률은 <out>.prog(ffmpeg -progress) — 허브가 1초마다 읽어 화면에 %를 보인다. 끝나면(성공·실패 모두) 진행 파일을 지운다.
    ★meta 는 남기지 않는다(허브가 안 읽는다 — 캐시 폴더에 흔적만 쌓인다)."""
    import subprocess
    prog = out + ".prog"
    last = b""
    try:   # ★ffmpeg 찾기도 try 안에서 — 밖에서 실패하면 진행 파일이 남아 화면이 2분 동안 「만드는 중」에 멈춘다
        base = [_ffbin("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-protocol_whitelist", "file", "-i", src, "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", "scale=-2:'min(720,ih)',format=yuv420p", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                "-movflags", "+faststart", "-progress", prog, "-f", "mp4"]
        for venc in (["-c:v", "h264_videotoolbox", "-b:v", "2500k", "-allow_sw", "1"],
                     ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]):
            try:
                os.remove(out + ".part")
            except Exception:
                pass
            r = subprocess.run(base + venc + [out + ".part"], capture_output=True, timeout=4 * 3600)
            last = r.stderr or b""
            if r.returncode == 0 and os.path.exists(out + ".part") and os.path.getsize(out + ".part") > 0:
                break
        else:
            raise OSError("변환 실패: " + last[-160:].decode("utf-8", "replace"))
        os.replace(out + ".part", out)
    finally:
        try:
            os.remove(prog)
        except Exception:
            pass


def do_ql(src, out, px="1400"):
    """📄문서 첫 장 → PNG(맥 Quick Look). qlmanage 는 <이름>.png 를 폴더에 떨군다 — 임시 폴더에 받아 옮긴다."""
    import subprocess, tempfile, glob as _g
    d = tempfile.mkdtemp(prefix="wt-ql-")
    try:
        subprocess.run(["/usr/bin/qlmanage", "-t", "-s", str(int(px)), "-o", d, src], capture_output=True, timeout=45)
        fs = [f for f in _g.glob(os.path.join(d, "*.png")) if os.path.getsize(f) > 0]
        if not fs:
            raise OSError("미리보기를 못 만들었다")
        shutil.move(fs[0], out + ".part")
    finally:
        shutil.rmtree(d, True)
    _meta(src, out)
    os.replace(out + ".part", out)


def do_slice(src, out, start, n):
    with open(src, "rb") as f, open(out + ".part", "wb") as g:
        f.seek(max(0, start))
        left = max(0, n)
        while left > 0:
            b = f.read(min(1 << 20, left))
            if not b:
                break
            g.write(b)
            left -= len(b)
    _meta(src, out)
    os.replace(out + ".part", out)


def _materialize_on():
    ""
    try:
        import ctypes
        ctypes.CDLL("/usr/lib/libSystem.B.dylib").setiopolicy_np(3, 0, 2)   # VFS_MATERIALIZE_DATALESS_FILES · 프로세스 · 켬
    except Exception:
        pass


def main():
    if len(sys.argv) < 4:
        return 2
    op, a, out = sys.argv[1], sys.argv[2], sys.argv[3]
    _materialize_on()
    try:
        if op == "list":
            do_list(a, out)
        elif op == "copy":
            do_copy(a, out)
        elif op == "slice" and len(sys.argv) >= 6:
            do_slice(a, out, int(sys.argv[4]), int(sys.argv[5]))
        elif op in ("stat", "poster", "probe", "preview"):
            globals()["do_" + op](a, out)
        elif op == "ql":
            do_ql(a, out, sys.argv[4] if len(sys.argv) >= 5 else "1400")
        else:
            return 2
    except Exception as e:
        # 실패도 호출측이 알아야 하므로 사유를 남긴다(무음 실패가 이번 사고의 원인이었다)
        for p in (out + ".part", out + ".meta"):
            try: os.remove(p)
            except Exception: pass
        try:
            with open(out + ".err", "w", encoding="utf-8") as f:
                f.write("%s: %s" % (type(e).__name__, str(e)[:200]))
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
