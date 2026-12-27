// Browser smoke test of the built Mini App. No external API or real Telegram links.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium, webkit } = require('playwright-core')

const root = path.join(__dirname, '..', 'webpanel', 'static', 'tma')
const origin = 'http://127.0.0.1:9883'
const files = {
  '/tma/': 'index.html',
  '/tma/static/tma.js': 'static/tma.js',
  '/tma/static/index.css': 'static/index.css',
}
const local = {
  number: 42, title: 'В каталоге (2013)', content_type: 'series', poster: '/tma/media/broken',
  age_allowed: true, groups: [{id: 1, name: 'Сезон 1', episodes: [
    {id: 101, title: 'Серия 1', watched: false, variants: [
      {entry: 101, variant: 11, voice: 'А', quality: '720p'}, {entry: 101, variant: 12, voice: 'Б', quality: '1080p'},
    ]},
  ]}], similar: [],
}
const movie = { ...local, number: 7, title: 'Север (2021)', content_type: 'movie', poster: '/fixed.svg',
  groups: [{ id: 2, name: 'HD Rezka (RUS)', episodes: [
    { id: 1, variants: [{entry: 1, variant: 0, voice: 'HD Rezka (RUS)', quality: '720p'}] },
    { id: 2, variants: [{entry: 2, variant: 0, voice: 'HD Rezka (RUS)', quality: '480p'}] },
    { id: 3, variants: [{entry: 3, variant: 0, voice: 'ЗаКАДРОМ (RUS)', quality: '1080p Премиум-экран'}] },
  ]}],
}
const film = { number: 'external:movie:8', tmdb_id: 8, year: '2026', title: 'Новый фильм', content_type: 'movie', instant_available: true }
const show = { number: 'external:series:9', tmdb_id: 9, year: '2025', title: 'Новый сериал', content_type: 'series', instant_available: false }
const home = {
  bot_username: 'test_bot', prefs: { max_age: 18 }, external_search: true, new: [local], continue: [local],
  sections: [{ key: 'series', title: 'Сериалы', items: [local] }],
}

