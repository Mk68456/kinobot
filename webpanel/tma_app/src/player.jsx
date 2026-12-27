import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import { Download } from './orders'
import { bestMatch, fileKey, formatTime, playlist, qualityLabel, voiceLabel } from './playerModel'
import PlayerVideo from './playerVideo'
import { playbackTime } from './playerClips'
import { Control, Icon } from './playerIcons'
import './player.css'

const speedLabel = speed => String(speed).replace('.', ',') + '×'
// Retain successful fallback choices only for this Mini App session. Never store stream keys.
const compatibleFiles = new Set()
const knownMode = media => compatibleFiles.has(JSON.stringify(media.request)) ? 'manual' : ''
const titles = { voice: 'Озвучка', quality: 'Качество', season: 'Выберите сезон', speed: 'Скорость', options: 'Настройки' }

function createMedia(episode, file, card, job, offset, autoplay = true) {
  const request = card ? { number: card.number, entry: file.entry, variant: file.variant } : { job: job.id }
  return { episode, file, request, offset, autoplay }
}

function EpisodeList({ episodes, selected, art, checkpoints, onSelect }) {
  const active = useRef(null)
  useEffect(() => {
    const row = active.current
    if (row) row.parentElement.scrollTop = Math.max(0, row.offsetTop - row.offsetHeight)
  }, [selected.id, episodes[0]?.id])
  return <div className="kt-episodes">
    {episodes.map(ep => {
      const current = ep.id === selected.id
      const info = art[ep.id]
      const point = checkpoints[ep.id]
      const watched = point?.ended ?? ep.watched
      const percent = point?.elapsed ? 100 * point.elapsed / point.duration : watched ? 100 : 0
      const duration = point?.duration ? formatTime(point.duration) : info?.minutes ? info.minutes + ' мин' : ''
      const subtitle = [current ? 'Сейчас' : watched ? 'Просмотрено' : point?.elapsed ? 'С ' + formatTime(point.elapsed) : '', duration]
      return <button key={ep.id} ref={current ? active : null} aria-current={current} className="kt-ep" onClick={() => onSelect(ep)}>
        <span className="kt-thumb">
          <Icon name="play" />
          {info?.image && <img alt="" loading="lazy" src={info.image} referrerPolicy="no-referrer"
            onError={e => { e.currentTarget.hidden = true }} />}
          <span style={{ width: percent + '%' }} />
        </span>
        <span className="kt-copy"><strong>{ep.title}{info?.title && info.title !== ep.title ? ' · ' + info.title : ''}</strong>
          <small>{subtitle.filter(Boolean).join(' · ')}</small></span>
        <i className={watched ? 'kt-seen' : ''}><Icon name={current ? 'bars' : watched ? 'check' : 'play'} /></i>
      </button>
    })}
  </div>
}

function useScreen(root, backRef, menu, open, onClose) {
  const [wide, setWide] = useState(false)
  const owns = useRef(false)
  const tg = window.Telegram?.WebApp
  const exit = () => {
    if (document.fullscreenElement === root.current && document.fullscreenElement) document.exitFullscreen?.().catch(() => {})
    if (owns.current) { owns.current = false; tg?.exitFullscreen?.() }
    setWide(false)
  }
  const expand = async enable => {
    if (!enable) return exit()
    setWide(true)
    if (document.fullscreenEnabled && root.current?.requestFullscreen) {
      try { await root.current.requestFullscreen(); return } catch { /* use Telegram or the app viewport */ }
    }
    if (root.current && tg?.isVersionAtLeast?.('8.0') && tg.requestFullscreen && !tg.isFullscreen) {
      try { owns.current = true; tg.requestFullscreen() } catch { owns.current = false }
    }
  }
  useEffect(() => {
    const node = root.current
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const swipes = tg?.isVersionAtLeast?.('7.7') && tg?.isVerticalSwipesEnabled
    if (swipes) tg.disableVerticalSwipes?.()
    const changed = () => { if (!document.fullscreenElement) setWide(false) }
    const telegramChanged = () => {
      if (owns.current && !tg.isFullscreen) { owns.current = false; setWide(false) }
    }
    const failed = () => { owns.current = false }
    document.addEventListener('fullscreenchange', changed)
    tg?.onEvent?.('fullscreenChanged', telegramChanged)
    tg?.onEvent?.('fullscreenFailed', failed)
    return () => {
      document.body.style.overflow = previous
      document.removeEventListener('fullscreenchange', changed)
      tg?.offEvent?.('fullscreenChanged', telegramChanged)
      tg?.offEvent?.('fullscreenFailed', failed)
      if (swipes) tg.enableVerticalSwipes?.()
      if (document.fullscreenElement === node && node) document.exitFullscreen?.().catch(() => {})
      if (owns.current) tg?.exitFullscreen?.()
    }
  }, [root, tg])
  useEffect(() => {
    backRef.current = () => {
      if (menu) open('')
      else if (wide) exit()
      else onClose()
    }
    const escape = e => { if (e.key === 'Escape') backRef.current?.() }
    document.addEventListener('keydown', escape)
    return () => { document.removeEventListener('keydown', escape); backRef.current = null }
  })
  return [wide, expand]
}

