"""Catalogue file selectors. Never expose a Telegram file ID to the Mini App."""
import re
from collections import defaultdict

from aiohttp import web

from database import age_access
from database.connection import database
from database.search import get_movie_from_numb

_RESOLUTION = re.compile(r'^(?:\d{3,4}[pi]|[248]k|UHD|FHD|HD|SD|source)(?:\s|$)', re.I)


def movie_labels(folder, label):
    folder, label = str(folder).strip(), str(label).strip()
    if _RESOLUTION.match(folder) and not _RESOLUTION.match(label):
        return label, folder
    if folder == 'Варианты':
        return label, ''
    return folder, label


def choices(number, series):
    """Load all variants in one query, omitting a duplicated base episode file."""
    found = defaultdict(list)
    rows = database.execute("""SELECT s.id,c.name,s.name,s.file_id,v.id,v.voice,v.quality,v.file_id
        FROM MovieCategories c JOIN MovieSubcategories s ON s.category_id=c.id
        LEFT JOIN EpisodeVariants v ON v.episode_id=s.id
        WHERE c.movie_number=? ORDER BY s.id,v.id""", (number,))
    base = {}
    represented = set()
    for entry, folder, label, file_id, variant, voice, quality, variant_file in rows:
        if file_id:
            base[entry] = ('', '') if series else movie_labels(folder, label)
        if variant_file:
            if variant_file == file_id:
                represented.add(entry)
            found[entry].append(dict(entry=entry, variant=variant, voice=voice, quality=quality))
    for entry, (voice, quality) in base.items():
        if entry not in represented:
            found[entry].append(dict(entry=entry, variant=0, voice=voice, quality=quality))
    return found


def resolve(key, user_id):
    """Resolve the exact published file on issue and again on every download."""
    number, entry, variant = key
    info = get_movie_from_numb(number)
    if not info:
        raise web.HTTPNotFound(reason='Карточка удалена.')
    if not age_access.allowed(user_id, info):
        raise web.HTTPForbidden(reason='Проверьте возрастные настройки профиля.')
    if not entry:
        if not variant and info['content_type'] == 'movie' and info['movie_file']:
            return info['movie_file']
    else:
        row = database.execute("""SELECT s.file_id,v.file_id FROM MovieSubcategories s
            JOIN MovieCategories c ON c.id=s.category_id
            LEFT JOIN EpisodeVariants v ON v.episode_id=s.id AND v.id=?
            WHERE c.movie_number=? AND s.id=?""", (variant, number, entry)).fetchone()
        if row:
            base_file, variant_file = row
            file_id = variant_file if variant else base_file
            if file_id:
                return file_id
    raise web.HTTPNotFound(reason='Вариант недоступен. Обновите карточку.')
