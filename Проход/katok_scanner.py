# -*- coding: utf-8 -*-
# Каток — контроль прохода (турникет). Локальное приложение сканера.
# QR-сканер (USB HID-клавиатура, напр. Newland FM430) «печатает» содержимое
# QR-кода и Enter; приложение отправляет JWT на hook валидации CRM «+1»
# (POST /hooks/katok/validate, Bearer api_key из config.ini) и показывает
# вердикт. Реле пока не подключено — турникет эмулируется экраном:
# полоса «ТУРНИКЕТ: ОТКРЫТ/ЗАКРЫТ» + зелёный/красный экран + звук.

import configparser
import datetime as dt
import http.cookiejar
import json
import marshal
import os
import queue
import re
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.parse
import urllib.request
import winsound
import zlib

# В собранном exe (PyInstaller) файлы лежат рядом с exe, а не во временной папке
if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(BASE, "config.ini")
LOG = os.path.join(BASE, "scan.log")
PIDFILE = os.path.join(BASE, "app.pid")


def process_alive(pid):
    """Жив ли процесс с таким pid (Windows)."""
    import ctypes
    SYNCHRONIZE = 0x00100000
    h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, 0, pid)
    if h:
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    return False


def key_ok():
    """Ключ сканера вписан по-настоящему: непустой и без кириллицы.
    Шаблон из config.ini.example («ВПИСАТЬ_КЛЮЧ_СКАНЕРА») ломает HTTP-заголовок."""
    k = (API_KEY or "").strip()
    return bool(k) and k.isascii() and "ВПИСАТЬ" not in k.upper()


def http_opener(cookie_jar=None):
    """Свежий открыватель для одного запроса.

    Нельзя пользоваться общим urlopen(): он один раз запоминает настройки
    прокси Windows. Если киоск включился до появления интернета, опрос
    прокси в этот момент даёт мусор, он застревает — и дальше все запросы
    падают до перезапуска, хотя интернет уже есть. Новый открыватель на
    каждый запрос заново смотрит текущие настройки.
    """
    handlers = []
    if cookie_jar is not None:
        handlers.append(urllib.request.HTTPCookieProcessor(cookie_jar))
    return urllib.request.build_opener(*handlers)

cfg = configparser.ConfigParser()
# utf-8-sig: файл мог быть перезаписан PowerShell-установщиком (BOM) — читаем оба варианта
if not cfg.read(CONFIG, encoding="utf-8-sig"):
    raise SystemExit("Не найден config.ini рядом со скриптом: " + CONFIG)
sc = cfg["scanner"]
URL = sc.get("url")
API_KEY = sc.get("api_key")
TIMEOUT = sc.getfloat("timeout_sec", fallback=8)
OPEN_SEC = sc.getfloat("open_duration_sec", fallback=3)
RESET_SEC = sc.getfloat("reset_after_sec", fallback=30)

# COM-порт сканера (Newland FM430 в режиме Virtual COM Port, драйвер UFCOM).
# "auto" = искать по USB-коду устройства (VID_1EAB), номер порта может меняться.
COM_PORT = sc.get("port", fallback="").strip()
COM_BAUD = sc.getint("baudrate", fallback=9600)

# Реле турникета: ch340 (MyPads/HW-667 через COM-порт) или hid (USBRelay4)
rl = cfg["relay"] if cfg.has_section("relay") else None
RELAY_ENABLED = rl.getboolean("enabled", fallback=False) if rl else False
RELAY_TYPE = (rl.get("type", fallback="auto").strip().lower() if rl else "auto")
RELAY_PORT = rl.get("port", fallback="auto").strip() if rl else "auto"
RELAY_BAUD = rl.getint("baudrate", fallback=9600) if rl else 9600
RELAY_ON = bytes.fromhex(rl.get("on_cmd", fallback="A00101A2")) if rl else b""
RELAY_OFF = bytes.fromhex(rl.get("off_cmd", fallback="A00100A1")) if rl else b""
RELAY_HOLD = rl.getfloat("hold_sec", fallback=0.8) if rl else 0.8
RELAY_CHANNEL = rl.getint("channel", fallback=1) if rl else 1
RELAY_BUTTON = rl.getboolean("manual_button", fallback=True) if rl else True
HID_VID, HID_PID = 0x16C0, 0x05DF   # dcttech USBRelay4 и клоны

# Удалённое обновление из GitHub. Сторож сверяет BUILD с version.txt в репозитории
# (при запуске, дальше раз в несколько часов вне сеансов и по кнопке на экране);
# при отличии скачивает exe из тега v<сборка>: содержимое тега не меняется, поэтому
# файл всегда ровно тот, что объявлен в version.txt.
upd = cfg["update"] if cfg.has_section("update") else None
UPDATE_ENABLED = upd.getboolean("enabled", fallback=True) if upd else True
UPDATE_REPO = (upd.get("repo", fallback="lex3pro/Katok") if upd else "lex3pro/Katok").strip().strip("/")
UPDATE_BRANCH = (upd.get("branch", fallback="main") if upd else "main").strip() or "main"
UPDATE_PATH = (upd.get("path", fallback="Проход") if upd else "Проход").strip().strip("/")
UPDATE_EXE = (upd.get("exe", fallback="Установщик/katok-scanner.exe")
              if upd else "Установщик/katok-scanner.exe").strip().strip("/")
# токен нужен только для закрытого репозитория (fine-grained PAT, Contents: read)
UPDATE_TOKEN = (upd.get("token", fallback="") if upd else "").strip()
# время, когда обновляться НЕЛЬЗЯ (если расписание CRM недоступно), чч:мм
UPDATE_BLOCK_FROM = (upd.get("block_from", fallback="10:30") if upd else "10:30").strip()
UPDATE_BLOCK_TO = (upd.get("block_to", fallback="22:45") if upd else "22:45").strip()
# как часто сторож проверяет версию, часов (кроме проверки при запуске и по кнопке)
try:
    UPDATE_EVERY_H = max(1, upd.getint("interval_hours", fallback=1)) if upd else 1
except ValueError:
    UPDATE_EVERY_H = 1

# Номер сборки: «1.0.1» (новый формат) или «20261229-8» (старые сборки до 1.0)
VERSION_RE = r"\d+\.\d+\.\d+|20\d{6}-\d+"
BUILD = "1.0.15"   # версия сборки; сверяется с version.txt в репозитории (см. СБОРКА.bat)

