"""영수증 인식 — 실제 온프레미스 모델 회귀(선택 시험, docs/stage6-design.md 9장 '영수증 인식').

환경변수 UOU_EVENT_HELPER_ONPREM_RECEIPTS에 설정 JSON 경로를 주면 돈다(없으면 건너뜀). 설정 꼴:
  {"base_url": "http://<온프레미스>/v1", "model": "…", "provider_id": "dgx",
   "event_day": "YYYY-MM-DD", "org_biz_nos": ["##########"],
   "samples": [{"path": "<지어낸 영수증 파생본 .jpg 또는 텍스트 PDF>", "expect": {"doc_type": "…", "total": 0, "issued_date": "…"}}]}
키는 keyring(UOU_Event_Helper / provider:<provider_id>)에서 라우터 기본 경로로 읽는다(출력하지 않음).
표본은 지어낸 것만 쓴다. 주소가 온프레미스(학내·tailnet·사설망)가 아니면 실패한다 — 외부로 보내지 않는다.
판정: 원본·보통 사진은 기대 값과 같아야 하고, 기대와 다른 값이 나오면 그 기록은 검사에 걸려 비워져야 한다(기록 단위 처리).
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.accounting import receipts as rc
from app.contracts import ReceiptRecord, Settings
from app.llm import router
from app.llm.base import ProviderConfig
from app.llm.queue import ProviderQueue

CONF = os.environ.get("UOU_EVENT_HELPER_ONPREM_RECEIPTS")
pytestmark = [pytest.mark.onprem, pytest.mark.skipif(not CONF, reason="UOU_EVENT_HELPER_ONPREM_RECEIPTS 없음")]


async def test_onprem_receipts_regression():
    conf = json.loads(Path(CONF).read_text(encoding="utf-8"))
    cfg = ProviderConfig(id=conf.get("provider_id", "dgx"), kind="openai_compat", base_url=conf["base_url"],
                         model=conf["model"], timeout_s=120)
    assert cfg.locality == "onprem", "온프레미스 주소만 씁니다"
    s = Settings(providers=[cfg], default_provider=cfg.id)
    day = date.fromisoformat(conf["event_day"])
    ctx = rc.CheckContext(event_start=day, event_end=day, org_biz_nos=frozenset(conf.get("org_biz_nos", [])))
    q = ProviderQueue()
    now = datetime.now(timezone(timedelta(hours=9)))
    for sample in conf["samples"]:
        p = Path(sample["path"])
        req = (rc.build_request(text=rc.pdf_text(p.read_bytes())) if p.suffix.lower() == ".pdf"
               else rc.build_request(image_jpeg=p.read_bytes()))
        res = await router.generate(s, rc.MODULE, req, queue=q)
        x = rc.parse_extract(res.parsed, res.text)
        assert x is not None, p.name
        exp = sample["expect"]
        if exp.get("doc_type") == "payment_receipt":
            assert x.doc_type == "payment_receipt", p.name
            continue
        rec = ReceiptRecord(id="rc_onprem000001", kind="other_receipt", uploaded_at=now)
        rejected = rc.apply_extract(rec, x, ctx, method="vision", provider=cfg.id, model=res.model,
                                    elapsed_s=res.elapsed_s)
        eff = rc.effective(rec)
        for k, v in exp.items():
            got = getattr(eff, k)
            assert got == v or (rejected and got is None), (p.name, k)
