import os
import asyncio
import random
from datetime import datetime
from typing import Optional, List, Dict, Any
from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import (
    Message, ReplyKeyboardMarkup, KeyboardButton, 
    InlineKeyboardMarkup, InlineKeyboardButton, Poll, CallbackQuery
)
from aiogram.filters import Command, BaseFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from dotenv import load_dotenv
import database as db
from yandex_books_parser import parse_book_page, normalize_name
from litres_parser import parse_litres_page
from google_books_parser import parse_google_books_page
import aiohttp

# --- Загрузка переменных ---
load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
GROUP_CHAT_ID_STR = os.getenv("GROUP_CHAT_ID")

if not TOKEN:
    raise ValueError("BOT_TOKEN не установлен в переменных окружения")
if not GROUP_CHAT_ID_STR:
    raise ValueError("GROUP_CHAT_ID не установлен в переменных окружения")

try:
    GROUP_CHAT_ID = int(GROUP_CHAT_ID_STR)
except ValueError:
    raise ValueError(f"GROUP_CHAT_ID должен быть числом, получено: {GROUP_CHAT_ID_STR}")

# --- Инициализация бота ---
bot = Bot(token=TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# --- Хранение ---
bot_admins = set()
active_polls = {}  # {poll_id: {"type": "genre", "date": "2025-04", ...}}

# --- Список жанров ---
GENRES_LIST = [
    "Фантастика", "Фэнтези", "Детектив", "Роман", "Триллер", "Ужасы",
    "Научная литература", "Биография", "Историческая проза", "Поэзия",
    "Драма", "Комедия", "Приключения", "Классическая литература", "Современная проза"
]

# --- FSM ---
class AddBook(StatesGroup):
    waiting_for_author = State()
    waiting_for_title = State()

class ReviewBook(StatesGroup):
    waiting_country = State()
    waiting_book_link = State()
    waiting_genre = State()
    waiting_pages = State()
    waiting_description = State()
    waiting_link_or_file = State()
    confirm = State()
    editing_field = State()

class VoteGenre(StatesGroup):
    choosing_genres = State()

class VoteBook(StatesGroup):
    choosing_genres = State()
    choosing_books = State()
    confirm_send = State()

class FinishVoting(StatesGroup):
    waiting_result = State()
    handling_tie = State()
    confirming_message = State()
    editing_message = State()

class VoteDiscussion(StatesGroup):
    choosing_book = State()
    choosing_date = State()
    choosing_time = State()
    confirming_options = State()

class ViewResults(StatesGroup):
    choosing_type = State()
    choosing_year = State()
    choosing_month = State()

class TopicSettings(StatesGroup):
    choosing_type = State()
    entering_topic_id = State()

class VotingMenu(StatesGroup):
    showing_menu = State()

class AnnounceBook(StatesGroup):
    confirm = State()

class AdminManagement(StatesGroup):
    choosing_action = State()

# --- Фильтр для проверки членства в группе ---
class IsMemberFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        if message.chat.type != "private":
            return False
        try:
            member = await message.bot.get_chat_member(GROUP_CHAT_ID, message.from_user.id)
            is_member = member.status not in ("left", "kicked")
            if not is_member:
                await message.answer("🤖 Я Вас не знаю.\n\nПрисоединитесь к группе книжного клуба.")
            return is_member
        except Exception:
            return False

# --- Роутер только для ЛС ---
private_router = Router()
private_router.message.filter(F.chat.type == "private", IsMemberFilter())
dp.include_router(private_router)

# --- Утилиты для работы с БД (используются функции из database.py) ---

async def refresh_bot_admins():
    global bot_admins
    try:
        admins = await bot.get_chat_administrators(GROUP_CHAT_ID)
        admin_ids = {
            admin.user.id
            for admin in admins
            if admin.status in ("creator", "administrator")
        }
        bot_admins = admin_ids
        
        # Убеждаемся, что все админы имеют роль в БД (по умолчанию 'active')
        for admin_id in admin_ids:
            await db.get_admin_role(admin_id)  # Создаст роль, если её нет
        
        print(f"✅ Админы бота обновлены: {admin_ids}")
    except Exception as e:
        print(f"❌ Не удалось получить админов группы: {e}")

def is_bot_admin(user_id: int) -> bool:
    return user_id in bot_admins

# --- Функции для работы с результатами голосования ---

async def get_poll_results(poll_id: str, message_id: int, message_thread_id: int = None) -> Optional[dict]:
    """Получить результаты голосования из Telegram"""
    try:
        # Пробуем остановить опрос, чтобы получить финальные результаты
        try:
            # В aiogram 3.0 stop_poll не принимает message_thread_id
            # message_id уже уникален в рамках чата, включая форумы
            poll = await bot.stop_poll(chat_id=GROUP_CHAT_ID, message_id=message_id)
            
            if poll:
                results = {}
                for option in poll.options:
                    results[option.text] = option.voter_count
                return {
                    'question': poll.question,
                    'options': [opt.text for opt in poll.options],
                    'results': results,
                    'total_voters': poll.total_voter_count
                }
        except Exception as stop_error:
            error_msg = str(stop_error).lower()
            print(f"Ошибка при остановке опроса: {stop_error}")
            
            # Если опрос уже остановлен или сообщение не найдено
            if any(phrase in error_msg for phrase in [
                "poll is not active", "poll already closed", "poll is closed", 
                "poll has already been closed", "has already been closed",
                "message not found", "bad request: message to stop poll not found",
                "telegram server says - bad request: poll has already been closed"
            ]):
                print(f"Опрос уже остановлен или сообщение не найдено.")
                print(f"В Telegram Bot API нет способа получить результаты уже остановленного опроса.")
                print(f"Пользователю будет предложено ввести результаты вручную.")
                return None
            else:
                # Другая ошибка - пробрасываем дальше
                print(f"Неизвестная ошибка: {stop_error}")
                raise
        
    except Exception as e:
        print(f"Ошибка при получении результатов голосования: {e}")
        import traceback
        traceback.print_exc()
    return None

def find_tie_winners(results: dict) -> List[str]:
    """Найти варианты с максимальным количеством голосов (ничья)"""
    if not results or not results.get('results'):
        return []
    
    vote_counts = results['results']
    if not vote_counts:
        return []
    
    max_votes = max(vote_counts.values())
    winners = [option for option, votes in vote_counts.items() if votes == max_votes]
    
    # Если только один победитель, то ничьей нет
    if len(winners) == 1:
        return []
    
    return winners

def get_month_name_genitive(month: int) -> str:
    """Возвращает название месяца в родительном падеже (Февраля, Марта и т.д.)"""
    month_names_genitive = ['', 'Января', 'Февраля', 'Марта', 'Апреля', 'Мая', 'Июня',
                           'Июля', 'Августа', 'Сентября', 'Октября', 'Ноября', 'Декабря']
    return month_names_genitive[month] if 1 <= month <= 12 else str(month)

def format_genre_voting_message(month_genre: str, year: int, month: int) -> str:
    """Формирует текст сообщения о завершении голосования по жанрам"""
    month_name = get_month_name_genitive(month)
    return f"✅ Голосование {month_name} {year} завершено!\n\nЖанр месяца: {month_genre}"

def format_book_voting_message(author: str, title: str, year: int, month: int) -> str:
    """Формирует текст сообщения о завершении голосования по книге месяца"""
    month_name = get_month_name_genitive(month)
    return f"✅ Голосование {month_name} {year} завершено!\n\nКнига месяца: {author} — {title}"

def format_discussion_voting_message(selected_option: str, author: str = '', title: str = '') -> str:
    """Формирует текст сообщения о завершении голосования по обсуждению"""
    book_text = f" по книге \"{author} — {title}\"" if author and title else ""
    return f"✅ Голосование по обсуждению{book_text} завершено!\n\nВыбранное время: {selected_option}"

def generate_time_keyboard(selected_hour: int = None, selected_minute: int = None) -> InlineKeyboardMarkup:
    """Генерирует клавиатуру для выбора времени (часы 0-23, минуты 00, 15, 30, 45)"""
    keyboard = []
    
    # Заголовок
    if selected_hour is not None and selected_minute is not None:
        keyboard.append([InlineKeyboardButton(
            text=f"Выбрано: {selected_hour:02d}:{selected_minute:02d}",
            callback_data="time_none"
        )])
    else:
        keyboard.append([InlineKeyboardButton(
            text="Выберите время",
            callback_data="time_none"
        )])
    
    # Часы (0-23) - по 6 в ряд
    hours_rows = []
    for hour in range(24):
        if hour % 6 == 0:
            hours_rows.append([])
        prefix = "✅ " if hour == selected_hour else ""
        hours_rows[-1].append(InlineKeyboardButton(
            text=f"{prefix}{hour:02d}",
            callback_data=f"time_hour_{hour}"
        ))
    keyboard.extend(hours_rows)
    
    # Минуты (00, 15, 30, 45)
    minutes_row = []
    for minute in [0, 15, 30, 45]:
        prefix = "✅ " if minute == selected_minute else ""
        minutes_row.append(InlineKeyboardButton(
            text=f"{prefix}{minute:02d}",
            callback_data=f"time_minute_{minute}"
        ))
    keyboard.append(minutes_row)
    
    # Кнопка подтверждения
    if selected_hour is not None and selected_minute is not None:
        keyboard.append([InlineKeyboardButton(
            text="✅ Подтвердить время",
            callback_data="time_confirm"
        )])
    
    # Кнопка отмены
    keyboard.append([InlineKeyboardButton(
        text="❌ Отмена",
        callback_data="cancel_action"
    )])
    
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

def generate_calendar_keyboard(year: int, month: int, selected_dates: List[str] = None) -> InlineKeyboardMarkup:
    """Генерирует календарь для выбора дат"""
    if selected_dates is None:
        selected_dates = []
    
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Определяем количество дней в месяце
    if month == 2:
        days_in_month = 29 if (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0) else 28
    elif month in [4, 6, 9, 11]:
        days_in_month = 30
    else:
        days_in_month = 31
    
    keyboard = []
    
    # Заголовок с месяцем и годом
    keyboard.append([InlineKeyboardButton(
        text=f"{month_names[month]} {year}",
        callback_data="calendar_none"
    )])
    
    # Навигация по месяцам
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1
    
    keyboard.append([
        InlineKeyboardButton(text="◀️", callback_data=f"cal_prev_{prev_year}_{prev_month}"),
        InlineKeyboardButton(text="▶️", callback_data=f"cal_next_{next_year}_{next_month}")
    ])
    
    # Дни недели
    keyboard.append([
        InlineKeyboardButton(text="Пн", callback_data="calendar_none"),
        InlineKeyboardButton(text="Вт", callback_data="calendar_none"),
        InlineKeyboardButton(text="Ср", callback_data="calendar_none"),
        InlineKeyboardButton(text="Чт", callback_data="calendar_none"),
        InlineKeyboardButton(text="Пт", callback_data="calendar_none"),
        InlineKeyboardButton(text="Сб", callback_data="calendar_none"),
        InlineKeyboardButton(text="Вс", callback_data="calendar_none")
    ])
    
    # Определяем день недели первого числа месяца
    first_day = datetime(year, month, 1)
    start_weekday = first_day.weekday()  # 0 = понедельник, 6 = воскресенье
    
    # Создаем строки с датами
    current_row = []
    # Пустые ячейки до первого дня месяца
    for _ in range(start_weekday):
        current_row.append(InlineKeyboardButton(text=" ", callback_data="calendar_none"))
    
    # Дни месяца
    for day in range(1, days_in_month + 1):
        date_str = f"{year}-{month:02d}-{day:02d}"
        is_selected = date_str in selected_dates
        button_text = f"[{day}]" if is_selected else str(day)
        current_row.append(InlineKeyboardButton(
            text=button_text,
            callback_data=f"cal_date_{date_str}"
        ))
        
        if len(current_row) == 7:
            keyboard.append(current_row)
            current_row = []
    
    # Заполняем оставшиеся ячейки
    while len(current_row) < 7:
        current_row.append(InlineKeyboardButton(text=" ", callback_data="calendar_none"))
    if current_row:
        keyboard.append(current_row)
    
    # Кнопка завершения выбора дат
    keyboard.append([InlineKeyboardButton(
        text="✅ Завершить выбор дат",
        callback_data="cal_done"
    )])
    keyboard.append([InlineKeyboardButton(
        text="❌ Отмена",
        callback_data="cancel_action"
    )])
    
    return InlineKeyboardMarkup(inline_keyboard=keyboard)

# --- Клавиатуры ---
def get_user_kb():
    """Клавиатура для обычных пользователей"""
    # Первая строка
    first_row = [
        KeyboardButton(text="📖 Предложить"),
        KeyboardButton(text="📚 Список книг"),
        KeyboardButton(text="📘 Прочитано")
    ]
    
    # Вторая строка
    second_row = [
        KeyboardButton(text="🗳 Голосование"),
        KeyboardButton(text="✍ Ревью"),
        KeyboardButton(text="⚙ Управление")
    ]
    
    keyboard = [first_row, second_row]
    
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)

def get_admin_kb():
    """Клавиатура для администраторов (та же, что и для пользователей)"""
    return get_user_kb()

def get_voting_submenu_kb():
    """Подменю голосований для администраторов"""
    # Первая строка
    first_row = [
        KeyboardButton(text="🚩 Начать"),
        KeyboardButton(text="🏁 Завершить")
    ]
    
    # Вторая строка
    second_row = [
        KeyboardButton(text="🗑 Удалить"),
        KeyboardButton(text="📊 Результаты")
    ]
    
    # Третья строка: назад
    third_row = [KeyboardButton(text="⬅️ Назад")]
    
    keyboard = [first_row, second_row, third_row]
    
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)

def get_voting_start_kb():
    """Клавиатура для начала голосования"""
    # Одна строка
    first_row = [
        KeyboardButton(text="🎭 Жанр"),
        KeyboardButton(text="🔖 Книга"),
        KeyboardButton(text="💬 Обсуждение")
    ]
    
    # Вторая строка: назад
    second_row = [KeyboardButton(text="⬅️ Назад")]
    
    keyboard = [first_row, second_row]
    
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)

# --- Команда /start ---
@private_router.message(Command("start"))
async def cmd_start(message: Message):
    kb = get_admin_kb() if is_bot_admin(message.from_user.id) else get_user_kb()
    # Сначала удаляем старую клавиатуру, отправляя пустую
    remove_kb = ReplyKeyboardMarkup(keyboard=[[]], resize_keyboard=True)
    await message.answer("🔄 Обновление клавиатуры...", reply_markup=remove_kb)
    # Затем отправляем новую клавиатуру
    await message.answer("📚 Добро пожаловать в книжный клуб!", reply_markup=kb)

# --- Команда для обновления клавиатуры ---
@private_router.message(Command("menu"))
async def update_menu(message: Message):
    """Обновить клавиатуру меню"""
    kb = get_admin_kb() if is_bot_admin(message.from_user.id) else get_user_kb()
    # Сначала удаляем старую клавиатуру
    remove_kb = ReplyKeyboardMarkup(keyboard=[[]], resize_keyboard=True)
    await message.answer("🔄 Обновление...", reply_markup=remove_kb)
    # Затем отправляем новую клавиатуру
    await message.answer("✅ Клавиатура обновлена!", reply_markup=kb)

