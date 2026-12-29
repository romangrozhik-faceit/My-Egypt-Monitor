import os
import json
import time
import threading
import re
from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
from bs4 import BeautifulSoup

# ================= НАСТРОЙКИ ИЗ ПЕРЕМЕННЫХ ОКРУЖЕНИЯ =================
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = str(os.environ.get("CHAT_ID", "")).strip()
PORT = int(os.environ.get("PORT", 10000))

TG_API_BASE = "https://" + "api.telegram.org" + "/bot"

CONFIG_FILE = "config.json"
HISTORY_FILE = "history.json"

# ================= ЖЕСТКИЕ КРИТЕРИИ ФИЛЬТРАЦИИ =================
DEFAULT_BUDGET = 12000          # Бюджет по умолчанию (BYN на 4 взр / 2 номера)
MIN_TOTAL_PRICE = 5000          # Защита от мусорных цифр (минимум 2500 BYN за 1 номер)
MIN_NIGHTS = 7                  # Строго от 7 ночей
MIN_STARS = 4                   # Строго от 4 звезд и выше
VALID_MEALS = ["AI", "UAI", "UAL", "ALL", "ВСЕ ВКЛЮЧЕНО", "ВСЁ ВКЛЮЧЕНО", "УЛЬТРА"]
TARGET_RESORTS = ["шарм", "sharm", "хургад", "hurghada", "макади", "makadi", "сахл", "sahl"]

# Белый список (15 проверенных отелей под ваши критерии: пляж, еда, балконы, без браслетов)
WHITELIST_KEYWORDS = [
    # Шарм-эль-Шейх (9 отелей)
    "jaz fanara", "movenpick", "mövenpick", "novotel sharm",
    "reef oasis blue bay", "sentido reef oasis", "sunrise diamond",
    "iberotel palace", "monte carlo sharm",
    # Хургада и Макади (6 отелей)
    "sunrise crystal bay", "steigenberger aldau", "steigenberger pure",
    "pickalbatros citadel", "albatros citadel",
    "desert rose", "sunrise royal makadi"
]

MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": "🔄 Обновить список"}, {"text": "💰 Задать бюджет"}]
    ],
    "resize_keyboard": True
}

is_scanning = False
waiting_for_budget = False

