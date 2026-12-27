import { useContext, useEffect, useState } from 'react'
import { fileKey, filmFiles, formatTime, OpenPlayer, qualityLabel, startPoint, voiceLabel } from './playerModel'
import { motion } from 'framer-motion'
import { api, openExternal } from './api'
import { Download, ProjectActions } from './orders'
import { Cover, ErrorBox, Grid, ScrollRail, Spinner } from './ui'

function Action({ active, onClick, children, tone = 'neon' }) {
  const on = tone === 'warn' ? 'bg-warn/25 border-warn/70 text-white' : 'bg-neon/25 border-neon/70 text-white'
  const off = 'bg-panel border-edge text-white/75'
  return (
    <button onClick={onClick} className={'rounded-xl border px-3 py-2 text-sm font-semibold transition ' + (active ? on : off)}>
      {children}
    </button>
  )
}

function Choice({ selected, onClick, children }) {
  return <button type="button" aria-pressed={selected} onClick={onClick}
    className={'min-h-10 max-w-full break-words rounded-xl border px-3 py-2 text-sm font-semibold ' +
      (selected ? 'border-neon bg-neon/25 text-white' : 'border-edge bg-ink text-white/75 hover:border-neon/60')}>
    {selected && <span aria-hidden="true" className="mr-1.5 text-glow">✓</span>}{children}
  </button>
}

function FilePicker({ number, files, play }) {
  const [picked, setPicked] = useState('')
  const selected = files.find(file => fileKey(file) === picked) || files[0]
  if (!selected) return null
  const voices = [...new Set(files.map(voiceLabel))]
  const qualities = files.filter(file => voiceLabel(file) === voiceLabel(selected))
  const chooseVoice = voice => {
    const options = files.filter(file => voiceLabel(file) === voice)
    setPicked(fileKey(options.find(file => file.quality === selected.quality) || options[0]))
  }
  return <div className="space-y-4 rounded-2xl border border-edge bg-panel p-3 sm:p-4">
    <div role="group" aria-label="Выбор озвучки" className="flex flex-wrap gap-2">
      {voices.map(voice => <Choice key={voice} selected={voice === voiceLabel(selected)}
        onClick={() => chooseVoice(voice)}>{voice}</Choice>)}
    </div>
    <div className="space-y-2 border-t border-edge pt-3">
      <h3 className="text-sm font-semibold">Качество</h3>
      <div role="group" aria-label="Выбор качества" className="flex flex-wrap gap-2">
        {qualities.map((file, index) => <Choice key={fileKey(file)} selected={file === selected}
          onClick={() => setPicked(fileKey(file))}>
          {qualityLabel(file)}{qualities.some(other => other !== file && qualityLabel(other) === qualityLabel(file))
            ? ' · ' + (index + 1) : ''}
        </Choice>)}
      </div>
    </div>
    <div className="kt-file-actions">
      <button className="kt-watch" onClick={() => play(selected)}>▶ Смотреть</button>
      <Download key={fileKey(selected)} number={number} choice={selected} />
    </div>
  </div>
}

function FilmFiles({ card, play }) {
  const files = filmFiles(card)
  if (!files.length) return null
  return <section id="catalog-files" className="mx-4 mt-6 scroll-mt-16 space-y-3">
    <h2 className="text-base font-bold">Озвучки</h2>
    <FilePicker number={card.number} files={files} play={play} />
  </section>
}

function Episode({ number, episode, onToggle, disabled, play }) {
  const [open, setOpen] = useState(false)
  const available = !!episode.variants?.length
  return <div className="border-t border-edge/60">
    <div className="flex items-center justify-between">
      <button disabled={!available} aria-expanded={open} onClick={() => setOpen(!open)}
        className="flex min-w-0 flex-1 items-center gap-2 px-4 py-3 text-left text-sm">
        <span className="min-w-0 flex-1 break-words">{episode.title}</span>
        {available && <span className="shrink-0 text-xs text-glow">Озвучки {open ? '▴' : '▾'}</span>}
      </button>
      <button disabled={disabled} aria-pressed={episode.watched} aria-label={'Просмотрено · ' + episode.title}
        onClick={() => onToggle(episode)} className="size-12 shrink-0 text-lg">
        {episode.watched ? '✅' : '⬜'}
      </button>
    </div>
    {open && available && <div className="p-2 pt-0"><FilePicker number={number} files={episode.variants} play={play} /></div>}
  </div>
}

