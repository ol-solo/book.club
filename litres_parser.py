"""Парсер для Литрес"""
import aiohttp
from bs4 import BeautifulSoup
import re
from typing import Optional, Dict, Any

async def parse_litres_page(session: aiohttp.ClientSession, book_url: str) -> Optional[Dict[str, Any]]:
    """Парсинг страницы книги на Литрес"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9",
        "Referer": "https://www.litres.ru/"
    }
    
    try:
        async with session.get(book_url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                print(f"Ошибка парсинга Литрес: статус {resp.status}")
                return None
            
            text = await resp.text()
            soup = BeautifulSoup(text, "html.parser")
            
            # Название
            title = "Не указано"
            title_tag = soup.find("h1")
            if title_tag:
                title = title_tag.get_text(strip=True)
            
            # Автор
            author = "Не указан"
            author_links = soup.find_all("a", href=lambda x: x and "/author/" in x if x else False)
            authors = []
            for link in author_links[:3]:
                text_author = link.get_text(strip=True)
                # Пропускаем "Читает..." и подобное
                if text_author and "Читает" not in text_author and text_author not in authors:
                    authors.append(text_author)
            if authors:
                author = ", ".join(authors)
            
            # Жанр
            genre = "Не указан"
            genre_section = soup.find(string=lambda x: x and "Жанры" in x if x else False)
            if genre_section:
                parent = genre_section.parent
                for link in parent.find_all_next("a", limit=10):
                    href = link.get("href", "")
                    if "/genre/" in href or "/tag/" in href:
                        genre = link.get_text(strip=True)
                        break
            
            # Страницы
            pages = 0
            volume_text = soup.find(string=lambda x: x and "Объем" in x if x else False)
            if volume_text:
                parent = volume_text.parent
                text_vol = parent.get_text()
                pages_match = re.search(r'(\d+)\s*страниц', text_vol, re.I)
                if pages_match:
                    try:
                        pages = int(pages_match.group(1))
                    except ValueError:
                        pages = 0
            
            # Описание
            description = "Нет описания."
            about_section = soup.find(string=lambda x: x and "О книге" in x if x else False)
            if about_section:
                parent = about_section.parent
                next_p = parent.find_next("p")
                if next_p:
                    desc_text = next_p.get_text(strip=True)
                    if desc_text:
                        description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text
                else:
                    next_div = parent.find_next("div")
                    if next_div:
                        desc_text = next_div.get_text(strip=True)
                        if len(desc_text) > 100:
                            description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text
            
            return {
                "title": title,
                "author": author,
                "genre": genre,
                "pages": pages,
                "description": description,
                "link": book_url
            }
    except Exception as e:
        print(f"Ошибка при парсинге Литрес: {e}")
        return None
