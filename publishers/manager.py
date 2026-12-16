"""Phase 2 multi-platform publishing orchestrator (Instagram, Facebook, YouTube)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict


def publish_all(video_path: Path, story: dict) -> Dict[str, str]:
    """Publish an approved Reel to configured platforms.

    Phase 1 returns clear configuration status until Phase 2 platform tokens are added.
    """
    results: Dict[str, str] = {}
    caption = story.get("caption", story.get("title", ""))

    # Phase 2 hooks (implemented once user connects IG / FB / YT accounts)
    if os.getenv("META_ACCESS_TOKEN") and os.getenv("IG_USER_ID"):
        results["instagram"] = "READY_FOR_PHASE_2_META_PUBLISHER"
    else:
        results["instagram"] = "NOT_CONNECTED (Phase 2: set META_ACCESS_TOKEN + IG_USER_ID)"

    if os.getenv("META_ACCESS_TOKEN") and os.getenv("FB_PAGE_ID"):
        results["facebook"] = "READY_FOR_PHASE_2_FB_PUBLISHER"
    else:
        results["facebook"] = "NOT_CONNECTED (Phase 2: set META_ACCESS_TOKEN + FB_PAGE_ID)"

    if Path(os.getenv("YT_CLIENT_SECRETS", "client_secrets.json")).exists():
        results["youtube"] = "READY_FOR_PHASE_2_YT_PUBLISHER"
    else:
        results["youtube"] = "NOT_CONNECTED (Phase 2: add client_secrets.json)"

    _ = (video_path, caption)
    return results
