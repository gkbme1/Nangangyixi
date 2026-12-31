// 开发说明 §11 演示剧本走查（浏览器）。用法：
//   bash tests/e2e/run_walkthrough.sh   （推荐：临时目录从零准备数据、启动服务并运行本脚本）
//   或手动：DEMO_DATA_DIR=<目录> python -m backend.tools.gen_history --data <目录> && DEMO_DATA_DIR=<目录> python -m backend.offline.recognize
//   DEMO_DATA_DIR=<同一目录> uvicorn backend.api.main:app --port 8000      （先 npm run build）
//   BASE=http://127.0.0.1:8000 OUT=out/walk node tests/e2e/walkthrough.js
// 每一步截图到 OUT，并把检查结果打印成一行 JSON；有失败时退出码为 1。
const { chromium } = require('playwright')
const fs = require('fs')
const B = process.env.BASE || 'http://127.0.0.1:8000'
// 路由在 # 后面，只改 # 不会重新加载页面；加一个变化的查询参数保证每次都重新打开
let nGo = 0
const go = (p, path) => p.goto(`${B}/?n=${++nGo}#${path}`)
const OUT = (process.env.OUT || 'out/walk') + '/'
fs.mkdirSync(OUT, { recursive: true })
const api = (p, b) => fetch(B + p, b === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) }).then((r) => r.json())
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const results = []
const check = (step, ok, detail) => { results.push({ step, ok: !!ok, detail }); console.log(JSON.stringify({ step, ok: !!ok, detail })) }

