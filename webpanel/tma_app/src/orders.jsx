import { useContext, useEffect, useState } from 'react'
import { OpenPlayer } from './playerModel'
import { api } from './api'
import { ErrorBox, Spinner } from './ui'

const PANEL = 'space-y-3 rounded-xl border border-edge bg-panel p-3 text-sm'
const FIELD = 'mt-1 block w-full min-w-0 rounded-lg border border-edge bg-ink px-3 py-2'
const BUTTON = 'rounded-lg border border-edge bg-ink/50 px-3 py-2 text-sm disabled:opacity-40'
const PRIMARY = 'rounded-lg bg-neon px-3 py-2 text-sm font-bold text-ink disabled:opacity-40'
const STATUS = {
  new: 'Заявка принята', planned: 'В работе', added: 'В каталоге', rejected: 'Отклонена',
  queued: 'В очереди', working: 'Подготавливаем файл', ready: 'Файл готов',
  review: 'Не удалось получить файл. Попробуйте другую озвучку или качество.',
}
const pending = item => ['working', 'queued'].includes(item?.status)
const target = item => [
  item.season ? 'Сезон ' + item.season : item.content_type === 'series' ? 'Все сезоны' : '',
  item.episode && 'Серия ' + item.episode, item.voice, item.quality,
].filter(Boolean).join(' · ')

function usePoll(enabled, refresh, setError) {
  useEffect(() => {
    if (!enabled) return
    let current = true
    let timer
    const run = async () => {
      try {
        const update = await refresh()
        if (current) { setError(''); update() }
      } catch (e) {
        if (current) setError(e.message)
      } finally {
        if (current) timer = setTimeout(run, 4500)
      }
    }
    timer = setTimeout(run, 2000)
    return () => { current = false; clearTimeout(timer) }
  }, [enabled, refresh, setError])
}

