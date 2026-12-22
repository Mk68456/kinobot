import { useState } from 'react'
import { motion } from 'framer-motion'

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
  return item.kp || item.imdb || null
}

function PosterImage({ src, title }) {
  const [failed, setFailed] = useState(false)
  if (src && !failed) {
    return <img src={src} alt="" loading="lazy" onError={() => setFailed(true)} className="h-full w-full object-cover" />
  }
  return <div className="flex h-full items-center justify-center p-2 text-center text-xs text-white/60">{title}</div>
}

export function Cover({ item, className = '' }) {
  return (
    <div className={'aspect-2/3 overflow-hidden rounded-xl border border-edge/70 poster-shine ' + className}>
      <PosterImage key={item.poster} src={item.poster} title={item.title} />
    </div>
  )
}

export function Poster({ item, onOpen, width = 'w-32' }) {
  const mark = grade(item)
  return (
    <button onClick={() => onOpen(item.number)} className={width + ' shrink-0 text-left'}>
      <div className="relative aspect-2/3 overflow-hidden rounded-xl border border-edge/70 poster-shine">
        <PosterImage key={item.poster} src={item.poster} title={item.title} />
        {mark && (
          <span className="absolute left-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[11px] font-bold text-glow">
            {mark}
          </span>
        )}
        {item.content_type === 'series' && (
          <span className="absolute right-1.5 top-1.5 rounded-md bg-black/70 px-1.5 py-0.5 text-[10px] text-white/70">
            Сериал
          </span>
        )}
      </div>
      <p className="mt-1.5 line-clamp-2 text-xs leading-tight text-white/85">{item.title}{item.year ? ' (' + item.year + ')' : ''}</p>
    </button>
  )
}

export function Rail({ title, items, onOpen, action }) {
  if (!items || !items.length) return null
  return (
    <section className="mt-6">
      <div className="mb-2 flex items-center justify-between px-4">
        <h2 className="text-base font-bold">{title}</h2>
        {action}
      </div>
      <div className="no-scrollbar flex gap-3 overflow-x-auto px-4 pb-1">
        {items.map((item) => <Poster key={item.number} item={item} onOpen={onOpen} />)}
      </div>
    </section>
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
