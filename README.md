<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.png">
    <img src="docs/assets/wordmark-light.png" alt="KKC CODE" width="340">
  </picture>
</p>

<p align="center"><b>맥에서 Claude Code 에 여러 일을 맡기고, 폰으로는 내 답이 필요한 일만 골라 답하세요.</b></p>
<p align="center">KKC CODE 는 내 맥에서 돌리는 Claude Code 용 웹 화면입니다. 여러 대화를 한눈에 보고, 밖에서도 질문에 답하고,<br>
긴 작업은 작업 메모를 남겨 대화가 압축 · 재시작돼도 이어 가기 쉽게 합니다.</p>

<p align="center">
  <a href="#빠른-시작">설치하기</a> · <a href="#claude-앱의-원격-기능과-무엇이-다른가">공식 앱과 차이</a> · <a href="#어떻게-쓰나">어떻게 쓰나</a> · <a href="#막힐-때">막힐 때</a> · <a href="#보안과-데이터">보안</a>
  <br><b>한국어</b> · <a href="README.en.md">English</a>
</p>

<p align="center">
  <img src="docs/assets/demo-phone.webp" alt="폰: 답을 기다리는 셀을 골라 선택지로 바로 답하는 장면" width="300"><br>
  <sub>폰에서: 답을 기다리는 셀만 골라 선택지로 바로 답합니다(화면 속 셀 · 대화는 예시)</sub>
</p>

> KKC CODE 전용 계정이나 따로 빌릴 서버가 필요 없습니다. 내 맥에 설치하고, 쓰던 Claude Code 로그인 그대로 씁니다. MIT.

## 이런 분께

- 한참 작업하다 **한도에 걸려 일이 멈추는 게** 답답했던 분: 다른 계정이나 Codex 로 이어 가고, 모든 계정의 사용량을 한눈에 봅니다
- 여러 일을 맡겨 놓고, **어느 대화가 내 답을 기다리는지** 하나씩 열어 확인하던 분
- 외출 중에도 Claude Code 의 질문에 **폰으로 답해** 일을 멈추지 않게 하고 싶은 분
- 며칠씩 이어지는 작업을 **매번 처음부터 다시 설명**하기 번거로운 분

## Claude 앱의 원격 기능과 무엇이 다른가

