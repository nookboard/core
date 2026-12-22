# 플러그인 백엔드 설계

4단계까지 모두 구현했습니다. 이 문서는 설계 이유를 남겨 둔 것이고, 플러그인 작성자에게 필요한 내용은 [plugin-api.md](plugin-api.md)에 있습니다.

## 목표

위젯이 브라우저에서 할 수 없는 일을 플러그인이 대신 하게 합니다. 비밀값이 필요한 API 호출, CORS에 막힌 서비스, Pi의 상태 읽기 등입니다.

| 1차에 포함 | 나중에 |
|---|---|
| 백엔드 프로세스 실행, 재시작, 정리 | 위젯에서 백엔드로 명령 보내기 |
| 최신 상태를 위젯에 전달 | 2초보다 빠른 실시간 전달 |
| 비밀값 보관 | 외부 Python 패키지, Python 외의 언어 |
| 파일 격리 | 위젯(JS) 격리 |
| Pi 상태 플러그인 | Home Assistant 플러그인 |

실제 화면에서는 **Pi 상태** 플러그인으로 검증합니다. 이 플러그인은 네트워크와 비밀값을 쓰지 않으므로, 그 둘은 테스트 전용 백엔드와
로컬 HTTP 서버로 확인합니다. **Home Assistant** 플러그인은 백엔드를 완성한 뒤 별도 작업으로 추가합니다.

## 전체 흐름

```text
외부 서비스 ← 백엔드 프로세스 ─ stdout(JSON 줄) → 코어 ─ /api/display/state → display.js → 위젯
                    ↑
                    └─ stdin(설정, 비밀값) ─ 코어
```

## 플러그인 형식

```text
homeassistant/
├── manifest.json
├── backend/       # 브라우저에 공개되지 않음
│   ├── main.py
│   └── client.py  # main.py에서 import 가능
└── ui/
    └── entities.js
```

`manifest.json`에 선택 필드 두 개를 추가합니다.

```json
{
  "backend": { "module": "main.py", "network": true },
  "secrets": {
    "token": { "title": "액세스 토큰", "description": "프로필 → 보안에서 만듭니다", "required": true }
  }
}
```

- `backend.module`: `backend/` 바로 아래의 Python 파일. 없으면 설치를 거부합니다.
- `backend.network`: 기본값 `false`. `true`일 때만 인터넷과 내부망에 연결할 수 있습니다.
- `secrets`: 비밀값의 이름과 설명. `backend`가 있어야 쓸 수 있습니다.

비밀값을 `settings`의 특수 형식으로 두지 않는 이유는, `settings`가 위젯과 미리보기, `config.json.bak`까지 그대로 흘러가기 때문입니다.
필드를 나누면 가리는 것을 빠뜨려서 새는 일이 생기지 않습니다.

현재 코어는 모르는 필드가 있는 매니페스트를 거부합니다. 따라서 `api`를 올리지 않아도, 백엔드를 모르는 코어에는 이런 플러그인이 설치되지 않습니다.

## 프로토콜

UTF-8 JSON을 한 줄에 하나씩 주고받습니다. 한 줄은 최대 64KB입니다.

**코어 → 백엔드.** 시작 직후 한 줄만 보냅니다.

```json
{"type": "start",
 "settings": {"url": "http://192.168.0.10:8123"},
 "secrets": {"token": "..."},
 "widgets": [{"widget": "entities", "settings": {"entity": "sensor.living_room"}}]}
```

`widgets`는 저장된 화면에 배치된 이 플러그인의 위젯입니다. 백엔드가 필요한 데이터만 가져오게 하려고 넣습니다.
설정과 위젯 설정에는 기본값이 채워져 있습니다.

**백엔드 → 코어.** 언제든지 보낼 수 있습니다.

```json
{"type": "state", "state": {"sensor.living_room": {"value": 23.4, "unit": "°C"}}}
{"type": "error", "message": "토큰이 올바르지 않습니다"}
```