# --- Меню голосований для админов ---
@private_router.message(F.text == "🗳 Голосование")
async def voting_menu(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    kb = get_voting_submenu_kb()
    await message.answer("🗳️ Выберите действие:", reply_markup=kb)
    await state.set_state(VotingMenu.showing_menu)

@private_router.message(VotingMenu.showing_menu, F.text == "🚩 Начать")
async def voting_start_menu(message: Message, state: FSMContext):
    """Меню для начала голосования"""
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    kb = get_voting_start_kb()
    await message.answer("🚩 Выберите тип голосования:", reply_markup=kb)
    await state.set_state(VotingMenu.showing_menu)

@private_router.message(VotingMenu.showing_menu, F.text == "📊 Результаты")
async def voting_results_menu(message: Message, state: FSMContext):
    """Переход к просмотру результатов"""
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Используем существующий обработчик просмотра результатов
    await voting_results_start(message, state)

@private_router.message(VotingMenu.showing_menu, F.text == "⬅️ Назад")
async def voting_menu_back(message: Message, state: FSMContext):
    kb = get_admin_kb()
    # Принудительно обновляем клавиатуру
    remove_kb = ReplyKeyboardMarkup(keyboard=[[]], resize_keyboard=True)
    await message.answer("⬅️ Возврат в главное меню", reply_markup=remove_kb)
    await message.answer("✅ Главное меню", reply_markup=kb)
    await state.clear()

@private_router.message(VotingMenu.showing_menu, F.text == "🗑 Удалить")
async def delete_voting_start(message: Message, state: FSMContext):
    """Начало процесса удаления голосования"""
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Получаем все голосования (активные и завершенные)
    msg = "Выберите голосование для удаления:\n\n"
    keyboard = []
    
    # Названия месяцев на русском
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Голосования по жанрам
    all_genres = await db.get_all_genre_votings()
    if all_genres:
        msg += "🎭 Голосования по жанрам:\n"
        for row in all_genres:
            year = row.get('year', '')
            month = row.get('month', '')
            is_tie = row.get('is_tie_breaker', False)
            voting_finished = row.get('voting_finished', 'нет')
            created_at = row.get('created_at')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            month_name = month_names[month] if 1 <= month <= 12 else str(month)
            label = "Доп. " if is_tie else ""
            status = "✅" if voting_finished == 'да' else "⏳"
            msg += f"  {status} {label}{month_name} {year} (создано: {created_str})\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"🗑️ Удалить {label.lower()}жанры {year}-{month:02d}",
                callback_data=f"delete_genre_{year}_{month}_{'tie' if is_tie else 'main'}"
            )])
        msg += "\n"
    
    # Голосования по книгам
    all_books = await db.get_all_book_month_votings()
    if all_books:
        msg += "📕 Голосования по книгам:\n"
        for row in all_books:
            year = row.get('year', '')
            month = row.get('month', '')
            is_tie = row.get('is_tie_breaker', False)
            voting_finished = row.get('voting_finished', 'нет')
            created_at = row.get('created_at')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            month_name = month_names[month] if 1 <= month <= 12 else str(month)
            label = "Доп. " if is_tie else ""
            status = "✅" if voting_finished == 'да' else "⏳"
            msg += f"  {status} {label}{month_name} {year} (создано: {created_str})\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"🗑️ Удалить {label.lower()}книги {year}-{month:02d}",
                callback_data=f"delete_book_{year}_{month}_{'tie' if is_tie else 'main'}"
            )])
        msg += "\n"
    
    # Голосования по обсуждению
    all_discussions = await db.get_all_discussion_votings()
    if all_discussions:
        msg += "💬 Голосования по обсуждению:\n"
        for row in all_discussions:
            voting_id = row.get('id')
            title = row.get('title', 'Без названия')
            is_tie = row.get('is_tie_breaker', False)
            voting_finished = row.get('voting_finished', 'нет')
            created_at = row.get('created_at')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            label = "Доп. " if is_tie else ""
            status = "✅" if voting_finished == 'да' else "⏳"
            msg += f"  {status} {label}#{voting_id}: {title} (создано: {created_str})\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"🗑️ Удалить {label.lower()}обсуждение #{voting_id}",
                callback_data=f"delete_discussion_{voting_id}"
            )])
        msg += "\n"
    
    if not keyboard:
        await message.answer("Нет голосований для удаления.")
        await state.clear()
        return
    
    keyboard.append([InlineKeyboardButton(text="❌ Отмена", callback_data="delete_voting_cancel")])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer(msg, reply_markup=kb)
    await state.set_state(VotingMenu.showing_menu)

@private_router.callback_query(VotingMenu.showing_menu, F.data.startswith("delete_"))
async def delete_voting_callback(callback_query: CallbackQuery, state: FSMContext):
    """Обработка удаления голосования"""
    await callback_query.answer()
    
    if callback_query.data == "delete_voting_cancel":
        await callback_query.message.edit_text("❌ Удаление отменено.")
        await state.clear()
        return
    
    try:
        data = callback_query.data.split('_')
        if len(data) < 3:
            await callback_query.message.edit_text("❌ Ошибка: неверный формат данных.")
            return
        
        voting_type = data[1]  # 'genre', 'book' или 'discussion'
        
        if voting_type == 'discussion':
            voting_id = int(data[2])
            year = None
            month = None
            is_tie_breaker = False
            
            # Получаем информацию о голосовании
            voting_data = await db.get_discussion_voting(voting_id=voting_id)
            if not voting_data:
                await callback_query.message.edit_text("❌ Голосование не найдено.")
                return
            
            title = voting_data.get('title', 'Без названия')
            
            # Подтверждение удаления
            keyboard = [
                [InlineKeyboardButton(text="✅ Да, удалить", callback_data=f"confirm_delete_discussion_{voting_id}")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="delete_voting_cancel")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            
            await callback_query.message.edit_text(
                f"⚠️ Вы уверены, что хотите удалить голосование по обсуждению:\n"
                f"\"{title}\" (ID: {voting_id})?\n\n"
                f"Это действие нельзя отменить!",
                reply_markup=kb
            )
        else:
            year = int(data[2])
            month = int(data[3])
            is_tie_breaker = len(data) > 4 and data[4] == 'tie'
            
            # Подтверждение удаления
            keyboard = [
                [InlineKeyboardButton(text="✅ Да, удалить", callback_data=f"confirm_delete_{voting_type}_{year}_{month}_{'tie' if is_tie_breaker else 'main'}")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="delete_voting_cancel")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            
            month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                           'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
            month_name = month_names[month] if 1 <= month <= 12 else str(month)
            label = "дополнительное голосование по " if is_tie_breaker else "голосование по "
            type_name = "жанрам" if voting_type == 'genre' else "книгам"
            
            await callback_query.message.edit_text(
                f"⚠️ Вы уверены, что хотите удалить {label}{type_name} для {month_name} {year}?\n\n"
                f"Это действие нельзя отменить!",
                reply_markup=kb
            )
    except (ValueError, IndexError) as e:
        await callback_query.message.edit_text(f"❌ Ошибка при обработке данных: {e}")

@private_router.callback_query(VotingMenu.showing_menu, F.data.startswith("confirm_delete_"))
async def confirm_delete_voting(callback_query: CallbackQuery, state: FSMContext):
    """Подтверждение и выполнение удаления голосования"""
    await callback_query.answer()
    
    try:
        data = callback_query.data.split('_')
        voting_type = data[2]  # 'genre', 'book' или 'discussion'
        
        success = False
        if voting_type == 'discussion':
            voting_id = int(data[3])
            success = await db.delete_discussion_voting(voting_id)
            if success:
                await callback_query.message.edit_text(f"✅ Голосование по обсуждению (ID: {voting_id}) удалено.")
            else:
                await callback_query.message.edit_text("❌ Ошибка при удалении голосования или голосование не найдено.")
        else:
            year = int(data[3])
            month = int(data[4])
            is_tie_breaker = len(data) > 5 and data[5] == 'tie'
            
            if voting_type == 'genre':
                success = await db.delete_genre_voting(year, month, is_tie_breaker)
            elif voting_type == 'book':
                success = await db.delete_book_month_voting(year, month, is_tie_breaker)
            
            if success:
                month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                               'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
                month_name = month_names[month] if 1 <= month <= 12 else str(month)
                type_name = "жанрам" if voting_type == 'genre' else "книгам"
                await callback_query.message.edit_text(f"✅ Голосование по {type_name} для {month_name} {year} удалено.")
            else:
                await callback_query.message.edit_text("❌ Ошибка при удалении голосования или голосование не найдено.")
        
        await state.clear()
    except (ValueError, IndexError) as e:
        await callback_query.message.edit_text(f"❌ Ошибка при удалении: {e}")
        await state.clear()

# Обработчики голосований в подменю будут обрабатываться существующими обработчиками
# после очистки состояния VotingMenu

# --- Пользователь: предложить книгу ---
@private_router.message(F.text.in_(["📖 Предложить", "📚 Предложить", "Предложить книгу"]))
async def suggest_book(message: Message, state: FSMContext):
    await message.answer("✍️ Введите автора:")
    await state.set_state(AddBook.waiting_for_author)

# Список команд меню, которые не должны обрабатываться как данные книги
MENU_COMMANDS = [
    "📖 Предложить", "📚 Предложить", "Предложить книгу",
    "📚 Список книг", "📖 Список книг", "Список для чтения",
    "📘 Прочитано", "✅ Прочитано", "Прочитанные книги",
    "✍ Ревью", "✍️ Ревью", "Ревью книг",
    "🗳 Голосование", "🗳️ Голосования",
    "🚩 Начать",
    "🎭 Жанр", "Голосование по жанру",
    "🔖 Книга", "📕 Книга", "Голосование по книге месяца",
    "💬 Обсуждение", "💬 Обсуждение книги", "Голосование по обсуждению",
    "🏁 Завершить", "Завершить голосование",
    "🗑 Удалить", "🗑️ Удалить голосование",
    "📊 Результаты", "Просмотр результатов",
    "📢 Объявление", "Объявление книги месяца",
    "⚙ Управление", "⚙️ Управление", "Управление",
    "Мои книги", "Список книг", "Начать"
]

@private_router.message(AddBook.waiting_for_author)
async def process_author(message: Message, state: FSMContext):
    # Проверяем, что это не команда меню
    text = message.text.strip()
    if text.startswith('/') or text in MENU_COMMANDS:
        await state.clear()
        # Если это команда меню, обрабатываем её соответствующим обработчиком
        if text == "Список для чтения":
            await message.answer("📚 Список для чтения:")
            books = await db.get_books_to_read()
            if books:
                lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
                await message.answer(lst)
            else:
                await message.answer("Список пуст.")
        elif text == "Прочитанные книги":
            await message.answer("✅ Прочитанные книги:")
            books = await db.get_read_books()
            if books:
                lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
                await message.answer(lst)
            else:
                await message.answer("Список пуст.")
        else:
            await message.answer("❌ Процесс добавления книги отменён. Выберите команду из меню.")
        return
    
    await state.update_data(author=text)
    await message.answer("📘 Введите название:")
    await state.set_state(AddBook.waiting_for_title)

@private_router.message(AddBook.waiting_for_title)
async def process_title(message: Message, state: FSMContext):
    # Проверяем, что это не команда меню
    text = message.text.strip()
    if text.startswith('/') or text in MENU_COMMANDS:
        await state.clear()
        # Если это команда меню, обрабатываем её соответствующим обработчиком
        if text == "Список для чтения":
            await message.answer("📚 Список для чтения:")
            books = await db.get_books_to_read()
            if books:
                lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
                await message.answer(lst)
            else:
                await message.answer("Список пуст.")
        elif text == "Прочитанные книги":
            await message.answer("✅ Прочитанные книги:")
            books = await db.get_read_books()
            if books:
                lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
                await message.answer(lst)
            else:
                await message.answer("Список пуст.")
        else:
            await message.answer("❌ Процесс добавления книги отменён. Выберите команду из меню.")
        return
    
    data = await state.get_data()
    author, title = data['author'], text
    # Нормализуем формат: каждое слово с заглавной буквы
    author = normalize_name(author.strip())
    title = normalize_name(title.strip())

    exists = await db.book_exists(author, title)
    if exists:
        await message.answer("❗ Такая книга уже есть.")
    else:
        success = await db.add_book(author, title)
        if success:
            await message.answer("✅ Книга добавлена. Админу — уведомление.")
            # Уведомляем только действующих админов
            active_admins = await db.get_active_admins()
            for admin_id in active_admins:
                if admin_id in bot_admins:  # Проверяем, что админ все еще в группе
                    try:
                        await bot.send_message(admin_id, f"🔔 Новая книга: *{author}* — *{title}*", parse_mode="Markdown")
                    except Exception:
                        pass
        else:
            await message.answer("❗ Ошибка при добавлении книги.")
    await state.clear()

# --- Пользователь: списки ---
@private_router.message(F.text.in_(["📚 Список книг", "📖 Список книг", "Список для чтения"]))
async def list_to_read(message: Message):
    books = await db.get_books_to_read()
    if not books:
        await message.answer("📭 Пусто.")
    else:
        lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
        # Telegram ограничивает длину сообщения до 4096 символов
        if len(lst) > 4000:
            lst = lst[:4000] + "\n... (список обрезан)"
        await message.answer(f"📚 Для чтения:\n{lst}")

@private_router.message(F.text.in_(["📘 Прочитано", "✅ Прочитано", "Прочитанные книги"]))
async def list_read(message: Message):
    books = await db.get_read_books()
    if not books:
        await message.answer("📭 Пусто.")
    else:
        lst = "\n".join([f"• {book['author']} — {book['title']}" for book in books])
        # Telegram ограничивает длину сообщения до 4096 символов
        if len(lst) > 4000:
            lst = lst[:4000] + "\n... (список обрезан)"
        await message.answer(f"📖 Прочитаны:\n{lst}")

# --- Админ: ревью книг ---
@private_router.message(F.text.in_(["✍ Ревью", "✍️ Ревью", "Ревью книг"]))
async def start_review(message: Message):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    pending = await db.get_pending_review_books()
    if not pending:
        await message.answer("📭 Нет книг для ревью.")
        return
    
    keyboard = []
    for book in pending:
        author = book['author'].strip()
        title = book['title'].strip()
        book_id = book['id']
        callback_data = f"review_{book_id}"  # Используем ID вместо автора и названия
        btn = InlineKeyboardButton(text=f"{author} — {title}", callback_data=callback_data)
        keyboard.append([btn])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer("🔧 Выберите книгу для ревью:", reply_markup=kb)

# --- Поиск на Яндекс.Книгах ---
@private_router.callback_query(F.data.startswith("review_"))
async def process_country(callback_query: CallbackQuery, state: FSMContext):
    # Извлекаем ID книги из callback_data
    try:
        book_id_str = callback_query.data.replace("review_", "")
        book_id = int(book_id_str)
    except ValueError:
        await callback_query.message.answer("❌ Ошибка: неверный формат данных.")
        await callback_query.answer()
        return
    
    # Получаем книгу по ID
    book = await db.get_book_by_id(book_id)
    
    if not book:
        await callback_query.message.answer("❌ Книга не найдена. Возможно, она была удалена.")
        await callback_query.answer()
        return
    
    # Нормализуем формат автора и названия
    author = normalize_name(book['author'].strip())
    title = normalize_name(book['title'].strip())
    await state.update_data(author=author, title=title)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇷🇺 Отечественная", callback_data="country_russia")],
        [InlineKeyboardButton(text="🌍 Зарубежная", callback_data="country_foreign")]
    ])
    await callback_query.message.answer("Выберите страну:", reply_markup=kb)
    await state.set_state(ReviewBook.waiting_country)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.waiting_country, F.data.startswith("country_"))
