import os
import re
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
EVENT_NAME = os.environ.get("GITHUB_EVENT_NAME", "")

# Лимит: 6 500 BYN за 1 номер (2 взр.) = 13 000 BYN за 2 номера (4 взр.)
MAX_PRICE_PER_ROOM_BYN = 6500

# Расширенный белый список отелей Шарм-эль-Шейха без мелководья с хорошими отзывами
TARGET_HOTELS = {
    "Jaz Fanara": "Jaz Fanara Resort 4*+ (Рас-Ум-эль-Сид)",
    "Novotel": "Novotel Sharm El Sheikh 5* (Наама-Бей)",
    "Gafy": "Gafy Resort Aqua Park 4* (Наама-Бей)",
    "Movenpick": "Mövenpick Resort Sharm 5* (Наама-Бей)",
    "Mövenpick": "Mövenpick Resort Sharm 5* (Наама-Бей)",
    "Renaissance": "Renaissance Golden View 5* (Хадаба)",
    "Naama Bay Promenade": "Naama Bay Promenade 5* (Наама-Бей)",
    "Jaz Fayrouz": "Jaz Fayrouz Resort 4* (Наама-Бей)",
    "Jolie Ville": "Maritim Jolie Ville 5* (Наама-Бей)",
    "Stella Di Mare": "Stella Di Mare Beach 5* (Наама-Бей)",
    "Reef Oasis Blue Bay": "Reef Oasis Blue Bay 5* (Эль-Паша)",
    "Sunrise Arabian": "SUNRISE Arabian Beach 5* (Шаркс-Бей)",
    "Iberotel Palace": "Iberotel Palace 5* 16+ (Шарм-эль-Майя)",
}

# Все основные агрегаторы, туроператоры и витрины РБ (вылет из Минска)
SOURCES = [
    ("Sunny-days", "https://sunny-days.by/goryashchie-tury/egipet.html"),
    ("Sunny-days Шарм", "https://sunny-days.by"),
    ("Turmarket", "https://turmarket.by"),
    ("Holiday.by", "https://www.holiday.by/countries/Egypt/sharm_el_sheyh/tours/iz-minska/lastminute"),
    ("Softtour", "https://www.softtour.by/tour/country/egypt/hot/resort/sharm-el-sheikh/town/minsk"),
    ("Ростинг TG", "https://t.me/s/rosting"),
]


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

    budget_deals = []
    all_found = []
    seen_keys = set()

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
                matched_label = next(
                    (label for key, label in TARGET_HOTELS.items() if key.lower() in lower_text),
                    None,
                )
                if not matched_label:
                    continue

                # Ищем цену в BYN
                price_match = re.search(
                    r"(\d[\d\s]{2,5})\s*(?:BYN|руб|р\.)", block_text, re.IGNORECASE
                )
                if not price_match:
                    continue

                raw_price = int(re.sub(r"\s+", "", price_match.group(1)))
                if not (2200 <= raw_price <= 14000):
                    continue

                # Если на витрине указано "за чел." (как у Ростинга), умножаем на 2 для 1 номера
                is_per_person = bool(
                    re.search(r"(?:за\s*чел|/чел|на\s*человека)", lower_text)
                )
                room_price = raw_price * 2 if is_per_person else raw_price
                total_4_pax = room_price * 2

                unique_key = (matched_label, room_price, source_name)
                if unique_key in seen_keys:
                    continue
                seen_keys.add(unique_key)

                # Вытаскиваем количество ночей, если указано
                nights_match = re.search(r"(\d{1,2})\s*ноч", lower_text)
                nights_info = f" ({nights_match.group(1)} нч)" if nights_match else ""

                entry = (
                    f"🏨 <b>{matched_label}</b>{nights_info}\n"
                    f"💰 1 номер: <b>{room_price} BYN</b> | 4 чел (2 номера): <b>{total_4_pax} BYN</b>\n"
                    f"📌 Источник: <a href='{site_url}'>{source_name}</a>"
                )

                all_found.append((total_4_pax, entry))
                if room_price <= MAX_PRICE_PER_ROOM_BYN:
                    budget_deals.append((total_4_pax, entry))

        except Exception as e:
            print(f"Ошибка {source_name}: {e}")

    budget_deals.sort(key=lambda x: x[0])
    all_found.sort(key=lambda x: x[0])

    if budget_deals:
        items = [x[1] for x in budget_deals[:10]]
        send_telegram(
            "🔥 <b>Найдены туры из Минска в бюджет до 13 000 BYN (за 2 номера):</b>\n\n"
            + "\n\n".join(items)
        )
    elif EVENT_NAME in ("push", "workflow_dispatch"):
        if all_found:
            items = [x[1] for x in all_found[:10]]
            send_telegram(
                "📊 <b>Текущие предложения по вашим 10 отелям (пока выше 13 000 BYN на 4 чел.):</b>\n\n"
                + "\n\n".join(items)
                + "\n\nБот продолжает следить каждые 3 часа и сообщит, как только цена упадет ниже 13 000 BYN."
            )
        else:
            send_telegram(
                "✅ Проверка по 6 белорусским площадкам выполнена, но на статических витринах ваших 10 отелей сейчас нет в наличии. Продолжаю мониторить каждые 3 часа."
            )


if __name__ == "__main__":
    check_belarus_tours()
