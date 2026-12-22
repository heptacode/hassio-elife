# e-Life for Home Assistant

An unofficial Home Assistant integration for **Smart e-Life** wall pads in e-Pyeonhan Sesang (e편한세상) apartments, controlling AC, floor heating, lights, ventilation and elevator calls.
It talks to the same cloud API as the e-Life app, so no extra hardware is needed on the wall pad.

> 이 프로젝트는 DL E&C와 관련이 없는 비공식 프로젝트입니다. 서버 정책이 바뀌면 언제든 동작하지 않을 수 있습니다.

## 지원 기능

| 플랫폼 | 엔티티 | 비고 |
| --- | --- | --- |
| `climate` | 에어컨 (방별) | 켜기/끄기, 희망 온도, 운전 모드 |
| `climate` | 난방 (방별) | 켜기/끄기, 희망 온도, 외출(away) 프리셋 |
| `light` | 조명 (방별) | 켜기/끄기 |
| `fan` | 환기 | 켜기/끄기, 약/중/강 |
| `button` | 엘리베이터 호출 | 방향은 설정으로 지정 |
| `binary_sensor` | 도어락 | 잠김/열림. `door_lock_uid` 설정 시 |
| `sensor` | 도어락 배터리 | `door_lock_uid` 설정 시 |
| `sensor` | 외부 온도, 미세먼지, 초미세먼지 | |
| `sensor` | 최근 방문 시각/출입문/유형 | |
| `sensor` | 에너지 | 원본 데이터를 속성으로 제공 |
| `sensor` | 전기차 충전기 | `ev_room_key`, `ev_user_key` 설정 시 |

폴링 주기:

- 기기 상태(에어컨, 조명, 난방, 환기, 도어락): 30초
- 날씨, 에너지, 방문자, 충전기: 10분

## 설치

### HACS

1. HACS에서 **Custom repositories**에 `https://github.com/heptacode/hassio-elife`를 **Integration**으로 추가합니다.
2. **e-Life**를 설치하고 Home Assistant를 재시작합니다.

### 수동 설치

`custom_components/elife` 폴더를 Home Assistant 설정 디렉터리의 `custom_components/` 아래에 복사하고 재시작합니다.

## 설정

UI 설정은 지원하지 않습니다. `configuration.yaml`에 추가하세요.

```yaml
elife:
  username: !secret elife_username
  password: !secret elife_password
  device_uuid: !secret elife_device_uuid
  ac_uids:
    - "AC_UID_1"
    - "AC_UID_2"
  light_uids:
    - "LIGHT_UID_1"
  heat_uids:
    - "HEAT_UID_1"
  vent_uid: "VENT_UID"
  elevator_uid: "ELEVATOR_UID"
  elevator_direction: down   # 선택, down(기본값) 또는 up
  door_lock_uid: "DOOR_LOCK_UID"  # 선택, 도어락 상태/배터리
  ev_room_key: ""            # 선택, 전기차 충전기 조회용
  ev_user_key: ""            # 선택
```

`secrets.yaml`:

```yaml
elife_username: "아이디"
elife_password: "비밀번호"
elife_device_uuid: "디바이스 UUID"
```

| 키 | 필수 | 설명 |
| --- | --- | --- |
| `username`, `password` | O | e-Life 앱 계정 |
| `device_uuid` | O | 로그인에 쓰는 기기 식별자 |
| `ac_uids`, `light_uids`, `heat_uids` | O | 방별 기기 UID 목록. 없으면 `[]` |
| `vent_uid`, `elevator_uid` | O | 환기, 엘리베이터 UID |
| `elevator_direction` | | 엘리베이터 호출 방향. 기본값 `down` |
| `door_lock_uid` | | 도어락 UID. 있을 때만 도어락 센서 생성 |
| `ev_room_key`, `ev_user_key` | | 충전기 센서와 방문차량 등록에 사용. 둘 다 있을 때만 동작 |

YAML이 기준입니다. YAML을 고치고 재시작하면 기존 설정 항목에 그대로 반영됩니다.

### UID와 디바이스 UUID 찾기

공개 문서가 없습니다. e-Life 앱의 요청을 mitmproxy 같은 HTTPS 프록시로 캡처해서 확인하세요.

- `login.ajax` 요청 본문의 `input_dv_uuid`가 `device_uuid`입니다.
- `controls/device/status.ajax`, `device/control.ajax` 요청 본문의 `uid`가 각 기기 UID입니다.
- 목록 순서가 엔티티 이름 번호가 됩니다. 예를 들어 `ac_uids`의 첫 항목은 `AC 0`입니다.

## 재인증

세션이 만료되어 자동 재로그인까지 실패하면 Home Assistant가 재인증을 요청합니다.
재인증에서 비밀번호를 바꿨다면 `configuration.yaml`도 같이 고치세요. 그러지 않으면 다음 재시작 때 YAML 값으로 돌아갑니다.

## 서비스

### `elife.clear_token`

저장된 토큰을 지우고 설정 항목을 다시 불러옵니다. 로그인 상태가 꼬였을 때 사용합니다.

| 필드 | 설명 |
| --- | --- |
| `entry_id` | 선택. 비우면 모든 e-Life 항목에 적용 |

### `elife.register_visitor_car`

방문차량을 하루 단위로 등록합니다. `ev_room_key`와 `ev_user_key` 설정이 필요합니다.
`controls/visitorCarAdd.ajax` 요청 본문의 `roomkey`, `userkey`가 각각 이 값입니다.

| 필드 | 설명 |
| --- | --- |
| `car_number` | 필수. 차량 번호. 공백은 무시 |
| `visit_date` | 선택. 방문 날짜(`YYYY-MM-DD`). 비우면 오늘 |
| `entry_id` | e-Life 항목이 여러 개일 때만 필수 |

```yaml
action: elife.register_visitor_car
data:
  car_number: "12가3456"
  visit_date: "2026-12-24"
response_variable: result
```

응답의 `status`는 서버가 성공을 알리면 `ok`, 알 수 없는 응답이면 `unconfirmed`입니다. 서버 응답 원문은 `response`에 있습니다.
`unconfirmed`이거나 연결 오류가 나면 이미 등록되었을 수 있으니, 다시 시도하기 전에 앱에서 확인하세요.

## 문제 해결

디버그 로그를 켜려면:

```yaml
logger:
  logs:
    custom_components.elife: debug
```

## 개발

```bash
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
```

## 라이선스

[MIT](LICENSE)