async function exercise(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 800 }, reducedMotion: 'reduce', hasTouch: true })
  const errors = []
  let role = null
  const submitted = []
  const orders = []
  const ready = { ...film, id: 'my-job', status: 'ready', quality: '1080p', voice: 'Дубляж', publication: 'published', movie_number: 7 }
  const downloads = []
  const publications = []
  page.on('pageerror', error => errors.push(error.message))
  // Simulate the last resize callback being delivered after a tab has unmounted.
  await page.addInitScript(() => {
    const Observer = window.ResizeObserver
    window.ResizeObserver = class extends Observer {
      constructor(callback) {
        super(callback)
        this.callback = callback
      }
      disconnect() {
        super.disconnect()
        queueMicrotask(() => this.callback([], this))
      }
    }
  })
  page.setDefaultTimeout(5000)
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) return route.abort()
    const name = url.pathname
    if (files[name]) return route.fulfill({ path: path.join(root, files[name]) })
    if (name === '/tma/static/telegram-web-app.js') {
      return route.fulfill({ contentType: 'application/javascript', body:
        'window.links=[];window.Telegram={WebApp:{ready(){},expand(){},openTelegramLink(url){links.push(url)},' +
        'isVersionAtLeast(){return true},downloadFile(params){window.downloaded=params},' +
        'BackButton:{show(){},hide(){},onClick(fn){window.back=fn},offClick(){window.back=null}}}}' })
    }
    if (name === '/fixed.svg') return route.fulfill({
      contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="150"/>',
    })
    if (name === '/tma/api/admin/batches') {
      submitted.push(route.request().postDataJSON())
      return route.fulfill({ status: 201, json: {
        id: 'test', title: 'Проект', year: '2026', status: 'queued', counts: {}, publication: {},
      } })
    }
    if (name === '/tma/api/orders' && route.request().method() === 'POST') {
      const body = route.request().postDataJSON()
      orders.push(body)
      if (body.action === 'voices') return route.fulfill({ json: { voices: ['Студия'] } })
      if (body.action === 'request') return route.fulfill({ json: { request: { ...body, status: 'new', title: 'Заявка' } } })
      return route.fulfill({ json: { id: 'lookup', status: 'queued' } })
    }
    if (name === '/tma/api/orders/options/lookup') {
      if (route.request().method() === 'GET') return route.fulfill({ json: {
        id: 'lookup', status: 'ready', stage: 'voice', choices: ['Дубляж'],
      } })
      orders.push(route.request().postDataJSON())
      return route.fulfill({ json: { id: 'quality', status: 'ready', stage: 'quality',
        voice: 'Дубляж', choices: ['720p', '1080p'] } })
    }
    if (name === '/tma/api/orders/options/quality') {
      orders.push(route.request().postDataJSON())
      return route.fulfill({ json: { job: { ...ready, status: 'working' } } })
    }
    if (name === '/tma/api/movie/7/download' || name === '/tma/api/movie/42/download') {
      downloads.push(route.request().postDataJSON())
      return route.fulfill({ json: { url: 'https://test.invalid/tma/download', file_name: 'saved' + downloads.length + '.mp4' } })
    }
    if (name === '/tma/api/admin/requests/8') {
      publications.push(route.request().postDataJSON())
      return route.fulfill({json: {status: 'added'}})
    }
    const json = {
      '/tma/api/orders': { orders: [ready], requests: [] },
      '/tma/api/orders/jobs/my-job': ready,
      '/tma/api/orders/jobs/my-job/download': { url: 'https://test.invalid/tma/download', file_name: 'film.mp4' },
      '/tma/api/admin/requests': { items: [{ ...film, id: 8, votes: 1, status: 'planned', publication_token: 'proof' }], total: 1, limit: 20, offset: 0 },
      '/tma/api/home': { ...home, admin_role: role },
      '/tma/api/admin': { role, enabled: true, batches: [] },
      '/tma/api/profile': { display_name: 'Тестовый профиль', age: home.prefs },
      '/tma/api/lists': { items: [] },
      '/tma/api/wishlist': { items: [], liked: [movie], disliked: [] },
      '/tma/api/movie/7': movie,
      '/tma/api/movie/7/cast': { cast: [] },
      '/tma/api/trends': { movie: [film], series: [local, show] },
      '/tma/api/movie/42': local,
      '/tma/api/movie/42/cast': { cast: [] },
      '/tma/api/movie/42/poster': { posters: ['/tma/media/broken', '/fixed.svg'] },
      '/tma/api/external/movie/8': { ...film, cast: [{ name: 'Тестовый актёр' }] },
      '/tma/api/external/series/9': show,
      '/tma/api/catalog': { items: [local], has_more: false },
    }[name]
    return json ? route.fulfill({ json }) : route.fulfill({ status: 404 })
  })
  await page.goto(origin + '/tma/')
  const weekly = page.getByRole('group', { name: 'В тренде за неделю' })
  const block = weekly.locator('..')
  const button = name => page.getByRole('button', { name, exact: true })
  const close = async () => {
    await button('←').click()
    await button('←').waitFor({ state: 'detached' })
  }
  await weekly.waitFor()
  await page.locator('img[src="/fixed.svg"]').first().evaluate(img => img.decode())
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await weekly.getByText('По запросу').click()
  await button('Запросить у админа').waitFor()
  assert.equal(await page.getByText('Массовая выгрузка').count(), 0)
  await button('Запросить у админа').click()
  await page.getByLabel('Доступные озвучки').selectOption({ label: 'Студия' })
  await button('Отправить заявку').click()
  await page.getByText('Заявка принята').waitFor()
  await button('Новый запрос').tap()
  await button('Получить сразу').click()
  await button('Дубляж').tap()
  await button('1080p').tap()
  assert.equal(orders.length, 4)
  await button('Начать выгрузку · 1080p').tap()
  await button('Скачать файл').tap()
  await page.waitForFunction(() => window.downloaded?.file_name === 'film.mp4')
  await page.getByText('Добавлено в каталог').waitFor()
  await button('Открыть карточку').waitFor()
  assert.deepEqual(await page.evaluate(() => window.links), [])
  await close()
  await block.getByRole('button', { name: 'Сериалы' }).click()
  await weekly.getByText('По запросу').click()
  await button('Запросить у админа').waitFor()
  assert.equal(await button('Получить сразу').count(), 0)
  await page.getByLabel('Сезон').fill('2')
  await page.getByLabel('Серия', { exact: true }).fill('3')
  await button('Запросить у админа').click()
  await button('Отправить заявку').tap()
  await page.getByText('Заявка принята').waitFor()
  assert.deepEqual(orders.filter(o => o.action !== 'voices'), [
    { action: 'request', tmdb_id: 8, content_type: 'movie', season: 0, episode: 0, voice: 'Студия' },
    { action: 'instant', tmdb_id: 8, content_type: 'movie', season: 0, episode: 0 },
    { stage: 'voice', index: 0 }, { stage: 'quality', index: 1 },
    { action: 'request', tmdb_id: 9, content_type: 'series', season: 2, episode: 3, voice: '' },
  ])
  await close()
  await weekly.getByRole('button').first().click()
  await page.getByRole('button', {name: /Серия 1 Озвучки/}).tap()
  await button('Б').tap()
  assert.equal(await button('720p').count(), 0)
  await button('Скачать файл').tap()
  await page.waitForFunction(() => window.downloaded?.file_name === 'saved1.mp4')
  assert.deepEqual(downloads[0], {entry: 101, variant: 12})
  assert.equal(await button('Просмотрено · Серия 1').getAttribute('aria-pressed'), 'false')
  await page.getByText(/Смотреть в Telegram-боте/).click()
  await close()
  assert.deepEqual(await page.evaluate(() => window.links), [
    'https://t.me/test_bot?start=movie_42',
  ])
  const recent = page.getByRole('group', { name: 'Недавно добавили' }).locator('..')
  await recent.getByRole('button', { name: 'Сериалы' }).click()
  const [request] = await Promise.all([
    page.waitForRequest(req => req.url().includes('/tma/api/catalog?')),
    recent.getByText('Каталог →').click(),
  ])
  assert.equal(new URL(request.url()).searchParams.get('section'), 'series')
  const tab = label => page.locator('nav').getByText(label, { exact: true }).tap()
  await tab('Профиль')
  await page.getByText('Тестовый профиль').waitFor()
  await page.getByRole('button', { name: /Мои заявки и выгрузки/ }).tap()
  await button('Скачать файл').waitFor()
  await tab('Желаемое')
  await page.getByText(movie.title).waitFor()
  await tab('Главная')
  await weekly.waitFor()
  assert.deepEqual(errors, [])

  await page.route('**/tma/api/wishlist', route => route.fulfill({
    status: 503, json: { error: 'Ошибка загрузки списка' },
  }), { times: 1 })
  await tab('Желаемое')
  await button('Повторить').tap()
  await page.getByText(movie.title).waitFor()
  await tab('Каталог')
  await page.getByText(local.title, { exact: true }).waitFor()

  // Change tabs while the request is still in flight, then try the Telegram back button.
  let release
  const held = new Promise(resolve => { release = resolve })
  await page.route('**/tma/api/wishlist', async route => {
    await held
    await route.fulfill({ json: { items: [], liked: [], disliked: [] } })
  }, { times: 1 })
  await Promise.all([page.waitForRequest('**/tma/api/wishlist'), tab('Желаемое')])
  await tab('Поиск')
  release()
  await page.getByRole('searchbox').waitFor()
  await page.evaluate(() => window.back())
  await weekly.waitFor()
  await tab('Желаемое')
  await page.getByText(movie.title).tap()
  await page.getByText(/Смотреть в Telegram-боте/).waitFor()
  await button('480p').tap()
  await button('Скачать файл').tap()
  await page.waitForFunction(() => window.downloaded?.file_name === 'saved2.mp4')
  await button('ЗаКАДРОМ (RUS)').tap()
  assert.equal(await button('480p').count(), 0)
  assert.equal(await button('1080p Премиум-экран').getAttribute('aria-pressed'), 'true')
  await button('Скачать файл').tap()
  await page.waitForFunction(() => window.downloaded?.file_name === 'saved3.mp4')
  assert.deepEqual(downloads.slice(1), [{entry: 2, variant: 0}, {entry: 3, variant: 0}])
  assert(await page.locator('#catalog-files').evaluate(el => el.scrollWidth <= el.clientWidth))
  assert.equal(await page.getByText('Массовая выгрузка').count(), 0)
  await close()
  await page.getByText(movie.title, { exact: true }).waitFor()

  role = width === 390 ? 'creator' : 'admin'
  await page.reload()
  await page.locator('nav').getByText('Управление').waitFor()
  const bulk = page.getByRole('button', { name: /Массовая выгрузка/ })
  const checkTarget = async (title, year, kind, body) => {
    await bulk.tap()
    const name = page.getByLabel('Название проекта')
    assert.equal(await name.inputValue(), title)
    assert.equal(await page.getByLabel('Год').inputValue(), year)
    const type = page.getByRole('combobox', { name: 'Тип' })
    assert.equal(await type.inputValue(), kind)
    assert.equal(await type.isDisabled(), true)
    assert.equal(await name.isEditable(), false)
    assert.equal(submitted.length, 0)
    await button(kind === 'movie' ? 'Найти варианты' : 'Найти варианты по всем сезонам').tap()
    await page.getByText('Ожидает обработчика').waitFor()
    assert.deepEqual(submitted.splice(0), [{ ...body, year }])
    await button('Новая партия').tap()
    assert.equal(await page.getByLabel('Название проекта').inputValue(), '')
    await tab('Главная')
    await weekly.waitFor()
  }
  await weekly.getByText('По запросу').tap()
  await checkTarget(film.title, film.year, 'movie', { tmdb_id: 8, content_type: 'movie' })
  await tab('Желаемое')
  await page.getByText(movie.title).tap()
  await checkTarget('Север', '2021', 'movie', { catalog_number: 7 })
  await block.getByRole('button', { name: 'Сериалы' }).tap()
  await weekly.getByText('По запросу').tap()
  await checkTarget(show.title, show.year, 'series', { tmdb_id: 9, content_type: 'series' })
  await page.getByText('Продолжить просмотр').tap()
  await checkTarget('В каталоге', '2013', 'series', { catalog_number: 42 })
  await tab('Управление')
  await page.getByRole('button', { name: /Заявки пользователей/ }).tap()
  await button('Повторить публикацию').tap()
  await button('Варианты фильма').waitFor()
  await page.waitForFunction(() => !document.querySelector('fieldset[disabled]'))
  assert.deepEqual(publications, [{action:'publish', token:'proof'}])
  await button('Варианты фильма').tap()
  assert.equal(await page.getByLabel('Название проекта').inputValue(), film.title)
  assert.equal(await page.locator('nav button').count(), 6)
  assert.deepEqual(errors, [])
  await page.close()
  console.log('OK', width, 'catalogue files, episode variants, publication, requests, filters, tabs, bulk movies/series')
}

async function main() {
  const browser = process.argv.includes('--webkit')
    ? await webkit.launch()
    : await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  try {
    for (const width of [320, 390, 1105]) await exercise(browser, width)
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
