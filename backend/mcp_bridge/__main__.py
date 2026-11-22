"""실행 진입점: `python -m mcp_bridge` 또는 `uou-event-helper-mcp`(같은 venv의 스크립트).

환경변수
- UOU_EVENT_HELPER_MCP_LEVEL: read(기본) | draft — 도구 목록 범위(docs/mcp-design.md 9장)
- UOU_EVENT_HELPER_CONFIG_DIR: 앱 설정 폴더(session.json 위치). 없으면 앱과 같은 기본 위치

stdout은 MCP 프로토콜 전용이다. 시작할 때 프로토콜용 fd를 따로 복제해 두고 fd 1(stdout)을 stderr로 돌린다 —
어느 라이브러리가 print를 해도(C 확장 포함) 프로토콜 줄에 섞이지 않는다. 로그는 stderr로만 낸다.
"""
from __future__ import annotations

import logging
import os
import sys
from io import TextIOWrapper

ENV_LEVEL = "UOU_EVENT_HELPER_MCP_LEVEL"


def _protocol_streams() -> tuple[TextIOWrapper, TextIOWrapper]:
    """(stdin, 프로토콜 stdout). 이 뒤로 sys.stdout·fd 1은 stderr를 가리킨다."""
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    proto = TextIOWrapper(os.fdopen(proto_fd, "wb", buffering=0), encoding="utf-8", newline="\n",
                          write_through=True)
    stdin = TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    return stdin, proto


async def _serve(level: str) -> None:
    import anyio
    from mcp.server.stdio import stdio_server

    from mcp_bridge.server import build_server

    stdin, proto = _protocol_streams()
    server = build_server(level)
    low = server._mcp_server          # FastMCP.run_stdio_async와 같되, 프로토콜 stdout을 직접 넘긴다
    async with stdio_server(stdin=anyio.wrap_file(stdin), stdout=anyio.wrap_file(proto)) as (r, w):
        await low.run(r, w, low.create_initialization_options())


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="%(asctime)s uou-event-helper-mcp %(levelname)s %(name)s: %(message)s")
    try:
        import mcp  # noqa: F401
    except ImportError:
        from mcp_bridge.texts import install_bridge_message
        print(install_bridge_message(), file=sys.stderr)
        raise SystemExit(2) from None
    import anyio

    from mcp_bridge.server import parse_level
    level = parse_level(os.environ.get(ENV_LEVEL))
    try:
        anyio.run(_serve, level)
    except KeyboardInterrupt:      # pragma: no cover
        pass


if __name__ == "__main__":
    main()
