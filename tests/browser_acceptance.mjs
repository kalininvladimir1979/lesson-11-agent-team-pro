// Start python -m tests.evidence_server before running this script.
import { mkdir, readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.LESSON_PLAYWRIGHT || 'playwright');
const origin = 'http://127.0.0.1:8112';
const passwords = JSON.parse(await readFile('.local/browser-fixture.json', 'utf8'));
await mkdir('evidence/screens', { recursive: true });
const browser = await chromium.launch({
  ...(process.env.LESSON_CHROMIUM ? { executablePath: process.env.LESSON_CHROMIUM } : {}),
});
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
const errors = [];

async function open(path) {
  const page = await context.newPage();
  page.setDefaultTimeout(95000);
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(origin + path);
  await page.locator('h1').waitFor();
  return page;
}
async function login(page, login) {
  await page.locator('#open-login').click();
  const dialog = page.getByRole('dialog');
  await dialog.getByLabel('Логин', { exact: true }).fill(login);
  await dialog.locator('[name=password]').fill(passwords[login]);
  await dialog.getByRole('button', { name: 'Войти', exact: true }).click();
  await page.getByRole('button', { name: 'Выйти', exact: true }).waitFor();
}
async function ask(page, query) {
  await page.getByLabel('Ваш вопрос', { exact: true }).fill(query);
  await page.getByRole('button', { name: 'Отправить', exact: true }).click();
}
async function shot(page, name) {
  await page.screenshot({ path: 'evidence/screens/' + name + '.png', fullPage: true, animations: 'disabled' });
}

try {
  const page = await open('/');
  await login(page, 'marina');
  await page.getByRole('button', { name: /Новый диалог/ }).click();
  await page.getByRole('heading', { name: 'Чем помочь?' }).waitFor();
  await ask(page, 'Что входит в программу?');
  const publicAnswer = page.locator('.bubble.public').last();
  await publicAnswer.getByText('qwen2.5:3b', { exact: true }).waitFor();
  await publicAnswer.getByText(/группов/i).waitFor();
  await shot(page, 'public-live-qwen');

  await ask(page, 'Какой у меня договор?');
  await page.locator('.bubble.profile').last().getByText(/договор.*CTR-101/i).waitFor();
  await ask(page, 'Что у меня вдоговоре есть?');
  const consent = page.getByRole('region', { name: 'Согласие на обработку' });
  await consent.getByRole('button', { name: 'Разрешить обработку' }).click();
  await page.locator('.bubble.contract').last().locator('.message-outline').getByText(/две индивидуальные консультации/i).waitFor();
  await shot(page, 'contract-overview-chat');
  await ask(page, 'Проверь, есть ли у меня индивидуальные консультации по договору и дополнению. Если есть, помоги составить запрос на консультацию.');
  await page.getByRole('button', { name: 'Разрешить обработку' }).click();
  const contract = page.locator('.bubble.contract').last();
  await contract.getByText('qwen2.5:3b', { exact: true }).waitFor();
  await page.getByText('2 × 45 мин', { exact: true }).waitFor();
  await shot(page, 'contract-live-qwen');

  const draft = page.getByRole('button', { name: 'Подтвердить', exact: true });
  await draft.click();
  await page.getByText('Подтверждён', { exact: true }).waitFor();
  const theme = page.getByRole('button', { name: 'Включить тёмную тему' });
  await theme.click();
  await shot(page, 'dark-confirmed-live');

  for (const width of [320, 390, 768]) {
    await page.setViewportSize({ width, height: 860 });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw Error('Horizontal overflow at ' + width);
    if (width === 390) await shot(page, 'mobile-live-chat');
  }
  const admin = await open('/adminvk');
  await login(admin, 'admin');
  await admin.getByRole('link', { name: 'Переключатели', exact: true }).click();
  await admin.getByRole('checkbox', { name: 'Публичный резерв через Qwen' }).waitFor();
  const dev = await open('/dev');
  await login(dev, 'developer');
  await dev.getByRole('link', { name: 'Модели и маршрутизация' }).click();
  await dev.getByText('Тег Qwen', { exact: true }).waitFor();
  if (errors.length) throw Error(errors.join('\n'));
  console.log('Chromium: публичная Qwen, профиль, согласие, реальный договор, сохранение и настройки проверены.');
} finally {
  await browser.close();
}
