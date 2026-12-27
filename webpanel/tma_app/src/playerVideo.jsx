import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from './api'
import { formatTime } from './playerModel'
import { Control, Icon } from './playerIcons'

export default function PlayerVideo({ media, videoRef, callbacks, preferences, wide, setWide, menu, open,
  poster, title, next, auto, message, announce }) {
  const [playing, setPlaying] = useState(false)
  const [visible, setVisible] = useState(true)
  const [waiting, setWaiting] = useState(true)
  const [failure, setFailure] = useState('')
  const [pos, setPos] = useState({ time: 0, duration: 0, buffered: 0 })
  const [attempt, setAttempt] = useState(0)
  const [muted, setMuted] = useState(false)
  const hideTimer = useRef(null)
  const tap = useRef({})
  const retryAt = useRef(null)
  const flush = useRef(null)
  const latest = useRef()
  latest.current = { preferences, callbacks }
  const { speed } = preferences
  const { time, duration, buffered } = pos

  const show = () => {
    clearTimeout(hideTimer.current)
    setVisible(true)
    if (playing && !menu) hideTimer.current = setTimeout(() => setVisible(false), 3200)
  }
  useEffect(() => {
    show()
    return () => clearTimeout(hideTimer.current)
  }, [playing, menu, wide, media])
  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = speed
  }, [speed, videoRef])

  // Release the previous stream before the video element leaves the page.
  useLayoutEffect(() => {
    const video = videoRef.current
    const controller = new AbortController()
    let alive = true
    let currentSession, lastSave = 0, sequence = 0, lastPayload
    let target = retryAt.current ?? media.offset
    let resume = media.autoplay
    let initialized = false
    let restoring = false
    let renewing = false
    let hasPlayed = false
    let finished = false
    let recoveryTried = false
    let loadingTimer
    retryAt.current = null
    setFailure('')
    setWaiting(true)
    setPlaying(false)
    setPos({ time: 0, duration: 0, buffered: 0 })

    const save = (ended = false) => {
      if (!currentSession || !initialized || restoring || !hasPlayed || finished || !isFinite(video.duration) || !video.duration) return
      const elapsed = Math.floor(video.currentTime)
      const length = Math.ceil(video.duration)
      const signature = [currentSession.key, elapsed, ended].join('/')
      if (lastPayload === signature) return
      lastPayload = signature
      lastSave = Date.now()
      const data = { key: currentSession.key, duration: length, elapsed: ended ? length : elapsed, ended, sequence: ++sequence }
      latest.current.callbacks.save(media.episode.id, data)
    }
    flush.current = save
    const update = () => {
      if (!initialized || !Number.isFinite(video.duration)) return
      let buffer = 0
      for (let i = 0; i < video.buffered.length; i++) {
        if (video.buffered.start(i) <= video.currentTime && video.currentTime <= video.buffered.end(i)) buffer = video.buffered.end(i)
      }
      setPos({ time: video.currentTime, duration: video.duration, buffered: buffer })
      if (!video.paused && Date.now() - lastSave >= 20000) save()
    }
    const fail = text => {
      if (!alive) return
      clearTimeout(loadingTimer)
      setFailure(text)
      setWaiting(false)
      setPlaying(false)
      setVisible(true)
    }
    const request = async () => {
      clearTimeout(loadingTimer)
      renewing = true
      try {
        const session = await api.player(media.request, controller.signal)
        if (!alive) return
        currentSession = session
        initialized = false
        sequence = 0
        target = target ?? session.elapsed
        video.src = session.url
        loadingTimer = setTimeout(() => {
          if (!alive || initialized || document.hidden) return
          if (!recoveryTried) {
            recoveryTried = true
            request()
          } else {
            video.pause()
            fail('Видео долго загружается. Проверьте соединение и повторите попытку.')
          }
        }, 12000)
        video.playbackRate = latest.current.preferences.speed
        if (resume) {
          video.play().catch(error => {
            if (alive && error.name === 'NotAllowedError') {
              clearTimeout(loadingTimer)
              setPlaying(false)
              setWaiting(false)
              setVisible(true)
            }
          })
        } else video.load()
      } catch (e) { fail(e.message) } finally { renewing = false }
    }
    const onError = () => {
      if (!alive || renewing) return
      if (video.error?.code !== 3 && !recoveryTried) {
        recoveryTried = true
        if (initialized) target = video.currentTime || target
        setWaiting(true)
        request()
      } else fail('Не удалось воспроизвести файл. Попробуйте другое качество или скачайте видео.')
    }
    const onMeta = () => {
      if (!currentSession) return
      clearTimeout(loadingTimer)
      if (video.paused) setWaiting(false)
      restoring = target > 0 && target < video.duration - 1
      if (restoring) video.currentTime = target
      video.playbackRate = latest.current.preferences.speed
      initialized = true
      // Selecting another track while paused also changes the preferred file on resume.
      if (media.offset > 0 && !media.autoplay) hasPlayed = true
      update()
    }
    const onPlaying = () => {
      hasPlayed = true
      resume = true
      finished = false
      setPlaying(true)
      setWaiting(false)
      setFailure('')
      update()
    }
    const onPause = () => {
      setPlaying(false)
      if (!video.ended && !video.error && !renewing) { resume = false; save() }
    }
    const onEnd = () => {
      save(true)
      finished = true
      setPlaying(false)
      setVisible(true)
      latest.current.callbacks.ended()
    }
    const onBackground = () => {
      if (document.hidden) { save(); video.pause() }
    }
    const events = {
      loadedmetadata: onMeta, timeupdate: update, progress: update, playing: onPlaying, pause: onPause,
      ended: onEnd, error: onError, waiting: () => setWaiting(true), canplay: () => setWaiting(false),
      seeked: () => {
        // WebKit can complete its first seek at zero while loading a replacement file.
        const retry = restoring && target > 1 && video.currentTime < 1
        restoring = false
        if (retry) { video.currentTime = target; return }
        setWaiting(false)
        update()
        if (video.paused && !video.ended) save()
      },
      volumechange: () => setMuted(video.muted),
    }
    Object.entries(events).forEach(([name, fn]) => video.addEventListener(name, fn))
    document.addEventListener('visibilitychange', onBackground)
    const pageHide = () => save()
    window.addEventListener('pagehide', pageHide)
    request()
    return () => {
      save()
      alive = false
      clearTimeout(loadingTimer)
      flush.current = null
      clearTimeout(tap.current.timer)
      controller.abort()
      document.removeEventListener('visibilitychange', onBackground)
      window.removeEventListener('pagehide', pageHide)
      Object.entries(events).forEach(([name, fn]) => video.removeEventListener(name, fn))
      video.pause()
      video.removeAttribute('src')
      video.load()
    }
  }, [media, attempt, videoRef])

  const toggle = () => {
    const v = videoRef.current
    if (!v.src) return
    if (v.paused) v.play().catch(() => setVisible(true))
    else v.pause()
    show()
  }
  const seek = t => {
    const v = videoRef.current
    if (duration) {
      v.currentTime = Math.max(0, Math.min(t, duration))
      setPos(prev => ({ ...prev, time: v.currentTime }))
    }
    show()
  }
  const jump = n => { seek(videoRef.current.currentTime + n); announce((n > 0 ? '+' : '−') + Math.abs(n) + ' с') }
  const surface = event => {
    if (!event.detail) { show(); return }
    const bounds = event.currentTarget.getBoundingClientRect()
    const where = (event.clientX - bounds.left) / bounds.width
    const side = where < .36 ? -1 : where > .64 ? 1 : 0
    clearTimeout(tap.current.timer)
    if (side && side === tap.current.side && Date.now() - tap.current.at < 310) {
      jump(10 * side)
      tap.current = {}
    } else {
      tap.current = { side, at: Date.now(), timer: setTimeout(() => {
        if (visible) setVisible(false)
        else show()
      }, side ? 305 : 0) }
    }
  }
  useEffect(() => {
    const onKey = e => {
      if (menu || failure || e.target.tagName === 'INPUT' || e.altKey || e.ctrlKey || e.metaKey) return
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); jump(e.key === 'ArrowLeft' ? -10 : 10) }
      if (e.code === 'Space' && !e.target.closest?.('button')) { e.preventDefault(); toggle() }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  return <div className="kt-view" inert={!!menu}>
    <div className="kt-video" onMouseMove={e => { if (e.movementX || e.movementY) show() }}>
      <video ref={videoRef} playsInline preload="metadata" poster={poster || undefined} aria-label={title} />
      <button type="button" className="kt-surface" onClick={surface}
        aria-label={visible ? 'Скрыть управление' : 'Показать управление'} />
      <div className="kt-overlay" hidden={!visible && !failure}>
        {wide && <div className="kt-wide-title">
          <Control icon="back" label="К плееру" onClick={() => setWide(false)} /><span>{title}</span>
        </div>}
        {!failure && <div className="kt-transport">
          <Control icon="replay" className="kt-ten" label="Назад на 10 секунд" onClick={() => jump(-10)}><b>10</b></Control>
          {waiting ? <div className="kt-spinner" role="status" aria-label="Загрузка видео" /> :
            <Control className="kt-play" icon={playing ? 'pause' : 'play'} label={playing ? 'Пауза' : 'Воспроизвести'} onClick={toggle} />}
          <Control icon="replay" className="kt-ten" data-do="forward" label="Вперёд на 10 секунд" onClick={() => jump(10)}><b>10</b></Control>
        </div>}
        <div className="kt-bottom">
          <div className="kt-timeline">
            <div className="kt-track" style={{ '--buffer': (duration ? 100 * buffered / duration : 0) + '%',
              '--progress': (duration ? 100 * time / duration : 0) + '%' }}><div /></div>
            <input type="range" min="0" max={duration || 1} value={time} step="0.1" disabled={!duration}
              aria-label="Позиция воспроизведения" aria-valuetext={formatTime(time) + ' из ' + formatTime(duration)}
              onChange={e => seek(Number(e.target.value))} onPointerUp={() => flush.current?.()} />
          </div>
          <div className="kt-toolbar">
            <Control icon={muted ? 'mute' : 'sound'} label={muted ? 'Включить звук' : 'Выключить звук'}
              onClick={() => { videoRef.current.muted = !muted; show() }} />
            <span className="kt-time"><strong>{formatTime(time)}</strong> / {formatTime(duration)}</span>
            <span className="kt-spacer" />
            <button type="button" className="kt-icon kt-rate" onClick={() => open('speed')} aria-label="Скорость">{String(speed).replace('.', ',')}×</button>
            <Control icon="settings" label="Настройки воспроизведения" onClick={() => open('options')} />
            <Control icon={wide ? 'shrink' : 'expand'} label={wide ? 'Выйти из полноэкранного режима' : 'На весь экран'}
              onClick={() => setWide(!wide)} />
          </div>
        </div>
      </div>
      {failure && <div className="kt-failure" role="alert">
        <p>{failure}</p>
        <button onClick={() => {
          retryAt.current = time || media.offset
          setAttempt(n => n + 1)
        }}>Повторить</button>
        {wide && <button onClick={() => setWide(false)}>К плееру</button>}
      </div>}
      {!failure && !visible && next && duration > 0 && duration - time <= 15 &&
        <button className="kt-autonext" onClick={next}>
          Следующая серия{auto ? ' · ' + Math.ceil(duration - time) + ' с' : ''} <Icon name="next" />
        </button>}
      {message && <div className="kt-toast" role="status">{message}</div>}
    </div>
  </div>
}
