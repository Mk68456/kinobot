function initData() {
  return window.Telegram?.WebApp?.initData || ''
}

async function call(path, options = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const data = initData()
  if (data) headers.Authorization = 'tma ' + data
  const response = await fetch('/tma/api' + path, {
    method: options.method || 'GET',
    signal: options.signal,
    keepalive: options.keepalive,
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  })
  const value = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(value.error || 'Не удалось загрузить данные')
  return value
}

export const api = {
  home: () => call('/home'),
  player: (body, signal) => call('/player', { method: 'POST', body, signal }),
  compatible: (key, reason, signal) => call('/player/compatible', { method: 'POST', body: { key, reason }, signal }),
  position: body => call('/player/position', { method: 'POST', body, keepalive: true }),
  episodeArt: (number, season, signal) => call('/movie/' + number + '/seasons/' + season + '/art', { signal }),
  order: body => call('/orders', { method: 'POST', body }),
  orders: () => call('/orders'),
  options: id => call('/orders/options/' + id),
  choose: (id, stage, index) => call('/orders/options/' + id, { method: 'POST', body: { stage, index } }),
  job: id => call('/orders/jobs/' + id),
  download: id => call('/orders/jobs/' + id + '/download', { method: 'POST' }),
  catalogDownload: (number, { entry, variant }) =>
    call('/movie/' + number + '/download', { method: 'POST', body: { entry, variant } }),
  requests: offset => call('/admin/requests?offset=' + offset),
  updateRequest: (id, body) => call('/admin/requests/' + id, { method: 'POST', body }),
  trends: () => call('/trends'),
  moviePosters: (number) => call('/movie/' + number + '/poster'),
  admin: () => call('/admin'),
  adminCreate: (body) => call('/admin/batches', { method: 'POST', body }),
  adminBatch: (id) => call('/admin/batches/' + id),
  adminAction: (id, body) => call('/admin/batches/' + id, { method: 'POST', body }),
  adminSettings: () => call('/admin/settings'),
  adminSaveSettings: (body) => call('/admin/settings', { method: 'POST', body }),
  adminChange: (code, add) => call('/admin/administrators', { method: 'POST', body: { code, add } }),
  catalog: (page, section, type, signal) =>
    call('/catalog?page=' + page + '&section=' + encodeURIComponent(section) + '&type=' + encodeURIComponent(type), { signal }),
  search: (query, type, by = 'title') =>
    call('/search?' + new URLSearchParams({ q: query, type: type || 'all', by })),
  movie: (number) => call('/movie/' + number),
  movieCast: (number) => call('/movie/' + number + '/cast'),
  random: (signal) => call('/random', { signal }),
  searchExternal: (query) => call('/external?q=' + encodeURIComponent(query)),
  project: (kind, id) => call('/external/' + kind + '/' + id),
  wishlist: (signal) => call('/wishlist', { signal }),
  toggleWish: (number, on) => call('/wishlist', { method: 'POST', body: { number, on } }),
  feedback: (number, state) => call('/feedback', { method: 'POST', body: { number, state } }),
  rate: (number, score) => call('/rating', { method: 'POST', body: { number, score } }),
  watched: (kind, id, enabled) => call('/watched', { method: 'POST', body: { kind, id, enabled } }),
  age: () => call('/age'),
  setAge: (body) => call('/age', { method: 'POST', body }),
  profile: () => call('/profile'),
  setNickname: (nickname) => call('/profile', { method: 'POST', body: { nickname } }),
  lists: (kind) => call('/lists?kind=' + encodeURIComponent(kind)),
}


export function openExternal(url) {
  if (!/^https?:\/\//i.test(url)) return
  const app = window.Telegram && window.Telegram.WebApp
  if (app && url.startsWith('https://t.me/')) app.openTelegramLink(url)
  else if (app) app.openLink(url)
  else window.open(url, '_blank', 'noopener,noreferrer')
}

export function backButton(onClick) {
  const app = window.Telegram && window.Telegram.WebApp
  if (!app || !app.BackButton) return () => {}
  app.BackButton.show()
  app.BackButton.onClick(onClick)
  return () => {
    app.BackButton.offClick(onClick)
    app.BackButton.hide()
  }
}
