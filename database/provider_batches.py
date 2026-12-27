"""Durable admin imports. Discovery finishes before individual files enter the queue."""
import hashlib
import hmac
import json
import secrets
import time
import uuid

from database.connection import database
from services.provider_catalog import identity, variant_exists
from tools.provider_identity import same_voice, valid_voice_name


def create(admin_id, payload):
    if (payload.get('content_type') not in ('movie', 'series') or not payload.get('title')
            or not str(payload.get('year', '')).isdigit() or len(payload['title']) > 180):
        raise ValueError('Укажите фильм/сериал, название и год.')
    voice = payload.get('voice')
    if 'voice' in payload and (not isinstance(voice, str) or not valid_voice_name(voice)):
        raise ValueError('Название озвучки не подходит для кнопки меню источника.')
    with database.transaction():
        active = database.execute("SELECT id FROM ProviderBatches WHERE admin_id=? AND status IN ('prepared','queued','discovering','selecting','running','paused')",
                                  (admin_id,)).fetchone()
        if active:
            raise ValueError('Сначала завершите или отмените предыдущую массовую загрузку.')
        key = uuid.uuid4().hex
        database.execute('INSERT INTO ProviderBatches(id,admin_id,payload,status,created_at) VALUES (?,?,?,?,?)',
                         (key, admin_id, json.dumps(payload), 'prepared', time.time()))
    return get(key, admin_id)


def get(key, admin_id=None):
    row = database.execute('SELECT id,admin_id,payload,status,error,skipped FROM ProviderBatches WHERE id=?', (key,)).fetchone()
    if not row or admin_id is not None and row[1] != admin_id:
        return None
    result = dict(zip(('id', 'admin_id', 'payload', 'status', 'error', 'skipped'), row))
    result['payload'] = json.loads(result['payload'])
    result['counts'] = dict(database.execute('SELECT j.status,COUNT(*) FROM InstantJobs j JOIN ProviderBatchItems i ON i.job_id=j.id '
                                            'WHERE i.batch_id=? GROUP BY j.status', (key,)).fetchall())
    result['publication'] = dict(database.execute('SELECT d.status,COUNT(*) FROM ProviderBatchItems i '
        'JOIN InstantJobs j ON j.id=i.job_id JOIN WebDrafts d ON d.id=j.draft_id WHERE i.batch_id=? GROUP BY d.status',
        (key,)).fetchall())
    if result['status'] in ('running', 'review') and not result['error'] and result['counts'] and not any(
            result['counts'].get(s) for s in ('queued', 'working', 'bulk_paused', 'ready', 'sending', 'uncertain')):
        issue = database.execute('SELECT 1 FROM ProviderBatchItems i JOIN InstantJobs j ON j.id=i.job_id '
            'JOIN ProviderFiles f ON f.draft_id=j.draft_id WHERE i.batch_id=? AND f.publish_error IS NOT NULL LIMIT 1', (key,)).fetchone()
        status = 'review' if result['counts'].get('review') or issue else 'complete'
        database.execute('UPDATE ProviderBatches SET status=? WHERE id=?', (status, key))
        database.commit()
        result['status'] = status
    return result


def recent(admin_id):
    return [get(row[0], admin_id) for row in database.execute(
        'SELECT id FROM ProviderBatches WHERE (? IS NULL OR admin_id=?) ORDER BY created_at DESC LIMIT 5', (admin_id, admin_id)).fetchall()]


def control(key, admin_id, action, *, require_selection=False):
    with database.transaction():
        batch = get(key, admin_id)
        if not batch:
            raise ValueError('Массовая загрузка недоступна.')
        old = batch['status']
        if action == 'start' and old == 'prepared':
            new = 'queued'
        elif action == 'pause' and old in ('queued', 'discovering', 'running'):
            new = 'paused'
            database.execute("UPDATE InstantJobs SET status='bulk_paused' WHERE status='queued' AND id IN "
                             '(SELECT job_id FROM ProviderBatchItems WHERE batch_id=?)', (key,))
        elif action == 'resume' and old == 'paused':
            new = 'running' if batch['counts'] else 'queued'
            database.execute("UPDATE InstantJobs SET status='queued' WHERE status IN ('bulk_paused','ready') AND id IN "
                             '(SELECT job_id FROM ProviderBatchItems WHERE batch_id=?)', (key,))
        elif action == 'retry' and old == 'review' and not batch['counts']:
            new = 'queued'
        elif action == 'cancel' and old not in ('cancelled', 'complete'):
            new = 'cancelled'
            database.execute("UPDATE InstantJobs SET status='cancelled' WHERE status IN ('queued','bulk_paused') AND id IN "
                             '(SELECT job_id FROM ProviderBatchItems WHERE batch_id=?)', (key,))
        else:
            raise ValueError('Действие уже применено или недоступно. Обновите статус.')
        project = batch['payload']
        if require_selection and new == 'queued':
            project = {**project, 'select_variants': True}
        if new == 'cancelled':
            project = {k: v for k, v in project.items() if k != 'discovered_variants'}
        database.execute('UPDATE ProviderBatches SET status=?,error=NULL,payload=? WHERE id=?',
                         (new, json.dumps(project), key))
    return get(key, admin_id)


