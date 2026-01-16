"""
Модуль для работы с PostgreSQL базой данных
"""
import os
import asyncpg
from typing import List, Dict, Optional, Any
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

# Параметры подключения к БД
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "book_club")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")

# Глобальный пул соединений
_pool: Optional[asyncpg.Pool] = None


async def get_pool() -> asyncpg.Pool:
    """Получить пул соединений к БД"""
    global _pool
    if _pool is None:
        _pool = await asyncpg.create_pool(
            host=DB_HOST,
            port=DB_PORT,
            database=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
            min_size=1,
            max_size=10
        )
    return _pool


async def init_db():
    """Инициализация базы данных - создание таблиц"""
    pool = await get_pool()
    
    async with pool.acquire() as conn:
        # Таблица книг
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS books (
                id SERIAL PRIMARY KEY,
                author VARCHAR(500) NOT NULL,
                title VARCHAR(500) NOT NULL,
                country VARCHAR(100) DEFAULT '',
                genre VARCHAR(200) DEFAULT '',
                pages INTEGER DEFAULT 0,
                read BOOLEAN DEFAULT FALSE,
                reviewed BOOLEAN DEFAULT FALSE,
                description TEXT DEFAULT '',
                link TEXT DEFAULT '',
                file_id VARCHAR(500) DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(author, title)
            )
        """)
        
        # Таблица голосований по жанрам
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS genres_by_month (
                id SERIAL PRIMARY KEY,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                start_date VARCHAR(50) DEFAULT '',
                end_date VARCHAR(50) DEFAULT '',
                selected_genres TEXT DEFAULT '',
                month_genre VARCHAR(200) DEFAULT '',
                voting_finished VARCHAR(10) DEFAULT 'нет',
                poll_id VARCHAR(100) DEFAULT '',
                poll_message_id INTEGER DEFAULT NULL,
                is_tie_breaker BOOLEAN DEFAULT FALSE,
                parent_voting_id INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Добавляем новые поля, если таблица уже существует
        await conn.execute("""
            ALTER TABLE genres_by_month 
            ADD COLUMN IF NOT EXISTS poll_id VARCHAR(100) DEFAULT '';
        """)
        await conn.execute("""
            ALTER TABLE genres_by_month 
            ADD COLUMN IF NOT EXISTS poll_message_id INTEGER DEFAULT NULL;
        """)
        await conn.execute("""
            ALTER TABLE genres_by_month 
            ADD COLUMN IF NOT EXISTS is_tie_breaker BOOLEAN DEFAULT FALSE;
        """)
        await conn.execute("""
            ALTER TABLE genres_by_month 
            ADD COLUMN IF NOT EXISTS parent_voting_id INTEGER DEFAULT NULL;
        """)
        await conn.execute("""
            ALTER TABLE genres_by_month 
            ADD COLUMN IF NOT EXISTS message_thread_id INTEGER DEFAULT NULL;
        """)
        
        # Таблица книг месяца
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS book_of_month (
                id SERIAL PRIMARY KEY,
                year INTEGER NOT NULL,
                month INTEGER NOT NULL,
                start_date VARCHAR(50) DEFAULT '',
                end_date VARCHAR(50) DEFAULT '',
                author VARCHAR(500) NOT NULL,
                title VARCHAR(500) NOT NULL,
                is_month_book VARCHAR(10) DEFAULT 'нет',
                voting_finished VARCHAR(10) DEFAULT 'нет',
                poll_id VARCHAR(100) DEFAULT '',
                poll_message_id INTEGER DEFAULT NULL,
                is_tie_breaker BOOLEAN DEFAULT FALSE,
                parent_voting_id INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Добавляем новые поля, если таблица уже существует
        await conn.execute("""
            ALTER TABLE book_of_month 
            ADD COLUMN IF NOT EXISTS poll_id VARCHAR(100) DEFAULT '';
        """)
        await conn.execute("""
            ALTER TABLE book_of_month 
            ADD COLUMN IF NOT EXISTS poll_message_id INTEGER DEFAULT NULL;
        """)
        await conn.execute("""
            ALTER TABLE book_of_month 
            ADD COLUMN IF NOT EXISTS is_tie_breaker BOOLEAN DEFAULT FALSE;
        """)
        await conn.execute("""
            ALTER TABLE book_of_month 
            ADD COLUMN IF NOT EXISTS parent_voting_id INTEGER DEFAULT NULL;
        """)
        await conn.execute("""
            ALTER TABLE book_of_month 
            ADD COLUMN IF NOT EXISTS message_thread_id INTEGER DEFAULT NULL;
        """)
        
        # Таблица ролей админов
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS admin_roles (
                id SERIAL PRIMARY KEY,
                admin_id INTEGER NOT NULL UNIQUE,
                role VARCHAR(20) DEFAULT 'active',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Таблица настроек топиков для голосований
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS voting_topics (
                id SERIAL PRIMARY KEY,
                voting_type VARCHAR(50) NOT NULL UNIQUE,
                topic_id INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Таблица голосований по обсуждению
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS discussion_votings (
                id SERIAL PRIMARY KEY,
                title VARCHAR(500) DEFAULT '',
                book_year INTEGER DEFAULT NULL,
                book_month INTEGER DEFAULT NULL,
                book_author VARCHAR(500) DEFAULT '',
                book_title VARCHAR(500) DEFAULT '',
                start_date VARCHAR(50) DEFAULT '',
                end_date VARCHAR(50) DEFAULT '',
                selected_options TEXT DEFAULT '',
                selected_option VARCHAR(200) DEFAULT '',
                voting_finished VARCHAR(10) DEFAULT 'нет',
                poll_id VARCHAR(100) DEFAULT '',
                poll_message_id INTEGER DEFAULT NULL,
                is_tie_breaker BOOLEAN DEFAULT FALSE,
                parent_voting_id INTEGER DEFAULT NULL,
                message_thread_id INTEGER DEFAULT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Добавляем поля для книги, если их нет
        await conn.execute("""
            ALTER TABLE discussion_votings 
            ADD COLUMN IF NOT EXISTS book_year INTEGER DEFAULT NULL,
            ADD COLUMN IF NOT EXISTS book_month INTEGER DEFAULT NULL,
            ADD COLUMN IF NOT EXISTS book_author VARCHAR(500) DEFAULT '',
            ADD COLUMN IF NOT EXISTS book_title VARCHAR(500) DEFAULT ''
        """)
        
        # Создаем индексы для ускорения поиска
        await conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_books_author_title ON books(author, title);
            CREATE INDEX IF NOT EXISTS idx_books_read ON books(read);
            CREATE INDEX IF NOT EXISTS idx_books_reviewed ON books(reviewed);
            CREATE INDEX IF NOT EXISTS idx_genres_year_month ON genres_by_month(year, month);
            CREATE INDEX IF NOT EXISTS idx_book_month_year_month ON book_of_month(year, month);
            CREATE INDEX IF NOT EXISTS idx_admin_roles_admin_id ON admin_roles(admin_id);
            CREATE INDEX IF NOT EXISTS idx_admin_roles_role ON admin_roles(role);
            CREATE INDEX IF NOT EXISTS idx_discussion_votings_finished ON discussion_votings(voting_finished);
        """)


