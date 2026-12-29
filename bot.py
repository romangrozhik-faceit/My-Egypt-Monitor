import json
import os
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
EVENT_NAME = os.environ.get("GITHUB_EVENT_NAME", "")

MAX_PRICE_PER_ROOM_BYN = 6500  # Лимит: 13 000 BYN за 2 номера (4 чел.)
MIN_NIGHTS = 7                 # Минимум ночей (можно поставить 8 или 9)
ONLY_ALL_INCLUSIVE = True      # Отсекать туры с питанием только завтрак/ужин (HB/BB)
HISTORY_FILE = "history.json"

TARGET_HOTELS = {
    "Jaz Fanara": ("Jaz Fanara Resort 4*+ (Рас-Ум-эль-Сид)", True),
    "Novotel": ("Novotel Sharm El Sheikh 5* (Наама-Бей)", True),
    "Gafy": ("Gafy Resort Aqua Park 4* (Наама-Бей)", False),
    "Movenpick": ("Mövenpick Resort Sharm 5* (Наама-Бей)", True),
    "Mövenpick": ("Mövenpick Resort Sharm 5* (Наама-Бей)", True),
    "Renaissance": ("Renaissance Golden View 5* (Хадаба)", False),
    "Naama Bay Promenade": ("Naama Bay Promenade 5* (Наама-Бей)", False),
    "Jaz Fayrouz": ("Jaz Fayrouz Resort 4* (Наама-Бей)", False),
    "Jolie Ville": ("Maritim Jolie Ville 5* (Наама-Бей)", False),
    "Stella Di Mare": ("Stella Di Mare Beach 5* (Наама-Бей)", True),
    "Reef Oasis Blue Bay": ("Reef Oasis Blue Bay 5* (Эль-Паша)", True),
    "Sunrise Arabian": ("SUNRISE Arabian Beach 5* (Шаркс-Бей)", True),
    "Iberotel Palace": ("Iberotel Palace 5* 16+ (Шарм-эль-Майя)", True),
}

SOURCES = [
    ("Sunny-days", "https://sunny-days.by"),
    ("Sunny-days Главная", "https://sunny-days.by"),
    ("Turmarket", "https://turmarket.by"),
    ("Holiday.by", "https://holiday.by"),
    ("Softtour", "https://softtour.by"),
    ("Ростинг TG", "https://t.me"),
]


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def save_history(data):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def send_telegram(text):
    tg_url = "https://api." + "telegram.org/bot" + BOT_TOKEN + "/sendMessage"
    for i in range(0, len(text), 4000):
        requests.post(
            tg_url,
            json={
                "chat_id": CHAT_ID,
                "text": text[i : i + 4000],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )


def check_belarus_tours():
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
            " AppleWebKit/605.1.15"
        )
    }

    history = load_history()
    new_or_cheaper_deals = []
    all_current_deals = []
    seen_in_run = set()

    for source_name, site_url in SOURCES:
        try:
            resp = requests.get(site_url, headers=headers, timeout=25)
            if resp.status_code != 200:
                continue

            soup = BeautifulSoup(resp.text, "html.parser")
            blocks = soup.find_all(["div", "tr", "article", "li"])

            for block in blocks:
                block_text = " ".join(block.get_text(" ", strip=True).split())
                if len(block_text) < 15 or len(block_text) > 450:
                    continue

                lower_text = block_text.lower()
                matched_info = next(
                    (info for key, info in TARGET_HOTELS.items() if key.lower() in lower_text),
                    None,
                )
                if not matched_info:
                    continue

                hotel_label, is_top_pick = matched_info

                # Отсекаем полупансион (HB) и завтраки (BB), если включен фильтр AI
                if ONLY_ALL_INCLUSIVE and re.search(r"\b(?:hb|bb|ro|завтрак|полупансион)\b", lower_text):
                    if not re.search(r"\b(?:ai|uai|все включено|всё включено)\b", lower_text):
                        continue

                # Проверяем количество ночей
                nights_match = re.search(r"(\d{1,2})\s*ноч", lower_text)
                nights_num = int(nights_match.group(1)) if nights_match else 0
                if nights_num and nights_num < MIN_NIGHTS:
                    continue

                # Ищем цену
                price_match = re.search(
                    r"(\d[\d\s]{2,5})\s*(?:BYN|руб|р\.)", block_text, re.IGNORECASE
                )
                if not price_match:
                    continue

                raw_price = int(re.sub(r"\s+", "", price_match.group(1)))
                if not (2200 <= raw_price <= MAX_PRICE_PER_ROOM_BYN):
                    continue

                is_per_person = bool(re.search(r"(?:за\s*чел|/чел|на\s*человека)", lower_text))
                room_price = raw_price * 2 if is_per_person else raw_price
                if room_price > MAX_PRICE_PER_ROOM_BYN:
                    continue

                total_4_pax = room_price * 2

                # Ищем дату вылета (например 14.01 или 20 января)
                date_match = re.search(
                    r"(\d{1,2}\.\d{2}(?:\.\d{2,4})?|\d{1,2}\s+(?:янв|фев|мар|апр|мая|июн)[а-я]*)",
                    lower_text,
                )
                date_str = date_match.group(1) if date_match else "уточнить на сайте"

                # Ищем прямую ссылку на карточку отеля внутри блока
                link_tag = block.find("a", href=True)
                direct_url = urljoin(site_url, link_tag["href"]) if link_tag else site_url

                deal_id = f"{hotel_label}|{nights_num}|{date_str}|{source_name}"
                if deal_id in seen_in_run:
                    continue
                seen_in_run.add(deal_id)

                badge = "🚨 <b>ТОП-ОТЕЛЬ!</b> " if is_top_pick else ""
                nights_txt = f"{nights_num} нч" if nights_num else "от 7 нч"

                card = (
                    f"{badge}🏨 <b>{hotel_label}</b>\n"
                    f"📅 Вылет: <b>{date_str}</b> | 🌙 <b>{nights_txt}</b> | 🍽 AI\n"
                    f"💰 1 номер: <b>{room_price} BYN</b> | 4 чел (2 номера): <b>{total_4_pax} BYN</b>\n"
                    f"🔗 <a href='{direct_url}'>Открыть тур ({source_name})</a>"
                )

                all_current_deals.append((total_4_pax, card))

                # Проверяем, новый ли это тур или цена упала минимум на 100 BYN
                old_price = history.get(deal_id)
                if old_price is None or room_price <= old_price - 100:
                    diff_note = f" (📉 подешевел на {(old_price - room_price) * 2} BYN!)" if old_price else ""
                    new_or_cheaper_deals.append((total_4_pax, card + diff_note))
                    history[deal_id] = room_price

        except Exception as e:
            print(f"Ошибка {source_name}: {e}")

    save_history(history)

    new_or_cheaper_deals.sort(key=lambda x: x[0])
    all_current_deals.sort(key=lambda x: x[0])

    if new_or_cheaper_deals:
        items = [x[1] for x in new_or_cheaper_deals[:10]]
        send_telegram(
            "🔥 <b>Новые или подешевевшие туры из Минска (до 13 000 BYN на 4 чел.):</b>\n\n"
            + "\n\n".join(items)
        )
    elif EVENT_NAME == "workflow_dispatch":
        # Если запустили вручную — покажем текущую сводку даже без новых изменений
        items = [x[1] for x in all_current_deals[:10]]
        if items:
            send_telegram(
                "📊 <b>Актуальная сводка (новых снижений цены за 3 часа не было):</b>\n\n"
                + "\n\n".join(items)
            )


if __name__ == "__main__":
    check_belarus_tours()