# CRM для сводки дня на главном экране (валидация билетов этого не использует)
crm = cfg["crm"] if cfg.has_section("crm") else None
CRM_URL = crm.get("url") if crm else ""
CRM_LOGIN = crm.get("login", fallback="") if crm else ""
CRM_PASSWORD = crm.get("password", fallback="") if crm else ""
CRM_REFRESH = crm.getint("refresh_sec", fallback=300) if crm else 300
CRM_ORIGIN = CRM_URL.rsplit("/api", 1)[0] if CRM_URL else ""

# Причины отказа → текст на экране
REASONS = {
    "ALREADY_USED": "БИЛЕТ УЖЕ ИСПОЛЬЗОВАН",
    "NO_KEY": "СКАНЕР НЕ НАСТРОЕН: в config.ini не вписан api_key",
    "REFUNDED": "БИЛЕТ АННУЛИРОВАН / НЕ ОПЛАЧЕН",
    "INVALID_SIGNATURE": "QR НЕ РАСПОЗНАН (чужой или повреждён)",
    "UNAUTHORIZED": "КЛЮЧ СКАНЕРА НЕ ПРИНЯТ — проверь config.ini",
    "NOT_FOUND": "БИЛЕТ НЕ НАЙДЕН",
    "EXPIRED": "ВРЕМЯ СЕАНСА ИСТЕКЛО",
}


class Summary:
    """Сводка дня из CRM: сеансы, занятость, текущий/ближайший сеанс.

    Работает по админ-API (логин в [crm] config.ini), к валидации билетов
    отношения не имеет: недоступность CRM не влияет на сканирование.
    """

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.sessions = []          # последний успешный ответ
        self.ok = False
        self.tried = False         # был ли хоть один запрос к CRM
        self.ver = 0               # растёт с каждым успешным обновлением

    def _post(self, path, body):
        req = urllib.request.Request(
            CRM_URL + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": CRM_ORIGIN},
            method="POST")
        with http_opener(self.jar).open(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    def _login(self):
        self._post("/auth/login", {"login": CRM_LOGIN, "password": CRM_PASSWORD})

    def refresh(self):
        """Одна попытка обновить расписание (с одним перелогином при 401)."""
        if not CRM_URL or not CRM_LOGIN or not CRM_PASSWORD:
            return  # сводка выключена: учётка не задана в config.ini
        self.tried = True
        try:
            self._load()
            return
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
        self._login()
        self._load()

    def _load(self):
        r = self._post("/ops/katok/list_schedule", {"input": {"clientCalendar": True}})
        self.sessions = r.get("output", {}).get("sessions", [])
        self.ok = True
        self.ver += 1

    # ---------- форматирование ----------
    @staticmethod
    def _parse(iso):
        return dt.datetime.fromisoformat(iso)

    @staticmethod
    def free(s):
        """Свободные места сеанса. Их считает CRM (remaining); если не прислал —
        ёмкость минус занято."""
        r = s.get("remaining")
        if isinstance(r, (int, float)) and not isinstance(r, bool):
            return int(r)
        return max(0, (s.get("capacity", 0) or 0) - (s.get("booked", 0) or 0))

    def lines(self):
        """Две строки для главного экрана."""
        if not (CRM_URL and CRM_LOGIN and CRM_PASSWORD):
            return ["", ""]  # сводка выключена — строк нет
        if not self.ok or not self.sessions:
            return ["Сводка недоступна", ""]
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))  # МСК, честная таймзона
        today = now.date()
        todays = [s for s in self.sessions if s.get("date") == str(today)
                  and s.get("status") != "katok__sess_cancelled"]
        if not todays:
            return ["Сегодня сеансов нет", ""]
        n = len(todays)
        line1 = "Сегодня, %s: %d %s" % (
            today.strftime("%d.%m"), n,
            "сеанс" if n % 10 == 1 and n % 100 != 11 else "сеанса" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "сеансов")
        cur = [s for s in todays
               if self._parse(s["start_at"]) <= now < self._parse(s["end_at"])]
        if cur:
            s = cur[0]
            line2 = "Идёт сейчас: %s · занято %d из %d" % (
                s.get("slotTitle", ""), s.get("booked", 0), s.get("capacity", 0))
        else:
            nxt = [s for s in todays if self._parse(s["start_at"]) > now]
            if nxt:
                s = nxt[0]
                line2 = "Сейчас сеанса нет · следующий %s (%s)" % (
                    s.get("slotTitle", ""),
                    s["start_at"][11:16])
            else:
                line2 = "Сеансы на сегодня закончились"
        return [line1, line2]


SCANNER_VID, SCANNER_PID = 0x1EAB, 0x1D06   # Newland FM430 (Virtual COM)
RELAY_VID, RELAY_PID = 0x1A86, 0x7523        # CH340 (реле HW-667 и др.)


def find_port(vid, pid):
    """Найти COM-порт устройства по USB-кодам (номер порта «плавает»)."""
    from serial.tools import list_ports
    for p in list_ports.comports():
        if p.vid == vid and p.pid == pid:
            return p.device
    return None


class Relay:
    """Реле турникета: кратковременный импульс «открыто».

    Два типа плат: ch340 (MyPads/HW-667, COM-порт, байтовые команды)
    и hid (dcttech USBRelay4, USB-HID). type=auto пробует обе.
    Ошибки не бросает — сканирование и экран всегда важнее реле.
    """

    def __init__(self):
        self.lock = threading.Lock()

    def _pulse_ch340(self):
        import serial
        port = find_port(RELAY_VID, RELAY_PID) if RELAY_PORT == "auto" else RELAY_PORT
        if not port:
            return False
        with self.lock:
            with serial.Serial(port, RELAY_BAUD, timeout=1) as ser:
                ser.write(RELAY_ON)
                time.sleep(RELAY_HOLD)
                ser.write(RELAY_OFF)
        log("РЕЛЕ: импульс " + port + " (ch340)")
        return True

    def _pulse_hid(self):
        import hid
        with self.lock:
            h = hid.device()
            h.open(HID_VID, HID_PID)
            ch = RELAY_CHANNEL
            h.write([0x00, 0xFF, ch, 0x01, 0x00, 0x00, 0x00, 0x00])
            time.sleep(RELAY_HOLD)
            h.write([0x00, 0xFF, ch, 0x00, 0x00, 0x00, 0x00, 0x00])
            h.close()
        log("РЕЛЕ: импульс hid, канал " + str(ch))
        return True

    def pulse(self):
        if not RELAY_ENABLED:
            return
        try:
            if RELAY_TYPE in ("auto", "ch340"):
                if self._pulse_ch340():
                    return
                if RELAY_TYPE == "ch340":
                    log("РЕЛЕ: плата ch340 не найдена (VID_1A86)")
                    return
            if RELAY_TYPE in ("auto", "hid"):
                self._pulse_hid()
        except Exception as e:
            log("РЕЛЕ ошибка: " + repr(e))


