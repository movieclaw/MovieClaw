const { test, expect } = require('@playwright/test');
const { openDesktop, state } = require('./helpers.cjs');

// Matches any Han character EXCEPT the single autonym option "简体中文" inside language <select> menus.
function stripChineseAutonym(text) {
  return String(text || '').replace(/简体中文/g, '');
}

test.describe('connect.html 4-locale negotiation, CSP, and live language switching', () => {
  test.use({ locale: 'fr-FR' });

  test('negotiates unsupported fr-FR to English and switches live across de, es, zh-Hans without losing state', async ({ page, request }) => {
    const cspViolations = [];
    await page.addInitScript(() => {
      window.__csp = [];
      document.addEventListener('securitypolicyviolation', e => window.__csp.push(e.effectiveDirective));
    });
    await openDesktop(page, request, {
      pageUrl: '/connect.html',
      discoveredServers: [
        { name: 'Living Room NAS', url: 'http://192.168.1.20:3000', version: '0.34.0' },
        { name: 'Studio Server', url: 'http://192.168.1.21:3000', version: '0.34.0' },
      ],
    });

    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect(page.locator('#btn-connect')).toHaveText('Connect');
    await expect(page.locator('#btn-probe')).toHaveText('Test connection');
    await expect(page.locator('#btn-discover')).toHaveText('Discover on LAN');

    // Type URL and run LAN discovery, then switch languages live without losing typed URL or results
    await page.locator('#server-url').fill('http://nas.local:3000');
    await page.locator('#btn-discover').click();
    await expect(page.locator('#status')).toHaveText('Found 2 servers');
    await expect(page.locator('#discovered-list button')).toHaveCount(2);

    await page.locator('#connect-lang').selectOption('de');
    await expect(page.locator('html')).toHaveAttribute('lang', 'de');
    await expect(page.locator('#btn-connect')).toHaveText('Verbinden');
    await expect(page.locator('#status')).toHaveText('2 Server gefunden');
    await expect(page.locator('#server-url')).toHaveValue('http://nas.local:3000');
    await expect(page.locator('#discovered-list button')).toHaveCount(2);
    expect(/[\u4e00-\u9fff]/.test(stripChineseAutonym(await page.locator('.card').innerText()))).toBe(false);

    await page.locator('#connect-lang').selectOption('es');
    await expect(page.locator('html')).toHaveAttribute('lang', 'es');
    await expect(page.locator('#btn-connect')).toHaveText('Conectar');
    await expect(page.locator('#status')).toHaveText('Se encontraron 2 servidores');
    await expect(page.locator('#server-url')).toHaveValue('http://nas.local:3000');
    expect(/[\u4e00-\u9fff]/.test(stripChineseAutonym(await page.locator('.card').innerText()))).toBe(false);

    await page.locator('#connect-lang').selectOption('zh-Hans');
    await expect(page.locator('html')).toHaveAttribute('lang', 'zh-Hans');
    await expect(page.locator('#btn-connect')).toHaveText('连接');
    await expect(page.locator('#status')).toHaveText('找到 2 台服务器');

    const syncCalls = await page.evaluate(() => window.__fixture.calls.filter(c => c.command === 'set_app_locale'));
    expect(syncCalls.length).toBeGreaterThanOrEqual(4);
    expect(syncCalls.at(-1).args.locale).toBe('zh-Hans');
    expect(await page.locator('.card').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
    expect(await page.evaluate(() => window.__csp)).toEqual([]);
    expect(cspViolations).toEqual([]);
  });
});

test.describe('pre-login language switching and Accept-Language error localization', () => {
  test.use({ locale: 'de-DE' });

  test('preserves typed credentials across language switches and sends Accept-Language + X-MovieClaw-Timezone on login', async ({ page, request }) => {
    await openDesktop(page, request, {
      authenticated: false,
      nativeAuth: true,
      savedAccounts: [],
      loginFailures: 2,
      asciiTitles: true,
    });

    await expect(page.locator('html')).toHaveAttribute('lang', 'de');
    await expect(page.locator('#loginBtn')).toHaveText('Anmelden');

    await page.locator('#loginUser').fill('alice');
    await page.locator('#loginPass').fill('wrong-secret');
    await page.locator('#loginBtn').click();
    await expect(page.locator('#loginError')).toHaveText('Falsches Passwort, bitte erneut versuchen');

    // Switch to Spanish via custom dark dropdown without losing typed username/password
    await page.locator('#loginLangSelectTrigger').click();
    await page.getByRole('option', { name: 'Español', exact: true }).click();
    await expect(page.locator('html')).toHaveAttribute('lang', 'es');
    await expect(page.locator('#loginBtn')).toHaveText('Iniciar sesión');
    await expect(page.locator('#loginUser')).toHaveValue('alice');
    await expect(page.locator('#loginPass')).toHaveValue('wrong-secret');

    // Submit again and verify server receives Accept-Language: es + X-MovieClaw-Timezone
    await page.locator('#loginBtn').click();
    await expect(page.locator('#loginError')).toHaveText('Contraseña incorrecta, inténtalo de nuevo');

    const srv = await state(request);
    const logins = srv.nativeRequests.filter(r => r.command === 'native_password_login');
    expect(logins.map(r => r.acceptLanguage)).toEqual(['de', 'es']);
    expect(logins.every(r => r.timezone && r.timezone.length > 0)).toBe(true);
  });
});

test.describe('post-login 4-locale rendering, live in-app switching, server preference sync, and layout bounds', () => {
  test.use({ locale: 'en-US' });

  test('renders Home, Library, Detail, and Settings across en/de/es/zh-Hans with live switching and layout bounds', async ({ page, request }) => {
    const pageErrors = [];
    page.on('pageerror', err => pageErrors.push(err.message));

    await openDesktop(page, request, {
      asciiTitles: true,
      localCast: true,
      itemCount: 3102,
      libraries: [{ id: 1, name: 'Movies', kind: 'movie', stats: { item_count: 3102 } }],
    });

    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect(page.locator('[data-page="home"] span')).toHaveText('Home');
    await expect(page.locator('[data-page="favorites"] span')).toHaveText('My favorites');
    await expect(page.locator('[data-page="settings"] span')).toHaveText('Settings');
    expect(/[\u4e00-\u9fff]/.test(stripChineseAutonym(await page.locator('body').innerText()))).toBe(false);

    // Library wall count & sort dropdown in English
    await page.locator('#libraryNav [data-library-id="1"]').click();
    await expect(page.locator('#wallCount')).toHaveText('3102 items');
    expect(/[\u4e00-\u9fff]/.test(stripChineseAutonym(await page.locator('body').innerText()))).toBe(false);

    // Detail page credits & runtime in English
    await page.locator('#posterGrid .poster-card').first().click();
    await expect(page.locator('#btnPlay')).toBeVisible();
    await expect(page.locator('.detail-credits')).toContainText('Director');
    await expect(page.locator('.detail-credits')).toContainText('Christopher Nolan');
    await expect(page.locator('.detail-credits')).toContainText('Cillian Murphy and Emily Blunt');
    expect(/[\u4e00-\u9fff]/.test(stripChineseAutonym(await page.locator('body').innerText()))).toBe(false);

    // Settings live switch across Deutsch -> Español -> 简体中文 -> English + layout bounds check
    await page.locator('[data-page="settings"]').click();
    await expect(page.locator('.settings-body > .settings-card')).toHaveCount(6);

    for (const [targetLocale, optionLabel, expectedHeading, expectedNavHome] of [
      ['de', 'Deutsch', 'Einstellungen', 'Startseite'],
      ['es', 'Español', 'Ajustes', 'Inicio'],
      ['zh-Hans', '简体中文', '设置', '首页'],
      ['en', 'English', 'Settings', 'Home'],
    ]) {
      await page.locator('#setAppLangTrigger').click();
      await page.getByRole('option', { name: optionLabel, exact: true }).click();
      await expect(page.locator('html')).toHaveAttribute('lang', targetLocale);
      await expect(page.locator('.page-title')).toHaveText(expectedHeading);
      await expect(page.locator('[data-page="home"] span')).toHaveText(expectedNavHome);

      if (targetLocale !== 'zh-Hans') {
        const bodyText = stripChineseAutonym(await page.locator('#sidebar').innerText()) + '\n'
          + stripChineseAutonym(await page.locator('.settings-appearance').innerText()) + '\n'
          + stripChineseAutonym(await page.locator('.settings-about').innerText());
        expect(/[\u4e00-\u9fff]/.test(bodyText)).toBe(false);
      }

      // Layout overflow & control alignment bounds at both 1280px and 900px
      for (const width of [1280, 900]) {
        await page.setViewportSize({ width, height: 800 });
        const contentBox = await page.locator('#content').boundingBox();
        expect(await page.locator('#content').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
        const subBox = await page.locator('#setSubLangTrigger').boundingBox();
        const audioBox = await page.locator('#setAudioLangTrigger').boundingBox();
        expect(subBox.width).toBe(audioBox.width);
        for (const triggerId of ['#setAppLangTrigger', '#setSubLangTrigger', '#setAudioLangTrigger']) {
          const fits = await page.locator(`${triggerId} > span`).evaluate(el => el.scrollWidth <= el.clientWidth + 1);
          expect(fits).toBe(true);
        }
        for (const btn of await page.locator('.settings-page button').all()) {
          const box = await btn.boundingBox();
          expect(box.x).toBeGreaterThanOrEqual(contentBox.x - 1);
          expect(box.x + box.width).toBeLessThanOrEqual(contentBox.x + contentBox.width + 1);
        }
      }
      await page.setViewportSize({ width: 1280, height: 800 });
    }

    // Verify PUT /ui/preferences synced language preference to server and Accept-Language + X-MovieClaw-Timezone were sent
    const srv = await state(request);
    const prefSaves = srv.requests.filter(r => r.path === '/ui/preferences' && r.method === 'PUT');
    expect(prefSaves.map(r => r.body.language)).toEqual(['de', 'es', 'zh-Hans', 'en']);
    expect(prefSaves.map(r => r.acceptLanguage)).toEqual(['de', 'es', 'zh-Hans', 'en']);
    const apiRequests = srv.requests.filter(r => !r.path.endsWith('/cover'));
    expect(apiRequests.every(r => r.acceptLanguage && r.timezone)).toBe(true);
    expect(pageErrors).toEqual([]);
  });

  test('applies saved account ui_prefs.language from server when local preference is auto', async ({ page, request }) => {
    await openDesktop(page, request, {
      asciiTitles: true,
      uiPreferences: { language: 'es' },
      libraries: [{ id: 1, name: 'Movies', kind: 'movie', stats: { item_count: 10 } }],
    });
    await expect(page.locator('html')).toHaveAttribute('lang', 'es');
    await expect(page.locator('[data-page="home"] span')).toHaveText('Inicio');
    await expect(page.locator('[data-page="favorites"] span')).toHaveText('Mis favoritos');
  });
});
