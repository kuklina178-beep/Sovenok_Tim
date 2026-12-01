"""Telegram-бот «Совёнок Тим»: вход в мини-приложение.

Сама игра — только в мини-приложении (miniapp/, GitHub Pages). Бот встречает,
берёт согласие на обработку данных, открывает игру кнопкой и помогает с
вопросами. Прогресс ребёнка хранит мини-приложение в облаке Telegram.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import time
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from PIL import Image, ImageChops
from aiogram.types import (
    BotCommand, CallbackQuery, ErrorEvent, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
    KeyboardButton, MenuButtonWebApp, Message, ReplyKeyboardMarkup, WebAppInfo,
)

from app import access, billing, cards, db, diploma, docs, texts
from app.config import settings
from app.tasks import BLOCK_TITLES

logger = logging.getLogger(__name__)

bot = Bot(token=settings.bot_token)
dp = Dispatcher()


_VERSION = str(int(time.time()))  # новая версия после каждой выкладки — телефон не держит старую игру


def _app(user_id: int | None = None) -> WebAppInfo | None:
    """Адрес игры. Кнопка под полем ввода не сообщает игре, кто её открыл, поэтому
    админу в адрес кладётся метка (тот же хэш, что в data.js) — у него нет лимита игр."""
    if not settings.miniapp_url:
        return None
    url = settings.miniapp_url + ("&" if "?" in settings.miniapp_url else "?") + "v=" + _VERSION
    if user_id in settings.admin_ids:
        url += "&a=" + hashlib.sha256(f"tim:{user_id}".encode()).hexdigest()
        try:
            url += "&p=" + access.token(user_id, int(time.time()) + 10 * 365 * 86400)
        except Exception:
            logger.exception("Не удалось подписать пропуск администратору (проверьте ACCESS_PRIVATE_KEY)")
    elif user_id is not None and billing.until(user_id):
        # пропуск со сроком подписки (игра проверяет подпись и сама закрывает доступ по сроку)
        try:
            url += "&p=" + access.token(user_id, int(billing.until(user_id).timestamp()))
        except Exception:
            logger.exception("Не удалось подписать пропуск подписчику %s (проверьте ACCESS_PRIVATE_KEY)", user_id)
    return WebAppInfo(url=url)


def _main_kb(user_id: int | None = None) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=texts.BTN_OPEN, web_app=_app(user_id))]] if _app() else []
    if user_id is not None and not billing.is_paid(user_id):
        rows.append([KeyboardButton(text=texts.BTN_BUY)])
    rows.append([KeyboardButton(text=texts.BTN_START), KeyboardButton(text=texts.BTN_HELP)])
    rows.append([KeyboardButton(text=texts.BTN_DELETE)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


def _open_kb(user_id: int | None = None) -> InlineKeyboardMarkup | None:
    if not _app():
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=texts.BTN_OPEN, web_app=_app(user_id))]])


def _big(key: str):
    """Исходная картинка, увеличенная до 1024 px: маленькую Telegram ставит
    в широкий пузырь подписи и заливает края серым."""
    src = cards.asset(key)
    if not src:
        return None
    out = cards.CACHE_DIR / f"big_{key.replace('/', '_')}_{int(src.stat().st_mtime)}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        im = Image.open(src).convert("RGB")
        # обрезаем пустой фон вокруг рисунка, оставляя узкий отступ
        bg = Image.new("RGB", im.size, im.getpixel((2, 2)))
        diff = ImageChops.difference(im, bg).convert("L").point(lambda v: 255 if v > 24 else 0)
        box = diff.getbbox() or (0, 0, *im.size)
        side = int(max(box[2] - box[0], box[3] - box[1]) * 1.08)
        cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
        sq = Image.new("RGB", (side, side), im.getpixel((2, 2)))
        sq.paste(im, (side // 2 - cx, side // 2 - cy))
        sq.resize((1024, 1024), Image.LANCZOS).save(out, quality=92)
    return out


async def _send_pic(chat_id: int, key: str, caption: str, markup=None) -> None:
    """Картинка как сгенерирована (без карточки и полей) с подписью."""
    try:
        pic = await asyncio.to_thread(_big, key)
        if pic:
            await bot.send_photo(chat_id, FSInputFile(pic), caption=caption, reply_markup=markup)
            return
    except Exception:
        logger.exception("Не удалось отправить картинку %s — шлю текстом", key)
    await bot.send_message(chat_id, caption, reply_markup=markup)


async def _welcome(chat_id: int) -> None:
    """Приветствие: совёнок + кнопка игры (и закреплённая клавиатура внизу)."""
    if not _app():
        await bot.send_message(chat_id, "Игра ещё не подключена (MINIAPP_URL пуст в .env).")
        return
    await _send_pic(chat_id, texts.PIC_HELLO, texts.WELCOME, _open_kb(chat_id))
    await bot.send_message(chat_id, "Кнопка игры всегда внизу 👇", reply_markup=_main_kb(chat_id))


# --- политика конфиденциальности и оферта ----------------------------------

def _consent_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📄 Политика конфиденциальности", callback_data="doc:privacy:0")],
        [InlineKeyboardButton(text="📄 Публичная оферта", callback_data="doc:offer:0")],
        [InlineKeyboardButton(text="✅ Согласен(на)", callback_data="consent")],
    ])


def _doc_kb(kind: str, page: int) -> InlineKeyboardMarkup:
    """Листалка документа: ◀️ 1/2 ▶️ и «Закрыть»."""
    total = len(docs.pages(kind))
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"doc:{kind}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total}", callback_data="doc:noop"))
    if page < total - 1:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"doc:{kind}:{page + 1}"))
    return InlineKeyboardMarkup(inline_keyboard=[nav, [InlineKeyboardButton(text="✖️ Закрыть", callback_data="doc:close")]])


@dp.message(Command("privacy"))
async def cmd_privacy(message: Message) -> None:
    await message.answer(docs.pages("privacy")[0], parse_mode="HTML", reply_markup=_doc_kb("privacy", 0))


@dp.message(Command("offer"))
async def cmd_offer(message: Message) -> None:
    await message.answer(docs.pages("offer")[0], parse_mode="HTML", reply_markup=_doc_kb("offer", 0))


@dp.callback_query(F.data == "doc:noop")
async def cb_doc_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@dp.callback_query(F.data == "doc:close")
async def cb_doc_close(callback: CallbackQuery) -> None:
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass


def _is_doc_message(message: Message) -> bool:
    # на сообщении уже есть «Закрыть» — листаем его; иначе документ открыли с экрана
    # согласия — присылаем отдельным сообщением, чтобы не потерять кнопку «Согласен(на)»
    markup = message.reply_markup
    return bool(markup) and any(b.callback_data == "doc:close" for row in markup.inline_keyboard for b in row)


@dp.callback_query(F.data.regexp(r"^doc:(privacy|offer):\d+$"))
async def cb_doc_page(callback: CallbackQuery) -> None:
    _, kind, page_raw = callback.data.split(":")
    pages = docs.pages(kind)
    page = max(0, min(int(page_raw), len(pages) - 1))
    await callback.answer()
    kb = _doc_kb(kind, page)
    try:
        if _is_doc_message(callback.message):
            await callback.message.edit_text(pages[page], parse_mode="HTML", reply_markup=kb)
        else:
            await callback.message.answer(pages[page], parse_mode="HTML", reply_markup=kb)
    except Exception:
        logger.exception("Не удалось показать страницу документа %s/%s", kind, page)


async def _entry(chat_id: int, user_id: int) -> None:
    user = await db.ensure_user(user_id)
    if user["consent_ver"] != settings.terms_version:
        if not user["consent_ver"]:
            # новый пользователь — сначала знакомство с совёнком
            await _send_pic(chat_id, texts.PIC_GREETING, texts.GREETING)
        await bot.send_message(
            chat_id, texts.consent_text(),
            reply_markup=_consent_kb(),
        )
        return
    await _welcome(chat_id)


@dp.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    await message.answer("Совёнок Тим на связи 🦉 Кнопки «Старт» и «Поддержка» теперь всегда внизу 👇",
                         reply_markup=_main_kb(message.from_user.id))
    if command.args and command.args.startswith("d_"):
        # игра открыла чат по ссылке t.me/<бот>?start=d_… — сразу присылаем диплом
        user = await db.ensure_user(message.from_user.id)
        if user["consent_ver"] == settings.terms_version:
            parsed = _diploma_args(command.args[2:])
            if parsed:
                await _send_diploma(message, *parsed)
                return
    if command.args == "buy":
        # «Купить доступ» в игре открывает чат по ссылке t.me/<бот>?start=buy
        user = await db.ensure_user(message.from_user.id)
        if user["consent_ver"] == settings.terms_version:
            await _buy(message)
            return
    await _entry(message.chat.id, message.from_user.id)


@dp.message(F.text == texts.BTN_START)
async def on_start_button(message: Message) -> None:
    await _entry(message.chat.id, message.from_user.id)


async def _buy(message: Message, user=None) -> None:
    user = user or message.from_user
    if user.id in settings.admin_ids:
        await message.answer("У вас админский доступ — оплата не нужна 🦉", reply_markup=_open_kb(user.id))
        return
    # и первая оплата, и продление (месяц прибавляется к оставшемуся сроку)
    err = await billing.start_checkout(bot, message.chat.id, user.id, user.username)
    if err:
        await message.answer(err, reply_markup=_main_kb(user.id))


@dp.callback_query(F.data == "buy")
async def on_buy_button(callback: CallbackQuery) -> None:
    await callback.answer()
    await _buy(callback.message, callback.from_user)


@dp.message(F.text == texts.BTN_BUY)
async def on_buy(message: Message) -> None:
    await _buy(message)


@dp.callback_query(F.data.startswith("paycheck:"))
async def on_paycheck(callback: CallbackQuery) -> None:
    result = await billing.check_payment(bot, callback.data.split(":", 1)[1], _app)
    texts_by_result = {
        billing.CheckResult.CREDITED: "Оплата прошла! 🎉",
        billing.CheckResult.ALREADY: "Доступ уже открыт 🦉",
        billing.CheckResult.WAITING: "Оплата ещё не поступила. Если уже оплатили — подождите минуту.",
        billing.CheckResult.CANCELED: "Платёж отменён или ссылка истекла.",
        billing.CheckResult.MISMATCH: "Сумма не совпала — мы проверим вручную и напишем.",
        billing.CheckResult.CHARGEBACK: "Платёж возвращён банком.",
        billing.CheckResult.ERROR: "Не удалось проверить оплату, попробуйте через минуту.",
    }
    await callback.answer(texts_by_result[result], show_alert=result is not billing.CheckResult.CREDITED)


def _diploma_args(raw: str) -> tuple[str, int, int, list[str]] | None:
    """«звёзды.награды.темы(битами).имя» в base64url → данные диплома."""
    try:
        text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        stars, medals, mask, name = text.split(".", 3)
        titles = list(BLOCK_TITLES.values())
        topics = [t for i, t in enumerate(titles) if int(mask) >> i & 1]
        return name[:30], int(stars), int(medals), topics
    except (ValueError, UnicodeDecodeError):
        return None


async def _send_diploma(message: Message, name: str, stars: int, medals: int, topics: list[str]) -> None:
    png, pdf = await asyncio.to_thread(diploma.make, message.from_user.id, name, stars, medals, topics)
    await message.answer_photo(FSInputFile(png), caption="🎓 Поздравляем! Это диплом выпускника Школы Мудрых Сов.")
    await message.answer_document(FSInputFile(pdf, filename="Диплом_Совёнок_Тим.pdf"),
                                  caption="Файл для печати (А4).", reply_markup=_main_kb(message.from_user.id))


@dp.callback_query(F.data == "consent")
async def on_consent(callback: CallbackQuery) -> None:
    await db.ensure_user(callback.from_user.id)
    await db.set_consent(callback.from_user.id, settings.terms_version)
    await callback.answer()
    await callback.message.edit_reply_markup(reply_markup=None)
    await _welcome(callback.message.chat.id)


@dp.message(F.text == texts.BTN_HELP)
async def on_help(message: Message) -> None:
    contact = settings.support_contact or "контакт поддержки пока не указан"
    await message.answer(texts.HELP_TEXT.format(open=texts.BTN_OPEN, contact=contact), reply_markup=_main_kb(message.from_user.id))


@dp.message(F.text == texts.BTN_DELETE)
async def on_delete(message: Message) -> None:
    await message.answer(
        "Удалить ваши данные из бота (Telegram ID и согласие)? Отменить будет нельзя.\n\n"
        "Звёзды и успехи ребёнка хранятся в самой игре — их сбрасывает кнопка "
        "«Взрослым → Начать заново».",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🗑 Да, удалить", callback_data="del:yes"),
            InlineKeyboardButton(text="Отмена", callback_data="del:no"),
        ]]),
    )


@dp.callback_query(F.data.startswith("del:"))
async def on_delete_confirm(callback: CallbackQuery) -> None:
    await callback.answer()
    if callback.data == "del:yes":
        await db.delete_user(callback.from_user.id)
        await callback.message.edit_text("Данные удалены. Чтобы начать заново — /start")
    else:
        await callback.message.edit_text("Хорошо, ничего не удаляем 🙂")


@dp.message(F.web_app_data)
async def on_app_data(message: Message) -> None:
    """Игра прислала данные (кнопкой «🦉 Открыть игру»): сейчас это просьба о дипломе."""
    try:
        data = json.loads(message.web_app_data.data)
    except ValueError:
        return
    if data.get("t") != "diploma":
        return
    name = str(data.get("name", ""))[:30]
    topics = [str(x)[:40] for x in data.get("topics", [])][:13]
    await _send_diploma(message, name, int(data.get("stars", 0)), int(data.get("medals", 0)), topics)


@dp.message()
async def on_other(message: Message) -> None:
    await message.answer(f"Играть можно в игре — нажми «{texts.BTN_OPEN}» 🦉", reply_markup=_main_kb(message.from_user.id))


@dp.error()
async def on_error(event: ErrorEvent) -> bool:
    """Любая необработанная ошибка: в журнал, администраторам — коротко в Telegram
    (журнал хостинга может быть недоступен), человеку — понятное сообщение."""
    exc = event.exception
    logger.error("Необработанная ошибка в обработчике", exc_info=exc)
    update = event.update
    user_id = update.message.chat.id if update.message else (
        update.callback_query.from_user.id if update.callback_query else None)
    brief = f"{type(exc).__name__}: {str(exc)[:300]}"
    for admin_id in settings.admin_ids:
        try:
            await bot.send_message(admin_id, f"⚠️ Ошибка бота (у пользователя {user_id}):\n{brief}")
        except Exception:
            pass
    if user_id and user_id not in settings.admin_ids:
        try:
            await bot.send_message(user_id, "Что-то пошло не так 😔 Попробуйте ещё раз или нажмите «🆘 Помощь».")
        except Exception:
            pass
    return True


async def main() -> None:
    await db.init()
    await billing.load_subs()
    asyncio.create_task(billing.poll_loop(bot, _app))  # фоновая проверка оплат Platega
    asyncio.create_task(billing.reminder_loop(bot))   # напоминания о продлении подписки
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Начать"),
            BotCommand(command="privacy", description="Политика конфиденциальности"),
            BotCommand(command="offer", description="Публичная оферта"),
        ])
    except Exception:
        logger.warning("Не удалось задать меню команд")
    try:
        await bot.set_my_description(description=texts.DESCRIPTION)
        await bot.set_my_short_description(short_description=texts.SHORT_DESCRIPTION)
    except Exception:
        logger.exception("Не удалось поставить описание бота")
    if _app():
        # Кнопка «Играть» слева от поля ввода — как у Академии Рыжика.
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Играть", web_app=_app()))
        except Exception:
            logger.exception("Не удалось поставить кнопку мини-приложения")
    logger.info("Бот запущен")
    await dp.start_polling(bot)
