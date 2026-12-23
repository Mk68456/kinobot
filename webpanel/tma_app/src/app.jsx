import { useCallback, useEffect, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { api, backButton } from './api'
import { ErrorBox, Grid, Rail, Spinner } from './ui'
import Movie, { ExternalProject } from './movie'
import Admin from './admin'
import Profile from './profile'

const TABS = [
  { key: 'home', title: 'Главная', icon: '🏠' },
  { key: 'catalog', title: 'Каталог', icon: '🎬' },
  { key: 'search', title: 'Поиск', icon: '🔎' },
  { key: 'wishlist', title: 'Желаемое', icon: '❤️' },
  { key: 'profile', title: 'Профиль', icon: '👤' },
]

function Home({ data, onOpen }) {
  const [randomError, setRandomError] = useState('')
  const [randomBusy, setRandomBusy] = useState(false)
  const openRandom = async () => {
    setRandomBusy(true)
    setRandomError('')
    try {
      const result = await api.random()
      if (result.number) onOpen(result.number)
      else setRandomError('Подходящих карточек пока нет.')
    } catch (e) {
      setRandomError(e.message)
    } finally {
      setRandomBusy(false)
    }
  }
  if (!data) return <Spinner />
  return (
    <>
      <button onClick={openRandom} disabled={randomBusy}
        className="mx-4 rounded-lg border border-edge bg-panel px-3 py-2 text-sm disabled:opacity-40">
        🎲 Случайная карточка
      </button>
      {randomError && <ErrorBox text={randomError} />}
      <Rail title="➡️ Продолжить" items={data.continue} onOpen={onOpen} />
      <Rail title="✨ Для вас" items={data.foryou} onOpen={onOpen} />
      {(data.liked || []).length > 0 && <Rail title="👍 Понравилось" items={data.liked} onOpen={onOpen} />}
      <Rail title="🆕 Новинки" items={data.new} onOpen={onOpen} />
      <p className="mt-8 px-4 text-xs text-white/40">
        Отметки «просмотрено», желаемое и реакции из приложения синхронизируются с ботом.
      </p>
    </>
  )
}

function Catalog({ sections, onOpen }) {
  const tabs = [{ key: 'all', title: 'Всё', emoji: '🎞' }, ...sections]
  const [section, setSection] = useState('all')
  const [items, setItems] = useState([])
  const [page, setPage] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = useCallback(async (nextPage, key) => {
    setBusy(true)
    try {
      const value = await api.catalog(nextPage, key, 'all')
      setItems((old) => (nextPage === 0 ? value.items : [...old, ...value.items]))
      setPage(nextPage)
      setHasMore(value.has_more)
      setError('')
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { load(0, section) }, [section, load])

  return (
    <div>
      <div className="no-scrollbar flex gap-2 overflow-x-auto px-4 pb-3">
        {tabs.map((tab) => (
          <button
            key={tab.key}
            onClick={() => setSection(tab.key)}
            className={'shrink-0 rounded-full border px-3 py-1.5 text-sm ' +
              (section === tab.key ? 'border-neon bg-neon/25 font-semibold' : 'border-edge bg-panel text-white/70')}
          >
            {tab.emoji} {tab.title}
          </button>
        ))}
      </div>
      {items.length > 0 && <Grid items={items} onOpen={onOpen} />}
      {error && <ErrorBox text={error} onRetry={() => load(page, section)} />}
      {hasMore && !busy && (
        <button onClick={() => load(page + 1, section)} className="mx-auto mt-5 block rounded-xl border border-edge bg-panel px-4 py-2 text-sm">
          Показать ещё
        </button>
      )}
      {busy && <Spinner />}
    </div>
  )
}

function Search({ onOpen, externalAvailable, maxAge, initialActor = '' }) {
  const [mode, setMode] = useState(initialActor ? 'actor' : 'title')
  const [query, setQuery] = useState(initialActor)
  const [actorQuery, setActorQuery] = useState(initialActor)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const [external, setExternal] = useState(null)
  const [externalBusy, setExternalBusy] = useState(false)
  const [externalError, setExternalError] = useState('')
  const canSearchExternal = externalAvailable && maxAge === 18
  const term = mode === 'actor' ? actorQuery : query.trim()

  useEffect(() => {
    setResult(null)
    setError('')
    setBusy(false)
    if (term.length < 2) return
    let current = true
    const timer = setTimeout(async () => {
      setBusy(true)
      try {
        const value = await api.search(term, 'all', mode)
        if (current) setResult(value)
      } catch (e) {
        if (current) setError(e.message)
      } finally {
        if (current) setBusy(false)
      }
    }, mode === 'actor' ? 0 : 350)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [mode, term])

  const findExternal = async () => {
    setExternalBusy(true)
    setExternalError('')
    try {
      setExternal(await api.searchExternal(query))
    } catch (e) {
      setExternalError(e.message)
    } finally {
      setExternalBusy(false)
    }
  }


  const outside = mode === 'actor' ? result?.external_items : external?.items
  const items = result?.items

  return (
    <div>
      <div role="group" aria-label="Режим поиска" className="mb-3 flex gap-2 px-4">
        {[['title', 'По названию'], ['actor', 'По актёрам']].map(([value, label]) => (
          <button key={value} type="button" aria-pressed={mode === value} disabled={externalBusy}
            onClick={() => {
              setMode(value)
              setExternal(null)
              setExternalError('')
            }}
            className={'rounded-full border px-3 py-1.5 text-sm ' +
              (mode === value ? 'border-neon bg-neon/25' : 'border-edge bg-panel text-white/70')}>
            {label}
          </button>
        ))}
      </div>
      <form className="flex gap-2 px-4" onSubmit={(event) => {
        event.preventDefault()
        if (mode === 'actor') setActorQuery(query.trim())
      }}>
        <input
          type="search" value={query} maxLength={160} disabled={externalBusy}
          onChange={(event) => {
            setQuery(event.target.value)
            setActorQuery('')
            setExternal(null)
            setExternalError('')
          }}
          aria-label={mode === 'actor' ? 'Имя актёра' : 'Название фильма или сериала'}
          placeholder={mode === 'actor' ? 'Имя актёра' : 'Название фильма или сериала'}
          className="min-w-0 flex-1 rounded-xl border border-edge bg-panel px-4 py-3 text-sm outline-none placeholder:text-white/35 focus:border-neon"
        />
        {mode === 'actor' && (
          <button type="submit" disabled={query.trim().length < 2 || busy}
            className="rounded-xl bg-neon px-4 text-sm font-bold text-ink disabled:opacity-40">
            Найти
          </button>
        )}
      </form>
      {busy && <Spinner />}
      {error && <ErrorBox text={error} />}
      {items && items.length > 0 && <div className="mt-4"><Grid items={items} onOpen={onOpen} /></div>}
      {items && items.length === 0 && !busy && (mode === 'title' || !outside?.length) &&
        <p className="mt-6 text-center text-sm text-white/50">Ничего не найдено.</p>}
      {mode === 'title' && canSearchExternal && query.trim().length >= 2 && (
        <button onClick={findExternal} disabled={externalBusy}
          className="mx-4 mt-4 rounded-lg border border-edge bg-panel px-3 py-2 text-sm disabled:opacity-40">
          Поиск вне каталога
        </button>
      )}
      {externalBusy && <Spinner />}
      {externalError && <ErrorBox text={externalError} />}
      {outside && (mode === 'title' || outside.length > 0) && (
        <section className="mt-4">
          <h2 className="mb-3 px-4 font-semibold">Вне каталога</h2>
          {outside.length > 0 ? <Grid items={outside} onOpen={onOpen} /> :
            <p className="px-4 text-sm text-white/55">Ничего не найдено.</p>}
        </section>
      )}
    </div>
  )
}

function Wishlist({ onOpen }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  const load = () => api.wishlist().then(setData).catch((e) => setError(e.message))
  useEffect(load, [])

  if (error) return <ErrorBox text={error} onRetry={load} />
  if (!data) return <Spinner />
  return (
    <>
      {data.items.length === 0 && (data.liked || []).length === 0 && data.disliked.length === 0 && (
        <p className="mt-10 text-center text-sm text-white/50">
          Пока пусто. Нажмите 🤍 на карточке фильма, чтобы добавить его в желаемое.
        </p>
      )}
      {data.items.length > 0 && <Grid items={data.items} onOpen={onOpen} />}
      {(data.liked || []).length > 0 && (
        <div className="mt-8">
          <h2 className="mb-3 px-4 text-base font-bold">👍 Нравится</h2>
          <Grid items={data.liked} onOpen={onOpen} />
        </div>
      )}
      {data.disliked.length > 0 && (
        <div className="mt-8">
          <h2 className="mb-3 px-4 text-base font-bold">👎 Не нравится</h2>
          <Grid items={data.disliked} onOpen={onOpen} />
        </div>
      )}
    </>
  )
}

export default function App() {
  const [tab, setTab] = useState(() => new URLSearchParams(window.location.search).get('tab') === 'search' ? 'search' : 'home')
  const [home, setHome] = useState(null)
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState('')
  const [actorSearch, setActorSearch] = useState(null)
  const [bulkTarget, setBulkTarget] = useState(null)
  const loadHome = home === null || (tab === 'home' && selected === null)

  useEffect(() => {
    if (!loadHome) return
    let current = true
    api.home().then((data) => {
      if (current) setHome(data)
    }).catch((e) => {
      if (current) setError(e.message)
    })
    return () => { current = false }
  }, [loadHome])

  const open = useCallback((number) => setSelected(number), [])
  const openActor = (name) => {
    setActorSearch((current) => ({ name, version: (current?.version || 0) + 1 }))
    setSelected(null)
    setTab('search')
  }
  const openBulk = (card) => {
    const datedTitle = card.tmdb_id ? null : card.title.match(/^(.*?)\s*\(((?:19|20)[0-9]{2})\)\s*$/)
    setBulkTarget({
      title: datedTitle?.[1] || card.title,
      year: datedTitle?.[2] || card.year || '',
      source: card.tmdb_id ? { tmdb_id: card.tmdb_id } : { catalog_number: card.number },
    })
    setSelected(null)
    setTab('admin')
    window.scrollTo(0, 0)
  }

  useEffect(() => {
    if (selected === null && tab === "home") return
    return backButton(() => {
      if (selected !== null) setSelected(null)
      else setTab('home')
    })
  }, [selected, tab])

  if (error) {
    return (
      <main className="p-6 pt-20 text-center">
        <p className="text-lg font-bold">KinoTime</p>
        <p className="mt-3 text-sm text-white/70">{error}</p>
        <p className="mt-4 text-xs text-white/45">Откройте приложение из бота: меню → «🎬 Смотреть в приложении».</p>
      </main>
    )
  }

  return (
    <main className="mx-auto max-w-2xl pb-24 pt-4">
      <header className="mb-4 px-4">
        <h1 className="text-2xl font-black tracking-tight">
          Kino<span className="bg-gradient-to-r from-neon to-glow bg-clip-text text-transparent">Time</span>
        </h1>
      </header>

      {tab === 'home' && <Home data={home} onOpen={open} />}
      {tab === 'admin' && <Admin target={bulkTarget} onClearTarget={() => setBulkTarget(null)} />}
      {tab === 'catalog' && <Catalog sections={home ? home.sections : []} onOpen={open} />}
      {tab === 'search' &&
        <Search key={actorSearch?.version} initialActor={actorSearch?.name}
          onOpen={open} externalAvailable={home?.external_search} maxAge={home?.prefs?.max_age} />}
      {tab === 'wishlist' && <Wishlist key={selected === null ? "list" : "card"} onOpen={open} />}
      {tab === 'profile' && <Profile onOpen={open} onAgeChange={(prefs) => setHome((current) => ({ ...current, prefs }))} />}

      <AnimatePresence>
        {typeof selected === 'string' && (
          <ExternalProject key={selected} selection={selected} botUsername={home?.bot_username}
            onClose={() => setSelected(null)} onActor={openActor} onBulk={home?.admin_role ? openBulk : undefined} />
        )}
        {typeof selected === 'number' && (
          <Movie key={selected} number={selected} botUsername={home?.bot_username}
            onClose={() => setSelected(null)} onOpen={open} onActor={openActor}
            onBulk={home?.admin_role ? openBulk : undefined} />
        )}
      </AnimatePresence>

      <nav className="fixed inset-x-0 bottom-0 z-30 border-t border-edge bg-ink/90 backdrop-blur">
        <div className="mx-auto flex max-w-2xl">
          {(home?.admin_role ? [...TABS, { key: 'admin', title: 'Управление', icon: '⚙️' }] : TABS).map((item) => (
            <button key={item.key} onClick={() => setTab(item.key)}
              className={'flex-1 px-1 py-3 text-[11px] ' + (tab === item.key ? 'text-white' : 'text-white/45')}>
              <span className="block text-lg leading-none">{item.icon}</span>
              <span className="mt-1 block">{item.title}</span>
              {tab === item.key && (
                <motion.span layoutId="tabline" className="mx-auto mt-1 block h-0.5 w-8 rounded bg-gradient-to-r from-neon to-glow" />
              )}
            </button>
          ))}
        </div>
      </nav>
    </main>
  )
}
