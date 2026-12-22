# Nookboard Core

작은 라즈베리파이 화면을 위한 플러그인 기반 대시보드입니다.

> 초기 단계입니다. 현재는 플러그인을 찾아 `/display`에 표시하는 기능만 있습니다.

## 실행

`core`와 `plugins` 저장소를 같은 폴더에 나란히 받은 뒤:

```bash
cd core
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/nookboard
```

Pi에서 <http://127.0.0.1:8080/display>를 엽니다. 인증 기능이 생기기 전까지는 Pi 자신만 접속할 수 있습니다.

한글이 네모로 보이면 글꼴을 설치하세요.

```bash
sudo apt install fonts-noto-cjk
```

## 화면 구성

설정 파일이 없으면 위젯마다 한 페이지씩 표시하고, 옆으로 밀어 넘깁니다.
직접 구성하려면 `~/.config/nookboard/config.json`을 만들고 다시 시작합니다.

```json
{
  "pages": [
    [{ "plugin": "clock", "widget": "digital", "settings": { "seconds": true } }]
  ]
}
```

## 테스트

```bash
.venv/bin/pytest
```

## 다음 단계

1. `/admin`: QR 기기 등록, 설정 폼, 화면 배치
2. 플러그인 백엔드: 별도 프로세스, 상태 구독, 명령 전송
3. Home Assistant 플러그인

플러그인 작성법은 [docs/plugin-api.md](docs/plugin-api.md)를 참고하세요.