# ================= ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ =================
def load_json(filename, default):
    if os.path.exists(filename):
        try:
            with open(filename, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default

def save_json(filename, data):
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def get_budget():
    config = load_json(CONFIG_FILE, {"max_price": DEFAULT_BUDGET})
    return int(config.get("max_price", DEFAULT_BUDGET))

def set_budget(new_price):
    config = load_json(CONFIG_FILE, {})
    config["max_price"] = int(new_price)
    save_json(CONFIG_FILE, config)

def send_telegram(text, reply_markup=MAIN_KEYBOARD):
    if not BOT_TOKEN or not CHAT_ID:
        return
    url = f"{TG_API_BASE}{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        requests.post(url, json=payload, timeout=15)
    except Exception as e:
        print(f"Ошибка сети Telegram: {e}")

# ================= ПРОВЕРКА КРИТЕРИЕВ ТУРА =================
def is_whitelisted(hotel_name):
    name_low = hotel_name.lower()
    return any(kw in name_low for kw in WHITELIST_KEYWORDS)

def extract_stars(hotel_name, raw_stars=None):
    if raw_stars:
        try:
            return int(re.sub(r"\D", "", str(raw_stars)))
        except ValueError:
            pass
    match = re.search(r"([1-5])\s*(?:\*|★|зв|star)", hotel_name.lower())
    if match:
        return int(match.group(1))
    return 0

def check_tour_valid(tour, max_budget):
    if tour["price"] < MIN_TOTAL_PRICE or tour["price"] > max_budget:
        return False
    if tour["nights"] < MIN_NIGHTS:
        return False
    stars = extract_stars(tour["hotel"], tour.get("stars"))
    if stars < MIN_STARS and not is_whitelisted(tour["hotel"]):
        return False
    meal_upper = str(tour["meal"]).upper()
    if not any(m in meal_upper for m in VALID_MEALS):
        return False
    location_low = (tour.get("resort", "") + " " + tour["hotel"]).lower()
    if not any(r in location_low for r in TARGET_RESORTS):
        return False
    return True
# ================= ПАРСИНГ ИСТОЧНИКОВ =================
def parse_line_or_card(text, link, source_name, resort_hint="", allow_default_ai=False, default_type="✈️ Авиатур (Обычный)"):
    text_clean = re.sub(r"\s+", " ", text).strip()
    text_low = text_clean.lower()

    if any(city in text_low for city in ["из москвы", "вылет из мск", "из спб", "из питера"]):
        return None

    if re.search(r"\b(?:bb|hb|fb|ro|завтрак|полупансион)\b", text_low):
        return None

    byn_match = re.search(r"(\d[\d\s]{2,6})\s*(?:byn|бел\.?\s*руб|р\.|руб)", text_low)
    usd_match = re.search(r"(?:от\s*)?(\d[\d\s]{2,5})\s*(?:usd|\$)", text_low)

    if byn_match:
        raw_price = int(re.sub(r"\s+", "", byn_match.group(1)))
    elif usd_match:
        raw_price = int(int(re.sub(r"\s+", "", usd_match.group(1))) * 3.25)
    else:
        return None

    if raw_price < 2200:
        return None

    if any(k in text_low for k in ["за 1 чел", "за человека", "1/2 dbl", "на человека", "/чел"]):
        total_price = raw_price * 4
        one_room_price = raw_price * 2
    elif raw_price < 7500 or "на двоих" in text_low:
        one_room_price = raw_price
        total_price = raw_price * 2
    else:
        total_price = raw_price
        one_room_price = raw_price // 2

    nights_match = re.search(r"(\d{1,2})\s*(?:ноч|нч)", text_low)
    nights = int(nights_match.group(1)) if nights_match else 7

    hotel_match = re.search(r"([A-Za-z0-9&\-\(\)\s\'\.]{3,55}?\s*[45]\s*(?:\*|★|зв)\+?)", text_clean)
    if hotel_match:
        hotel_name = hotel_match.group(1).strip(" -–—•|🏨✨🔥,")
        hotel_name = re.sub(r"^(?:египет|шарм-эль-шейх|хургада)[,\s\-]+", "", hotel_name, flags=re.I)
        stars_m = re.search(r"([45])", hotel_name)
        stars = int(stars_m.group(1)) if stars_m else 4
    else:
        stars_m = re.search(r"([45])\s*(?:\*|★|зв)", text_clean)
        stars = int(stars_m.group(1)) if stars_m else (5 if is_whitelisted(text_clean) else 0)
        hotel_name = re.split(r"(?:вылет|цена|от\s*\d|\d+\s*ноч|\d+\s*нч|горящий тур)", text_clean, flags=re.I)[0][:60].strip(" -–—•|🏨✨🔥,")

    if len(hotel_name) < 4:
        return None

    if any(x in text_low for x in ["uai", "ual", "ультра", "ultra"]):
        meal = "UAI (Ультра)"
    elif any(x in text_low for x in ["ai", "all", "всё включено", "все включено"]):
        meal = "AI"
    elif allow_default_ai:
        meal = "AI (уточнить на сайте)"
    else:
        meal = ""

    combined_loc = (resort_hint + " " + text_low)
    if any(x in combined_loc for x in ["хургад", "hurghada", "макади", "makadi", "сахл", "sahl", "эль гуна", "сома бей", "desert rose", "albatros palace", "citadel", "crystal bay"]):
        resort = "Хургада"
    elif any(x in combined_loc for x in ["шарм", "sharm", "наама", "рас-ум", "шаркс", "набк", "хадаба", "эль-паша", "charmillion", "domina", "cyrene", "continental plaza"]):
        resort = "Шарм-эль-Шейх"
    else:
        resort = resort_hint

    if "горящ" in text_low:
        tour_type = "🔥 Горящий тур"
    elif "ранн" in text_low:
        tour_type = "📅 Раннее бронирование"
    else:
        tour_type = default_type

    return {
        "id": f"{source_name}_{hotel_name}_{total_price}_{nights}",
        "hotel": hotel_name,
        "resort": resort,
        "nights": nights,
        "stars": stars,
        "meal": meal,
        "price": total_price,
        "one_room": one_room_price,
        "tour_type": tour_type,
        "source": source_name,
        "link": link
    }
def scrape_web_page(item):
    source_name, base_url, page_url, r_hint, tour_type = item
    found = []
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}
    try:
        resp = requests.get(page_url, headers=headers, timeout=14)
        if resp.status_code != 200:
            return found
        soup = BeautifulSoup(resp.text, "html.parser")
        for block in soup.find_all(["div", "article", "li", "tr"]):
            txt = block.get_text(" ", strip=True)
            if 30 < len(txt) < 550 and re.search(r"\d[\d\s]{3,6}\s*(?:byn|бел\.?\s*руб|руб|р\.|\$|usd)", txt, re.I):
                a_tag = block.find("a", href=True)
                link = a_tag["href"] if a_tag else page_url
                if link.startswith("/"):
                    link = base_url + link
                elif not link.startswith("http"):
                    link = page_url
                parsed = parse_line_or_card(txt, link, source_name, r_hint, allow_default_ai=True, default_type=tour_type)
                if parsed:
                    found.append(parsed)
    except Exception as e:
        print(f"Ошибка сайта {source_name}: {e}")
    return found