function ActorPortrait({ name, photo }) {
  const [failed, setFailed] = useState(false)
  const initials = name.split(/\s+/).slice(0, 2).map(part => part[0]).join('').toUpperCase()
  return (
    <span aria-hidden="true"
      className="poster-shine flex size-20 items-center justify-center overflow-hidden rounded-full border border-edge text-xl font-bold text-white/75 transition-colors group-hover:border-neon group-focus-visible:border-glow sm:size-24">
      {photo && !failed ? (
        <img src={photo} alt="" draggable={false} loading="lazy" decoding="async" referrerPolicy="no-referrer"
          onError={() => setFailed(true)} className="size-full object-cover object-[50%_35%]" />
      ) : initials}
    </span>
  )
}

function Cast({ cast, onActor }) {
  if (!cast?.length) return null
  return (
    <ScrollRail title="В ролях">
      {cast.map(({ name, role, photo_url }) => (
        <button key={name} type="button" onClick={() => onActor(name)}
          className="group flex w-26 shrink-0 cursor-inherit flex-col items-center rounded-xl py-1 text-center focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-glow sm:w-30">
          <ActorPortrait key={photo_url} name={name} photo={photo_url} />
          <span className="mt-2 line-clamp-2 w-full text-sm leading-tight font-semibold wrap-anywhere">{name}</span>
          {role && <span className="mt-1 line-clamp-2 w-full text-xs leading-tight text-white/60 wrap-anywhere">{role}</span>}
        </button>
      ))}
    </ScrollRail>
  )
}

function formatScore(value) {
  return value.toLocaleString('ru-RU', { maximumFractionDigits: 1 })
}

function Rating({ rating, onSet, busy }) {
  if (!rating) return null
  return (
    <section className="mx-4 mt-5 max-w-lg rounded-xl border border-edge bg-panel p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-bold">Ваша оценка</h2>
        {rating.mine !== null && (
          <button type="button" disabled={busy} onClick={() => onSet(null)}
            className="text-xs text-white/65 underline disabled:opacity-40">Снять оценку</button>
        )}
      </div>
      <div role="group" aria-label="Оценка от 1 до 10" className="mt-2 grid grid-cols-5 gap-1.5 sm:grid-cols-10">
        {Array.from({ length: 10 }, (_, index) => index + 1).map((score) => (
          <button key={score} type="button" disabled={busy} aria-pressed={rating.mine === score}
            aria-label={score + ' из 10'} onClick={() => onSet(score)}
            className={'min-h-10 rounded-lg border px-1 text-center text-sm font-semibold disabled:opacity-55 ' +
              (rating.mine === score ? 'border-neon bg-neon/35' : 'border-edge bg-ink text-white/75')}>
            {score}
          </button>
        ))}
      </div>
      <p className="mt-2 text-xs text-white/60" aria-live="polite">
        {rating.count ? 'Средняя оценка зрителей ' + formatScore(rating.average) + ' из 10 · Голосов ' + rating.count :
          'Оценок зрителей пока нет'}
      </p>
    </section>
  )
}

function BulkButton({ card, onBulk }) {
  if (!onBulk || !['movie', 'series'].includes(card.content_type)) return null
  return (
    <button type="button" onClick={() => onBulk(card)}
      className="mx-4 mt-3 flex w-[calc(100%-2rem)] items-center gap-3 rounded-xl border border-neon/60 bg-neon/15 px-4 py-3 text-left">
      <svg aria-hidden="true" width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="shrink-0 text-violet-300">
        <path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
      </svg>
      <span className="flex-1">
        <span className="block text-sm font-bold">Массовая выгрузка</span>
        <span className="mt-0.5 block text-xs text-white/65">
          {card.content_type === 'series' ? 'Все сезоны и серии' : 'Выбрать озвучки и качество'}
        </span>
      </span>
      <span aria-hidden="true" className="text-lg text-violet-300">→</span>
    </button>
  )
}