# ========== Функции для работы с книгами ==========

async def load_books() -> List[Dict[str, Any]]:
    """Загрузить все книги из БД"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            ORDER BY id
        """)
        return [dict(row) for row in rows]


async def get_book(author: str, title: str) -> Optional[Dict[str, Any]]:
    """Получить книгу по автору и названию"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE LOWER(TRIM(author)) = LOWER(TRIM($1))
              AND LOWER(TRIM(title)) = LOWER(TRIM($2))
        """, author, title)
        return dict(row) if row else None


async def get_book_by_id(book_id: int) -> Optional[Dict[str, Any]]:
    """Получить книгу по ID"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE id = $1
        """, book_id)
        return dict(row) if row else None


async def book_exists(author: str, title: str) -> bool:
    """Проверить существование книги"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        exists = await conn.fetchval("""
            SELECT EXISTS(
                SELECT 1 FROM books
                WHERE LOWER(TRIM(author)) = LOWER(TRIM($1))
                  AND LOWER(TRIM(title)) = LOWER(TRIM($2))
            )
        """, author, title)
        return exists


async def add_book(author: str, title: str) -> bool:
    """Добавить новую книгу"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        try:
            await conn.execute("""
                INSERT INTO books (author, title, country, genre, pages, read, reviewed, 
                                 description, link, file_id)
                VALUES ($1, $2, '', '', 0, FALSE, FALSE, '', '', '')
            """, author, title)
            return True
        except asyncpg.UniqueViolationError:
            return False


