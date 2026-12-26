// Chromium smoke test of the built Mini App. No external API or real Telegram links.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright-core')

const root = path.join(__dirname, '..', 'webpanel', 'static', 'tma')
const origin = 'http://127.0.0.1:9883'
const files = {
  '/tma/': 'index.html',
  '/tma/static/tma.js': 'static/tma.js',
  '/tma/static/index.css': 'static/index.css',
}
const local = {
  number: 42, title: 'В каталоге (2013)', content_type: 'series', poster: '/tma/media/broken',
  age_allowed: true, groups: [], similar: [],
}
const film = { number: 'external:movie:8', title: 'Новый фильм', content_type: 'movie', instant_available: true }
const show = { number: 'external:series:9', title: 'Новый сериал', content_type: 'series', instant_available: false }
const home = {
  bot_username: 'test_bot', prefs: { max_age: 18 }, external_search: true, new: [local], continue: [local],
  sections: [{ key: 'series', title: 'Сериалы', items: [local] }],
}

async function exercise(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 800 }, reducedMotion: 'reduce' })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(5000)
  await page.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) return route.abort()
    const name = url.pathname
    if (files[name]) return route.fulfill({ path: path.join(root, files[name]) })
    if (name === '/tma/static/telegram-web-app.js') {
      return route.fulfill({ contentType: 'application/javascript', body:
        'window.links=[];window.Telegram={WebApp:{ready(){},expand(){},openTelegramLink(url){links.push(url)}}}' })
    }
    if (name === '/fixed.svg') return route.fulfill({
      contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="150"/>',
    })
    const json = {
      '/tma/api/home': home,
      '/tma/api/trends': { movie: [film], series: [local, show] },
      '/tma/api/movie/42': local,
      '/tma/api/movie/42/cast': { cast: [] },
      '/tma/api/movie/42/poster': { posters: ['/tma/media/broken', '/fixed.svg'] },
      '/tma/api/external/movie/8': film,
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
  await button('Запросить у админа').click()
  await button('Получить сразу').click()
  await close()
  await block.getByRole('button', { name: 'Сериалы' }).click()
  await weekly.getByText('По запросу').click()
  await button('Запросить у админа').waitFor()
  assert.equal(await button('Получить сразу').count(), 0)
  await page.getByLabel('Сезон').fill('2')
  await page.getByLabel('Серия', { exact: true }).fill('3')
  await button('Запросить у админа').click()
  await close()
  await weekly.getByRole('button').first().click()
  await page.getByText(/Смотреть в Telegram-боте/).click()
  await close()
  assert.deepEqual(await page.evaluate(() => window.links), [
    'https://t.me/test_bot?start=tma_r_m_8', 'https://t.me/test_bot?start=tma_i_m_8',
    'https://t.me/test_bot?start=tma_r_s_9_2_3', 'https://t.me/test_bot?start=movie_42',
  ])
  const recent = page.getByRole('group', { name: 'Недавно добавили' }).locator('..')
  await recent.getByRole('button', { name: 'Сериалы' }).click()
  const [request] = await Promise.all([
    page.waitForRequest(req => req.url().includes('/tma/api/catalog?')),
    recent.getByText('Каталог →').click(),
  ])
  assert.equal(new URL(request.url()).searchParams.get('section'), 'series')
  assert.deepEqual(errors, [])
  await page.close()
  console.log('OK', width, 'poster fallback, trends, availability, requests, filters')
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  try {
    for (const width of [320, 390, 1105]) await exercise(browser, width)
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