export function ExternalProject({ selection, onClose, onActor, onBulk, onOpen }) {
  const [card, setCard] = useState(null)
  const [error, setError] = useState('')
  const [, kind, id] = selection.split(':')
  useEffect(() => {
    let current = true
    api.project(kind, id).then((value) => {
      if (current) setCard(value)
    }).catch((e) => {
      if (current) setError(e.message)
    })
    return () => { current = false }
  }, [kind, id])
  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
      className="fixed inset-0 z-40 overflow-y-auto bg-ink pb-8">
      <div className="sticky top-0 z-10 bg-ink px-3 py-3">
        <button onClick={onClose} className="rounded-full border border-edge bg-panel px-3 py-1.5 text-sm">←</button>
      </div>
      {error && <ErrorBox text={error} />}
      {!error && !card && <Spinner />}
      {card && (
        <>
          <div className="flex gap-4 px-4">
            <Cover item={card} className="w-32 shrink-0 self-start" />
            <div className="min-w-0">
              <h1 className="text-lg font-extrabold">{card.title}</h1>
              <p className="text-sm text-white/60">
                {kind === 'series' ? 'Сериал' : 'Фильм'}{card.year ? ' · ' + card.year : ''}{card.age_rating && ' · ' + card.age_rating} · Вне каталога
              </p>
              {card.tmdb_rating != null &&
                <p className="mt-1 text-sm text-glow">TMDB {formatScore(card.tmdb_rating)} из 10</p>}
              {card.description && <p className="mt-2 text-sm text-white/75">{card.description}</p>}
            </div>
          </div>
          <ProjectActions card={card} onOpen={onOpen} />
          <BulkButton card={card} onBulk={onBulk} />
          <Cast cast={card.cast} onActor={onActor} />
        </>
      )}
    </motion.div>
  )
}

