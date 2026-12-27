import { useEffect, useState } from 'react'
import { api } from './api'
import { ErrorBox, Spinner } from './ui'

const FIELD = 'w-full rounded-lg border border-edge bg-ink px-3 py-2'
const BUTTON = 'rounded-lg border border-edge bg-panel px-3 py-2 text-sm disabled:opacity-40'
const PRIMARY = 'rounded-lg bg-neon px-3 py-2 text-sm font-bold text-ink disabled:opacity-40'
const STATES = {
  prepared: 'Готова к поиску', queued: 'Ожидает обработчика', discovering: 'Поиск вариантов',
  selecting: 'Ожидает выбора', running: 'Передача файлов', paused: 'Приостановлена',
  cancelled: 'Остановлена', complete: 'Завершена', review: 'Нужна проверка',
}
const ACTIONS = {
  prepared: [['start', 'Начать поиск']], queued: [['pause', 'Пауза']], discovering: [['pause', 'Пауза']],
  running: [['pause', 'Пауза']], paused: [['resume', 'Продолжить']],
}
const JOBS = {
  queued: 'В очереди', working: 'Обработка', bulk_paused: 'Пауза', ready: 'Файл готов',
  sending: 'Отправка', sent: 'Передано', uncertain: 'Проверить отправку', review: 'Нужна проверка',
  cancelled: 'Остановлено',
}
const UPDATING = ['queued', 'discovering', 'running']
const EMPTY_PROJECT = { title: '', year: '', content_type: 'series' }

function episodeSet(choices) {
  return new Set(choices.flatMap(item => item.episodes || []))
}

function VariantPicker({ choices, series, busy, onConfirm }) {
  const [picked, setPicked] = useState([])
  const voices = [...new Set(choices.map(item => item.voice))]
  const keyOf = ({ voice, quality }) => JSON.stringify([voice, quality])
  const selected = choices.filter(item => picked.includes(keyOf(item)))
  const total = selected.reduce((sum, item) => sum + item.count, 0)
  const episodes = series ? episodeSet(choices) : new Set()
  const selectedEpisodes = series ? episodeSet(selected).size : 0
  const seasonCount = new Set([...episodes].map(episode => episode.split(':')[0])).size
  return (
    <fieldset disabled={busy} className="space-y-3">
      <legend className="mb-2 font-semibold">Озвучки и качества</legend>
      {series && episodes.size > 0 && (
        <p className="text-sm text-white/70">Найдено у источника · сезонов {seasonCount} · серий {episodes.size}</p>
      )}
      {voices.map(voice => (
        <fieldset key={voice} className="rounded-lg border border-edge p-2">
          <legend className="px-1 text-sm">{voice}</legend>
          <div className="flex flex-wrap gap-2">
            {choices.filter(item => item.voice === voice).map(item => {
              const key = keyOf(item)
              return (
                <label key={key} className="flex cursor-pointer items-center gap-2 rounded-lg bg-ink px-3 py-2 text-sm">
                  <input type="checkbox" checked={picked.includes(key)} onChange={(e) => {
                    const checked = e.target.checked
                    setPicked(value => checked ? [...value, key] : value.filter(id => id !== key))
                  }} />
                  {item.quality} <span className="text-white/60">({item.count})</span>
                </label>
              )
            })}
          </div>
        </fieldset>
      ))}
      {series && selectedEpisodes > 0 && (
        <p role="status" className={'text-sm ' + (selectedEpisodes < episodes.size ? 'text-warn' : 'text-white/75')}>
          Выбранные варианты покрывают {selectedEpisodes} из {episodes.size} серий.
        </p>
      )}
      <button className={PRIMARY} disabled={!total}
        onClick={() => onConfirm(selected.map(({ voice, quality }) => ({ voice, quality })))}>
        Поставить в очередь{total ? ' · ' + total : ''}
      </button>
    </fieldset>
  )
}

