"""행사 저장소 오류. 메시지는 화면에 그대로 보여줄 수 있는 한국어."""
from __future__ import annotations


class NotFound(Exception):
    """해당 id의 행사가 행사 루트에 없음."""

    def __init__(self, message: str = "행사를 찾을 수 없습니다.") -> None:
        super().__init__(message)


class RevisionConflict(Exception):
    """읽은 뒤에 다른 곳에서 event.json이 바뀜 — 덮어쓰지 않는다."""

    def __init__(
        self,
        message: str = "다른 곳에서 행사 정보가 먼저 바뀌었습니다. 다시 불러온 뒤 저장해 주세요.",
    ) -> None:
        super().__init__(message)


class NewerSchema(ValueError):
    """더 새 버전의 앱이 저장한 event.json — 이 앱은 읽지 못한다(앱 업데이트 필요).

    ValueError를 상속해 1단계의 `except ValueError` 경로도 그대로 잡는다.
    """

    def __init__(self, version: int, supported: int, event_id: str | None = None) -> None:
        self.version = version
        self.supported = supported
        self.event_id = event_id   # 파일에서 읽은 id(있으면). id로 직접 열 때 '앱 업데이트 필요'를 알리려고 둔다
        super().__init__(
            f"더 새 버전의 앱에서 만든 행사입니다(schema_version {version}, 이 앱은 {supported}까지 읽음). "
            "앱을 업데이트해 주세요"
        )


class NeedsUpdate(Exception):
    """id로 연 행사가 더 새 버전의 앱이 저장한 것 — 없는 행사(404)로 보이지 않게 409로 알린다.

    NewerSchema와 달리 ValueError가 아니다: `except ValueError`로 묶인 다른 경로에 섞이지 않게.
    """

    def __init__(self, cause: NewerSchema, folder: str) -> None:
        self.folder = folder
        super().__init__(f"앱 업데이트 필요 — {cause}")