async def ask_for_link(callback_query: CallbackQuery, state: FSMContext):
    """Запрашиваем ссылку на книгу после выбора страны"""
    country = "отечественная" if "russia" in callback_query.data else "зарубежная"
    await state.update_data(country=country)

    await callback_query.message.answer(
        "🔗 Введите ссылку на книгу:\n\n"
        "Поддерживаемые источники:\n"
        "• Яндекс.Книги (books.yandex.ru)\n"
        "• Литрес (litres.ru)\n"
        "• Google Books (google.ru/books)\n\n"
        "Или выберите:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Заполнить вручную", callback_data="edit_manually")]
        ])
    )
    await state.set_state(ReviewBook.waiting_book_link)
    await callback_query.answer()

async def parse_book_link(link: str) -> Optional[Dict[str, Any]]:
    """Определяет тип ссылки и парсит страницу книги"""
    link = link.strip()
    
    # Определяем тип ссылки
    if "books.yandex.ru" in link or "knigi.yandex.ru" in link:
        parser_type = "yandex"
    elif "litres.ru" in link:
        parser_type = "litres"
    elif "google.ru/books" in link or "google.com/books" in link:
        parser_type = "google"
    else:
        return None
    
    # Создаем сессию
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    timeout = aiohttp.ClientTimeout(total=20)
    connector = aiohttp.TCPConnector(limit=10)
    
    async with aiohttp.ClientSession(
        headers=headers,
        timeout=timeout,
        connector=connector,
        cookie_jar=aiohttp.CookieJar()
    ) as session:
        if parser_type == "yandex":
            return await parse_book_page(session, link)
        elif parser_type == "litres":
            return await parse_litres_page(session, link)
        elif parser_type == "google":
            return await parse_google_books_page(session, link)
    
    return None

@private_router.message(ReviewBook.waiting_book_link)
async def process_book_link(message: Message, state: FSMContext):
    """Обработка введенной ссылки на книгу"""
    link = message.text.strip()
    
    # Проверяем, что это ссылка
    if not (link.startswith("http://") or link.startswith("https://")):
        await message.answer(
            "❌ Это не похоже на ссылку. Введите полную ссылку (начинается с http:// или https://)\n\n"
            "Или выберите:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✏️ Заполнить вручную", callback_data="edit_manually")]
            ])
        )
        return
    
    # Проверяем поддерживаемые источники
    if not any(domain in link for domain in ["books.yandex.ru", "knigi.yandex.ru", "litres.ru", "google.ru/books", "google.com/books"]):
        await message.answer(
            "❌ Неподдерживаемый источник. Используйте:\n"
            "• Яндекс.Книги (books.yandex.ru)\n"
            "• Литрес (litres.ru)\n"
            "• Google Books (google.ru/books)\n\n"
            "Или выберите:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✏️ Заполнить вручную", callback_data="edit_manually")]
            ])
        )
        return
    
    await message.answer("🔍 Парсю страницу книги...")
    
    result = await parse_book_link(link)

    if result:
        # Получаем данные из состояния (автор и название уже есть)
        data = await state.get_data()
        author = normalize_name(data.get('author', ''))
        title = normalize_name(data.get('title', ''))
        
        # Если парсер вернул автора/название (для Литрес и Google Books), используем их
        if result.get('author') and result.get('author') != "Не указан":
            author = normalize_name(result.get('author', ''))
        if result.get('title') and result.get('title') != "Не указано":
            title = normalize_name(result.get('title', ''))
        
        await state.update_data(
            author=author,
            title=title,
            genre=result.get('genre', ''),
            pages=result.get('pages', 0),
            description=result.get('description', ''),
            link=result.get('link', link)
        )
        
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Использовать найденное", callback_data="use_parsed_data")],
            [InlineKeyboardButton(text="✏️ Заполнить вручную", callback_data="edit_manually")],
            [InlineKeyboardButton(text="🔗 Вставить другую ссылку", callback_data="enter_another_link")]
        ])
        
        await message.answer(
            f"✅ Данные получены:\n"
            f"📘 {title}\n"
            f"✍️ {author}\n"
            f"🎭 {result.get('genre', 'Не указан')}\n"
            f"🔢 {result.get('pages', 0)} страниц\n"
            f"📝 {result.get('description', 'Нет описания')[:150]}...\n"
            f"🔗 [Ссылка]({result.get('link', link)})",
            reply_markup=kb,
            parse_mode="Markdown"
        )
    else:
        await message.answer(
            "❌ Не удалось получить данные со страницы.\n"
            "Возможно, страница недоступна или изменилась структура.\n\n"
            "Что делать?",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔗 Попробовать другую ссылку", callback_data="enter_another_link")],
                [InlineKeyboardButton(text="✏️ Заполнить вручную", callback_data="edit_manually")]
            ])
        )

@private_router.callback_query(F.data == "enter_another_link")
async def enter_another_link(callback_query: CallbackQuery, state: FSMContext):
    """Запрос другой ссылки"""
    await callback_query.message.answer(
        "🔗 Введите другую ссылку на книгу:\n\n"
        "Поддерживаемые источники:\n"
        "• Яндекс.Книги (books.yandex.ru)\n"
        "• Литрес (litres.ru)\n"
        "• Google Books (google.ru/books)"
    )
    await state.set_state(ReviewBook.waiting_book_link)
    await callback_query.answer()

@private_router.callback_query(F.data == "use_parsed_data")
async def use_parsed_data(callback_query: CallbackQuery, state: FSMContext):
    """Использовать найденные данные"""
    await callback_query.message.answer("✅ Данные приняты.")
    await show_confirmation(callback_query.message, state)
    await callback_query.answer()



@private_router.callback_query(F.data == "edit_manually")
async def edit_manually(callback_query: CallbackQuery, state: FSMContext):
    # Показываем список жанров кнопками
    keyboard = []
    for genre in GENRES_LIST:
        keyboard.append([InlineKeyboardButton(text=genre, callback_data=f"genre_select_{genre}")])
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.answer("🎭 Выберите жанр:", reply_markup=kb)
    await state.set_state(ReviewBook.waiting_genre)
    await callback_query.answer()

# --- FSM: ручной ввод ---
@private_router.callback_query(ReviewBook.waiting_genre, F.data.startswith("genre_select_"))
async def process_genre(callback_query: CallbackQuery, state: FSMContext):
    genre = callback_query.data.replace("genre_select_", "")
    await state.update_data(genre=genre)
    await callback_query.message.answer(f"✅ Выбран жанр: {genre}")
    await callback_query.message.answer("🔢 Страницы:")
    await state.set_state(ReviewBook.waiting_pages)
    await callback_query.answer()

@private_router.message(ReviewBook.waiting_pages)
async def process_pages(message: Message, state: FSMContext):
    try:
        pages = int(message.text)
        await state.update_data(pages=pages)
        # Проверяем, редактируем ли мы или это первый ввод
        data = await state.get_data()
        # Если уже есть описание, значит это редактирование
        if data.get('description'):
            await message.answer("✅ Страницы обновлены.")
            await show_confirmation(message, state)
        else:
            await message.answer("📝 Описание:")
            await state.set_state(ReviewBook.waiting_description)
    except ValueError:
        await message.answer("Введите число.")

@private_router.message(ReviewBook.waiting_description)
async def process_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    # Проверяем, редактируем ли мы или это первый ввод
    data = await state.get_data()
    # Если уже есть ссылка или файл, значит это редактирование
    if data.get('link') or data.get('file_id'):
        await message.answer("✅ Описание обновлено.")
        await show_confirmation(message, state)
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Есть ссылка", callback_data="link_yes")],
            [InlineKeyboardButton(text="📎 Загрузить файл", callback_data="link_no")],
            [InlineKeyboardButton(text="❌ Нет", callback_data="link_none")]
        ])
        await message.answer("Есть ссылка или файл?", reply_markup=kb)
        await state.set_state(ReviewBook.waiting_link_or_file)

@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_yes")
async def ask_link(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.message.answer("📎 Введите ссылку:")
    await state.set_state(ReviewBook.confirm)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_no")
async def ask_file(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.message.answer("📤 Пришлите файл (epub/fb2):")
    await state.set_state(ReviewBook.confirm)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_none")
async def skip_link_file(callback_query: CallbackQuery, state: FSMContext):
    await state.update_data(link="", file_id="")
    await callback_query.message.answer("✅ Пропущено.")
    await show_confirmation(callback_query.message, state)
    await callback_query.answer()

@private_router.message(ReviewBook.confirm, F.text)
async def save_link(message: Message, state: FSMContext):
    await state.update_data(link=message.text, file_id="")
    await show_confirmation(message, state)

@private_router.message(ReviewBook.confirm, F.document)
async def save_file(message: Message, state: FSMContext):
    name = message.document.file_name
    if not (name.endswith(".epub") or name.endswith(".fb2")):
        await message.answer("❌ Только epub/fb2")
        return
    await state.update_data(link="", file_id=message.document.file_id)
    await show_confirmation(message, state)

async def show_confirmation(message: Message, state: FSMContext):
    data = await state.get_data()
    text = (
        f"📋 Подтвердите:\n"
        f"📘 {data['title']}\n"
        f"✍️ {data['author']}\n"
        f"🌍 {data['country']}\n"
        f"🎭 {data.get('genre', 'Не указан')}\n"
        f"🔢 {data.get('pages', 0)}\n"
        f"📝 {data.get('description', 'Нет описания')[:100]}...\n"
        f"🔗 {data.get('link', '—') if data.get('link') else '—'}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Сохранить", callback_data="save_book")],
        [InlineKeyboardButton(text="✏️ Редактировать", callback_data="edit_book")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_book")]
    ])
    await message.answer(text, reply_markup=kb)

@private_router.callback_query(F.data == "save_book")
async def save_book(callback_query: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    author = data.get('author', '').strip()
    title = data.get('title', '').strip()
    
    if not author or not title:
        await callback_query.message.answer("❌ Ошибка: отсутствуют данные о книге.")
        await callback_query.answer()
        await state.clear()
        return
    
    # Обновляем данные книги
    success = await db.update_book(
        author, title,
        country=data.get('country', ''),
        genre=data.get('genre', ''),
        pages=data.get('pages', 0),
        description=data.get('description', ''),
        link=data.get('link', ''),
        file_id=data.get('file_id', ''),
        reviewed=True
    )
    
    if success:
        await callback_query.message.answer("✅ Книга добавлена в список!")
    else:
        await callback_query.message.answer("❌ Книга не найдена в базе.")
    await state.clear()
    await callback_query.answer()

@private_router.callback_query(F.data == "cancel_book")
async def cancel_book(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.message.answer("❌ Отменено.")
    await state.clear()
    await callback_query.answer()

@private_router.callback_query(F.data == "edit_book")
async def edit_book(callback_query: CallbackQuery, state: FSMContext):
    """Выбор поля для редактирования"""
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎭 Жанр", callback_data="edit_field_genre")],
        [InlineKeyboardButton(text="🔢 Страницы", callback_data="edit_field_pages")],
        [InlineKeyboardButton(text="📝 Описание", callback_data="edit_field_description")],
        [InlineKeyboardButton(text="🔗 Ссылка", callback_data="edit_field_link")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_edit")]
    ])
    await callback_query.message.answer("✏️ Что хотите отредактировать?", reply_markup=kb)
    await state.set_state(ReviewBook.editing_field)
    await callback_query.answer()

@private_router.callback_query(F.data == "cancel_edit")
async def cancel_edit(callback_query: CallbackQuery, state: FSMContext):
    """Отмена редактирования - возврат к подтверждению"""
    await show_confirmation(callback_query.message, state)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.editing_field, F.data == "edit_field_genre")
async def edit_genre(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование жанра"""
    keyboard = []
    for genre in GENRES_LIST:
        keyboard.append([InlineKeyboardButton(text=genre, callback_data=f"edit_genre_{genre}")])
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.answer("🎭 Выберите жанр:", reply_markup=kb)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.editing_field, F.data.startswith("edit_genre_"))
async def save_edited_genre(callback_query: CallbackQuery, state: FSMContext):
    """Сохранение отредактированного жанра"""
    genre = callback_query.data.replace("edit_genre_", "")
    await state.update_data(genre=genre)
    await callback_query.message.answer(f"✅ Жанр изменён на: {genre}")
    await show_confirmation(callback_query.message, state)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.editing_field, F.data == "edit_field_pages")
async def edit_pages_handler(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование страниц"""
    await callback_query.message.answer("🔢 Введите количество страниц:")
    await state.set_state(ReviewBook.waiting_pages)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.editing_field, F.data == "edit_field_description")