def scrape_tg_channel(item):
    source_name, url = item
    found = []
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"}
    try:
        resp = requests.get(url, headers=headers, timeout=12)
        if resp.status_code != 200:
            return found
        soup = BeautifulSoup(resp.text, "html.parser")
        for msg_wrap in soup.find_all("div", class_="tgme_widget_message"):
            text_el = msg_wrap.find("div", class_="tgme_widget_message_text")
            if not text_el:
                continue
            full_text = text_el.get_text("\n", strip=True)
            full_low = full_text.lower()

            post_resort = ""
            if any(x in full_low for x in ["хургад", "макади", "сахл"]):
                post_resort = "Хургада"
            elif any(x in full_low for x in ["шарм", "наама", "рас-ум"]):
                post_resort = "Шарм-эль-Шейх"

            if not post_resort:
                continue

            tg_type = "🔥 Горящий тур (TG)" if "горящ" in full_low else ("📅 Раннее бронирование (TG)" if "ранн" in full_low else "✈️ Авиатур (TG)")
            post_link = msg_wrap.get("data-post", "")
            direct_link = ("https://" + "t.me/" + post_link) if post_link else url.replace("/s/", "/")

            lines = [ln.strip() for ln in full_text.split("\n") if len(ln.strip()) > 15]
            found_in_lines = 0
            for line in lines:
                if re.search(r"\d{3,5}\s*(?:byn|р\.|руб|usd|\$)", line, re.I):
                    enriched = line
                    if not re.search(r"\d+\s*(?:ноч|нч)", line, re.I):
                        nm = re.search(r"(\d{1,2}\s*(?:ноч|нч))", full_low)
                        if nm:
                            enriched += f" {nm.group(1)}"
                    if not re.search(r"(?:uai|ai|все включено|всё включено|ультра)", line, re.I):
                        if "ультра" in full_low or "uai" in full_low:
                            enriched += " UAI"
                        elif "всё включено" in full_low or "все включено" in full_low or " ai" in full_low:
                            enriched += " AI"
                    parsed = parse_line_or_card(enriched, direct_link, source_name, post_resort, allow_default_ai=False, default_type=tg_type)
                    if parsed:
                        found.append(parsed)
                        found_in_lines += 1

            if found_in_lines == 0:
                parsed = parse_line_or_card(full_text, direct_link, source_name, post_resort, allow_default_ai=False, default_type=tg_type)
                if parsed:
                    found.append(parsed)
    except Exception as e:
        print(f"Ошибка канала {source_name}: {e}")
    return found

