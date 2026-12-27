import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import { OrderHistory } from './orders'
import { ErrorBox, Grid, Spinner } from './ui'

const LISTS = [
  { key: 'wishlist', title: '❤️ Желаемое' },
  { key: 'liked', title: '👍 Нравится' },
  { key: 'disliked', title: '👎 Не нравится' },
  { key: 'films', title: '✅ Просмотренные фильмы' },
  { key: 'series', title: '📺 Сериалы' },
]

function Stat({ value, label }) {
  return (
    <div className="rounded-2xl border border-edge bg-panel/60 px-3 py-3 text-center">
      <p className="text-xl font-black leading-none">{value ?? '—'}</p>
      <p className="mt-1 text-[11px] text-white/50">{label}</p>
    </div>
  )
}

function Identity({ data, onRename }) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState(data.nickname || '')
  const [error, setError] = useState('')

  const save = async () => {
    setError('')
    const next = value.trim()
    if (next === (data.nickname || '')) { setEditing(false); return }
    try {
      await onRename(next || null)
      setEditing(false)
    } catch (e) {
      setError(e.message)
    }
  }

  return (
    <div className="rounded-2xl border border-edge bg-panel/60 p-4">
      <p className="text-lg font-bold">{data.display_name}</p>
      <p className="mt-1 text-xs text-white/50">
        {data.username ? '@' + data.username : 'Без username в Telegram'} · код проекта{' '}
        <code className="rounded bg-ink px-1.5 py-0.5 font-mono text-neon">{data.code || '—'}</code>
      </p>
      {data.joined_at && <p className="mt-1 text-xs text-white/40">в KinoTime с {String(data.joined_at).split('T')[0]}</p>}
      {!editing && (
        <button onClick={() => { setValue(data.nickname || ''); setEditing(true) }}
          className="mt-3 rounded-xl border border-edge px-3 py-2 text-sm">
          ✏️ Изменить ник
        </button>
      )}
      {editing && (
        <div className="mt-3 space-y-2">
          <input autoFocus value={value} onChange={(e) => setValue(e.target.value)} maxLength={32}
            placeholder={data.username || 'Ник для отображения'}
            className="w-full rounded-xl border border-edge bg-ink px-3 py-2 text-sm outline-none focus:border-neon" />
          <div className="flex flex-wrap gap-2">
            <button onClick={save} className="rounded-xl bg-gradient-to-r from-neon to-glow px-3 py-2 text-sm font-bold text-ink">Сохранить</button>
            <button onClick={() => { setEditing(false); setError('') }} className="rounded-xl border border-edge px-3 py-2 text-sm">Отмена</button>
            {data.nickname && (
              <button onClick={async () => { try { await onRename(null) } catch (e) { setError(e.message) } }}
                className="rounded-xl border border-edge px-3 py-2 text-sm text-white/60">Вернуть @{data.username || 'Telegram'}
              </button>
            )}
          </div>
          {error && <p className="text-sm text-warn">{error}</p>}
        </div>
      )}
    </div>
  )
}