def claim(owner, admin_id=None):
    now = time.time()
    with database.transaction():
        if (database.execute("SELECT 1 FROM sqlite_master WHERE name='ProviderOptions'").fetchone()
                and database.execute("SELECT 1 FROM ProviderOptions WHERE status='working' AND expires>?", (now,)).fetchone()):
            return None
        database.execute("UPDATE ProviderBatches SET status='review',error='discovery_interrupted' "
                         "WHERE status='discovering' AND lease_until<?", (now,))
        if database.execute("SELECT 1 FROM InstantJobs WHERE status='working'").fetchone():
            return None
        if database.execute("SELECT 1 FROM ProviderBatches WHERE status='discovering'").fetchone():
            return None
        from database import provider_queue
        if provider_queue.paused() or provider_queue.waiting():
            return None
        query = "SELECT id FROM ProviderBatches WHERE status='queued'"
        parameters = ()
        if admin_id is not None:
            query += ' AND admin_id=?'
            parameters = (admin_id,)
        row = database.execute(query + ' ORDER BY created_at LIMIT 1', parameters).fetchone()
        if not row:
            return None
        token = secrets.token_urlsafe(24)
        database.execute("UPDATE ProviderBatches SET status='discovering',owner=?,lease_hash=?,lease_until=? WHERE id=?",
                         (owner, hashlib.sha256(token.encode()).hexdigest(), now + 3600, row[0]))
    result = get(row[0])
    payload = {k: v for k, v in result['payload'].items() if k not in ('select_variants', 'catalog_number', 'tmdb_id')}
    return {'id': result['id'], 'payload': payload, 'lease': token}


def plan(key, owner, token, payloads, error=None):
    with database.transaction():
        row = database.execute('SELECT owner,lease_hash,lease_until FROM ProviderBatches WHERE id=?', (key,)).fetchone()
        batch = get(key)
        if (not row or row[0] != owner or not isinstance(token, str) or not hmac.compare_digest(
                row[1] or '', hashlib.sha256(token.encode()).hexdigest()) or row[2] < time.time()):
            raise ValueError('Неверный или истёкший доступ к массовой загрузке.')
        if batch['status'] in ('selecting', 'running', 'complete'):
            return batch
        if batch['status'] != 'discovering':
            raise ValueError('Обход остановлен или отменён.')
        if error:
            database.execute("UPDATE ProviderBatches SET status='review',error=? WHERE id=?", (str(error)[:200], key))
            return get(key)
        variants = _validated_variants(batch['payload'], payloads)
        if batch['payload'].get('select_variants'):
            database.execute(
                "UPDATE ProviderBatches SET status='selecting',payload=?,error=NULL WHERE id=?",
                (json.dumps({**batch['payload'], 'discovered_variants': variants}), key),
            )
        else:
            _enqueue(batch, variants)
    return get(key)


QUALITIES = ('240p', '360p', '480p', '720p', '1080p', '1440p', '2160p')
PROJECT_KEYS = ('title', 'query', 'year', 'content_type')
VARIANT_KEYS = ('season', 'episode', 'voice', 'quality')