async def update_book(author: str, title: str, **kwargs) -> bool:
    """Обновить данные книги"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        # Формируем SET часть запроса динамически
        updates = []
        values = []
        param_num = 1
        
        for key, value in kwargs.items():
            if key in ['country', 'genre', 'pages', 'description', 'link', 'file_id', 'read', 'reviewed']:
                updates.append(f"{key} = ${param_num}")
                values.append(value)
                param_num += 1
        
        if not updates:
            return False
        
        updates.append(f"updated_at = CURRENT_TIMESTAMP")
        values.extend([author, title])
        
        query = f"""
            UPDATE books
            SET {', '.join(updates)}
            WHERE LOWER(TRIM(author)) = LOWER(TRIM(${param_num}))
              AND LOWER(TRIM(title)) = LOWER(TRIM(${param_num + 1}))
        """
        
        result = await conn.execute(query, *values)
        return result.split()[-1] != '0'  # Проверяем, что была обновлена хотя бы одна строка


async def get_books_to_read() -> List[Dict[str, Any]]:
    """Получить список книг для чтения (не прочитанные, но с ревью)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE read = FALSE AND reviewed = TRUE
            ORDER BY id
        """)
        return [dict(row) for row in rows]


async def get_read_books() -> List[Dict[str, Any]]:
    """Получить список прочитанных книг"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE read = TRUE
            ORDER BY id
        """)
        return [dict(row) for row in rows]


async def get_pending_review_books() -> List[Dict[str, Any]]:
    """Получить список книг, ожидающих ревью"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE reviewed = FALSE
            ORDER BY id
        """)
        return [dict(row) for row in rows]


async def get_books_for_voting(genres: Optional[List[str]] = None, 
                                country: Optional[str] = None) -> List[Dict[str, Any]]:
    """Получить книги для голосования (не прочитанные, с ревью, опционально по жанрам)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        query = """
            SELECT author, title, country, genre, pages, read, reviewed, 
                   description, link, file_id
            FROM books
            WHERE read = FALSE AND reviewed = TRUE
        """
        params = []
        
        if genres:
            placeholders = ','.join([f"${i+1}" for i in range(len(genres))])
            query += f" AND LOWER(genre) IN ({placeholders})"
            params.extend([g.lower() for g in genres])
        
        if country:
            query += f" AND LOWER(country) = ${len(params) + 1}"
            params.append(country.lower())
        
        query += " ORDER BY id"
        
        rows = await conn.fetch(query, *params)
        return [dict(row) for row in rows]


# ========== Функции для работы с голосованиями по жанрам ==========

async def load_genres() -> List[Dict[str, Any]]:
    """Загрузить все записи о голосованиях по жанрам"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT year, month, start_date, end_date, selected_genres, 
                   month_genre, voting_finished
            FROM genres_by_month
            ORDER BY year DESC, month DESC
        """)
        return [dict(row) for row in rows]


