// Started by python -m tools.check_tma_player. This uses a real HTMLMediaElement.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { chromium, webkit } = require('playwright-core')
const { origin, signed } = JSON.parse(fs.readFileSync(0, 'utf8'))
const apple = process.argv.includes('--webkit')
const compatible = process.argv.includes('--compatible')
async function run() {
  const browser = apple ? await webkit.launch() : await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  const errors = [], ranges = [], selected = []
  const page = await browser.newPage({ viewport: { width: 390, height: 812 }, hasTouch: true, reducedMotion: 'reduce' })
  if (process.env.PLAYER_DEBUG) {
    page.on('console', m => { if (m.text().startsWith('MEDIA ')) console.log(m.text()) })
    await page.addInitScript(() => {
      for (const name of ['loadedmetadata','loadeddata','canplay','playing','pause','seeking','seeked','error']) {
        document.addEventListener(name, e => {
          const v = e.target
          if (v.tagName === 'VIDEO') console.log('MEDIA ' + [name, v.duration, v.currentTime, v.readyState, v.seekable.length, v.seeking, v.paused].join(' '))
        }, true)
      }
    })
  }
  page.on('pageerror', e => errors.push(e.message))
  page.on('response', r => {
    if (process.env.PLAYER_DEBUG && /compatible|tma\/play|hls.light/.test(r.url())) console.log(new URL(r.url()).pathname, r.status())
    if (r.url().includes('/tma/stream?')) ranges.push(r.status())
    if (r.url().endsWith('/tma/api/player')) selected.push(r.request().postDataJSON())
  })
  const shot = async name => {
    if (!process.env.PLAYER_SHOTS) return
    await page.screenshot({path: path.join(process.env.PLAYER_SHOTS, (apple ? 'wk-' : '') + 'player-' + name + '.png')})
  }
  page.setDefaultTimeout(compatible ? 55000 : 28000)
  const app = page.locator('#kinotime-cinema')
  const button = name => app.getByRole('button', { name, exact: true })
  const movieButton = page.getByRole('button', { name: /Смотреть в приложении|Продолжить с/ })
  const ready = async () => {
    await app.locator('video').waitFor()
    await page.waitForFunction(() => document.querySelector('video')?.readyState >= 2)
  }
  const tap = async label => button(label).tap()
  const at = () => app.locator('video').evaluate(v => v.currentTime)
  const settle = t => page.waitForFunction(t => {
    const v = document.querySelector('video')
    return v && !v.seeking && v.currentTime >= t - .1
  }, t)
  const setTime = async t => {
    await app.locator('video').evaluate((v, t) => { v.currentTime = t }, t)
    await settle(t)
  }
  const start = async () => {
    await ready()
    if (await app.locator('video').evaluate(v => v.paused)) await tap('Воспроизвести')
    await page.waitForFunction(() => document.querySelector('video')?.currentTime > .1 && !document.querySelector('video').paused)
  }
  try {
    await page.route('**/*', route => {
      const url = new URL(route.request().url())
      if (url.pathname.endsWith('/telegram-web-app.js')) return route.fulfill({ contentType: 'application/javascript',
        body: 'window.Telegram={WebApp:{initData:' + JSON.stringify(signed) + ',ready(){},expand(){},' +
          'BackButton:{show(){},hide(){},onClick(fn){window.back=fn},offClick(){window.back=null}}}}' })
      if (process.env.PLAYER_SAMPLES && url.pathname.endsWith('/seasons/1/art')) {
        const json = Object.fromEntries([0,1,2,3].map(i => [i+1, {image:origin+'/sample-p'+i+'.png',minutes:1}]))
        return route.fulfill({json})
      }
      if (process.env.PLAYER_SAMPLES && /^\/sample-p[0-3]\.png$/.test(url.pathname)) {
        return route.fulfill({path:path.join(process.env.PLAYER_SAMPLES, url.pathname.slice(1))})
      }
      return url.origin === origin ? route.continue() : route.abort()
    })
    await page.goto(origin + '/tma/')
    await page.getByText('Продолжить просмотр', {exact:true}).first().tap()
    await movieButton.tap()
    if (compatible) {
      await app.locator('.kt-compatible').waitFor()
      await start()
      assert(await app.locator('video').evaluate(v => v.videoWidth > 0))
      const progress = app.locator('input[type="range"]')
      assert(Number(await progress.getAttribute('max')) >= 59)
      await tap('Пауза')
      await progress.evaluate(e => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, '28')
        e.dispatchEvent(new Event('input', { bubbles: true }))
      })
      const atPosition = t => page.waitForFunction(t => {
        const v = document.querySelector('video')
        return v?.readyState >= 2 && !v.seeking && v.currentTime + Number(v.dataset.clipStart || 0) >= t
      }, t)
      await atPosition(27.9)
      await tap('Воспроизвести')
      await atPosition(30.2)
      if (!await button('Пауза').isVisible()) await tap('Показать управление')
      await tap('Пауза')
      await shot('compatible')
      await tap('К карточке')
      await page.getByText(/Продолжить с 00:3/).waitFor()
      await movieButton.tap()
      await app.locator('.kt-compatible').waitFor()
      await ready()
      await atPosition(29.9)
      assert.deepEqual(errors, [])
      console.log(apple?'WebKit':'Chromium','OK · automatic FFV1/PCM to H.264/AAC, decoded video, seek, resume')
      return
    }
    await start()
    await tap('Пауза')
    await tap('Вперёд на 10 секунд')
    await settle(10)
    assert((await at()) >= 10)
    await setTime(23)
    await page.waitForTimeout(2050)
    await shot('series')
    await app.locator('.kt-options button').first().tap()
    await shot('voices')
    await app.getByRole('button', {name:/ЗаКАДРОМ/}).tap()
    await page.waitForFunction(() => document.querySelector('video')?.readyState >= 2 && !document.querySelector('video').seeking && document.querySelector('video').currentTime >= 22)
    await app.locator('.kt-options button').first().tap()
    await tap('Закрыть')
    assert.equal(await app.locator('.kt-options strong').last().innerText(), '720p')
    await tap('Скорость')
    await tap('1,5×')
    assert.equal(await app.locator('video').evaluate(v => v.playbackRate), 1.5)
    await tap('В желаемое')
    await button('Убрать из желаемого').waitFor()
    await tap('На весь экран')
    await app.locator('.kt-wide').waitFor()
    await page.evaluate(() => window.back())
    await app.locator('.kt-wide').waitFor({state:'detached'})
    await tap('К карточке')
    await page.getByText(/Продолжить с 00:2/).waitFor()
    await movieButton.tap()
    await ready()
    await page.waitForFunction(() => document.querySelector('video')?.currentTime >= 22 && !document.querySelector('video').seeking)
    assert.equal(selected[1].variant, selected[2].variant)
    await page.setViewportSize({width:320,height:680})
    assert(await app.locator('.kt-app').evaluate(e => e.scrollWidth <= e.clientWidth))
    await setTime(59.6)
    if (await button('Воспроизвести').isVisible()) await tap('Воспроизвести')
    await app.locator('.kt-title p').filter({hasText:'Линия льда'}).waitFor()
    await ready()
    await page.evaluate(() => window.back())
    await app.waitFor({state:'detached'})
    await page.getByRole('button',{name:'←',exact:true}).tap()
    await page.getByText('Дальний берег', {exact:true}).first().tap()
    await movieButton.tap()
    await start()
    await tap('Пауза')
    await shot('film')
    assert.equal(await app.locator('.kt-episodes').count(),0)
    assert.equal(await app.locator('.kt-film').count(),1)
    // WebKit may use the system media stack. The Python server asserts 206 for both engines.
    if (!apple) assert(ranges.includes(206))
    assert.deepEqual(errors, [])
    console.log(apple?'WebKit':'Chromium','OK · inline playback, seek, quality, speed, fullscreen, resume, auto-next, film')
  } catch (e) {
    await shot('failure')
    console.error(await app.locator('video').evaluateAll(vs => vs.map(v => ({
      network: v.networkState, ready: v.readyState, paused: v.paused, time: v.currentTime, error: v.error?.message
    }))))
    console.error('Media results:',ranges,selected,errors)
    console.error((await page.locator('body').innerText()).slice(-540))
    throw e
  } finally { await browser.close() }
}
run().catch(e => { console.error(e); process.exitCode = 1 })
