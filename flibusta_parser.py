import aiohttp
from bs4 import BeautifulSoup
import asyncio
from fake_useragent import UserAgent

ua = UserAgent()

# Основной домен (можно заменить при блокировке)
FLIBUSTA_HOST = "http://flibusta.is"  # Используй актуальное зеркало!

async def search_flibusta_books(author: str, title: str):
    query = f"{author} {title}"
    search_url = f"{FLIBUSTA_HOST}/booksearch?ask={query}"

    headers = {"User-Agent": ua.random}
    async with aiohttp.ClientSession(headers=headers) as session:
        try:
            async with session.get(search_url, timeout=10) as resp:
                if resp.status != 200:
                    return None
                text = await resp.text()
                soup = BeautifulSoup(text, "lxml")

            # Ищем первую книгу в результатах
            book_link = soup.find("a", string=lambda x: x and title.lower() in x.lower() if x else False)
            if not book_link:
                book_link = soup.find("a", href=lambda x: x and "/b/" in x)

            if not book_link:
                return None

            book_url = FLIBUSTA_HOST + book_link["href"]

            # Парсим страницу книги
            async with session.get(book_url, timeout=10) as resp:
                if resp.status != 200:
                    return None
                text = await resp.text()
                soup = BeautifulSoup(text, "lxml")

            # Жанр
            genre_tag = soup.find("a", href=lambda x: x and "/g/" in x)
            genre = genre_tag.text.strip() if genre_tag else "Разное"

            # Описание
            desc_tag = soup.find("div", {"class": "span9"})
            description = "Нет описания"
            if desc_tag:
                text = desc_tag.get_text("\n", strip=True)
                lines = [line for line in text.split("\n") if line.strip()]
                description = lines[0][:500] + "..." if lines else "Нет описания."

            # Страницы — часто нет
            pages = 0

            return {
                "genre": genre,
                "pages": pages,
                "description": description,
                "link": book_url
            }
        except Exception as e:
            print("Ошибка при поиске на Флибусте:", e)
            return None
