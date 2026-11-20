"""양식 묶음(docs/stage2-design.md 4장) — 저장소·정제·골격 검사·zip·API.

생성·내보내기 쪽이 쓰는 입구:
    BundleStore(config_dir).resolve(bundle_id) -> ResolvedBundle
        .template_path(module) / .guide(module) / .skeleton(module) / .official() / .options / .sha256
"""
from app.bundles.store import BUILTIN_ID, BundleError, BundleStore, ResolvedBundle, tree_sha256

__all__ = ["BUILTIN_ID", "BundleError", "BundleStore", "ResolvedBundle", "tree_sha256"]
