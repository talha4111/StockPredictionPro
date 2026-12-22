"""
Alım Noktası & Dönüş Avcısı — Otomatik Arka Plan Tarayıcı Betiği
ABD borsası açıkken (Pazartesi-Cuma 16:30 - 23:15 TSİ) periyodik olarak çalışır,
takip listesindeki hisseler ucuzluk bölgesine indiğinde veya dipten dönüş
başladığında Telegram'a anlaşılır, sade Türkçe ile bildirim gönderir.
"""
import argparse
from datetime import datetime, timezone
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from web.components.dip_hunter import scan_and_notify_all


def should_send_auto_summary(hour_utc: int) -> bool:
    """UTC 20:00-23:59 veya GitHub Actions gecikmesiyle 00:00-05:59 penceresine sarkan kapanis taramalarinda True doner."""
    return hour_utc >= 20 or hour_utc < 6


def main():
    parser = argparse.ArgumentParser(description="StockPredictionPro Alım Avcısı Tarayıcı")
    parser.add_argument("--force", action="store_true", help="Durum değişmese bile tüm hisseleri Telegram'a gönder")
    parser.add_argument("--daily-summary", action="store_true", help="Günlük özet mesajını zorla gönder")
    parser.add_argument(
        "--auto-daily-summary",
        action="store_true",
        help="UTC 20:00-05:59 kapanış penceresinde günde 1 kez özet gönder",
    )
    args = parser.parse_args()

    if os.getenv("GITHUB_ACTIONS") == "true" and (
        not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID")
    ):
        print("[TELEGRAM ERROR] GitHub Secrets içinde TELEGRAM_BOT_TOKEN veya TELEGRAM_CHAT_ID eksik!")
        sys.exit(1)

    send_summary = bool(
        args.daily_summary or (args.auto_daily_summary and should_send_auto_summary(datetime.now(timezone.utc).hour))
    )

    print(f"=== StockPredictionPro Alım Avcısı Taraması Başladı (daily_summary={send_summary}) ===")
    results = scan_and_notify_all(force_notify=args.force, send_daily_summary=send_summary)
    for r in results:
        print(
            f"[{r['symbol']}] Fiyat: ${r['current_price']:.2f} | "
            f"Durum: {r['state_badge']} | "
            f"1. Alım Yeri: ${r['zone1_low']:.2f}-${r['zone1_high']:.2f}"
        )
    print(f"=== Tarama Tamamlandı ({len(results)} hisse incelendi) ===")


if __name__ == "__main__":
    main()
