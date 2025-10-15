import os
import json
import uuid
import tempfile
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Tuple

from cryptography.fernet import Fernet, InvalidToken
from telegram import (
    Update,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ========= НАСТРОЙКИ =========
BOT_TOKEN = os.getenv("BOT_TOKEN", "8233032553:AAFX1UG9N7QiHN6qNZdEyMkeIQNj-m2ATmQ")
PASSWORD = "112233"
DATA_FILE = "data.enc"
KEY_FILE = "secret.key"

# Кнопки ReplyKeyboard (главное меню)
BTN_ADD = "Записать номер"
BTN_VIEW = "Просмотреть записанные номера"
BTN_EDIT = "Редактировать"
BTN_SEARCH = "Поиск"
BTN_START = "/start"

MAIN_KB = ReplyKeyboardMarkup(
    [[BTN_ADD, BTN_VIEW], [BTN_EDIT, BTN_SEARCH], [BTN_START]],
    resize_keyboard=True
)

# Подменю Поиск
BTN_SEARCH_BY_PLATE = "Поиск по номеру"
BTN_SEARCH_BY_DATE = "Поиск по дате"
BTN_SEARCH_BY_NOTE = "Поиск по заметке"
BTN_BACK = "Назад"

SEARCH_KB = ReplyKeyboardMarkup(
    [[BTN_SEARCH_BY_PLATE], [BTN_SEARCH_BY_DATE], [BTN_SEARCH_BY_NOTE], [BTN_BACK]],
    resize_keyboard=True,
)

# Состояния диалога
AUTH, MENU, GET_PLATE, GET_COMMENT, SEARCH_MODE, SEARCH_INPUT, EDIT_FLOW, EDIT_WAIT_NEW_PLATE, EDIT_WAIT_NEW_COMMENT = range(9)

PAGE_SIZE = 10


# ========= ШИФРОВАНИЕ / ХРАНИЛИЩЕ =========
def _get_cipher() -> Fernet:
    if not os.path.exists(KEY_FILE):
        key = Fernet.generate_key()
        with open(KEY_FILE, "wb") as f:
            f.write(key)
    else:
        with open(KEY_FILE, "rb") as f:
            key = f.read()
    return Fernet(key)

def _read_raw_bytes(path: str) -> bytes:
    if not os.path.exists(path):
        return b""
    with open(path, "rb") as f:
        return f.read()

def _atomic_write_bytes(path: str, data: bytes) -> None:
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp_enc_", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass

def load_data() -> List[Dict[str, Any]]:
    cipher = _get_cipher()
    raw = _read_raw_bytes(DATA_FILE)
    if not raw:
        return []
    try:
        decrypted = cipher.decrypt(raw)
        obj = json.loads(decrypted.decode("utf-8"))
        if isinstance(obj, list):
            # Назначим id старым записям, если отсутствуют
            changed = False
            for r in obj:
                if "id" not in r:
                    r["id"] = str(uuid.uuid4())
                    changed = True
            if changed:
                save_data(obj)
            return obj
        return []
    except (InvalidToken, json.JSONDecodeError):
        return []

def save_data(records: List[Dict[str, Any]]) -> None:
    cipher = _get_cipher()
    payload = json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8")
    encrypted = cipher.encrypt(payload)
    _atomic_write_bytes(DATA_FILE, encrypted)

def now_iso_utc() -> str:
    # создаём временную зону UTC+3 (Москва)
    tz_moscow = timezone(timedelta(hours=3))
    now = datetime.now(tz=tz_moscow)
    # форматируем в виде: 15.10.2025 14:35 (UTC+3)
    return now.strftime("%d.%m.%Y %H:%M")

def normalize_plate(plate: str) -> str:
    return " ".join((plate or "").strip().split()).upper()

def format_record(r: Dict[str, Any]) -> str:
    return f"{r['timestamp']} — {r['plate']} — {r['comment']}"

def paginate(items: List[Any], page: int, page_size: int = PAGE_SIZE) -> Tuple[List[Any], int]:
    total_pages = max(1, (len(items) + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size
    end = start + page_size
    return items[start:end], total_pages

async def send_in_chunks(update_or_ctx, text: str, chunk_size: int = 3500):
    # Универсал: умеет работать и с Update.message, и с CallbackQuery.message
    if isinstance(update_or_ctx, Update):
        target = update_or_ctx.message
    else:
        # callback context carries .message
        target = update_or_ctx
    for i in range(0, len(text), chunk_size):
        await target.reply_text(text[i:i + chunk_size])


# ========= ОБРАБОТЧИКИ =========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Привет! Для доступа введите пароль:", reply_markup=ReplyKeyboardRemove())
    return AUTH

async def auth(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pwd = (update.message.text or "").strip()
    if pwd == PASSWORD:
        context.user_data["authed"] = True
        await update.message.reply_text("Пароль верный. Выберите действие:", reply_markup=MAIN_KB)
        return MENU
    else:
        await update.message.reply_text("Неверный пароль. Попробуйте ещё раз:")
        return AUTH

# ----- Главное меню -----
async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.user_data.get("authed"):
        await update.message.reply_text("Сначала введите пароль. /start")
        return AUTH

    text = (update.message.text or "").strip()
    if text == BTN_START:
        await start(update, context)
        return AUTH
    if text == BTN_ADD:
        await update.message.reply_text("Введите гос. номер автомобиля:", reply_markup=ReplyKeyboardRemove())
        return GET_PLATE

    elif text == BTN_VIEW:
        records = load_data()
        if not records:
            await update.message.reply_text("Записей пока нет.", reply_markup=MAIN_KB)
            return MENU
        lines = ["Все записанные номера:"]
        for r in reversed(records):
            comment = r.get("comment", "")
            if len(comment) > 13:
                comment = comment[:13].rstrip() + "…"
            lines.append(f"{r['timestamp']} — {r['plate']} — {comment}")

        await send_in_chunks(update, "\n".join(lines))
        await update.message.reply_text("Готово.", reply_markup=MAIN_KB)
        return MENU

    elif text == BTN_EDIT:
        # Запускаем листинг редактирования с первой страницы
        context.user_data["edit_page"] = 0
        await show_edit_page(update, context, page=0)
        return EDIT_FLOW

    elif text == BTN_SEARCH:
        await update.message.reply_text("Выберите вид поиска:", reply_markup=SEARCH_KB)
        return SEARCH_MODE

    elif text == BTN_BACK:
        await update.message.reply_text("Выберите действие:", reply_markup=MAIN_KB)
        return MENU

    else:
        await update.message.reply_text("Пожалуйста, воспользуйтесь кнопками меню.", reply_markup=MAIN_KB)
        return MENU

# ----- Запись нового номера -----
async def get_plate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plate = normalize_plate(update.message.text or "")
    if not plate:
        await update.message.reply_text("Пустой номер. Введите гос. номер автомобиля ещё раз:")
        return GET_PLATE

    context.user_data["plate"] = plate
    await update.message.reply_text("Введите комментарий к этому номеру:")
    return GET_COMMENT

async def get_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    comment = (update.message.text or "").strip()
    plate = context.user_data.get("plate")
    if plate is None:
        await update.message.reply_text("Что-то пошло не так. Начните заново: /start")
        return ConversationHandler.END

    records = load_data()
    prev = [r for r in records if normalize_plate(r.get("plate", "")) == plate]

    new_record = {
        "id": str(uuid.uuid4()),
        "timestamp": now_iso_utc(),
        "plate": plate,
        "comment": comment or "-",
    }
    records.append(new_record)
    save_data(records)

    await update.message.reply_text("Номер записан.")

    if prev:
        lines = ["Гос. номер ранее был записан. История:"]
        for r in prev:
            lines.append(f"- {format_record(r)}")
        await send_in_chunks(update, "\n".join(lines))
    else:
        await update.message.reply_text("Гос. номер записан впервые.")

    context.user_data.pop("plate", None)
    await update.message.reply_text("Выберите действие:", reply_markup=MAIN_KB)
    return MENU

# ========= РЕДАКТИРОВАНИЕ =========
def build_edit_keyboard(records: List[Dict[str, Any]], page: int, total_pages: int, mode_prefix: str = "edit") -> InlineKeyboardMarkup:
    """
    mode_prefix:
      - "edit" для экрана выбора записи
      - "search" для листинга результатов поиска (нажатие просто покажет запись — без действий)
    """
    rows = []
    for r in records:
        title = f"{r['timestamp']} • {r['plate']} • {r['comment']}"
        # Урезаем длинные строки до разумной длины
        if len(title) > 90:
            title = title[:87] + "…"
        if mode_prefix == "edit":
            cb = f"edit_select:{r['id']}:{page}"
        else:
            cb = f"search_show:{r['id']}:{page}"
        rows.append([InlineKeyboardButton(title, callback_data=cb)])

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀ Влево", callback_data=f"{mode_prefix}_page:{page-1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton("Вправо ▶", callback_data=f"{mode_prefix}_page:{page+1}"))
    if nav:
        rows.append(nav)

    if mode_prefix == "edit":
        rows.append([InlineKeyboardButton("Назад в меню", callback_data="edit_back_menu")])
    else:
        rows.append([InlineKeyboardButton("Назад к поиску", callback_data="search_back_menu")])

    return InlineKeyboardMarkup(rows)

async def show_edit_page(update_or_query, context: ContextTypes.DEFAULT_TYPE, page: int):
    records = load_data()
    page_items, total_pages = paginate(list(reversed(records)), page, PAGE_SIZE)  # новые сверху
    kb = build_edit_keyboard(page_items, page, total_pages, mode_prefix="edit")
    text = f"Выберите запись для редактирования (страница {page+1}/{total_pages}):"
    if isinstance(update_or_query, Update):
        await update_or_query.message.reply_text(text, reply_markup=kb)
    else:
        await update_or_query.edit_message_text(text, reply_markup=kb)

# Коллбеки редактирования
async def on_edit_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data.startswith("edit_page:"):
        page = int(data.split(":")[1])
        context.user_data["edit_page"] = page
        await show_edit_page(query, context, page)
        return EDIT_FLOW

    if data == "edit_back_menu":
        await query.edit_message_text("Выберите действие:", reply_markup=None)
        await query.message.reply_text("Главное меню:", reply_markup=MAIN_KB)
        return MENU

    if data.startswith("edit_select:"):
        _, rec_id, page_str = data.split(":")
        context.user_data["selected_id"] = rec_id
        context.user_data["edit_page"] = int(page_str)
        # Показать кнопки Действия
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Изменить", callback_data="edit_action:modify"),
                InlineKeyboardButton("Удалить", callback_data="edit_action:delete"),
            ],
            [InlineKeyboardButton("◀ Назад к списку", callback_data="edit_action:back")],
        ])
        # Показать короткую сводку записи
        rec = next((r for r in load_data() if r["id"] == rec_id), None)
        if rec:
            txt = "Запись:\n" + format_record(rec)
        else:
            txt = "Запись не найдена (возможно, была удалена)."
        await query.edit_message_text(txt, reply_markup=kb)
        return EDIT_FLOW

    if data.startswith("edit_action:"):
        action = data.split(":")[1]
        rec_id = context.user_data.get("selected_id")
        if action == "back":
            page = int(context.user_data.get("edit_page", 0))
            await show_edit_page(query, context, page)
            return EDIT_FLOW

        if not rec_id:
            await query.message.reply_text("Нет выбранной записи. Возврат к меню.", reply_markup=MAIN_KB)
            return MENU

        records = load_data()
        idx = next((i for i, r in enumerate(records) if r["id"] == rec_id), None)

        if idx is None:
            await query.edit_message_text("Запись не найдена (возможно, уже удалена).")
            page = int(context.user_data.get("edit_page", 0))
            await show_edit_page(query, context, page)
            return EDIT_FLOW

        if action == "delete":
            deleted = records.pop(idx)
            save_data(records)
            await query.edit_message_text("Запись удалена:\n" + format_record(deleted))
            page = int(context.user_data.get("edit_page", 0))
            await show_edit_page(update.callback_query, context, page)
            return EDIT_FLOW

        if action == "modify":
            # Запрашиваем новый номер
            await query.edit_message_text("Введите НОВЫЙ гос. номер (или отправьте '-' чтобы оставить прежний):")
            return EDIT_WAIT_NEW_PLATE

    # На всякий случай
    return EDIT_FLOW

async def edit_wait_new_plate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if text != "-":
        context.user_data["new_plate"] = normalize_plate(text)
    else:
        context.user_data["new_plate"] = None
    await update.message.reply_text("Введите НОВЫЙ комментарий (или отправьте '-' чтобы оставить прежний):")
    return EDIT_WAIT_NEW_COMMENT

async def edit_wait_new_comment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if text != "-":
        context.user_data["new_comment"] = text
    else:
        context.user_data["new_comment"] = None

    rec_id = context.user_data.get("selected_id")
    records = load_data()
    rec = next((r for r in records if r["id"] == rec_id), None)
    if not rec:
        await update.message.reply_text("Запись не найдена. Возврат к меню.", reply_markup=MAIN_KB)
        return MENU

    new_plate = context.user_data.get("new_plate")
    new_comment = context.user_data.get("new_comment")
    if new_plate is not None and new_plate.strip():
        rec["plate"] = new_plate
    if new_comment is not None and new_comment.strip():
        rec["comment"] = new_comment
    # Обновим отметку времени изменения? По ТЗ не требуется — оставим как есть.

    save_data(records)
    await update.message.reply_text("Изменения сохранены.\n" + format_record(rec))

    # Очистка временных полей
    for k in ["new_plate", "new_comment", "selected_id"]:
        context.user_data.pop(k, None)

    # Вернёмся на ту же страницу списка
    page = int(context.user_data.get("edit_page", 0))
    await show_edit_page(update, context, page)
    return EDIT_FLOW


# ========= ПОИСК =========
async def search_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    if text == BTN_BACK:
        await update.message.reply_text("Выберите действие:", reply_markup=MAIN_KB)
        return MENU

    # Определяем режим поиска
    if text == BTN_SEARCH_BY_PLATE:
        context.user_data["search_mode"] = "plate"
        await update.message.reply_text("Введите номер (полностью или часть):", reply_markup=ReplyKeyboardRemove())
        return SEARCH_INPUT
    elif text == BTN_SEARCH_BY_DATE:
        context.user_data["search_mode"] = "date"
        await update.message.reply_text("Введите дату или её часть (например, 2025 или 15.10.2025):", reply_markup=ReplyKeyboardRemove())
        return SEARCH_INPUT
    elif text == BTN_SEARCH_BY_NOTE:
        context.user_data["search_mode"] = "note"
        await update.message.reply_text("Введите текст для поиска в комментарии:", reply_markup=ReplyKeyboardRemove())
        return SEARCH_INPUT
    else:
        await update.message.reply_text("Выберите один из вариантов поиска.", reply_markup=SEARCH_KB)
        return SEARCH_MODE

def filter_records(query: str, mode: str, records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    if mode == "plate":
        qn = normalize_plate(q)
        return [r for r in records if qn in normalize_plate(r.get("plate", ""))]
    elif mode == "date":
        ql = q.lower()
        return [r for r in records if ql in (r.get("timestamp", "").lower())]
    elif mode == "note":
        ql = q.lower()
        return [r for r in records if ql in (r.get("comment", "").lower())]
    return []

async def search_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query_text = (update.message.text or "").strip()
    mode = context.user_data.get("search_mode")
    records = list(reversed(load_data()))  # новые сверху
    matched = filter_records(query_text, mode, records)

    if not matched:
        await update.message.reply_text("Совпадений не найдено.", reply_markup=SEARCH_KB)
        return SEARCH_MODE

    # Сохраним результаты и покажем страницу 0
    context.user_data["search_results"] = matched
    context.user_data["search_page"] = 0

    await show_search_page(update, context, page=0)
    return SEARCH_MODE

async def show_search_page(update_or_query, context: ContextTypes.DEFAULT_TYPE, page: int):
    results = context.user_data.get("search_results", [])
    page_items, total_pages = paginate(results, page, PAGE_SIZE)
    kb = build_edit_keyboard(page_items, page, total_pages, mode_prefix="search")
    text_lines = [f"Результаты поиска (страница {page+1}/{total_pages}):"]
    for r in page_items:
        text_lines.append(f"- {format_record(r)}")
    text = "\n".join(text_lines)

    # Отправим/обновим сообщение
    if isinstance(update_or_query, Update) and update_or_query.message:
        await update_or_query.message.reply_text(text, reply_markup=kb)
    else:
        await update_or_query.edit_message_text(text, reply_markup=kb)

# Коллбеки поиска (пагинация/назад)
async def on_search_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data.startswith("search_page:"):
        page = int(data.split(":")[1])
        context.user_data["search_page"] = page
        await show_search_page(query, context, page)
        return SEARCH_MODE

    if data == "search_back_menu":
        await query.edit_message_text("Выберите вид поиска:", reply_markup=None)
        await query.message.reply_text("Меню поиска:", reply_markup=SEARCH_KB)
        return SEARCH_MODE

    if data.startswith("search_show:"):
        # По ТЗ достаточно показать список; доп. действий не требуется
        _, rec_id, _page = data.split(":")
        rec = next((r for r in load_data() if r["id"] == rec_id), None)
        if rec:
            await query.edit_message_text("Запись:\n" + format_record(rec), reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("Назад к результатам", callback_data=f"search_page:{context.user_data.get('search_page',0)}")]]
            ))
        else:
            await query.edit_message_text("Запись не найдена.")
        return SEARCH_MODE

    return SEARCH_MODE