- `state`는 객체이며 매번 전체를 보냅니다. 코어는 마지막 값만 메모리에 두고 디스크에는 쓰지 않습니다.
- `error`는 프로세스는 살아 있지만 일을 못 하는 상태입니다. 마지막 `state`는 남고, 다음 `state`가 오면 오류가 풀립니다.
- JSON이 아닌 줄과 모르는 `type`은 로그에 남기고 무시합니다. 디버깅용 `print`로 죽지 않게 하기 위해서입니다.
- 64KB를 넘는 줄은 복구할 수 없으므로 프로세스를 끝내고 재시작 규칙을 따릅니다.
- stderr는 플러그인 ID를 붙여 서버 로그로 보냅니다. 관리 화면에는 보여 주지 않습니다.
- stdin이 닫히면 종료하라는 뜻입니다. 3초 안에 끝나지 않으면 강제로 종료합니다.

최소 백엔드 예시:

```python
import json, sys, threading

start = json.loads(sys.stdin.readline())
stop = threading.Event()
threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()

while True:
    with open("/sys/class/thermal/thermal_zone0/temp") as file:
        celsius = int(file.read()) / 1000
    print(json.dumps({"type": "state", "state": {"celsius": celsius}}), flush=True)
    if stop.wait(5):
        break
```

## 실행과 정리

새 모듈 `nookboard/backends.py`가 담당합니다. 핵심은 함수 하나, `reconcile()`입니다. 실행되어야 하는 백엔드와
실제로 실행 중인 백엔드를 비교해 차이만 맞춥니다. 서버 시작, 설정 저장, 되돌리기, 설치, 제거, 비밀값 변경 후에 부릅니다.

**실행 조건.** 아래를 모두 만족해야 합니다.

1. 플러그인이 켜져 있고, 위젯이 저장된 화면에 하나 이상 있음
2. 설정이 스키마에 맞고 필수 비밀값이 모두 있음. 아니면 상태는 `setup`

**재시작 조건.** `start`로 보낼 내용이 달라졌거나, 플러그인이 새로 설치·업데이트됐을 때입니다. 같은 버전을 다시 올린 경우도 포함합니다.
설정 변경을 전달하는 별도 메시지는 두지 않습니다. 재시작이 빠르고(아래 측정값), 플러그인이 처리할 경우의 수가 줄어듭니다.

**비정상 종료.** 1초부터 두 배씩, 최대 5분까지 기다렸다가 재시작합니다. 60초 이상 실행됐으면 1초로 되돌립니다.
종료 코드가 0이어도 같습니다.

**서버 종료.** 앱의 `lifespan`이 끝날 때 모든 백엔드를 종료하고 기다립니다. "앱 재시작"은 `os.execv`로 같은 프로세스를 이어 쓰므로,
여기서 정리하지 않으면 이전 백엔드가 남습니다.

| 상태 | 뜻 |
|---|---|
| `stopped` | 실행 조건 1을 만족하지 않음 |
| `setup` | 설정이나 비밀값이 더 필요함 |
| `starting` | 실행했고 첫 메시지를 기다림 |
| `running` | 정상 |
| `error` | 백엔드가 오류를 알렸거나, 종료되어 재시작을 기다림 |

## 위젯에 전달

코어가 위젯을 붙이기 전에 `backend` 속성을 넣고, 바뀔 때마다 속성을 갱신한 뒤 `nb-backend` 이벤트를 보냅니다.

```js
export default class extends HTMLElement {
  connectedCallback() {
    this.addEventListener("nb-backend", () => this.update());
    this.update();
  }
  update() {
    const { status, state, error, updatedAt } = this.backend;
    this.textContent = state ? `${state.celsius.toFixed(1)}°C` : (error ?? "불러오는 중");
  }
}
```

