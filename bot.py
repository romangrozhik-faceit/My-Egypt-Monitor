import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()

HISTORY_FILE = "history.json"
CONFIG_FILE = "config.json"

DEFAULT_CONFIG = {
    "max_total_byn": 12000,
    "min_nights": 7,
    "only_ai": True,
    "last_update_id": 0,
    "last_scan_ts": 0,
}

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
    ("Sunny-days Шарм", "https://sunny-days.by"),
    ("Turmarket", "https://turmarket.by"),
    ("Holiday.by", "https://holiday.by"),
    ("Holiday.by Все", "https://holiday.by"),
    ("Softtour", "https://softtour.by"),
    ("Tury.by", "https://tury.by"),
    ("Podbortura.by", "https://podbortura.by"),
    ("Belturizm.by", "https://belturizm.by"),
    ("Coral Travel BY", "https://coral.by"),
    ("TEZ TOUR BY", "https://teztour.by"),
    ("Интерсити", "https://intercity.by"),
    ("Аэробелсервис", "https://abs.by"),
    ("Ростинг TG", "https://t.me"),
]

file_lock = threading.Lock()
is_scanning = False


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        pass


def start_web_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def load_json(path, default):
    with file_lock:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(default, dict):
                        merged = default.copy()
                        merged.update(data)
                        return merged
                    return data
            except Exception:
                pass
        return default.copy() if isinstance(default, dict) else default


def save_json(path, data):
    with file_lock:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


def get_menu_keyboard(cfg):
    ai_label = "🍽 Питание: Только AI" if cfg["only_ai"] else "🍽 Питание: Любое (AI/HB)"
    return {
        "keyboard": [
            [{"text": "🔍 Проверить туры сейчас"}, {"text": "⚙️ Текущие фильтры"}],
            [{"text": "💰 Лимит 11 000"}, {"text": "💰 Лимит 12 000"}, {"text": "💰 Лимит 13 000"}],
            [{"text": "🌙 От 7 ночей"}, {"text": "🌙 От 9 ночей"}, {"text": ai_label}],
            [{"text": "🏨 Белый список отелей"}],
        ],
        "resize_keyboard": True,
    }


def send_telegram(text, cfg):
    tg_url = "https://api." + "telegram.org/bot" + BOT_TOKEN + "/sendMessage"
    keyboard = get_menu_keyboard(cfg)
    for i in range(0, len(text), 4000):
        try:
            requests.post(
                tg_url,
                json={
                    "chat_id": CHAT_ID,
                    "text": text[i : i + 4000],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                    "reply_markup": keyboard,
                },
                timeout=15,
            )
        except Exception as e:
            print("Ошибка отправки в Telegram:", e)