function AgeBlock({ prefs, onChange }) {
  const [pin, setPin] = useState('')
  const [limit, setLimit] = useState(12)
  const [message, setMessage] = useState('')

  const send = async (body) => {
    try {
      onChange(await api.setAge(body))
      setMessage('Настройки сохранены.')
    } catch (e) {
      setMessage(e.message)
    }
  }

  return (
    <details className="rounded-2xl border border-edge bg-panel/60 p-4">
      <summary className="cursor-pointer list-none text-sm font-semibold">
        🔞 Возраст: сейчас {prefs.max_age}+ {prefs.parental && '· родительский PIN'}
      </summary>
      <div className="mt-3 space-y-3">
        <p className="text-xs text-white/55">
          Фильмы без возрастной маркировки показываются только при лимите 18+.
        </p>
        <div className="flex flex-wrap gap-2">
          {[0, 6, 12, 16].map((value) => (
            <button key={value} onClick={() => send({ max_age: value })}
              className={'rounded-xl border px-3 py-2 text-sm ' +
                (prefs.max_age === value ? 'border-neon bg-neon/25' : 'border-edge bg-panel text-white/70')}>
              {value}+
            </button>
          ))}
          <button onClick={() => send({ max_age: 18 })}
            className={'rounded-xl border px-3 py-2 text-sm ' +
              (prefs.max_age === 18 ? 'border-glow bg-glow/25' : 'border-edge bg-panel text-white/70')}>
            Мне есть 18
          </button>
        </div>
        <div className="rounded-xl border border-edge/60 p-3">
          <p className="text-sm font-semibold">Родительский PIN</p>
          <p className="mt-1 text-xs text-white/55">
            PIN нужен, чтобы снизить лимит обратно после включения 18+.{' '}
            {prefs.parental ? 'Родительский режим включён.' : 'Родительский режим выключен.'}
          </p>
          <input value={pin} onChange={(e) => setPin(e.target.value)} inputMode="numeric" maxLength="6"
            placeholder="6 цифр" className="mt-3 w-40 rounded-xl border border-edge bg-ink px-3 py-2 text-sm" />
          <div className="mt-3 flex flex-wrap gap-2">
            {!prefs.parental && (
              <button onClick={() => send({ limit, pin2: pin })} className="rounded-xl border border-edge px-3 py-2 text-sm">
                Включить PIN для {limit}+
              </button>
            )}
            {prefs.parental && (
              <>
                <button onClick={() => send({ limit: 6, pin })} className="rounded-xl border border-edge px-3 py-2 text-sm">Сменить на 6+</button>
                <button onClick={() => send({ limit: 12, pin })} className="rounded-xl border border-edge px-3 py-2 text-sm">Сменить на 12+</button>
                <button onClick={() => send({ disable: true, pin })} className="rounded-xl border border-warn/60 px-3 py-2 text-sm text-warn">Выключить PIN</button>
              </>
            )}
            <select value={limit} onChange={(e) => setLimit(Number(e.target.value))}
              className="rounded-xl border border-edge bg-ink px-3 py-2 text-sm">
              {[0, 6, 12, 16].map((value) => <option key={value} value={value}>{value}+</option>)}
            </select>
          </div>
        </div>
        {message && <p className="text-sm text-glow">{message}</p>}
      </div>
    </details>
  )
}

export default function Profile({ onOpen, onAgeChange }) {
  const [data, setData] = useState(null)
  const [list, setList] = useState('wishlist')
  const [items, setItems] = useState(null)
  const [error, setError] = useState('')

  const load = useCallback(() => {
    setError('')
    api.profile().then(setData).catch((e) => setError(e.message))
  }, [])

  useEffect(load, [load])
  useEffect(() => {
    let alive = true
    setItems(null)
    api.lists(list).then((value) => { if (alive) setItems(value.items) }).catch(() => { if (alive) setItems([]) })
    return () => { alive = false }
  }, [list])

  if (error) return <ErrorBox text={error} onRetry={load} />
  if (!data) return <Spinner />
  const counts = data.counts || {}

  return (
    <div className="space-y-4">
      <Identity data={data} onRename={async (nickname) => setData(await api.setNickname(nickname))} />
      <OrderHistory onOpen={onOpen} />
      <div className="grid grid-cols-3 gap-2">
        <Stat value={counts.wishlist} label="желаемое" />
        <Stat value={counts.liked} label="нравится" />
        <Stat value={counts.disliked} label="не нравится" />
        <Stat value={counts.films} label="фильмов" />
        <Stat value={counts.episodes} label="серий" />
        <Stat value={counts.series} label="сериалов" />
      </div>
      <AgeBlock prefs={data.age} onChange={(age) => {
        setData({ ...data, age })
        onAgeChange(age)
      }} />
      <div className="no-scrollbar flex gap-2 overflow-x-auto pb-1">
        {LISTS.map((entry) => (
          <button key={entry.key} onClick={() => setList(entry.key)}
            className={'shrink-0 rounded-full border px-3 py-1.5 text-sm ' +
              (list === entry.key ? 'border-neon bg-neon/25 font-semibold' : 'border-edge bg-panel text-white/70')}>
            {entry.title}
          </button>
        ))}
      </div>
      {items === null && <Spinner />}
      {items && items.length === 0 && (
        <p className="mt-6 text-center text-sm text-white/50">Здесь пока пусто.</p>
      )}
      {items && items.length > 0 && (
        <Grid items={items.map((card) => (card.total !== undefined
          ? { ...card, badge: card.watched ? '✔ просмотрен' : `${card.watched_count}/${card.total} серий` }
          : card))} onOpen={onOpen} />
      )}
    </div>
  )
}
