// Regenerates the screenshots in docs/media/ from the real dashboard: the README's, and the
// tutorial's and the Metrics concepts page's, with the red markers those pages refer to.
//
// Each scene copies one sample project under docs/ to a temporary directory, runs
// `tn engine sim` there, drives the dashboard with Playwright and saves the PNGs.
//
// It needs a built dashboard and Playwright's browser, both from ui/:
//
//   cd ui && npm ci && npm run build && npx playwright install chromium && cd ..
//   node docs/tutorial/screenshots/shoot.mjs                  # every scene
//   node docs/tutorial/screenshots/shoot.mjs params           # one scene
//
// Environment: TN is the engine's `tn` (default `tn`, e.g. `.venv/bin/tn`), PORT the port
// to serve on (default 3121, must be free), EXE a Chromium executable to use instead of
// Playwright's own. SHOW_OUTPUT=1 prints each simulator's terminal output, for the pages'
// output blocks.
//
// This is a comment and not a README.md because every .md under docs/ is a docs page.
import { spawn } from 'node:child_process'
import { cpSync, mkdtempSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = join(here, '..', '..', '..')
// Playwright is a dev dependency of the dashboard (ui/), so no second install is needed.
const { chromium } = createRequire(join(root, 'ui', 'package.json'))('playwright')

const TN = process.env.TN || 'tn'
const PORT = process.env.PORT || '3121'
const URL_ = `http://localhost:${PORT}/`
const OUT = join(root, 'docs', 'media')
const WIDTH = 1280
const RED = '#e5484d'

/** Runs `tn engine sim` on a copy of a project under docs/ while `scene(page)` drives its dashboard. */
async function withSim(project, scene) {
  const dir = mkdtempSync(join(tmpdir(), 'engine-tutorial-'))
  cpSync(join(root, 'docs', project), dir, { recursive: true })
  const sim = spawn(TN, ['engine', 'sim', '--port', PORT], { cwd: dir, stdio: ['ignore', 'pipe', 'pipe'] })
  let output = ''
  for (const stream of [sim.stdout, sim.stderr]) stream.on('data', (chunk) => { output += chunk })
  const exited = new Promise((resolve) => sim.on('exit', resolve))
  let browser
  try {
    browser = await chromium.launch(process.env.EXE ? { executablePath: process.env.EXE } : {})
    await up()
    const page = await browser.newPage({ viewport: { width: WIDTH, height: 720 }, colorScheme: 'light' })
    await page.goto(URL_, { waitUntil: 'networkidle' })
    await scene(page)
  } finally {
    await browser?.close()
    sim.kill('SIGINT')
    await exited
    if (process.env.SHOW_OUTPUT) console.log(output)
    rmSync(dir, { recursive: true, force: true })
  }
}

/** Waits until the manager answers. */
async function up() {
  for (let i = 0; i < 100; i++) {
    try {
      if ((await fetch(`${URL_}api/tasks`)).ok) return
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`no manager at ${URL_}: is "${TN}" the engine's tn, and is port ${PORT} free?`)
}

/** Outlines the first element matching `selector` in red, with an optional numbered badge; `through` extends the outline to a second element. */
async function mark(page, selector, { label = '', pad = 4, badge = 'left', through = null } = {}) {
  const box = await page.locator(selector).first().boundingBox()
  if (through) {
    const end = await page.locator(through).first().boundingBox()
    box.width = Math.max(box.x + box.width, end.x + end.width) - Math.min(box.x, end.x)
    box.height = Math.max(box.y + box.height, end.y + end.height) - Math.min(box.y, end.y)
    box.x = Math.min(box.x, end.x)
    box.y = Math.min(box.y, end.y)
  }
  await page.evaluate(({ box, label, pad, red, badge: side }) => {
    const outline = document.createElement('div')
    outline.className = 'tutorial-mark'
    outline.style.cssText = `position:fixed;z-index:99999;pointer-events:none;box-sizing:border-box;`
      + `left:${box.x - pad}px;top:${box.y - pad}px;width:${box.width + 2 * pad}px;height:${box.height + 2 * pad}px;`
      + `border:3px solid ${red};border-radius:8px;`
    if (label) {
      const badge = document.createElement('div')
      badge.textContent = label
      badge.style.cssText = `position:absolute;${side}:-12px;top:-12px;width:22px;height:22px;border-radius:50%;`
        + `background:${red};color:#fff;font:700 13px/22px system-ui,sans-serif;text-align:center;`
        + `box-shadow:0 0 0 2px #fff;`
      outline.append(badge)
    }
    document.body.append(outline)
  }, { box, label, pad, red: RED, badge })
}

const clearMarks = (page) => page.evaluate(() => document.querySelectorAll('.tutorial-mark').forEach((e) => e.remove()))
const top = (height) => ({ x: 0, y: 0, width: WIDTH, height })
const shot = (page, name, clip) => page.screenshot({ path: join(OUT, `${name}.png`), clip })

async function openTask(page, id) {
  await page.locator(`aside.sidebar button.row:has-text("${id}")`).click()
  await page.waitForTimeout(1200)
}

async function padded(page, selector, pad) {
  const box = await page.locator(selector).first().boundingBox()
  return { x: Math.max(0, box.x - pad), y: Math.max(0, box.y - pad), width: box.width + 2 * pad, height: box.height + 2 * pad }
}

async function openStartForm(page) {
  await page.getByText('Start task').first().click()
  await page.locator('.modal [data-process="mid"]').click()
  await page.waitForTimeout(600)
  await page.fill('#run-id', 'eth')
}

const openView = (page, name) => page.locator(`nav.nav >> text=${name}`).click()

/** Waits until the task's attempt number is at least `attempt` and, if given, its status is `status`. */
async function untilAttempt(process_, id, attempt, status) {
  for (let i = 0; i < 300; i++) {
    const task = await (await fetch(`${URL_}api/task/${process_}/${id}`)).json()
    if (task.attempt >= attempt && (!status || task.status === status)) return
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`${process_}/${id} never reached attempt ${attempt}`)
}

const pickerItem = (page, text) => page.locator(`.mp-panel .sl-item:has-text("${text}")`).first()

const scenes = {
  // README.md: the dashboard with the tutorial's tasks and both built-in strategies
  // running, no markers, in light and dark for GitHub's two themes. Wider and sharper
  // than the docs shots: it is the repo's first image.
  readme: () => withSim('tutorial/screenshots/readme', async (page) => {
    await page.waitForTimeout(60000)
    for (const colorScheme of ['light', 'dark']) {
      const view = await page.context().browser().newPage({ viewport: { width: 1440, height: 720 }, deviceScaleFactor: 2, colorScheme })
      await view.goto(URL_, { waitUntil: 'networkidle' })
      await openTask(view, 'dca')
      await view.locator('.page-title').hover().catch(() => {})
      await view.waitForTimeout(1500)
      // Scroll the log so its top row is whole (a half-cut line looks broken),
      // and end the image below the last whole row, so the bottom one isn't cut either.
      const height = await view.evaluate(() => {
        const body = document.querySelector('.log-body')
        const row = body?.querySelector('.log-row')
        if (!body || !row) return innerHeight
        const pad = parseFloat(getComputedStyle(body).paddingTop)
        const h = row.getBoundingClientRect().height
        const max = body.scrollHeight - body.clientHeight
        body.scrollTop = pad + Math.floor((max - pad) / h) * h
        const whole = [...body.querySelectorAll('.log-row')].map((r) => r.getBoundingClientRect().bottom).filter((b) => b <= innerHeight)
        return whole.length ? Math.ceil(Math.max(...whole)) + 4 : innerHeight
      })
      await view.screenshot({ path: join(OUT, `readme/dashboard-${colorScheme}.png`), clip: { x: 0, y: 0, width: 1440, height } })
      await view.close()
    }
  }),

  // first-process.md: the running task (1) and its log (2).
  'first-process': () => withSim('tutorial/src/step1', async (page) => {
    await page.waitForTimeout(8000)
    await openTask(page, 'btc')
    await mark(page, 'aside.sidebar button.row', { label: '1', pad: -3, badge: 'right' })
    await mark(page, '.logs-main', { label: '2', pad: -6 })
    await shot(page, 'tutorial/first-process', top(500))
  }),

  // state.md: the State panel, then the Sim tab's price buttons.
  state: () => withSim('tutorial/src/step2', async (page) => {
    await page.waitForTimeout(6000)
    await openTask(page, 'btc')
    await mark(page, 'section.states', { pad: -4 })
    await shot(page, 'tutorial/state', top(400))
    await clearMarks(page)
    await page.locator('nav.nav >> text=Sim').click()
    await page.waitForTimeout(1200)
    await mark(page, '.shocks', { pad: 5 })
    await shot(page, 'tutorial/sim-tab', top(430))
  }),

  // params.md: the market picker, the filled start form, the started task's params, and
  // the Overview's dashboard.
  params: () => withSim('tutorial/src/step3', async (page) => {
    await page.setViewportSize({ width: WIDTH, height: 1000 })
    await openStartForm(page)
    await page.locator('.mp-toggle').click()
    await pickerItem(page, 'Simulator').click()
    await pickerItem(page, 'Perpetuals').click()
    await pickerItem(page, 'ETH').hover()
    await page.waitForTimeout(800)
    await mark(page, '.mp', { pad: 6 })
    await shot(page, 'tutorial/market-picker', await padded(page, '.modal', 24))
    await clearMarks(page)
    await pickerItem(page, 'ETH').click()
    await page.locator('.modal details.more > summary').click()
    await page.fill('#field-every', '5')
    await page.locator('#modal-title').click()
    await page.waitForTimeout(400)
    await mark(page, '.field:has(#field-market)', { label: '1', pad: 6 })
    await mark(page, '.field:has(#field-every)', { label: '2', pad: 6 })
    await shot(page, 'tutorial/start-form', await padded(page, '.modal', 24))
    await clearMarks(page)
    await page.locator('.modal-foot .btn.primary').click()
    await page.setViewportSize({ width: WIDTH, height: 720 })
    await page.waitForTimeout(11000)
    await page.reload({ waitUntil: 'networkidle' })
    await openTask(page, 'eth')
    await mark(page, '.meta-item.params', { pad: 6 })
    await shot(page, 'tutorial/params', top(400))
    await clearMarks(page)
    await openTask(page, 'btc')
    await mark(page, 'aside.sidebar .body button.row >> nth=0', { label: '1', pad: -3, badge: 'right' })
    await mark(page, 'section.states', { label: '2', pad: -4 })
    await shot(page, 'tutorial/dashboard', top(560))
  }),

  // requirements.md: the Graph tab's instances, with the requirement's edge.
  requirements: () => withSim('tutorial/src/step4', async (page) => {
    await page.waitForTimeout(4000)
    await openView(page, 'Graph')
    await page.locator('.graph .tabs .tab:has-text("Instances")').click()
    await page.waitForTimeout(1500)
    await mark(page, '.edge-label', { pad: 5 })
    await shot(page, 'tutorial/graph', top(370))
  }),

  // restarts.md: the reject preset switched on, then the attempts it caused.
  restarts: () => withSim('tutorial/src/step5', async (page) => {
    await page.waitForTimeout(4000)
    await openView(page, 'Sim')
    await page.locator('.sim .tabs .tab:has-text("Faults")').click()
    const reject = page.locator('button.cell[title^="reject"][title$="(sim:perp:BTC)"]')
    await reject.click()
    await page.locator('.page-title').hover()
    await page.waitForTimeout(500)
    await mark(page, 'button.cell.on', { pad: 4 })
    await shot(page, 'tutorial/reject', top(330))
    await clearMarks(page)
    await untilAttempt('quote', 'btc', 3)
    await reject.click()
    await untilAttempt('quote', 'btc', 3, 'running')
    await page.waitForTimeout(3000)
    await openView(page, 'Tasks')
    await openTask(page, 'quote')
    await page.locator('.tabs .tab:has-text("Attempts")').click()
    await page.waitForTimeout(800)
    await mark(page, '.meta-item:has-text("Attempt")', { label: '1', pad: 6 })
    await mark(page, '.att-body table', { label: '2', pad: 6 })
    const table = await page.locator('.att-body table').boundingBox()
    await shot(page, 'tutorial/attempts', top(Math.ceil(table.y + table.height) + 20))
  }),

  // faults.md: the config's fault rules once they applied, and the position the jump left.
  faults: () => withSim('tutorial/src/step6', async (page) => {
    await page.waitForTimeout(47000)
    await openView(page, 'Sim')
    await page.locator('.sim .tabs .tab:has-text("Faults")').click()
    await page.waitForTimeout(1000)
    await mark(page, 'table.rules tr:nth-child(1) td:nth-child(6)', { pad: 6, through: 'table.rules tr:nth-child(2) td:nth-child(6)' })
    await shot(page, 'tutorial/faults', { x: 0, y: 0, width: WIDTH, height: 490 })
    await clearMarks(page)
    await page.locator('.sim .tabs .tab:has-text("Markets")').click()
    await page.waitForTimeout(1000)
    await mark(page, '.kv:has-text("position")', { pad: 5 })
    await shot(page, 'tutorial/position', top(420))
  }),

  // concepts/metrics.md: the cards of the sample's three metrics, a metric's drawer, and
  // the top of the Metrics page. The wait fills a few minutes of the live charts.
  metrics: () => withSim('concepts/src/metrics', async (page) => {
    await page.waitForTimeout(240000)
    await page.setViewportSize({ width: WIDTH, height: 2400 })
    await page.goto(`${URL_}#metrics`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(3000)
    await mark(page, '.mv .strip', { pad: 5 })
    await shot(page, 'concepts/metrics-page', top(412))
    await clearMarks(page)
    for (const [i, name] of ['books', 'spread', 'read_time'].entries()) {
      await mark(page, `.proc .card:has(.hit[aria-label="Open ${name}"])`, { label: `${i + 1}`, pad: 3 })
    }
    await shot(page, 'concepts/metrics-cards', await padded(page, '.sec:has(.proc)', 20))
    await clearMarks(page)
    await page.setViewportSize({ width: WIDTH, height: 760 })
    await page.locator('.proc .card .hit[aria-label="Open spread"]').click({ force: true, position: { x: 60, y: 14 } })
    await page.locator('.drawer .pick .opt:has-text("eth")').click()
    await page.waitForTimeout(2500)
    await mark(page, '.drawer .meta', { label: '1', pad: 6 })
    await mark(page, '.drawer .explain', { label: '2', pad: 2 })
    await shot(page, 'concepts/metrics-drawer', { x: 680, y: 0, width: WIDTH - 680, height: 760 })
  }),
}

const wanted = process.argv.slice(2)
for (const name of wanted.length ? wanted : Object.keys(scenes)) {
  if (!scenes[name]) throw new Error(`unknown scene ${name}: one of ${Object.keys(scenes).join(', ')}`)
  console.log(`shooting ${name}`)
  await scenes[name]()
}