- `state`는 첫 값이 오기 전에는 `null`입니다. 백엔드가 비정상 종료되어도 마지막 값이 남으므로, 오래된 값을 숨길지는 `updatedAt`(밀리초)으로 위젯이 정합니다.
- 백엔드가 없는 플러그인의 `backend`는 `undefined`입니다.
- 같은 플러그인의 위젯은 모두 같은 객체를 받습니다. 읽기 전용으로 다루세요.

**전송은 기존 폴링을 씁니다.** 화면은 이미 2초마다 `/api/display/state`를 읽습니다. 여기에 `backends`를 추가하고,
`display.js`는 `version`이 바뀐 플러그인의 위젯에만 이벤트를 보냅니다. 위젯을 다시 만들지는 않습니다.

SSE는 1차에서 쓰지 않습니다. 온도나 일정에는 2초면 충분하고, 재연결 처리가 이미 있으며, 열린 연결 때문에 서버 종료가 늦어질 일도 없습니다.
명령을 추가하면 2초가 답답해지므로 그때 바꿉니다. 위젯 API는 그대로입니다.

**미리보기**는 `{preview}/backends`를 2초마다 읽습니다. 저장된 설정으로 실행 중인 백엔드의 상태가 나오므로,
아직 저장하지 않은 플러그인은 `stopped`로 보입니다. 저장하지 않은 비밀값이나 주소로 백엔드를 실행하지 않기 위해서입니다.

## 비밀값

- `~/.config/nookboard/secrets.json`에 `write_private`로 저장합니다(권한 `0600`). 암호화하지는 않습니다. 키도 같은 SD 카드에 있어야 해서 실익이 없습니다.
- 백엔드에는 stdin으로만 넘깁니다. 명령줄과 환경 변수는 다른 프로세스가 볼 수 있습니다.
- 한 번 저장하면 다시 읽는 API가 없습니다. 관리 화면에는 "저장됨"과 **변경**, **삭제**만 나옵니다.
- 설정 저장과 따로, 누르는 즉시 반영됩니다. 되돌리기의 영향을 받지 않습니다.
- 업데이트하면 유지되고, 플러그인을 제거하면 삭제됩니다.

| 요청 | 동작 |
|---|---|
| `PUT /api/admin/plugins/{id}/secrets/{name}` | 저장하고 `reconcile()` |
| `DELETE /api/admin/plugins/{id}/secrets/{name}` | 삭제하고 `reconcile()` |
| `GET /api/admin/state` | `secrets`에 저장된 이름만, `backends`에 상태와 오류만 추가 |

**남는 위험:** 백엔드가 비밀값을 stderr나 `state`, `error`로 직접 내보내면 코어가 막지 못합니다. 관리 화면은 HTTP라서 비밀값을 입력할 때 내부망에 평문으로 지나갑니다. 입력란 옆에 이 사실을 표시합니다.
또 등록된 기기는 서버 주소 설정을 바꿀 수 있으므로, 백엔드가 비밀값을 다른 주소로 보내게 만들 수 있습니다. 등록된 기기는 신뢰한다고 봅니다.

## 격리

백엔드는 `bwrap`(bubblewrap) 안에서 실행합니다.

| 보이는 것 | 보이지 않는 것 |
|---|---|
| `/usr`, `/sys`, 자기 `backend/` 폴더(읽기 전용) | 홈 폴더 전체(SSH 키, `secrets.json`, `devices.json`) |
| 네트워크와 인증서에 필요한 `/etc` 파일(읽기 전용) | 다른 플러그인, 다른 프로세스 |
| 빈 `/tmp`(16MB까지) | `/run`(D-Bus, Wayland) |
| `network: true`일 때 네트워크 | `network: false`일 때 `127.0.0.1`을 포함한 모든 네트워크 |

- 코어의 가상환경이 아니라 `/usr/bin/python3`로 실행합니다. 표준 라이브러리만 쓸 수 있습니다.
- `bwrap`이 없으면 격리 없이 실행하지 않고 `error` 상태로 설치 방법을 알려 줍니다. `README.md`의 설치 명령에 `bubblewrap`을 추가합니다.