;(async () => {
  const br = await chromium.launch()
  const ctx = await br.newContext({ viewport: { width: 1600, height: 1000 }, deviceScaleFactor: 1 })
  const errs = []
  const page = await ctx.newPage()
  page.on('pageerror', (e) => errs.push('pageerror: ' + e.message))
  page.on('console', (m) => { if (m.type() === 'error') errs.push(`${m.text()} ${m.location().url}`) })
  const shot = (name, loc) => (loc ? page.locator(loc).first() : page).screenshot({ path: OUT + name + '.png' })

  // ================================================================ 离线
  // 1. 总览：12 个批次，1 停车 1 异常
  await go(page, '/batches')
  await page.waitForSelector('.g-bar')
  const rows = await api('/api/batches')
  const n = (r) => rows.filter((x) => x.result === r).length
  await shot('off1_overview')
  check('离线1 总览', rows.length === 12 && n('trip') === 1 && n('abnormal') === 1, `批次 ${rows.length}，停车 ${n('trip')}，异常 ${n('abnormal')}`)
  // 1b. 一个批次一行、色条在行内；用途筛选切换页面后保留；策略弹窗链接到本体；总览上可直接确定用途
  const id0 = rows[1].id
  const oneRow = await page.evaluate(() => [...document.querySelectorAll('table.overview tbody tr')].every((t) => t.querySelector('.g-bar')) && document.documentElement.scrollWidth <= innerWidth)
  await page.locator('.usage-bar [data-use=unreviewed]').click()
  await page.getByRole('button', { name: '对比', exact: true }).click()
  await page.waitForURL(/#\/compare/)
  await page.locator('.topbar').getByRole('link', { name: '历史批次', exact: true }).click()
  await page.waitForSelector('.g-bar')
  const kept = await page.locator('.usage-bar [data-use=unreviewed].on').count()
  await page.locator('.usage-bar .chip').first().click()
  const tr0 = page.locator(`table.overview tr[data-batch="${id0}"]`)
  await tr0.locator('.tag-btn').click()
  const usable = await page.locator('.modal .review-box button').count()
  await page.keyboard.press('Escape')
  await tr0.locator('button.link').click()
  await page.locator('.modal a').first().click()
  await page.waitForSelector('.detail h2, .detail h3')
  const menu1 = await page.locator('.topbar nav a, .topbar > a').allInnerTexts()
  check('离线1b 总览联动与链接', menu1.filter((x) => x !== '投料导航 Demo').join() === '历史批次,经验库,在线导航' && oneRow && kept === 1 && usable === 4 && page.url().includes('/ontology?obj=SFC'), `一个批次一行 ${oneRow}；用途可选 ${usable} 项；策略 → ${decodeURIComponent(page.url().split('obj=')[1] ?? '')}`)

  // 2. 正常批次：色带与轮次；点 A 第 2 轮 → 前后 10 min 日志，相关置顶、无关可折叠
  const normal = rows.find((r) => r.result === 'normal')
  await go(page, `/batches/${normal.id}`)
  await page.waitForSelector('.seg-strip .chip')
  const aCol = page.locator('.seg-col', { has: page.locator('button.chip.loop[data-code="A"]') })
  await aCol.locator('.round-row button').nth(1).click()
  await page.waitForSelector('table.logs tbody tr.rel')
  const pre = await page.locator('.logs-side input[type=number]').first().inputValue()
  const relFirst = await page.$$eval('table.logs tbody tr', (trs) => { const k = trs.map((t) => t.classList.contains('rel')); const i = k.indexOf(false); return i < 0 || k.slice(i).every((x) => !x) })
  const nAll = await page.locator('table.logs tbody tr').count()
  await page.locator('.logs-side label', { hasText: '只看相关' }).locator('input').check()
  await sleep(200)
  const nRel = await page.locator('table.logs tbody tr').count()
  await page.locator('.logs-side label', { hasText: '只看相关' }).locator('input').uncheck()
  await shot('off2_batch_round')
  check('离线2 批次详情 / A 第 2 轮日志', pre === '10' && relFirst && nRel < nAll, `窗口前 ${pre} min；日志 ${nAll} 条，相关 ${nRel} 条置顶，只看相关时折叠其余`)

  // 2b. 每条日志只显示当前标注，点开才出现四个选项；连续的“确认”折叠成一行，点开能看全
  await go(page, `/batches/${normal.id}`)
  await page.waitForSelector('table.logs tr.fold')
  const nLog = await page.locator('table.logs tbody tr').count()
  await page.locator('table.logs tr.fold .link').first().click()
  const nOpen = await page.locator('table.logs tbody tr').count()
  const cell2 = page.locator('table.logs tbody tr', { has: page.locator('.label-btns .chip.sug') }).first().locator('.label-btns')
  const one2 = await cell2.locator('button').count()
  await cell2.locator('button').first().click()
  const cellOn = page.locator('.label-btns.picking')
  const four2 = await cellOn.locator('.chip').count()
  await cellOn.locator('.chip', { hasText: '不确定' }).click()
  await page.locator('.label-btns .chip.on', { hasText: '不确定' }).first().waitFor()
  check('离线2b 日志折叠与标注', nOpen > nLog + 2 && one2 === 1 && four2 >= 4 && !(await cellOn.count()), `折叠时 ${nLog} 行，展开 ${nOpen} 行；平时 ${one2} 个标注，点开 ${four2} 个`)

  // 3. 一键采纳系统建议
  await page.getByRole('button', { name: '采纳全部建议' }).click()
  await page.waitForSelector('p.ok')
  const msg3 = await page.locator('p.ok').textContent()
  check('离线3 采纳系统建议', /已采纳系统建议 \d+ 条/.test(msg3), msg3)

  // 3b. 批次用途（概要设计 v0.3 §3.2.3）：按初筛意见批量确定；初筛“待确定”的进入详情由专家判断
  await go(page, '/batches')
  await page.waitForSelector('.usage-bar')
  await page.getByRole('button', { name: '按初筛意见批量确定' }).click()
  await page.waitForSelector('p.ok')
  const msg3b = await page.locator('p.ok').textContent()
  await shot('off3_usage')
  let rows3 = await api('/api/batches')
  const pend = rows3.filter((r) => !r.review)
  for (const r of pend) {
    await go(page, `/batches/${r.id}`)
    await page.waitForSelector('.review-box')
    await page.locator('.review-box textarea').fill('经核实：热值偏低时 COT 短时波动，操作正常')
    await page.locator('.review-box').getByRole('button', { name: '参考批次' }).click()
    await page.waitForSelector('p.ok')
  }
  if (pend.length) await shot('off3_usage_detail')
  rows3 = await api('/api/batches')
  const nu = (u) => rows3.filter((r) => r.review?.usage === u).length
  check('离线3b 批次用途', rows3.every((r) => r.review) && nu('abnormal') === 2 && rows3.filter((r) => r.review.usage === 'abnormal').every((r) => r.review.reason),
    `${msg3b}；专家逐个确定 ${pend.map((r) => r.id).join('、') || '无'} → 参考 ${nu('reference')} / 异常 ${nu('abnormal')}（原因已写明）`)

  // 4. 对比页：A、5 个批次 → 两种动作顺序、不同提量
  const five = rows.filter((r) => r.result === 'normal').slice(0, 5).map((r) => r.id)
  await go(page, `/compare?block=A&batches=${five.join(',')}`)
  await page.waitForSelector('canvas')
  await sleep(800)
  const body4 = await page.locator('.page').innerText()
  await shot('off4_compare')
  const cmp = await api(`/api/compare?block=A&batches=${five.join(',')}`)
  const heads = new Set(cmp.skeletons.map((s) => s.skeleton.split('→')[0]))
  const steps = new Set(cmp.rounds.map((r) => r.feed_step))
  check('离线4 批次对比', heads.has('FEED_UP') && heads.has('FUEL_UP') && steps.size > 2 && /动作顺序/.test(body4), `动作顺序 ${cmp.skeletons.map((s) => s.skeleton).join(' / ')}；提量幅度 ${[...steps].sort().join(', ')}`)

  // 4b. 单轮提取：规则 + 总结 → 历史案例 → 归纳为候选经验
  await go(page, `/batches/${normal.id}?seg=${encodeURIComponent('A#2')}`)
  await page.getByRole('button', { name: '提取成经验' }).click()
  await page.waitForSelector('.distill-rule table')
  const sum4 = await page.locator('.distill-text').inputValue()
  await shot('off4_distill')
  await page.getByRole('button', { name: '存为历史案例' }).click()
  const ok4 = await page.locator('.modal p.ok', { hasText: '已存为' }).textContent()
  await page.locator('.modal').getByRole('button', { name: '归纳为候选经验' }).click()
  const ind4 = await page.locator('.modal p.ok', { hasText: '已归纳为候选经验' }).textContent()
  await shot('off4_induced')
  check('离线4b 单轮提取', /提量|加燃料/.test(sum4) && /已存为历史案例 CASE-/.test(ok4) && /已归纳为候选经验 EXP-/.test(ind4), sum4)

  // 4b1. 批次未定用途：弹窗里直接确定为参考批次，已改的总结保留
  await api(`/api/batches/${normal.id}/review`, { usage: 'pending', reason: '' })
  await go(page, `/batches/${normal.id}?seg=${encodeURIComponent('A#3')}`)
  await page.getByRole('button', { name: '提取成经验' }).click()
  await page.waitForSelector('.distill-rule table')
  const off = await page.getByRole('button', { name: '存为历史案例' }).isDisabled()
  const ro4 = await page.locator('.distill-text').evaluate((e) => e.readOnly)            // 没接 AI：文字只读，改表单刷新文字
  await page.getByLabel('每轮提量').fill('2.25')
  await page.waitForFunction(() => document.querySelector('.distill-text').value.includes('2.25 t/h'))
  await shot('off4_usage')
  await page.locator('.distill-usage').getByRole('button', { name: '确定为参考批次' }).click()
  await page.waitForFunction(() => [...document.querySelectorAll('.modal button')].some((x) => x.textContent === '存为历史案例' && !x.disabled))
  const kept4 = (await page.locator('.distill-text').inputValue()).includes('2.25 t/h')
  const use4 = (await api('/api/batches')).find((r) => r.id === normal.id).review.usage
  await shot('off4_usage_done')
  check('离线4b 弹窗确定参考批次', off && ro4 && kept4 && use4 === 'reference', `确定前不能保存 ${off}；文字只读 ${ro4}，改动保留 ${kept4}；用途 ${use4}`)

  // 4b2. 当前情况条件组：加条件 → 自动试算，文字自动刷新
  await go(page, `/batches/${normal.id}?seg=${encodeURIComponent('A#4')}`)
  await page.getByRole('button', { name: '提取成经验' }).click()
  await page.locator('.sit-trial p.ok').waitFor()
  await page.locator('.sit-head').getByRole('button', { name: '+ 条件', exact: true }).click()
  const leaf = page.locator('.sit-leaf').last()
  await leaf.getByLabel('判定量').selectOption('fg_p')
  await leaf.getByLabel('取值方式').selectOption('低低联锁值')
  await leaf.getByLabel('加减').fill('20')
  await leaf.getByLabel('持续秒数').fill('60')
  await page.locator('.sit-leaf.yes', { has: page.getByLabel('加减') }).waitFor()
  const tri = await page.locator('.sit-trial').innerText()
  await shot('off4_situation')
  await page.waitForFunction(() => document.querySelector('.distill-text').value.includes('低低联锁值+20'))
  // 4b3. COT 波动的统计时长可填：本轮值按新时长重算，文字跟着变
  await page.locator('.sit-head').getByRole('button', { name: '+ 条件', exact: true }).click()
  const sw = page.locator('.sit-leaf').last()
  await sw.getByLabel('判定量').selectOption('cot_swing')
  await sw.getByLabel('数值').fill('30')
  await sw.locator('.sit-info b').waitFor()
  const at5 = await sw.locator('.sit-info b').innerText()
  await sw.getByLabel('统计时长（分钟）').fill('10')
  await page.waitForFunction((x) => { const b = [...document.querySelectorAll('.sit-leaf')].pop().querySelector('.sit-info b'); return b && b.textContent !== x }, at5)
  await sw.locator('.sit-info', { hasText: '参考轮' }).waitFor()
  await page.waitForFunction(() => document.querySelector('.distill-text').value.includes('前 10 分钟内 COT 波动'))
  const at10 = await sw.locator('.sit-info b').innerText()
  await shot('off4_window')
  await sw.getByLabel('统计时长（分钟）').fill('')
  await page.locator('.modal p.error', { hasText: '统计时长没有填' }).waitFor()
  const noSave = await page.getByRole('button', { name: '存为历史案例' }).isDisabled()
  check('离线4b COT 波动时长可填', at5 !== at10 && noSave, `5 分钟 ${at5}；10 分钟 ${at10}`)
  check('离线4b 当前情况条件组', /参考轮 \d+\/\d+ 符合/.test(tri), tri.match(/本阶段.*/)?.[0])

  // 4c. 界面配置 AI：测试连接 → 保存即生效（不重启）→ 改文字 → 核对差异 → 采用
  const stub = require('http').createServer((q, r) => { let b = ''; q.on('data', (x) => (b += x)); q.on('end', () => {
    const sys = JSON.parse(b).messages[0].content
    const out = sys.includes('JSON') ? JSON.stringify({ situation: { join: 'and', items: [{ q: 'hv_level', op: 'eq', value: '正常' }, { q: 'load_pct', op: 'between', value: [0, 70] }, { q: 'cot_swing', op: 'lt', value: 5, scope: 'both', window_s: 600 }] },
      skeleton: ['FEED_UP', 'FUEL_UP'], params: { feed_step: 3, fuel_ratio: 2.5, fuel_delay_s: 60, wait_min: 2 }, unmapped: ['风很大时先不做'] }) : '正常'
    r.end(JSON.stringify({ choices: [{ message: { content: out } }] })) }) })
  await new Promise((r) => stub.listen(0, '127.0.0.1', r))
  await go(page, `/batches/${normal.id}?seg=${encodeURIComponent('A#3')}`)
  await page.getByRole('button', { name: '提取成经验' }).click()
  await page.waitForSelector('.distill-rule table')
  await page.locator('.modal').getByRole('button', { name: 'AI 设置' }).click()
  const dlg = page.locator('.ai-form')
  await dlg.getByLabel('服务地址').fill(`http://127.0.0.1:${stub.address().port}/v1`)
  await dlg.getByLabel('模型名').fill('stub')
  await dlg.getByLabel('密钥').fill('walk-key')
  await dlg.getByLabel('开启 AI').check()
  await dlg.getByRole('button', { name: '测试连接' }).click()
  await dlg.locator('p.ok', { hasText: '连接正常' }).waitFor()
  await shot('off4_ai')
  await dlg.getByRole('button', { name: '保存' }).click()
  await page.waitForFunction(() => !document.querySelector('.distill-text').readOnly)
  if (await dlg.count()) await page.locator('.modal').last().getByRole('button', { name: '关闭' }).click()
  await page.locator('.distill-text').fill('热值正常、负荷 0～70% 时，投料前 10 分钟 COT 波动小于 5 度：风很大时先不做，每炉膛提量 3 t/h，60 s 后按 2.5 %/(t/h) 跟燃料，等待 2 min。')
  const lock4 = await page.getByRole('button', { name: '存为历史案例' }).isDisabled()
  await page.getByRole('button', { name: '让 AI 更新规则' }).click()
  const rev4 = await page.locator('.distill-review').innerText()
  await shot('off4_review')
  await page.getByRole('button', { name: '采用这些修改' }).click()
  await page.waitForFunction(() => document.querySelector('.distill-text').value.includes('COT 波动 小于 5'))
  const save4 = await page.getByRole('button', { name: '存为历史案例' }).isEnabled()
  check('离线4d 改文字由 AI 解析并确认', lock4 && save4 && /COT 波动/.test(rev4) && /规则表达不了/.test(rev4) && /前 10 分钟内 COT 波动/.test(rev4) && !/没有进入规则/.test(rev4), rev4.replace(/\s+/g, ' ').slice(0, 120))
  const cfg4 = await api('/api/admin/ai')
  const off4 = await api('/api/admin/ai', { ...cfg4, enabled: false, key: '' })
  stub.close()
  check('离线4c 界面配置 AI', cfg4.key_state === 'saved' && !JSON.stringify(cfg4).includes('walk-key') && !off4.ai.enabled, `密钥 ${cfg4.key_state}，关闭后 enabled=${off4.ai.enabled}`)

  // 5s. 设置 → 提取设置：六部分；去掉一个操作后重新提取不再出现，恢复默认后回来
  await go(page, '/experiences')
  const setting = async (n) => { await page.locator('.menu > button').click(); await page.locator('.menu-list').getByText(n, { exact: true }).click() }
  await setting('提取设置')
  await page.waitForSelector('.setup .setup-grid')
  const n5s = await page.locator('.setup [data-pane]').count()
  const tick5 = (n) => page.getByRole('checkbox', { name: n, exact: true })
  await page.locator('.setup [data-pane="ops"]').click()
  const lock5 = await tick5('统计 提量').isDisabled()
  await tick5('统计 风门微调').uncheck()
  await page.locator('.setup [data-pane="event"]').click()
  await tick5('原料压力 波动').check()
  await shot('off5_setup')
  await page.getByRole('button', { name: '保存并重新提取' }).click()
  await page.waitForSelector('p.ok:has-text("提取完成")', { timeout: 120000 })
  const its5 = (await api('/api/experiences')).items.map((i) => i.id), set5 = await api('/api/extract-setup')
  await setting('提取设置')
  await page.getByRole('button', { name: '恢复默认' }).click()
  await page.getByRole('button', { name: '只保存' }).click()
  await page.waitForSelector('p.ok:has-text("提取设置已保存")')
  const back5 = await api('/api/extract-setup')
  check('离线5s 提取设置', n5s === 6 && lock5 && !its5.includes('OP-DAMPER') && its5.length > 5 && set5.value.event.includes('feed_p_swing') && !back5.changed, `去掉风门后 ${its5.length} 条，恢复默认 ${!back5.changed}`)

  // 5. 经验库：提取 → 推荐 + 另一种 + 风险；确认 → 发布（自动先做回放验证）
  await go(page, '/experiences')
  await page.waitForSelector('.toolbar')
  const v0 = (await api('/api/ontology/versions')).current
  await page.getByRole('button', { name: '提取', exact: true }).click()
  await page.waitForSelector('p.ok:has-text("提取完成")', { timeout: 120000 })
  const items = (await api("/api/experiences")).items
  const rec = items.find((i) => i.attrs.bind_to === 'A' && i.attrs.level_suggested === '推荐' && /低/.test(i.attrs.hv_level))
    || items.find((i) => i.attrs.bind_to === 'A' && i.attrs.level_suggested === '推荐')
  const alt = items.find((i) => i.attrs.level_suggested === '可选')
  const risk = items.find((i) => i.type === 'RiskPattern')
  await shot('off5_extracted')
  const dyn = items.find((i) => i.id === 'DYN-A-LAG-F')
  const card5 = (id) => page.locator(`.exp-card[data-id="${id}"]`)
  const line5 = await card5(rec.id).innerText()
  await card5(rec.id).click()
  const pane = (k) => page.locator(`.exp-detail [data-pane="${k}"]`).click({ timeout: 60000 })
  await page.locator('.exp-detail .questions li').first().waitFor({ timeout: 60000 })
  const sum5 = await page.locator('.exp-detail').innerText()
  await shot('off5_summary')
  const q5 = await page.locator('.exp-detail .questions li:not(.done)').count()
  await page.locator('.exp-detail .questions').getByRole('button', { name: '答复' }).first().click()
  await page.locator('.exp-detail .questions input').first().fill('按规程执行')
  await page.locator('.exp-detail').getByRole('button', { name: '保存意见' }).first().click()
  await page.locator('.exp-detail summary', { hasText: '已答复 1 个' }).click({ timeout: 60000 })
  await page.locator('.exp-detail .answer', { hasText: '按规程执行' }).waitFor({ timeout: 60000 })
  await shot('off5_detail')
  await page.locator('.exp-detail .exp-edit > summary').click()
  const det5 = await page.locator('.exp-detail').innerText()
  await shot('off5_detail_edit')
  await pane('proof')
  const prf5 = await page.locator('.exp-detail').innerText()
  await shot('off5_detail_proof')
  check('离线5h 经验卡片与详情分页', line5.trim().split('\n').length <= 5 && /每轮/.test(line5) && await page.locator('.exp-detail [data-pane]').count() === 2 && /什么时候用/.test(sum5) && /怎么做/.test(sum5) && /看证据/.test(sum5) && !/P25|第 1 轮|必要条件/.test(sum5) && /证据批次/.test(prf5) && !/必要条件/.test(prf5) && !/循环块/.test(sum5), sum5.replace(/\s+/g, ' ').slice(0, 160))
  check('离线5b 条件分类 / 来源 / 专家意见', q5 > 0 && /必要条件/.test(det5) && /辅助条件/.test(det5) && /历史中位数/.test(det5) && /可信程度/.test(prf5 + sum5), `待确认 ${q5} 项，已答复 1 项`)
  // 5b2. 本阶段综合分析：三页，统计部分不依赖 AI；没有直接改经验的按钮；点编号回到经验详情
  await page.locator('.stage-tab[data-code="A"]').click()
  await page.getByRole('button', { name: 'AI 综合诊断' }).click()                     // 未开启时只说明怎么开，不发送
  const aiOff = await page.locator('.stage-brief .muted', { hasText: '没有开启' }).waitFor({ timeout: 60000 }).then(() => true)
  await page.locator('.modal').getByRole('button', { name: '关闭' }).click()
  await page.getByRole('button', { name: '本阶段综合分析' }).click()
  const sb = page.locator('.stage-brief')
  await sb.locator('.effect table').first().waitFor({ timeout: 60000 })
  const ef0 = await sb.innerText()
  await shot('off5_effect_plain')
  await sb.getByRole('button', { name: '去填标准' }).click()                            // 标准由专家填；填完回来才有总分
  for (const [n, x] of [['COT 稳定 满分标准', 2], ['COT 稳定 0 分标准', 12], ['COT 稳定 权重', 3], ['用时 满分标准', 30], ['用时 0 分标准', 100], ['用时 权重', 2]]) await page.getByLabel(n, { exact: true }).fill(String(x))
  await shot('off5_effect_standard')
  await page.getByRole('button', { name: '保存标准' }).click()
  await page.waitForSelector('.setup-acts:has-text("已保存")')
  await page.locator('.modal').getByRole('button', { name: '关闭' }).click()
  await page.getByRole('button', { name: '本阶段综合分析' }).click()
  await sb.locator('.effect table').first().waitFor({ timeout: 60000 })
  const ef1 = await sb.innerText()
  await shot('off5_effect_scored')
  check('离线5j 效果对比', /还没有填标准/.test(ef0) && !/总分/.test(ef0) && /总分/.test(ef1) && /(效果更优|接近)/.test(ef1) && /碰到底线/.test(ef1), (ef1.match(/(按现在的标准[^\n]*|“[^\n]*接近[^\n]*)/) || [''])[0])
  await sb.locator('[data-tab="gap"]').click()
  const ov = await sb.innerText(), ga = ov                                          // 重叠和缺口直接列出，两张大表收起
  const shut5 = !(await sb.locator('[data-fold="factor"] table').first().isVisible()) && !(await sb.locator('[data-fold="batch"] table').first().isVisible())
  await shot('off5_stage_gaps')
  await sb.locator('[data-fold="factor"] > summary').click()
  const fa = await sb.locator('[data-fold="factor"]').innerText()
  await shot('off5_stage_factors')
  await sb.locator('[data-fold="factor"] > summary').click()
  await sb.locator('[data-fold="batch"] > summary').click()
  const nb = await sb.locator('[data-fold="batch"] tbody tr').count(), bad = await sb.locator('tr.bad').count()
  await shot('off5_stage_batches')
  await sb.locator('[data-tab="ai"]').click()
  const no5 = await sb.innerText(), act5 = await page.locator('.modal').getByRole('button', { name: /^(确认|驳回|发布|开始诊断)/ }).count()
  await sb.locator('[data-tab="gap"]').click()
  const to5 = await sb.locator('td button.link').first().innerText()
  await sb.locator('td button.link').first().click()
  await page.locator(`.exp-card.on[data-id="${to5}"]`).waitFor()
  check('离线5g 本阶段综合分析', shut5 && /顺序相反/.test(ov) && nb >= 10 && bad > 0 && /碰巧的可能/.test(fa) && /火焰状态/.test(ga) && /没有开启/.test(no5) && act5 === 0 && aiOff, `${nb} 个批次，其中 ${bad} 个本阶段出过问题`)
  await page.locator('.stage-tab').first().click()
  // 5c. 做法差异：大步、小步两组并列，批次少时不下结论；专家选用后参数、文字、待确认问题一起更新
  await card5('EXP-A-N-1').click()
  await pane('proof')
  await page.locator('.differ .diff[data-kind="amount"]').waitFor({ timeout: 60000 })
  const df5 = page.locator('.differ .diff[data-kind="amount"]')
  const was5 = await df5.innerText()
  await df5.locator('summary', { hasText: '比较了哪些工况' }).click()
  await df5.scrollIntoViewIfNeeded()
  await shot('off5_differ')
  await shot('off5_differ_box', '.differ')
  const wide5 = await page.locator('.differ .diff').evaluateAll((xs) => xs.some((x) => [...x.querySelectorAll('table')].some((t) => t.getBoundingClientRect().right > x.getBoundingClientRect().right + 1)))
  await df5.locator('tbody tr').nth(1).getByRole('button', { name: '选用' }).click()
  await page.locator('.differ .src', { hasText: '专家选用' }).waitFor({ timeout: 60000 })
  const sm5 = (await api('/api/experiences')).items.find((i) => i.id === 'EXP-A-N-1').attrs
  await page.locator('.differ .diff[data-kind="amount"] tbody tr').first().getByRole('button', { name: '选用' }).click()
  await page.waitForFunction(() => /专家选用/.test(document.querySelector('.differ .diff[data-kind="amount"] tbody tr')?.textContent ?? ''), null, { timeout: 60000 })
  const lg5 = (await api('/api/experiences')).items.find((i) => i.id === 'EXP-A-N-1').attrs
  check('离线5f 做法差异', !wide5 && /4 个/.test(was5) && /系统初值/.test(was5) && !/按此条件分成/.test(was5) && sm5.params.feed_step.median < lg5.params.feed_step.median && /选用以上/.test(lg5.text) && lg5.answers['spread:feed_step'], `小步 ${sm5.params.feed_step.median}，大步 ${lg5.params.feed_step.median}`)
  // 5d. 作用范围：风门是事件级，单独一条；没有稳定条件的只作历史操作事实
  await setting('提取设置')
  await page.locator('.setup [data-pane="scope"]').click()
  await page.waitForSelector('.scope-table')
  const scopeTxt = await page.locator('.scope-table').innerText()
  await shot('off5_scope_table')
  await page.locator('.modal').getByRole('button', { name: '关闭' }).click()
  await page.getByRole('button', { name: '更多筛选' }).click()
  await page.locator('.scope-pick button', { hasText: '事件级' }).click()
  await card5('OP-DAMPER').click()
  await pane('proof')
  await page.locator('.exp-detail summary', { hasText: '11 项' }).click()
  const c11 = await page.locator('.exp-detail .card11 th').allInnerTexts()
  const opTxt = await page.locator('.exp-detail').innerText()
  await shot('off5_scope')
  check('离线5d 作用范围与触发条件', /风门微调/.test(scopeTxt) && c11.length === 11 && /事件级/.test(opTxt) && /氧含量/.test(opTxt) && !/风门/.test(rec.attrs.text), `11 项：${c11.join('、')}`)
  await page.locator('.scope-pick button', { hasText: '全部' }).click()
  // 5e. 按阶段切换：只剩该阶段的经验，跨阶段的经验在每个阶段都能看到
  await page.locator('.stage-tab[data-code="B"]').click()
  const stHeads = await page.locator('.stage-head').allInnerTexts(), idsB = await page.locator('.exp-card .exp-id').allInnerTexts()
  await shot('off5_stage')
  await page.locator('.stage-tab', { hasText: '全部阶段' }).click()
  const nHeads = await page.locator('.stage-head').count()
  check('离线5e 按阶段分类', stHeads.length === 1 && /70–90/.test(stHeads[0]) && idsB.includes('OP-DAMPER') && !idsB.some((x) => /-A-/.test(x)) && nHeads > 3, `${stHeads[0].replace(/\s+/g, ' ')}；全部阶段共 ${nHeads} 组`)
  for (const it of [rec, risk, dyn, { id: 'OP-DAMPER' }]) {
    await card5(it.id).click()
    await page.getByRole('button', { name: '确认', exact: true }).click()
    await sleep(400)
  }
  await page.getByRole('button', { name: /^发布/ }).click()
  await page.waitForFunction(() => /已发布新版本|未发布：/.test(document.body.innerText), null, { timeout: 300000 })
  const msg5 = await page.locator('p.ok, p.error').first().textContent()
  await shot('off5_published')
  const v1 = (await api('/api/ontology/versions')).current
  const lv = (await api('/api/experiences')).items.find((i) => i.id === rec?.id)?.attrs.level
  check('离线5 经验提取 / 确认 / 发布', rec && alt && risk && v1 !== v0 && /已发布/.test(msg5) && lv === '推荐',
    `待确认 ${items.length} 条（推荐 ${rec?.id}，另一种 ${alt?.id}，风险 ${risk?.id}：${risk?.attrs.message?.slice(0, 30)}…）；确认 ${rec?.id}（推荐级别 ${lv}）、${risk?.id} → ${msg5}`)

  // 5c. 工况场景：样本数、数据不足、对应经验
  await go(page, '/scenes')
  await page.locator('.scene-list tr.pick').first().waitFor({ timeout: 60000 })
  await page.getByRole('button', { name: '原料压力偏低' }).first().click()
  const sc1 = await page.locator('.scene-detail').innerText()
  await page.getByRole('button', { name: '已提量、未跟燃料' }).first().click()
  const sc2 = await page.locator('.scene-detail').innerText()
  await shot('off5_scenes')
  check('离线5c 工况场景', /数据不足/.test(sc1) && /DYN-A-LAG-F/.test(sc2) && /已发布/.test(sc2), sc1.replace(/\s+/g, ' ').slice(0, 60))

  // 5f. 经验库：多条经验同时适用时怎么选（平时只有一个问号，鼠标停上去才显示）
  await go(page, '/experiences')
  const pr = page.locator('.pick-rule')
  await pr.waitFor()
  const shut = !(await pr.locator('ol').count())
  await pr.hover()
  const prT = await pr.locator('ol').innerText()
  await shot('off5_pick_rule')
  check('离线5f 择优规则说明', shut && ['做法一致', '推荐级别', '条件更具体', '匹配程度', '样本批次数'].every((x, k, a) => prT.indexOf(x) > (k ? prT.indexOf(a[k - 1]) : -1)), prT.replace(/\s+/g, ' ').slice(0, 80))

  // 6. 本体浏览：三个视图共用步序条与详情；页面上没有 JSON 和表达式；?obj= 定位
  await go(page, '/ontology')
  await page.locator('.sfc-strip .chip[data-code="A"]').click()
  await page.waitForSelector('.onto-know [data-obj="RULE-A"]')
  await page.waitForSelector('.detail .rel-row')
  await sleep(500)
  const know = page.locator('.onto-know'), kT = await know.innerText(), dA = await page.locator('.detail').innerText()
  await shot('off6_onto_A')
  const codey = (t) => /[{}]|null|undefined|\w\.\w+_\w|\bhold\(|\babs\(/.test(t)
  const sA = (await api('/api/ontology/object/SFC:A')).sfc
  check('离线6 本体浏览·工艺与经验', (await know.locator(`[data-obj="${rec.id}"]`).count()) === 1 && (await page.locator('.detail [data-obj="RULE-A"]').count()) === 1
    && ['退出判据', '负荷不低于 69.5%', '每轮提量\n2 t/h', '跟进延时\n30 s', '780～800 ℃', '自动推理链'].every((x) => kT.includes(x))
    && kT.includes(`作用回路 ${sA.related_loops.length}`) && kT.includes(`关联信号 ${sA.related_signals.length}`) && !codey(kT) && !codey(dA),
    `${sA.criteria.length} 条判据、${sA.experiences.length} 条经验 → ${sA.related_loops.length} 个回路 → ${sA.related_signals.length} 个信号`)
  // 自动推理明细里点回路，右侧换成回路详情，中间仍是这一步
  await know.locator('.onto-loops summary').click()
  await know.locator('.onto-loops [data-obj="FIC01000A"]').click()
  await page.locator('.detail .det-name', { hasText: 'FIC01000A' }).waitFor()
  const keep = (await page.locator('.onto-head h3').innerText()).includes('0–70%')
  await page.locator('[data-view="plant"]').click()
  const plantOn = await page.locator('.topo [data-obj="FIC01000A"].on').waitFor({ timeout: 5000 }).then(() => true, () => false)
  await go(page, '/ontology?obj=FeedHeader')
  await page.locator('.detail .det-name', { hasText: '原料总管' }).waitFor()
  await page.waitForSelector('.topo')
  hdrText = await page.locator('.detail').innerText()
  const topoT = await page.locator('.topo').innerText()
  await shot('off6_onto_header')
  check('离线6b 装置拓扑', keep && plantOn && /F-001/.test(hdrText) && /F-002/.test(hdrText) && /供给/.test(hdrText)
    && ['原料总管', '燃料气系统', '裂解炉 F-001', '裂解炉 F-002', '炉膛 A', '炉膛 B', '炉管组', '二级喷枪 24 支', '稀释蒸汽'].every((x) => topoT.includes(x)), '公用系统 → 2 台炉 → 4 个炉膛 → 回路；?obj= 直接定位')
  // 关系图谱：默认局部，节点数有限；可切到全局
  const counts = []
  for (const id of ['SFC:A', 'F-001', 'FeedHeader', 'RULE-A', 'LIMIT-02']) {
    await go(page, `/ontology?obj=${encodeURIComponent(id)}&view=graph`)
    counts.push(+(await page.locator('[data-nodes]').getAttribute('data-nodes')))
  }
  await shot('off6_onto_graph')
  await go(page, '/ontology?obj=PIC00010.PV&view=graph')          // 点右侧“原料总管”节点，图和详情都换成它
  await page.locator('.detail .det-name', { hasText: 'PIC00010.PV' }).waitFor()
  await sleep(500)
  const cv = await page.locator('.onto-local canvas').boundingBox()
  await page.mouse.click(cv.x + cv.width * 0.71, cv.y + cv.height * 0.5)      // 该列只有它一个，居中
  const moved = await page.locator('.detail .det-name', { hasText: '原料总管' }).filter({ hasNotText: 'PIC' }).waitFor({ timeout: 5000 }).then(() => page.url().includes('obj=FeedHeader'), () => false)
  await page.getByText('查看全局图谱').click()
  await page.waitForSelector('.onto-whole .filters')
  const whole = +(await page.locator('.graph-note').innerText()).split(' ')[0]
  await page.locator('.onto-whole .type-row', { hasText: '联锁' }).locator('input').uncheck()
  const less = +(await page.locator('.graph-note').innerText()).split(' ')[0]
  check('离线6c 关系图谱', moved && counts.every((n) => n >= 3 && n <= 20) && whole > 100 && less === whole - 10, `局部 ${counts.join('/')} 个节点；全局 ${whole} 个，去掉联锁 ${less} 个`)

  // 7. 策略与机制：四个模块、数值取自接口、不出现内部代码，链接能到本体浏览
  const mech = await api('/api/meta/mechanisms')
  await go(page, '/')
  await setting('策略与机制')
  await page.waitForSelector('.mech-sec')
  let mt = '', opened = 0
  const srcs = []                                                       // 每页的来源标签
  const tabs = page.locator('.mech-nav [role=tab]'), nTabs = await tabs.count()
  for (let i = 0; i < nTabs; i++) {                                     // 逐个标签：门槛表默认全收起，点开后再核对数值
    await tabs.nth(i).click()
    await page.waitForSelector(`.mech-nav [role=tab]:nth-child(${i + 1})[aria-selected=true]`)
    opened += await page.locator('.mech details[open]').count()
    srcs.push(await page.locator('.mech-src').allInnerTexts())
    await page.locator('.mech details > summary').evaluateAll((xs) => xs.forEach((x) => x.click()))
    mt += await page.locator('.mech').innerText()
    await page.screenshot({ path: OUT + `off7_mechanisms_${i + 1}.png`, fullPage: true })
  }
  const facts = ['不依赖大模型', '首次加燃料的时刻 − 首次提量的时刻', '超过同阶段全部正常参考轮的最大提量'].every((x) => mt.includes(x))
  // 每张门槛表的标签与接口给的文件一致；其余规则各有标签，第 4 页不加
  const nSrc = (i, t) => srcs[i].filter((x) => x === t).length, base = (t) => `${t.file.startsWith('ontology/') ? '本体' : '配置'} · ${t.file.split('/').pop()}`
  const tagged = ['segment', 'distill', 'online'].every((id, i) => mech.tables.filter((t) => t.module === id).every((t) => srcs[i].includes(base(t))))
    && nSrc(0, '本体 · sfc.yaml') === 5 && nSrc(0, '程序') === 1 && nSrc(1, '程序') === 3 && nSrc(2, '程序') === 3
    && srcs[2].includes('本体 · rules.yaml') && srcs[2].includes('本体 · constraints.yaml') && !srcs[3].length
  const nMark = (k) => mech.assumed.filter((a) => a.mark === k).length
  const marked = mt.includes(`共 ${nMark('assumed')} 项假设、${nMark('calibrate')} 项待标定`)
  const lost = mech.tables.flatMap((t) => t.rows).filter((r) => !mt.includes(r.text)).map((r) => r.label)
  const codes = mt.match(/\b(FEED_UP|FUEL_UP|cot_avg|load_pct|min_batches|slope\(|hold\(|CRIT:|SFC:)/g) ?? []
  await tabs.nth(1).click()                                             // 第 2 页主干：三步依次排列，细节默认收起
  await page.waitForSelector('.mech-step')
  const steps3 = await page.locator('.mech-step h3').allInnerTexts(), kinds4 = await page.locator('.mech-kinds dt').allInnerTexts()
  const folds = await page.locator('#mech-distill details').count(), trunk = steps3.length === 3 && ['事先有什么', '提取的时候怎么做', '怎么出来结果'].every((x, k) => steps3[k].includes(x))
    && kinds4.join() === '单轮做法,做法差异,事件级操作,动态判断,风险经验' && folds === mech.tables.filter((t) => t.module === 'distill').length + 3 && !(await page.locator('#mech-distill details[open]').count())
  await shot('off7_distill')
  await tabs.nth(2).click()                                             // 第 3 页顶部 4 步主线，第 4 页顶部总括
  await page.waitForSelector('#mech-online .mech-flow')
  const flow4 = (await page.locator('.mech-flow li b').allInnerTexts()).join()
  await tabs.nth(3).click()
  await page.waitForSelector('#mech-edit .mech-key')
  const topLine = flow4 === '1认位置、认工况,2挑做法,3做预测、防越界,4独立监护' && (await page.locator('#mech-edit .mech-key').innerText()).startsWith('本体管工艺知识与经验')
  await tabs.nth(0).click()
  await page.locator('.mech-steps tbody a').nth(2).click()
  await page.waitForSelector('.detail .det-name')
  const ontoUrl = page.url()
  await page.goBack()                                                   // 返回后回到原标签
  await page.waitForSelector('.mech-steps')
  check('离线7 策略与机制', nTabs === 4 && opened === 0 && trunk && topLine && tagged && marked && facts && mt.includes(`本体 ${mech.version}`) && !lost.length && !codes.length && ontoUrl.includes('/ontology?obj=SFC'),
    `本体 ${mech.version}，${nTabs} 个标签，默认展开 ${opened} 处，门槛 ${mech.tables.flatMap((t) => t.rows).length} 项全部显示；缺 ${lost.join('、') || '无'}；内部代码 ${codes.join('、') || '无'}`)

  // ================================================================ 在线（S2）
  // 1. 选 S2 启动（10×）→ 许可：DCS 面板切运行、开切断阀；导航页勾人工项
  await go(page, '/online')
  await page.locator('.sc-cards >> text=S2').first().click()
  const furOpts = await page.locator('label', { hasText: '炉号' }).locator('option').allInnerTexts()
  await page.getByRole('button', { name: '开始导航' }).click()
  await page.waitForURL(/\/online\/\d+/)
  const sid = +page.url().split('/').pop()
  const st = () => api(`/api/online/sessions/${sid}`)
  const dcs = await ctx.newPage()
  dcs.on('pageerror', (e) => errs.push('dcs pageerror: ' + e.message))
  await go(dcs, `/dcs/${sid}`)
  await dcs.waitForSelector('.ctl')
  await dcs.locator('.ctl', { hasText: '全炉模式' }).getByRole('button', { name: '运行' }).click()
  for (const b of await dcs.locator('.ctl', { hasText: '切断阀' }).all()) await b.getByRole('button', { name: '开' }).click()
  await page.waitForFunction(() => document.querySelectorAll('.permit-row.ok').length >= 3 && !document.querySelector('.permit-row.no'), null, { timeout: 60000 })
  for (const cb of await page.locator('.permit-row input[type=checkbox]').all()) await cb.check()
  await shot('on1_permit')
  const condTxt = await page.locator('.panel', { hasText: '工况识别' }).first().innerText()
  check('在线1a 选炉与工况识别', furOpts.join(',') === 'F-001,F-002' && /原料模式/.test(condTxt) && /热值等级/.test(condTxt) && /另一台炉 F-002/.test(condTxt),
    `炉号可选 ${furOpts.join('/')}；工况：${condTxt.split('\n').filter((l) => /原料模式|投料类型|热值等级|另一台炉/.test(l)).join(' · ')}`)
  await page.getByRole('button', { name: '进入主流程' }).click()
  await page.waitForFunction(() => /步序 13/.test(document.querySelector('.status-line')?.textContent || ''), null, { timeout: 120000 })
  check('在线1 S2 许可核对', (await st()).stage !== 'PREP', 'DCS 面板切运行、开两只切断阀，导航页勾选人工项后进入主流程')

  // 2. 13 → A：等待稳态 → 建议卡，依据为已发布经验；点开依据到证据批次与轮次
  // 步 13（通料）由模拟操作员完成；执行延时放大到 600 s，建议出来后留给人看、并手动做“未稳态提量”
  await api(`/api/online/sessions/${sid}/autopilot`, { on: true, delay_s: 600, confirm_field: false })
  await api(`/api/online/sessions/${sid}/control`, { action: 'speed', speed: 30 })
  await page.waitForSelector('.s-wait_steady', { timeout: 300000 })
  await shot('on2_wait_steady', '.nav-center')
  await page.waitForSelector('.sug-card .actions', { timeout: 600000 })
  await api(`/api/online/sessions/${sid}/control`, { action: 'pause' })
  const card = await page.locator('.sug-card').innerText()
  await page.getByRole('button', { name: '看依据' }).click()
  await page.waitForSelector('.trace a[href*="/batches/"]', { timeout: 10000 })
  const tr = await page.locator('.trace').innerText()
  await shot('on2_suggestion_trace', '.nav-center')
  check('在线2 建议与依据', /依据 \d+ 个历史批次/.test(card) && !card.includes(rec.id) && tr.includes(rec.id) && tr.includes(v1) && /第 [\d,\s]+ 轮|轮/.test(tr),
    `建议卡“${card.match(/依据 \d+ 个[^\n看]*/)?.[0]}”；依据面板写明 ${rec.id}（${v1}），展开到证据批次与轮次、约束 → 联锁 → 来源`)
  // 趋势始终留在一屏内；模拟 DCS 入口收在“演示”菜单里
  const lay = await page.evaluate(() => ({ b: Math.round(document.querySelector('.nav-bottom').getBoundingClientRect().bottom), h: innerHeight, dash: /第 - 轮/.test(document.body.innerText) }))
  await page.locator('.nav-top').getByRole('button', { name: /^演示/ }).click()
  const inMenu = await page.locator('.menu-list').getByText('模拟 DCS 面板').count()
  await page.keyboard.press('Escape')
  check('在线2 一屏布局', lay.b <= lay.h && !lay.dash && inMenu === 1 && (await page.locator('.menu-list').count()) === 0, `趋势底边 ${lay.b} / 窗口高 ${lay.h}；“演示”菜单含模拟 DCS 面板`)
  const sug2 = (await st()).suggestion
  const shut2 = !/可选做法|参照案例/.test(card)                           // 平时收起，点“更多参考”才显示
  await page.locator('.sug-more > summary').click()
  const more2 = await page.locator('.sug-more').innerText(), note2 = await page.locator('.sug-card').innerText()
  check('在线2a 置信区间与可选做法', !!sug2.prediction?.band && sug2.confidence?.level === 'ok' && shut2 && (await page.locator('.sug-card canvas').count()) > 0 &&
    (!sug2.option || /可选做法/.test(more2)) && (!sug2.selection?.note || (note2.includes(sug2.selection.note) && (!/只有 \d+ 批支撑/.test(sug2.selection.note) || /只有 \d+ 批支撑/.test(card)))),
    `预测带置信区间（COT ±${(sug2.confidence?.ci?.cot_gain ?? 0) * 100}% 增益）；${sug2.option ? `可选做法 ${sug2.option.id}：${sug2.option.text}` : '无可选做法（同块只有一条经验）'}`)

  check('在线2a2 择优说明', sug2.selection ? tr.includes(sug2.selection.text) && sug2.selection.n > 1 : !/择优/.test(tr), sug2.selection?.text ?? '只有一条适用，不显示')
  await page.getByRole('button', { name: '收起依据' }).click()
  // 2c. 安全余量：平时只列最紧张的几项和全部需要注意的；点开看全部
  const cs2 = (await st()).constraints, cp = page.locator('.nav-cons')
  const few2 = await cp.locator('.cons-row').count(), txt2 = await cp.innerText()
  await cp.getByRole('button', { name: /全部 \d+ 项/ }).click()
  const all2 = await cp.locator('.cons-row').count()
  await shot('on2c_margin', '.nav-cons')
  const warn2 = cs2.filter((c) => ['yellow', 'red'].includes(c.level))
  check('在线2c 安全余量', few2 < all2 && warn2.every((c) => txt2.includes(c.name)), `平时 ${few2} 项，全部 ${all2} 项；需要注意的 ${warn2.length} 项都在`)
  // 2b. 参照案例与 8 组进料（v0.3 §3.3.5、表 3-4）
  await page.locator('.sug-card').getByRole('button', { name: /参照案例/ }).click()
  await page.locator('.sug-card').getByRole('button', { name: /进料按 8 组分配/ }).click()
  await sleep(400)
  await shot('on2b_cases_groups', '.sug-card')
  const nCases = await page.locator('.cases-table tbody tr').count()
  const nGroups = (await st()).suggestion.feed_groups?.length
  check('在线2b 参照案例与 8 组进料', nCases > 0 && nGroups === 8 && (await page.locator('.cases-table a[href*="/batches/"]').count()) === nCases,
    `参照案例 ${nCases} 条（相似度 ${(await st()).suggestion.cases.map((c) => Math.round(c.similarity * 100) + '%').join('/')}，可跳批次详情）；进料按 ${nGroups} 组分配`)
  await page.locator('.sug-card').getByRole('button', { name: /参照案例/ }).click()
  await page.locator('.sug-card').getByRole('button', { name: /进料按 8 组分配/ }).click()
  await api(`/api/online/sessions/${sid}/control`, { action: 'resume' })

  // 3 / 5 / 6. 开自动演示（步 18 不点外操确认），跑完 A…21；途中抓 COT 预测越界与备选、步 18 推断
  await dcs.locator('.dcs-box.auto label', { hasText: '外操确认' }).locator('input').uncheck()
  await dcs.locator('.dcs-box.auto .ctl', { hasText: '执行延时' }).locator('input').fill('20')
  await dcs.locator('.dcs-box.auto').getByRole('button', { name: /开启|更新设置/ }).click()
  await api(`/api/online/sessions/${sid}/control`, { action: 'speed', speed: 60 })
  let sawViol = false, sawInfer = false, sawUnsteady = false
  for (let i = 0; i < 2400; i++) {
    const s = await st()
    if (!sawViol && s.suggestion?.violations?.some((v) => v.kind === 'cot_low')) {
      await api(`/api/online/sessions/${sid}/control`, { action: 'pause' })
      await page.waitForSelector('.viol-box', { timeout: 10000 })
      await shot('on3_cot_violation', '.sug-card')
      await page.getByRole('button', { name: '备选建议' }).click()
      await sleep(300)
      await shot('on3_alternative', '.sug-card')
      const altTxt = await page.locator('.sug-card').innerText()
      const sv = s.suggestion
      check('在线3 COT 预测越界与备选', /提高燃料跟进/.test(altTxt) && sv.alternative && !sv.alternative.violations.length,
        `块 ${sv.step} 第 ${sv.round_no} 轮：${sv.violations.map((v) => `${v.group} 预测 ${v.value}（边界 ${v.bound}）`).join('；')}；备选“${sv.alternative.note}”预测不越界`)
      await page.getByRole('button', { name: '原建议' }).click()
      sawViol = true
      await api(`/api/online/sessions/${sid}/control`, { action: 'resume' })
    }
    // 4. 越界那一轮执行中（未稳态）在 DCS 面板再提一下量 → 事件流“未稳态操作”
    if (sawViol && !sawUnsteady && s.status?.kind === 'executing') {
      const feedA = dcs.locator('.ctl', { hasText: '进料量设定' }).first()
      await feedA.getByRole('button', { name: '+' }).click()
      await page.waitForFunction(() => /未稳态操作/.test(document.querySelector('.nav-bottom')?.textContent || ''), null, { timeout: 60000 })
      await shot('on4_unsteady', '.nav-bottom')
      check('在线4 未稳态操作', true, `块 ${s.stage} 执行中（未稳态）在 DCS 面板提量，事件流出现“未稳态操作”`)
      sawUnsteady = true
    }
    if (!sawInfer && s.sfc?.find((x) => x.code === '18')?.note?.includes('推断')) {
      await sleep(300)
      await shot('on5_step18_inferred', '.nav-sfc')
      check('在线5 步 18 推断', true, `不点外操确认，外操区点燃喷枪后继续提量 → SFC 标注“${s.sfc.find((x) => x.code === '18').note}”`)
      sawInfer = true
    }
    if (s.finished) break
    await sleep(500)
  }
  await page.waitForSelector('.summary', { timeout: 60000 })
  await sleep(800)
  const sum = await page.locator('.summary').innerText()
  await shot('on6_summary')
  const fin = await st()
  check('在线6 自动演示跑完 + 复盘摘要', fin.result === 'completed' && /采纳/.test(sum) && /余量/.test(sum),
    `结果 ${fin.result}；${sum.split('\n').filter(Boolean).slice(0, 6).join(' · ')}`)
  // 7. 投后核对：模拟操作员把 QIC 投自动，人工项到时间后勾选；COT / NOx 复盘
  await page.waitForSelector('.panel:has-text("投后核对")', { timeout: 60000 })
  await shot('on7_post_start', '.nav-center')
  await page.waitForFunction(() => /全部完成/.test(document.querySelector('.nav-center')?.textContent || ''), null, { timeout: 400000 })
  await sleep(800)
  await shot('on7_post_done', '.nav-center')
  const fin2 = await st()
  const sum2 = await page.locator('.summary').innerText()
  check('在线7 投后核对与 COT/NOx 复盘', fin2.post?.all_ok && !fin2.post_active && /COT 情况/.test(sum2) && /NOx/.test(sum2),
    `投后：${fin2.post.auto.map((a) => a.text).join('、')}（信号）+ ${fin2.post.manual.map((m) => m.text).join('、')}（人工）；` +
    `NOx 最高 ${fin.summary.nox?.max}；预测误差平均 ${fin.summary.prediction_err?.mean} ℃`)
  if (!sawViol) check('在线3 COT 预测越界与备选', false, '全程未出现 COT 预测越界')
  if (!sawInfer) check('在线5 步 18 推断', false, '未看到推断标注')
  if (!sawUnsteady) check('在线4 未稳态操作', false, '未做到未稳态提量')

  // 附：S4 原料压力类越界
  const r4 = await api('/api/online/sessions', { scenario: 'S4', speed: 60, autopilot: true })
  for (;;) {
    const s = await api(`/api/online/sessions/${r4.id}`)
    if (s.permit && s.permit.auto.every((a) => a.ok)) {
      for (const m of s.permit.manual) await api(`/api/online/sessions/${r4.id}/permit`, { item: m.id, checked: true })
      await api(`/api/online/sessions/${r4.id}/enter_main`, {}); break
    }
    await sleep(300)
  }
  await go(page, `/online/${r4.id}`)
  await page.waitForSelector('.viol-box', { timeout: 300000 })
  await api(`/api/online/sessions/${r4.id}/control`, { action: 'pause' })
  await sleep(800)
  await shot('on3b_s4_pressure', '.nav-main')
  const s4 = (await api(`/api/online/sessions/${r4.id}`)).suggestion
  check('在线3（附）S4 原料压力越界', s4.violations.some((v) => v.kind === 'pressure'), s4.violations.map((v) => `${v.name} ${v.group} ${v.value}`).join('；'))
  await api(`/api/online/sessions/${r4.id}/control`, { action: 'stop' })

  // 附：导航 F-002（F-001 为受影响对象）
  const r2 = await api('/api/online/sessions', { scenario: 'S1', speed: 10, autopilot: false, furnace: 'F-002' })
  await go(page, `/online/${r2.id}`)
  await page.waitForSelector('.panel:has-text("工况识别")', { timeout: 30000 })
  const s2 = await api(`/api/online/sessions/${r2.id}`)
  const cr = s2.constraints.find((r) => r.id === 'CROSS-01')
  await shot('on8_f002', '.nav-main')
  check('在线8 导航 F-002', s2.furnace === 'F-002' && s2.other_furnace === 'F-001' && cr && /F-001/.test(cr.group),
    `会话炉号 ${s2.furnace}；跨炉约束对象“${cr?.group}”`)
  await api(`/api/online/sessions/${r2.id}/control`, { action: 'stop' })

  // 附：数据异常注入（v0.3 表 3-6）——在 DCS 面板把炉膛 A 的 COT 平均注入坏值
  const startAuto = async (scenario) => {
    const r = await api('/api/online/sessions', { scenario, speed: 60, autopilot: true })
    for (;;) {
      const s = await api(`/api/online/sessions/${r.id}`)
      if (s.permit && s.permit.auto.every((a) => a.ok)) {
        for (const m of s.permit.manual) await api(`/api/online/sessions/${r.id}/permit`, { item: m.id, checked: true })
        await api(`/api/online/sessions/${r.id}/enter_main`, {}); break
      }
      await sleep(300)
    }
    for (;;) {
      const s = await api(`/api/online/sessions/${r.id}`)
      if (s.suggestion?.kind === 'loop') break
      await sleep(300)
    }
    await api(`/api/online/sessions/${r.id}/control`, { action: 'speed', speed: 5 })
    return r.id
  }
  const r9 = await startAuto('S1')
  await api(`/api/online/sessions/${r9}/autopilot`, { on: false })
  await go(dcs, `/dcs/${r9}`)
  await dcs.waitForSelector('.dcs-box.inject option', { state: 'attached' })
  await dcs.locator('.dcs-box.inject select').selectOption('TIC01000A.PV')
  await dcs.locator('.dcs-box.inject').getByRole('button', { name: '坏值' }).click()
  await go(page, `/online/${r9}`)
  await page.waitForSelector('.dq-panel button', { timeout: 30000 })
  await shot('on9_bad_data', '.nav-center')
  const s9 = await api(`/api/online/sessions/${r9}`)
  await page.locator('.dq-panel').getByRole('button', { name: /稳态判定成立/ }).click()
  await page.waitForSelector('.dq-panel .ok-inline', { timeout: 10000 })
  check('在线9 数据坏值 → 判定降级、建议暂停', s9.status.kind === 'data_bad' && !s9.suggestion && s9.data_quality.paused.length === 1 &&
    s9.data_quality.degraded.some((d) => d.current),
    `${s9.status.text}；需人工确认：${s9.data_quality.degraded.filter((d) => d.current).map((d) => d.text).join('、')}`)
  await dcs.locator('.dcs-box.inject').getByRole('button', { name: '恢复' }).first().click()
  await page.waitForFunction(() => /数据恢复，建议恢复/.test(document.querySelector('.nav-bottom')?.textContent || ''), null, { timeout: 30000 })
  check('在线9a 数据恢复', true, '恢复注入后事件流出现“数据恢复，建议恢复”')
  await api(`/api/online/sessions/${r9}/control`, { action: 'stop' })

  // 附：S5 热值超出规则范围 → 兜底（只给参照案例或提示人工判断）
  const r10 = await startAuto('S5')
  await go(page, `/online/${r10}`)
  await page.waitForSelector('.sug-card .cases', { timeout: 30000 })
  await sleep(600)
  await shot('on10_fallback', '.nav-center')
  const s10 = (await api(`/api/online/sessions/${r10}`)).suggestion
  const t10 = await page.locator('.sug-card').innerText()
  check('在线10 S5 兜底', s10.coverage.status === 'uncovered' && !s10.actions.length && /仅供参考|请人工判断/.test(t10),
    `${s10.coverage.text}；参照案例 ${s10.cases.length} 条`)
  await api(`/api/online/sessions/${r10}/control`, { action: 'stop' })

  // 附：快速参数组（概要设计 v0.3 §2.1：投料用时 20～30 min）——从在线首页选参数组启动，自动演示跑完
  await go(page, '/online')
  await page.locator('.sc-cards >> text=S1').first().click()
  await page.locator('label', { hasText: '参数组' }).locator('select').selectOption('快速')
  const profTxt = await page.locator('.toolbar', { hasText: '参数组' }).innerText()
  await page.locator('label', { hasText: '自动演示' }).locator('input').check()
  await page.locator('label', { hasText: '倍速' }).locator('select').selectOption('60')
  await page.getByRole('button', { name: '开始导航' }).click()
  await page.waitForURL(/\/online\/\d+/)
  const r11 = +page.url().split('/').pop()
  for (;;) {
    const s = await api(`/api/online/sessions/${r11}`)
    if (s.permit && s.permit.auto.every((a) => a.ok) && !s.permit.entered) {
      for (const m of s.permit.manual) await api(`/api/online/sessions/${r11}/permit`, { item: m.id, checked: true })
      await api(`/api/online/sessions/${r11}/enter_main`, {}); break
    }
    await sleep(300)
  }
  await page.waitForSelector('.summary', { timeout: 300000 })
  await sleep(800)
  await shot('on11_fast_summary')
  const s11 = await api(`/api/online/sessions/${r11}`)
  const tag11 = await page.locator('.tag.fast').innerText()
  check('在线11 快速参数组', s11.result === 'completed' && s11.summary.total_min >= 18 && s11.summary.total_min <= 33 && /快速/.test(tag11),
    `首页参数组说明“${profTxt.split('\n').find((l) => /压缩/.test(l)) ?? ''}”；S1 自动演示 ${s11.result}，投料用时 ${s11.summary.total_min} min；顶栏“${tag11}”`)
  await api(`/api/online/sessions/${r11}/control`, { action: 'stop' })

  check('浏览器控制台', errs.length === 0, errs.join(' | ') || '无报错')
  fs.writeFileSync(OUT + 'results.json', JSON.stringify(results, null, 1))
  await br.close()
  process.exit(results.every((r) => r.ok) ? 0 : 1)
})().catch((e) => { console.error(e); process.exit(2) })
