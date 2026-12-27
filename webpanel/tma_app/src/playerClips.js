export const playbackTime = video => video ? (Number(video.dataset.clipStart) || 0) + video.currentTime : undefined

// For clients with neither native HLS nor Media Source Extensions. Keep at most one clip ahead.
export function clipReader(stream, signal) {
  let prefetched
  const { duration, seconds } = stream
  const clipUrl = index => stream.url.replace('index.m3u8', index + '.mp4')
  return {
    duration, start: 0,
    get next() { return this.start + seconds },
    prefetch() {
      if (this.next >= duration || prefetched || signal.aborted) return
      const index = this.next / seconds
      prefetched = true
      fetch(clipUrl(index), { signal, method: 'HEAD' }).catch(() => {})
    },
    open(position) {
      const index = Math.floor(Math.max(0, Math.min(duration - .01, position)) / seconds)
      prefetched = null
      this.start = index * seconds
      return clipUrl(index)
    },
  }
}
