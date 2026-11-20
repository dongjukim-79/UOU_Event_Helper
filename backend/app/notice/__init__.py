"""3단계 참석자 안내 메일·문자 — `notice`(docs/stage3-design.md 3-5, 6-6, 7-2).

글 문서(doc_kind='message')로 2단계 문서 기계(생성·저장·검사·사용자 수정본 보호·바뀜 표시)를 그대로 쓴다.
검토·재작성은 없다. AI는 대상군별 공통 문안의 인사·안내·부탁 문장만 쓰고, 사실 줄·문의처·보내는 사람은
고정 블록(코드), 받는 사람 칸(〔받는분〕·〔좌석〕)과 받는 사람 목록은 명단에서 코드가 만든다. 명단 값은 AI에 가지 않는다.

- prompt: 대상군별 출력 골격·지침 값(prompting.values.build_values가 부름)
- blocks: 〔안내:사실〕·〔안내:좌석〕·〔안내:주차〕·〔안내:문의〕·〔안내:발신〕(blocks.generators.build_blocks가 부름)
- text: 문서 구획 읽기·공통 문안·받는 사람별 채우기·문자 바이트
- recipients: 대상군·골라 보내기·거르개·제외 규칙
- service: 화면 묶음·받는 사람 목록·CSV 내보내기(private/outputs/notice/)
- api: 라우터(통합 갈래가 main.py에 등록)
문서 검사의 'message' 프로필 규칙은 app.checks.message.

외부 import는 늦게(필요할 때) 한다 — prompting·blocks가 이 패키지를 함수 안에서 부르므로 순환을 피한다.
"""
