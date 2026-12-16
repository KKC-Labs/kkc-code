#!/usr/bin/env python3
"""detach-run.py <cmd...> — macOS에 setsid가 없어서 이중 fork로 진짜 분리한다.
   부모(claude)가 respawn-pane -k로 죽어도 프로세스 그룹이 달라 함께 죽지 않는다."""
import os, sys
if len(sys.argv) < 2: sys.exit("usage: detach-run.py <cmd> [args...]")
log = os.path.expanduser("~/.kkc-code/detached.log")
if os.fork() > 0: sys.exit(0)          # 1차 부모 종료
os.setsid()                            # 새 세션 리더 → 제어터미널 분리
if os.fork() > 0: os._exit(0)          # 2차 부모 종료(세션 리더 포기 → 터미널 재획득 불가)
fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
os.dup2(fd, 1); os.dup2(fd, 2)
os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
os.execvp(sys.argv[1], sys.argv[1:])