export default function Movie({ number, botUsername, onClose, onOpen, onActor, onBulk }) {
  const openPlayer = useContext(OpenPlayer)
  const [card, setCard] = useState(null)
  const [error, setError] = useState('')
  const [cast, setCast] = useState([])

  const load = () => {
    setError('')
    api.movie(number).then(setCard).catch((e) => setError(e.message))
  }

  useEffect(load, [number])

  const canView = card?.age_allowed
  useEffect(() => {
    if (!canView) return
    let current = true
    api.movieCast(number).then((value) => {
      if (current) setCast(value.cast)
    }).catch(() => {
      if (current) setCast([])
    })
    return () => { current = false }
  }, [number, canView])

  const [busy, setBusy] = useState(false)

  const save = async (action) => {
    setBusy(true)
    setError('')
    try {
      await action()
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  const toggleWish = () => save(async () => {
    const value = await api.toggleWish(number, !card.wishlist)
    setCard((current) => ({ ...current, wishlist: value.wishlist }))
  })

  const react = (state) => save(async () => {
    const value = await api.feedback(number, card.feedback === state ? null : state)
    setCard((current) => ({ ...current, feedback: value.feedback }))
  })

  const rate = (score) => save(async () => {
    const value = await api.rate(number, score)
    setCard((current) => ({ ...current, rating: value.rating }))
  })

  const markWatched = (kind, id, enabled) => save(async () => {
    await api.watched(kind, id, enabled)
    setCard(await api.movie(number))
  })

  const toggleSeason = (group) => {
    const done = group.total > 0 && group.watched_count === group.total
    return markWatched('s', group.id, !done)
  }

  const link = botUsername ? 'https://t.me/' + botUsername + '?start=movie_' + number : null
  const start = card?.age_allowed ? startPoint(card) : null
  const play = choice => openPlayer({ card, choice, refresh: load })

  return (
    <motion.div
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
      className="fixed inset-0 z-40 overflow-y-auto bg-ink pb-8"
    >
      {error && <div className="p-4"><ErrorBox text={error} onRetry={load} /></div>}
      {!error && !card && <Spinner />}
      {card && (
        <>
          <div className="sticky top-0 z-10 flex items-center gap-3 bg-ink/85 px-3 py-3 backdrop-blur">
            <button onClick={onClose} className="rounded-full border border-edge bg-panel px-3 py-1.5 text-sm">←</button>
            <h1 className="line-clamp-1 text-base font-bold">{card.title}</h1>
          </div>

          <div className="flex gap-4 px-4">
            <Cover item={card} className="w-32 shrink-0 self-start" />
            <div className="min-w-0 pt-1">
              <p className="text-lg font-extrabold leading-tight">{card.title}</p>
              <p className="mt-1 text-sm text-white/60">
                {card.content_type === 'series' ? 'Сериал' : 'Фильм'}
                {card.age_rating ? ' · ' + card.age_rating : ''}
                {(card.kp || card.imdb) ? ' · KP ' + (card.kp || '—') + ' / IMDb ' + (card.imdb || '—') : ''}
              </p>
              {card.tmdb_rating != null &&
                <p className="mt-1 text-sm text-glow">TMDB {formatScore(card.tmdb_rating)} из 10</p>}
              {card.description && <p className="mt-2 line-clamp-4 text-sm text-white/70">{card.description}</p>}
            </div>
          </div>

          <fieldset disabled={busy} className="mt-4 flex flex-wrap gap-2 px-4">
            <Action active={card.wishlist} onClick={toggleWish}>
              {card.wishlist ? '❤️ В желаемом' : '🤍 В желаемое'}
            </Action>
            <Action active={card.feedback === 'liked'} onClick={() => react('liked')}>
              👍 Нравится
            </Action>
            <Action active={card.feedback === 'disliked'} tone="warn" onClick={() => react('disliked')}>
              👎 Не нравится
            </Action>
            {card.age_allowed && card.content_type !== 'series' && (
              <Action active={card.watched} onClick={() => markWatched('f', number, !card.watched)}>
                {card.watched ? '✅ Просмотрено' : 'Отметить просмотренным'}
              </Action>
            )}
            {card.trailer && <Action onClick={() => openExternal(card.trailer)}>🎞 Трейлер</Action>}
          </fieldset>

          {start && <div className="mx-4 mt-3">
            <button className="kt-watch" onClick={() => play(start.choice)}>
              ▶ {start.elapsed ? 'Продолжить с ' + formatTime(start.elapsed) : 'Смотреть в приложении'}
            </button>
            {start.episode.seasonTitle && <p className="mt-1 text-center text-xs text-white/65">
              {start.episode.seasonTitle} · {start.episode.title}
            </p>}
          </div>}
          {card.age_allowed && link && (
            <button type="button" onClick={() => openExternal(link)} className="mx-4 mt-2 block w-[calc(100%-2rem)] rounded-xl border border-edge py-2.5 text-sm font-semibold text-white/75">
              ▶️ Смотреть в Telegram-боте
            </button>
          )}

          {card.age_allowed && <ProjectActions card={card} onOpen={next => {
            if (next !== number) return onOpen(next)
            save(async () => {
              setCard(await api.movie(number))
              requestAnimationFrame(() => document.getElementById('catalog-files')?.scrollIntoView({ block: 'start' }))
            })
          }} />}
          <BulkButton card={card} onBulk={onBulk} />

          {card.age_allowed && <Rating rating={card.rating} onSet={rate} busy={busy} />}
          {card.age_allowed && <Cast cast={cast} onActor={onActor} />}

          {!card.age_allowed && (
            <p className="mx-4 mt-3 rounded-xl border border-warn/40 bg-warn/10 p-3 text-sm">
              Материал старше вашего возрастного лимита. Изменить лимит можно в профиле.
            </p>
          )}

          {card.age_allowed && card.content_type === 'movie' && <FilmFiles card={card} play={play} />}
          {card.age_allowed && card.content_type === 'series' && card.groups.length > 0 && (
            <section id="catalog-files" className="mt-6 scroll-mt-16">
              <h2 className="px-4 text-base font-bold">Сезоны</h2>
              {card.groups.map((group) => (
                <div key={group.id} className="mt-3 overflow-hidden rounded-2xl border border-edge bg-panel/60">
                  <div className="flex items-center justify-between gap-2 px-4 py-3">
                    <span className="text-sm font-semibold">{group.name}</span>
                    {group.total !== undefined && (
                      <button disabled={busy} onClick={() => toggleSeason(group)} className="text-xs text-glow">
                        {group.watched_count}/{group.total} · {group.watched_count === group.total && group.total ? 'снять' : 'отметить сезон'}
                      </button>
                    )}
                  </div>
                  {group.episodes.map(episode => (
                    <Episode key={episode.id} number={number} episode={episode} disabled={busy} play={play}
                      onToggle={item => markWatched('e', item.id, !item.watched)} />
                  ))}
                </div>
              ))}
            </section>
          )}

          {card.similar.length > 0 && (
            <section className="mt-7 pb-10">
              <h2 className="mb-3 px-4 text-base font-bold">Похожее</h2>
              <Grid items={card.similar} onOpen={onOpen} />
            </section>
          )}
        </>
      )}
    </motion.div>
  )
}