def scan_tours(is_manual_request=False):
    global is_scanning
    if is_scanning:
        if is_manual_request:
            cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
            send_telegram("⏳ Поиск уже запущен, подождите пару секунд...", cfg)
        return

    is_scanning = True
    try:
        cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
        history = load_json(HISTORY_FILE, {})

        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15"
        }
        max_room_price = cfg["max_total_byn"] // 2
        min_nights = cfg["min_nights"]
        only_ai = cfg["only_ai"]

        new_or_cheaper = []
        all_matching = []
        seen_in_run = set()

        for source_name, site_url in SOURCES:
            try:
                resp = requests.get(site_url, headers=headers, timeout=25)
                if resp.status_code != 200:
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                for block in soup.find_all(["div", "tr", "article", "li"]):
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

                    has_good_meal = bool(
                        re.search(
                            r"\b(?:ai|uai|ual|all|ai\+|ultra|все включено|всё включено|ультра)\b",
                            lower_text,
                        )
                    )
                    has_low_meal = bool(
                        re.search(
                            r"\b(?:hb|bb|ro|fb|завтрак|полупансион|полный пансион)\b",
                            lower_text,
                        )
                    )

                    if only_ai and has_low_meal and not has_good_meal:
                        continue

                    is_ultra = bool(re.search(r"\b(?:uai|ual|ultra|ультра|ai\+)\b", lower_text))
                    if is_ultra:
                        meal_txt = "UAI (Ультра)"
                    elif has_good_meal:
                        meal_txt = "AI"
                    else:
                        meal_txt = "AI / уточнить"

                    nights_match = re.search(r"(\d{1,2})\s*ноч", lower_text)
                    nights_num = int(nights_match.group(1)) if nights_match else 0
                    if nights_num and nights_num < min_nights:
                        continue

                    price_match = re.search(r"(\d[\d\s]{2,5})\s*(?:BYN|руб|р\.)", block_text, re.IGNORECASE)
                    if not price_match:
                        continue

                    raw_price = int(re.sub(r"\s+", "", price_match.group(1)))
                    if not (2200 <= raw_price <= max_room_price):
                        continue

                    is_per_person = bool(re.search(r"(?:за\s*чел|/чел|на\s*человека)", lower_text))
                    room_price = raw_price * 2 if is_per_person else raw_price
                    if room_price > max_room_price:
                        continue

                    total_4_pax = room_price * 2
                    date_match = re.search(
                        r"(\d{1,2}\.\d{2}(?:\.\d{2,4})?|\d{1,2}\s+(?:янв|фев|мар|апр|мая|июн)[а-я]*)",
                        lower_text,
                    )
                    date_str = date_match.group(1) if date_match else "на сайте"

                    link_tag = block.find("a", href=True)
                    direct_url = urljoin(site_url, link_tag["href"]) if link_tag else site_url

                    deal_id = f"{hotel_label}|{nights_num}|{date_str}|{source_name}"
                    if deal_id in seen_in_run:
                        continue
                    seen_in_run.add(deal_id)

                    badge = "🚨 <b>ТОП!</b> " if is_top_pick else ""
                    nights_txt = f"{nights_num} нч" if nights_num else f"от {min_nights} нч"

                    card = (
                        f"{badge}🏨 <b>{hotel_label}</b>\n"
                        f"📅 Вылет: <b>{date_str}</b> | 🌙 <b>{nights_txt}</b> | 🍽 <b>{meal_txt}</b>\n"
                        f"💰 1 номер: <b>{room_price} BYN</b> | 4 чел: <b>{total_4_pax} BYN</b>\n"
                        f"🔗 <a href='{direct_url}'>Открыть тур ({source_name})</a>"
                    )

                    all_matching.append((total_4_pax, card))

                    old_price = history.get(deal_id)
                    if old_price is None or room_price <= old_price - 100:
                        diff_note = f" (📉 -{(old_price - room_price) * 2} BYN!)" if old_price else ""
                        new_or_cheaper.append((total_4_pax, card + diff_note))
                        history[deal_id] = room_price

            except Exception as e:
                print(f"Ошибка {source_name}: {e}")

        new_or_cheaper.sort(key=lambda x: x[0])
        all_matching.sort(key=lambda x: x[0])

        latest_cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
        latest_cfg["last_scan_ts"] = int(time.time())
        save_json(CONFIG_FILE, latest_cfg)
        save_json(HISTORY_FILE, history)

        if new_or_cheaper:
            items = [x[1] for x in new_or_cheaper[:10]]
            send_telegram(
                f"🔥 <b>Новые туры в бюджет до {latest_cfg['max_total_byn']} BYN (за 2 номера):</b>\n\n"
                + "\n\n".join(items),
                latest_cfg,
            )
        elif is_manual_request:
            items = [x[1] for x in all_matching[:10]]
            if items:
                send_telegram(
                    f"📊 <b>Актуальные предложения до {latest_cfg['max_total_byn']} BYN (от {min_nights} нч):</b>\n\n"
                    + "\n\n".join(items),
                    latest_cfg,
                )
            else:
                send_telegram(
                    f"🤷‍♂️ Под ваши фильтры (до <b>{latest_cfg['max_total_byn']} BYN</b>, от <b>{min_nights} нч</b>) подходящих туров сейчас нет.",
                    latest_cfg,
                )
    finally:
        is_scanning = False