function CreatorSettings({ data, busy, onSave, onChangeAdmin }) {
  const [form, setForm] = useState(data)
  const [code, setCode] = useState('')
  const update = (key, value) => setForm(current => ({ ...current, [key]: value }))
  return (
    <section className="space-y-4 rounded-xl border border-edge bg-panel p-3">
      <h2 className="font-bold">Настройки создателя</h2>
      <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); onSave(form) }}>
        <label className="block text-sm">Быстрая выдача
          <select className={FIELD} value={form.instant_mode} onChange={(e) => update('instant_mode', e.target.value)}>
            <option value="env">По конфигурации сервера</option>
            <option value="pilot">Только для администраторов</option>
            <option value="public">Для зрителей</option>
            <option value="off">Выключена</option>
          </select>
        </label>
        <label className="flex gap-2 text-sm">
          <input type="checkbox" checked={form.automatic} onChange={(e) => update('automatic', e.target.checked)} />
          Автопубликация файлов
        </label>
        {form.automatic && (
          <label className="block text-sm">Маркировка проектов без привязки к TMDB
            <select className={FIELD} required value={form.publication_age}
              onChange={(e) => update('publication_age', e.target.value)}>
              {['', '0+', '6+', '12+', '16+', '18+'].map(age => (
                <option key={age} value={age}>{age || 'Выберите маркировку'}</option>
              ))}
            </select>
            <span className="mt-1 block text-xs text-white/60">Для быстрой выгрузки из Mini App без подтверждённой маркировки TMDB или КП применяется ограничение 18+.</span>
          </label>
        )}
        <button className={PRIMARY} disabled={busy}>Сохранить настройки</button>
      </form>
      <div className="space-y-2 border-t border-edge pt-3">
        <h3 className="font-semibold">Администраторы</h3>
        {data.administrators.map((member, index) => (
          <div key={member.code || index} className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <span>{[member.code, member.username && '@' + member.username].filter(Boolean).join(' · ') || 'Владелец из конфигурации'}
              {member.role === 'creator' && ' · Создатель'}</span>
            {!member.config_owner && member.code && (
              <button className={BUTTON} disabled={busy} onClick={() => onChangeAdmin(member.code, false)}>Отозвать доступ</button>
            )}
          </div>
        ))}
        <form className="flex flex-wrap gap-2" onSubmit={(e) => {
          e.preventDefault()
          onChangeAdmin(code.trim(), true)
        }}>
          <input aria-label="Код пользователя" className={FIELD} required maxLength={22}
            placeholder="KT_00003" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} />
          <button className={BUTTON} disabled={busy}>Назначить администратором</button>
        </form>
      </div>
    </section>
  )
}

