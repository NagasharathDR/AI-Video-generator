"""CLI entry point to render a 9:16 animated Reel MP4 from story.json."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from audio_engine import build_audio_track
from renderer import render_video
from verify_story import VerificationError, verify_story, write_verification_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Render an animated Instagram Reel from story.json")
    parser.add_argument("--story", default="story.json", help="Path to story JSON file")
    parser.add_argument("--out", default="output/reel.mp4", help="Output MP4 path")
    parser.add_argument("--previews", action="store_true", help="Save sample preview PNG frames")
    parser.add_argument("--verify-only", action="store_true", help="Run news verification gate without rendering")
    parser.add_argument("--allow-stale", action="store_true", help="Allow verification timestamps older than 36 hours")
    args = parser.parse_args()

    story_path = Path(args.story).resolve()
    story = json.loads(story_path.read_text(encoding="utf-8"))

    out_mp4 = Path(args.out).resolve()

    # Safety Gate: refuse to generate audio/video unless story is reverified
    try:
        report_lines = verify_story(story, allow_stale=args.allow_stale)
    except VerificationError as exc:
        raise SystemExit(f"VERIFICATION_BLOCKED: {exc}")

    report_path = out_mp4.parent / "verification_report.txt"
    write_verification_report(report_lines, report_path)
    print(f"VERIFICATION_PASSED: {report_path}")
    if args.verify_only:
        return

    work_dir = out_mp4.parent / "_work"

    wav_path, total_duration, scene_audios, voice_env = build_audio_track(
        scenes=story["scenes"],
        voice=story.get("voice", "en-IN-NeerjaExpressiveNeural"),
        rate=story.get("rate", "+5%"),
        work_dir=work_dir,
        story=story,
    )

    preview_dir = out_mp4.parent if args.previews else None
    render_video(
        story=story,
        scene_audios=scene_audios,
        total_duration=total_duration,
        mixed_wav=wav_path,
        out_mp4=out_mp4,
        voice_env=voice_env,
        preview_dir=preview_dir,
    )

    caption_path = out_mp4.parent / "caption.txt"
    caption_path.write_text(story.get("caption", ""), encoding="utf-8")

    print(f"RENDER_COMPLETE: {out_mp4}")
    print(f"DURATION_SECONDS: {total_duration:.2f}")
    print(f"CAPTION_FILE: {caption_path}")


if __name__ == "__main__":
    main()