export function Download({ id, number, choice }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const download = async () => {
    setBusy(true)
    setError('')
    try {
      const file = choice ? await api.catalogDownload(number, choice) : await api.download(id)
      const app = window.Telegram?.WebApp
      if (app?.downloadFile && app.isVersionAtLeast?.('8.0')) app.downloadFile(file)
      else {
        const link = document.createElement('a')
        link.href = file.url
        link.download = file.file_name
        link.rel = 'noreferrer'
        document.body.appendChild(link)
        link.click()
        link.remove()
      }
    } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  return <div>
    <button className={PRIMARY + (choice ? ' flex w-full items-center justify-center gap-2 py-3' : '')}
      onClick={download} disabled={busy}>
      {choice && <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
        stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
      </svg>}
      {busy ? 'Готовим ссылку…' : 'Скачать файл'}
    </button>
    {error && <ErrorBox text={error} />}
  </div>
}

function Order({ item, onOpen }) {
  const openPlayer = useContext(OpenPlayer)
  return <div className="space-y-2 break-words">
    <p className="font-bold">{item.title}{item.quality && item.year ? ' (' + item.year + ')' : ''}</p>
    {target(item) && <p className="text-xs text-white/65">{target(item)}</p>}
    <p role="status" className="text-glow">{item.note || STATUS[item.status] || 'Проверяем статус'}</p>
    {item.publication && <p className="text-xs text-white/75">{{
      published: 'Добавлено в каталог', review: 'Публикация ждёт проверки администратора',
      private: 'Личная выгрузка · автопубликация выключена',
    }[item.publication]}</p>}
    {item.status === 'ready' && <div className="kt-file-actions">
      <button className="kt-watch" onClick={() => openPlayer({ job: item })}>▶ Смотреть</button>
      <Download id={item.id} />
    </div>}
    {item.movie_number && onOpen && <button className={BUTTON} onClick={() => onOpen(item.movie_number)}>Открыть карточку</button>}
  </div>
}

export function ProjectActions({ card, onOpen }) {
  const [season, setSeason] = useState('')
  const [episode, setEpisode] = useState('')
  const [voice, setVoice] = useState('')
  const [voices, setVoices] = useState([])
  const [mode, setMode] = useState('')
  const [menu, setMenu] = useState(null)
  const [order, setOrder] = useState(null)
  const [quality, setQuality] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const series = card.content_type === 'series'
  const external = typeof card.number === 'string'
  const ref = external ? { tmdb_id: card.tmdb_id, content_type: card.content_type } : { catalog_number: card.number }
  const params = { ...ref, season: Number(season), episode: Number(episode) }
  const run = async fn => {
    if (busy) return
    setBusy(true)
    setError('')
    try { await fn() } catch (e) { setError(e.message) } finally { setBusy(false) }
  }
  const reset = () => {
    setMenu(null)
    setMode('')
    setQuality(null)
    setError('')
    setOrder(null)
  }
  const begin = action => run(async () => {
    if (series && ((+episode && !+season) || (action === 'instant' && (!+episode || !+season)))) {
      setError('Укажите сезон и номер серии.')
      return
    }
    setMode(action)
    if (action === 'request') {
      setVoices([])
      const result = await api.order({ ...ref, action: 'voices' })
      setVoices(result.voices)
    } else {
      setMenu(await api.order({ ...params, action: 'instant' }))
    }
  })
  const select = index => run(async () => {
    const result = await api.choose(menu.id, menu.stage, index)
    if (result.job) { setMenu(null); setOrder(result.job) }
    else setMenu(result)
  })
  usePoll(pending(order) || pending(menu), async () => {
    if (order) {
      const next = await api.job(order.id)
      return () => setOrder(next)
    }
    const next = await api.options(menu.id)
    return () => setMenu(next)
  }, setError)
  const failed = ['error', 'expired'].includes(menu?.status)
  return <section className={'mx-4 mt-4 ' + PANEL}>
    {!order && series && <fieldset disabled={!!mode || busy} className="grid grid-cols-2 gap-2">
      {[['Сезон', season, setSeason, 3], ['Серия', episode, setEpisode, 4]].map(([label, value, set, size]) =>
        <label key={label} className="text-white/75">{label}
          <input inputMode="numeric" value={value} placeholder="Все" className={FIELD}
            onChange={event => set(event.target.value.replace(/\D/g, '').slice(0, size))} />
        </label>)}
    </fieldset>}
    {order ? <>
      <Order item={order} onOpen={onOpen} />
      <p className="text-xs text-white/60">Статус сохраняется в профиле в разделе «Мои заявки и выгрузки».</p>
    </> : !mode ? <>
      <div className="flex flex-wrap gap-2">
        <button className={BUTTON} onClick={() => begin('request')}>
          {external ? 'Запросить у админа' : series ? 'Запросить серию или озвучку' : 'Запросить озвучку'}
        </button>
        {card.instant_available && <button className={PRIMARY} onClick={() => begin('instant')}>Получить сразу</button>}
      </div>
      {series && <p className="text-xs text-white/60">Для заявки на весь сезон оставьте серию пустой.
        {card.instant_available && ' Для быстрой выгрузки выберите одну серию.'}</p>}
    </> : mode === 'request' ? <>
      <h3 className="font-bold">Заявка администратору</h3>
      <label className="block text-white/75">Озвучка
        <input className={FIELD} value={voice} onChange={e => setVoice(e.target.value)}
          maxLength={80} placeholder="Любая озвучка" />
      </label>
      {voices.length > 0 && <select aria-label="Доступные озвучки" value={voices.includes(voice) ? voice : ''}
        className={FIELD} onChange={e => setVoice(e.target.value)}>
        <option value="">Любая озвучка</option>
        {voices.map(v => <option key={v}>{v}</option>)}
      </select>}
      <button className={PRIMARY} disabled={busy} onClick={() => run(async () => {
        const value = await api.order({ ...params, action: 'request', voice: voice.trim() })
        setOrder(value.request)
      })}>Отправить заявку</button>
    </> : <>
      {pending(menu) && <p role="status" className="flex items-center gap-2">
        <span className="size-4 shrink-0 animate-spin rounded-full border-2 border-neon border-t-transparent" />
        {menu.note || (menu.voice ? 'Проверяем качество…' : 'Проверяем доступные озвучки…')}
      </p>}
      {failed && <p>{menu.status === 'expired' ? 'Время выбора истекло.' : 'Варианты не найдены.'}</p>}
      {menu?.choices && <>
        <h3 className="font-bold">{{ candidate: 'Уточните проект', voice: 'Выберите озвучку', quality: 'Выберите качество' }[menu.stage]}</h3>
        {menu.voice && <p className="text-white/70">{menu.voice}</p>}
        <div className="flex max-h-64 flex-wrap gap-2 overflow-y-auto">
          {menu.choices.map((name, i) => <button key={i} className={quality === i ? PRIMARY : BUTTON}
            aria-pressed={quality === i} disabled={busy}
            onClick={() => menu.stage === 'quality' ? setQuality(i) : select(i)}>{name}</button>)}
        </div>
        {quality !== null && <button className={PRIMARY + ' w-full'} disabled={busy}
          onClick={() => select(quality)}>Начать выгрузку · {menu.choices[quality]}</button>}
      </>}
      {(failed || error) && !busy && <button className={BUTTON}
        onClick={() => { reset(); begin('request') }}>Запросить у админа</button>}
    </>}
    {busy && <p className="text-xs text-white/60" role="status">Обрабатываем запрос…</p>}
    {error && <ErrorBox text={error} />}
    {mode && <button className="block py-1 text-xs text-white/70 underline" disabled={busy}
      onClick={reset}>{order ? 'Новый запрос' : 'Назад к выбору'}</button>}
  </section>
}

function History({ onOpen }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    api.orders().then(value => { if (current) { setData(value); setError('') } })
      .catch(e => { if (current) setError(e.message) })
    return () => { current = false }
  }, [attempt])
  usePoll(data?.orders.some(pending) || false, async () => {
    const next = await api.orders()
    return () => setData(next)
  }, setError)
  return <div className="space-y-3">
    {error && <ErrorBox text={error} />}
    {!data && !error && <Spinner />}
    {data && <>
      {!data.orders.length && !data.requests.length && <p className="text-white/60">Здесь появятся ваши заявки и файлы.</p>}
      {[['Выгрузки', data.orders], ['Заявки', data.requests]].map(([name, items]) => items.length > 0 &&
        <section key={name} className="space-y-3">
          <h3 className="font-bold">{name}</h3>
          {items.map(item => <div key={item.id} className="border-t border-edge pt-2"><Order item={item} onOpen={onOpen} /></div>)}
        </section>)}
    </>}
    <button className={BUTTON} onClick={() => setAttempt(n => n + 1)}>Обновить статус</button>
  </div>
}

export function OrderHistory({ onOpen }) {
  const [open, setOpen] = useState(false)
  return <section className={PANEL}>
    <button className="flex w-full items-center justify-between text-left font-semibold" aria-expanded={open}
      onClick={() => setOpen(!open)}>Мои заявки и выгрузки <span aria-hidden="true">{open ? '−' : '+'}</span></button>
    {open && <History onOpen={onOpen} />}
  </section>
}
