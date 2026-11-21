"""행사도우미 MCP 커넥터 다리(docs/mcp-design.md 8장).

Claude 데스크톱·Claude Code가 stdio로 띄우는 얇은 MCP 서버다. 규칙·판정은 모두 이미 떠 있는 행사도우미 앱이
하고, 이 다리는 HTTP 손님으로 허용 목록 안의 경로만 부른다.

- 의존: 공식 `mcp` Python SDK(선택 의존성 `[mcp]`), httpx, platformdirs. **`app.*`는 import하지 않는다**
  (tests/test_mcp_bridge.py의 AST 시험이 막는다). 앱 코드가 바뀌어도 판정은 늘 지금 켜진 앱이 한다.
- stdout은 MCP 프로토콜 전용이다. 로그는 stderr로만 낸다(__main__이 fd 1을 stderr로 돌린다).
- 앱 주소·토큰은 호출마다 `<config_dir>/session.json`에서 다시 읽는다. 토큰은 로그·결과·오류에 싣지 않는다.
"""

__version__ = "0.1.0"
