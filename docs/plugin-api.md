# 플러그인 API (v0, 실험 단계)

v1 전까지는 예고 없이 바뀔 수 있습니다.

```text
clock/
├── manifest.json
├── backend/     # 선택 사항. Pi에서 실행되고 브라우저에는 공개되지 않음
│   └── main.py
└── ui/          # 브라우저에 공개되는 유일한 폴더
    └── digital.js
```

## manifest.json

| 필드 | 설명 |
|---|---|
| `api` | 플러그인 API 버전. 현재 `0` |
| `id` | 소문자, 숫자, `-`. 폴더 이름과 같아야 함 |
| `name`, `version` | 표시 이름과 버전. 버전은 `1.2.0`처럼 숫자와 점으로 쓰며, 올리면 스토어에 업데이트로 표시 |
| `description` | 스토어에 보이는 한 줄 설명. 선택 사항 |
| `widgets` | 위젯 목록. 하나 이상 필요 |
| `settings` | 플러그인 공통 설정의 JSON Schema. 선택 사항이며 모든 위젯에 적용 |
| `backend` | 백엔드의 `module`(`backend/` 바로 아래의 Python 파일)과 `network`(기본값 `false`). 선택 사항 |
| `secrets` | 백엔드에만 전달되는 [비밀값](#비밀값). 선택 사항 |

위젯 필드:

| 필드 | 설명 |
|---|---|
| `id`, `name` | 플러그인 안에서 고유한 ID와 표시 이름 |
| `module` | `ui/` 바로 아래의 JS 파일 이름 |
| `settings` | 위젯마다 따로 정하는 설정의 JSON Schema. 관리 화면의 입력 폼과 저장 시 검증에 사용 |

설정 폼은 `boolean`, `string`, `integer`, `number`와 `enum`, 이름을 붙인 선택지
(`"oneOf": [{ "const": "a", "title": "가" }]`)를 지원하며 `title`, `description`, `default`,
`required`, `minimum`, `maximum`, `maxLength`를 반영합니다. 설정값은 브라우저로 전달되므로 비밀값을 넣지 마세요. 비밀값은 [백엔드](#비밀값)에서만 쓸 수 있습니다.

## 위젯

`module`은 `HTMLElement`를 상속한 클래스를 default export합니다. 코어가 요소를 등록하고,
화면에 붙이기 전에 위젯 설정은 `settings`, 플러그인 공통 설정은 `pluginSettings` 속성에 넣습니다. 타이머와 연결은 `disconnectedCallback`에서 정리하세요.

크기는 `cqi` 단위로 지정하면 위젯이 차지한 너비에 맞춰집니다. 색상은 `--nb-bg`, `--nb-fg`, `--nb-muted` CSS 변수를 사용합니다.

글꼴은 코어가 제공합니다. 따로 정하지 않으면 본문 글꼴이 적용되고, 바꾸려면 `font-family: var(--nb-font-mono)`처럼
아래 변수를 쓰세요. 글꼴 이름을 직접 쓰거나 글꼴 파일을 플러그인에 넣지 마세요.

| 변수 | 용도 | 현재 글꼴 | 굵기 |
|---|---|---|---|
| `--nb-font-body` | 본문, 기본값 | Pretendard | 100–900 |
| `--nb-font-sans` | 본문 대안 | Noto Sans KR | 100–900 |
| `--nb-font-square` | 반듯한 제목, 본문 | 나눔스퀘어 | 300, 400, 700, 800 |
| `--nb-font-mono` | 코드, 로그 | D2Coding | 400, 700 |
| `--nb-font-tech` | 단단한 느낌의 본문 | IBM Plex Sans KR | 400, 500, 700 |
| `--nb-font-soft` | 부드러운 느낌 | 고운돋움 | 400 |
| `--nb-font-display` | 큰 제목 | 검은고딕 | 400 |
| `--nb-font-serif` | 명조 | 나눔명조 | 400, 700, 800 |

글꼴에 없는 글자는 Noto Sans KR로, 없는 굵기는 가장 가까운 굵기로 표시됩니다.

### 사용자가 글꼴을 고르게 하기

설정에 `"format": "font"`를 넣으면 관리 화면에 글꼴 선택 상자가 나옵니다. 목록은 코어가 채우므로 코어에 글꼴이 추가되면
플러그인을 고치지 않아도 선택지가 늘어납니다. 부분마다 설정을 하나씩 두면 글꼴을 따로 고를 수 있습니다.

```json
"titleFont": { "type": "string", "format": "font", "title": "제목 글꼴", "default": "display" }
```

값은 변수 이름의 끝부분(`body`, `mono` 등)입니다. `default`를 생략하면 `body`입니다.

```js
title.style.fontFamily = `var(--nb-font-${this.settings.titleFont})`;
```

### 터치 조작 주의사항

아래 조작은 코어가 사용합니다. 위젯에서 다른 용도로 쓰지 마세요.

| 조작 | 용도 |
|---|---|
| 오른쪽 위 모서리 두 번 터치 | 기기 등록 화면 열기 |
| 왼쪽 위 모서리 두 번 터치 | 기기 설정 열기 |
| 좌우 스와이프 | 페이지 넘기기 |

- 화면 양쪽 위 모서리의 72×72px 안에는 버튼 같은 터치 요소를 두지 마세요. 이곳의 터치는 위젯에도 전달되므로
  함께 눌립니다. 글자나 배경처럼 보기만 하는 요소는 괜찮습니다.
- 캐러셀, 가로 스크롤, 가로 슬라이더, 밀어서 삭제처럼 좌우로 끄는 조작을 넣지 마세요. 대신 탭이나 이전/다음 버튼을 쓰세요.
- `pointerdown`, `pointermove`, `pointerup` 이벤트에 `stopPropagation()`을 쓰지 마세요. 페이지가 넘어가지 않을 수 있습니다.

위젯은 모두 한 페이지에서 실행되며 서로 격리되지 않습니다. 신뢰하는 플러그인만 설치하세요.

관리 화면의 미리보기는 같은 위젯을 격리된 프레임에서 실행합니다. 그 안에서는 쿠키와 `localStorage`를 쓸 수 없으니
없어도 동작하게 만드세요.

## 백엔드

브라우저에서 할 수 없는 일은 Pi에서 실행되는 Python 프로그램에 맡길 수 있습니다. 위젯이 화면에 하나라도 있으면 코어가 실행하고,
죽으면 다시 실행합니다. 이유와 자세한 규칙은 [설계 문서](plugin-backend.md)에 있습니다.

```json
"backend": { "module": "main.py", "network": false }
```

코어는 stdin으로 설정을 한 줄 보냅니다. 백엔드는 stdout으로 상태를 보냅니다. 모두 한 줄짜리 JSON이고 최대 64KB입니다.

```python
import json, sys, threading

start = json.loads(sys.stdin.readline())  # settings: 플러그인 공통 설정, widgets: 화면에 놓인 위젯과 설정
stop = threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()

while True:
    with open("/sys/class/thermal/thermal_zone0/temp") as file:
        celsius = int(file.read()) / 1000
    print(json.dumps({"type": "state", "state": {"celsius": celsius}}))
    if stop.wait(5):
        break
```

- `state`는 객체이고, 매번 전체를 보냅니다. 문제가 생기면 `{"type": "error", "message": "..."}`를 보냅니다.
- stdin이 닫히면 3초 안에 끝내세요. 설정이 바뀌면 새 설정으로 다시 실행됩니다.
- 표준 라이브러리만 쓸 수 있습니다. 홈 폴더와 다른 플러그인은 보이지 않고, 파일은 `/tmp`에만 쓸 수 있으며 끝나면 사라집니다.
- 인터넷이나 내부망에 연결하려면 `network`를 `true`로 두세요.
- stderr와 JSON이 아닌 출력은 서버 로그에 남습니다. `journalctl --user -u nookboard -f`로 볼 수 있습니다.

위젯은 `backend` 속성으로 마지막 상태를 받습니다. 바뀌면 `nb-backend` 이벤트가 오며, 최대 2초 늦을 수 있습니다.

```js
export default class extends HTMLElement {
  connectedCallback() {
    this.addEventListener("nb-backend", () => this.update());
    this.update();
  }
  update() {
    const { state, error } = this.backend;
    this.textContent = state ? `${state.celsius.toFixed(1)}°C` : (error ?? "불러오는 중");
  }
}
```

| 속성 | 설명 |
|---|---|
| `status` | `starting`, `running`, `error`, `setup`(설정이 더 필요함), `stopped`(실행 중이 아님) |
| `state` | 마지막 상태. 첫 상태가 오기 전에는 `null` |
| `error` | 오류 내용 또는 `null`. 오류가 나도 마지막 `state`는 남음 |
| `updatedAt` | 마지막 `state`를 받은 시각(밀리초) 또는 `null`. 오래된 값을 숨길 때 사용 |

미리보기에는 저장된 설정으로 실행 중인 백엔드의 상태가 나옵니다. 아직 저장하지 않은 플러그인은 `stopped`이니, 그때도 보기 좋게 만드세요.

### 비밀값

토큰이나 비밀번호는 `settings`가 아니라 `secrets`에 선언하세요. 사용자는 관리 화면의 **설치됨**에서 입력합니다.

```json
"secrets": {
  "token": { "title": "액세스 토큰", "description": "프로필 → 보안에서 만듭니다", "required": true }
}
```

백엔드는 `start["secrets"].get("token")`으로 읽습니다. 저장된 값은 위젯, 미리보기, 관리 화면 어디에도 전달되지 않습니다.
`required`인 값이 없으면 백엔드는 실행되지 않고 `status`가 `setup`이 됩니다. 비밀값을 출력하거나 `state`, 오류 메시지에 넣지 마세요.

## 배포

[plugins 저장소](https://github.com/nookboard/plugins)의 최상위에 플러그인 폴더를 추가하면 스토어에 나타납니다.
`manifest.json`이 잘못되었거나 `module` 파일이 없으면 목록에서 빠지고 서버 로그에 이유가 남습니다.

직접 나눠 줄 때는 플러그인 폴더를 ZIP으로 묶으면 관리 화면에서 추가할 수 있습니다. ZIP에는 `manifest.json`이 하나만 있어야 하고,
크기는 5MB까지입니다. 같은 `id`로 다시 올리면 업데이트됩니다.

## 아직 없는 것

위젯에서 백엔드로 명령 보내기.
