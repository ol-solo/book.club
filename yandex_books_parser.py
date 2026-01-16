import aiohttp
from bs4 import BeautifulSoup
import asyncio
from fake_useragent import UserAgent
import re

ua = UserAgent()

def normalize_name(text: str) -> str:
    """Нормализация имени/названия: каждое слово с заглавной буквы"""
    if not text:
        return ""
    # Убираем лишние пробелы и кавычки
    text = re.sub(r'["""«»]', '', text)
    text = ' '.join(text.split())
    # Разбиваем на слова и делаем каждое слово с заглавной буквы
    words = text.split()
    normalized = []
    for word in words:
        if word:
            # Сохраняем дефисы и апострофы
            if '-' in word:
                parts = word.split('-')
                normalized.append('-'.join([p.capitalize() for p in parts if p]))
            elif "'" in word:
                parts = word.split("'")
                normalized.append("'".join([p.capitalize() for p in parts if p]))
            else:
                normalized.append(word.capitalize())
    return ' '.join(normalized)

def get_realistic_headers():
    """Получить реалистичные заголовки браузера"""
    return {
        "User-Agent": ua.random,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Cache-Control": "max-age=0",
        "Referer": "https://yandex.ru/"
    }

async def get_search_results(session, author: str, title: str):
    """Поиск книги через Яндекс.Поиск"""
    query = f"{author} {title} site:knigi.yandex.ru"
    url = "https://yandex.ru/search/"
    headers = get_realistic_headers()
    params = {"text": query, "lr": "213"}

    try:
        async with session.get(url, params=params, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                print(f"Ошибка поиска: статус {resp.status}")
                return None
            text = await resp.text()
            
            # Проверка на капчу
            if "SmartCaptcha" in text or "робот" in text.lower() or "captcha" in text.lower():
                print("⚠️ Яндекс показал капчу - поиск заблокирован")
                return None
            
            soup = BeautifulSoup(text, "html.parser")
            
            # Ищем ссылки на книги
            for link in soup.find_all("a", href=True):
                href = link.get("href", "")
                # Обрабатываем относительные ссылки
                if href.startswith("//"):
                    href = "https:" + href
                elif href.startswith("/"):
                    href = "https://yandex.ru" + href
                
                if "knigi.yandex.ru/book" in href or "books.yandex.ru/book" in href:
                    # Очищаем от параметров Яндекс
                    if "?" in href:
                        href = href.split("?")[0]
                    return href
            
            return None
    except asyncio.TimeoutError:
        print("Ошибка при поиске: таймаут")
        return None
    except Exception as e:
        print(f"Ошибка при поиске: {e}")
        return None

async def search_direct_url(author: str, title: str):
    """Попытка прямого поиска через структуру URL Яндекс.Книг"""
    # Формируем возможные варианты URL
    # Яндекс.Книги используют транслитерацию и slug
    search_terms = [
        f"{author} {title}",
        f"{title} {author}",
        title,
        author
    ]
    
    # Можно попробовать поиск через API или другой метод
    # Но это сложно без доступа к API
    return None

async def parse_book_page(session, book_url: str):
    """Парсинг страницы книги на Яндекс.Книгах"""
    headers = get_realistic_headers()
    headers["Referer"] = "https://yandex.ru/search/"
    try:
        async with session.get(book_url, headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                print(f"Ошибка парсинга: статус {resp.status}")
                return None
            text = await resp.text()
            
            # Проверка на капчу
            if "SmartCaptcha" in text or "робот" in text.lower() or "captcha" in text.lower():
                print("⚠️ Яндекс показал капчу при парсинге страницы")
                return None
            
            soup = BeautifulSoup(text, "html.parser")

            # Жанр - ищем в ссылках с классом ContentTopics_topic__3XINf
            genre = "Не указан"
            # Ищем ссылки с /topic/ и классом ContentTopics_topic__3XINf
            genre_links = soup.find_all("a", href=re.compile(r"/topic/"), class_=re.compile("ContentTopics_topic", re.I))
            if genre_links:
                # Берем первый жанр
                genre = genre_links[0].get_text(strip=True)
            else:
                # Fallback: ищем любые ссылки с /topic/
                genre_links_fallback = soup.find_all("a", href=re.compile(r"/topic/"))
                if genre_links_fallback:
                    genre = genre_links_fallback[0].get_text(strip=True)

            # Страницы - ищем через ContentInfo_label__uGu8H и ContentInfo_value__04NMq
            pages = 0
            # Ищем все labels и находим тот, который содержит "страниц"
            pages_labels = soup.find_all("span", class_="ContentInfo_label__uGu8H")
            for label in pages_labels:
                label_text = label.get_text(strip=True)
                if "страниц" in label_text.lower():
                    # Ищем родительский div
                    parent = label.parent
                    if parent:
                        # Ищем span с классом ContentInfo_value__04NMq
                        pages_value = parent.find("span", class_="ContentInfo_value__04NMq")
                        if pages_value:
                            pages_text = pages_value.get_text(strip=True)
                            try:
                                pages = int(pages_text)
                                break
                            except (ValueError, AttributeError):
                                pass
                        else:
                            # Fallback: ищем любое число в родителе
                            all_text = parent.get_text()
                            numbers = re.findall(r'\d+', all_text)
                            if numbers:
                                try:
                                    pages = int(numbers[0])
                                    break
                                except ValueError:
                                    pass

            # Описание - ищем в разделе "О книге" через data-test-id="BOOK_MAIN_TAB"
            description = "Нет описания."
            
            # Сначала ищем элемент с data-test-id="BOOK_MAIN_TAB" (раздел "О книге")
            book_main_tab = soup.find(attrs={"data-test-id": "BOOK_MAIN_TAB"})
            if book_main_tab:
                desc_text = book_main_tab.get_text(strip=True)
                
                # Очищаем от лишних символов и метаданных
                # Убираем эмодзи, числа и рейтинги в начале
                desc_text = re.sub(r'^[👍🔮🚀\d\s]+', '', desc_text)
                
                # Убираем блоки "В приложении удобнее" и навигацию
                desc_text = re.sub(r'В приложении удобнее.*?(?=[А-Я])', '', desc_text, flags=re.DOTALL)
                desc_text = re.sub(r'RuStore.*?(?=[А-Я])', '', desc_text, flags=re.DOTALL)
                desc_text = re.sub(r'Samsung.*?(?=[А-Я])', '', desc_text, flags=re.DOTALL)
                
                # Убираем название книги и автора если они в начале (до первого предложения)
                # Ищем первое предложение, которое начинается с заглавной буквы и содержит описание
                sentences = re.split(r'([.!?]\s+)', desc_text)
                # Пропускаем первые предложения, которые могут быть названием/автором
                start_idx = 0
                for i, sentence in enumerate(sentences):
                    sentence_clean = sentence.strip()
                    # Если предложение короткое (< 30 символов) и содержит запятые, это может быть автор
                    if len(sentence_clean) < 30 and ',' in sentence_clean:
                        continue
                    # Если предложение начинается с заглавной и длинное, это описание
                    if sentence_clean and sentence_clean[0].isupper() and len(sentence_clean) > 50:
                        start_idx = i
                        break
                
                desc_text = ''.join(sentences[start_idx:]).strip()
                
                # Убираем оставшиеся метаданные в начале
                desc_text = re.sub(r'^[А-Яа-я\s,]+(?:Стругацкий|Стругацких|Стругацкие)[А-Яа-я\s,]*', '', desc_text)
                desc_text = desc_text.strip()
                
                if len(desc_text) > 100:
                    description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text
            
            # Fallback: ищем заголовок "О книге" и следующий за ним текст
            if description == "Нет описания.":
                about_heading = soup.find(string=re.compile("О книге", re.I))
                if about_heading:
                    parent = about_heading.parent
                    # Ищем следующий элемент с описанием
                    next_elem = parent.find_next(['div', 'p', 'section'])
                    if next_elem:
                        desc_text = next_elem.get_text(strip=True)
                        if len(desc_text) > 200:
                            description = desc_text[:500] + "..." if len(desc_text) > 500 else desc_text

            return {
                "genre": genre,
                "pages": pages,
                "description": description,
                "link": book_url
            }
    except asyncio.TimeoutError:
        print("Ошибка при парсинге: таймаут")
        return None
    except Exception as e:
        print(f"Ошибка при парсинге: {e}")
        return None

async def search_yandex_books(author: str, title: str):
    """Основная функция поиска книги на Яндекс.Книгах"""
    headers = get_realistic_headers()
    
    # Создаем сессию с cookies для более реалистичного поведения
    timeout = aiohttp.ClientTimeout(total=20)
    connector = aiohttp.TCPConnector(limit=10)
    
    async with aiohttp.ClientSession(
        headers=headers,
        timeout=timeout,
        connector=connector,
        cookie_jar=aiohttp.CookieJar()
    ) as session:
        # Увеличиваем задержку для избежания блокировки
        await asyncio.sleep(2)
        
        # Пробуем поиск через Яндекс.Поиск
        book_url = await get_search_results(session, author, title)
        
        if not book_url:
            print(f"❌ Книга '{author} - {title}' не найдена через поиск")
            return None
        
        # Дополнительная задержка перед парсингом страницы
        await asyncio.sleep(1)
        
        result = await parse_book_page(session, book_url)
        if result:
            print(f"✅ Найдена книга: {author} - {title}")
        return result