def fetch_tours():
    p = "https://"
    web_sources = [
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/", "", "🏷 Акция / Витрина"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/goryashchie-tury/", "", "🔥 Горящий тур"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/tury-v-egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/aviaturi/egipet.html", "", "✈️ Авиатур (Обычный)"),
        ("Sunny-days", p + "sunny-days.by", p + "sunny-days.by/rannee-bronirovanie/egipet.html", "", "📅 Раннее бронирование"),
        ("Turmarket", p + "turmarket.by", p + "turmarket.by/", "", "🏷 Витрина"),
        ("Turmarket", p + "turmarket.by", p + "turmarket.by/tury/egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Holiday.by", p + "www.holiday.by", p + "www.holiday.by/tours/otdyh-v-egipte-vse-vklucheno-iz-minska-goryashie", "", "🔥 Горящий тур"),
        ("Holiday.by", p + "www.holiday.by", p + "www.holiday.by/tours/egypt", "", "✈️ Авиатур (Обычный)"),
        ("Softtour", p + "softtour.by", p + "softtour.by/tury-v-egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Tury.by", p + "tury.by", p + "tury.by/tours/egypt", "", "✈️ Авиатур (Обычный)"),
        ("Belturizm", p + "belturizm.by", p + "belturizm.by/tury-v-egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Podbortura", p + "podbortura.by", p + "podbortura.by/egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Интерсити", p + "intercity.by", p + "intercity.by/countries/egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Ростинг", p + "rosting.by", p + "rosting.by/countries/egypt/", "", "✈️ Авиатур (Обычный)"),
        ("TravelHouse", p + "th.by", p + "th.by/tours/egypt/", "", "✈️ Авиатур (Обычный)"),
        ("Alltour", p + "alltour.by", p + "alltour.by/tury-v-egipet/", "", "✈️ Авиатур (Обычный)"),
        ("Travel.by", p + "travel.by", p + "travel.by/tours/egypt", "", "✈️ Авиатур (Обычный)")
    ]

    tg_web = p + "t.me" + "/s/"
    tg_sources = [
        ("TEZ TOUR BY", tg_web + "teztourby"),
        ("Ростинг TG", tg_web + "rosting_by"),
        ("Coral BY TG", tg_web + "coraltravel_by"),
        ("Интерсити TG", tg_web + "intercity_by"),
        ("Аэробелсервис TG", tg_web + "belservice_by"),
        ("Softtour TG", tg_web + "softtour_by"),
        ("TH.BY Горящие", tg_web + "travelhouse_minsk"),
        ("Горящие Минск", tg_web + "travelby"),
        ("Белтурист TG", tg_web + "beltourizm"),
        ("Санни Холидейз", tg_web + "sunnyholidays_by")
    ]

    tours = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        for res in executor.map(scrape_web_page, web_sources):
            tours.extend(res)
        for res in executor.map(scrape_tg_channel, tg_sources):
            tours.extend(res)

    unique = {}
    for t in tours:
        key = f"{t['hotel'].lower()[:25]}_{t['price']}_{t['nights']}"
        if key not in unique:
            unique[key] = t
    return list(unique.values())