async def edit_description_handler(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование описания"""
    await callback_query.message.answer("📝 Введите описание:")
    await state.set_state(ReviewBook.waiting_description)
    await callback_query.answer()

@private_router.callback_query(ReviewBook.editing_field, F.data == "edit_field_link")
async def edit_link_handler(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование ссылки"""
    await callback_query.message.answer("🔗 Введите ссылку или отправьте файл:")
    await state.set_state(ReviewBook.waiting_link_or_file)
    await callback_query.answer()

# --- Голосование по жанру ---
@private_router.message(VotingMenu.showing_menu, F.text.in_(["🎭 Жанр", "Голосование по жанру"]))
async def vote_genre_start(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Очищаем состояние подменю, если оно было активно
    current_state = await state.get_state()
    if current_state == VotingMenu.showing_menu:
        await state.clear()
    
    keyboard = []
    for genre in GENRES_LIST:
        keyboard.append([InlineKeyboardButton(text=genre, callback_data=f"genre_{genre}")])
    keyboard.append([InlineKeyboardButton(text="✅ Завершить выбор", callback_data="genre_done")])
    keyboard.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await state.update_data(selected_genres=[])
    await message.answer("Выберите жанры для голосования (можно выбрать несколько):", reply_markup=kb)
    await state.set_state(VoteGenre.choosing_genres)

@private_router.callback_query(VoteGenre.choosing_genres, F.data.startswith("genre_"))
async def genre_selection_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "genre_done":
        data = await state.get_data()
        selected = data.get('selected_genres', [])
        if not selected:
            await callback_query.message.edit_text("Выберите хотя бы один жанр!")
            return
        
        # Проверка ограничений Telegram: максимум 10 опций
        if len(selected) > 10:
            await callback_query.message.edit_text("❌ Можно выбрать максимум 10 жанров (ограничение Telegram)")
            return
        
        # Создаем голосование в группе
        now = datetime.now()
        start_date = now.strftime("%Y-%m-%d %H:%M")
        next_month = now.month + 1 if now.month < 12 else 1
        next_year = now.year if now.month < 12 else now.year + 1
        # Исправляем расчет end_date
        if now.day <= 24:
            end_date = (now.replace(day=now.day + 7)).strftime("%Y-%m-%d %H:%M")
        else:
            # Переход на следующий месяц
            if now.month == 12:
                end_date = datetime(next_year, 1, 1).strftime("%Y-%m-%d %H:%M")
            else:
                end_date = datetime(now.year, next_month, 1).strftime("%Y-%m-%d %H:%M")
        
        try:
            # Получаем topic_id для голосования по жанрам
            topic_id = await db.get_voting_topic('genre')
            
            poll_kwargs = {
                "chat_id": GROUP_CHAT_ID,
                "question": "В каком жанре хотите прочитать книгу в следующем месяце?",
                "options": selected,
                "is_anonymous": False,
                "allows_multiple_answers": True
            }
            if topic_id is not None:
                poll_kwargs["message_thread_id"] = topic_id
            
            poll = await bot.send_poll(**poll_kwargs)
            
            # Сохраняем информацию о голосовании
            voting_id = await db.add_genre_voting(
                next_year, next_month, start_date, end_date, ', '.join(selected),
                poll_id=str(poll.poll.id), poll_message_id=poll.message_id,
                message_thread_id=topic_id
            )
            
            # Обновляем poll_id в БД (на случай если он не сохранился)
            await db.update_genre_voting(
                next_year, next_month, 
                poll_id=str(poll.poll.id), 
                poll_message_id=poll.message_id,
                message_thread_id=topic_id
            )
            
            active_polls[poll.poll.id] = {
                "type": "genre",
                "year": next_year,
                "month": next_month
            }
            
            await callback_query.message.edit_text(f"✅ Голосование создано в группе!")
        except Exception as e:
            await callback_query.message.edit_text(f"❌ Ошибка при создании голосования: {e}")
        
        await state.clear()
        return
    
    genre = callback_query.data.replace("genre_", "")
    data = await state.get_data()
    selected = data.get('selected_genres', [])
    
    if genre in selected:
        selected.remove(genre)
    else:
        selected.append(genre)
    
    await state.update_data(selected_genres=selected)
    
    # Обновляем клавиатуру
    keyboard = []
    for g in GENRES_LIST:
        prefix = "✅ " if g in selected else ""
        keyboard.append([InlineKeyboardButton(text=f"{prefix}{g}", callback_data=f"genre_{g}")])
    keyboard.append([InlineKeyboardButton(text="✅ Завершить выбор", callback_data="genre_done")])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.edit_text(
        f"Выбрано жанров: {len(selected)}\nВыберите жанры для голосования:",
        reply_markup=kb
    )

# --- Голосование по книге месяца ---
@private_router.message(VotingMenu.showing_menu, F.text.in_(["🔖 Книга", "📕 Книга", "Голосование по книге месяца"]))
async def book_voting_start(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Очищаем состояние подменю, если оно было активно
    current_state = await state.get_state()
    if current_state == VotingMenu.showing_menu:
        await state.clear()
    
    now = datetime.now()
    next_month = now.month + 1 if now.month < 12 else 1
    next_year = now.year if now.month < 12 else now.year + 1
    
    # Проверяем есть ли жанры для этого месяца
    genre_voting = await db.get_genre_voting(next_year, next_month)
    
    if genre_voting:
        month_genre = genre_voting.get('month_genre', '')
        if month_genre and str(month_genre).strip() and str(month_genre).lower() not in ['нет', 'none', 'nan', '']:
            # Есть выбранный жанр месяца
            selected_genre = str(month_genre).strip()
            genres = [selected_genre]
            await select_books_for_voting(message, state, genres)
            await state.set_state(VoteBook.choosing_books)
            return
    else:
        # Спрашиваем хочет ли админ выбрать жанры
        keyboard = [
            [InlineKeyboardButton(text="Да, выбрать жанры", callback_data="book_genre_yes")],
            [InlineKeyboardButton(text="Нет, неважно", callback_data="book_genre_no")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
        ]
        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
        await message.answer("Хотите выбрать жанры для голосования?", reply_markup=kb)
        await state.set_state(VoteBook.choosing_genres)

@private_router.callback_query(VoteBook.choosing_genres, F.data.in_(["book_genre_yes", "book_genre_no"]))
async def book_genre_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "book_genre_no":
        await select_books_for_voting(callback_query.message, state, None)
        await state.set_state(VoteBook.choosing_books)
    else:
        # Выбор жанров
        keyboard = []
        for genre in GENRES_LIST:
            keyboard.append([InlineKeyboardButton(text=genre, callback_data=f"book_genre_{genre}")])
        keyboard.append([InlineKeyboardButton(text="✅ Завершить выбор", callback_data="book_genre_done")])
        
        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
        await state.update_data(book_selected_genres=[])
        await callback_query.message.edit_text("Выберите жанры (можно несколько):", reply_markup=kb)

@private_router.callback_query(VoteBook.choosing_genres, F.data.startswith("book_genre_"))
async def book_genre_selection_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "book_genre_done":
        data = await state.get_data()
        selected = data.get('book_selected_genres', [])
        await select_books_for_voting(callback_query.message, state, selected if selected else None)
        await state.set_state(VoteBook.choosing_books)
        return
    
    genre = callback_query.data.replace("book_genre_", "")
    data = await state.get_data()
    selected = data.get('book_selected_genres', [])
    
    if genre in selected:
        selected.remove(genre)
    else:
        selected.append(genre)
    
    await state.update_data(book_selected_genres=selected)
    
    keyboard = []
    for g in GENRES_LIST:
        prefix = "✅ " if g in selected else ""
        keyboard.append([InlineKeyboardButton(text=f"{prefix}{g}", callback_data=f"book_genre_{g}")])
    keyboard.append([InlineKeyboardButton(text="✅ Завершить выбор", callback_data="book_genre_done")])
    keyboard.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.edit_text(
        f"Выбрано жанров: {len(selected)}\nВыберите жанры:",
        reply_markup=kb
    )

async def select_books_for_voting(message: Message, state: FSMContext, genres: list = None):
    """Выбирает случайные книги для голосования"""
    # Получаем книги для голосования
    books_list = await db.get_books_for_voting(genres=genres)
    
    if not books_list:
        await message.answer("❌ Не найдено подходящих книг для голосования.")
        return
    
    # Разделяем на зарубежные и отечественные
    foreign_books = [b for b in books_list if b.get('country', '').lower() == 'зарубежная']
    domestic_books = [b for b in books_list if b.get('country', '').lower() == 'отечественная']
    
    # Выбираем случайные
    foreign_selected = random.sample(foreign_books, min(3, len(foreign_books))) if foreign_books else []
    domestic_selected = random.sample(domestic_books, min(3, len(domestic_books))) if domestic_books else []
    
    all_books = foreign_selected + domestic_selected
    random.shuffle(all_books)
    all_books = all_books[:6]  # Берем максимум 6 книг
    
    await state.update_data(voting_books=all_books)
    
    # Показываем список и предлагаем отправить или создать новый
    msg = "📚 Книги для голосования:\n\n"
    for i, book in enumerate(all_books, 1):
        author = book.get('author', 'Не указан')
        title = book.get('title', 'Не указано')
        desc = book.get('description', 'Нет описания')[:100] if book.get('description') else 'Нет описания'
        msg += f"{i}. {author} - {title}\n   {desc}...\n\n"
    
    keyboard = [
        [InlineKeyboardButton(text="✅ Отправить на голосование", callback_data="book_vote_send")],
        [InlineKeyboardButton(text="🔄 Создать новый список", callback_data="book_vote_new")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer(msg, reply_markup=kb)

@private_router.callback_query(VoteBook.choosing_books, F.data.startswith("book_vote_"))
async def book_voting_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "book_vote_new":
        data = await state.get_data()
        genres = data.get('book_selected_genres', None)
        await select_books_for_voting(callback_query.message, state, genres)
        return
    
    # Отправляем голосование
    data = await state.get_data()
    books = data.get('voting_books', [])
    if not books:
        await callback_query.message.edit_text("❌ Нет книг для голосования.")
        await state.clear()
        return
    
    # Формируем опции для голосования
    # Telegram ограничивает: максимум 10 опций, каждая до 100 символов
    if len(books) > 10:
        books = books[:10]
        await callback_query.message.answer("⚠️ В опросе будет только первые 10 книг (ограничение Telegram)")
    
    options = []
    for book in books:
        author = str(book.get('author', 'Не указан')).strip()
        title = str(book.get('title', 'Не указано')).strip()
        desc = str(book.get('description', '')).strip()[:50] if book.get('description') else ''
        option = f"{author} - {title}"
        if desc:
            option += f" ({desc}...)"
        # Ограничение Telegram: максимум 100 символов на опцию
        if len(option) > 100:
            option = option[:97] + "..."
        options.append(option)
    
    now = datetime.now()
    start_date = now.strftime("%Y-%m-%d %H:%M")
    next_month = now.month + 1 if now.month < 12 else 1
    next_year = now.year if now.month < 12 else now.year + 1
    # Исправляем расчет end_date
    if now.day <= 24:
        end_date = (now.replace(day=now.day + 7)).strftime("%Y-%m-%d %H:%M")
    else:
        # Переход на следующий месяц
        if now.month == 12:
            end_date = datetime(next_year, 1, 1).strftime("%Y-%m-%d %H:%M")
        else:
            end_date = datetime(now.year, next_month, 1).strftime("%Y-%m-%d %H:%M")
    
    try:
        # Получаем topic_id для голосования по книгам
        topic_id = await db.get_voting_topic('book')
        
        poll_kwargs = {
            "chat_id": GROUP_CHAT_ID,
            "question": "Какую книгу читаем в следующем месяце?",
            "options": options,
            "is_anonymous": False,
            "allows_multiple_answers": True
        }
        if topic_id is not None:
            poll_kwargs["message_thread_id"] = topic_id
        
        poll = await bot.send_poll(**poll_kwargs)
        
        # Сохраняем информацию о голосовании
        await db.add_book_month_voting(
            next_year, next_month, start_date, end_date, books,
            poll_id=str(poll.poll.id), poll_message_id=poll.message_id,
            message_thread_id=topic_id
        )
        
        # Обновляем poll_id для всех книг в голосовании
        await db.update_book_month_voting_poll_id(
            next_year, next_month,
            poll_id=str(poll.poll.id),
            poll_message_id=poll.message_id,
            is_tie_breaker=False,
            message_thread_id=topic_id
        )
        
        active_polls[poll.poll.id] = {
            "type": "book",
            "year": next_year,
            "month": next_month
        }
        
        await callback_query.message.edit_text("✅ Голосование создано в группе!")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при создании голосования: {e}")
    
    await state.clear()

# --- Голосование по обсуждению ---
@private_router.message(VotingMenu.showing_menu, F.text.in_(["💬 Обсуждение", "💬 Обсуждение книги", "Голосование по обсуждению"]))
async def discussion_voting_start(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Очищаем состояние подменю, если оно было активно
    current_state = await state.get_state()
    if current_state == VotingMenu.showing_menu:
        await state.clear()
    
    # Получаем все книги месяца
    month_books = await db.get_all_month_books()
    
    if not month_books:
        await message.answer("❌ Нет книг месяца для обсуждения. Сначала нужно выбрать книгу месяца через голосование.")
        return
    
    # Показываем список книг для выбора
    keyboard = []
    for book in month_books:
        year = book.get('year', '')
        month = book.get('month', '')
        author = book.get('author', 'Не указан')
        title = book.get('title', 'Не указано')
        discussed = book.get('discussed', 'нет')
        discussed_mark = "✅ " if discussed.lower() == 'да' else ""
        month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                       'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
        month_name = month_names[month] if 1 <= month <= 12 else str(month)
        keyboard.append([InlineKeyboardButton(
            text=f"{discussed_mark}{month_name} {year}: {author} — {title}",
            callback_data=f"discussion_book_{year}_{month}"
        )])
    
    keyboard.append([InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")])
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer(
        "📚 Выберите книгу месяца для обсуждения:",
        reply_markup=kb
    )
    await state.set_state(VoteDiscussion.choosing_book)

@private_router.callback_query(VoteDiscussion.choosing_book, F.data.startswith("discussion_book_"))
async def discussion_book_selected(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    data = callback_query.data.replace("discussion_book_", "").split("_")
    year = int(data[0])
    month = int(data[1])
    
    # Получаем информацию о книге
    book = await db.get_book_month(year, month)
    if not book:
        await callback_query.message.edit_text("❌ Книга не найдена.")
        await state.clear()
        return
    
    author = book.get('author', 'Не указан')
    title = book.get('title', 'Не указано')
    
    await state.update_data(
        discussion_book_year=year,
        discussion_book_month=month,
        discussion_book_author=author,
        discussion_book_title=title,
        discussion_dates=[],
        discussion_options=[],
        discussion_current_date_index=0
    )
    
    # Показываем календарь для выбора дат
    now = datetime.now()
    calendar = generate_calendar_keyboard(now.year, now.month)
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    month_name = month_names[month] if 1 <= month <= 12 else str(month)
    
    await callback_query.message.edit_text(
        f"📚 Книга: {author} — {title}\n"
        f"📅 Месяц: {month_name} {year}\n\n"
        f"📅 Выберите даты для голосования (можно выбрать несколько, минимум 2):",
        reply_markup=calendar
    )
    await state.set_state(VoteDiscussion.choosing_date)

@private_router.callback_query(VoteDiscussion.choosing_date, F.data.startswith("cal_"))
async def discussion_date_selection(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    data = await state.get_data()
    selected_dates = data.get('discussion_dates', [])
    if selected_dates is None:
        selected_dates = []
    book_author = data.get('discussion_book_author', '')
    book_title = data.get('discussion_book_title', '')
    
    if callback_query.data == "cal_done":
        if len(selected_dates) < 2:
            # Обновляем календарь с текущими выбранными датами
            now = datetime.now()
            calendar = generate_calendar_keyboard(now.year, now.month, selected_dates)
            await callback_query.message.edit_text(
                f"📚 Книга: {book_author} — {book_title}\n\n"
                f"❌ Нужно выбрать минимум 2 даты для голосования.\n\n"
                f"📅 Выберите даты для голосования (можно выбрать несколько, минимум 2):\n"
                f"Выбрано: {len(selected_dates)}",
                reply_markup=calendar
            )
            return
        
        # Переходим к выбору времени для первой даты
        await state.update_data(current_date_index=0)
        first_date = selected_dates[0]
        time_kb = generate_time_keyboard()
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"✅ Выбрано дат: {len(selected_dates)}\n\n"
            f"📅 Выберите время для даты: {first_date}",
            reply_markup=time_kb
        )
        await state.set_state(VoteDiscussion.choosing_time)
        return
    
    if callback_query.data.startswith("cal_date_"):
        date_str = callback_query.data.replace("cal_date_", "")
        # Создаем новый список, чтобы избежать проблем с изменением
        new_selected_dates = list(selected_dates) if selected_dates else []
        if date_str in new_selected_dates:
            new_selected_dates.remove(date_str)
        else:
            new_selected_dates.append(date_str)
        
        await state.update_data(discussion_dates=new_selected_dates)
        
        # Обновляем календарь
        date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        calendar = generate_calendar_keyboard(date_obj.year, date_obj.month, new_selected_dates)
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"📅 Выберите даты для голосования (можно выбрать несколько, минимум 2):\n"
            f"Выбрано: {len(new_selected_dates)}",
            reply_markup=calendar
        )
    elif callback_query.data.startswith("cal_prev_"):
        _, _, year, month = callback_query.data.split("_")
        dates_list = list(selected_dates) if selected_dates else []
        calendar = generate_calendar_keyboard(int(year), int(month), dates_list)
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"📅 Выберите даты для голосования (можно выбрать несколько, минимум 2):\n"
            f"Выбрано: {len(dates_list)}",
            reply_markup=calendar
        )
    elif callback_query.data.startswith("cal_next_"):
        _, _, year, month = callback_query.data.split("_")
        dates_list = list(selected_dates) if selected_dates else []
        calendar = generate_calendar_keyboard(int(year), int(month), dates_list)
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"📅 Выберите даты для голосования (можно выбрать несколько, минимум 2):\n"
            f"Выбрано: {len(dates_list)}",
            reply_markup=calendar
        )

@private_router.callback_query(VoteDiscussion.choosing_time, F.data.startswith("time_"))
async def discussion_time_selection(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    data = await state.get_data()
    selected_dates = data.get('discussion_dates', [])
    current_index = data.get('current_date_index', 0)
    current_date = selected_dates[current_index]
    selected_hour = data.get('discussion_selected_hour')
    selected_minute = data.get('discussion_selected_minute')
    book_author = data.get('discussion_book_author', '')
    book_title = data.get('discussion_book_title', '')
    
    if callback_query.data.startswith("time_hour_"):
        hour = int(callback_query.data.replace("time_hour_", ""))
        await state.update_data(discussion_selected_hour=hour)
        time_kb = generate_time_keyboard(hour, selected_minute)
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"📅 Выберите время для даты: {current_date}",
            reply_markup=time_kb
        )
    elif callback_query.data.startswith("time_minute_"):
        minute = int(callback_query.data.replace("time_minute_", ""))
        await state.update_data(discussion_selected_minute=minute)
        time_kb = generate_time_keyboard(selected_hour, minute)
        await callback_query.message.edit_text(
            f"📚 Книга: {book_author} — {book_title}\n\n"
            f"📅 Выберите время для даты: {current_date}",
            reply_markup=time_kb
        )
    elif callback_query.data == "time_confirm":
        if selected_hour is None or selected_minute is None:
            await callback_query.answer("❌ Выберите час и минуты", show_alert=True)
            return
        
        # Сохраняем вариант: дата + время
        options = data.get('discussion_options', [])
        time_str = f"{selected_hour:02d}:{selected_minute:02d}"
        option = f"{current_date} {time_str}"
        options.append(option)
        
        await state.update_data(
            discussion_options=options,
            discussion_selected_hour=None,
            discussion_selected_minute=None
        )
        
        # Переходим к следующей дате
        next_index = current_index + 1
        if next_index < len(selected_dates):
            await state.update_data(current_date_index=next_index)
            next_date = selected_dates[next_index]
            time_kb = generate_time_keyboard()
            await callback_query.message.edit_text(
                f"📚 Книга: {book_author} — {book_title}\n\n"
                f"✅ Время для {current_date}: {time_str}\n\n"
                f"📅 Выберите время для даты: {next_date}",
                reply_markup=time_kb
            )
        else:
            # Все даты обработаны, показываем варианты для подтверждения
            options_text = "\n".join([f"{i+1}. {opt}" for i, opt in enumerate(options)])
            keyboard = [
                [InlineKeyboardButton(text="✅ Создать голосование", callback_data="discussion_create")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="discussion_cancel")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            await callback_query.message.edit_text(
                f"📚 Книга: {book_author} — {book_title}\n\n"
                f"📋 Варианты для голосования:\n\n{options_text}\n\n"
                f"Создать голосование?",
                reply_markup=kb
            )
            await state.set_state(VoteDiscussion.confirming_options)

@private_router.callback_query(VoteDiscussion.confirming_options, F.data == "discussion_create")
async def discussion_create_poll(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    data = await state.get_data()
    book_year = data.get('discussion_book_year')
    book_month = data.get('discussion_book_month')
    book_author = data.get('discussion_book_author', '')
    book_title = data.get('discussion_book_title', '')
    options = data.get('discussion_options', [])
    selected_dates = data.get('discussion_dates', [])
    
    if not book_year or not book_month or len(options) < 2:
        await callback_query.message.edit_text("❌ Нужно минимум 2 варианта для голосования.")
        await state.clear()
        return
    
    # Проверка ограничений Telegram: максимум 10 опций
    if len(options) > 10:
        await callback_query.message.edit_text("❌ Можно выбрать максимум 10 вариантов (ограничение Telegram)")
        await state.clear()
        return
    
    try:
        # Получаем topic_id для голосования по обсуждению
        topic_id = await db.get_voting_topic('discussion')
        
        # Формируем даты начала и конца голосования
        start_date = min(selected_dates) if selected_dates else datetime.now().strftime("%Y-%m-%d")
        end_date = max(selected_dates) if selected_dates else datetime.now().strftime("%Y-%m-%d")
        
        # Формируем заголовок голосования
        month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                       'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
        month_name = month_names[book_month] if 1 <= book_month <= 12 else str(book_month)
        question = f"Когда обсуждаем книгу месяца ({month_name} {book_year}): {book_author} — {book_title}?"
        
        poll_kwargs = {
            "chat_id": GROUP_CHAT_ID,
            "question": question,
            "options": options,
            "is_anonymous": False,
            "allows_multiple_answers": True
        }
        if topic_id is not None:
            poll_kwargs["message_thread_id"] = topic_id
        
        poll = await bot.send_poll(**poll_kwargs)
        
        # Сохраняем информацию о голосовании
        voting_id = await db.add_discussion_voting(
            title='', start_date=start_date, end_date=end_date, selected_options=', '.join(options),
            poll_id=str(poll.poll.id), poll_message_id=poll.message_id,
            message_thread_id=topic_id,
            book_year=book_year, book_month=book_month,
            book_author=book_author, book_title=book_title
        )
        
        active_polls[poll.poll.id] = {
            "type": "discussion",
            "voting_id": voting_id
        }
        
        await callback_query.message.edit_text(f"✅ Голосование создано в группе!")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при создании голосования: {e}")
    
    await state.clear()

@private_router.callback_query(VoteDiscussion.confirming_options, F.data == "discussion_cancel")
async def discussion_cancel(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    await callback_query.message.edit_text("❌ Создание голосования отменено.")
    await state.clear()

# --- Универсальный обработчик отмены для всех процессов ---
@private_router.callback_query(F.data == "cancel_action")
async def cancel_action(callback_query: CallbackQuery, state: FSMContext):
    """Универсальный обработчик отмены для всех процессов"""
    await callback_query.answer()
    
    current_state = await state.get_state()
    
    # Определяем, в каком процессе мы находимся
    if current_state:
        state_name = str(current_state)
        
        # Отменяем процесс и возвращаемся в главное меню
        kb = get_admin_kb() if is_bot_admin(callback_query.from_user.id) else get_user_kb()
        
        if "VoteGenre" in state_name:
            await callback_query.message.edit_text("❌ Голосование по жанрам отменено.")
        elif "VoteBook" in state_name:
            await callback_query.message.edit_text("❌ Голосование по книгам отменено.")
        elif "VoteDiscussion" in state_name:
            await callback_query.message.edit_text("❌ Голосование по обсуждению отменено.")
        elif "FinishVoting" in state_name:
            await callback_query.message.edit_text("❌ Завершение голосования отменено.")
        elif "ViewResults" in state_name:
            await callback_query.message.edit_text("❌ Просмотр результатов отменен.")
        elif "TopicSettings" in state_name:
            await callback_query.message.edit_text("❌ Настройка топиков отменена.")
        elif "AddBook" in state_name:
            await callback_query.message.edit_text("❌ Добавление книги отменено.")
        elif "ReviewBook" in state_name:
            await callback_query.message.edit_text("❌ Ревью книги отменено.")
        elif "AdminManagement" in state_name:
            await callback_query.message.edit_text("❌ Управление админами отменено.")
        else:
            await callback_query.message.edit_text("❌ Действие отменено.")
        
        # Отправляем главное меню
        await callback_query.message.answer("⬅️ Возврат в главное меню", reply_markup=kb)
    
    await state.clear()

# --- Завершение голосования ---
@private_router.message(VotingMenu.showing_menu, F.text == "🏁 Завершить")
async def finish_voting_start(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Очищаем состояние подменю, если оно было активно
    current_state = await state.get_state()
    if current_state == VotingMenu.showing_menu:
        await state.clear()
    
    # Получаем активные голосования (не завершенные)
    msg = "Активные голосования:\n\n"
    keyboard = []
    
    # Названия месяцев на русском
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    
    # Проверяем голосования по жанрам (включая дополнительные)
    active_genres = await db.get_active_genre_votings()
    if active_genres:
        for row in active_genres:
            year = row.get('year', '')
            month = row.get('month', '')
            is_tie = row.get('is_tie_breaker', False)
            created_at = row.get('created_at')
            start_date = row.get('start_date', '')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            month_name = month_names[month] if 1 <= month <= 12 else str(month)
            label = "Доп. голосование жанры" if is_tie else "Жанры"
            msg += f"{label} для {month_name} {year}\n"
            msg += f"  Создано: {created_str}\n"
            if start_date:
                msg += f"  Начало: {start_date}\n"
            msg += "\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"Завершить {label.lower()} {year}-{month:02d}",
                callback_data=f"finish_genre_{year}_{month}_{'tie' if is_tie else 'main'}"
            )])
    
    # Проверяем голосования по книгам (включая дополнительные)
    active_books = await db.get_active_book_month_votings()
    if active_books:
        # Группируем по году и месяцу, определяя есть ли дополнительное голосование
        book_votings = {}
        for row in active_books:
            year = row.get('year', '')
            month = row.get('month', '')
            is_tie = row.get('is_tie_breaker', False)
            created_at = row.get('created_at')
            key = f"{year}-{month:02d}-{is_tie}"
            if key not in book_votings:
                book_votings[key] = {
                    'year': year, 
                    'month': month, 
                    'has_tie': is_tie,
                    'created_at': created_at
                }
        
        for key, voting_info in book_votings.items():
            year = voting_info['year']
            month = voting_info['month']
            is_tie = voting_info['has_tie']
            created_at = voting_info.get('created_at')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            month_name = month_names[month] if 1 <= month <= 12 else str(month)
            label = "Доп. голосование книги" if is_tie else "Книги"
            msg += f"{label} для {month_name} {year}\n"
            msg += f"  Создано: {created_str}\n"
            msg += "\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"Завершить {label.lower()} {year}-{month:02d}",
                callback_data=f"finish_book_{year}_{month}_{'tie' if is_tie else 'main'}"
            )])
    
    # Проверяем голосования по обсуждению
    active_discussions = await db.get_active_discussion_votings()
    if active_discussions:
        for row in active_discussions:
            voting_id = row.get('id')
            title = row.get('title', 'Без названия')
            is_tie = row.get('is_tie_breaker', False)
            created_at = row.get('created_at')
            
            # Форматируем дату создания
            if created_at:
                if isinstance(created_at, str):
                    try:
                        created_dt = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
                        created_str = created_dt.strftime("%d.%m.%Y %H:%M")
                    except:
                        created_str = str(created_at)[:16]
                else:
                    created_str = created_at.strftime("%d.%m.%Y %H:%M") if hasattr(created_at, 'strftime') else str(created_at)[:16]
            else:
                created_str = "Не указано"
            
            label = "Доп. голосование обсуждение" if is_tie else "Обсуждение"
            msg += f"{label}: {title}\n"
            msg += f"  Создано: {created_str}\n\n"
            
            keyboard.append([InlineKeyboardButton(
                text=f"Завершить {label.lower()} #{voting_id}",
                callback_data=f"finish_discussion_{voting_id}_{'tie' if is_tie else 'main'}"
            )])
    
    if not keyboard:
        await message.answer("Нет активных голосований.")
        return
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer(msg, reply_markup=kb)
    await state.set_state(FinishVoting.waiting_result)

@private_router.callback_query(FinishVoting.waiting_result, F.data.startswith("finish_"))
async def finish_voting_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    try:
        data = callback_query.data.split('_')
        if len(data) < 3:
            await callback_query.message.edit_text("❌ Ошибка: неверный формат данных.")
            return
        
        voting_type = data[1]  # 'genre', 'book' или 'discussion'
        
        if voting_type == 'discussion':
            voting_id = int(data[2])
            is_tie_breaker = len(data) > 3 and data[3] == 'tie'
            year = None
            month = None
        else:
            year = int(data[2])
            month = int(data[3])
            is_tie_breaker = len(data) > 4 and data[4] == 'tie'
            voting_id = None
    except (ValueError, IndexError) as e:
        await callback_query.message.edit_text(f"❌ Ошибка при обработке данных: {e}")
        return
    
    # Получаем информацию о голосовании
    if voting_type == 'genre':
        voting_data = await db.get_genre_voting(year, month, is_tie_breaker=is_tie_breaker)
    elif voting_type == 'discussion':
        voting_data = await db.get_discussion_voting(voting_id=voting_id, is_tie_breaker=is_tie_breaker)
    else:
        voting_data = await db.get_book_month_voting(year, month, is_tie_breaker=is_tie_breaker)
        if voting_data:
            # Для книг нужно получить poll_id из первой записи
            voting_data = voting_data[0] if voting_data else None
    
    if not voting_data:
        await callback_query.message.edit_text("❌ Не найдена информация о голосовании.")
        return
    
    poll_id = voting_data.get('poll_id', '')
    message_id = voting_data.get('poll_message_id')
    message_thread_id = voting_data.get('message_thread_id')
    
    if not poll_id or not message_id:
        await callback_query.message.edit_text(
            f"❌ Не найдена информация о голосовании.\n"
            f"poll_id: {poll_id or 'отсутствует'}\n"
            f"message_id: {message_id or 'отсутствует'}"
        )
        return
    
    # Получаем результаты голосования
    await callback_query.message.edit_text("🔍 Получаю результаты голосования...")
    results = await get_poll_results(poll_id, message_id, message_thread_id)
    
    if not results:
        # Если не удалось получить автоматически, предлагаем ввести вручную
        # Получаем список опций из selected_genres или из voting_data
        options_text = ""
        if voting_type == 'genre':
            selected_genres = voting_data.get('selected_genres', '')
            if selected_genres:
                options = [g.strip() for g in selected_genres.split(',')]
                options_text = "\n".join([f"• {opt}" for opt in options])
        elif voting_type == 'discussion':
            selected_options = voting_data.get('selected_options', '')
            if selected_options:
                options = [opt.strip() for opt in selected_options.split(',')]
                options_text = "\n".join([f"• {opt}" for opt in options])
        else:
            # Для книг получаем список из БД
            books_list = await db.get_book_month_voting(year, month, is_tie_breaker=is_tie_breaker)
            if books_list:
                options = [f"{b.get('author', '')} - {b.get('title', '')}" for b in books_list if b.get('author')]
                options_text = "\n".join([f"• {opt}" for opt in options])
            else:
                options_text = ""
        
        if not options_text:
            await callback_query.message.edit_text(
                f"❌ Не удалось получить результаты голосования и список опций.\n\n"
                f"Проверьте:\n"
                f"• poll_id: {poll_id}\n"
                f"• message_id: {message_id}\n"
                f"• Голосование должно быть в группе {GROUP_CHAT_ID}\n\n"
                f"Возможно, опрос уже остановлен или сообщение удалено."
            )
            return
        
        await callback_query.message.answer(
            f"❌ Не удалось получить результаты голосования автоматически.\n\n"
            f"Введите результаты вручную в формате:\n"
            f"Вариант: количество\n\n"
            f"Доступные варианты:\n{options_text}\n\n"
            f"Пример:\n"
            f"Фантастика: 5\n"
            f"Детектив: 3"
        )
        update_data = {
            'finish_type': voting_type,
            'voting_data': voting_data,
            'manual_results': True,
            'is_tie_breaker': is_tie_breaker
        }
        if voting_type == 'discussion':
            update_data['finish_voting_id'] = voting_id
        else:
            update_data['finish_year'] = year
            update_data['finish_month'] = month
        await state.update_data(**update_data)
        await state.set_state(FinishVoting.waiting_result)
        return
    
    # Проверяем на ничью
    tie_winners = find_tie_winners(results)
    
    if tie_winners:
        # Ничья! Сохраняем результаты и предлагаем варианты
        update_data = {
            'finish_type': voting_type,
            'poll_results': results,
            'tie_winners': tie_winners,
            'voting_data': voting_data
        }
        if voting_type == 'discussion':
            update_data['finish_voting_id'] = voting_id
        else:
            update_data['finish_year'] = year
            update_data['finish_month'] = month
        await state.update_data(**update_data)
        
        winners_text = "\n".join([f"• {winner}" for winner in tie_winners])
        keyboard = [
            [InlineKeyboardButton(text="✅ Выбрать победителя вручную", callback_data="tie_manual")],
            [InlineKeyboardButton(text="🗳️ Провести дополнительное голосование", callback_data="tie_revote")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
        ]
        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
        await callback_query.message.edit_text(
            f"🤝 У нас ничья!\n\n"
            f"Варианты с максимальным количеством голосов:\n{winners_text}\n\n"
            f"Что делаем?",
            reply_markup=kb
        )
        await state.set_state(FinishVoting.handling_tie)
    else:
        # Нет ничьей - определяем победителя автоматически
        max_votes = max(results['results'].values())
        winner = [opt for opt, votes in results['results'].items() if votes == max_votes][0]
        
        update_data = {
            'finish_type': voting_type,
            'winner': winner
        }
        if voting_type == 'discussion':
            update_data['finish_voting_id'] = voting_id
        else:
            update_data['finish_year'] = year
            update_data['finish_month'] = month
        await state.update_data(**update_data)
        
        # Сохраняем победителя
        if voting_type == 'discussion':
            success = await db.update_discussion_voting(
                voting_id=voting_id,
                selected_option=winner,
                voting_finished='да'
            )
            if success:
                # Показываем предварительный текст для отправки в группу
                title = voting_data.get('title', '')
                # Получаем информацию о книге из голосования
                book_author = voting_data.get('book_author', '')
                book_title = voting_data.get('book_title', '')
                book_year = voting_data.get('book_year')
                book_month = voting_data.get('book_month')
                
                message_text = format_discussion_voting_message(winner, book_author, book_title)
                keyboard = [
                    [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_discussion_msg_{voting_id}")],
                    [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_discussion_msg_{voting_id}")],
                    [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
                ]
                kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                await callback_query.message.edit_text(
                    f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                    f"Всё верно?",
                    reply_markup=kb
                )
                await state.update_data(
                    discussion_message_text=message_text,
                    discussion_voting_id=voting_id,
                    discussion_message_thread_id=voting_data.get('message_thread_id'),
                    discussion_book_year=book_year,
                    discussion_book_month=book_month
                )
                await state.set_state(FinishVoting.confirming_message)
                return
            else:
                await callback_query.message.edit_text("❌ Ошибка при сохранении результата.")
                await state.clear()
                return
        elif voting_type == 'genre':
            if is_tie_breaker:
                # Дополнительное голосование - сохраняем результат и завершаем основное
                tie_voting = await db.get_genre_voting(year, month, is_tie_breaker=True)
                if tie_voting:
                    await db.update_genre_voting(year, month, month_genre=winner, voting_finished='да')
                # Завершаем основное голосование
                main_voting = await db.get_genre_voting(year, month, is_tie_breaker=False)
                if main_voting:
                    await db.update_genre_voting(year, month, month_genre=winner, voting_finished='да')
                    # Показываем предварительный текст для отправки в группу
                    message_text = format_genre_voting_message(winner, year, month)
                    keyboard = [
                        [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_genre_msg_{year}_{month}")],
                        [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_genre_msg_{year}_{month}")]
                    ]
                    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                    await callback_query.message.edit_text(
                        f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                        f"Всё верно?",
                        reply_markup=kb
                    )
                    await state.update_data(
                        genre_message_text=message_text,
                        genre_year=year,
                        genre_month=month,
                        genre_message_thread_id=main_voting.get('message_thread_id')
                    )
                    await state.set_state(FinishVoting.confirming_message)
                    return  # Не очищаем состояние, так как переходим в подтверждение
                else:
                    await callback_query.message.edit_text(f"✅ Дополнительное голосование завершено. Жанр месяца: {winner}")
                    await state.clear()
                    return
            else:
                success = await db.update_genre_voting(year, month, month_genre=winner, voting_finished='да')
                if success:
                    # Показываем предварительный текст для отправки в группу
                    message_text = format_genre_voting_message(winner, year, month)
                    keyboard = [
                        [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_genre_msg_{year}_{month}")],
                        [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_genre_msg_{year}_{month}")]
                    ]
                    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                    await callback_query.message.edit_text(
                        f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                        f"Всё верно?",
                        reply_markup=kb
                    )
                    await state.update_data(
                        genre_message_text=message_text,
                        genre_year=year,
                        genre_month=month,
                        genre_message_thread_id=voting_data.get('message_thread_id')
                    )
                    await state.set_state(FinishVoting.confirming_message)
                    return  # Не очищаем состояние, так как переходим в подтверждение
                else:
                    await callback_query.message.edit_text("❌ Ошибка при сохранении результата.")
                    await state.clear()
                    return
        else:
            # Для книг нужно найти книгу по названию из опций
            if ' - ' in winner:
                author, title = winner.split(' - ', 1)
                if is_tie_breaker:
                    # Дополнительное голосование - сохраняем результат и завершаем основное
                    success = await db.update_book_month_voting(
                        year, month, author.strip(), title.strip(),
                        is_month_book='да', voting_finished='да'
                    )
                    # Обновляем все книги в основном голосовании
                    main_books = await db.get_book_month_voting(year, month, is_tie_breaker=False)
                    for book in main_books:
                        await db.update_book_month_voting(
                            year, month, book['author'], book['title'],
                            voting_finished='да'
                        )
                    if success:
                        # Показываем предварительный текст для отправки в группу
                        message_text = format_book_voting_message(author.strip(), title.strip(), year, month)
                        keyboard = [
                            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_book_msg_{year}_{month}")],
                            [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_book_msg_{year}_{month}")],
                            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
                        ]
                        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                        await callback_query.message.edit_text(
                            f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                            f"Всё верно?",
                            reply_markup=kb
                        )
                        await state.update_data(
                            book_message_text=message_text,
                            book_year=year,
                            book_month=month,
                            book_author=author.strip(),
                            book_title=title.strip(),
                            book_message_thread_id=voting_data.get('message_thread_id')
                        )
                        await state.set_state(FinishVoting.confirming_message)
                        return
                    else:
                        await callback_query.message.edit_text("❌ Книга не найдена в списке голосования.")
                else:
                    success = await db.update_book_month_voting(
                        year, month, author.strip(), title.strip(),
                        is_month_book='да', voting_finished='да'
                    )
                    if success:
                        # Показываем предварительный текст для отправки в группу
                        message_text = format_book_voting_message(author.strip(), title.strip(), year, month)
                        keyboard = [
                            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_book_msg_{year}_{month}")],
                            [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_book_msg_{year}_{month}")],
                            [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
                        ]
                        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                        await callback_query.message.edit_text(
                            f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                            f"Всё верно?",
                            reply_markup=kb
                        )
                        await state.update_data(
                            book_message_text=message_text,
                            book_year=year,
                            book_month=month,
                            book_author=author.strip(),
                            book_title=title.strip(),
                            book_message_thread_id=voting_data.get('message_thread_id')
                        )
                        await state.set_state(FinishVoting.confirming_message)
                        return
                    else:
                        await callback_query.message.edit_text("❌ Книга не найдена в списке голосования.")
            else:
                await callback_query.message.edit_text("❌ Неверный формат результата.")
        
        # Если это дополнительное голосование, проверяем снова на ничью
        if is_tie_breaker:
            tie_winners_check = find_tie_winners(results)
            if tie_winners_check:
                # Снова ничья в дополнительном голосовании - повторяем процесс
                await state.update_data(
                    finish_type=voting_type,
                    finish_year=year,
                    finish_month=month,
                    poll_results=results,
                    tie_winners=tie_winners_check,
                    voting_data=voting_data,
                    is_tie_breaker=True
                )
                winners_text = "\n".join([f"• {winner}" for winner in tie_winners_check])
                keyboard = [
                    [InlineKeyboardButton(text="✅ Выбрать победителя вручную", callback_data="tie_manual")],
                    [InlineKeyboardButton(text="🗳️ Провести дополнительное голосование", callback_data="tie_revote")],
                    [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
                ]
                kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                await callback_query.message.edit_text(
                    f"🤝 Снова ничья в дополнительном голосовании!\n\n"
                    f"Варианты с максимальным количеством голосов:\n{winners_text}\n\n"
                    f"Что делаем?",
                    reply_markup=kb
                )
                await state.set_state(FinishVoting.handling_tie)
                return
        
        # Очищаем состояние только если не перешли в подтверждение
        # (проверка уже сделана выше через return)
        await state.clear()

@private_router.callback_query(FinishVoting.handling_tie, F.data == "tie_manual")
async def tie_manual_choice(callback_query: CallbackQuery, state: FSMContext):
    """Обработка выбора победителя вручную при ничьей"""
    await callback_query.answer()
    data = await state.get_data()
    finish_type = data.get('finish_type', '')
    
    if finish_type == 'genre':
        await callback_query.message.edit_text("Введите жанр-победитель из списка ничьей:")
    elif finish_type == 'discussion':
        await callback_query.message.edit_text("Введите вариант-победитель из списка ничьей (дата и время):")
    else:
        await callback_query.message.edit_text("Введите автора и название книги-победителя (формат: Автор - Название):")
    await state.set_state(FinishVoting.waiting_result)

@private_router.callback_query(FinishVoting.handling_tie, F.data == "tie_revote")
async def tie_revote(callback_query: CallbackQuery, state: FSMContext):
    """Создание дополнительного голосования при ничьей"""
    await callback_query.answer()
    data = await state.get_data()
    finish_type = data.get('finish_type', '')
    year = data.get('finish_year', 0)
    month = data.get('finish_month', 0)
    tie_winners = data.get('tie_winners', [])
    voting_data = data.get('voting_data', {})
    
    if not tie_winners:
        await callback_query.message.edit_text("❌ Ошибка: нет данных о ничьей.")
        await state.clear()
        return
    
    await callback_query.message.edit_text("🗳️ Создаю дополнительное голосование...")
    
    now = datetime.now()
    start_date = now.strftime("%Y-%m-%d %H:%M")
    # Дополнительное голосование на 3 дня
    end_date = (now.replace(day=min(now.day + 3, 28))).strftime("%Y-%m-%d %H:%M")
    
    try:
        if finish_type == 'genre':
            # Дополнительное голосование по жанрам
            parent_id = voting_data.get('id')
            topic_id = await db.get_voting_topic('tie_breaker') or await db.get_voting_topic('genre')
            
            poll_kwargs = {
                "chat_id": GROUP_CHAT_ID,
                "question": "Дополнительное голосование: Выберите жанр (ничья)",
                "options": tie_winners,
                "is_anonymous": False,
                "allows_multiple_answers": False  # Только один выбор в дополнительном голосовании
            }
            if topic_id is not None:
                poll_kwargs["message_thread_id"] = topic_id
            
            poll = await bot.send_poll(**poll_kwargs)
            
            await db.add_genre_voting(
                year, month, start_date, end_date, ', '.join(tie_winners),
                poll_id=str(poll.poll.id), poll_message_id=poll.message_id,
                is_tie_breaker=True, parent_voting_id=parent_id, message_thread_id=topic_id
            )
            
            await db.update_genre_voting(
                year, month,
                poll_id=str(poll.poll.id),
                poll_message_id=poll.message_id,
                message_thread_id=topic_id
            )
            
            await callback_query.message.edit_text(
                f"✅ Дополнительное голосование создано в группе!\n"
                f"Варианты: {', '.join(tie_winners)}\n"
                f"Голосование продлится 3 дня."
            )
        else:
            # Дополнительное голосование по книгам
            # Нужно найти книги по названиям из tie_winners
            books_for_tie = []
            # Проверяем, есть ли уже дополнительное голосование
            existing_tie_books = await db.get_book_month_voting(year, month, is_tie_breaker=True)
            if existing_tie_books:
                # Используем книги из существующего дополнительного голосования
                all_books = existing_tie_books
            else:
                # Используем книги из основного голосования
                all_books = await db.get_book_month_voting(year, month, is_tie_breaker=False)
            
            for winner_text in tie_winners:
                # Ищем книгу по тексту из опции голосования
                for book in all_books:
                    author = book.get('author', '')
                    title = book.get('title', '')
                    book_text = f"{author} - {title}"
                    # Проверяем точное совпадение или частичное
                    if winner_text == book_text or (author in winner_text and title in winner_text):
                        books_for_tie.append(book)
                        break
            
            if not books_for_tie:
                await callback_query.message.edit_text("❌ Не удалось найти книги для дополнительного голосования.")
                await state.clear()
                return
            
            # Формируем опции для голосования
            options = []
            for book in books_for_tie:
                author = str(book.get('author', 'Не указан')).strip()
                title = str(book.get('title', 'Не указано')).strip()
                option = f"{author} - {title}"
                if len(option) > 100:
                    option = option[:97] + "..."
                options.append(option)
            
            parent_id = voting_data.get('id') if voting_data else None
            topic_id = await db.get_voting_topic('tie_breaker') or await db.get_voting_topic('book')
            
            poll_kwargs = {
                "chat_id": GROUP_CHAT_ID,
                "question": "Дополнительное голосование: Выберите книгу (ничья)",
                "options": options,
                "is_anonymous": False,
                "allows_multiple_answers": False
            }
            if topic_id is not None:
                poll_kwargs["message_thread_id"] = topic_id
            
            poll = await bot.send_poll(**poll_kwargs)
            
            await db.add_book_month_voting(
                year, month, start_date, end_date, books_for_tie,
                poll_id=str(poll.poll.id), poll_message_id=poll.message_id,
                is_tie_breaker=True, parent_voting_id=parent_id, message_thread_id=topic_id
            )
            
            await db.update_book_month_voting_poll_id(
                year, month,
                poll_id=str(poll.poll.id),
                poll_message_id=poll.message_id,
                is_tie_breaker=True,
                message_thread_id=topic_id
            )
            
            await callback_query.message.edit_text(
                f"✅ Дополнительное голосование создано в группе!\n"
                f"Книги: {len(books_for_tie)}\n"
                f"Голосование продлится 3 дня."
            )
        
        await state.clear()
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при создании дополнительного голосования: {e}")
        await state.clear()

@private_router.message(FinishVoting.waiting_result)
async def finish_voting_result(message: Message, state: FSMContext):
    result = message.text
    data = await state.get_data()
    finish_type = data.get('finish_type', '')
    year = data.get('finish_year', 0)
    month = data.get('finish_month', 0)
    tie_winners = data.get('tie_winners', [])
    manual_results = data.get('manual_results', False)
    is_tie_breaker = data.get('is_tie_breaker', False)
    
    # Если это ручной ввод результатов
    if manual_results:
        # Парсим результаты в формате "Вариант: количество"
        results_dict = {}
        lines = result.strip().split('\n')
        for line in lines:
            if ':' in line:
                parts = line.split(':', 1)
                if len(parts) == 2:
                    option = parts[0].strip()
                    try:
                        count = int(parts[1].strip())
                        results_dict[option] = count
                    except ValueError:
                        await message.answer(f"❌ Неверный формат в строке: {line}\nИспользуйте: Вариант: число")
                        return
        
        if not results_dict:
            await message.answer("❌ Не удалось распарсить результаты. Используйте формат: Вариант: количество")
            return
        
        # Создаем объект results для дальнейшей обработки
        results = {
            'results': results_dict,
            'options': list(results_dict.keys())
        }
        
        # Проверяем на ничью
        tie_winners = find_tie_winners(results)
        
        if tie_winners:
            # Ничья!
            await state.update_data(
                finish_type=finish_type,
                finish_year=year,
                finish_month=month,
                poll_results=results,
                tie_winners=tie_winners,
                voting_data=data.get('voting_data'),
                is_tie_breaker=is_tie_breaker
            )
            
            winners_text = "\n".join([f"• {winner}" for winner in tie_winners])
            keyboard = [
                [InlineKeyboardButton(text="✅ Выбрать победителя вручную", callback_data="tie_manual")],
                [InlineKeyboardButton(text="🗳️ Провести дополнительное голосование", callback_data="tie_revote")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            await message.answer(
                f"🤝 У нас ничья!\n\n"
                f"Варианты с максимальным количеством голосов:\n{winners_text}\n\n"
                f"Что делаем?",
                reply_markup=kb
            )
            await state.set_state(FinishVoting.handling_tie)
            return
        else:
            # Нет ничьей - определяем победителя
            max_votes = max(results_dict.values())
            winner = [opt for opt, votes in results_dict.items() if votes == max_votes][0]
            result = winner  # Используем winner как результат для дальнейшей обработки
    
    # Проверяем, что выбранный вариант есть в списке ничьей (если была ничья)
    if tie_winners and result not in tie_winners:
        await message.answer(f"❌ Выбранный вариант не входит в список ничьей. Выберите из: {', '.join(tie_winners)}")
        return
    
    if finish_type == 'discussion':
        voting_id = data.get('finish_voting_id')
        if not voting_id:
            await message.answer("❌ Ошибка: не найден ID голосования.")
            await state.clear()
            return
        
        success = await db.update_discussion_voting(
            voting_id=voting_id,
            selected_option=result,
            voting_finished='да'
        )
        if success:
            # Получаем информацию о голосовании для message_thread_id
            voting_data = data.get('voting_data')
            if not voting_data:
                voting_data = await db.get_discussion_voting(voting_id=voting_id, is_tie_breaker=is_tie_breaker)
            
            title = voting_data.get('title', '') if voting_data else ''
            # Показываем предварительный текст для отправки в группу
            # Получаем информацию о книге из голосования
            book_author = voting_data.get('book_author', '') if voting_data else ''
            book_title = voting_data.get('book_title', '') if voting_data else ''
            book_year = voting_data.get('book_year') if voting_data else None
            book_month = voting_data.get('book_month') if voting_data else None
            
            message_text = format_discussion_voting_message(result, book_author, book_title)
            keyboard = [
                [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_discussion_msg_{voting_id}")],
                [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_discussion_msg_{voting_id}")],
                [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_action")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            await message.answer(
                f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                f"Всё верно?",
                reply_markup=kb
            )
            await state.update_data(
                discussion_message_text=message_text,
                discussion_voting_id=voting_id,
                discussion_message_thread_id=voting_data.get('message_thread_id') if voting_data else None,
                discussion_book_year=book_year,
                discussion_book_month=book_month
            )
            await state.set_state(FinishVoting.confirming_message)
            return  # Не очищаем состояние, так как переходим в подтверждение
        else:
            await message.answer("❌ Ошибка при сохранении результата.")
            await state.clear()
            return
    elif finish_type == 'book':
        # Парсим автора и название
        if ' - ' in result:
            author, title = result.split(' - ', 1)
            success = await db.update_book_month_voting(
                year, month, author.strip(), title.strip(),
                is_month_book='да', voting_finished='да'
            )
            if success:
                # Получаем информацию о голосовании для message_thread_id
                voting_data = data.get('voting_data')
                if not voting_data:
                    books_list = await db.get_book_month_voting(year, month, is_tie_breaker=is_tie_breaker)
                    voting_data = books_list[0] if books_list else None
                
                # Показываем предварительный текст для отправки в группу
                message_text = format_book_voting_message(author.strip(), title.strip(), year, month)
                keyboard = [
                    [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_book_msg_{year}_{month}")],
                    [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_book_msg_{year}_{month}")]
                ]
                kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                await message.answer(
                    f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                    f"Всё верно?",
                    reply_markup=kb
                )
                await state.update_data(
                    book_message_text=message_text,
                    book_year=year,
                    book_month=month,
                    book_author=author.strip(),
                    book_title=title.strip(),
                    book_message_thread_id=voting_data.get('message_thread_id') if voting_data else None
                )
                await state.set_state(FinishVoting.confirming_message)
                return
            else:
                await message.answer("❌ Книга не найдена в списке голосования.")
                await state.clear()
                return
        else:
            await message.answer("Неверный формат. Используйте: Автор - Название")
            return
    elif finish_type == 'genre':
        success = await db.update_genre_voting(year, month, month_genre=result, voting_finished='да')
        if success:
            # Получаем информацию о голосовании для message_thread_id
            voting_data = data.get('voting_data')
            if not voting_data:
                voting_data = await db.get_genre_voting(year, month, is_tie_breaker=is_tie_breaker)
            
            # Показываем предварительный текст для отправки в группу
            message_text = format_genre_voting_message(result, year, month)
            keyboard = [
                [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_genre_msg_{year}_{month}")],
                [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_genre_msg_{year}_{month}")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
            await message.answer(
                f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                f"Всё верно?",
                reply_markup=kb
            )
            await state.update_data(
                genre_message_text=message_text,
                genre_year=year,
                genre_month=month,
                genre_message_thread_id=voting_data.get('message_thread_id') if voting_data else None
            )
            await state.set_state(FinishVoting.confirming_message)
            return  # Не очищаем состояние, так как переходим в подтверждение
        else:
            await message.answer("❌ Ошибка при сохранении результата.")
            await state.clear()
            return
    else:
        # Парсим автора и название
        if ' - ' in result:
            author, title = result.split(' - ', 1)
            success = await db.update_book_month_voting(
                year, month, author.strip(), title.strip(),
                is_month_book='да', voting_finished='да'
            )
            if success:
                # Получаем информацию о голосовании для message_thread_id
                voting_data = data.get('voting_data')
                if not voting_data:
                    books_list = await db.get_book_month_voting(year, month, is_tie_breaker=is_tie_breaker)
                    voting_data = books_list[0] if books_list else None
                
                # Показываем предварительный текст для отправки в группу
                message_text = format_book_voting_message(author.strip(), title.strip(), year, month)
                keyboard = [
                    [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_book_msg_{year}_{month}")],
                    [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_book_msg_{year}_{month}")]
                ]
                kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
                await message.answer(
                    f"📝 Предварительный текст сообщения:\n\n{message_text}\n\n"
                    f"Всё верно?",
                    reply_markup=kb
                )
                await state.update_data(
                    book_message_text=message_text,
                    book_year=year,
                    book_month=month,
                    book_author=author.strip(),
                    book_title=title.strip(),
                    book_message_thread_id=voting_data.get('message_thread_id') if voting_data else None
                )
                await state.set_state(FinishVoting.confirming_message)
                return
            else:
                await message.answer("❌ Книга не найдена в списке голосования.")
        else:
            await message.answer("Неверный формат. Используйте: Автор - Название")
            return
    
    await state.clear()

# --- Обработчики для подтверждения и отправки сообщения о завершении голосования ---
@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("send_genre_msg_"))
async def send_genre_message(callback_query: CallbackQuery, state: FSMContext):
    """Отправка сообщения о завершении голосования по жанрам в группу"""
    await callback_query.answer()
    
    data = await state.get_data()
    message_text = data.get('genre_message_text', '')
    year = data.get('genre_year')
    month = data.get('genre_month')
    message_thread_id = data.get('genre_message_thread_id')
    
    if not message_text:
        await callback_query.message.edit_text("❌ Ошибка: текст сообщения не найден.")
        await state.clear()
        return
    
    try:
        # Отправляем сообщение в группу
        kwargs = {"chat_id": GROUP_CHAT_ID, "text": message_text}
        if message_thread_id is not None:
            kwargs["message_thread_id"] = message_thread_id
        
        await bot.send_message(**kwargs)
        await callback_query.message.edit_text("✅ Сообщение отправлено в группу!")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при отправке сообщения: {e}")
    
    await state.clear()

@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("edit_genre_msg_"))
async def edit_genre_message(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование текста сообщения о завершении голосования"""
    await callback_query.answer()
    
    data = await state.get_data()
    current_text = data.get('genre_message_text', '')
    
    await callback_query.message.edit_text(
        f"✏️ Отредактируйте текст сообщения:\n\n"
        f"Текущий текст:\n{current_text}\n\n"
        f"Отправьте новый текст сообщения:"
    )
    await state.set_state(FinishVoting.editing_message)

@private_router.message(FinishVoting.editing_message)
async def save_edited_genre_message(message: Message, state: FSMContext):
    """Сохранение отредактированного текста и повторный показ для подтверждения"""
    new_text = message.text
    
    data = await state.get_data()
    finish_type = data.get('finish_type', '')
    
    if finish_type == 'discussion':
        await state.update_data(discussion_message_text=new_text)
        voting_id = data.get('discussion_voting_id')
        keyboard = [
            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_discussion_msg_{voting_id}")],
            [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_discussion_msg_{voting_id}")]
        ]
    elif finish_type == 'book':
        await state.update_data(book_message_text=new_text)
        keyboard = [
            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_book_msg_{data.get('book_year')}_{data.get('book_month')}")],
            [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_book_msg_{data.get('book_year')}_{data.get('book_month')}")]
        ]
    else:
        await state.update_data(genre_message_text=new_text)
        keyboard = [
            [InlineKeyboardButton(text="✅ Отправить", callback_data=f"send_genre_msg_{data.get('genre_year')}_{data.get('genre_month')}")],
            [InlineKeyboardButton(text="✏️ Исправить", callback_data=f"edit_genre_msg_{data.get('genre_year')}_{data.get('genre_month')}")]
        ]
    
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    
    await message.answer(
        f"📝 Обновленный текст сообщения:\n\n{new_text}\n\n"
        f"Всё верно?",
        reply_markup=kb
    )
    await state.set_state(FinishVoting.confirming_message)

# --- Обработчики для подтверждения и отправки сообщения о завершении голосования по обсуждению ---
@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("send_discussion_msg_"))
async def send_discussion_message(callback_query: CallbackQuery, state: FSMContext):
    """Отправка сообщения о завершении голосования по обсуждению в группу"""
    await callback_query.answer()
    
    data = await state.get_data()
    message_text = data.get('discussion_message_text', '')
    voting_id = data.get('discussion_voting_id')
    message_thread_id = data.get('discussion_message_thread_id')
    book_year = data.get('discussion_book_year')
    book_month = data.get('discussion_book_month')
    
    if not message_text:
        await callback_query.message.edit_text("❌ Ошибка: текст сообщения не найден.")
        await state.clear()
        return
    
    try:
        # Отправляем сообщение в группу
        kwargs = {"chat_id": GROUP_CHAT_ID, "text": message_text}
        if message_thread_id is not None:
            kwargs["message_thread_id"] = message_thread_id
        
        await bot.send_message(**kwargs)
        
        # Отмечаем книгу как обсужденную
        if book_year and book_month:
            await db.mark_book_as_discussed(book_year, book_month)
        
        await callback_query.message.edit_text("✅ Сообщение отправлено в группу! Книга отмечена как обсужденная.")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при отправке сообщения: {e}")
    
    await state.clear()

@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("edit_discussion_msg_"))
async def edit_discussion_message(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование текста сообщения о завершении голосования по обсуждению"""
    await callback_query.answer()
    
    data = await state.get_data()
    current_text = data.get('discussion_message_text', '')
    
    await callback_query.message.edit_text(
        f"✏️ Отредактируйте текст сообщения:\n\n"
        f"Текущий текст:\n{current_text}\n\n"
        f"Отправьте новый текст сообщения:"
    )
    await state.set_state(FinishVoting.editing_message)

# --- Обработчики для подтверждения и отправки сообщения о завершении голосования по книгам ---
@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("send_book_msg_"))
async def send_book_message(callback_query: CallbackQuery, state: FSMContext):
    """Отправка сообщения о завершении голосования по книге месяца в группу"""
    await callback_query.answer()
    
    data = await state.get_data()
    message_text = data.get('book_message_text', '')
    year = data.get('book_year')
    month = data.get('book_month')
    message_thread_id = data.get('book_message_thread_id')
    
    if not message_text:
        await callback_query.message.edit_text("❌ Ошибка: текст сообщения не найден.")
        await state.clear()
        return
    
    try:
        # Отправляем сообщение в группу
        kwargs = {"chat_id": GROUP_CHAT_ID, "text": message_text}
        if message_thread_id is not None:
            kwargs["message_thread_id"] = message_thread_id
        
        await bot.send_message(**kwargs)
        await callback_query.message.edit_text("✅ Сообщение отправлено в группу!")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при отправке сообщения: {e}")
    
    await state.clear()

@private_router.callback_query(FinishVoting.confirming_message, F.data.startswith("edit_book_msg_"))
async def edit_book_message(callback_query: CallbackQuery, state: FSMContext):
    """Редактирование текста сообщения о завершении голосования по книге"""
    await callback_query.answer()
    
    data = await state.get_data()
    current_text = data.get('book_message_text', '')
    
    await callback_query.message.edit_text(
        f"✏️ Отредактируйте текст сообщения:\n\n"
        f"Текущий текст:\n{current_text}\n\n"
        f"Отправьте новый текст сообщения:"
    )
    await state.set_state(FinishVoting.editing_message)

# --- Просмотр результатов голосования ---
@private_router.message(F.text.in_(["📊 Результаты", "Просмотр результатов"]))
async def voting_results_start(message: Message, state: FSMContext = None):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    keyboard = [
        [InlineKeyboardButton(text="Голосование по жанрам", callback_data="result_genre")],
        [InlineKeyboardButton(text="Голосование по книге", callback_data="result_book")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer("Выберите тип голосования:", reply_markup=kb)
    await state.set_state(ViewResults.choosing_type)

@private_router.callback_query(ViewResults.choosing_type, F.data.startswith("result_"))
async def result_type_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    result_type = callback_query.data.replace("result_", "")
    await state.update_data(result_type=result_type)
    
    now = datetime.now()
    keyboard = [
        [InlineKeyboardButton(text=f"Текущий ({now.year})", callback_data=f"year_{now.year}")],
        [InlineKeyboardButton(text="Другой год", callback_data="year_other")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.edit_text("Выберите год:", reply_markup=kb)
    await state.set_state(ViewResults.choosing_year)

@private_router.callback_query(ViewResults.choosing_year, F.data.startswith("year_"))
async def result_year_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "year_other":
        await callback_query.message.edit_text("Напишите год (например, 2024):")
        return
    
    year = int(callback_query.data.replace("year_", ""))
    await state.update_data(result_year=year)
    
    now = datetime.now()
    next_month = now.month + 1 if now.month < 12 else 1
    keyboard = [
        [InlineKeyboardButton(text="Следующий месяц", callback_data=f"month_{next_month}")],
        [InlineKeyboardButton(text="Другой месяц", callback_data="month_other")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback_query.message.edit_text("Выберите месяц:", reply_markup=kb)
    await state.set_state(ViewResults.choosing_month)

@private_router.message(ViewResults.choosing_year)
async def result_year_text(message: Message, state: FSMContext):
    try:
        year = int(message.text)
        await state.update_data(result_year=year)
        
        now = datetime.now()
        next_month = now.month + 1 if now.month < 12 else 1
        keyboard = [
            [InlineKeyboardButton(text="Следующий месяц", callback_data=f"month_{next_month}")],
            [InlineKeyboardButton(text="Другой месяц", callback_data="month_other")]
        ]
        kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
        await message.answer("Выберите месяц:", reply_markup=kb)
        await state.set_state(ViewResults.choosing_month)
    except ValueError:
        await message.answer("Пожалуйста, введите год (например, 2024).")

@private_router.callback_query(ViewResults.choosing_month, F.data.startswith("month_"))
async def result_month_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "month_other":
        await callback_query.message.edit_text("Напишите номер месяца (1-12):")
        return
    
    month = int(callback_query.data.replace("month_", ""))
    data = await state.get_data()
    year = data.get('result_year', datetime.now().year)
    result_type = data.get('result_type', '')
    
    if result_type == 'genre':
        genre_voting = await db.get_genre_voting(year, month)
        if genre_voting:
            result = genre_voting.get('month_genre', 'Не определен')
            msg = f"📊 Результаты голосования по жанрам:\n\nГод: {year}\nМесяц: {month}\nЖанр месяца: {result}"
        else:
            msg = "Результаты не найдены."
    else:
        books_data = await db.get_book_month_voting(year, month)
        if books_data:
            msg = f"📊 Результаты голосования по книге месяца:\n\nГод: {year}\nМесяц: {month}\n\n"
            for book in books_data:
                if book.get('is_month_book', '').lower() == 'да':
                    author = book.get('author', 'Не указан')
                    title = book.get('title', 'Не указано')
                    msg += f"✅ Книга месяца: {author} - {title}\n"
        else:
            msg = "Результаты не найдены."
    
    await callback_query.message.edit_text(msg)
    await state.clear()

@private_router.message(ViewResults.choosing_month)
async def result_month_text(message: Message, state: FSMContext):
    try:
        month = int(message.text)
        if month < 1 or month > 12:
            await message.answer("Месяц должен быть от 1 до 12.")
            return
        
        data = await state.get_data()
        year = data.get('result_year', datetime.now().year)
        result_type = data.get('result_type', '')
        
        if result_type == 'genre':
            genre_voting = await db.get_genre_voting(year, month)
            if genre_voting:
                result = genre_voting.get('month_genre', 'Не определен')
                msg = f"📊 Результаты голосования по жанрам:\n\nГод: {year}\nМесяц: {month}\nЖанр месяца: {result}"
            else:
                msg = "Результаты не найдены."
        else:
            books_data = await db.get_book_month_voting(year, month)
            if books_data:
                msg = f"📊 Результаты голосования по книге месяца:\n\nГод: {year}\nМесяц: {month}\n\n"
                for book in books_data:
                    if book.get('is_month_book', '').lower() == 'да':
                        author = book.get('author', 'Не указан')
                        title = book.get('title', 'Не указано')
                        msg += f"✅ Книга месяца: {author} - {title}\n"
            else:
                msg = "Результаты не найдены."
        
        await message.answer(msg)
        await state.clear()
    except ValueError:
        await message.answer("Пожалуйста, введите число от 1 до 12.")

# --- Управление (роли админов) ---
@private_router.message(F.text.in_(["⚙ Управление", "⚙️ Управление", "Управление"]))
async def admin_management(message: Message):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    
    # Получаем текущую роль админа
    current_role = await db.get_admin_role(message.from_user.id)
    role_text = "Действующий" if current_role == 'active' else "Наблюдающий"
    
    keyboard = [
        [InlineKeyboardButton(
            text=f"🔄 Сменить роль (текущая: {role_text})", 
            callback_data="change_role"
        )],
        [InlineKeyboardButton(
            text="👥 Список админов и их роли", 
            callback_data="list_admins"
        )],
        [InlineKeyboardButton(
            text="📌 Настройка топиков для голосований", 
            callback_data="manage_topics"
        )]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    
    await message.answer(
        f"⚙️ Управление\n\n"
        f"Ваша текущая роль: **{role_text}**\n\n"
        f"**Действующий** - все функции + уведомления\n"
        f"**Наблюдающий** - все функции, но без уведомлений",
        reply_markup=kb,
        parse_mode="Markdown"
    )

@private_router.callback_query(F.data == "change_role")
async def change_role_callback(callback_query: CallbackQuery):
    await callback_query.answer()
    
    if not is_bot_admin(callback_query.from_user.id):
        await callback_query.message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    
    current_role = await db.get_admin_role(callback_query.from_user.id)
    new_role = 'observer' if current_role == 'active' else 'active'
    role_name = "Наблюдающий" if new_role == 'observer' else "Действующий"
    
    success = await db.set_admin_role(callback_query.from_user.id, new_role)
    
    if success:
        await callback_query.message.edit_text(
            f"✅ Роль изменена на: **{role_name}**\n\n"
            f"{'🔔 Вы будете получать уведомления' if new_role == 'active' else '🔕 Уведомления отключены'}",
            parse_mode="Markdown"
        )
    else:
        await callback_query.message.edit_text("❌ Ошибка при изменении роли.")

@private_router.callback_query(F.data == "list_admins")
async def list_admins_callback(callback_query: CallbackQuery):
    await callback_query.answer()
    
    if not is_bot_admin(callback_query.from_user.id):
        await callback_query.message.answer("❌ Только администраторы группы могут использовать эту команду.")
        return
    
    # Получаем всех админов группы
    try:
        admins = await bot.get_chat_administrators(GROUP_CHAT_ID)
        admin_roles = await db.get_all_admin_roles()
        
        msg = "👥 Список админов и их роли:\n\n"
        for admin in admins:
            if admin.status in ("creator", "administrator"):
                admin_id = admin.user.id
                username = admin.user.username or f"ID: {admin_id}"
                role = admin_roles.get(admin_id, 'active')
                role_text = "Действующий" if role == 'active' else "Наблюдающий"
                emoji = "🔔" if role == 'active' else "🔕"
                msg += f"{emoji} {username}: {role_text}\n"
        
        await callback_query.message.edit_text(msg)
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при получении списка админов: {e}")

@private_router.callback_query(F.data == "manage_topics")
async def manage_topics_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    # Получаем текущие настройки топиков
    topics = await db.get_all_voting_topics()
    
    keyboard = [
        [InlineKeyboardButton(text="📚 Голосование по жанрам", callback_data="topic_genre")],
        [InlineKeyboardButton(text="📖 Голосование по книгам", callback_data="topic_book")],
        [InlineKeyboardButton(text="🔄 Дополнительное голосование (ничья)", callback_data="topic_tie_breaker")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    
    msg = "📌 Настройка топиков для голосований\n\n"
    msg += "Текущие настройки:\n"
    msg += f"• Жанры: {topics.get('genre', 'не установлен')}\n"
    msg += f"• Книги: {topics.get('book', 'не установлен')}\n"
    msg += f"• Ничья: {topics.get('tie_breaker', 'не установлен')}\n\n"
    msg += "Выберите тип голосования для настройки:"
    
    await callback_query.message.edit_text(msg, reply_markup=kb)
    await state.set_state(TopicSettings.choosing_type)

@private_router.callback_query(TopicSettings.choosing_type, F.data.startswith("topic_"))
async def topic_type_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    voting_type = callback_query.data.replace("topic_", "")
    await state.update_data(voting_type=voting_type)
    
    type_names = {
        'genre': 'Голосование по жанрам',
        'book': 'Голосование по книгам',
        'tie_breaker': 'Дополнительное голосование (ничья)'
    }
    
    current_topic = await db.get_voting_topic(voting_type)
    
    await callback_query.message.edit_text(
        f"Настройка топика для: **{type_names.get(voting_type, voting_type)}**\n\n"
        f"Текущий топик: {current_topic if current_topic else 'не установлен'}\n\n"
        f"Введите ID топика (число) или отправьте '0' для удаления настройки:"
    )
    await state.set_state(TopicSettings.entering_topic_id)

@private_router.message(TopicSettings.entering_topic_id)
async def topic_id_entered(message: Message, state: FSMContext):
    try:
        topic_id = int(message.text)
        data = await state.get_data()
        voting_type = data.get('voting_type')
        
        if topic_id == 0:
            # Удаляем настройку
            await db.set_voting_topic(voting_type, None)
            await message.answer(f"✅ Настройка топика для '{voting_type}' удалена.")
        else:
            # Устанавливаем топик
            await db.set_voting_topic(voting_type, topic_id)
            await message.answer(f"✅ Топик {topic_id} установлен для '{voting_type}'.")
        
        await state.clear()
    except ValueError:
        await message.answer("❌ Пожалуйста, введите число (ID топика) или '0' для отмены.")

# --- Объявление книги месяца ---
@private_router.message(F.text.in_(["📢 Объявление", "Объявление книги месяца"]))
async def announce_book_start(message: Message, state: FSMContext):
    if not is_bot_admin(message.from_user.id):
        await message.answer("❌ Только админы могут использовать эту команду.")
        return
    
    # Получаем последнее завершенное голосование
    all_votings = await db.load_book_month()
    finished = [v for v in all_votings if v.get('voting_finished', '').lower() == 'да']
    if not finished:
        await message.answer("Нет завершенных голосований.")
        return
    
    # Берем последнее завершенное голосование (сортируем по году и месяцу)
    finished.sort(key=lambda x: (x.get('year', 0), x.get('month', 0)), reverse=True)
    voting_data = finished[0]
    
    year = voting_data.get('year', '')
    month = voting_data.get('month', '')
    author = voting_data.get('author', 'Не указан')
    title = voting_data.get('title', 'Не указано')
    
    # Получаем описание из списка книг
    book = await db.get_book(author, title)
    if book:
        description = book.get('description', 'Нет описания') or 'Нет описания'
    else:
        description = 'Нет описания'
    
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    month_name = month_names[month] if 1 <= month <= 12 else str(month)
    
    preview = (
        f"📚 Книга месяца ({month_name} {year})\n\n"
        f"Автор: {author}\n"
        f"Название: {title}\n"
        f"Краткое описание: {description[:200] if description else 'Нет описания'}...\n\n"
        f"Это правильное голосование?"
    )
    
    await state.update_data(announce_data={
        'year': year,
        'month': month,
        'author': author,
        'title': title,
        'description': description
    })
    
    keyboard = [
        [InlineKeyboardButton(text="✅ Да, отправить", callback_data="announce_yes")],
        [InlineKeyboardButton(text="❌ Нет", callback_data="announce_no")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await message.answer(preview, reply_markup=kb)
    await state.set_state(AnnounceBook.confirm)

@private_router.callback_query(AnnounceBook.confirm, F.data.startswith("announce_"))
async def announce_confirm_callback(callback_query: CallbackQuery, state: FSMContext):
    await callback_query.answer()
    
    if callback_query.data == "announce_no":
        await callback_query.message.edit_text("Объявление отменено.")
        await state.clear()
        return
    
    data = await state.get_data()
    announce_data = data.get('announce_data', {})
    year = announce_data.get('year', '')
    month = announce_data.get('month', '')
    author = announce_data.get('author', '')
    title = announce_data.get('title', '')
    description = announce_data.get('description', '')
    
    month_names = ['', 'Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
                   'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь']
    month_name = month_names[month] if 1 <= month <= 12 else str(month)
    
    msg = (
        f"📚 Книга месяца ({month_name} {year})\n\n"
        f"Автор: {author}\n"
        f"Название: {title}\n\n"
        f"{description if description else 'Нет описания'}"
    )
    
    try:
        await bot.send_message(GROUP_CHAT_ID, msg)
        await callback_query.message.edit_text("✅ Объявление отправлено в группу!")
    except Exception as e:
        await callback_query.message.edit_text(f"❌ Ошибка при отправке объявления: {e}")
    
    await state.clear()

# --- Игнорировать сообщения в группе ---
@dp.message(F.chat.type.in_(["group", "supergroup"]))
async def ignore_group_messages(message: Message):
    return  # Ничего не делаем

# --- Проверка форума при инициализации ---
async def check_forum_topics():
    """Проверка, является ли группа форумом, и уведомление админов о необходимости настройки топиков"""
    try:
        # Получаем информацию о чате
        chat = await bot.get_chat(GROUP_CHAT_ID)
        
        # Проверяем, является ли группа форумом (есть ли топики)
        is_forum = getattr(chat, 'is_forum', False)
        
        if is_forum:
            # Проверяем, настроены ли топики
            topics = await db.get_all_voting_topics()
            topics_configured = any([topics.get('genre'), topics.get('book'), topics.get('tie_breaker')])
            
            if not topics_configured:
                # Отправляем уведомление активным админам
                active_admins = await db.get_active_admins()
                if active_admins:
                    msg = (
                        "⚠️ Обнаружен форум с топиками!\n\n"
                        "Для корректной работы голосований необходимо настроить топики.\n\n"
                        "Перейдите в меню: ⚙️ Управление → 📌 Настройка топиков для голосований"
                    )
                    for admin_id in active_admins:
                        try:
                            await bot.send_message(admin_id, msg)
                        except Exception as e:
                            print(f"Не удалось отправить уведомление админу {admin_id}: {e}")
    except Exception as e:
        print(f"Ошибка при проверке форума: {e}")

# --- Запуск ---
async def main():
    # Инициализация базы данных
    try:
        await db.init_db()
        print("✅ База данных инициализирована")
    except Exception as e:
        print(f"❌ Ошибка при инициализации БД: {e}")
        return
    
    await refresh_bot_admins()  # Обновить админов при старте
    
    # Проверяем форум и уведомляем админов
    await check_forum_topics()
    
    asyncio.create_task(auto_refresh_admins())  # Обновлять каждые 10 минут
    print("Бот запущен...")
    await dp.start_polling(bot)

async def auto_refresh_admins():
    while True:
        await refresh_bot_admins()
        await asyncio.sleep(600)  # Каждые 10 минут

if __name__ == "__main__":
    asyncio.run(main())
