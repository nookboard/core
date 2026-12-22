# 플러그인 API (v0, 실험 단계)

v1 전까지는 예고 없이 바뀔 수 있습니다.

```text
clock/
├── manifest.json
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

위젯 필드:

| 필드 | 설명 |
|---|---|
| `id`, `name` | 플러그인 안에서 고유한 ID와 표시 이름 |
| `module` | `ui/` 바로 아래의 JS 파일 이름 |
| `settings` | 위젯마다 따로 정하는 설정의 JSON Schema. 관리 화면의 입력 폼과 저장 시 검증에 사용 |

설정 폼은 `boolean`, `string`, `integer`, `number`와 `enum`, 이름을 붙인 선택지
(`"oneOf": [{ "const": "a", "title": "가" }]`)를 지원하며 `title`, `description`, `default`,
`required`, `minimum`, `maximum`, `maxLength`를 반영합니다. 설정값은 브라우저로 전달되므로 비밀값을 넣지 마세요.

## 위젯

`module`은 `HTMLElement`를 상속한 클래스를 default export합니다. 코어가 요소를 등록하고,
화면에 붙이기 전에 위젯 설정은 `settings`, 플러그인 공통 설정은 `pluginSettings` 속성에 넣습니다. 타이머와 연결은 `disconnectedCallback`에서 정리하세요.

크기는 `cqi` 단위로 지정하면 위젯이 차지한 너비에 맞춰집니다. 색상은 `--nb-bg`, `--nb-fg`, `--nb-muted` CSS 변수를 사용합니다.

위젯은 모두 한 페이지에서 실행되며 서로 격리되지 않습니다. 신뢰하는 플러그인만 설치하세요.

관리 화면의 미리보기는 같은 위젯을 격리된 프레임에서 실행합니다. 그 안에서는 쿠키와 `localStorage`를 쓸 수 없으니
없어도 동작하게 만드세요.

## 배포

[plugins 저장소](https://github.com/nookboard/plugins)의 최상위에 플러그인 폴더를 추가하면 스토어에 나타납니다.
`manifest.json`이 잘못되었거나 `module` 파일이 없으면 목록에서 빠지고 서버 로그에 이유가 남습니다.

직접 나눠 줄 때는 플러그인 폴더를 ZIP으로 묶으면 관리 화면에서 추가할 수 있습니다. ZIP에는 `manifest.json`이 하나만 있어야 하고,
크기는 5MB까지입니다. 같은 `id`로 다시 올리면 업데이트됩니다.

## 아직 없는 것

플러그인 백엔드, 실시간 상태 구독, 명령 전송, 비밀값 보관.