function PlayerBody({ source, card, backRef, onClose }) {
  const { job } = source
  const entries = useMemo(() => card ? playlist(card) : [{
    id: 0, title: job.title, files: [{ entry: 0, variant: 0, voice: job.voice, quality: job.quality }],
  }], [card, job])
  const [media, setMedia] = useState(() => {
    const choice = source.choice || job?.play_choice
    const ep = entries.find(e => choice && e.files.some(f => fileKey(f) === fileKey(choice))) || entries[0]
    const file = ep.files.find(f => choice && fileKey(f) === fileKey(choice)) || ep.files[0]
    return createMedia(ep, file, card, job)
  })
  const { episode, file } = media
  const [preferences, setPreferences] = useState({ speed: 1, auto: true })
  const [compatibility, setCompatibility] = useState(() => knownMode(media))
  const [menu, open] = useState('')
  const [season, setSeason] = useState(episode.group)
  const [art, setArt] = useState({})
  const [message, setMessage] = useState('')
  const [wish, setWish] = useState(!!card?.wishlist)
  const [savingWish, setSavingWish] = useState(false)
  const [syncError, setSyncError] = useState(false)
  const [checkpoints, setCheckpoints] = useState(() =>
    Object.fromEntries((card?.playback || []).map(p => [p.episode, p])))
  const timer = useRef(null)
  const root = useRef(null)
  const videoRef = useRef(null)
  const pending = useRef(new Set())
  const closing = useRef(false)
  const [wide, setWide] = useScreen(root, backRef, menu, open, close)
  const series = card?.content_type === 'series'
  const groups = series ? card.groups.filter(g => g.episodes.some(e => e.variants?.length)) : []
  const activeSeason = groups.find(g => g.id === season)
  const next = entries[entries.indexOf(episode) + 1]
  const voices = [...new Set(episode.files.map(voiceLabel))]
  const qualities = episode.files.filter(f => voiceLabel(f) === voiceLabel(file))
  const heading = card?.title || job.title
  const episodeName = series ? episode.seasonTitle + ' · ' + episode.title :
    job?.season ? 'Сезон ' + job.season + ' · Серия ' + job.episode : ''
  const sub = episodeName || [card ? 'Фильм' : 'Личная выгрузка', card?.age_rating].filter(Boolean).join(' · ')

  function announce(text) {
    clearTimeout(timer.current)
    setMessage(text)
    timer.current = setTimeout(() => setMessage(''), 1900)
  }
  useEffect(() => () => clearTimeout(timer.current), [])
  useEffect(() => {
    if (activeSeason?.season_number == null) return
    const controller = new AbortController()
    api.episodeArt(card.number, activeSeason.season_number, controller.signal)
      .then(data => { if (!controller.signal.aborted) setArt(current => ({ ...current, ...data })) }).catch(() => {})
    return () => controller.abort()
  }, [activeSeason, card])
  function save(id, data) {
    if (!closing.current) setCheckpoints(current => ({ ...current, [id]: {
      elapsed: data.ended ? 0 : data.elapsed, duration: data.duration, ended: data.ended,
    } }))
    const sent = api.position(data).then(() => setSyncError(false), () => setSyncError(true))
      .finally(() => pending.current.delete(sent))
    pending.current.add(sent)
  }
  function close() {
    if (closing.current) return
    closing.current = true
    onClose()
    // Let the video cleanup enqueue its last checkpoint before refreshing the card.
    if (source.refresh) setTimeout(() => Promise.allSettled([...pending.current]).then(source.refresh), 50)
  }
  function select(ep) {
    if (!ep || ep === episode) return
    const chosen = bestMatch(ep.files, file)
    setMedia(createMedia(ep, chosen, card, job, checkpoints[ep.id]?.elapsed))
    setSeason(ep.group)
    if (voiceLabel(chosen) !== voiceLabel(file) || chosen.quality !== file.quality) {
      announce(voiceLabel(chosen) + ' · ' + qualityLabel(chosen))
    }
    open('')
  }
  function changeFile(chosen) {
    const video = videoRef.current
    if (fileKey(chosen) !== fileKey(file)) {
      const selected = createMedia(episode, chosen, card, job, playbackTime(video), !video?.paused)
      setCompatibility(knownMode(selected))
      setMedia(selected)
      announce(voiceLabel(chosen) + ' · ' + qualityLabel(chosen))
    }
    open('')
  }
  const callbacks = {
    save,
    rememberMode: () => {
      if (!compatibility) return
      compatibleFiles.add(JSON.stringify(media.request))
      if (compatibleFiles.size > 64) compatibleFiles.delete(compatibleFiles.values().next().value)
    },
    switchMode: (reason, offset, autoplay) => {
      if (!reason) compatibleFiles.delete(JSON.stringify(media.request))
      setCompatibility(reason)
      setMedia(current => ({ ...current, offset, autoplay }))
      open('')
    },
    ended: () => { if (preferences.auto && next) select(next) },
  }
  const toggleWish = async () => {
    setSavingWish(true)
    try {
      const result = await api.toggleWish(card.number, !wish)
      setWish(result.wishlist)
      announce(result.wishlist ? 'В желаемом' : 'Убрано из желаемого')
    } catch (e) { announce(e.message) } finally { setSavingWish(false) }
  }
  const renderMenu = () => {
    if (menu === 'options') return <>
      {card && <button onClick={() => open('voice')}>Озвучка<strong>{voiceLabel(file)}</strong><Icon name="right" /></button>}
      {card && <button onClick={() => open('quality')}>Качество<strong>{qualityLabel(file)}</strong><Icon name="right" /></button>}
      <button onClick={() => open('speed')}>Скорость<strong>{speedLabel(preferences.speed)}</strong><Icon name="right" /></button>
      <button role="switch" aria-checked={!!compatibility} onClick={() => {
        const video = videoRef.current
        callbacks.switchMode(compatibility ? '' : 'manual', video?.readyState ? playbackTime(video) : media.offset,
          video?.readyState ? !video.paused : true)
      }}><span>Совместимый режим<small>H.264 и AAC · до 720p</small></span><strong>{compatibility ? 'Вкл.' : 'Выкл.'}</strong></button>
      {series && <button role="switch" aria-checked={preferences.auto} onClick={() => setPreferences(p => ({ ...p, auto: !p.auto }))}>
        Автопереход<strong>{preferences.auto ? 'Вкл.' : 'Выкл.'}</strong></button>}
    </>
    if (menu === 'season') return groups.map(g => <button key={g.id} aria-pressed={g.id === season}
      onClick={() => { setSeason(g.id); open('') }}>{g.name}{g.id === season && <Icon name="check" />}</button>)
    if (menu === 'voice') return voices.map(voice => {
      const variants = episode.files.filter(f => voiceLabel(f) === voice)
      const same = variants.find(f => f.quality === file.quality)
      const active = voice === voiceLabel(file)
      return <button key={voice} aria-pressed={active} onClick={() => changeFile(active ? file : same || variants[0])}>
        <span>{voice}<small>{same ? variants.map(qualityLabel).join(' · ') : 'Смена качества на ' + qualityLabel(variants[0])}</small></span>
        {active && <Icon name="check" />}</button>
    })
    if (menu === 'quality') return qualities.map((f, index) => <button key={fileKey(f)} aria-pressed={f === file} onClick={() => changeFile(f)}>
      <span>{qualityLabel(f)}{qualities.some(other => other !== f && qualityLabel(other) === qualityLabel(f)) ? ' · ' + (index + 1) : ''}</span>
      {f === file && <Icon name="check" />}</button>)
    if (menu === 'speed') return [.75, 1, 1.25, 1.5, 2].map(speed => <button key={speed} aria-pressed={preferences.speed === speed}
      onClick={() => { setPreferences(p => ({ ...p, speed })); open('') }}>
      {speedLabel(speed)}{speed === 1 ? ' · Обычная' : ''}{speed === preferences.speed && <Icon name="check" />}</button>)
  }

  return <div id="kinotime-cinema" ref={root} role="dialog" aria-modal="true" aria-label="Плеер KinoTime">
    <article className={'kt-app' + (wide ? ' kt-wide' : '')}>
      <header className="kt-head" inert={!!menu}>
        <Control icon="back" label={source.card ? 'К карточке' : 'Закрыть плеер'} onClick={close} />
        <span className="kt-logo">Kino<span>Time</span></span>
        {card && <Control icon="bookmark" label={wish ? 'Убрать из желаемого' : 'В желаемое'}
          aria-pressed={wish} disabled={savingWish} onClick={toggleWish} />}
      </header>
      <PlayerVideo media={media} videoRef={videoRef} callbacks={callbacks} preferences={preferences} wide={wide}
        setWide={setWide} menu={menu} open={open} poster={art[episode.id]?.image || card?.poster}
        title={episodeName || heading} next={next ? () => select(next) : null} auto={preferences.auto}
        message={message} announce={announce} compatibility={compatibility} />
      <div className="kt-details" inert={!!menu}>
        <div className="kt-title">
          <div><h2>{heading}</h2><p>{sub}</p></div>
          {next && <Control icon="next" label="Следующая серия" className="kt-next" onClick={() => select(next)} />}
        </div>
        <div className="kt-options">
          {['voice','quality'].map(key => <button key={key} disabled={!card} onClick={() => open(key)}>
            <span><Icon name={key === 'voice' ? 'headphones' : 'hd'} /></span>
            <span><small>{titles[key]}</small><strong>{key === 'voice' ? voiceLabel(file) : qualityLabel(file)}</strong></span>
            {card && <i data-i="down"><Icon name="down" /></i>}
          </button>)}
        </div>
        {compatibility && <p className="kt-compatible">Совместимый режим · до 720p</p>}
        {syncError && <p className="kt-warning" role="status">Не удалось сохранить позицию просмотра.</p>}
        {series && <section className="kt-catalog">
          <div className="kt-row"><h3>Серии</h3>
            <button className="kt-select" onClick={() => open('season')}>{activeSeason?.name}<i data-i="down"><Icon name="down" /></i></button>
          </div>
          <EpisodeList episodes={entries.filter(e => e.group === season)} selected={episode} art={art}
            checkpoints={checkpoints} onSelect={select} />
        </section>}
        {!series && card?.description && <section className="kt-film">
          <div className="kt-row"><h3>О фильме</h3></div><p>{card.description}</p>
        </section>}
        <div className="kt-download">
          <Download key={fileKey(file)} choice={card ? file : undefined} number={card?.number} id={job?.id} />
        </div>
      </div>
      {menu && <div className="kt-modal">
        <button className="kt-dim" aria-label="Закрыть меню" onClick={() => open('')} />
        <section className="kt-sheet" role="dialog" aria-label={titles[menu]}>
          <div className="kt-handle" />
          <div className="kt-row"><h3>{titles[menu]}</h3><Control icon="close" label="Закрыть" onClick={() => open('')} /></div>
          <div className="kt-list">{renderMenu()}</div>
        </section>
      </div>}
    </article>
  </div>
}

export default function Player({ source, backRef, onClose }) {
  const { job } = source
  const [card, setCard] = useState(source.card || (job?.play_choice ? undefined : null))
  useEffect(() => {
    if (card !== undefined) return
    let current = true
    backRef.current = onClose
    api.movie(job.movie_number).then(value => {
      const matched = playlist(value).some(e => e.files.some(f => fileKey(f) === fileKey(job.play_choice)))
      if (current) setCard(value.age_allowed && matched ? value : null)
    }).catch(() => { if (current) setCard(null) })
    return () => { current = false }
  }, [card, job, backRef, onClose])
  if (card === undefined) return <div className="fixed inset-0 z-50 grid place-items-center bg-ink">
    <button onClick={onClose}>Открываем плеер… Отменить</button>
  </div>
  return <PlayerBody source={source} card={card} backRef={backRef} onClose={onClose} />
}
