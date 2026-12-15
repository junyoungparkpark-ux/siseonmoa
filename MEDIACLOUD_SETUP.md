# 핵심 10개 언론사 Media Cloud 진단

목표는 조선·중앙·동아·한겨레·경향, KBS·MBC·SBS·JTBC, 연합뉴스의 확보입니다. 이 목록은 공식 순위가 아닌 시선모아의 운영상 우선순위입니다.

1. https://search.mediacloud.org/ 에서 무료 계정을 만들고 로그인합니다. 계정에서 API 키를 확인합니다.
2. https://github.com/junyoungparkpark-ux/siseonmoa/settings/secrets/actions 에서 New repository secret을 누르고 이름 MEDIACLOUD_API_KEY, 값은 발급받은 키로 저장합니다. 공개 코드, 채팅, 스크린샷에 키를 넣지 않습니다.
3. Actions > Media Cloud core outlet coverage > Run workflow. 매 3시간 예약 실행도 설정되어 있습니다. 한 번에 5개 매체까지 최근 3일 날짜 범위의 검색 건수를 점검합니다.
4. mediacloud-status.json에는 집계 건수, 검색 기간, 오류 상태만 기록됩니다. directory_no_match는 검색 조건에서 등록원을 찾지 못한 것이며, 전체 서비스에 없다는 뜻이 아닙니다. no_recent_matches도 발행량이 0이라는 뜻이 아닙니다.
5. 결과가 확인되면 실제 기사 제목·링크·발행/색인 시각과 수집 지연을 추가 검증하고, 기사 메타데이터의 공개 재사용 권한을 확인한 후 뉴스 목록에 연결합니다. 기존 34개 매체는 이 단계에서 삭제하지 않습니다.

공식 API: https://www.mediacloud.org/documentation/search-api-guide
공식 약관: https://www.mediacloud.org/legal/media-cloud-terms-of-use
기본 할당량: https://www.mediacloud.org/documentation/faqs
