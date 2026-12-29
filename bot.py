import os
import re
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
EVENT_NAME = os.environ.get("GITHUB_EVENT_NAME", "")

MAX_PRICE_PER_ROOM_BYN = 6500
TARGET_HOTELS = [
    "jaz fanara",
    "movenpick",
    "mövenpick",
    "novotel",
    "gafy",
    "renaissance",
]


def send_telegram(text):
    tg_url = "https://api." + "telegram.org/bot" + BOT_TOKEN + "/sendMessage"
    r = requests.post(
        tg_url,
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=15,
    )
    print("Telegram response:", r.status_code, r.text)


def check_belarus_tours():
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
            " AppleWebKit/605.1.15"
        )
    }
    urls = [
        "https://sunny-days.by",
        "https://turmarket.by",
    ]

    found_deals = []

    for site_url in urls:
        try:
            resp = requests.get(site_url, headers=headers, timeout=20)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            for block in soup.find_all(["div", "tr", "article", "li"]):
                block_text = " ".join(block.get_text(" ", strip=True).split())
                if len(block_text) < 20 or len(block_text) > 400:
                    continue

                lower_text = block_text.lower()
                matched_hotel = next(
                    (h for h in TARGET_HOTELS if h in lower_text), None
                )
                if not matched_hotel:
                    continue

                price_match = re.search(
                    r"(\d[\d\s]{2,5})\s*(?:BYN|руб|р\.)", block_text, re.IGNORECASE
                )
                if price_match:
                    raw_price = int(re.sub(r"\s+", "", price_match.group(1)))
                    if 2500 <= raw_price <= MAX_PRICE_PER_ROOM_BYN:
                        deal_str = (
                            f"🏨 <b>{matched_hotel.upper()}</b>\n"
                            f"💰 1 номер: <b>{raw_price} BYN</b> | 4 чел: <b>{raw_price * 2} BYN</b>\n"
                            f"📄 {block_text[:150]}...\n"
                            f"🔗 <a href='{site_url}'>Открыть сайт</a>"
                        )
                        if deal_str not in found_deals:
                            found_deals.append(deal_str)
        except Exception as e:
            print(f"Ошибка {site_url}: {e}")

    if found_deals:
        unique_deals = list(dict.fromkeys(found_deals))[:8]
        send_telegram(
            "🔥 <b>Найдены туры до 13 000 BYN на 4 чел.:</b>\n\n"
            + "\n\n".join(unique_deals)
        )
    elif EVENT_NAME in ("push", "workflow_dispatch"):
        send_telegram(
            "✅ Связь работает! Проверка выполнена, но предложений по вашим отелям дешевле 13 000 BYN за 4 чел. на витринах сейчас нет. Бот проверяет базу каждые 3 часа."
        )


if __name__ == "__main__":
    check_belarus_tours()
