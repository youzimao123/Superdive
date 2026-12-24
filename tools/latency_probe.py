"""Probe real-model step latency at different screenshot widths and stream modes.

This is diagnostic only: every request is a DRY-RUN preview (no action is executed).
Run from the project root:
    .venv\\Scripts\\python.exe tools\\latency_probe.py
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path

from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from superdive.capture import Frame, capture_once, enable_dpi_awareness  # noqa: E402
from superdive.config import load_dotenv  # noqa: E402
from superdive.planner import OpenAICompatiblePlanner  # noqa: E402


def frame_at_width(frame: Frame, width: int, quality: int = 78) -> Frame:
    image = Image.open(io.BytesIO(frame.jpeg)).convert("RGB")
    if image.width > width:
        height = max(1, round(image.height * width / image.width))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality)
    jpeg = buffer.getvalue()
    return Frame(
        index=frame.index, captured_at=time.time(), width=image.width, height=image.height,
        screen_width=frame.screen_width, screen_height=frame.screen_height, cursor=frame.cursor,
        digest=hashlib.blake2b(jpeg, digest_size=8).hexdigest(), jpeg=jpeg,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", default="打开浏览器并搜索 deep seek")
    parser.add_argument("--widths", default="1920,1280")
    parser.add_argument("--modes", default="stream,sync")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    enable_dpi_awareness()
    load_dotenv(ROOT / ".env")
    api_key = os.environ.get("SUPERDIVE_API_KEY", "").strip()
    model = os.environ.get("SUPERDIVE_MODEL", "").strip()
    base = os.environ.get("SUPERDIVE_BASE_URL", "").strip() or "https://api.openai.com/v1"
    if not api_key or not model:
        print("No real model configured in .env", file=sys.stderr)
        return 2
    widths = [int(item) for item in args.widths.split(",") if item.strip()]
    modes = [item.strip().lower() for item in args.modes.split(",") if item.strip()]
    raw = capture_once(index=0, max_width=max(widths), jpeg_quality=78)
    out_dir = ROOT / "runs"
    out_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    records = []
    print("model=%s base=%s task=%r" % (model, base, args.task))
    for width in widths:
        frame = frame_at_width(raw, width)
        for mode in modes:
            planner = OpenAICompatiblePlanner(
                base_url=base, model=model, api_key=api_key, timeout=args.timeout, stream=(mode == "stream"),
            )
            started = time.monotonic()
            error = None
            action = None
            try:
                action = planner.plan(args.task, frame, [], dry_run=True)
            except Exception as exc:
                error = "%s: %s" % (type(exc).__name__, str(exc)[:300])
            elapsed = round(time.monotonic() - started, 3)
            timing = dict(planner.last_timing)
            usage = dict(planner.last_usage) if isinstance(planner.last_usage, dict) else None
            record = {
                "width": width, "height": frame.height, "mode": mode, "elapsed": elapsed,
                "error": error, "action": action, "last_stream": planner.last_stream,
                "timing": timing, "usage": usage,
            }
            records.append(record)
            print("%5dx%-4d %-6s  wall=%5.2fs  stream=%-5s  timing=%s  usage=%s  action=%s%s" % (
                width, frame.height, mode, elapsed, planner.last_stream,
                json.dumps(timing, ensure_ascii=False), json.dumps(usage, ensure_ascii=False),
                json.dumps(action, ensure_ascii=False)[:160] if action else "-",
                ("  ERROR=" + error) if error else "",
            ))
            planner.close()
    out = out_dir / ("latency-probe-%s.json" % stamp)
    out.write_text(json.dumps({"task": args.task, "model": model, "records": records}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("saved:", out)
    return 0 if any(r["action"] for r in records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