# ================= ОСНОВНОЙ ЦИКЛ ПРОВЕРКИ =================
def run_scan(manual=False):
    global is_scanning
    if is_scanning:
        if manual:
            send_telegram("⏳ Поиск уже запущен, подождите пару секунд...")
        return

    is_scanning = True
    try:
        max_budget = get_budget()
        history = load_json(HISTORY_FILE, [])
        all_tours = fetch_tours()

        valid_tours = [t for t in all_tours if check_tour_valid(t, max_budget)]
        new_tours = [t for t in valid_tours if t["id"] not in history]

        if new_tours:
            for tour in new_tours:
                badge = "🚨 <b>ТОП! (Белый список)</b>\n" if is_whitelisted(tour["hotel"]) else ""
                one_room = tour.get("one_room", tour["price"] // 2)
                t_type = tour.get("tour_type", "✈️ Авиатур (Обычный)")
                msg = (
                    f"{badge}"
                    f"🏨 <b>{tour['hotel']}</b> ({tour['resort']})\n"
                    f"📌 Тип: <b>{t_type}</b>\n"
                    f"🌙 Ночей: <b>{tour['nights']} нч</b> | 🍽 <b>{tour['meal']}</b>\n"
                    f"💰 1 номер: {one_room} BYN | 4 чел: <b>{tour['price']} BYN</b>\n"
                    f"🔗 <a href='{tour['link']}'>Открыть тур ({tour['source']})</a>"
                )
                send_telegram(msg)
                history.append(tour["id"])

            save_json(HISTORY_FILE, history[-500:])
        elif manual:
            send_telegram(
                f"🤷‍♂️ Под ваши фильтры (до <b>{max_budget} BYN</b>, от <b>7 ночей</b>, "
                f"от <b>4★</b>, питание от <b>AI</b>, Шарм и Хургада) новых туров сейчас нет."
            )
    finally:
        is_scanning = False

# ================= TELEGRAM LONG POLLING =================
def telegram_polling():
    global waiting_for_budget
    offset = 0
    while True:
        try:
            url = f"{TG_API_BASE}{BOT_TOKEN}/getUpdates"
            resp = requests.get(url, params={"offset": offset, "timeout": 30}, timeout=35)
            data = resp.json()

            if not data.get("ok"):
                print(f"Ошибка getUpdates: {data}")
                time.sleep(5)
                continue

            for update in data.get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = msg.get("text", "").strip()

                if not text or (CHAT_ID and chat_id != CHAT_ID):
                    continue

                if text == "/start":
                    waiting_for_budget = False
                    send_telegram(
                        f"👋 <b>Бот мониторинга туров готов!</b>\n\n"
                        f"📌 <b>Активные критерии:</b>\n"
                        f"• Направления: <b>Шарм-эль-Шейх и Хургада</b> (из Минска)\n"
                        f"• Отели: <b>от 4★ и выше</b> (белый список помечается 🚨 ТОП!)\n"
                        f"• Питание: <b>от AI (Всё включено) и выше</b>\n"
                        f"• Длительность: <b>от 7 ночей</b>\n"
                        f"• Текущий бюджет: <b>до {get_budget()} BYN</b>"
                    )

                elif text == "🔄 Обновить список":
                    waiting_for_budget = False
                    send_telegram("🔍 Сканирую 11 сайтов РБ и 10 Telegram-каналов...")
                    threading.Thread(target=run_scan, args=(True,), daemon=True).start()

                elif text == "💰 Задать бюджет":
                    waiting_for_budget = True
                    send_telegram(
                        f"Текущий лимит: <b>{get_budget()} BYN</b>.\n"
                        f"Отправьте в чат новую сумму цифрами (например: 12500):"
                    )

                elif text.replace(" ", "").isdigit():
                    new_val = int(text.replace(" ", ""))
                    if 3000 <= new_val <= 100000:
                        set_budget(new_val)
                        waiting_for_budget = False
                        send_telegram(f"✅ Новый бюджет установлен: <b>до {new_val} BYN</b>.")
                    else:
                        send_telegram("⚠️ Введите корректную сумму в BYN (например, 12000).")

                elif waiting_for_budget:
                    send_telegram("⚠️ Пожалуйста, введите бюджет только цифрами (например, 12000).")

        except Exception as e:
            print(f"Ошибка polling: {e}")
            time.sleep(5)

# ================= ПЛАНИРОВЩИК (РАЗ В СУТКИ) =================
def background_scheduler():
    while True:
        run_scan(manual=False)
        time.sleep(24 * 60 * 60)

# ================= HTTP-СЕРВЕР ДЛЯ RENDER / UPTIMEROBOT =================
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Bot is running!")

    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    print("Запуск бота...")
    threading.Thread(target=telegram_polling, daemon=True).start()
    threading.Thread(target=background_scheduler, daemon=True).start()

    server = HTTPServer(("0.0.0.0", PORT), HealthHandler)
    print(f"HTTP server started on port {PORT}")
    server.serve_forever()
