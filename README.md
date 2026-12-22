# Nookboard Core

작은 라즈베리파이 화면을 위한 플러그인 기반 대시보드입니다.

> 초기 단계입니다. Pi 화면(`/display`)과 관리 화면(`/admin`)이 있고, 플러그인 백엔드는 아직 없습니다.

## 실행

`core` 저장소를 받은 폴더에서:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/nookboard
```

Pi에서 <http://127.0.0.1:8080/display>를 엽니다. 처음에는 플러그인이 없으니 관리 화면의 스토어에서 설치하세요.

한글이 네모로 보이면 글꼴을 설치하세요.

```bash
sudo apt install fonts-noto-cjk
```

## Pi 화면에 자동으로 띄우기

Raspberry Pi OS 데스크톱(labwc)과 자동 로그인을 기준으로 합니다.

```bash
sudo apt install chromium fonts-noto-cjk wlr-randr grim
./deploy/install.sh
```

다음 로그인부터 서버와 전체 화면이 함께 시작됩니다. 데스크톱으로 나가려면 SSH에서 화면만 끕니다.

```bash
systemctl --user stop nookboard-kiosk
```

## 폰이나 PC에서 설정하기

처음 실행하면 Pi 화면에 QR 코드와 6자리 코드가 나옵니다. 폰으로 찍거나 `http://<Pi 주소>:8080/admin`에서
코드를 입력하면 그 기기가 등록됩니다. 이후에는 Pi 화면의 오른쪽 위 모서리를 두 번 터치하면
언제든지 QR 코드, 주소, 코드가 다시 나옵니다. 관리 화면에서도 기기를 추가할 수 있습니다.

관리 화면은 왼쪽 사이드바로 메뉴를 옮겨 다닙니다. 좁은 화면에서는 ☰ 버튼으로 엽니다.

- **미리보기**: 저장하기 전에 실제 위젯을 기기 화면 크기 그대로 봅니다. 밀어서 페이지를 넘길 수 있습니다.
  **실제 화면**을 누르면 지금 Pi 화면에 나오는 모습을 1초마다 가져옵니다. `grim`이 필요하고, 저장하지 않은 변경은 나오지 않습니다.
- **기기 화면**: 해상도, 화면 돌림, 확대를 바꿉니다. `wlr-randr`가 필요하고, 화면이 지원하는 해상도만 고를 수 있습니다.
- **스토어**: 플러그인을 찾아 설치하고 업데이트하고 제거합니다.
- **설치됨**: 플러그인을 끄거나 제거하고, 공통 설정을 바꾸고, ZIP으로 직접 추가합니다.

Pi 화면을 쓸 수 없으면 서버가 실행 중일 때 SSH에서 코드를 띄웁니다.

```bash
.venv/bin/nookboard pair
```

설정은 `~/.config/nookboard/`에 저장됩니다. `config.json.bak`은 직전 설정, `devices.json`은 등록된 기기입니다.
설치한 플러그인은 `~/.local/share/nookboard/plugins/`에 들어갑니다.

## 스토어

스토어는 공개 저장소 [nookboard/plugins](https://github.com/nookboard/plugins)의 `main` 브랜치를 그대로 읽습니다.
최상위 폴더 하나가 플러그인 하나이고, 따로 관리하는 목록 파일은 없습니다. 새 폴더를 `main`에 합치면 스토어에 나타나고,
`manifest.json`의 `version`을 올리면 업데이트로 표시됩니다. 목록은 10분 동안 재사용하며 새로고침 버튼으로 바로 갱신합니다.

다른 저장소를 쓰려면 ZIP 주소를 넘깁니다. 로그인이 필요한 비공개 저장소는 지원하지 않습니다.

```bash
.venv/bin/nookboard --store https://codeload.github.com/<소유자>/<저장소>/zip/refs/heads/main
```

플러그인을 개발할 때는 `--plugins ../plugins`로 폴더를 직접 불러옵니다. 이 폴더의 플러그인은 관리 화면에서 업데이트하거나 제거할 수 없습니다.

## 보안

- 사설 IP에서 온 요청만 받고, 등록된 기기만 설정을 바꿀 수 있습니다.
- 코드는 5분 동안 한 번만 쓸 수 있고, 5번 틀리면 닫힙니다.
- 미리보기의 플러그인 코드는 격리된 프레임에서 실행되어 관리 API를 쓸 수 없습니다. Pi 화면에서는 격리되지 않습니다.
- 등록된 기기는 **실제 화면**으로 Pi 화면에 뜬 것을 모두 볼 수 있습니다. 키오스크 위에 뜬 다른 창도 포함됩니다.
- 통신은 암호화되지 않은 HTTP입니다. 신뢰하는 내부망에서만 쓰고 포트포워딩하지 마세요.
- Pi 자신의 요청은 화면으로 간주합니다. 같은 Pi에서 리버스 프록시를 앞에 두지 마세요.

## 테스트

```bash
.venv/bin/pytest
```

## 다음 단계

1. 플러그인 백엔드: 별도 프로세스, 상태 구독, 명령 전송, 비밀값 보관
2. Home Assistant 플러그인

플러그인 작성법은 [docs/plugin-api.md](docs/plugin-api.md)를 참고하세요.