Claude 앱 · claude.ai/code 의 원격 기능(Remote Control)도 내 맥의 Claude Code 를 폰에서 이어 쓰게 해 줍니다. 차이는 아래와 같습니다(2026-12-16 [공식 문서](https://code.claude.com/docs/en/remote-control) 기준).

| | KKC CODE | Claude 앱 원격 기능 |
|---|---|---|
| 여러 세션 | 셀 여러 개를 한 화면에. **답을 기다리는 셀만 모아** 봅니다 | 대화형 실행 하나에 원격 하나(여러 개는 서버 모드) |
| 한도에 걸리면 | **다른 계정이나 Codex 로 이어 가기**(셀마다 미리 정해 둠 · 대화는 그대로) · 모든 계정 사용량을 한눈에 | 한도가 풀리면 자동으로 이어 가기 · 추가 크레딧(같은 계정) |
| 대화 기록 | 내 맥에 남습니다(폰 알림 · 브라우저에는 일부가 갑니다) | 연결된 동안 Anthropic 서버에 저장됩니다 |
| 쓸 수 있는 로그인 | Claude Code 가 도는 로그인이면 됩니다 | 구독(Pro · Max 등) 로그인만. API 키 · Bedrock · 게이트웨이는 안 됩니다 |
| 보는 화면 | 읽기 쉬운 대화 보기 + **진짜 터미널**(셸 · 다른 도구도 tmux 창이면) | Claude Code 대화 |
| 긴 작업 | 압축 · 재시작 뒤 작업 메모를 다시 읽어 줍니다 | Claude Code 기본 압축 요약 |
| 파일 · 사진 | 대화에 나온 맥의 사진 · 영상 · 파일을 폰에서 바로 열기 · 폰 사진 붙이기 | 폰의 사진 · 파일 보내기 |
| 준비 | 내 맥에 설치 · 폰은 Tailscale | 설치 없이 Claude 앱 · 브라우저 |
| 밖에서 접속 | 내 Tailscale 네트워크 안에서만 | 어디서나(Anthropic 서버를 거침) |

설치 없이 가볍게 이어 쓰려면 공식 원격 기능이, 여러 셀을 동시에 굴리며 기록을 내 맥에 두려면 KKC CODE 가 맞습니다.

## 어떻게 쓰나

KKC CODE 에서는 Claude Code 에 일을 맡기는 작업창 하나를 **셀**이라고 부릅니다.

1. **첫 일을 맡깁니다.** 설치하면 첫 셀이 이미 열려 있습니다. 입력칸에 할 일을 적어 보세요.
2. **다른 일도 맡깁니다.** 「＋ 새 셀」에서 최근 작업한 프로젝트나 홈 폴더를 고르면 그 폴더에서 Claude Code 가 뜹니다.
3. **폰으로 답합니다.** 셀 목록의 「답 필요」에 뜬 셀을 누르고, 선택지를 누르거나 글을 적어 답합니다.
4. **맥에서 이어 봅니다.** 같은 셀을 열면 폰에서 보낸 답과 그 뒤 진행이 보입니다. 위의 「터미널」을 누르면 진짜 터미널로 바뀝니다.

일이 끝나면 중간 과정은 한 줄로 접히고 결론부터 보입니다. 답이 어려우면 「쉽게 다시」를 누르세요. 같은 내용을 쉬운 말로 다시 설명합니다.

| 폰 · 셀 목록 | 폰 · 선택지에 답하기 | 데스크톱 · 셀 목록 · 대화 · 셀 정보 |
|---|---|---|
| <img src="docs/assets/phone-list.png" width="220" alt="셀 목록: 답 필요 · 작업 중 · 쉬는 중"> | <img src="docs/assets/phone-chat.png" width="220" alt="대화 아래 선택지 카드"> | <img src="docs/assets/desktop.png" width="420" alt="데스크톱: 왼쪽 셀 목록, 가운데 대화, 오른쪽 셀 정보(모델 · 계정 · 대화 양 · 방금 한 일)"> |

<p align="center">
  <img src="docs/assets/demo-desktop.webp" alt="데스크톱: 왼쪽 목록에서 답을 기다리는 셀을 눌러 선택지로 답하고 일이 이어지는 장면" width="720"><br>
  <sub>맥에서: 왼쪽 「답 필요」의 셀 → 선택지 → 바로 이어집니다(화면 속 셀 · 대화는 예시)</sub>
</p>

### 긴 작업은 어떻게 이어 가나

대화가 길어지면 Claude Code 는 앞부분을 짧게 요약합니다(**대화 압축**). 이때 끝낸 일이나 다음 할 일이 빠지기 쉽습니다.

- KKC CODE 는 Claude Code 가 작업 폴더에 **작업 메모**(`WORK_STATUS.md`: 한 일 · 다음 할 일 · 하지 말 것)를 남기도록 안내합니다.
- 대화가 압축되거나 다시 시작되면, 그 메모와 git 상태를 대화에 다시 넣어 줍니다(자동).
- 중요한 작업을 멈출 때는 이렇게 부탁해 보세요: 「여기까지 한 일과 다음에 할 일을 작업 메모에 남겨 줘」

<details><summary>함께 깔리는 것 자세히 보기</summary>

| 들어 있는 것 | 하는 일 | 언제 |
|---|---|---|
| 헌장(`~/.kkc-code/CLAUDE.md`) | 모든 셀이 따르는 일하는 규칙(작업 메모 쓰기 · 확인한 뒤에만 「고쳤다」) | 늘 |
| 시작 · 압축 브리핑 훅 | 압축 · 새로 시작 직후 작업 메모와 git 상태를 대화에 넣기 | 자동 |
| 압축 직전 흔적 훅 | git 상태 · 최근 고친 파일을 남기기 | 자동 |
| `kkc-checkpoint` · `kkc-reflect` 스킬 | 「한 것 · 다음 할 것」 저장 · 일을 마칠 때 교훈 정리 | 부탁할 때 |
| 기본 규칙집(`~/.kkc-code/RULEBOOK.md`) | 실제로 겪은 셸 · 도구 함정과 피하는 법 · 새 교훈은 승인 뒤 더함 | 늘 |
| 셀 사이 글 | 다른 셀에 작업 결과나 다음 할 일을 메시지로 전달 | 부탁할 때 |
| 가드 훅 | 일부 위험한 명령과 민감한 설정 파일 수정을 막기 | 자동 |
</details>

## 빠른 시작

**먼저 어디서 쓸지 정하세요.**

| | 맥에서만 | 폰에서도 |
|---|---|---|
| 설치하는 곳 | 내 맥 | 내 맥 |
| [Tailscale](https://tailscale.com) | 필요 없음 | 맥과 폰에 깔고 같은 계정으로 연결 |
| 접속 주소 | `http://localhost:9090` | 설치가 알려 주는 `https://<내 맥 이름>.ts.net:9443` |
| 밖에서 쓰기 · 폰 알림 | — | 맥이 켜져 있으면 됩니다 · 알림은 따로 켬 |

필요한 것: macOS · [Homebrew](https://brew.sh) · Git · [Claude Code](https://docs.claude.com/claude-code). 이 맥에 로그인한 상태에서 「터미널」 앱을 열고 한 줄씩 실행하세요.

```bash
brew install python@3.12 tmux ttyd node
git clone https://github.com/KKC-Labs/kkc-code.git
cd kkc-code && ./install.sh
```

설치 중에 묻는 것: 폰 주소를 켤지(Tailscale 이 있을 때) · 이미 있는 `~/.claude/CLAUDE.md` 에 KKC CODE 규칙을 부르는 한 줄을 더할지 · 미리보기용 폴더 접근 허락(맥 화면에 창이 뜹니다). 바꾸는 설정은 먼저 백업합니다.

### 처음 열기

1. 설치가 끝나면 맨 아래에 나온 **일회용 등록 주소**(`…/#reg=…`)를 브라우저에서 엽니다. 15분 동안만 쓸 수 있고, 다른 사람에게 보내지 마세요.
2. 「패스키 등록」을 누르고 지문 · 얼굴로 등록합니다. 다음부터는 `#reg=` 없는 보통 주소로 엽니다.
3. 첫 셀에서 Claude Code 로그인을 마칩니다. 「아직 대화가 없어요」가 보이면 위의 「터미널」을 눌러 처음 설정을 끝내세요.
4. **폰에서도 쓰면**: 폰에서 `https://<내 맥 이름>.ts.net:9443` 을 열어 패스키로 잠금을 풀고 홈 화면에 추가합니다. 알림은 「설정 → 화면·알림 → 이 기기 알림 켜기」로 켭니다.

해 보기: 첫 셀에 「할 일 앱 이름을 두 개 추천하고, 어느 쪽이 좋은지 나에게 물어봐」라고 적고, 폰의 「답 필요」에서 답해 보세요.

- **업데이트**: 받은 `kkc-code` 폴더에서 `git pull && ./install.sh`(설정 · 기록 · 패스키 · 포트는 그대로 · 안 고친 규칙집 · 스킬은 새 판으로 바뀌고, 고쳐 쓰던 것은 새 판을 `.new` 로 둠)
- **설치 해제**: `./install.sh --uninstall`(서비스를 내리고 앱 파일을 옆으로 옮깁니다 · 더한 계정 · 붙인 파일 · 패스키 · 기록 · 도는 셀은 제자리에 남습니다)

## 막힐 때

| 증상 | 할 일 |
|---|---|
| 필요한 프로그램이 없다고 나옴 | 설치가 알려 준 `brew install …` 을 실행하고 다시 설치 |
| 포트를 다른 프로그램이 쓴다고 나옴 | `KKC_PORT=9091 ./install.sh` |
| 화면이 안 열림 | 설치 결과의 「허브 응답」을 보고 `~/Library/Logs/kkc-code/webhub.log` 확인 |
| 등록 주소가 만료됨 | 맥 터미널에서 `python3 ~/.kkc-code/reg-open.py` |
| 폰 주소가 안 나옴 · 나중에 폰을 더하고 싶음 | Tailscale 연결 · 관리 화면의 HTTPS 인증서 켜기를 확인하고 `./install.sh --readdress`. 주소가 바뀌면 설치 화면에 나온 새 등록 주소로 패스키를 다시 등록합니다(옛 패스키는 옆으로 옮겨 둡니다) |
| 폰 알림이 안 옴 | 「설정 → 화면·알림 → 이 기기 알림」 · 폰의 알림 권한 · 방해 금지 확인 |
| 파일 미리보기가 안 됨 | 맥 앞에서 「설정 → 미리보기 폴더 허락 → 다시 받기」. 다른 폴더의 파일은 대화 속 경로를 누르면 그 폴더를 등록할지 묻습니다 |

## 보안과 데이터

- 허브는 이 맥 안(루프백 주소)에서만 듣습니다. 폰 연결은 내 Tailscale 네트워크 안에서만 열립니다.
- 로그인은 패스키뿐입니다. 첫 등록은 설치 화면에 나온 일회용 주소로만 받습니다.
- 대화 기록 · 파일은 내 맥에 남습니다. KKC CODE 로 이용 통계를 보내지 않습니다. 다만 폰 알림에는 셀 이름과 마지막 답 일부가 실리고, 브라우저에는 쓰다 만 글 · 최근 보낸 글이 남습니다. Claude Code 자체의 통신은 Claude Code 설정을 따릅니다.
- 새 셀은 Claude Code 의 기본 권한 설정을 따릅니다. 승인이 필요한 요청은 허브에서 답합니다.
- 놓는 자리: `~/.kkc-code` · `~/Library/Application Support/kkc-code` · `~/Library/Logs/kkc-code` · `~/.claude/settings.json` 의 훅(있던 것은 그대로 두고 더하기만)

보안 문제는 공개 이슈 대신 [SECURITY.md](SECURITY.md) 의 방법으로 알려 주세요.

## 자주 묻는 것

<details><summary>윈도우 · 리눅스에서 되나요?</summary>

지금은 macOS 만 지원합니다(launchd · Keychain · macOS 권한 창에 맞춰 만들었습니다). 폰은 아이폰 · 안드로이드 모두 브라우저로 씁니다.
</details>

<details><summary>Codex 나 다른 도구도 되나요?</summary>

셀은 tmux 창이라 터미널로는 무엇이든 돌릴 수 있습니다. 대화 보기 · 답 필요 모음 · 알림은 Claude Code 기준입니다.
</details>

<details><summary>영어로 써도 되나요?</summary>

Claude Code 와는 어느 언어로든 일할 수 있습니다. 화면은 브라우저 언어를 따라 한국어 · 영어로 나옵니다(설정 → 언어 · Language 에서 바꿈). 압축 · 재시작 때 넣는 안내는 지금 한국어지만, 그 안내가 Claude 에게 사용자가 쓰는 언어로 답하라고 일러 둡니다. Claude Code 의 `/config` 에서 응답 언어를 정해 두면 더 확실합니다.
</details>

## 기여하기

버그 · 제안은 [이슈](https://github.com/KKC-Labs/kkc-code/issues)로, 고침은 Pull Request 로 보내 주세요. 처음이라면 설치하다 막힌 단계 · 어려운 화면 글 · 폰 브라우저별 화면 문제를 알려 주시는 것부터 큰 도움이 됩니다. 자세한 것은 [CONTRIBUTING.md](CONTRIBUTING.md).

## 라이선스

[MIT](LICENSE) · Copyright (c) 2026 KKC Labs · 함께 싣는 글꼴 · 라이브러리의 고지는 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)
