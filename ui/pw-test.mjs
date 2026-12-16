import { chromium } from 'playwright';

const browser = await chromium.launch({ args: ['--no-sandbox'] });
const page = await browser.newPage();
page.setViewportSize({ width: 1400, height: 900 });

const errors = [];
page.on('console', msg => {
  if (msg.type() === 'error') errors.push(msg.text());
});

await page.goto('http://localhost:5173/');
await page.waitForLoadState('networkidle');
await page.screenshot({ path: '/tmp/ui-01-initial.png', fullPage: false });
console.log('=== initial state ===');
const headerText = await page.textContent('header').catch(() => '(no header)');
console.log('header:', headerText.replace(/\s+/g, ' ').trim().slice(0, 300));

// Click Processes tab
await page.getByRole('button', { name: /Processes/ }).click();
await page.waitForTimeout(800);
await page.screenshot({ path: '/tmp/ui-02-processes.png' });
console.log('=== processes view ===');

// Go back to tasks, open start modal
await page.getByRole('button', { name: /Tasks/ }).click();
await page.waitForTimeout(200);
await page.getByRole('button', { name: /Start Task/ }).click();
await page.waitForTimeout(500);
await page.screenshot({ path: '/tmp/ui-03-modal.png' });
console.log('=== start modal ===');

// Start a dummy task using a process if available
const procSelect = await page.$('#proc-select');
const options = procSelect ? await procSelect.$$eval('option', opts => opts.map(o => o.value).filter(Boolean)) : [];
console.log('available processes:', options);

if (options.length > 0) {
  await page.selectOption('#proc-select', options[0]);
  await page.fill('#run-id', 'test1');
  await page.screenshot({ path: '/tmp/ui-04-modal-filled.png' });
  console.log('=== modal filled ===');
  await page.getByRole('button', { name: /Start →/ }).click();
  await page.waitForTimeout(1000);
  await page.screenshot({ path: '/tmp/ui-05-after-start.png' });
  console.log('=== after task start ===');
}

// Try selecting a task from sidebar if any visible
const taskRows = await page.$$('.task-row');
console.log('task rows visible:', taskRows.length);
if (taskRows.length > 0) {
  await taskRows[0].click();
  await page.waitForTimeout(1500);
  await page.screenshot({ path: '/tmp/ui-06-task-selected.png' });
  const detailText = await page.$eval('.detail', el => el.textContent?.replace(/\s+/g, ' ').trim() || '').catch(() => '');
  console.log('detail panel:', detailText.slice(0, 300));
  // Check for "loading…"
  const loadingEl = await page.$('.detail-key[style*="text-3"]');
  console.log('shows "loading…":', loadingEl !== null);
}

console.log('console errors:', errors);
await browser.close();
