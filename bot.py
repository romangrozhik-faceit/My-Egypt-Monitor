import os
import re
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

MAX_PRICE_PER_ROOM_BYN = 6500  # Лимит на 1 номер (чтобы 2 номера <= 13 000 BYN)
TARGET_HOTELS = [
    "jaz fanara",
    "movenpick",
    "mövenpick",
    "novotel",
    "gafy",
    "renaissance",
]


def send_telegram(text):
    url = f"https://telegram.org{BOT_TOKEN}/sendMessage"
    requests.post(
        url,
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=15,
    )


def check_belarus_tours():
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15"
        )
    }
    # Проверяем витрину актуальных туров из Минска в Шарм-эль-Шейх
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
            text_blocks = soup.find_all(["div", "tr", "article", "li"])

            for block in text_blocks:
                block_text = " ".join(block.get_text(" ", strip=True).split())
                if len(block_text) < 20 or len(block_text) > 400:
                    continue

                lower_text = block_text.lower()
                matched_hotel = next(
                    (h for h in TARGET_HOTELS if h in lower_text), None
                )
                if not matched_hotel:
                    continue

                # Ищем цену в BYN (например: 4 563 BYN или 5100 руб)
                price_match = re.search(
                    r"(\d[\d\s]{2,5})\s*(?:BYN|руб|р\.)", block_text, re.IGNORECASE
                )
                if price_match:
                    raw_price = int(re.sub(r"\s+", "", price_match.group(1)))
                    # Отсекаем случайные цифры и проверяем попадание в бюджет
                    if 2500 <= raw_price <= MAX_PRICE_PER_ROOM_BYN:
                        total_4_pax = raw_price * 2
                        deal_str = (
                            f"🏨 <b>{matched_hotel.upper()}</b>\n"
                            f"💰 1 номер: <b>{raw_price} BYN</b> | 4 чел (2 номера): <b>{total_4_pax} BYN</b>\n"
                            f"📄 Детали: {block_text[:160]}...\n"
                            f"🔗 <a href='{site_url}'>Открыть витрину</a>"
                        )
                        if deal_str not in found_deals:
                            found_deals.append(deal_str)
        except Exception as e:
            print(f"Ошибка при проверке {site_url}: {e}")

    if found_deals:
        unique_deals = list(dict.fromkeys(found_deals))[:8]
        message = (
            "🔥 <b>Найдены предложения по вашим отелям (до 13 000 BYN на 4 чел.):</b>\n\n"
            + "\n\n".join(unique_deals)
        )
        send_telegram(message)
    else:
        # При ручном тесте пришлет отчет, что бот работает, но цен ниже порога пока нет
        print("Подходящих предложений дешевле 13 000 BYN сейчас не найдено.")


if __name__ == "__main__":
    check_belarus_tours()