def wdlog(msg):
    """Журнал сторожа."""
    try:
        with open(os.path.join(BASE, "watchdog.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " | " + msg + "\n")
    except OSError:
        pass


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " | " + msg + "\n"
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass


def beep_ok():
    try:
        winsound.Beep(1500, 250)
    except Exception:
        pass


def beep_err():
    try:
        winsound.Beep(400, 350)
        winsound.Beep(300, 350)
    except Exception:
        pass


def beep_net():
    try:
        for _ in range(3):
            winsound.Beep(250, 300)
            time.sleep(0.1)
    except Exception:
        pass


def daily_report(summary, day=None):
    """Продажи за день по способам оплаты: сайт, терминал, наличные.

    Берём платежи, ПРОВЕДЁННЫЕ в этот день (не по дате сеанса). Способ
    оплаты узнаём по счёту, на который упал платёж. Возвращает (текст, ошибка).
    Всё забирается тремя запросами (счета, платежи, заказы) — около 2 секунд.
    """
    if not (summary.ok or summary.tried):
        return "", "нет связи с CRM (сводка недоступна)"
    msk = dt.timezone(dt.timedelta(hours=3))
    if day is None:
        day = dt.datetime.now(msk).date()

    acct = {}
    r = summary._post("/objects/account/records/query", {"where": [], "limit": 100})
    for it in r.get("items", []):
        v = it.get("values") or {}
        acct[it.get("id")] = (v.get("title") or "", v.get("account_role") or "")

    def kind_of(account_id):
        title, role = acct.get(account_id, ("", ""))
        low = title.lower()
        if role == "role_online":
            return "сайт"
        if "терминал" in low or "эквайр" in low:
            return "терминал"
        return "наличные"

    # заказы катка (для числа билетов и названия сеанса)
    r = summary._post("/objects/deal/records/query",
                      {"where": [{"field": "katok__qty", "op": "gt", "value": 0}], "limit": 500})
    deals = {}
    for it in r.get("items", []):
        v = it.get("values") or {}
        deals[it.get("id")] = (int(v.get("katok__qty") or 0), v.get("title") or "")

    # проведённые платежи за текущий день — интервалами по 3 часа: CRM отдаёт не
    # больше 500 записей за запрос, а в оживлённый день покупок бывает больше
    start = dt.datetime.combine(day, dt.time(0), tzinfo=msk)
    paid = {}
    for h in range(0, 24, 3):
        lo = start + dt.timedelta(hours=h)
        hi = lo + dt.timedelta(hours=3)
        utc = dt.timezone.utc
        r = summary._post("/objects/transaction/records/query", {
            "where": [{"field": "paid_at", "op": "gte", "value": lo.astimezone(utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")},
                      {"field": "paid_at", "op": "lt", "value": hi.astimezone(utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")},
                      {"field": "status", "op": "eq", "value": "trx_done"}],
            "limit": 500})
        for t in r.get("items", []):
            paid[t.get("id")] = t.get("values") or {}
    total = {"сайт": 0, "терминал": 0, "наличные": 0}
    by_sess = {}  # сеанс -> сколько билетов по каждому способу оплаты
    for tv in paid.values():
        deal_id = tv.get("deal")
        if deal_id not in deals:
            continue  # не заказ катка
        when = Summary._parse(tv["paid_at"]).astimezone(msk) if tv.get("paid_at") else None
        if when is None or when.date() != day:
            continue
        kind = kind_of(tv.get("account"))
        qty, title = deals[deal_id]
        total[kind] += qty
        # сеанс из названия заказа: «Каток 01.01.2027 15:00–16:30 (3 бил.)»
        sess = title.replace("Каток ", "").split(" (")[0].strip() or "сеанс не указан"
        when_hm = when.strftime("%H:%M")
        g = by_sess.setdefault(sess, {"сайт": 0, "терминал": 0, "наличные": 0, "n": 0, "rows": []})
        g[kind] += qty
        g["n"] += 1
        g["rows"].append((when_hm, kind, qty))
    if not by_sess:
        return ("ОТЧЁТ ЗА %s\n\nПродаж за этот день нет." % day.strftime("%d.%m.%Y")), ""
    head = "ОТЧЁТ ЗА %s\n" % day.strftime("%d.%m.%Y")
    head += "покупок: %d · билетов: %d\n\n" % (
        sum(g["n"] for g in by_sess.values()), sum(total.values()))
    for kind in ("сайт", "терминал", "наличные"):
        head += "%-10s билетов %4d\n" % (kind, total[kind])
    lines = head + "\n--- по сеансам ---\n"
    for sess in sorted(by_sess, key=lambda s: (s[6:10] + s[3:5] + s[0:2], s[11:16]) if len(s) > 15 else ("", "")):
        g = by_sess[sess]
        lines += "\n%s   билетов %d (покупок %d)\n" % (sess, sum(g[k] for k in ("сайт", "терминал", "наличные")), g["n"])
        parts = ["%s %d" % (k, g[k]) for k in ("сайт", "терминал", "наличные") if g[k]]
        lines += "   " + " · ".join(parts) + "\n"
        for when_hm, kind, qty in sorted(g["rows"]):
            lines += "     %s  %-9s %2d бил.\n" % (when_hm, kind, qty)
    return lines, ""


class App:
    def __init__(self):
        self.q = queue.Queue()
        self.scans = queue.Queue()  # токены из COM-порта
        self.pending = []           # QR, отсканированные во время чужой проверки
        self.busy = False

        self.root = tk.Tk()
        self.root.title("Каток — контроль прохода")
        self.root.geometry("1000x700")
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#111827")

        # Номер сборки — мелким шрифтом в левом верхнем углу
        self.build_lbl = tk.Label(
            self.root, text="сборка " + BUILD, font=("Segoe UI", 9),
            bg="#111827", fg="#6b7280", anchor="w", padx=10,
        )
        self.build_lbl.pack(fill=tk.X)

        # Полоса «турникета» (эмуляция, пока нет реле)
        self.gate = tk.Label(
            self.root, text="ТУРНИКЕТ:  ЗАКРЫТ", font=("Segoe UI", 22, "bold"),
            bg="#374151", fg="#e5e7eb", pady=10,
        )
        self.gate.pack(fill=tk.X)

        # Главный вердикт
        self.status = tk.Label(
            self.root, text="СКАННИРУЙТЕ\nQR-КОД", font=("Segoe UI", 44, "bold"),
            bg="#111827", fg="#e5e7eb",
        )
        self.status.pack(expand=True, fill=tk.BOTH)

        # Сводка дня (только на главном экране): список всех сеансов
        self.crm_on = bool(CRM_URL and CRM_LOGIN and CRM_PASSWORD)
        self.dash_rows = []
        self.dash_count = None
        self.dash = tk.Frame(self.root, bg="#111827")
        head_row = tk.Frame(self.dash, bg="#111827")
        head_row.pack(fill=tk.X)
        # текущий сеанс и свободные места — над списком, всегда видны без прокрутки
        self.dash_now = tk.Label(
            head_row, font=("Segoe UI", 12, "bold"), bg="#111827", fg="#4ade80", anchor="e")
        self.dash_now.pack(side=tk.RIGHT)
        self.dash_head = tk.Label(
            head_row, font=("Segoe UI", 11, "bold"), bg="#111827", fg="#9ca3af",
            anchor="w", pady=2)
        self.dash_head.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.dash_body = tk.Frame(self.dash, bg="#111827")
        # высота списка сеансов: 150 px = 5 строк; остальное прокручивается колесом.
        # Больше не делаем — иначе в окне 1000x700 не хватает места и Tk прячет
        # кнопки внизу (так пропадала кнопка отчёта).
        self.dash_canvas = tk.Canvas(
            self.dash_body, height=150, bg="#111827", highlightthickness=0, bd=0)
        self.dash_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.dash_scroll = tk.Scrollbar(
            self.dash_body, orient=tk.VERTICAL, command=self.dash_canvas.yview,
            width=12, bg="#1f2937", activebackground="#374151", elementborderwidth=0)
        self.dash_canvas.configure(yscrollcommand=self.dash_scroll.set)
        self.dash_inner = tk.Frame(self.dash_canvas, bg="#111827")
        self._dash_win = self.dash_canvas.create_window((0, 0), window=self.dash_inner, anchor="nw")
        self.dash_inner.bind("<Configure>", self._dash_fit)
        self.dash_canvas.bind("<Configure>", self._dash_fit)
        self.root.bind_all("<MouseWheel>", self._dash_wheel)
        if self.crm_on:
            self.dash.pack(fill=tk.X, padx=24, pady=(0, 2))

        # Подпись (клиент / причина / служебное)
        self.sub = tk.Label(
            self.root, text="Поднесите билет к сканеру", font=("Segoe UI", 24),
            bg="#111827", fg="#9ca3af",
        )
        self.sub.pack(fill=tk.X, pady=8)

        # Низ окна — ОДИН блок (поле сканера, кнопки). Пока он не упакован в окно,
        # Tk не может «сжать» его по частям: при нехватке места он целиком забирает
        # нужную высоту, а ужимается большая надпись «СКАННИРУЙТЕ QR-КОД».
        # Раньше кнопки лежали в окне по отдельности — и кнопка отчёта пропадала.
        bottom = tk.Frame(self.root, bg="#111827")
        # Скрытое поле ввода — в него «печатает» сканер
        self.entry = tk.Entry(bottom, font=("Consolas", 10), width=60)
        self.entry.pack(side=tk.BOTTOM, pady=4)
        self.entry.bind("<Return>", self.on_scan)
        self.entry.bind("<KP_Enter>", self.on_scan)
        self.entry.focus_set()

        # Ручное открытие (для персонала; пишется в журнал)
        if RELAY_BUTTON:
            self.manual_btn = tk.Button(
                bottom, text="ОТКРЫТЬ ТУРНИКЕТ  (ручное)",
                command=self.manual_open, font=("Segoe UI", 10, "bold"),
                bg="#1f2937", fg="#9ca3af", activebackground="#374151",
                activeforeground="#e5e7eb", bd=0, pady=6, cursor="hand2")
            self.manual_btn.pack(side=tk.BOTTOM, fill=tk.X)

        # Отчёт за день и проверка обновления — в одном ряду
        bar = tk.Frame(bottom, bg="#111827")
        self.rep_btn = tk.Button(
            bar, text="▮ ОТЧЁТ ЗА ДЕНЬ",
            command=self.report_click, font=("Segoe UI", 10, "bold"),
            bg="#1f2937", fg="#9ca3af", activebackground="#374151",
            activeforeground="#e5e7eb", bd=0, pady=6, cursor="hand2")
        self.rep_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.upd_btn = tk.Button(
            bar, text="⟳ ОБНОВЛЕНИЕ",
            command=self.check_update_click, font=("Segoe UI", 10, "bold"),
            bg="#1f2937", fg="#6b7280", activebackground="#374151",
            activeforeground="#e5e7eb", bd=0, pady=6, cursor="hand2")
        self.upd_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        bottom.pack(side=tk.BOTTOM, fill=tk.X)
        self.rep_win = None

        self.root.after(250, self.keep_focus)
        self.root.after(100, self.poll)

        if COM_PORT:
            threading.Thread(target=self.serial_reader, daemon=True).start()

        # сводка дня: фоновое обновление из CRM
        self.summary = Summary()
        self.relay = Relay()
        self.last_dash = 0.0
        self.dash_ver = -1
        if CRM_URL:
            threading.Thread(target=self.summary_loop, daemon=True).start()

        # ключ сканера не вписан — предупредить сразу, а не при первом скане
        if not key_ok():
            self.show(
                "СКАНЕР НЕ НАСТРОЕН",
                "В config.ini рядом с программой не вписан api_key.\n"
                "Впишите ключ и перезапустите программу. Ручное открытие работает.",
                "#713f12", "#fde68a",
            )

    # ---------- сводка дня ----------
    def summary_loop(self):
        while True:
            try:
                self.summary.refresh()
            except Exception as e:
                self.summary.ok = False
                log("СВОДКА ошибка: " + repr(e))
            time.sleep(CRM_REFRESH if self.summary.ok else 60)

    def render_dash(self):
        """Все сеансы дня одним списком; предыдущий, текущий и следующий подсвечены."""
        keep_top = self.dash_canvas.yview()[0] if self.dash_rows else None
        for w in self.dash_inner.winfo_children():
            w.destroy()
        self.dash_rows = []
        if not self.summary.ok:
            self.dash_head.config(text="Сводка недоступна" if self.summary.tried
                                  else "Сеансы загружаются…", fg="#6b7280")
            self.dash_now.config(text="")
            self.dash_body.pack_forget()
            return
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
        todays = sorted((s for s in self.summary.sessions
                         if s.get("date") == str(now.date())
                         and s.get("status") != "katok__sess_cancelled"),
                        key=lambda s: s.get("start_at", ""))
        if not todays:
            self.dash_head.config(text="Сегодня сеансов нет", fg="#9ca3af")
            self.dash_now.config(text="")
            self.dash_body.pack_forget()
            return
        self.dash_head.config(text="СЕАНСЫ НА %s · %d" % (now.strftime("%d.%m"), len(todays)),
                              fg="#9ca3af")
        self.dash_body.pack(fill=tk.X)
        cur_i = prev_i = next_i = None
        spans = []
        for i, s in enumerate(todays):
            try:
                start, end = self.summary._parse(s["start_at"]), self.summary._parse(s["end_at"])
            except Exception:
                spans.append(None)
                continue
            spans.append((start, end))
            if start <= now < end:
                cur_i = i
            elif end <= now:
                prev_i = i
            elif next_i is None:
                next_i = i
        # над списком — только текущий сеанс со свободными местами; если сеанса нет — пусто
        if cur_i is not None:
            s = todays[cur_i]
            self.dash_now.config(text="ИДЁТ СЕЙЧАС · свободно %d из %d" % (
                self.summary.free(s), s.get("capacity", 0) or 0), fg="#4ade80")
        else:
            self.dash_now.config(text="")
        for i, s in enumerate(todays):
            self._dash_row(s, spans[i], now, i, cur_i, prev_i, next_i)
        self.dash_inner.update_idletasks()
        self._dash_fit()
        # список не менялся — держим прокрутку где была; иначе показываем текущий
        if keep_top is not None and len(todays) == self.dash_count:
            self.dash_canvas.yview_moveto(keep_top)
        else:
            self.dash_count = len(todays)
            focus = cur_i if cur_i is not None else next_i
            if focus is not None and self.dash_rows:
                row_h = self.dash_rows[0].winfo_height() or 26
                self.dash_canvas.yview_moveto(max(0.0, (focus - 2) * row_h / max(
                    self.dash_inner.winfo_reqheight(), 1)))

    def _dash_row(self, s, span, now, i, cur_i, prev_i, next_i):
        if i == cur_i:
            # подсвечивается только сеанс, который идёт прямо сейчас
            bg, fg, weight, tag, tagfg = "#14532d", "#dcfce7", "bold", "ИДЁТ СЕЙЧАС", "#4ade80"
        else:
            # ближайший будущий — жирным; прошедшие и далёкие — серыми, без подписей
            upcoming = bool(span) and span[0] > now and i == next_i
            past = bool(span) and span[1] <= now
            bg, fg = "#111827", ("#4b5563" if past else "#9ca3af")
            weight = "bold" if upcoming else "normal"
            tag, tagfg = "", fg
        row = tk.Frame(self.dash_inner, bg=bg)
        row.pack(fill=tk.X, pady=1)
        tk.Label(row, text="%s–%s" % (s.get("start_at", "")[11:16], s.get("end_at", "")[11:16]),
                 font=("Segoe UI", 12, weight), bg=bg, fg=fg, width=12, anchor="w"
                 ).pack(side=tk.LEFT, padx=(8, 12))
        tk.Label(row, text=s.get("slotTitle", ""), font=("Segoe UI", 12, weight), bg=bg, fg=fg,
                 anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(row, text="куплено %d из %d · свободно %d" % (
                     s.get("booked", 0) or 0, s.get("capacity", 0) or 0, self.summary.free(s)),
                 font=("Segoe UI", 11), bg=bg, fg=fg, anchor="e").pack(side=tk.LEFT, padx=10)
        tk.Label(row, text=tag, font=("Segoe UI", 11, "bold"), bg=bg, fg=tagfg, width=12, anchor="e"
                 ).pack(side=tk.LEFT, padx=(0, 8))
        self.dash_rows.append(row)

    def _dash_fit(self, _event=None):
        self.dash_canvas.configure(scrollregion=self.dash_canvas.bbox("all"))
        self.dash_canvas.itemconfigure(self._dash_win, width=self.dash_canvas.winfo_width())
        if self.dash_inner.winfo_reqheight() > self.dash_canvas.winfo_height():
            if not self.dash_scroll.winfo_ismapped():
                self.dash_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        else:
            self.dash_scroll.pack_forget()

    def _dash_wheel(self, event):
        if self.dash_body.winfo_ismapped():
            self.dash_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # ---------- COM-порт сканера ----------
    def serial_reader(self):
        import serial
        while True:
            port = find_port(SCANNER_VID, SCANNER_PID) if COM_PORT == "auto" else COM_PORT
            if not port:
                log("СКАНЕР: COM-порт не найден (VID_1EAB) — повтор через 3 с")
                time.sleep(3)
                continue
            try:
                with serial.Serial(port, COM_BAUD, timeout=1) as ser:
                    log("COM-порт открыт: " + port + " @" + str(COM_BAUD))
                    buf = b""
                    while True:
                        chunk = ser.read(256)
                        if not chunk:
                            continue
                        buf += chunk
                        # строка закончена (CR/LF) или накопился длинный токен
                        if buf.endswith((b"\r", b"\n")) or len(buf) > 800:
                            token = buf.decode("utf-8", errors="replace").strip()
                            buf = b""
                            if token:
                                self.scans.put(token)
            except Exception as e:
                log("COM ошибка (" + port + "): " + repr(e) + " — переподключение через 3 с")
                time.sleep(3)

    # ---------- проверка обновления вручную ----------
    def check_update_click(self):
        self.upd_btn.config(state="disabled", text="ПРОВЕРЯЮ…")
        threading.Thread(target=self._do_check_update, daemon=True).start()

    def _do_check_update(self):
        info = []
        try:
            found = find_update(info)
        except Exception as e:
            found, info = None, [repr(e)[:160]]
        if found:
            log("ОБНОВЛЕНИЕ: запущено вручную (кнопка)")
            self.root.after(0, lambda: self.upd_btn.config(
                text="ОБНОВЛЯЮ — окно закроется и откроется заново"))
            time.sleep(1.5)
            apply_update(*found)   # батник перезапустит всё сам
            return
        if info and info[0]:
            log("ОБНОВЛЕНИЕ: проверка не удалась — " + info[0])
            self.root.after(0, lambda: self.upd_btn.config(
                text="✗ НЕ УДАЛОСЬ ПРОВЕРИТЬ: НЕТ СВЯЗИ С GITHUB", state="normal"))
        else:
            self.root.after(0, lambda: self.upd_btn.config(text="✓ ВЕРСИЯ АКТУАЛЬНА", state="normal"))
        self.root.after(6500, lambda: self.upd_btn.config(
            text="⟳ ПРОВЕРИТЬ ОБНОВЛЕНИЕ", state="normal"))

    # ---------- ручное открытие ----------
    def manual_open(self):
        log("РУЧНОЕ открытие турникета (кнопка на экране)")
        for job in ("gate_job", "reset_job"):
            j = getattr(self, job, None)
            if j:
                try:
                    self.root.after_cancel(j)
                except Exception:
                    pass
                setattr(self, job, None)
        self.gate.config(text="ТУРНИКЕТ:  ОТКРЫТ (ручное)", bg="#16a34a", fg="white")
        self.gate_job = self.root.after(int(OPEN_SEC * 1000), self.close_gate)
        threading.Thread(target=self.relay.pulse, daemon=True).start()

    # ---------- скан ----------
    def on_scan(self, _event=None):
        token = self.entry.get().strip()
        self.entry.delete(0, tk.END)
        self.submit(token)

    def submit(self, token):
        token = (token or "").strip()
        if not token:
            return
        if self.busy:
            # толпа: не теряем билет, а ставим в очередь — проверим сразу
            # после предыдущего (очередь короткая, лишнее выкидываем)
            if token not in self.pending:
                self.pending.append(token)
                log("В ОЧЕРЕДЬ (место %d): %s…" % (len(self.pending), token[:20]))
            return
        # отменяем незавершённые таймеры прошлого вердикта
        for job in ("gate_job", "reset_job"):
            j = getattr(self, job, None)
            if j:
                try:
                    self.root.after_cancel(j)
                except Exception:
                    pass
                setattr(self, job, None)
        self.busy = True
        self.show("ПРОВЕРКА…", token[:20] + "…", "#713f12", "#fde68a")
        threading.Thread(target=self.worker, args=(token,), daemon=True).start()

    def next_pending(self):
        """После вердикта — сразу проверяем следующий билет из очереди, если есть."""
        if self.pending and not self.busy:
            self.submit(self.pending.pop(0))

    def worker(self, token):
        if not key_ok():
            # не ходим в сеть с недонастроенным ключом: честная причина на экране
            self.q.put(("done", token, {"status": "ERROR", "reason": "NO_KEY"}))
            return
        last_err = None
        for attempt in (1, 2):  # один автоповтор при сбое сети
            try:
                req = urllib.request.Request(
                    URL,
                    data=json.dumps({"token": token}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + API_KEY,
                    },
                    method="POST",
                )
                with http_opener().open(req, timeout=TIMEOUT) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.q.put(("done", token, data))
                return
            except urllib.error.HTTPError as e:
                try:
                    data = json.loads(e.read().decode("utf-8"))
                    self.q.put(("done", token, data))
                except Exception:
                    self.q.put(("done", token, {"status": "ERROR", "reason": "HTTP_" + str(e.code)}))
                return
            except Exception as e:
                last_err = repr(e)
                if attempt == 1:
                    time.sleep(1)
        self.q.put(("net", token, last_err))

    # ---------- результат ----------
    def poll(self):
        try:
            while True:
                kind, token, data = self.q.get_nowait()
                if kind == "net":
                    self.on_net(token, data)
                else:
                    self.on_result(token, data)
        except queue.Empty:
            pass
        # токены, пришедшие из COM-порта сканера
        try:
            while True:
                self.submit(self.scans.get_nowait())
        except queue.Empty:
            pass
        # сводка дня: сразу после новых данных из CRM, иначе раз в 30 с («идёт сейчас»)
        if self.crm_on and (self.summary.ver != self.dash_ver
                            or time.time() - self.last_dash > 30):
            self.last_dash = time.time()
            self.dash_ver = self.summary.ver
            self.render_dash()
        self.root.after(100, self.poll)

    def on_result(self, token, data):
        self.busy = False
        tail = token[:16] + "…" + token[-6:]
        status = data.get("status")
        if status == "OK":
            name = data.get("client_info") or ""
            log("OK " + name + " | " + tail)
            threading.Thread(target=beep_ok, daemon=True).start()
            self.show("ПРОХОДИТЕ", name, "#14532d", "#bbf7d0")
            self.gate.config(text="ТУРНИКЕТ:  ОТКРЫТ", bg="#16a34a", fg="white")
            self.gate_job = self.root.after(int(OPEN_SEC * 1000), self.close_gate)
            # реальный импульс на реле турникета
            threading.Thread(target=self.relay.pulse, daemon=True).start()
        else:
            reason = data.get("reason", "?")
            text = REASONS.get(reason, "ОТКАЗ: " + reason)
            log("ERROR " + reason + " | " + tail)
            threading.Thread(target=beep_err, daemon=True).start()
            self.show("ОТКАЗАНО", text, "#7f1d1d", "#fecaca")
            self.gate.config(text="ТУРНИКЕТ:  ЗАКРЫТ", bg="#374151", fg="#e5e7eb")
            # автосброс отказа на главный экран
            self.reset_job = self.root.after(int(RESET_SEC * 1000), self.close_gate)
        self.next_pending()

    def on_net(self, token, err):
        self.busy = False
        log("NET " + err + " | " + token[:16] + "…")
        threading.Thread(target=beep_net, daemon=True).start()
        self.show(
            "НЕТ СВЯЗИ\nС СЕРВЕРОМ",
            "Проверь интернет и повтори скан. Проход — вручную.",
            "#1e3a8a", "#bfdbfe",
        )
        # вернуться на главный экран самим, а не висеть до следующего скана
        self.reset_job = self.root.after(int(RESET_SEC * 1000), self.close_gate)
        self.next_pending()

    def close_gate(self):
        self.gate.config(text="ТУРНИКЕТ:  ЗАКРЫТ", bg="#374151", fg="#e5e7eb")
        self.show("СКАННИРУЙТЕ\nQR-КОД", "Поднесите билет к сканеру", "#111827", "#e5e7eb")
        # вернуть сеансы дня на главный экран (sub переупаковываем после них)
        if self.crm_on:
            self.dash.pack(fill=tk.X, padx=24, pady=(0, 2))
        self.sub.pack(fill=tk.X, pady=8)
        self.render_dash()

    # ---------- оформление ----------
    def show(self, main, sub, bg, fg):
        self.status.config(text=main, bg=bg, fg=fg)
        self.sub.config(text=sub, bg=bg, fg=fg)
        self.root.configure(bg=bg)
        self.build_lbl.config(bg=bg)
        # на экранах вердикта список сеансов не нужен
        self.dash.pack_forget()

    def keep_focus(self):
        # Окно всегда поверх и фокус в поле сканера (окно отчёта не трогаем)
        if not (self.rep_win is not None and self.rep_win.winfo_exists()):
            try:
                self.entry.focus_set()
            except tk.TclError:
                pass
        self.root.after(250, self.keep_focus)

    # ---------- отчёт за день ----------
    def report_click(self):
        # повторное нажатие — обновить отчёт заново
        if self.rep_win is not None and self.rep_win.winfo_exists():
            self.rep_win.destroy()
        self.rep_win = tk.Toplevel(self.root)
        self.rep_win.title("Каток — отчёт за день")
        self.rep_win.configure(bg="#111827")
        self.rep_win.geometry("1000x650")
        self.rep_win.attributes("-topmost", True)
        self.rep_lbl = tk.Label(
            self.rep_win, text="ОТЧЁТ ЗА ДЕНЬ\n\nСобираю продажи из CRM…", font=("Segoe UI", 16, "bold"),
            bg="#111827", fg="#e5e7eb", justify=tk.LEFT, anchor="nw", padx=24, pady=20)
        self.rep_lbl.pack(fill=tk.BOTH, expand=True)
        self.rep_win.protocol("WM_DELETE_WINDOW", self.rep_close)
        threading.Thread(target=self._report_worker, daemon=True).start()

    def rep_close(self):
        if self.rep_win is not None and self.rep_win.winfo_exists():
            self.rep_win.destroy()

    def _report_worker(self):
        try:
            text, err = daily_report(self.summary)
        except Exception as e:
            text, err = "", repr(e)
        self.root.after(0, self._report_show, text, err)

    def _report_show(self, text, err):
        if self.rep_win is None or not self.rep_win.winfo_exists():
            return
        if err:
            self.rep_lbl.config(text="ОТЧЁТ ЗА ДЕНЬ\n\nНе получилось: " + err, fg="#fecaca")
            return
        body = tk.Frame(self.rep_win, bg="#111827")
        body.pack(fill=tk.BOTH, expand=True)
        txt = tk.Text(body, font=("Consolas", 11), bg="#111827", fg="#e5e7eb",
                      insertbackground="#e5e7eb", wrap="none", bd=0, padx=20, pady=4)
        sb = tk.Scrollbar(body, orient=tk.VERTICAL, command=txt.yview, bg="#1f2937")
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        txt.insert("1.0", text)
        txt.configure(state="disabled")
        self.rep_lbl.pack_forget()

    def run(self):
        log("=== приложение запущено | " + URL + " ===")
        self.root.mainloop()


def start_app_process():
    """Запустить приложение (из сторожа). В exe-сборке — сам exe, в dev — pythonw."""
    if getattr(sys, "frozen", False):
        return subprocess.Popen([sys.executable], cwd=BASE)
    pyw = sys.executable.replace("python.exe", "pythonw.exe")
    return subprocess.Popen([pyw, os.path.join(BASE, "katok_scanner.py")], cwd=BASE)


def raw_url(ref, *parts):
    """Адрес файла в репозитории на GitHub: raw/<ветка или тег>/<путь>."""
    return "https://raw.githubusercontent.com/%s/%s/%s" % (
        UPDATE_REPO, ref, "/".join(urllib.parse.quote(p, safe="/") for p in parts))


def http_get(url, timeout):
    headers = {"User-Agent": "katok-scanner/" + BUILD}
    if UPDATE_TOKEN:
        headers["Authorization"] = "Bearer " + UPDATE_TOKEN
    return http_opener().open(urllib.request.Request(url, headers=headers), timeout=timeout)


def remote_version():
    """Номер сборки в version.txt на ветке GitHub: (номер, None) или (None, причина)."""
    try:
        with http_get(raw_url(UPDATE_BRANCH, UPDATE_PATH, "version.txt")
                      + "?t=" + str(int(time.time())), 20) as r:
            remote = r.read(100).decode("utf-8", "replace").strip()
    except Exception as e:
        return None, repr(e)[:160]
    if re.fullmatch(VERSION_RE, remote):
        return remote, None
    return None, "в version.txt на GitHub не номер сборки: %r" % remote[:40]


def find_update(info=None):
    """Новая версия: (откуда брать, номер сборки) или None. Если проверить не
    удалось, причина попадает в список info — для подсказки на экране и журнала.
    Источники — флешка (папка updates рядом с exe) и GitHub (version.txt на ветке)."""
    if not getattr(sys, "frozen", False) or not UPDATE_ENABLED:
        return None
    # локальный запасной путь — флешкой в C:\KatokScanner\updates
    src = os.path.join(BASE, "updates", "katok-scanner.exe")
    try:
        if os.path.exists(src) and os.path.getmtime(src) > os.path.getmtime(sys.executable) + 5:
            return src, None
    except OSError:
        pass
    # GitHub: version.txt на ветке; параметр в адресе — чтобы CDN не подсунул старое
    if not UPDATE_REPO:
        return None
    remote, err = remote_version()
    if info is not None:
        info.append(err)
    if remote and remote != BUILD:
        return raw_url("v" + remote, UPDATE_PATH, UPDATE_EXE), remote
    return None


def exe_ok(path):
    """Цел ли файл сборки: заголовок MZ в начале и «печать» архива PyInstaller
    в конце. Обрезанный exe ставить нельзя — киоск останется без окна и без сторожа."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(2)
            f.seek(max(0, size - 4096))
            tail = f.read()
    except OSError:
        return False
    return head == b"MZ" and b"MEI\x0c\x0b\x0a\x0b\x0e" in tail


def exe_build(path):
    """Номер сборки, зашитый в exe (константа BUILD внутри katok_scanner), или None."""
    try:
        with open(path, "rb") as f:
            data = f.read()
        i = data.rfind(b"MEI\x0c\x0b\x0a\x0b\x0e")
        if i < 0:
            return None
        pkg, toc, toclen = struct.unpack("!III", data[i + 8:i + 20])
        p, end = len(data) - pkg + toc, len(data) - pkg + toc + toclen
        while p < end:
            size, off, clen, _ulen, cflag, etype = struct.unpack("!iIIIBc", data[p:p + 18])
            name = data[p + 18:p + size].rstrip(b"\0").decode("utf-8", "replace")
            if etype == b"s" and name == "katok_scanner":
                raw = data[len(data) - pkg + off:len(data) - pkg + off + clen]
                if cflag:
                    raw = zlib.decompress(raw)
                for c in marshal.loads(raw).co_consts:
                    if isinstance(c, str) and re.fullmatch(VERSION_RE, c):
                        return c
                return None
            p += size
    except Exception:
        return None
    return None


def apply_update(src, version=None):
    """Подменить exe и перезапустить сторожа (через батник: сам себя не перезапишешь).
    version — номер сборки, который обязан оказаться внутри нового exe."""
    wdlog("ОБНОВЛЕНИЕ: применяю " + src)
    if src.startswith("http"):
        dst = os.path.join(BASE, "update-download.exe")
        try:
            with http_get(src, 300) as r, open(dst, "wb") as f:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
            src = dst
        except Exception as e:
            wdlog("ОБНОВЛЕНИЕ: скачать не удалось — " + repr(e))
            return
    if not exe_ok(src) or (version and exe_build(src) != version):
        wdlog("ОБНОВЛЕНИЕ: файл битый, обрезан или не той версии — не применяю: " + src)
        return
    bat = os.path.join(BASE, "update-apply.bat")
    body = (
        "@echo off\r\n"
        "cd /d " + BASE + "\r\n"
        "taskkill /f /im katok-scanner.exe >nul 2>&1\r\n"
        "ping -n 4 127.0.0.1 >nul\r\n"
        "echo %date% %time% copying " + src + " >> update.log\r\n"
        "copy /Y \"" + src + "\" katok-scanner.exe >>update.log 2>&1\r\n"
        "del /q update-download.exe >nul 2>&1\r\n"
        "start \"\" katok-scanner.exe --watchdog\r\n"
        "del \"%~f0\"\r\n"
    )
    with open(bat, "w", encoding="cp866") as f:
        f.write(body)
    # Новый exe должен стартовать «с чистого листа». Батник наследует служебные
    # переменные PyInstaller этой сборки (_PYI_* ведут в её временную папку, которой
    # уже нет) — с ними новый exe падает: «Failed to start embedded python interpreter!»
    env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI_")}
    subprocess.Popen(["cmd", "/c", bat], cwd=BASE, env=env)
    raise SystemExit(0)


def quiet_now(sched):
    """Можно ли обновляться сейчас: НЕ во время сеансов (расписание CRM),
    иначе — не в блок-окне из config. Обновление останавливает турникет,
    поэтому массовый проход должен быть исключён."""
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3)))
    sessions = sched.sessions if sched else []
    todays = [s for s in sessions if s.get("date") == str(now.date())]
    if todays:
        for s in todays:
            try:
                start = Summary._parse(s["start_at"]) - dt.timedelta(minutes=20)
                end = Summary._parse(s["end_at"]) + dt.timedelta(minutes=5)
            except Exception:
                continue
            if start <= now <= end:
                return False
        return True
    # расписание неизвестно (CRM недоступна) — страхуемся блок-окном
    t = now.time()
    try:
        bf = dt.datetime.strptime(UPDATE_BLOCK_FROM, "%H:%M").time()
        bt = dt.datetime.strptime(UPDATE_BLOCK_TO, "%H:%M").time()
    except ValueError:
        bf, bt = dt.time(10, 30), dt.time(22, 45)
    return not (bf <= t <= bt)


def watchdog_mode():
    """Режим сторожа: запустить приложение и держать его живым весь день."""
    wdlog("сторож запущен, поднимаю приложение | build " + BUILD)
    start_app_process()
    # обновление при первой загрузке (утром киоск стартует до сеансов)
    info = []
    found = find_update(info)
    if info and info[0]:
        wdlog("ОБНОВЛЕНИЕ: не удалось проверить — " + info[0])
    if found:
        apply_update(*found)
    sched = Summary() if (CRM_URL and CRM_LOGIN and CRM_PASSWORD) else None
    last_sched = 0.0
    last_check = time.time()  # при запуске уже проверили — следующая через interval_hours
    while True:
        time.sleep(60)
        # расписание подновляем раз в час (для окна обновлений)
        if sched and time.time() - last_sched > 3600:
            last_sched = time.time()
            try:
                sched.refresh()
            except Exception:
                pass
        # авто-обновление раз в несколько часов и только вне сеансов
        if time.time() - last_check > UPDATE_EVERY_H * 3600 and quiet_now(sched):
            last_check = time.time()
            info = []
            found = find_update(info)
            if info and info[0]:
                wdlog("ОБНОВЛЕНИЕ: не удалось проверить — " + info[0])
            if found:
                apply_update(*found)
        try:
            alive = process_alive(int(open(PIDFILE).read().strip()))
        except Exception:
            alive = False
        if not alive:
            wdlog("приложение не отвечает — перезапускаю")
            start_app_process()


if __name__ == "__main__":
    if "--summary" in sys.argv:
        # проверка сводки без окна: печатает строки главного экрана
        s = Summary()
        s.refresh()
        for ln in s.lines():
            print(ln)
        raise SystemExit(0)

    if "--report" in sys.argv:
        # отчёт за день без окна (дата: --report 2027-01-01)
        s = Summary()
        s.refresh()
        i = sys.argv.index("--report")
        d = dt.date.fromisoformat(sys.argv[i + 1]) if len(sys.argv) > i + 1 else None
        text, err = daily_report(s, d)
        print(text if not err else "ОШИБКА: " + err)
        raise SystemExit(1 if err else 0)

    if "--watchdog" in sys.argv:
        watchdog_mode()
        raise SystemExit(0)

    # одна копия приложения: если уже запущено — тихо выходим
    try:
        old_pid = int(open(PIDFILE).read().strip())
    except Exception:
        old_pid = 0
    if old_pid and old_pid != os.getpid() and process_alive(old_pid):
        raise SystemExit("Приложение уже запущено (pid %d)" % old_pid)

    # ротация журнала: за сезон scan.log не должен разрастаться
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 2_000_000:
            old_log = LOG + ".old"
            if os.path.exists(old_log):
                os.remove(old_log)
            os.rename(LOG, old_log)
    except OSError:
        pass

    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    try:
        App().run()
    finally:
        try:
            os.remove(PIDFILE)
        except OSError:
            pass
