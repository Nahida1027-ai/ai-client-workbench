const { chromium } = require('C:/Users/legion/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs = require('fs');
const path = require('path');
const assert = require('node:assert/strict');
const factor = require('./ui_mfa.cjs');

async function waitForResult(read, message) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    if (await read()) return;
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error(message);
}

async function verify() {
  const ready = JSON.parse(fs.readFileSync(path.join(__dirname, process.env.READY_FILE), 'utf8'));
  const browser = await chromium.launch({ headless: true, executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
  const password = 'ui-testing-password-2026';
  const errors = [];
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
    page.on('pageerror', error => errors.push(error.message));
    await factor.login(page, ready);
    const fixture = await page.evaluate(async stamp => {
      const a = await api('records/account', { record: { name: '批量重评甲-' + stamp, platform: '抖音', business_line: '游戏' } });
      const b = await api('records/account', { record: { name: '批量重评乙-' + stamp, platform: 'B站', business_line: '游戏' } });
      const sources = [];
      for (const account of [a, b]) {
        sources.push(await api('records/source', { record: {
          account_id: account.id, source_type: '主动咨询记录', external_id: 'regrade-' + account.id,
          author_name: '合成重评用户', content_text: '三角洲今晚找护航，怎么收费？',
          occurred_at: new Date().toISOString(), collection_basis: '仅供隔离界面验收的合成记录'
        } }));
      }
      accounts = await api('records/account');
      scope = '';
      shell();
      await loadView();
      return { a, b, sources };
    }, Date.now());
    const sourceIds = fixture.sources.map(source => source.id);
    await waitForResult(() => page.evaluate(async ids => {
      const leads = await api('records/lead');
      return ids.every(id => leads.some(lead => lead.source_id === id));
    }, sourceIds), 'Background source analysis did not create both fixture leads');

    const initial = await page.evaluate(async ids => {
      const leads = await api('records/lead');
      const own = leads.find(lead => lead.source_id === ids[0]);
      const outside = leads.find(lead => lead.source_id === ids[1]);
      await api('action', { name: 'review', id: own.id, data: { status: '已确认', reason: '核对合成线索' } });
      const customer = await api('action', { name: 'to_customer', id: own.id });
      return { own, outside, customer };
    }, sourceIds);
    const toggle = enabled => page.evaluate(async ({ account, enabled, password }) => {
      const grant = (await api('system-tasks?account_id=' + account)).find(task => task.task === 'source.analyze');
      return api('system-tasks', { account_id: account, task: grant.task, version: grant.version, enabled, password });
    }, { account: fixture.a.id, enabled, password });
    await toggle(false);

    await page.locator('[data-nav=scoring]').click();
    await page.locator('#scoring-account').selectOption(fixture.a.id);
    await page.locator('#scoring-preset').selectOption('delta_escort_draft');
    await page.locator('[data-scoring-preset]').click();

    async function confirmMutation(button, endpoint, useRegrade = false) {
      await page.locator(button).click();
      const form = page.locator('#edit-form');
      const reason = form.locator('[name=reason]');
      if (await reason.count()) await reason.fill('已经核对本次界面验收所用的评分规则');
      const choice = form.locator('[name=regrade_existing]');
      if (await choice.count()) {
        assert.equal(await choice.isChecked(), false);
        if (useRegrade) await choice.check();
      }
      await form.locator('[name=reauth_password]').fill(password);
      const pending = page.waitForResponse(response => new URL(response.url()).pathname === '/api/' + endpoint && response.request().method() === 'POST');
      await form.locator('button[type=submit]').click();
      const response = await pending;
      assert.equal(response.status(), 200);
      const body = await response.json();
      await page.locator('#dialog').waitFor({ state: 'hidden' });
      return body;
    }

    await confirmMutation('[data-scoring-save]', 'scoring-policy');
    const published = await confirmMutation('[data-scoring-publish]', 'scoring-policy/publish', true);
    assert.equal(published.regrade.status, 'paused');
    await page.getByText('账号的来源规则评分已暂停', { exact: false }).waitFor();
    await toggle(true);

    async function waitForComplete(revision) {
      await waitForResult(() => page.evaluate(async ({ account, revision }) => {
        const job = (await api('scoring-policy?account_id=' + account)).regrade;
        return job?.revision === revision && job.status === 'complete';
      }, { account: fixture.a.id, revision }), 'The requested rule version did not finish regrading');
      await page.locator('[data-regrade-refresh]').click();
      await page.getByText('已核对 1 条，重评 1 条', { exact: false }).waitFor();
    }
    await waitForComplete(published.active.revision);

    await page.locator('#scoring-config [name=name]').fill('第二版界面重评规则');
    await confirmMutation('[data-scoring-save]', 'scoring-policy');
    const next = await confirmMutation('[data-scoring-publish]', 'scoring-policy/publish');
    assert.equal(next.regrade.id, published.regrade.id);
    const beforeManual = await page.evaluate(async id => (await api('records/lead')).find(lead => lead.id === id), initial.own.id);
    assert.equal(beforeManual.rule_revision, published.active.revision);
    await confirmMutation('[data-scoring-regrade]', 'scoring-policy/regrade');
    await waitForComplete(next.active.revision);

    const final = await page.evaluate(async ids => {
      const leads = await api('records/lead');
      return { own: leads.find(lead => lead.id === ids[0]), outside: leads.find(lead => lead.id === ids[1]),
               history: await api('leads/score-history?lead_id=' + ids[0]) };
    }, [initial.own.id, initial.outside.id]);
    assert.equal(final.own.rule_revision, next.active.revision);
    assert.equal(final.own.status, '已确认');
    assert.equal(final.own.customer_id, initial.customer.id);
    assert.equal(final.own.contact_status, initial.own.contact_status);
    assert.equal(final.outside.rule_revision, initial.outside.rule_revision);
    assert.equal(final.outside.version, initial.outside.version);
    assert.equal(final.history.items.filter(item => item.refresh_reason === '批量重评').length, 2);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: path.join(__dirname, 'ui-v17-regrade.png'), fullPage: true });
    console.log(JSON.stringify({ queuedOnPublish: true, pausedAndResumed: true, startedLater: true, regraded: 2,
      preservedHumanReviewAndCRM: true, isolatedOtherAccount: true, browserErrors: errors.length }));
  } finally {
    await browser.close();
  }
}

verify().catch(error => { console.error(error); process.exit(1); });
