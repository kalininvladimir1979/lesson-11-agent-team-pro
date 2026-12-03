// Use a fresh python -m tests.lesson_stand --serve lite [--live-openai].
import { mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.LESSON_PLAYWRIGHT || 'playwright');
const publicMode = process.argv.includes('--live') ? 'real' : 'test-transport';
const target = 'evidence/reproducible-stand/screens';
const browser = await chromium.launch({
  ...(process.env.LESSON_CHROMIUM ? { executablePath: process.env.LESSON_CHROMIUM } : {}),
});
const context = await browser.newContext({ viewport: { width: 1440, height: 1020 } });
const personal = 'Проверь, есть ли у меня индивидуальные консультации по договору и дополнению. Если есть, помоги составить запрос на консультацию.';
const offer = 'Разрешить обработку';

await mkdir(target, { recursive: true });
const page = await context.newPage();
page.setDefaultTimeout(publicMode === 'real' ? 100000 : 20000);

async function ask(question) {
  const [loaded] = await Promise.all([
    page.waitForResponse(response => response.request().method() === 'GET' && /\/api\/chats\/[a-f0-9]{32}$/.test(response.url())),
    page.locator('#new-chat').click(),
  ]);
  const { id } = await loaded.json();
  await page.locator('.chat-list [data-chat="' + id + '"][aria-current=true]').waitFor();
  await page.getByRole('heading', { name: 'Чем помочь?' }).waitFor();
  await page.getByLabel('Ваш вопрос').fill(question);
  await page.getByRole('button', { name: 'Отправить', exact: true }).click();
}
async function shot(name) {
  await page.screenshot({ path: target + '/' + name + '.png', fullPage: true, animations: 'disabled' });
}
async function publicAnswer() {
  const answer = page.locator('.bubble.public').last();
  await answer.getByRole('link', { name: 'PUB-01 · п. 2.1' }).waitFor();
  if (publicMode === 'real' && (await answer.innerText()).includes('Тестовый перехват')) {
    throw new Error('Ожидался живой ответ GPT. Перезапустите стенд с --live-openai.');
  }
  if (publicMode === 'test-transport') {
    await answer.getByText(/Тестовый перехват/).waitFor();
  }
}

try {
  await page.goto('http://127.0.0.1:8112/');
  await page.getByText(/Учебный стенд LITE/).waitFor();
  await page.getByRole('button', { name: 'Демо-вход', exact: true }).click();
  await page.getByRole('button', { name: /Марина Андреевна Лебедева/ }).click();
  await page.getByRole('button', { name: 'Выйти', exact: true }).waitFor();

  await ask('Что входит в программу?');
  await publicAnswer();
  await shot('light-01-public-' + publicMode);

  await ask(personal);
  await page.getByRole('button', { name: offer, exact: true }).waitFor();
  await page.getByText('Вызовы закрытого обработчика: 0', { exact: true }).waitFor();
  await shot('light-02a-before-consent');
  await page.getByRole('button', { name: offer, exact: true }).click();
  await page.getByText('Вызовы закрытого обработчика: 1', { exact: true }).waitFor();
  await shot('light-02b-after-consent');

  await ask(personal);
  await page.getByRole('button', { name: 'Отказать', exact: true }).click();
  await page.getByRole('button', { name: 'Запросить обработку', exact: true }).waitFor();
  await shot('light-03-refusal');

  await ask('Что входит в программу? Проверь по моему договору CTR-101: доступны ли мне индивидуальные консультации?');
  await publicAnswer();
  await page.getByRole('button', { name: offer, exact: true }).waitFor();
  await shot('light-04-mixed-' + publicMode);
  console.log('Четыре проверки Лайт сохранены. Публичный транспорт: ' + publicMode);
} catch (error) {
  await mkdir('.local', { recursive: true });
  await page.screenshot({ path: '.local/lesson-screens-error.png', fullPage: true });
  throw error;
} finally {
  await browser.close();
}