def _validated_variants(project, payloads):
    if not isinstance(payloads, list) or not 1 <= len(payloads) <= 5000:
        raise ValueError('План должен содержать от 1 до 5000 вариантов.')
    variants = []
    for item in payloads:
        if (not isinstance(item, dict) or set(item) - {'metadata'} != set(PROJECT_KEYS + VARIANT_KEYS)
                or any(item[k] != project[k] for k in PROJECT_KEYS)
                or 'metadata' in item and item['metadata'] != project.get('metadata')):
            raise ValueError('План не соответствует выбранному произведению.')
        season, episode, voice, quality = (item[k] for k in VARIANT_KEYS)
        if (not valid_voice_name(voice) or quality not in QUALITIES
                or project.get('voice') and not same_voice(voice, project['voice'])
                or type(season) is not int or type(episode) is not int
                or project['content_type'] == 'series' and not (1 <= season <= 999 and 1 <= episode <= 999)
                or project['content_type'] == 'movie' and (season != 0 or episode != 0)):
            raise ValueError('План не соответствует выбранному произведению.')
        variants.append((season, episode, voice, quality))
    return list(dict.fromkeys(variants))


def variant_choices(batch):
    grouped = {}
    for season, episode, voice, quality in batch['payload'].get('discovered_variants', []):
        grouped.setdefault((voice, quality), []).append(f'{season}:{episode}')
    ordered = sorted(grouped, key=lambda pair: (pair[0].casefold(), QUALITIES.index(pair[1])))
    return [{'voice': voice, 'quality': quality, 'count': len(grouped[voice, quality]),
             'episodes': grouped[voice, quality]} for voice, quality in ordered]


def confirm_selection(key, admin_id, choices):
    if not isinstance(choices, list) or not choices or any(
        not isinstance(item, dict) or set(item) != {'voice', 'quality'}
        or not valid_voice_name(item['voice']) or item['quality'] not in QUALITIES
        for item in choices
    ):
        raise ValueError('Выберите хотя бы одну пару озвучки и качества.')
    wanted = {(item['voice'], item['quality']) for item in choices}
    with database.transaction():
        batch = get(key, admin_id)
        if not batch or batch['status'] != 'selecting':
            raise ValueError('План недоступен. Обновите статус партии.')
        available = batch['payload']['discovered_variants']
        if not wanted <= {(v[2], v[3]) for v in available}:
            raise ValueError('Некоторые варианты отсутствуют в плане.')
        _enqueue(batch, [v for v in available if (v[2], v[3]) in wanted])
    return get(key, admin_id)


def _enqueue(batch, variants):
    key, project = batch['id'], batch['payload']
    base = {k: project[k] for k in PROJECT_KEYS}
    for field in ('metadata', 'catalog_number', 'tmdb_id'):
        if field in project:
            base[field] = project[field]
    seen, skipped, queued = set(), 0, 0
    now = time.time()
    for values in variants:
        item = {**base, **dict(zip(VARIANT_KEYS, values))}
        variant = identity(item, True)
        if variant in seen:
            continue
        seen.add(variant)
        prior = database.execute('SELECT 1 FROM ProviderFiles WHERE identity=?', (variant,)).fetchone()
        if prior or variant_exists(item):
            skipped += 1
            continue
        job_id = uuid.uuid4().hex
        database.execute('INSERT INTO InstantJobs(id,user_id,identity,payload,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                         (job_id, batch['admin_id'], 'bulk:' + key + ':' + variant, json.dumps(item), 'queued', now, now))
        database.execute('INSERT INTO ProviderBatchItems VALUES (?,?)', (job_id, key))
        queued += 1
    payload = {k: v for k, v in project.items() if k != 'discovered_variants'}
    database.execute("UPDATE ProviderBatches SET status=?,skipped=?,error=NULL,payload=? WHERE id=?",
                     ('running' if queued else 'complete', skipped, json.dumps(payload), key))


def heartbeat(key, owner, token):
    with database.transaction():
        row = database.execute('SELECT owner,lease_hash,lease_until,status FROM ProviderBatches WHERE id=?', (key,)).fetchone()
        if (not row or row[0] != owner or not isinstance(token, str) or not hmac.compare_digest(
                row[1] or '', hashlib.sha256(token.encode()).hexdigest()) or row[2] < time.time()):
            raise ValueError('Неверное подключение обхода.')
        if row[3] != 'discovering':
            return False
        database.execute('UPDATE ProviderBatches SET lease_until=? WHERE id=?', (time.time() + 3600, key))
        database.execute('INSERT OR REPLACE INTO InstantAgent VALUES (1,?,?)', (owner, time.time()))
    return True


def for_job(job_id):
    row = database.execute('SELECT batch_id FROM ProviderBatchItems WHERE job_id=?', (job_id,)).fetchone()
    return get(row[0]) if row else None
