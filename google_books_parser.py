"""Парсер для Google Books"""
import aiohttp
from bs4 import BeautifulSoup
import re
from typing import Optional, Dict, Any

async def parse_google_books_page(session: aiohttp.ClientSession, book_url: str) -> Optional[Dict[str, Any]]:
    """Парсинг страницы книги на Google Books"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
        "Referer": "https://www.google.ru/"
    }
    
    try:
        async with session.get(book_url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                print(f"Ошибка парсинга Google Books: статус {resp.status}")
                return None
            
            text = await resp.text()
            soup = BeautifulSoup(text, "html.parser")
            
            # Название
            title = "Не указано"
            title_tag = soup.find("h1") or soup.find("span", {"itemprop": "name"})
            if title_tag:
                title = title_tag.get_text(strip=True)
            
            # Автор
            author = "Не указан"
            authors = soup.find_all(attrs={"itemprop": "author"})
            if authors:
                author_names = [a.get_text(strip=True) for a in authors if a.get_text(strip=True)]
                if author_names:
                    author = ", ".join(author_names)
            
            # Жанр
            genre = "Не указан"
            categories = soup.find_all(attrs={"itemprop": "genre"})
            if categories:
                genres = [c.get_text(strip=True) for c in categories if c.get_text(strip=True)]
                if genres:
                    genre = genres[0]  # Берем первый жанр
            
            # Страницы
            pages = 0
            pages_text = soup.find(string=re.compile(r"страниц|pages", re.I))
            if pages_text:
                parent = pages_text.parent
                text_pages = parent.get_text()
                pages_match = re.search(r'(\d+)\s*(?:страниц|pages)', text_pages, re.I)
                if pages_match:
                    try:
                        pages = int(pages_match.group(1))
                    except ValueError:
                        pages = 0
            
            # Описание
            description = "Нет описания."
            desc_tag = soup.find(attrs={"itemprop": "description"})
            if desc_tag:
                desc_text = desc_tag.get_text(strip=True)
                if desc_text:
                    description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text
            else:
                # Fallback: ищем в div с классом содержащим "description"
                desc_divs = soup.find_all("div", class_=lambda x: x and "description" in str(x).lower() if x else False)
                for div in desc_divs:
                    desc_text = div.get_text(strip=True)
                    if len(desc_text) > 100:
                        description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text
                        break
            
            return {
                "title": title,
                "author": author,
                "genre": genre,
                "pages": pages,
                "description": description,
                "link": book_url
            }
    except Exception as e:
        print(f"Ошибка при парсинге Google Books: {e}")
        return None