async def add_genre_voting(year: int, month: int, start_date: str, end_date: str,
                           selected_genres: str, poll_id: str = '', 
                           poll_message_id: int = None, is_tie_breaker: bool = False,
                           parent_voting_id: int = None, message_thread_id: int = None) -> int:
    """Добавить новое голосование по жанрам"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO genres_by_month (year, month, start_date, end_date, 
                                       selected_genres, month_genre, voting_finished,
                                       poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)
            VALUES ($1, $2, $3, $4, $5, '', 'нет', $6, $7, $8, $9, $10)
            RETURNING id
        """, year, month, start_date, end_date, selected_genres, 
            poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)
        return row['id']


async def update_genre_voting(year: int, month: int, month_genre: str = None,
                             voting_finished: str = None, poll_id: str = None,
                             poll_message_id: int = None, message_thread_id: int = None) -> bool:
    """Обновить голосование по жанрам"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        updates = []
        params = []
        param_num = 1
        
        if month_genre is not None:
            updates.append(f"month_genre = ${param_num}")
            params.append(month_genre)
            param_num += 1
        
        if voting_finished is not None:
            updates.append(f"voting_finished = ${param_num}")
            params.append(voting_finished)
            param_num += 1
        
        if poll_id is not None:
            updates.append(f"poll_id = ${param_num}")
            params.append(poll_id)
            param_num += 1
        
        if poll_message_id is not None:
            updates.append(f"poll_message_id = ${param_num}")
            params.append(poll_message_id)
            param_num += 1
        
        if not updates:
            return False
        
        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.extend([year, month])
        
        # Используем подзапрос для получения id записи, если нужно обновить последнюю
        # Или просто обновляем все записи с указанным year и month
        query = f"""
            UPDATE genres_by_month
            SET {', '.join(updates)}
            WHERE year = ${param_num} AND month = ${param_num + 1}
        """
        
        result = await conn.execute(query, *params)
        return result.split()[-1] != '0'


async def get_genre_voting(year: int, month: int, is_tie_breaker: bool = False) -> Optional[Dict[str, Any]]:
    """Получить голосование по жанрам за конкретный месяц"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        if is_tie_breaker:
            row = await conn.fetchrow("""
                SELECT id, year, month, start_date, end_date, selected_genres, 
                       month_genre, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id
                FROM genres_by_month
                WHERE year = $1 AND month = $2 AND is_tie_breaker = TRUE
                ORDER BY id DESC
                LIMIT 1
            """, year, month)
        else:
            row = await conn.fetchrow("""
                SELECT id, year, month, start_date, end_date, selected_genres, 
                       month_genre, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id
                FROM genres_by_month
                WHERE year = $1 AND month = $2 AND is_tie_breaker = FALSE
                ORDER BY id DESC
                LIMIT 1
            """, year, month)
        return dict(row) if row else None


async def get_genre_voting_by_poll_id(poll_id: str) -> Optional[Dict[str, Any]]:
    """Получить голосование по жанрам по poll_id"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, year, month, start_date, end_date, selected_genres, 
                   month_genre, voting_finished, poll_id, poll_message_id,
                   is_tie_breaker, parent_voting_id, message_thread_id
            FROM genres_by_month
            WHERE poll_id = $1
            ORDER BY id DESC
            LIMIT 1
        """, poll_id)
        return dict(row) if row else None


async def get_active_genre_votings() -> List[Dict[str, Any]]:
    """Получить активные (не завершенные) голосования по жанрам"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        # Используем DISTINCT ON чтобы убрать дубликаты для одного месяца
        rows = await conn.fetch("""
            SELECT DISTINCT ON (year, month, is_tie_breaker)
                   year, month, start_date, end_date, selected_genres, 
                   month_genre, voting_finished, is_tie_breaker, created_at,
                   poll_id, poll_message_id, message_thread_id
            FROM genres_by_month
            WHERE LOWER(voting_finished) = 'нет'
            ORDER BY year DESC, month DESC, is_tie_breaker, id DESC
        """)
        return [dict(row) for row in rows]


# ========== Функции для работы с книгами месяца ==========

async def load_book_month() -> List[Dict[str, Any]]:
    """Загрузить все записи о книгах месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT year, month, start_date, end_date, author, title, 
                   is_month_book, voting_finished
            FROM book_of_month
            ORDER BY year DESC, month DESC
        """)
        return [dict(row) for row in rows]


async def add_book_month_voting(year: int, month: int, start_date: str, end_date: str,
                                books: List[Dict[str, str]], poll_id: str = '',
                                poll_message_id: int = None, is_tie_breaker: bool = False,
                                parent_voting_id: int = None, message_thread_id: int = None) -> None:
    """Добавить книги в голосование месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        async with conn.transaction():
            for book in books:
                await conn.execute("""
                    INSERT INTO book_of_month (year, month, start_date, end_date, 
                                             author, title, is_month_book, voting_finished,
                                             poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)
                    VALUES ($1, $2, $3, $4, $5, $6, 'нет', 'нет', $7, $8, $9, $10, $11)
                """, year, month, start_date, end_date, 
                    book.get('author', ''), book.get('title', ''),
                    poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)


