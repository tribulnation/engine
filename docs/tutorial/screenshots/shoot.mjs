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
// Every page of the dashboard has a URL, so a scene opens what it shoots by address
// (`open(page, 'tasks/mid/btc')`) and clicks only what the page tells the reader to click.
// The docs shots are in the light theme; the README's come in both.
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
/** Just wider than the dashboard's column, so a shot has no empty sides. */
const WIDTH = 1000
const RED = '#e5484d'
/** Hides what moves on its own while a page is shot: the caret and running animations. */
const STILL = '*, *::before, *::after { caret-color: transparent !important; animation-play-state: paused !important; }'

/** A page of the dashboard in one theme (the dashboard is dark unless light was picked). */
async function newPage(browser, { width = WIDTH, height = 1000, mode = 'light', scale = 1 } = {}) {
  const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: scale, colorScheme: mode })
  await page.addInitScript((m) => { try { localStorage.setItem('engine-theme', m) } catch {} }, mode)
  return page
}

/** Opens a page of the dashboard by its path (`''` is the task list) and waits for its figures. */
async function open(page, path, wait = 1200) {
  await page.goto(URL_ + path, { waitUntil: 'networkidle' })
  await page.addStyleTag({ content: STILL })
  await page.waitForTimeout(wait)
}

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
    const page = await newPage(browser)
    await open(page, '')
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

/** The box of the first element matching `selector`; with `fit`, of what is in it (a title's text, not its whole line). */
function boxOf(page, selector, fit) {
  return page.locator(selector).first().evaluate((el, fit) => {
    const range = document.createRange()
    range.selectNodeContents(el)
    const { left, top, right, bottom } = (fit ? range : el).getBoundingClientRect()
    return { left, top, right, bottom }
  }, fit)
}

