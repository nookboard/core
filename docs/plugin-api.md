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
| `name`, `version` | 표시 이름과 버전 |
| `widgets` | 위젯 목록. 하나 이상 필요 |

위젯 필드:

| 필드 | 설명 |
|---|---|
| `id`, `name` | 플러그인 안에서 고유한 ID와 표시 이름 |
| `module` | `ui/` 바로 아래의 JS 파일 이름 |
| `settings` | 설정의 JSON Schema. 관리 화면의 입력 폼과 저장 시 검증에 사용 |

설정 폼은 `boolean`, `string`, `integer`, `number`와 `enum`을 지원하며 `title`, `description`, `default`,
`required`, `minimum`, `maximum`, `maxLength`를 반영합니다. 설정값은 브라우저로 전달되므로 비밀값을 넣지 마세요.

## 위젯

`module`은 `HTMLElement`를 상속한 클래스를 default export합니다. 코어가 요소를 등록하고,
화면에 붙이기 전에 `settings` 속성을 넣습니다. 타이머와 연결은 `disconnectedCallback`에서 정리하세요.

크기는 `cqi` 단위로 지정하면 위젯이 차지한 너비에 맞춰집니다. 색상은 `--nb-bg`, `--nb-fg`, `--nb-muted` CSS 변수를 사용합니다.

위젯은 모두 한 페이지에서 실행되며 서로 격리되지 않습니다. 신뢰하는 플러그인만 설치하세요.

## 아직 없는 것

플러그인 백엔드, 실시간 상태 구독, 명령 전송, 비밀값 보관.