async def update_book_month_voting(year: int, month: int, author: str, title: str,
                                  is_month_book: str = None, voting_finished: str = None,
                                  poll_id: str = None, poll_message_id: int = None) -> bool:
    """Обновить голосование по книге месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        updates = []
        params = []
        param_num = 1
        
        if is_month_book is not None:
            updates.append(f"is_month_book = ${param_num}")
            params.append(is_month_book)
            param_num += 1
        
        if voting_finished is not None:
            updates.append(f"voting_finished = ${param_num}")
            params.append(voting_finished)
            param_num += 1
        
        if poll_id is not None:
            updates.append(f"poll_id = ${param_num}")
            params.append(poll_id)
            param_num += 1
        
        if poll_message_id is not None:
            updates.append(f"poll_message_id = ${param_num}")
            params.append(poll_message_id)
            param_num += 1
        
        if not updates:
            return False
        
        updates.append("updated_at = CURRENT_TIMESTAMP")
        params.extend([year, month, author, title])
        
        query = f"""
            UPDATE book_of_month
            SET {', '.join(updates)}
            WHERE year = ${param_num} 
              AND month = ${param_num + 1}
              AND LOWER(TRIM(author)) = LOWER(TRIM(${param_num + 2}))
              AND LOWER(TRIM(title)) = LOWER(TRIM(${param_num + 3}))
        """
        
        result = await conn.execute(query, *params)
        return result.split()[-1] != '0'


async def update_book_month_voting_poll_id(year: int, month: int, poll_id: str,
                                           poll_message_id: int, is_tie_breaker: bool = False,
                                           message_thread_id: int = None) -> bool:
    """Обновить poll_id для всех книг в голосовании месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        if message_thread_id is not None:
            result = await conn.execute("""
                UPDATE book_of_month
                SET poll_id = $1, poll_message_id = $2, is_tie_breaker = $3, 
                    message_thread_id = $4, updated_at = CURRENT_TIMESTAMP
                WHERE year = $5 AND month = $6 AND is_tie_breaker = $3
            """, poll_id, poll_message_id, is_tie_breaker, message_thread_id, year, month)
        else:
            result = await conn.execute("""
                UPDATE book_of_month
                SET poll_id = $1, poll_message_id = $2, is_tie_breaker = $3, updated_at = CURRENT_TIMESTAMP
                WHERE year = $4 AND month = $5 AND is_tie_breaker = $3
            """, poll_id, poll_message_id, is_tie_breaker, year, month)
        return result.split()[-1] != '0'


async def get_book_month_voting(year: int, month: int, is_tie_breaker: bool = False) -> List[Dict[str, Any]]:
    """Получить книги из голосования месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, year, month, start_date, end_date, author, title, 
                   is_month_book, voting_finished, poll_id, poll_message_id,
                   is_tie_breaker, parent_voting_id, message_thread_id
            FROM book_of_month
            WHERE year = $1 AND month = $2 AND is_tie_breaker = $3
            ORDER BY id
        """, year, month, is_tie_breaker)
        return [dict(row) for row in rows]


