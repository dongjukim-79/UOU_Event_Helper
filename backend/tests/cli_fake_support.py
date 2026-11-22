"""CLI 공급자 시험용 가짜 프로세스 — CLIProvider._run이 쓰는 stdin·stdout·stderr 스트림 흉내."""
from __future__ import annotations

import asyncio


class FakeReader:
    def __init__(self, data: bytes = b"", hang: bool = False) -> None:
        self._data, self._pos, self._hang = data, 0, hang

    async def read(self, n: int = -1) -> bytes:
        if self._hang:
            await asyncio.sleep(10)
        if self._pos >= len(self._data):
            return b""
        end = len(self._data) if n < 0 else self._pos + n
        chunk = self._data[self._pos:end]
        self._pos += len(chunk)
        return chunk


class FakeWriter:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.closed = False

    def write(self, b: bytes) -> None:
        self.buf += b

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeCliProc:
    """stdout·stderr 바이트를 돌려주는 가짜. stdin_data = 표준 입력으로 받은 바이트."""
    pid = None

    def __init__(self, stdout: bytes = b"", stderr: bytes = b"", code: int = 0, hang: bool = False) -> None:
        self.returncode = code
        self.stdin = FakeWriter()
        self.stdout = FakeReader(stdout, hang)
        self.stderr = FakeReader(stderr)
        self.killed = False

    @property
    def stdin_data(self) -> bytes | None:
        return bytes(self.stdin.buf) if self.stdin.closed else None

    def kill(self) -> None:
        self.killed = True

    async def wait(self) -> int:
        return self.returncode
