#نقطة البداية (Entry Point) — حجمه الصغير معناه إنه ملف تجميع وتشغيل فقط (Bootstrap) بيقرأ الإعدادات ويقوم البوت.
"""Entry point: `python -m linkedin_agent`."""
#Bootstrap


import logging
import sys

from .bot import Bot
from .config import ConfigError, load_settings


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        sys.exit(2)
    Bot(settings).run()


if __name__ == "__main__":
    main()
