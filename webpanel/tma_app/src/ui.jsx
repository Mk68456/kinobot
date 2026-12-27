import { Children, useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { api } from './api'

export function Spinner() {
  return (
    <div className="flex justify-center py-10">
      <div className="h-8 w-8 animate-spin rounded-full border-2 border-edge border-t-neon" />
    </div>
  )
}

export function ErrorBox({ text, onRetry }) {
  return (
    <div className="mx-4 rounded-2xl border border-warn/40 bg-warn/10 p-4 text-sm">
      {text}
      {onRetry && (
        <button onClick={onRetry} className="ml-2 font-semibold text-warn">Повторить</button>
      )}
    </div>
  )
}

function grade(item) {
  return item.kp || item.imdb || (item.tmdb_rating != null ? 'TMDB ' + item.tmdb_rating.toFixed(1) : null)
}

const pendingPosters = new Map()

function PosterImage({ item }) {
  const [sources, setSources] = useState(() => item.poster ? [item.poster] : [])
  const [index, setIndex] = useState(0)
  const { number, poster, title } = item
  const needsLookup = index >= (poster ? 1 : 0)
  useEffect(() => {
    if (!needsLookup || typeof number !== 'number' || item.age_allowed === false) return
    let active = true
    if (!pendingPosters.has(number)) {
      pendingPosters.set(number, api.moviePosters(number).finally(() => pendingPosters.delete(number)))
    }
    pendingPosters.get(number).then(({ posters }) => {
      if (active) setSources(current => [...new Set([...current, ...posters])])
    }).catch(() => {})
    return () => { active = false }
  }, [needsLookup, number, item.age_allowed])
  if (sources[index]) {
    return <img src={sources[index]} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer"
      onError={() => setIndex(i => i + 1)} className="h-full w-full object-cover" />
  }
  return <div className="flex h-full items-center justify-center p-2 text-center text-xs text-white/60">{title}</div>
}

export function Cover({ item, className = '' }) {
  return (
    <div className={'aspect-2/3 overflow-hidden rounded-xl border border-edge/70 poster-shine ' + className}>
      <PosterImage key={item.number + ':' + item.poster} item={item} />
    </div>
  )
}

export function Poster({ item, onOpen, width = 'w-32', rank }) {
  const mark = grade(item)
  const local = typeof item.number === 'number'
  return (
    <button onClick={() => onOpen(item.number)} className={width + ' min-w-0 shrink-0 self-start text-left'}>
      <div className="relative aspect-2/3 overflow-hidden rounded-xl border border-edge/70 poster-shine">
        <PosterImage key={item.number + ':' + item.poster} item={item} />
        {rank && (
          <>
            <span className="absolute left-2 top-2 rounded-lg bg-ink/85 px-2 py-1 text-xs font-black text-white">#{rank}</span>
            <span className="absolute inset-x-0 bottom-0 flex items-center gap-1.5 bg-gradient-to-t from-black via-black/80 to-transparent px-2.5 pt-6 pb-2.5 text-[11px] font-semibold">
              <span className={'size-1.5 rounded-full ' + (local ? 'bg-glow' : 'bg-violet-400')} />
              {local ? 'В каталоге' : 'По запросу'}
            </span>
          </>
        )}
        {!rank && mark && (
          <span className="absolute left-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[11px] font-bold text-glow">
            {mark}
          </span>
        )}
        {!rank && item.content_type === 'series' && (
          <span className="absolute right-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[10px] text-white/70">
            Сериал
          </span>
        )}
      </div>
      <p className="mt-1.5 line-clamp-2 text-xs leading-tight text-white/85">{item.title}{item.year ? ' (' + item.year + ')' : ''}</p>
    </button>
  )
}

export function ScrollRail({ title, action, controls, children }) {
  const count = Children.count(children)
  const track = useRef(null)
  const drag = useRef(null)
  const dragged = useRef(false)
  const [edges, setEdges] = useState({ left: false, right: false })
  const sync = () => {
    const node = track.current
    // A queued resize may arrive after React has detached the rail.
    if (!node) return
    setEdges({ left: node.scrollLeft > 2, right: node.scrollLeft + node.clientWidth < node.scrollWidth - 2 })
  }

  useEffect(() => {
    if (!track.current) return
    const resize = new ResizeObserver(sync)
    resize.observe(track.current)
    sync()
    return () => resize.disconnect()
  }, [count])

  const scroll = (direction) => {
    const node = track.current
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    node.scrollBy({ left: direction * node.clientWidth * 0.85, behavior: reducedMotion ? 'instant' : 'smooth' })
  }

  const endDrag = () => { drag.current = null }
  return (
    <section className="mt-6">
      <div className="mb-2 flex items-center justify-between gap-2 px-4">
        <h2 className="text-sm font-bold min-[360px]:text-base">{title}</h2>
        <div className="flex shrink-0 items-center gap-1 min-[360px]:gap-2">
          {action}
          {(edges.left || edges.right) && [-1, 1].map(direction => (
            <button type="button" key={direction}
              aria-label={direction < 0 ? 'Прокрутить влево: ' + title : 'Прокрутить вправо: ' + title}
              className="h-8 w-8 rounded-full border border-edge bg-panel disabled:opacity-30"
              disabled={direction < 0 ? !edges.left : !edges.right}
              onClick={() => scroll(direction)}>{direction < 0 ? '←' : '→'}</button>
          ))}
        </div>
      </div>
      {controls}
      <div ref={track} aria-label={title} tabIndex={0} role="group" onScroll={sync}
        className={'no-scrollbar flex gap-3 overflow-x-auto overscroll-x-contain px-4 pb-1 select-none ' +
          (edges.left || edges.right ? 'cursor-grab active:cursor-grabbing' : '')}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return
          e.preventDefault()
          scroll(e.key === 'ArrowLeft' ? -1 : 1)
        }}
        onDragStart={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          dragged.current = false
          if (e.pointerType === 'mouse' && e.button === 0) {
            drag.current = { x: e.clientX, start: e.currentTarget.scrollLeft }
          }
        }}
        onPointerMove={(e) => {
          if (!drag.current || !(e.buttons & 1)) return
          const delta = e.clientX - drag.current.x
          if (!dragged.current && Math.abs(delta) < 6) return
          if (!dragged.current) e.currentTarget.setPointerCapture(e.pointerId)
          dragged.current = true
          e.currentTarget.scrollLeft = drag.current.start - delta
        }}
        onPointerLeave={() => { if (!dragged.current) endDrag() }}
        onPointerUp={endDrag} onPointerCancel={endDrag} onLostPointerCapture={endDrag}
        onClickCapture={(e) => {
          if (dragged.current && e.detail !== 0) {
            e.preventDefault()
            e.stopPropagation()
            dragged.current = false
          }
        }}>
        {children}
      </div>
    </section>
  )
}

export function Rail({ title, items, onOpen, action }) {
  if (!items?.length) return null
  return (
    <ScrollRail title={title} action={action}>
      {items.map((item) => <Poster key={item.number} item={item} onOpen={onOpen} />)}
    </ScrollRail>
  )
}

export function Grid({ items, onOpen }) {
  return (
    <div className="grid grid-cols-3 gap-3 px-4">
      {items.map((item) => (
        <motion.div key={item.number} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}>
          <Poster item={item} onOpen={onOpen} width="w-full" />
        </motion.div>
      ))}
    </div>
  )
}