async def get_book_month_voting_by_poll_id(poll_id: str) -> Optional[List[Dict[str, Any]]]:
    """Получить книги из голосования месяца по poll_id"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, year, month, start_date, end_date, author, title, 
                   is_month_book, voting_finished, poll_id, poll_message_id,
                   is_tie_breaker, parent_voting_id, message_thread_id
            FROM book_of_month
            WHERE poll_id = $1
            ORDER BY id
        """, poll_id)
        return [dict(row) for row in rows] if rows else None


async def get_active_book_month_votings() -> List[Dict[str, Any]]:
    """Получить активные (не завершенные) голосования по книгам месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        # Получаем уникальные комбинации year, month, is_tie_breaker
        # и берем poll_id и poll_message_id из первой записи каждой группы
        rows = await conn.fetch("""
            SELECT DISTINCT ON (year, month, is_tie_breaker)
                   year, month, is_tie_breaker, poll_id, poll_message_id, created_at, message_thread_id
            FROM book_of_month
            WHERE LOWER(voting_finished) = 'нет'
            ORDER BY year DESC, month DESC, is_tie_breaker, id DESC
        """)
        return [dict(row) for row in rows]


async def get_month_book(year: int, month: int) -> Optional[Dict[str, Any]]:
    """Получить книгу месяца (победителя голосования)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT year, month, start_date, end_date, author, title, 
                   is_month_book, voting_finished
            FROM book_of_month
            WHERE year = $1 
              AND month = $2
              AND LOWER(is_month_book) = 'да'
            LIMIT 1
        """, year, month)
        return dict(row) if row else None


async def close_pool():
    """Закрыть пул соединений"""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None


# ========== Функции для работы с ролями админов ==========

async def get_admin_role(admin_id: int) -> str:
    """Получить роль админа (active или observer). По умолчанию active"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT role FROM admin_roles WHERE admin_id = $1
        """, admin_id)
        if row:
            return row['role']
        # Если роли нет, создаем с ролью active
        await conn.execute("""
            INSERT INTO admin_roles (admin_id, role)
            VALUES ($1, 'active')
            ON CONFLICT (admin_id) DO NOTHING
        """, admin_id)
        return 'active'


async def set_admin_role(admin_id: int, role: str) -> bool:
    """Установить роль админа (active или observer)"""
    if role not in ('active', 'observer'):
        return False
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO admin_roles (admin_id, role)
            VALUES ($1, $2)
            ON CONFLICT (admin_id) 
            DO UPDATE SET role = $2, updated_at = CURRENT_TIMESTAMP
        """, admin_id, role)
        return True


async def get_active_admins() -> List[int]:
    """Получить список ID действующих админов (role = 'active')"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT admin_id FROM admin_roles WHERE role = 'active'
        """)
        return [row['admin_id'] for row in rows]


async def get_all_admin_roles() -> Dict[int, str]:
    """Получить все роли админов"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT admin_id, role FROM admin_roles
        """)
        return {row['admin_id']: row['role'] for row in rows}


# ========== Функции для работы с настройками топиков ==========

async def get_voting_topic(voting_type: str) -> Optional[int]:
    """Получить topic_id для типа голосования (genre, book, tie_breaker)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT topic_id FROM voting_topics WHERE voting_type = $1
        """, voting_type)
        return row['topic_id'] if row and row['topic_id'] else None


async def set_voting_topic(voting_type: str, topic_id: Optional[int]) -> bool:
    """Установить topic_id для типа голосования"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO voting_topics (voting_type, topic_id)
            VALUES ($1, $2)
            ON CONFLICT (voting_type) 
            DO UPDATE SET topic_id = $2, updated_at = CURRENT_TIMESTAMP
        """, voting_type, topic_id)
        return True


async def get_all_voting_topics() -> Dict[str, Optional[int]]:
    """Получить все настройки топиков"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT voting_type, topic_id FROM voting_topics
        """)
        return {row['voting_type']: row['topic_id'] for row in rows}


# ========== Функции для удаления голосований ==========