def handle_text_command(text):
    cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
    force_scan = False
    reply = ""

    if text.isdigit() and 5000 <= int(text) <= 30000:
        cfg["max_total_byn"] = int(text)
        reply = f"✅ Установлен бюджет: <b>{cfg['max_total_byn']} BYN</b> (до {cfg['max_total_byn']//2} BYN/номер)."
        force_scan = True
    elif "Лимит 11 000" in text:
        cfg["max_total_byn"] = 11000
        reply = "✅ Лимит изменен на <b>11 000 BYN</b> (до 5 500 BYN/номер)."
        force_scan = True
    elif "Лимит 12 000" in text:
        cfg["max_total_byn"] = 12000
        reply = "✅ Лимит изменен на <b>12 000 BYN</b> (до 6 000 BYN/номер)."
        force_scan = True
    elif "Лимит 13 000" in text:
        cfg["max_total_byn"] = 13000
        reply = "✅ Лимит изменен на <b>13 000 BYN</b> (до 6 500 BYN/номер)."
        force_scan = True
    elif "От 7 ночей" in text:
        cfg["min_nights"] = 7
        reply = "✅ Длительность: <b>от 7 ночей</b>."
        force_scan = True
    elif "От 9 ночей" in text:
        cfg["min_nights"] = 9
        reply = "✅ Длительность: <b>от 9 ночей</b>."
        force_scan = True
    elif "Питание:" in text:
        cfg["only_ai"] = not cfg["only_ai"]
        mode = "Только AI (Всё включено)" if cfg["only_ai"] else "Любое (AI и HB)"
        reply = f"✅ Питание изменено: <b>{mode}</b>."
        force_scan = True
    elif "Проверить туры" in text or text == "/start":
        reply = "⏳ Проверяю туры по сайтам (займет 15–30 секунд)..."
        force_scan = True
    elif "Текущие фильтры" in text:
        ai_txt = "Только AI" if cfg["only_ai"] else "AI и HB"
        reply = (
            f"⚙️ <b>Активные настройки поиска:</b>\n"
            f"• Бюджет на 4 чел. (2 номера): <b>до {cfg['max_total_byn']} BYN</b>\n"
            f"• Макс. цена за 1 номер: <b>до {cfg['max_total_byn']//2} BYN</b>\n"
            f"• Длительность: <b>от {cfg['min_nights']} ночей</b>\n"
            f"• Питание: <b>{ai_txt}</b>\n\n"
            f"💡 <i>Можете просто отправить числом любую сумму (например, 11500).</i>"
        )
    elif "Белый список отелей" in text:
        unique_hotels = sorted(set(v[0] for v in TARGET_HOTELS.values()))
        reply = (
            "🏨 <b>Отслеживаемые отели:</b>\n\n"
            + "\n".join(f"• {h}" for h in unique_hotels)
        )
    else:
        return

    save_json(CONFIG_FILE, cfg)
    if reply:
        send_telegram(reply, cfg)
    if force_scan:
        threading.Thread(target=scan_tours, args=(True,), daemon=True).start()


def auto_scan_worker():
    while True:
        cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
        now = int(time.time())
        if (now - cfg.get("last_scan_ts", 0)) >= 10800:
            scan_tours(is_manual_request=False)
        time.sleep(60)


def main():
    tg_url = "https://api." + "telegram.org/bot" + BOT_TOKEN + "/getUpdates"
    cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
    offset = cfg.get("last_update_id", 0) + 1

    threading.Thread(target=start_web_server, daemon=True).start()
    threading.Thread(target=auto_scan_worker, daemon=True).start()

    print("Бот запущен 24/7 на Render и готов к мгновенным ответам!")
    while True:
        try:
            resp = requests.get(
                tg_url,
                params={"offset": offset, "timeout": 30},
                timeout=35,
            ).json()

            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                cfg = load_json(CONFIG_FILE, DEFAULT_CONFIG)
                cfg["last_update_id"] = upd["update_id"]
                save_json(CONFIG_FILE, cfg)

                msg = upd.get("message", {})
                if str(msg.get("chat", {}).get("id")) != str(CHAT_ID):
                    continue

                text = msg.get("text", "").strip()
                if text:
                    handle_text_command(text)

        except Exception as e:
            print("Ошибка соединения с Telegram:", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
