# Nookboard Core

작은 라즈베리파이 화면을 위한 플러그인 기반 대시보드입니다.

> 초기 단계입니다. Pi 화면과 관리 화면(`/admin`)이 있습니다. 플러그인은 화면을 보여 줄 수 있고, 터치에 반응하는 기능은 아직 없습니다.

## 설치

Raspberry Pi OS 데스크톱(labwc)과 자동 로그인을 기준으로 합니다.

```bash
sudo apt install gir1.2-gtk-4.0 python3-gi-cairo python3-venv woff2 wlr-randr grim bubblewrap
mkdir -p /tmp/nookboard
curl -fL https://github.com/nookboard/core/releases/latest/download/nookboard.tar.gz | tar xz -C /tmp/nookboard
(cd /tmp/nookboard && python3 -m nookboard.updater)
```

서버가 바로 시작되고, 다음 로그인부터 Pi 화면도 함께 시작됩니다. 처음에는 플러그인이 없으니 관리 화면의 스토어에서 설치하세요.

## 업데이트

```bash
cd ~/.local/share/nookboard/core/current
python3 -m nookboard.updater          # 최신 버전으로
python3 -m nookboard.updater --back   # 바로 전 버전으로
```

버전마다 `~/.local/share/nookboard/core/<버전>/`에 따로 설치하고 `current` 링크만 바꿉니다. 바로 전 버전 하나를 남겨 둡니다.
새 버전의 서버가 응답하지 않거나 Pi 화면이 뜨지 않으면 설정까지 이전 상태로 되돌립니다.
`--back`은 지금 설정을 유지하되, 이전 버전이 그 설정을 읽지 못하면 업데이트하기 전의 설정을 씁니다.
플러그인은 바꾸지 않습니다. 각 버전의 `config-before/`에는 비밀값을 포함한 설정이 복사되니 이 폴더도 공유하지 마세요.

## 개발 폴더에서 실행

`core` 저장소를 받은 폴더에서:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/nookboard
```

서버가 뜬 뒤 다른 터미널에서 `./deploy/native.sh`로 Pi 화면을 띄웁니다. 필요한 패키지는 [설치](#설치)에 있습니다.

로그인할 때 배포판 대신 개발 폴더를 실행하려면 `./deploy/install.sh`를 실행하고 다시 로그인합니다.
배포판으로 돌아가려면 `~/.local/share/nookboard/core/current/deploy/install.sh`를 실행합니다.

## Pi 화면

로그인하면 서버와 전체 화면이 함께 시작됩니다. 데스크톱으로 나가려면 SSH에서 화면만 끕니다.

```bash
systemctl --user stop nookboard-kiosk
```

화면은 GTK4로 그립니다. 처음 실행할 때 글꼴을 `~/.local/share/nookboard/fonts/`에 풀어 둡니다(52MB).

## 폰이나 PC에서 설정하기

처음 실행하면 Pi 화면에 QR 코드와 6자리 코드가 나옵니다. 폰으로 찍거나 `http://<Pi 주소>:8080/admin`에서
코드를 입력하면 그 기기가 등록됩니다. 이후에는 Pi 화면의 오른쪽 위 모서리를 두 번 터치하면
언제든지 QR 코드, 주소, 코드가 다시 나옵니다. 관리 화면에서도 기기를 추가할 수 있습니다.

## Pi 화면에서 기기 설정하기

Pi 화면의 왼쪽 위 모서리를 두 번 터치하면 기기 설정이 열립니다. 네트워크가 끊겨도 쓸 수 있고, 2분 동안 만지지 않으면 닫힙니다.

- **와이파이**: 주변 와이파이를 찾아 연결하고, 저장된 와이파이를 삭제합니다. 비밀번호는 화면 키보드로 입력합니다.
  연결에 실패하면 이전 와이파이로 돌아갑니다. 숨겨진 와이파이와 기업용(802.1X) 와이파이는 지원하지 않습니다.
- **앱 재시작**, **기기 재부팅**, **전원 끄기**: 전원을 끈 뒤 다시 켜려면 전원 케이블을 뽑았다가 꽂습니다.

NetworkManager(`nmcli`)가 필요합니다. 네트워크 변경, 재부팅, 전원 끄기는 자동 로그인된 데스크톱 세션의 권한을 쓰므로,
SSH에서 직접 실행한 서버에서는 거부될 수 있습니다.

## 관리 화면

관리 화면은 왼쪽 사이드바로 메뉴를 옮겨 다닙니다. 좁은 화면에서는 ☰ 버튼으로 엽니다.

- **페이지 구성**: 위쪽의 작은 그림에서 페이지를 고르면 그 페이지의 설정만 나옵니다. **+** 로 페이지를 추가하고,
  그림을 끌거나(폰에서는 길게 눌러서) ← → 버튼으로 순서를 바꿉니다. 한 페이지에 위젯을 나란히 놓을 수도 있습니다.
  미리보기는 저장하기 전 모습을 Pi가 기기 화면 크기로 그린 것이고 1초마다 갱신합니다.
