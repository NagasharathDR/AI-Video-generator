"""Hugging Face Spaces (Gradio) entrypoint keeping Vibe Pettige Telegram Bot running 24/7."""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime
from typing import Optional

from publishers.manager import get_connection_status
from telegram_bot import BotController, IST, TelegramClient, create_controller, run_polling

_START_LOCK = threading.Lock()
_CONTROLLER: Optional[BotController] = None
_TG_CLIENT: Optional[TelegramClient] = None
_BOT_THREAD: Optional[threading.Thread] = None
_BOT_ERROR: str = ""


def _bot_worker(controller: BotController, tg: TelegramClient) -> None:
    global _BOT_ERROR
    while True:
        try:
            _BOT_ERROR = ""
            run_polling(controller, tg)
        except Exception as exc:
            _BOT_ERROR = str(exc)
            print(f"[APP] Bot polling exited ({exc}); restarting in 10s...", flush=True)
            time.sleep(10)


def start_bot_daemon() -> Optional[BotController]:
    """Ensure exactly one Telegram bot polling thread is running in this process."""
    global _CONTROLLER, _TG_CLIENT, _BOT_THREAD, _BOT_ERROR
    with _START_LOCK:
        if _CONTROLLER is None:
            controller, tg = create_controller()
            _CONTROLLER = controller
            _TG_CLIENT = tg
        if _TG_CLIENT is None:
            _BOT_ERROR = "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in Space Secrets."
            return _CONTROLLER
        if _BOT_THREAD is None or not _BOT_THREAD.is_alive():
            _BOT_THREAD = threading.Thread(
                target=_bot_worker,
                args=(_CONTROLLER, _TG_CLIENT),
                daemon=True,
                name="vibe-pettige-bot",
            )
            _BOT_THREAD.start()
        return _CONTROLLER


def build_status_markdown() -> str:
    """Return non-sensitive live status summary for the Gradio health page."""
    ctrl = _CONTROLLER
    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    channels = get_connection_status()
    ch_lines = "\n".join(f"- **{k.title()}**: `{v.split()[0]}`" for k, v in channels.items())
    if ctrl is None:
        return f"### Bot Status\n- **State:** Initializing...\n- **Time:** {now_ist}\n\n#### Publishing Channels\n{ch_lines}"
    alive = bool(_BOT_THREAD and _BOT_THREAD.is_alive())
    err_note = f"\n- **Last Notice:** `{_BOT_ERROR}`" if _BOT_ERROR else ""
    return (
        f"### Vibe Pettige Bot V5 — {'ONLINE' if alive else 'WAITING FOR SECRETS'}\n"
        f"- **Time:** {now_ist}\n"
        f"- **Stage:** {ctrl.current_stage}\n"
        f"- **Busy:** {ctrl.busy}\n"
        f"- **Voice Preset:** `{ctrl.voice_mode}`\n"
        f"- **Template:** `{ctrl.template_mode}`\n"
        f"- **End AD Enabled:** {bool(ctrl.ad_config.get('enabled'))}{err_note}\n\n"
        f"#### Publishing Channels\n{ch_lines}"
    )


def main() -> None:
    import gradio as gr

    start_bot_daemon()
    with gr.Blocks(title="Vibe Pettige Bot V5") as demo:
        gr.Markdown("# Vibe Pettige Bot V5\nControl & video generation run via Telegram (`/start`, `/new`, `/status`).")
        status_md = gr.Markdown(build_status_markdown)
        refresh_btn = gr.Button("Refresh Status")
        refresh_btn.click(fn=build_status_markdown, outputs=status_md)

    port = int(os.getenv("PORT") or os.getenv("GRADIO_SERVER_PORT") or "7860")
    demo.launch(server_name="0.0.0.0", server_port=port)


if __name__ == "__main__":
    main()