function UserRequests({ onBulk }) {
  const [list, setList] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [numbers, setNumbers] = useState({})
  const refresh = async (offset = 0, change) => {
    setBusy(true)
    setError('')
    try {
      if (change) await change()
      setList(await api.requests(offset))
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  return <section className="space-y-3 rounded-xl border border-edge bg-panel p-3 text-sm">
    <button className="flex w-full justify-between font-semibold" aria-expanded={!!list}
      disabled={busy} onClick={() => list ? setList(null) : refresh()}>
      Заявки пользователей <span>{busy ? '…' : list ? '−' : '+'}</span>
    </button>
    {error && <ErrorBox text={error} />}
    {list && <>
      {!list.items.length && <p>Пока нет заявок.</p>}
      {list.items.map(item => {
        const status = { new: 'Новая', planned: 'В работе', added: 'Добавлено', rejected: 'Отклонена' }
        const update = value => refresh(list.offset, () => api.updateRequest(item.id, {
          status: value, movie_number: Number(numbers[item.id] || item.catalog_number),
        }))
        return <fieldset key={item.id} disabled={busy} className="space-y-2 border-t border-edge pt-3">
          <p className="font-bold">{item.title}</p>
          <p className="text-xs text-white/70">{[item.content_type === 'series' ? 'Сериал' : 'Фильм',
            item.season && 'Сезон ' + item.season, item.episode && 'Серия ' + item.episode,
            item.voice || 'Любая озвучка', 'Голосов ' + item.votes].filter(Boolean).join(' · ')}</p>
          <p className="text-glow">{status[item.status]}</p>
          {item.publication_token && <div className="space-y-2 rounded-xl bg-ink p-3">
            <p className="text-xs text-white/75">Файл готов. Если маркировка не найдена, новая карточка получит ограничение 18+.</p>
            <button className={PRIMARY} onClick={() => refresh(list.offset, () => api.updateRequest(item.id, {
              action: 'publish', token: item.publication_token,
            }))}>Повторить публикацию</button>
          </div>}
          {item.status !== 'added' && <>
            <div className="flex flex-wrap gap-2">
              {(item.tmdb_id || item.catalog_number) && <button className={PRIMARY} onClick={() => onBulk(item)}>
                {item.content_type === 'series' ? 'Варианты по всем сезонам' : 'Варианты фильма'}
              </button>}
              {item.status !== 'planned' && <button className={BUTTON} onClick={() => update('planned')}>В работу</button>}
              {item.status !== 'rejected' && <button className={BUTTON} onClick={() => update('rejected')}>Отклонить</button>}
            </div>
            <div className="flex gap-2">
              <input className={FIELD + ' min-w-0'} inputMode="numeric" placeholder="№ карточки"
                aria-label="Номер карточки" value={numbers[item.id] ?? item.catalog_number ?? ''}
                onChange={e => setNumbers({ ...numbers, [item.id]: e.target.value.replace(/\D/g, '') })} />
              <button className={BUTTON} onClick={() => update('added')}>Выполнено</button>
            </div>
          </>}
        </fieldset>
      })}
      <div className="flex flex-wrap gap-2">
        {list.offset > 0 && <button className={BUTTON} disabled={busy} onClick={() => refresh(list.offset - list.limit)}>Назад</button>}
        <button className={BUTTON} disabled={busy} onClick={() => refresh(list.offset)}>Обновить заявки</button>
        {list.offset + list.limit < list.total && <button className={BUTTON} disabled={busy}
          onClick={() => refresh(list.offset + list.limit)}>Далее</button>}
      </div>
    </>}
  </section>
}

export default function Admin({ target, onClearTarget, onTarget }) {
  const [data, setData] = useState(null)
  const [project, setProject] = useState(() => target
    ? { content_type: target.content_type, title: target.title, year: target.year }
    : EMPTY_PROJECT)
  const [active, setActive] = useState(null)
  const [settings, setSettings] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const activeId = active?.id
  const activeStatus = active?.status

  useEffect(() => {
    if (activeId) window.scrollTo(0, 0)
  }, [activeId])

  const load = async () => {
    const result = await api.admin()
    setData(result)
    return result
  }

  useEffect(() => {
    let current = true
    api.admin().then(result => { if (current) setData(result) })
      .catch(e => { if (current) setError(e.message) })
    return () => { current = false }
  }, [])

  useEffect(() => {
    if (!activeId || busy || !UPDATING.includes(activeStatus)) return
    let current = true
    let timer
    const poll = async () => {
      try {
        const batch = await api.adminBatch(activeId)
        if (current) {
          setActive(batch)
          setData(previous => previous && {
            ...previous,
            batches: previous.batches.map(item => item.id === batch.id ? batch : item),
          })
        }
      } catch {
        // Keep the last confirmed state while the connection recovers.
      } finally {
        if (current) timer = setTimeout(poll, 5000)
      }
    }
    timer = setTimeout(poll, 5000)
    return () => { current = false; clearTimeout(timer) }
  }, [activeId, activeStatus, busy])

  const operate = async (action) => {
    setBusy(true)
    setError('')
    setNotice('')
    try { await action() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const action = (batch, value, choices) => operate(async () => {
    const result = await api.adminAction(batch.id, { action: value, choices })
    setActive(result)
    await load()
  })
  const edit = (key, value) => setProject(current => ({ ...current, [key]: value }))
  const clearProject = () => {
    setProject(current => ({ ...EMPTY_PROJECT, content_type: current.content_type }))
    if (target) onClearTarget()
  }

  return (
    <div className="space-y-4 px-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold">Массовая выгрузка</h2>
        <button className={BUTTON} disabled={busy} onClick={() => operate(async () => {
          await load()
          if (active) setActive(await api.adminBatch(active.id))
        })}>Обновить</button>
        {data?.role === 'creator' && <span className="text-sm text-white/65">Создатель · KT_00002</span>}
      </div>
      {error && <ErrorBox text={error} />}
      {notice && <p role="status" className="text-sm text-glow">{notice}</p>}
      {!data && !error && <Spinner />}
      {data && (
        <>
          {!active && !target && <UserRequests onBulk={item => {
            const title = item.title.replace(/\s*\(((?:19|20)\d{2})\)\s*$/, '')
            const project = { title, content_type: item.content_type, year: item.year || '' }
            const source = item.catalog_number ? { catalog_number: item.catalog_number }
              : { tmdb_id: item.tmdb_id, content_type: item.content_type }
            setProject(project)
            onTarget({ ...project, source })
            window.scrollTo(0, 0)
          }} />}
          {!active && <form className="space-y-3 rounded-xl border border-edge bg-panel p-3"
            onSubmit={(e) => { e.preventDefault(); operate(async () => {
              const batch = await api.adminCreate(target ? { ...target.source, year: project.year } : project)
              setActive(batch)
              clearProject()
              await load()
            }) }}>
            {target && <h3 className="font-semibold">
              {project.content_type === 'series' ? 'Все сезоны и серии' : 'Озвучки и качество фильма'}
            </h3>}
            <label className="block text-sm">Название проекта
              <input className={FIELD} required readOnly={Boolean(target)} maxLength={180} value={project.title}
                onChange={(e) => edit('title', e.target.value)} />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-sm">Тип
                <select className={FIELD} disabled={Boolean(target)} value={project.content_type}
                  onChange={(e) => edit('content_type', e.target.value)}>
                  <option value="series">Сериал</option><option value="movie">Фильм</option>
                </select>
              </label>
              <label className="text-sm">Год
                <input className={FIELD} inputMode="numeric" pattern="(19|20)[0-9]{2}" maxLength={4}
                  required readOnly={Boolean(target?.year)} value={project.year} onChange={(e) => edit('year', e.target.value)} />
              </label>
            </div>
            <div className="flex flex-wrap gap-2">
              <button className={PRIMARY} disabled={busy || !data.enabled}>
                {project.content_type === 'series' ? 'Найти варианты по всем сезонам' : 'Найти варианты'}
              </button>
              {target && <button type="button" className={BUTTON} disabled={busy} onClick={clearProject}>Другой проект</button>}
            </div>
            {!data.enabled && <p className="text-sm text-warn">Быстрая выдача выключена.</p>}
          </form>}
          {active && (
            <section className="space-y-3 rounded-xl border border-edge bg-panel p-3">
              <h3 className="font-semibold">{active.title} ({active.year})</h3>
              <p role="status" className="text-sm text-white/70">{STATES[active.status] || active.status}</p>
              {active.error && <p className="text-sm text-warn">{active.error}</p>}
              {Object.entries(active.counts).map(([key, count]) => (
                <p className="text-sm" key={key}>{JOBS[key] || key} · {count}</p>
              ))}
              {active.skipped > 0 && <p className="text-sm">Уже были в каталоге или очереди · {active.skipped}</p>}
              {active.publication.published > 0 && <p className="text-sm">Опубликовано · {active.publication.published}</p>}
              {active.publication.draft > 0 && <p className="text-sm">Черновики · {active.publication.draft}</p>}
              {active.status === 'selecting' && (
                <VariantPicker key={active.id} choices={active.choices || []} series={active.content_type === 'series'}
                  busy={busy || !data.enabled}
                  onConfirm={choices => action(active, 'select', choices)} />
              )}
              <div className="flex flex-wrap gap-2">
                {[...(ACTIONS[active.status] || []),
                  ...(active.status === 'review' && !Object.keys(active.counts).length ? [['retry', 'Повторить поиск']] : [])]
                  .map(([value, name]) => <button key={value} className={BUTTON} disabled={busy}
                    onClick={() => action(active, value)}>{name}</button>)}
                {!['cancelled', 'complete'].includes(active.status) && (
                  <button className={BUTTON} disabled={busy} onClick={() => action(active, 'cancel')}>Остановить</button>
                )}
              </div>
            </section>
          )}

          {active && <button className={BUTTON} disabled={busy} onClick={() => setActive(null)}>
            {target ? 'К выбранному проекту' : 'Новая партия'}
          </button>}
          {data.batches.length > 0 && (
            <section className="space-y-2">
              <h3 className="font-semibold">Партии</h3>
              {data.batches.map(batch => (
                <button key={batch.id} className={BUTTON + ' w-full text-left'} disabled={busy}
                  onClick={() => operate(async () => setActive(await api.adminBatch(batch.id)))}>
                  {batch.title} ({batch.year}) · {STATES[batch.status] || batch.status}
                </button>
              ))}
            </section>
          )}
          {data.role === 'creator' && (settings ? (
            <CreatorSettings data={settings} busy={busy} onSave={form => operate(async () => {
              setSettings(await api.adminSaveSettings({
                instant_mode: form.instant_mode, automatic: form.automatic, publication_age: form.publication_age,
              }))
              await load()
              setNotice('Настройки сохранены.')
            })} onChangeAdmin={(code, add) => operate(async () => {
              setSettings(await api.adminChange(code, add))
              setNotice(add ? 'Администратор назначен.' : 'Доступ отозван.')
            })} />
          ) : <button className={BUTTON} disabled={busy}
            onClick={() => operate(async () => setSettings(await api.adminSettings()))}>Открыть настройки создателя</button>)}
        </>
      )}
    </div>
  )
}
