#!/usr/bin/env python3
"""도는 중인(또는 죽은) 워크플로의 journal.jsonl을 사람이 읽을 수 있게 착지시킨다.

왜: 리미트로 죽으면 에이전트의 추론은 회수 불가지만 **반환값은 journal에 남는다**.
    끝나기를 기다리다 한도가 끊기면 아무것도 못 건진다 — 도는 중에도 계속 건져 둔다.
사용: python3 wf-harvest-live.py <journal.jsonl> <out.md>
"""
import json, sys, os

src, out = sys.argv[1], sys.argv[2]
rows = []
started = 0
for line in open(src, encoding='utf-8', errors='replace'):
    try:
        o = json.loads(line)
    except Exception:
        continue
    if o.get('type') == 'started':
        started += 1
    elif o.get('type') == 'result':
        rows.append(o)

L = [f'# 워크플로 중간 회수 — 결과 {len(rows)}건 / 스폰 {started}건\n',
     f'> 원본: `{src}`  ·  도는 중에 뜬 스냅샷이라 최종본이 아닐 수 있다.\n']
for i, o in enumerate(rows, 1):
    key = str(o.get('key', ''))[:110]
    L.append(f'\n## {i}. `{key}`\n')
    r = o.get('result')
    if isinstance(r, (dict, list)):
        L.append('```json\n' + json.dumps(r, ensure_ascii=False, indent=1)[:12000] + '\n```\n')
    else:
        L.append('```\n' + str(r)[:12000] + '\n```\n')
tmp = out + '.tmp'
open(tmp, 'w', encoding='utf-8').write(''.join(L))
os.replace(tmp, out)   # 원자적 — 쓰는 도중에 읽혀도 반쪽 파일이 남지 않는다
print(f'회수 {len(rows)}건 / 스폰 {started}건 → {out} ({os.path.getsize(out)}B)')
