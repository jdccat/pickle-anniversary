# 앙라미: 귀여운 기념일 알리미 — 아키텍처 설계서

## 1. 프론트 · 백엔드 · 피클 3계층 구조

| 계층 | 담당 역할 | 스토어 배포 시 제약 |
| --- | --- | --- |
| **프론트 (`index.html`)** | UI 렌더링, 앙라미/악라미 캐릭터·행동, 캘린더 후보 선택, 선물/식사/여행/카드 흐름, 정적 `prompt:` 앵커 + `req:latest` 기록 | 외부 인터넷·크롤링 불가, 상대경로 `api/...`만 호출 가능 |
| **백엔드 (`app.py`, Flask)** | `maps` CLI 기반 실시간 식당 검색, 24시간 SQLite 캐시(`cache.db`), 사용자별(`X-User`) 개인화 선호 저장 | 스토어·공유 환경에선 외부 인터넷 불가(`maps`/`weather`/`parcel`만 동작), `/workspace`·개인 계정 접근 불가 |
| **피클 에이전트 (`scheduled-work.json` + 30분 감시)** | `evt:*`, `cfg:paused`, `req:latest` 읽기, D-day 알림 루틴 실행, 네이버스토어/쿠팡/캐치테이블/테이블링 검색·예약 보조, 이미지·영상 카드 생성, `feed:gifts`/`feed:meals` 갱신 | 외부 발송·결제는 항상 사용자 확인 필요, 미연동 채널은 안내 메시지로 처리 |

---

## 2. DB / 저장소 영속성 설계 (데이터 유실 방지)

### A. `localStorage` (모든 기기 동기화, 키 단위 분리)
전체 JSON을 한 키에 몰아넣지 않고 **항목별 독립 키**로 저장해 동시 수정·덮어쓰기를 방지한다.

- `evt:<id>` — 기념일 1건 (`name`, `kind`, `track`, `calendar`, `month`, `day`, `year`, `nag`, `nag_style`, `channels`, `custom_alarm`, `relation`, `contact_note`, `turn`)
- `cfg:paused` — 전체 알림 일시정지 (`"0"` | `"1"`)
- `cfg:global_mode` — 기본 테마/모드
- `cal:candidates` — 캘린더·연락처에서 가져온 후보 배열
- `req:latest` — 방금 탭한 프롬프트 버튼의 실행 컨텍스트 (피클이 우선 읽음)
- `feed:gifts` / `feed:meals` — 피클이 웹 검색 + 개인 취향으로 새로 채운 추천 피드 (없으면 내장 큐레이션 폴백)
- `pref:*` — 사용자 선택 기반 개인화 신호(선호 예산, 자주 고른 카테고리, 제외 키워드)

### B. 백엔드 SQLite (`DATA_DIR/cache.db`)
- **WAL 모드(`PRAGMA journal_mode=WAL`) + `busy_timeout=5000`** 적용으로 동시 요청에도 잠김·손상 방지.
- 테이블 2개:
  1. `meal_cache(query PK, payload, fetched_at)` — `maps places` 결과 24시간 캐시(API 한도 절약, 실패 시 기존 캐시 유지).
  2. `user_prefs(user_id PK, payload, updated_at)` — `X-User` 헤더 기준 사용자별 개인화 선호 저장(공유·스토어 사용자 간 데이터 격리).
- 모든 쓰기는 `INSERT OR REPLACE` + `conn.commit()` 원자 처리, `DATA_DIR`은 런타임 환경변수를 따른다.
- 조회 실패 시 **빈 배열로 기존 캐시를 덮어쓰지 않는다.**

---

## 3. 행동 연결 파이프라인

1. **앱 내 선택**: 선물 카드 탭 → `evt:<id>.turn` 즉시 저장(`saveDirect`).
2. **프롬프트 실행**: 하단 `🚀 피클과 바로 실행` 또는 앱 배지 탭 → `savePromptReq()`가 `req:latest` 기록 → 정적 `<a href="prompt:...">` 앵커로 피클 확인 시트 오픈.
   - 12개 정적 앵커 전부 61자 이내(`links_dropped` 제한 안전).
3. **자동 동기화 (30분 주기 `check.sh`)**:
   - `evt:*`, `cfg:paused`, `req:latest` 해시 비교 → 변경 시 즉시 깨움(`changes`).
   - `nag_style`별 D-day 윈도우(`gentle` D-1, `escalation` D-7·3·1·0, `countdown` D-14·7, `morning_call` D-0, `devil` D-7~0, `silent_memo` 일정만, `custom` 직접) 도래 시 중복 없이 1회 발송(`state/sent.json`).
   - `cfg:paused == "1"`이면 알림 건너뜀.

---

## 4. 이미지 · 카드 전략

| 구분 | 방식 | 비고 |
| --- | --- | --- |
| **캐릭터 (앙라미 / 악라미)** | 인라인 WebP (`IMG`) + 3D 클레이 `img/akrami-idle.webp`, `img/akrami-ring.webp` | 오프라인 즉시 로드 |
| **선물·식사·여행 썸네일** | 클레이 3D 카테고리 썸네일 5종(`gift-use`, `gift-food`, `gift-mood`, `gift-exp`, `gift-trip`) | 가볍고 일관된 톤, 7~9KB |
| **실시간 식당** | `maps places` 주소·평점·`maps_url` 표시 (외부 사진 핫링크 없음) | 스토어 정책·로딩 속도 안전 |
| **이미지·영상 카드 보내기** | `p-card-img` / `p-card-vid`로 피클이 제작해 채팅으로 전달 | 미니앱 내 무거운 렌더링 제거 |

---

## 5. 개인화 설계

1. **관계 기반 가중치**: `relation` (`partner` / `parent` / `kid` / `friend`) + 연락처 메모로 추천 정렬.
2. **이전 선택 히스토리**: 같은 `evt:<id>` 또는 같은 관계에서 골랐던 키워드(`turn.words`)를 `getHistoryHints()`로 다음 추천에 반영.
3. **선호도 저장 (`user_prefs` / `pref:*`)**: 자주 선택한 지역(`area`), 예산(`budget`), 카테고리(`cat`), 카드 말투를 누적해 다음 기본 필터로 자동 선택.
4. **피클 갱신 루프**: 기념일 D-14 또는 사용자가 `새로 추천받기` 요청 시, 피클이 위 신호 + 웹 검색 결과를 조합해 `feed:gifts` / `feed:meals`를 새로 채워 준다.