/** Outlines the first element matching `selector` in red, with an optional numbered badge on its top left corner or outside its right edge, clear of the text; `through` extends the outline to another element, `fit` keeps it to their contents. */
async function mark(page, selector, { label = '', pad = 4, badge = 'left', through = null, fit = false } = {}) {
  const [a, b] = [await boxOf(page, selector, fit), await boxOf(page, through ?? selector, fit)]
  const [x, y] = [Math.min(a.left, b.left), Math.min(a.top, b.top)]
  const box = { x, y, width: Math.max(a.right, b.right) - x, height: Math.max(a.bottom, b.bottom) - y }
  await page.evaluate(({ box, label, pad, red, badge: side }) => {
    const outline = document.createElement('div')
    outline.className = 'tutorial-mark'
    outline.style.cssText = `position:fixed;z-index:99999;pointer-events:none;box-sizing:border-box;`
      + `left:${box.x - pad}px;top:${box.y - pad}px;width:${box.width + 2 * pad}px;height:${box.height + 2 * pad}px;`
      + `border:3px solid ${red};border-radius:8px;`
    if (label) {
      const badge = document.createElement('div')
      badge.textContent = label
      badge.style.cssText = `position:absolute;${side === 'left' ? 'left:-12px;top:-12px' : 'right:-31px;top:calc(50% - 11px)'};width:22px;height:22px;border-radius:50%;`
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

/** How far down the last element matching `selector` ends, plus `pad`: where a shot of the top of the page stops. */
async function under(page, selector, pad = 24) {
  const box = await page.locator(selector).last().boundingBox()
  return Math.ceil(box.y + box.height + pad)
}

/** The input of the form's param `name`. */
const cell = (name) => `main textarea[aria-label="${name}"]`

/** Clicks "Start task", picks `mid` and types the id `eth`. */
async function openStartForm(page) {
  await open(page, '')
  await page.getByRole('link', { name: 'Start task' }).click()
  await page.locator('main [data-process="mid"]').click()
  await page.locator('main h1 input').pressSequentially('eth')
}

/** Waits until the task's attempt number is at least `attempt` and, if given, its status is `status`. */
async function untilAttempt(process_, id, attempt, status) {
  for (let i = 0; i < 300; i++) {
    const task = await (await fetch(`${URL_}api/task/${process_}/${id}`)).json()
    if (task.attempt >= attempt && (!status || task.status === status)) return
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`${process_}/${id} never reached attempt ${attempt}`)
}

/** The top of a task's page: its mark, its name, its state in one line and its buttons. */
const HEAD = 'main header.head'
const LOG = 'main [role="log"]'
const PANEL = 'main [role="tabpanel"]'

const scenes = {
  // README.md: the page of the tutorial's quoting task with its log, no markers, in light
  // and dark for GitHub's two themes. Sharper than the docs shots: it is the repo's first
  // image. The simulated crowd is paused first, so no new line arrives between the two.
  readme: () => withSim('tutorial/src/step5', async (page) => {
    await page.waitForTimeout(20000)
    const paused = await fetch(`${URL_}api/sim/crowd`, { method: 'PUT', headers: { 'content-type': 'application/json' }, body: '{"paused": true}' })
    if (!paused.ok) throw new Error(`could not pause the crowd: ${paused.status}`)
    await page.waitForTimeout(2000)
    for (const mode of ['light', 'dark']) {
      const view = await newPage(page.context().browser(), { mode, scale: 2 })
      await open(view, 'tasks/quote/btc', 1500)
      const { bottom } = await boxOf(view, `${LOG} .line >> nth=9`)
      await view.screenshot({ path: join(OUT, `readme/dashboard-${mode}.png`), clip: top(Math.ceil(bottom)) })
    }
  }),

  // first-process.md: the running task (1) and its log (2).
  'first-process': () => withSim('tutorial/src/step1', async (page) => {
    await page.waitForTimeout(8000)
    await page.getByRole('link', { name: 'mid/btc' }).click()
    await page.waitForTimeout(1200)
    await mark(page, `${HEAD} h1`, { label: '1', pad: 6, badge: 'right', through: `${HEAD} .meta`, fit: true })
    await mark(page, LOG, { label: '2', pad: 6 })
    await shot(page, 'tutorial/first-process', top(520))
  }),

  // state.md: the task's State tab, then the Simulator page's price buttons.
  state: () => withSim('tutorial/src/step2', async (page) => {
    await page.waitForTimeout(6000)
    await open(page, 'tasks/mid/btc?tab=state')
    await mark(page, `${PANEL} dl`, { pad: 5 })
    await shot(page, 'tutorial/state', top(await under(page, `${PANEL} dl`)))
    await clearMarks(page)
    await open(page, 'sim?tab=markets')
    await mark(page, 'main button[aria-label^="Move the price of BTC by −1"]', { pad: 5, through: 'main button[aria-label^="Move the price of BTC by +1"]' })
    await shot(page, 'tutorial/sim-tab', top(await under(page, 'main table')))
  }),

  // params.md: the list of markets, the filled start form, the started task's params, and
  // the page of a task for the docs' front page.
  params: () => withSim('tutorial/src/step3', async (page) => {
    await openStartForm(page)
    await page.locator(cell('market')).click()
    await page.locator('[role="listbox"] [role="option"]').nth(1).hover()
    await page.waitForTimeout(800)
    await mark(page, '[role="listbox"]', { pad: 5 })
    await shot(page, 'tutorial/market-picker', top(await under(page, 'main footer .acts')))
    await clearMarks(page)
    await page.locator('[role="option"]:has-text("sim:perp:ETH")').click()
    await page.locator(cell('every')).click()
    await page.keyboard.type('5')
    await page.waitForTimeout(400)
    await mark(page, `main .cell:has(textarea[aria-label="market"])`, { label: '1', pad: 2, badge: 'right' })
    await mark(page, `main .cell:has(textarea[aria-label="every"])`, { label: '2', pad: 2, badge: 'right' })
    await shot(page, 'tutorial/start-form', top(await under(page, 'main footer .acts')))
    await clearMarks(page)
    await page.locator('main footer .btn.primary').click()
    await page.waitForTimeout(11000)
    await page.getByRole('tab', { name: 'Params' }).click()
    await page.waitForTimeout(600)
    await mark(page, `${PANEL} dl`, { pad: 5 })
    await shot(page, 'tutorial/params', top(await under(page, `${PANEL} dl`)))
    await clearMarks(page)
    await open(page, 'tasks/mid/btc?tab=state')
    await mark(page, `${HEAD} h1`, { label: '1', pad: 6, badge: 'right', through: `${HEAD} .meta`, fit: true })
    await mark(page, `${PANEL} dl`, { label: '2', pad: 5 })
    await shot(page, 'tutorial/dashboard', top(await under(page, `${PANEL} dl`)))
  }),

  // requirements.md: the running tasks as a graph, with the requirement's edge.
  requirements: () => withSim('tutorial/src/step4', async (page) => {
    await page.waitForTimeout(4000)
    await open(page, 'processes?tab=requirements', 2500)
    await mark(page, 'main svg.edges rect', { pad: 5 })
    await shot(page, 'tutorial/graph', top(await under(page, 'main .frame', 20)))
  }),

  // restarts.md: the reject fault switched on, then the runs it caused.
  restarts: () => withSim('tutorial/src/step5', async (page) => {
    await page.waitForTimeout(4000)
    await open(page, 'sim?tab=faults')
    const reject = page.locator('main table.matrix button.cell[aria-label="reject on sim:perp:BTC"]')
    await reject.click()
    await page.locator('main h1').hover()
    await page.waitForTimeout(500)
    await mark(page, 'main table.matrix button.cell.on', { pad: 4 })
    await shot(page, 'tutorial/reject', top(await under(page, 'main details > summary', 20)))
    await clearMarks(page)
    await untilAttempt('quote', 'btc', 3)
    await reject.click()
    await untilAttempt('quote', 'btc', 3, 'running')
    await page.waitForTimeout(3000)
    await open(page, 'tasks/quote/btc')
    await mark(page, `${HEAD} .meta`, { label: '1', pad: 3, badge: 'right', fit: true })
    await mark(page, `${LOG} .run`, { label: '2', pad: 5, through: `${LOG} > :last-child` })
    await shot(page, 'tutorial/runs', top(await under(page, `${LOG} > *`)))
  }),

  // faults.md: the config's fault rules once they applied, and the position the jump left.
  faults: () => withSim('tutorial/src/step6', async (page) => {
    await page.waitForTimeout(47000)
    await open(page, 'sim?tab=faults')
    const applied = (row) => `main table[aria-label="Faults set"] tbody tr:nth-child(${row}) td.c-side .number`
    await mark(page, applied(1), { pad: 6, through: applied(2) })
    await shot(page, 'tutorial/faults', top(await under(page, `${PANEL} .tools`)))
    await clearMarks(page)
    await open(page, 'sim?tab=markets')
    await mark(page, 'main td .number.long', { pad: 6 })
    await shot(page, 'tutorial/position', top(await under(page, 'main table')))
  }),

  // concepts/metrics.md: the sample's three metrics, the page of one of them, and what is out
  // of band at the top of the Metrics page. The wait fills a few minutes of the charts.
  metrics: () => withSim('concepts/src/metrics', async (page) => {
    await page.waitForTimeout(240000)
    await open(page, 'metrics?group=processes', 3000)
    for (const [i, name] of ['Books', 'Spread', 'Read time'].entries()) {
      await mark(page, `${PANEL} a.row:has-text("${name}") .name`, { label: `${i + 1}`, pad: 3, badge: 'right', fit: true })
    }
    await shot(page, 'concepts/metrics-processes', top(await under(page, `${PANEL} a.row`)))
    await clearMarks(page)
    await page.locator(`${PANEL} a.row:has-text("Spread")`).click()
    await page.waitForTimeout(3000)
    await mark(page, 'main .figure', { label: '1', pad: 5, badge: 'right', through: 'main .limits', fit: true })
    await mark(page, `${PANEL} a.row`, { label: '2', pad: 2, through: `${PANEL} a.row >> nth=1` })
    await shot(page, 'concepts/metric', top(await under(page, `${PANEL} a.row`)))
    await clearMarks(page)
    await open(page, 'metrics', 3000)
    await mark(page, 'main ul[aria-label="Out of band"]', { pad: 5 })
    await shot(page, 'concepts/metrics-page', top(await under(page, `${PANEL} .row`)))
  }),
}

const wanted = process.argv.slice(2)
for (const name of wanted.length ? wanted : Object.keys(scenes)) {
  if (!scenes[name]) throw new Error(`unknown scene ${name}: one of ${Object.keys(scenes).join(', ')}`)
  console.log(`shooting ${name}`)
  await scenes[name]()
}
