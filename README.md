# ThemeFlow

Open-source A-share theme and opportunity tracking toolkit, published as two separate apps (Skeleton Crew layout).

| Folder | App |
| --- | --- |
| [`themeflow/`](themeflow/) | ThemeFlow engine: theme tracking, opportunity models, playbooks, notifications, scheduler. |
| [`telegram-bot/`](telegram-bot/) | Telegram bot: channel fetcher, history backfill, tracker and notifier. |

`telegram-bot/` imports engine modules from `themeflow/` (core.archive, llm.config_loader, opportunity.models, opportunity.notification, opportunity.stage_shadow, opportunity.watch_registry, opportunity.watermarks, opportunity.verification_queue). To run the bot, put both folders on `PYTHONPATH`. In the original single-folder layout the bot files sit inside the engine package, so merge `telegram-bot/` over `themeflow/` to restore it.

## Setup

1. Python 3.11+.
2. Copy `telegram-bot/configs/telegram_fetch.ini.example` to `telegram_fetch.local.ini` and fill in your own Telegram API credentials. Never commit it.
3. Keep LLM keys in local files or environment variables. They are git-ignored.

## Kiro

The `.kiro/` directory at the repository root holds the Kiro specs and steering used for this project.

## License

MIT, see [LICENSE](LICENSE).