- **기기 화면**: 해상도, 화면 돌림, 확대, **무한 스와이프**를 바꿉니다. `wlr-randr`가 필요하고, 화면이 지원하는 해상도만 고를 수 있습니다.
  **지금 Pi 화면 보기**를 켜면 실제 Pi 화면을 1초마다 가져옵니다. `grim`이 필요하고, 저장하지 않은 변경은 나오지 않습니다.
- **스토어**: 플러그인을 찾아 설치하고 업데이트합니다.
- **설치됨**: 플러그인을 끄거나 제거하고, 공통 설정과 비밀값을 바꾸고, 실행 상태를 보고, ZIP으로 직접 추가합니다.
  공통 설정과 비밀값은 페이지 구성에서도 바꿀 수 있습니다.
- **기기와 관리**: 등록된 기기를 추가하거나 해제하고, 이전 설정으로 되돌리거나 Nookboard를 다시 시작합니다.

Pi 화면을 쓸 수 없으면 서버가 실행 중일 때 SSH에서 코드를 띄웁니다.

```bash
cd ~/.local/share/nookboard/core/current
.venv/bin/python -m nookboard pair
```

설정은 `~/.config/nookboard/`에 저장됩니다. `config.json.bak`은 직전 설정, `devices.json`은 등록된 기기,
`secrets.json`은 플러그인의 비밀값,
`screen.token`은 Pi 화면이 서버에 자신을 증명하는 값입니다. 비밀값은 암호화되지 않으니 이 폴더를 공유하거나 공개된 곳에 백업하지 마세요.
설치한 플러그인은 `~/.local/share/nookboard/plugins/`에 들어갑니다.

## 스토어

스토어는 공개 저장소 [nookboard/plugins](https://github.com/nookboard/plugins)의 `main` 브랜치를 그대로 읽습니다.
최상위 폴더 하나가 플러그인 하나이고, 따로 관리하는 목록 파일은 없습니다. 새 폴더를 `main`에 합치면 스토어에 나타나고,
`manifest.json`의 `version`을 올리면 업데이트로 표시됩니다. 더 새 코어가 필요한 플러그인은 안내만 나오고 설치되지 않습니다. 목록은 10분 동안 재사용하며 새로고침 버튼으로 바로 갱신합니다.

다른 저장소를 쓰려면 ZIP 주소를 넘깁니다. 로그인이 필요한 비공개 저장소는 지원하지 않습니다.

```bash
.venv/bin/nookboard --store https://codeload.github.com/<소유자>/<저장소>/zip/refs/heads/main
```

플러그인을 개발할 때는 `--plugins ../plugins`로 폴더를 직접 불러옵니다. 이 폴더의 플러그인은 관리 화면에서 업데이트하거나 제거할 수 없습니다.

## 보안

- 사설 IP에서 온 요청만 받고, 등록된 기기만 설정을 바꿀 수 있습니다.
- 와이파이 변경, 재부팅, 전원 끄기는 Pi 화면에서만 할 수 있고, 등록된 기기와 플러그인은 쓸 수 없습니다.
- 코드는 5분 동안 한 번만 쓸 수 있고, 5번 틀리면 닫힙니다.
- 플러그인 코드는 브라우저나 Pi 화면 프로그램 안에서 실행되지 않습니다. 화면에 보여 줄 내용만 보내고, 코어가 검사합니다.
- 미리보기는 저장하지 않은 설정으로 플러그인을 잠시 하나 더 실행하며, 30초 동안 보지 않으면 끝냅니다.
- 등록된 기기는 **지금 Pi 화면 보기**로 Pi 화면에 뜬 것을 모두 볼 수 있습니다. 키오스크 위에 뜬 다른 창도 포함됩니다.
- 플러그인 백엔드는 홈 폴더를 볼 수 없게 격리되지만, 네트워크를 쓰는 백엔드는 인터넷과 내부망의 다른 기기에 연결할 수 있습니다. 신뢰하는 플러그인만 설치하세요.
- 통신은 암호화되지 않은 HTTP입니다. 비밀값을 입력할 때도 마찬가지입니다. 신뢰하는 내부망에서만 쓰고 포트포워딩하지 마세요.
- 같은 Pi에서 온 요청도 `screen.token`의 값을 보내야 화면으로 인정합니다. 같은 Pi에서 리버스 프록시를 앞에 두지 마세요.

## 테스트

```bash
.venv/bin/pytest
```

## 배포

1. `nookboard/__init__.py`의 버전을 올립니다. 의존성이 바뀌었으면 `requirements.txt`를, 필요한 apt 패키지가 바뀌었으면 `deploy/packages.txt`를 고칩니다.
2. 테스트를 통과한 커밋을 `main`에 올립니다.
3. `./deploy/release.py "바뀐 내용"`을 실행하면 `dist/`에 파일을 만들고, GitHub에 올리는 명령을 보여 줍니다.

`python -m nookboard check`와 `/api/device/health`는 다른 버전의 업데이터도 쓰므로 동작을 바꾸지 마세요.

## 다음 단계

1. Home Assistant 플러그인
2. 플러그인 백엔드로 명령 전송

코어의 버전은 `nookboard/__init__.py`에 있습니다. 플러그인이 쓸 수 있는 기능을 추가하면 올리세요.

플러그인 작성법은 [docs/plugin-api.md](docs/plugin-api.md)를 참고하세요.
