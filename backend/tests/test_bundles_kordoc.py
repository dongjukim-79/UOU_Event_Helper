"""양식 묶음 × 실제 kordoc 실측 시험(G 첫 작업). kordoc·Node가 없으면 건너뛴다.

확인하는 것(docs/stage2-design.md 4-3, 11장):
- 정제본으로 `--template`을 줘도 원본 견본과 같은 서식(header.xml·쪽 여백)이 입혀진다.
- 정제하지 않은 견본은 머리말·꼬리말 글과 작성 날짜를 결과 HWPX로 넘긴다(정제가 필요한 이유).
- 정제본은 결과에 견본의 본문·작성자 흔적을 남기지 않는다.
- pack build 역할 표(없는 역할)가 묶음에 남는다.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest

from app.bundles import kordoc_adapter
from app.bundles.store import BundleStore

pytestmark = pytest.mark.skipif(not kordoc_adapter.available(), reason="kordoc·Node 없음")

SAMPLE_MD = """# 가상 연구성과 공유회 개최 계획(안)

## 추진 배경

□ 학내 연구성과를 나누고 가상협업 과제를 발굴하기 위함

ㅇ 전년도 가상 설문에서 교류 요구가 높게 나타남

- 응답자 다수가 정기 교류 자리를 요청함

## 소요 예산

| 항목 | 단가(원) | 수량 | 금액(원) | 비고 |
| --- | --- | --- | --- | --- |
| 다과비 | 5,000 | 40 | 200,000 | 1인 기준 |
| 합계 | | | 200,000 | |
"""

DOC_MD = """# 시험 행사 계획(안)

## 1. 행사 개요

□ 일시: 2027\\. 3. 18.(목) 14:00

