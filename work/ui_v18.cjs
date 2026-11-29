const { chromium } = require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs = require('fs');
const path = require('path');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const { execFileSync } = require('node:child_process');
const factor = require('./ui_mfa.cjs');

async function verify() {
  const ready = JSON.parse(fs.readFileSync(path.join(__dirname, process.env.READY_FILE), 'utf8'));
  assert(ready.webhook_port > 0 && ready.webhook_port !== Number(new URL(ready.url).port));
  const browser = await chromium.launch({ headless: true, executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
    await factor.login(page, ready);
    const stamp = Date.now();
    const app = 'fixture-callback-' + stamp;
    const secret = 'fixture-webhook-secret';
    const account = await page.evaluate(async stamp => {
      const record = await api('records/account', { record: { name: '抖音回调验收-' + stamp, platform: '抖音', business_line: '回调合成验收' } });
      showDetail(record);
      return record;
    }, stamp);
    await page.locator('[data-detail=oauth_webhook]').click();
    const form = page.locator('#edit-form');
    await form.locator('[name=application_id]').fill(app);
    await form.locator('[name=client_secret]').fill(secret);
    await form.locator('[name=reauth_password]').fill('ui-testing-password-2026');
    const saved = page.waitForResponse(response => new URL(response.url()).pathname === '/api/oauth/webhook-config' && response.request().method() === 'POST');
    await form.locator('button[type=submit]').click();
    const response = await saved;
    assert.equal(response.status(), 200);
    const config = await response.json();
    assert.equal(config.configured, true);
    assert.equal(config.listener_port, ready.webhook_port);
    assert(!JSON.stringify(config).includes(secret));
    await page.locator('#dialog').waitFor({ state: 'hidden' });

    const python = path.resolve(__dirname, '../.venv/Scripts/python.exe');
    execFileSync(python, [path.join(__dirname, 'seed_v18_webhook.py'), path.join(__dirname, process.env.DATA_DIR), account.id, app]);
    await page.evaluate(async id => showDetail(await api('record?id=' + id)), account.id);
    await page.locator('[data-detail=oauth_refresh]').waitFor();
    const url = `http://127.0.0.1:${ready.webhook_port}${config.callback_path}`;
    const post = (value, messageId, bad = false, target = url) => {
      const body = JSON.stringify(value);
      const signature = crypto.createHash('sha1').update(secret).update(body).digest('hex');
      return fetch(target, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Msg-Id': messageId,
                     'X-Douyin-Signature': bad ? '0'.repeat(40) : signature }, body });
    };
    const handshake = await post({ event: 'verify_webhook', client_key: app, content: { challenge: 413 } }, 'challenge');
    assert.equal(handshake.status, 200);
    assert.deepEqual(await handshake.json(), { challenge: 413 });
    const event = { event: 'unauthorize', client_key: app, from_user_id: 'fixture-webhook-openid', content: { scopes: ['user_info'] } };
    assert.equal((await post(event, 'revocation', true)).status, 403);
    assert.equal((await post(event, 'revocation', false, `http://127.0.0.1:${ready.webhook_port}/api/status`)).status, 404);
    const accepted = await post(event, 'revocation');
    assert.equal(accepted.status, 200);
    assert.deepEqual(await accepted.json(), { status: 'received' });
    const duplicate = await post(event, 'revocation');
    assert.deepEqual(await duplicate.json(), { status: 'duplicate' });
    const final = await page.evaluate(async ({ id, app }) => {
      const account = await api('record?id=' + id);
      showDetail(account);
      return { account, config: await api('oauth/webhook-config?application_id=' + app) };
    }, { id: account.id, app });
    assert.equal(final.account.status, '平台已撤权');
    assert.equal(final.account.scope, '');
    assert.equal(final.account.grant_version, 3);
    assert.equal(final.config.receipts.revoked, 1);
    assert.equal(await page.locator('[data-detail=oauth_refresh]').count(), 0);
    await page.screenshot({ path: path.join(__dirname, 'ui-v18-webhook.png') });
    console.log(JSON.stringify({ distinctListener: true, mfaConfigured: true, signedChallenge: true,
      invalidSignatureRejected: true, managementRouteUnavailable: true, revoked: true, duplicateReceipts: 1 }));
  } finally {
    await browser.close();
  }
}

verify().catch(error => { console.error(error); process.exit(1); });
