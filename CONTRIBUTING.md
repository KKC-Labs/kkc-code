# 기여하기 · Contributing

고맙습니다. 버그 알림 · 제안 · 고침 모두 받습니다.
Thanks! Bug reports, ideas and fixes are all welcome.

## 이슈 · Issues
- 버그: 무엇을 했고 · 무엇을 기대했고 · 무엇이 일어났는지, macOS · Claude Code 판(`claude --version`), `~/Library/Logs/kkc-code/webhub.log` 의 관련 줄을 적어 주세요.
- Bugs: what you did, what you expected, what happened, your macOS and Claude Code versions (`claude --version`), and related lines from `~/Library/Logs/kkc-code/webhub.log`.
- ⚠️ 기록 · 화면에 토큰 · 비밀번호 · 개인 경로가 있으면 지우고 올려 주세요. 보안 문제는 [SECURITY.md](SECURITY.md) 로.
- ⚠️ Remove tokens, passwords and personal paths from logs and screenshots. Security issues go through [SECURITY.md](SECURITY.md).

## Pull Request
1. 한 PR 에 한 가지 고침. 화면이 바뀌면 전 · 후 그림을 붙여 주세요.
   One change per PR. Attach before/after screenshots for UI changes.
2. 바꾼 곳에 맞는 시험을 돌려 주세요: `python3 -m py_compile` · `node --check` · `bash -n`, 그리고 설치 시험이 있으면 그것도.
   Run the checks that fit your change (`python3 -m py_compile`, `node --check`, `bash -n`) and the install test if relevant.
3. 화면 글은 짧고 분명하게(한국어 해요체 · 엠대시 없이).
   Keep UI text short and plain.

이 저장소는 관리자의 작업 저장소에서 내보낸 공개판입니다. 받은 고침은 관리자가 원래 저장소에 옮겨 반영하고, 다음 공개판에 함께 나갑니다.
This repository is exported from the maintainer's working repository. Accepted changes are ported there and ship in the next export.

## 라이선스 · License
기여한 코드는 [MIT](LICENSE) 로 배포됩니다. By contributing, you agree your code is released under the [MIT License](LICENSE).