ㅇ 장소: 예시관 세미나실
"""

LEAKS = ["가상작성자", "머리말가상인물", "꼬리말내선", "2026-01-02T03:04:05", "가상협업"]


def _kordoc(*args: str) -> None:
    r = kordoc_adapter.run_kordoc(list(args), timeout=60)
    assert r.returncode == 0, r.stderr[-500:]


def _inject(src: bytes) -> bytes:
    """kordoc이 만든 견본에 한글 저장본처럼 머리말·꼬리말·작성자 메타데이터·그림 파일을 심는다(지어낸 값)."""
    zin = zipfile.ZipFile(io.BytesIO(src))
    files = {n: zin.read(n) for n in zin.namelist() if not n.endswith("/")}
    hpf = files["Contents/content.hpf"].decode()
    hpf = re.sub(r"<opf:metadata>", '<opf:metadata><opf:title>가상작성자 제목</opf:title>'
                 '<opf:meta name="creator" content="text">가상작성자</opf:meta>'
                 '<opf:meta name="CreatedDate" content="text">2026-01-02T03:04:05Z</opf:meta>', hpf, count=1)
    files["Contents/content.hpf"] = hpf.encode()
    sub = ('<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="TOP" linkListIDRef="0" '
           'linkListNextIDRef="0" textWidth="0" textHeight="0" hasTextRef="0" hasNumRef="0"><hp:p id="0" '
           'paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
           '<hp:t>{}</hp:t></hp:run></hp:p></hp:subList>')
    hf = ('<hp:ctrl><hp:header id="1" applyPageType="BOTH">' + sub.format("머리말가상인물 010-0000-1111")
          + '</hp:header></hp:ctrl><hp:ctrl><hp:footer id="2" applyPageType="BOTH">'
          + sub.format("꼬리말내선 9876") + '</hp:footer></hp:ctrl>')
    sec = files["Contents/section0.xml"].decode()
    sec, n = re.subn(r"(</hp:secPr>)", r"\1" + hf.replace("\\", "\\\\"), sec, count=1)
    assert n == 1
    files["Contents/section0.xml"] = sec.encode()
    files["BinData/image1.png"] = b"\x89PNG fake"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), files.pop("mimetype"), compress_type=zipfile.ZIP_STORED)
        for name, b in files.items():
            z.writestr(name, b, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _parts(path: Path) -> dict[str, bytes]:
    z = zipfile.ZipFile(path)
    return {n: z.read(n) for n in z.namelist() if not n.endswith("/")}


@pytest.fixture(scope="module")
def secret_template(tmp_path_factory) -> bytes:
    d = tmp_path_factory.mktemp("tpl")
    (d / "s.md").write_text(SAMPLE_MD, encoding="utf-8")
    out = d / "s.hwpx"
    _kordoc("generate", str(d / "s.md"), "-o", str(out), "--preset", "보고서",
            "--fonts", "body=맑은 고딕", "--pt", "13", "--line-spacing", "180")
    return _inject(out.read_bytes())


def test_sanitized_template_keeps_format_and_drops_leaks(tmp_path: Path, secret_template: bytes):
    store = BundleStore(tmp_path / "config")
    b = store.create("실측")
    r = store.put_kind(b.id, "plan", secret_template, "견본.hwpx")
    assert not any("역할 표" in w for w in r.warnings), r.warnings
    view = store.view(b.id)
    assert "plan" in view.missing_roles                     # pack build 역할 표가 남음
    assert (store.root / b.id / "roles" / "plan.json").is_file()
    assert store.get(b.id).kordoc_version

    clean = store.template_path(b.id, "plan")
    raw = tmp_path / "raw.hwpx"
    raw.write_bytes(secret_template)
    md = tmp_path / "doc.md"
    md.write_text(DOC_MD, encoding="utf-8")
    out_raw, out_clean = tmp_path / "out_raw.hwpx", tmp_path / "out_clean.hwpx"
    _kordoc("generate", str(md), "-o", str(out_raw), "--template", str(raw))
    _kordoc("generate", str(md), "-o", str(out_clean), "--template", str(clean))
    a, c = _parts(out_raw), _parts(out_clean)

    # 서식은 같다: 글꼴·문단·크기(header.xml)와 쪽 여백
    assert a["Contents/header.xml"] == c["Contents/header.xml"]
    margin = re.compile(rb"<hp:margin[^>]*>")
    assert margin.search(a["Contents/section0.xml"]).group(0) == margin.search(c["Contents/section0.xml"]).group(0)
    assert "맑은 고딕" in c["Contents/header.xml"].decode()

    # 정제하지 않으면 머리말·꼬리말·작성 날짜가 결과로 넘어간다 — 그래서 정제가 필요하다
    raw_blob = b"".join(a.values()).decode("utf-8", "replace")
    assert "머리말가상인물" in raw_blob and "꼬리말내선" in raw_blob and "2026-01-02T03:04:05" in raw_blob
    clean_blob = b"".join(c.values()).decode("utf-8", "replace")
    for s in LEAKS:
        assert s not in clean_blob, s
    assert "시험 행사 계획(안)" in clean_blob               # 내용은 새 원고 것


def test_kordoc_pack_alone_leaves_footer_text(tmp_path: Path, secret_template: bytes):
    """kordoc pack build의 자체 정제만으로는 꼬리말 글이 남는다(우리 정제를 먼저 거쳐야 하는 이유)."""
    raw = tmp_path / "raw.hwpx"
    raw.write_bytes(secret_template)
    r = kordoc_adapter.run_kordoc(["pack", "build", str(raw), "--name", "x", "--kind", "report",
                                   "-o", str(tmp_path / "x.kpack"), "--json"], timeout=60)
    assert r.returncode == 0
    with zipfile.ZipFile(tmp_path / "x.kpack") as z:
        inner = zipfile.ZipFile(io.BytesIO(z.read("kinds/report.hwpx")))
    texts = b"".join(inner.read(n) for n in inner.namelist()).decode("utf-8", "replace")
    assert "꼬리말내선" in texts or "머리말가상인물" in texts


def test_validate_passes_on_sanitized(tmp_path: Path, secret_template: bytes):
    store = BundleStore(tmp_path / "config")
    b = store.create("검증")
    store.put_kind(b.id, "press", secret_template, "견본.hwpx")
    r = kordoc_adapter.run_kordoc(["validate", str(store.template_path(b.id, "press"))], timeout=60)
    assert r.returncode == 0, (r.stdout + r.stderr)[-500:]


def test_cli_not_searched_globally(monkeypatch):
    """전역 kordoc(버전 섞임)은 쓰지 않는다 — 앱 고정 설치본이나 환경변수 경로만."""
    monkeypatch.setenv(kordoc_adapter.ENV_CLI, "/nonexistent/cli.js")
    assert kordoc_adapter.cli_path() is None