async def delete_genre_voting(year: int, month: int, is_tie_breaker: bool = False) -> bool:
    """Удалить голосование по жанрам"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute("""
            DELETE FROM genres_by_month
            WHERE year = $1 AND month = $2 AND is_tie_breaker = $3
        """, year, month, is_tie_breaker)
        return result.split()[-1] != '0'

async def delete_book_month_voting(year: int, month: int, is_tie_breaker: bool = False) -> bool:
    """Удалить голосование по книгам месяца"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute("""
            DELETE FROM book_of_month
            WHERE year = $1 AND month = $2 AND is_tie_breaker = $3
        """, year, month, is_tie_breaker)
        return result.split()[-1] != '0'

async def delete_discussion_voting(voting_id: int) -> bool:
    """Удалить голосование по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        result = await conn.execute("""
            DELETE FROM discussion_votings
            WHERE id = $1
        """, voting_id)
        return result.split()[-1] != '0'

async def get_all_genre_votings(year: int = None, month: int = None) -> List[Dict[str, Any]]:
    """Получить все голосования по жанрам (опционально с фильтром по году/месяцу)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        if year and month:
            rows = await conn.fetch("""
                SELECT id, year, month, start_date, end_date, selected_genres, 
                       month_genre, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM genres_by_month
                WHERE year = $1 AND month = $2
                ORDER BY created_at DESC
            """, year, month)
        elif year:
            rows = await conn.fetch("""
                SELECT id, year, month, start_date, end_date, selected_genres, 
                       month_genre, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM genres_by_month
                WHERE year = $1
                ORDER BY year DESC, month DESC, created_at DESC
            """, year)
        else:
            rows = await conn.fetch("""
                SELECT id, year, month, start_date, end_date, selected_genres, 
                       month_genre, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM genres_by_month
                ORDER BY year DESC, month DESC, created_at DESC
            """)
        return [dict(row) for row in rows]

async def get_all_book_month_votings(year: int = None, month: int = None) -> List[Dict[str, Any]]:
    """Получить все голосования по книгам (опционально с фильтром по году/месяцу)"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        if year and month:
            rows = await conn.fetch("""
                SELECT DISTINCT ON (year, month, is_tie_breaker)
                       year, month, start_date, end_date, 
                       voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM book_of_month
                WHERE year = $1 AND month = $2
                ORDER BY year DESC, month DESC, is_tie_breaker, created_at DESC
            """, year, month)
        elif year:
            rows = await conn.fetch("""
                SELECT DISTINCT ON (year, month, is_tie_breaker)
                       year, month, start_date, end_date, 
                       voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM book_of_month
                WHERE year = $1
                ORDER BY year DESC, month DESC, is_tie_breaker, created_at DESC
            """, year)
        else:
            rows = await conn.fetch("""
                SELECT DISTINCT ON (year, month, is_tie_breaker)
                       year, month, start_date, end_date, 
                       voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id, created_at
                FROM book_of_month
                ORDER BY year DESC, month DESC, is_tie_breaker, created_at DESC
            """)
        return [dict(row) for row in rows]


# ========== Функции для работы с голосованиями по обсуждению ==========

async def add_discussion_voting(title: str, start_date: str, end_date: str,
                                selected_options: str, poll_id: str = '',
                                poll_message_id: int = None, is_tie_breaker: bool = False,
                                parent_voting_id: int = None, message_thread_id: int = None,
                                book_year: int = None, book_month: int = None,
                                book_author: str = '', book_title: str = '') -> int:
    """Добавить новое голосование по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            INSERT INTO discussion_votings (title, book_year, book_month, book_author, book_title,
                                          start_date, end_date, selected_options, selected_option, voting_finished,
                                          poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, '', 'нет', $9, $10, $11, $12, $13)
            RETURNING id
        """, title, book_year, book_month, book_author, book_title, start_date, end_date, selected_options,
            poll_id, poll_message_id, is_tie_breaker, parent_voting_id, message_thread_id)
        return row['id']