**막지 못하는 것:** `network: true`인 백엔드는 `127.0.0.1:8080`에 연결할 수 있고, 코어는 이 요청을 Pi 화면으로 간주합니다.
와이파이 변경과 재부팅은 물론, 등록 코드를 받아 자신을 관리 기기로 등록할 수도 있습니다.
화면용 토큰을 추가해도 지금은 막을 수 없습니다. 같은 플러그인의 위젯 JS가 이미 Pi 화면에서 격리 없이 실행되기 때문입니다.
그래서 "신뢰하는 플러그인만 설치"라는 원칙은 그대로이고, 토큰은 위젯을 격리할 때 함께 다룹니다.

설치 전에는 백엔드가 있는 플러그인에 "Pi에서 프로그램을 실행합니다"를, `network: true`면 "인터넷과 내부망에 연결합니다"를 표시합니다.
ZIP으로 직접 추가할 때는 내용을 미리 알 수 없으므로 설치 버튼 옆에 일반 경고를 둡니다.

## 측정값

Pi 4(4GB), Debian 13 기반 Raspberry Pi OS에서 시험용 백엔드를 `bwrap`으로 실행한 결과입니다. 각각 한 번씩 쟀습니다.

| 항목 | 결과 |
|---|---|
| 시작부터 첫 메시지까지 | 네트워크 없이 0.11초, TLS 연결 1회 포함 0.24초 |
| Python 메모리(RSS) | 15MB, TLS 사용 시 20MB |
| stdin을 닫은 뒤 종료까지 | 0.03초 |
| 코어를 `kill -9` | 백엔드도 함께 종료됨(`--die-with-parent`) |
| 부모가 `execv`로 바뀜 | stdin이 열려 있으면 백엔드가 남음. `lifespan` 정리가 필요한 이유 |
| 홈 폴더, `/run/user`, 코어의 패키지 | 접근할 수 없음 |
| `network: false`에서 `127.0.0.1:8080` | 연결 거부 |

## 구현 순서

각 단계는 테스트를 포함하고 따로 합칠 수 있습니다.

1. **실행기** (구현함): 매니페스트 필드와 검증(`plugins.py`, `store.py`), `backends.py`, `lifespan`과 `reconcile()` 연결
2. **상태 전달** (구현함): `/api/display/state`, 미리보기, `display.js`, 관리 화면의 상태 표시
3. **Pi 상태 플러그인** (구현함): 여기까지를 실제 화면에서 확인
4. **비밀값** (구현함): `secrets.json`, API, 관리 화면 입력란, 설치 경고

여기까지가 백엔드 완성입니다. 비밀값과 네트워크를 함께 쓰는 실제 플러그인은 Home Assistant가 처음이므로,
그 플러그인을 만들어 보기 전에는 API를 v1로 확정하지 않습니다.

꼭 필요한 테스트:

- 켜기, 끄기, 배치 해제, 설정 변경, 재설치, 제거마다 프로세스 수가 맞는지
- 바로 죽는 백엔드, 64KB를 넘는 줄, JSON이 아닌 출력, stdin이 닫혀도 끝나지 않는 백엔드
- 서버 종료와 앱 재시작 뒤에 남은 프로세스가 없는지
- 테스트 전용 백엔드가 비밀값을 받아 로컬 HTTP 서버에 인증하고, 그 결과를 상태로 보내는지
- 비밀값이 `/api/admin/state`, `/api/display/state`, 미리보기, `config.json`, `config.json.bak`, 코어가 남기는 로그에 나오지 않는지

## 정한 것

**표준 라이브러리만으로 시작합니다.** 반복 일정이 있는 캘린더(iCal)처럼 라이브러리가 필요한 플러그인은 그만큼 늦어집니다.
