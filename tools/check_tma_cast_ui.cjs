// Run with Node and playwright-core. All TMA and image requests are intercepted locally.
const assert = require('node:assert/strict')
const path = require('node:path')
const { chromium } = require('playwright-core')

const root = path.join(__dirname, '..', 'webpanel', 'static', 'tma')
const origin = 'http://127.0.0.1:9883'
const files = {
  '/tma/': 'index.html',
  '/tma/static/telegram-web-app.js': 'telegram-web-app.js',
  '/tma/static/tma.js': 'static/tma.js',
  '/tma/static/index.css': 'static/index.css',
}
const cast = Array.from({ length: 12 }, (_, i) => ({
  name: i === 0 ? 'Павел Орлов' : 'Актёр ' + (i + 1),
  role: 'Роль ' + (i + 1),
  photo_url: i === 1 ? null : 'https://image.tmdb.org/t/p/w185/' + i + '.jpg',
}))
const movie = { number: 1, title: 'В каталоге', content_type: 'series', age_allowed: true, groups: [], similar: [] }
const external = { number: 'external:movie:2', title: 'Вне каталога', content_type: 'movie', cast }
const home = { new: [movie, external] }

async function fixture(route) {
  const { origin: host, pathname } = new URL(route.request().url())
  if (host === 'https://image.tmdb.org') {
    if (pathname.endsWith('/2.jpg')) return route.fulfill({ status: 404 })
    return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="185" height="278"/>' })
  }
  if (host !== origin) return route.abort()
  if (files[pathname]) return route.fulfill({ path: path.join(root, files[pathname]) })
  const response = {
    '/tma/api/home': home,
    '/tma/api/movie/1': movie,
    '/tma/api/movie/1/cast': { cast },
    '/tma/api/external/movie/2': external,
    '/tma/api/search': { items: [] },
  }[pathname]
  return response ? route.fulfill({ json: response }) : route.fulfill({ status: 404 })
}

async function exercise(browser, touch) {
  const page = await browser.newPage({
    viewport: { width: touch ? 390 : 1105, height: 810 },
    hasTouch: touch, isMobile: touch, reducedMotion: 'reduce',
  })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  page.setDefaultTimeout(5000)
  await page.route('**/*', fixture)
  await page.goto(origin + '/tma/')
  await page.getByRole('group', { name: /Новинки/ }).getByRole('button').nth(touch ? 1 : 0).click()
  const track = page.getByRole('group', { name: 'В ролях' })
  const actors = track.getByRole('button')
  await actors.first().waitFor()
  assert.equal(await actors.count(), 12)
  assert.equal(await actors.evaluateAll(nodes => new Set(nodes.map(n => n.offsetTop)).size), 1)
  assert(await track.evaluate(el => el.scrollWidth > el.clientWidth))
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await actors.first().locator('img').evaluate(img => img.decode())
  assert(await actors.first().locator('img').evaluate(img => img.clientWidth === img.clientHeight))
  await actors.nth(1).getByText('А2', { exact: true }).waitFor()
  await actors.nth(2).getByText('А3', { exact: true }).waitFor()
  const box = await actors.nth(touch ? 2 : 4).boundingBox()
  const x = box.x + box.width / 2, y = box.y + 42
  if (touch) {
    const cdp = await page.context().newCDPSession(page)
    const send = (type, x) => cdp.send('Input.dispatchTouchEvent', {
      type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }],
    })
    await send('touchStart', x)
    for (let i = 1; i <= 8; i++) await send('touchMove', x - i * 22)
    await send('touchEnd')
  } else {
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x - 250, y, { steps: 10 })
    await page.mouse.up()
  }
  await page.waitForFunction(el => el.scrollLeft > 60, await track.elementHandle())
  await page.getByRole('button', { name: /Прокрутить влево.*В ролях/ }).click()
  await track.focus()
  await page.keyboard.press('ArrowRight')
  await page.waitForFunction(el => el.scrollLeft > 60, await track.elementHandle())
  const [request] = await Promise.all([
    page.waitForRequest(r => r.url().includes('/tma/api/search?')),
    touch ? actors.first().tap() : actors.first().click(),
  ])
  const params = new URL(request.url()).searchParams
  assert.equal(params.get('by'), 'actor')
  assert.equal(params.get('q'), cast[0].name)
  assert.deepEqual(errors, [])
  await page.close()
  console.log('OK', touch ? 'touch / external movie' : 'mouse / catalogue series')
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  try {
    await exercise(browser, false)
    await exercise(browser, true)
  } finally {
    await browser.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
