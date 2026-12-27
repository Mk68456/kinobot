import { createContext } from 'react'

export const OpenPlayer = createContext(null)
export const fileKey = file => file.entry + '-' + file.variant
export const voiceLabel = file => file.voice || 'Основная озвучка'
export const qualityLabel = file => file.quality === 'source' ? 'Исходное качество' : file.quality || 'Исходный файл'
export const formatTime = seconds => {
  const t = Math.max(0, Math.floor(seconds || 0))
  const two = n => String(n).padStart(2, '0')
  return (t >= 3600 ? Math.floor(t / 3600) + ':' : '') + two(Math.floor(t / 60) % 60) + ':' + two(t % 60)
}

export function filmFiles(card) {
  const files = card.groups.flatMap(group => group.episodes.flatMap(episode => episode.variants || []))
  if (card.main_file) files.unshift({ entry: 0, variant: 0, voice: 'Основной файл', quality: '' })
  return files
}

export function playlist(card) {
  if (card.content_type !== 'series') {
    const files = filmFiles(card)
    return files.length ? [{ id: 0, title: card.title, files, watched: card.watched }] : []
  }
  return card.groups.flatMap(group => group.episodes.filter(e => e.variants?.length)
    .map(e => ({ id: e.id, title: e.title, files: e.variants, watched: e.watched,
      season: group.season_number, group: group.id, seasonTitle: group.name })))
}

export function startPoint(card) {
  const entries = playlist(card)
  for (const point of card.playback || []) {
    const episode = entries.find(e => e.id === point.episode)
    if (!episode) continue
    const choice = episode.files.find(f => fileKey(f) === fileKey(point)) || episode.files[0]
    if (point.elapsed > 0) return { episode, choice, elapsed: point.elapsed }
    const next = entries.slice(entries.indexOf(episode) + 1).find(e => !e.watched)
    if (next && episode.watched) return { episode: next, choice: bestMatch(next.files, choice) }
  }
  const episode = entries.find(e => !e.watched) || entries[0]
  return episode ? { episode, choice: episode.files[0] } : null
}

export function bestMatch(files, current) {
  const same = files.filter(f => voiceLabel(f) === voiceLabel(current))
  return same.find(f => f.quality === current.quality) || same[0] ||
    files.find(f => f.quality === current.quality) || files[0]
}
