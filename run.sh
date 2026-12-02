#!/bin/sh
cd "$(dirname "$0")" && docker compose up -d --build && docker compose ps && echo "[OK] ربات اجرا شد — مشاهده لاگ زنده: docker compose logs -f telegram_bot"
