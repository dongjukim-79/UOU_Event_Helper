"""양식 묶음 API의 요청·응답 모양 중 contracts.py에 없는 것(이 패키지 안에서만 쓴다).

contracts.py의 TemplateBundle·BundleView·BundleOptions·OfficialHead는 그대로 쓴다.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.contracts import BundleOptions, BundleView, OfficialHead, TemplateBundle


class BundleCreate(BaseModel):
    """POST /api/bundles — 빈 묶음 또는 `from` 묶음 복제."""
    model_config = ConfigDict(populate_by_name=True)
    name: str = Field(min_length=1, max_length=60)
    from_: str | None = Field(default=None, alias="from")


class BundleUpdate(BaseModel):
    """PUT /api/bundles/{id} — 보낸 필드만 바꾼다."""
    name: str | None = Field(default=None, min_length=1, max_length=60)
    org_label: str | None = Field(default=None, max_length=60)
    dept_label: str | None = Field(default=None, max_length=60)
    funding_label: str | None = Field(default=None, max_length=60)
    options: BundleOptions | None = None
    official: OfficialHead | None = None
    clear_official: bool = False


class BundleDetail(BaseModel):
    bundle: TemplateBundle
    official: OfficialHead | None
    view: BundleView


class TextBody(BaseModel):
    text: str = Field(default="", max_length=20000)


class SkeletonView(BaseModel):
    module_id: str
    text: str                       # 지금 쓰이는 골격(덮어쓰기가 있으면 그것)
    default: str                    # 기본 골격(읽기 전용). 덮어쓸 수 없는 문서는 ""
    overridden: bool
    locked_reason: str | None = None   # 덮어쓸 수 없는 문서면 이유


class KindUploadResult(BaseModel):
    view: BundleView
    module_id: str
    missing_roles: list[str]        # 견본에 없는 역할(가까운 서식으로 대신), 화면용 이름
    warnings: list[str] = Field(default_factory=list)
    dropped_files: list[str] = Field(default_factory=list)          # 정제로 버린 파일(BinData·미리보기 등)
    removed_elements: dict[str, int] = Field(default_factory=dict)  # 정제로 지운 머리말·꼬리말·그림 등


class ImportResult(BaseModel):
    view: BundleView
    warnings: list[str] = Field(default_factory=list)


class PreviewKind(BaseModel):
    module_id: str
    label: str


class PreviewRequest(BaseModel):
    """POST /api/bundles/{id}/preview — 저장 전 값. 보내지 않은 칸은 저장된 값."""
    module_id: str = Field(min_length=1, max_length=40)
    options: BundleOptions | None = None
    official: OfficialHead | None = None
    use_template: bool = True       # 저장된 견본으로 그릴지(False면 기본 서식)


class PreviewPageView(BaseModel):
    part: str                       # '본문' | '붙임'
    svg: str


class PreviewView(BaseModel):
    module_id: str
    pages: list[PreviewPageView]
    total_pages: int                # 실제 쪽 수(화면에는 앞 몇 쪽만 보낼 수 있음)
    template: bool                  # 견본으로 그렸는가
    warnings: list[str] = Field(default_factory=list)
    cached: bool = False
