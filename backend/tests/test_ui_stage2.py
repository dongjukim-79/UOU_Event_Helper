"""화면(ui) 단위가 기대는 백엔드 응답 — 이름 후보 확인 없음(D4), 내보낸 PDF inline 미리보기.

값은 모두 지어낸 것이다.
"""
from __future__ import annotations

from pipeline_fixtures import env, mem_keyring  # noqa: F401 — 픽스처
from pipeline_support import SHARING

BODY = {"extra_instruction": "발표 소개는 홍길동 교수 순서로 한다"}


async def test_generate_has_no_mask_check(env):
    """D4: 이름 후보 확인(422 mask_check)이 없다 — 이름처럼 보이는 글이 있어도 바로 받는다."""
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    r = await env.client.post(f"/api/events/{eid}/docs/plan/generate", json=BODY)
    assert r.status_code == 202
    r = await env.client.post(f"/api/events/{eid}/budget/suggest", json=BODY)
    assert r.status_code == 202


async def test_pipeline_errors_have_no_detail(env):
    eid = await env.create_event({k: v for k, v in SHARING.items() if k != "program"}, "공유회")
    r = await env.client.post(f"/api/events/{eid}/docs/scenario/generate", json={})
    assert r.status_code == 422 and r.json()["code"] == "invalid"
    assert "detail" not in r.json()


async def test_generate_all_does_not_skip_for_names(env):
    env.settings(default_provider="claude")
    eid = await env.create_event(SHARING)
    r = await env.client.post(f"/api/events/{eid}/generate-all", json={**BODY, "modules": ["plan"]})
    assert r.status_code == 200
    assert len(r.json()["jobs"]) == 1 and r.json()["skipped"] == {}


def _export_dir(env, eid: str, module: str):
    folder = next(p for p in env.root.iterdir() if p.is_dir())
    out = folder / f"outputs/{module}/exports"
    out.mkdir(parents=True, exist_ok=True)
    return folder, out


async def test_file_inline_only_for_pdf(env):
    eid = await env.create_event(SHARING)
    folder, out = _export_dir(env, eid, "plan")
    (out / "가상.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    (out / "가상.hwpx").write_bytes(b"PK\x03\x04")
    base = f"/api/events/{eid}/docs/plan/files"

    r = await env.client.get(f"{base}/가상.pdf", params={"inline": "1"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["x-content-type-options"] == "nosniff"

    r = await env.client.get(f"{base}/가상.pdf")
    assert r.headers["content-disposition"].startswith("attachment")

    # PDF가 아니면 inline을 줘도 내려받기
    r = await env.client.get(f"{base}/가상.hwpx", params={"inline": "1"})
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")


async def test_file_inline_keeps_traversal_block(env):
    eid = await env.create_event(SHARING)
    folder, _ = _export_dir(env, eid, "plan")
    (folder / "event_secret.pdf").write_bytes(b"%PDF-1.4\n")
    r = await env.client.get(f"/api/events/{eid}/docs/plan/files/..%2F..%2F..%2Fevent_secret.pdf",
                             params={"inline": "1"})
    assert r.status_code == 404