# ========= ПРОЧЕЕ =========
async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Диалог завершён. Наберите /start для начала.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END

async def fallback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("authed"):
        await update.message.reply_text("Не понял. Возврат в меню.", reply_markup=MAIN_KB)
        return MENU
    else:
        await update.message.reply_text("Сначала введите пароль. /start")
        return AUTH


def main():
    if not BOT_TOKEN or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        raise SystemExit("Укажите токен бота: задайте переменную окружения BOT_TOKEN или впишите в код.")

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            AUTH: [MessageHandler(filters.TEXT & ~filters.COMMAND, auth)],

            MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, menu)],

            GET_PLATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_plate)],
            GET_COMMENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_comment)],

            EDIT_FLOW: [
                CallbackQueryHandler(on_edit_callback, pattern=r"^edit_"),
                MessageHandler(filters.ALL & ~filters.COMMAND, fallback),
            ],
            EDIT_WAIT_NEW_PLATE: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_wait_new_plate)],
            EDIT_WAIT_NEW_COMMENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, edit_wait_new_comment)],

            SEARCH_MODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, search_menu),
                CallbackQueryHandler(on_search_callback, pattern=r"^search_"),
            ],
            SEARCH_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, search_input)],
        },
        fallbacks=[CommandHandler("cancel", cancel), MessageHandler(filters.ALL, fallback)],
        name="main_conversation",
        persistent=False,
    )

    app.add_handler(conv)
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
