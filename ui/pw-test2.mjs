import { chromium } from 'playwright';

const browser = await chromium.launch({ args: ['--no-sandbox'] });
const page = await browser.newPage();
page.setViewportSize({ width: 1400, height: 900 });

const errors = [];
page.on('console', msg => {
  if (msg.type() === 'error') errors.push(msg.text());
});

await page.goto('http://localhost:5173/');
// Wait for WS to connect (up to 5s)
await page.waitForFunction(() => {
  const hdr = document.querySelector('header')?.textContent ?? '';
  return hdr.includes('ws') || hdr.includes('polling');
}, { timeout: 8000 }).catch(() => {});

await page.screenshot({ path: '/tmp/ui-10-connected.png' });
const hdr1 = await page.textContent('header').catch(() => '');
console.log('header after WS:', hdr1.replace(/\s+/g, ' ').trim().slice(0, 200));

// Check processes loaded
await page.getByRole('button', { name: /Processes/ }).click();
await page.waitForTimeout(300);
await page.screenshot({ path: '/tmp/ui-11-processes.png' });
const procText = await page.textContent('body').catch(() => '');
console.log('processes body:', procText.replace(/\s+/g, ' ').trim().slice(0, 300));

// Start a task
await page.getByRole('button', { name: /Tasks/ }).click();
await page.waitForTimeout(200);
await page.getByRole('button', { name: /Start Task/ }).click();
await page.waitForTimeout(400);
await page.screenshot({ path: '/tmp/ui-12-modal.png' });

const options = await page.$$eval('#proc-select option', opts => opts.map(o => o.value).filter(Boolean));
console.log('processes in modal:', options);

if (options.length > 0) {
  await page.selectOption('#proc-select', options[0]);
  await page.fill('#run-id', 'test1');
  await page.fill('#field-market', 'dydx:perp:BTC-USD');
  await page.screenshot({ path: '/tmp/ui-13-modal-filled.png' });
  await page.getByRole('button', { name: /Start →/ }).click();
  await page.waitForTimeout(1500);
  await page.screenshot({ path: '/tmp/ui-14-after-start.png' });
  console.log('started task');
}

// Check sidebar for task rows
const taskRows = await page.$$('.task-row');
console.log('task rows:', taskRows.length);

if (taskRows.length > 0) {
  await taskRows[0].click();
  await page.waitForTimeout(2000);  // wait for HTTP load
  await page.screenshot({ path: '/tmp/ui-15-task-selected.png' });
  
  const detailHdr = await page.$eval('.detail-hdr', el => el.textContent?.replace(/\s+/g, ' ').trim()).catch(() => '');
  console.log('detail header:', detailHdr.slice(0, 200));
  
  // Check for loading state
  const loadingEl = await page.$('.detail-key[style*="color:var(--text-3)"]');
  console.log('still loading?', loadingEl !== null);
  
  // Wait 3 more seconds to check uptime ticks
  await page.waitForTimeout(3000);
  await page.screenshot({ path: '/tmp/ui-16-uptime-check.png' });
  const uptime1 = await page.$eval('.meta-val', el => el.textContent).catch(() => '');
  console.log('meta values:', uptime1);
}

if (errors.length) console.log('console errors:', errors);
await browser.close();
