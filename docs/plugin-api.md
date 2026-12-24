# 플러그인 API (v1)

플러그인은 Pi에서 실행되는 프로그램입니다. 보여 줄 화면을 JSON으로 보내면 코어가 그립니다. 아직 예고 없이 바뀔 수 있습니다.

```text
clock/
├── manifest.json
└── backend/
    ├── main.py
    └── weather.py   # main.py에서 import 가능
```

## manifest.json

```json
{
  "api": 1,
  "id": "clock",
  "name": "시계",
  "version": "1.0.0",
  "description": "시간과 날짜, 날씨",
  "backend": { "runtime": "python", "entry": "main.py" },
  "permissions": { "network": true },
  "widgets": [{ "id": "digital", "name": "디지털 시계", "settings": {} }]
}
```

| 필드 | 설명 |
|---|---|
| `api` | 플러그인 API 버전. 현재 `1` |
| `id` | 소문자, 숫자, `-`. 폴더 이름과 같아야 함 |
| `name`, `version` | 표시 이름과 버전. 버전은 `1.2.0`처럼 숫자와 점으로 쓰며, 올리면 스토어에 업데이트로 표시 |
| `core` | 필요한 가장 낮은 코어 버전. `0.2.0`처럼 숫자 세 개로 쓰며 선택 사항. [코어 버전](#코어-버전) 참고 |
| `description` | 스토어에 보이는 한 줄 설명. 선택 사항 |
| `category` | 스토어의 카테고리. 선택 사항. [스토어에 보이는 모습](#스토어에-보이는-모습) 참고 |
| `store` | 스토어에서 플러그인을 소개하는 문구와 색. 선택 사항. [스토어에 보이는 모습](#스토어에-보이는-모습) 참고 |
| `backend` | `runtime`은 지금은 `python`만. `entry`는 `backend/` 바로 아래의 파일 |
| `permissions` | `network`: 인터넷과 내부망 연결. `system`: `/sys` 읽기. 둘 다 기본값 `false` |
| `widgets` | 위젯 목록. 하나 이상 필요. 각각 플러그인 안에서 고유한 `id`, 표시 이름 `name`, 위젯마다 따로 정하는 `settings` |
| `settings` | 플러그인 공통 설정의 JSON Schema. 선택 사항이며 모든 위젯에 적용 |
| `secrets` | [비밀값](#비밀값). 선택 사항 |

모르는 필드가 있으면 설치를 거부합니다.

### 코어 버전

새 코어에만 있는 기능을 쓰면 `core`에 그 기능이 처음 들어간 버전을 적으세요. 더 낮은 코어는 스토어에 이 플러그인을
"Nookboard 0.3.0 이상이 필요합니다"라는 안내와 함께 보여 주고 설치하지 않습니다. 이미 설치된 이전 버전은 계속 동작합니다.
`core`는 다른 필드보다 먼저 확인하므로, 예전 코어가 모르는 필드가 함께 있어도 안내가 나옵니다.

`core`는 코어 0.2.0부터 알아봅니다. 0.1.0에서는 이 필드가 있는 플러그인이 스토어에서 빠집니다.

### 설정

설정 폼은 `boolean`, `string`, `integer`, `number`와 `enum`, 이름을 붙인 선택지
(`"oneOf": [{ "const": "a", "title": "가" }]`)를 지원하며 `title`, `description`, `default`,
`required`, `minimum`, `maximum`, `maxLength`를 반영합니다. 설정값은 관리 화면에 그대로 보이므로 비밀값을 넣지 마세요.

### 글꼴

글꼴은 코어가 제공합니다. 화면의 `font`에 아래 이름을 씁니다.

| 이름 | 용도 | 현재 글꼴 | 굵기 |
|---|---|---|---|
| `body` | 본문, 기본값 | Pretendard | 100–900 |
| `sans` | 본문 대안 | Noto Sans KR | 100–900 |
| `square` | 반듯한 제목, 본문 | 나눔스퀘어 | 300, 400, 700, 800 |
| `mono` | 코드, 로그 | D2Coding | 400, 700 |
| `tech` | 단단한 느낌의 본문 | IBM Plex Sans KR | 400, 500, 700 |
| `soft` | 부드러운 느낌 | 고운돋움 | 400 |
| `display` | 큰 제목 | 검은고딕 | 400 |
| `serif` | 명조 | 나눔명조 | 400, 700, 800 |

설정에 `"format": "font"`를 넣으면 관리 화면에 글꼴 선택 상자가 나옵니다. 값은 위의 이름이고, `default`를 생략하면 `body`입니다.
목록은 코어가 채우므로 글꼴이 추가되면 플러그인을 고치지 않아도 선택지가 늘어납니다.

```json
"titleFont": { "type": "string", "format": "font", "title": "제목 글꼴", "default": "display" }
```

### 테마

`"format": "theme"`을 넣으면 코어에 있는 [테마](themes.md)의 선택 상자가 나옵니다. `default`를 생략하면 `plain`입니다.
코어에 테마가 추가되면 선택지도 늘어납니다. 코어 0.8.0부터 지원하므로 `core`를 함께 적으세요.

```json
"theme": { "type": "string", "format": "theme", "title": "테마" }
```

### 검색해서 고르기

선택지가 수백 개가 넘으면 `"format": "search"`를 씁니다. 관리 화면에 검색창이 나오고, 고른 선택지의 `const`가 설정값이 됩니다.
선택지는 `manifest.json` 옆의 JSON 파일에 배열로 적습니다. 파일 이름에는 영문자, 숫자, `-`, `_`만 쓸 수 있습니다.

```json
"stop": { "type": "string", "format": "search", "choices": "stops.json", "title": "정류장", "default": "" }
```

```json
[{ "const": "540027", "title": "교보생명", "description": "다음 안동초등학교 · 540027" }]
```

- `const`는 문자열입니다. `description`은 선택 사항이며, 이름이 같은 선택지를 구분할 때 씁니다. 세 값 모두 검색됩니다.
- 코어 0.13.0부터 검색창을 누르면 목록이 파일에 적힌 순서로 나옵니다. 자주 쓰는 선택지를 앞에 두세요.
- 목록에 없는 값도 사용자가 직접 입력할 수 있으므로 백엔드에서 확인하세요.
- 코어 0.6.0부터 지원합니다. 예전 코어에서는 일반 입력칸으로 나오므로 `core`를 적지 않아도 됩니다.

#### 선택지를 프로그램으로 찾기

집집마다 다른 선택지는 파일로 넣어 둘 수 없습니다. `choices`에 `.py` 파일을 적으면 코어가 `backend/`의 그 파일을 실행해 선택지를 받습니다.
코어 0.10.0부터 지원합니다. 더 낮은 코어는 설치를 거부하므로 `core`를 함께 적으세요.

```json
"entity": { "type": "string", "format": "search", "choices": "entities.py", "title": "엔티티", "default": "" }
```

프로그램은 백엔드와 같은 격리와 권한으로 한 번 실행됩니다. 위젯이 화면에 없어도 실행됩니다. stdin으로 한 줄을 받습니다.
`settings`는 관리 화면에서 편집 중인 공통 설정이라 아직 저장되지 않은 값일 수 있습니다.

```json
{"type": "choices", "settings": {}, "secrets": {}}
```

선택지는 stdout에 한 줄에 하나씩 쓰고 끝냅니다. 찾지 못하면 이유를 `error`로 보냅니다. 이유는 검색창 아래에 나오며, 문장 끝의 마침표는 빼세요.

```json
{"type": "choice", "const": "sensor.living_room", "title": "거실 온도", "description": "sensor.living_room"}
{"type": "error", "message": "토큰이 올바르지 않습니다"}
```

- 15초 안에 끝나야 하고, 선택지는 10,000개까지입니다. 종료 코드가 0이 아니면 실패로 봅니다.
- 관리 화면은 받은 목록을 최대 1분, 실패는 최대 5분 동안 기억합니다. 공통 설정이나 비밀값이 바뀌면 새로 찾습니다.
- 코어 0.13.0부터 공통 설정에 **연결 확인**이 나옵니다. 이 프로그램을 바로 다시 실행해 찾은 개수나 `error`의 이유를 보여 줍니다.
- 필수 비밀값이 없으면 실행하지 않고, 필요한 비밀값을 알려 줍니다.

#### 입력한 이름으로 찾기

지명처럼 선택지가 너무 많아 목록으로 줄 수 없으면 `"query": true`를 더합니다. 코어 0.12.0부터 지원합니다.

```json
"place": { "type": "string", "format": "search", "choices": "places.py", "query": true, "title": "지역", "default": "seoul" }
```

- 두 글자 이상 입력하고 잠시 멈추면 프로그램이 실행됩니다. 받는 줄에 입력한 글자가 `query`로 들어 있고, 보낸 선택지가 그대로 나옵니다.
- 설정을 열 때는 `query`가 빈 글자입니다. `settings`에 있는 지금 값의 선택지를 하나 보내면 값 대신 `title`이 나옵니다.
- 목록에 없는 값은 고를 수 없습니다. 외부 서비스에 검색한다면 이용 약관을 확인하고, `description`에 검색어를 어디로 보내는지 적으세요.

날씨 지역은 `nookboard_places`의 `main()`을 부르면 됩니다. 설정 이름은 `weatherPlace`이고, `nookboard_weather`의 `place()`가 값을 좌표로 바꿉니다.

## 스토어에 보이는 모습

아래는 모두 선택 사항이고 코어 0.14.0부터 지원합니다. `store`를 쓰면 `core`에 `0.14.0` 이상을 적으세요.

```json
"category": "weather",
"store": {
  "headline": "나가기 전에 한 번 보는 하늘",
  "color": "#3b3f8c",
  "theme": "window",
  "credit": "Open-Meteo.com (CC BY 4.0, 비상업용)"
}
```

`category`는 다음 중 하나입니다. 없거나 모르는 값이면 **기타**에 나옵니다.

| 값 | 스토어의 이름 |
|---|---|
| `time` | 시간과 날짜 |
| `weather` | 날씨 |
| `transit` | 교통 |
| `home` | 스마트홈 |
| `system` | 기기 상태 |
| `news` | 소식 |
| `life` | 생활 |
| `media` | 미디어 |
| `other` | 기타 |

| `store`의 필드 | 설명 |
|---|---|
| `headline` | 이름 아래에 크게 나오는 한 문장. 60자까지 |
| `color` | 소개 화면의 배경색. `#3b3f8c`처럼 소문자 여섯 자리. 글자색은 읽기 쉬운 쪽으로 정해집니다 |
| `theme` | 처음 보여 줄 [테마](themes.md). 기본값은 `plain` |
| `credit` | 데이터 출처 |

### 예시 화면

매니페스트 옆에 `samples.json`을 두면 플러그인을 실행하지 않고도 테마별 모습을 보여 줍니다. 스토어와 테마 선택에 쓰입니다.
없으면 그 자리에 플러그인 이름이 나옵니다.

```json
{
  "now": "2026-12-22T20:48:00",
  "views": { "<위젯 id>": { "plain": { "type": "text", "value": "5°", "size": 40 } } }
}
```

`views`는 위젯과 테마마다 [뷰](view-format.md) 하나이고, `now`는 뷰 안의 시계가 보여 줄 시각입니다. 파일은 1MB까지입니다.

## 백엔드

위젯이 화면에 하나라도 있으면 코어가 실행하고, 죽으면 다시 실행합니다. 이유와 자세한 규칙은 [설계 문서](plugin-backend.md)에 있습니다.

코어는 stdin으로 한 줄을 보냅니다. 기본값이 채워진 설정과, 화면에 놓인 이 플러그인의 위젯이 들어 있습니다.

```json
{"type": "start", "settings": {}, "secrets": {}, "widgets": [{"widget": "main", "columns": 1, "settings": {"size": 20}}]}
```

백엔드는 stdout으로 위젯마다 화면을 보냅니다. `widget`은 `widgets`에서 몇 번째인지입니다.
`columns`는 그 위젯의 페이지를 몇 개의 위젯이 나란히 나눠 쓰는지이며, 코어 0.8.0부터 있습니다. 요소는 [화면 형식](view-format.md)에 있습니다.

```python
import json, sys, threading

start = json.loads(sys.stdin.readline())
stop = threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()

while True:
    with open("/proc/loadavg") as file:
        load = file.read().split()[0]
    for index, widget in enumerate(start["widgets"]):
        view = {"type": "text", "value": load, "size": widget["settings"]["size"], "align": "center"}
        print(json.dumps({"type": "view", "widget": index, "view": view}))
    if stop.wait(5):
        break
```

- 한 줄은 최대 64KB입니다. 문제가 생기면 `{"type": "error", "message": "..."}`를 보냅니다. 마지막 화면은 흐리게 남습니다.
- stdin이 닫히면 3초 안에 끝내세요. 설정이 바뀌면 새 설정으로 다시 실행됩니다.
- 관리 화면에서 미리 볼 때는 같은 플러그인이 다른 설정으로 하나 더 실행됩니다. 동시에 둘이 실행되어도 괜찮게 만드세요.
- 표준 라이브러리와 아래의 코어 모듈만 쓸 수 있습니다. 홈 폴더와 다른 플러그인은 보이지 않고, 파일은 `/tmp`에만 쓸 수 있으며 끝나면 사라집니다.
- stderr와 JSON이 아닌 출력은 서버 로그에 남습니다. `journalctl --user -u nookboard -f`로 볼 수 있습니다.

### 코어 모듈

`nookboard_plugin`, `nookboard_themes`, `nookboard_scene`, `nookboard_weather`, `nookboard_places`는 코어가 제공하는 모듈입니다. 쓰지 않아도 됩니다.

```python
from nookboard_plugin import Screen, begin, column, text

start, stop = begin()  # 시작 메시지와, 끝내야 할 때 켜지는 Event
screen = Screen()
while not stop.wait(5):
    screen.show([column(text("안녕하세요", 10)) for _ in start["widgets"]])  # 바뀐 위젯만 보냄
```

`text`, `row`, `column`, `box`는 [화면 형식](view-format.md)의 요소를 만들고, `flap`, `CARD`, `SKY`, `GLYPHS`로 간단한 카드와 숫자판을 만들 수 있습니다.
`nookboard_themes`는 공식 플러그인의 [테마](themes.md)입니다.
`nookboard_scene`은 테마가 쓰는 도구입니다. 글자와 도형을 화면의 정해진 자리에 놓습니다(`page`, `words`, `panel`, `shapes`, `picture`).
`nookboard_weather`에는 날씨 지역의 좌표(`PLACES`, `place`)와 날씨 코드별 아이콘(`icon`)이, `nookboard_places`에는 [지역 검색](#입력한-이름으로-찾기)이 있습니다.
`backend/`에 같은 이름의 파일이 있으면 그 파일을 씁니다.

### 비밀값

토큰이나 비밀번호는 `settings`가 아니라 `secrets`에 선언하세요. 사용자는 관리 화면의 **플러그인**에서 그 플러그인의 설정을 열어 입력합니다.

```json
"secrets": {
  "token": { "title": "액세스 토큰", "description": "프로필 → 보안에서 만듭니다", "required": true }
}
```

백엔드는 `start["secrets"].get("token")`으로 읽습니다. 저장된 값은 관리 화면을 포함해 다른 어디에도 전달되지 않습니다.
`required`인 값이 없으면 백엔드는 실행되지 않습니다. 비밀값을 출력하거나 화면, 오류 메시지에 넣지 마세요.

## 배포

[plugins 저장소](https://github.com/nookboard/plugins)의 최상위에 플러그인 폴더를 추가하면 스토어에 나타납니다.
`manifest.json`이 잘못되었거나 `entry` 파일이 없으면 목록에서 빠지고 서버 로그에 이유가 남습니다.

직접 나눠 줄 때는 플러그인 폴더를 ZIP으로 묶으면 관리 화면에서 추가할 수 있습니다. ZIP에는 `manifest.json`이 하나만 있어야 하고,
크기는 5MB까지입니다. 같은 `id`로 다시 올리면 업데이트됩니다.

업데이트는 되돌릴 수 있고 설정은 그대로 남습니다. 이전 버전이 새 설정값 때문에 멈추지 않도록, 있던 설정의 뜻이나 형식은 바꾸지 말고 새 이름으로 추가하세요.

## 아직 없는 것

터치에 반응하는 위젯, 사진, 애니메이션, Python 외의 언어.