async def update_discussion_voting(voting_id: int = None, title: str = None,
                                   selected_option: str = None, voting_finished: str = None,
                                   poll_id: str = None, poll_message_id: int = None,
                                   message_thread_id: int = None) -> bool:
    """Обновить голосование по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        updates = []
        params = []
        param_num = 1
        
        if title is not None:
            updates.append(f"title = ${param_num}")
            params.append(title)
            param_num += 1
        
        if selected_option is not None:
            updates.append(f"selected_option = ${param_num}")
            params.append(selected_option)
            param_num += 1
        
        if voting_finished is not None:
            updates.append(f"voting_finished = ${param_num}")
            params.append(voting_finished)
            param_num += 1
        
        if poll_id is not None:
            updates.append(f"poll_id = ${param_num}")
            params.append(poll_id)
            param_num += 1
        
        if poll_message_id is not None:
            updates.append(f"poll_message_id = ${param_num}")
            params.append(poll_message_id)
            param_num += 1
        
        if message_thread_id is not None:
            updates.append(f"message_thread_id = ${param_num}")
            params.append(message_thread_id)
            param_num += 1
        
        if not updates:
            return False
        
        updates.append("updated_at = CURRENT_TIMESTAMP")
        
        if voting_id:
            params.append(voting_id)
            query = f"""
                UPDATE discussion_votings
                SET {', '.join(updates)}
                WHERE id = ${param_num}
            """
        else:
            # Обновляем последнее активное голосование
            query = f"""
                UPDATE discussion_votings
                SET {', '.join(updates)}
                WHERE id = (SELECT id FROM discussion_votings 
                           WHERE voting_finished = 'нет' 
                           ORDER BY id DESC LIMIT 1)
            """
        
        result = await conn.execute(query, *params)
        return result.split()[-1] != '0'


async def get_discussion_voting(voting_id: int = None, is_tie_breaker: bool = False) -> Optional[Dict[str, Any]]:
    """Получить голосование по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        if voting_id:
            row = await conn.fetchrow("""
                SELECT id, title, start_date, end_date, selected_options, 
                       selected_option, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id
                FROM discussion_votings
                WHERE id = $1
            """, voting_id)
        else:
            row = await conn.fetchrow("""
                SELECT id, title, start_date, end_date, selected_options, 
                       selected_option, voting_finished, poll_id, poll_message_id,
                       is_tie_breaker, parent_voting_id, message_thread_id
                FROM discussion_votings
                WHERE is_tie_breaker = $1 AND voting_finished = 'нет'
                ORDER BY id DESC
                LIMIT 1
            """, is_tie_breaker)
        return dict(row) if row else None


async def get_discussion_voting_by_poll_id(poll_id: str) -> Optional[Dict[str, Any]]:
    """Получить голосование по обсуждению по poll_id"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT id, title, start_date, end_date, selected_options, 
                   selected_option, voting_finished, poll_id, poll_message_id,
                   is_tie_breaker, parent_voting_id, message_thread_id
            FROM discussion_votings
            WHERE poll_id = $1
            ORDER BY id DESC
            LIMIT 1
        """, poll_id)
        return dict(row) if row else None


async def get_active_discussion_votings() -> List[Dict[str, Any]]:
    """Получить активные (не завершенные) голосования по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT DISTINCT ON (is_tie_breaker)
                   id, title, start_date, end_date, selected_options, 
                   selected_option, voting_finished, is_tie_breaker, created_at,
                   poll_id, poll_message_id, message_thread_id
            FROM discussion_votings
            WHERE LOWER(voting_finished) = 'нет'
            ORDER BY is_tie_breaker, id DESC
        """)
        return [dict(row) for row in rows]

async def get_all_discussion_votings() -> List[Dict[str, Any]]:
    """Получить все голосования по обсуждению"""
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT id, title, start_date, end_date, selected_options, 
                   selected_option, voting_finished, is_tie_breaker, created_at,
                   poll_id, poll_message_id, message_thread_id
            FROM discussion_votings
            ORDER BY created_at DESC
        """)
        return [dict(row) for row in rows]
