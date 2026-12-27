"""Shared release checks for requests made in Telegram and the Mini App."""
import asyncio
from datetime import datetime, timedelta, timezone

from services import tmdb


class InvalidTarget(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


async def verify(key, season, episode, fetch=None):
    fetch = fetch or tmdb.series_structure
    manual = 'Данные о выпуске недоступны. Требуется ручная проверка администратором.'
    if not key:
        return manual, ''
    today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    try:
        async with asyncio.timeout(15):
            info = await fetch(key)
            if info is None:
                return manual, ''
            seasons = info.get('seasons') or []
            note = {'Ended': 'Сериал завершён.', 'Canceled': 'Сериал отменён.'}.get(
                info.get('status'), 'Статус сериала уточняется.')
            if season:
                if not any(s.get('season_number') == season for s in seasons):
                    raise InvalidTarget('season', note + ' Такой сезон не найден в TMDB. Введите другой номер сезона.')
                detail = await fetch(key, season)
                if detail is None:
                    return manual, ''
                rows = [e for e in detail.get('episodes') or [] if not episode or e.get('episode_number') == episode]
                if not rows or any(not e.get('air_date') or e['air_date'] > today for e in rows):
                    raise InvalidTarget('episode', 'Серия или полный сезон ещё не вышли, дата неизвестна либо номер не найден.')
                return note + ' Запрошенные серии вышли по данным TMDB.', ','.join(str(e['episode_number']) for e in rows)
            released = []
            for summary in seasons:
                sn = summary.get('season_number')
                if not sn or not summary.get('air_date') or summary['air_date'] > today:
                    continue
                detail = await fetch(key, sn)
                if detail is None:
                    return manual, ''
                released.extend(f"{sn}:{e['episode_number']}" for e in detail.get('episodes') or []
                                if e.get('air_date') and e['air_date'] <= today)
            return (note, ','.join(released)) if released else (manual, '')
    except TimeoutError:
        return manual, ''
