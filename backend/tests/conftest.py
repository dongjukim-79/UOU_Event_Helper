"""시험 공통 — create_app이 거는 모듈 수준 훅(app.pipeline.hooks)이 다음 시험으로 새지 않게 시험마다 비운다."""
from __future__ import annotations

import pytest

from app.changes import doc as changes_doc
from app.changes import pages as changes_pages
from app.changes import promo as changes_promo
from app.docs import store as ds


def _reset() -> None:
    from app.modules import registry
    ds.BUNDLE_OPTIONS = None
    ds.EXTRA_DATES = None
    changes_doc.BUNDLE_HASHER = None
    changes_doc.BLOCK_HASHERS.clear()
    changes_promo.SETTINGS = None
    changes_pages.PAGE_SETTINGS = None
    registry.set_preview_modules(())   # 7단계 '미리 써 보기 모듈'(프로세스 전역)이 다음 시험으로 새지 않게


@pytest.fixture(autouse=True)
def _isolated_app_dirs(monkeypatch, tmp_path_factory):
    """3단계 시작 훅(명단 원본 캐시 정리·주차 저널 맞추기)이 사용자의 실제 앱 캐시·데이터 폴더를 건드리지 않게
    시험마다 임시 폴더로 돌린다. 시험이 따로 정하면 그 값이 이긴다."""
    base = tmp_path_factory.mktemp("appdirs")
    monkeypatch.setenv("UOU_EVENT_HELPER_CACHE_DIR", str(base / "cache"))
    monkeypatch.setenv("UOU_EVENT_HELPER_PARKING_DATA_DIR", str(base / "parking"))


@pytest.fixture(autouse=True)
def _clean_module_hooks():
    _reset()
    yield
    _reset()
