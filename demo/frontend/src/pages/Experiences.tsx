import { human, roundLabel, stepLabel } from '../lib/steps'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { SituationEditor } from '../components/Situation'
import { SYMBOL_TEXT } from '../lib/useNav'
import { exp, type Assess, type ExpItem, type Report, type Stat } from '../api'
import { STAGE_COLOR } from '../lib/viz'
import { getStages, stageOf, stepName, stepNo } from '../lib/steps'
import { Differ } from '../components/Differ'
import { Basis, Brief, Heed, Pane, PaneTabs } from '../components/Panes'
import { StageBrief } from '../components/StageBrief'
import { ExtractSetup } from '../components/ExtractSetup'
import { Card11, OpDetail, SCOPES, ScopePanel, ScopeTag } from '../components/OpScope'
import { RankRules } from '../components/RankRules'
import { CaseDetail, Credibility, KIND, OpResultView, Questions, ResponseTable } from '../components/Evidence'

export const STATUS: Record<string, string> = { case: '历史案例', fact: '历史操作事实', draft: '草稿', confirmed: '已确认', published: '已发布', rejected: '驳回', withdrawn: '已撤回' }
export const PARAM: Record<string, string> = { feed_step: '每轮提量', fuel_ratio: '燃料跟进比例', fuel_delay_s: '燃料跟进延时', fuel_delta: 'QIC 调整量', wait_min: '轮后等待' }
const COND: Record<string, string> = { hv_level: '热值', feed_type: '原料', charge_type: '投料类型', other_furnace: '另一台炉' }
const EFFECT: Record<string, string> = { cot_drop_max: 'COT 最大跌幅 ℃', settle_min: '回稳 min', fg_margin_min: '燃料气压力余量 kPa', rounds: '轮数', batches: '批次数' }

/** 经验库（§8.5 第 7 条、§10）：提取 → 编辑 / 确认 / 驳回 → 回放验证并发布。 */
const GROUPS: ExpItem['type'][] = ['Experience', 'OpExperience', 'StateJudgement', 'RiskPattern', 'Case']
/** 有逐轮操作的步序，才有批次间可比的做法 */
const LOOPS = ['A', 'B', 'C', 'D']
const colorOf = (c: string) => ({ '--c': STAGE_COLOR[stageOf(c)?.color ?? 'gray'] }) as React.CSSProperties

export default function ExperiencesPage() {
  const sp = useSearchParams()[0]
  const [items, setItems] = useState<ExpItem[]>([])
  const [ver, setVer] = useState<string | null>(null)
  const [nRef, setNRef] = useState<number | null>(null)
  const [levels, setLevels] = useState<string[]>(['推荐', '可选'])
  const [ai, setAi] = useState<{ enabled: boolean; share_stats?: boolean; share_stage?: boolean }>()
  const [report, setReport] = useState<Report | null>(null)
  const [tab, setTab] = useState('all')
  const [kind, setKind] = useState('all')
  const [scope, setScope] = useState('all')
  const [stage, setStage] = useState(sp.get('stage') ?? 'all')
  const [showOps, setShowOps] = useState(false)
  const [setup, setSetup] = useState<'' | 'apply' | 'effect'>('')
  const [nExtract, setNExtract] = useState(0)
  const [rate, setRate] = useState<Record<string, Assess> | null>(null)
  const [selId, setSelId] = useState<string | null>(sp.get('id'))
  const [brief, setBrief] = useState<'' | 'overlap' | 'ai' | 'effect'>(sp.get('brief') === '1' ? 'overlap' : '')
  const [pane, setPane] = useState({ id: '', tab: 'sum' })            // 换一条经验就回到概要；保存、刷新后停在原来那页
  const [busy, setBusy] = useState('')
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')

  const load = () => exp.list().then((d) => {
    setItems(d.items); setVer(d.current_version); setNRef(d.n_reference); setLevels(d.levels); setAi(d.ai)
    if (d.last_report) setReport(d.last_report)
    exp.assess().then(setRate).catch((e) => setErr(String(e)))          // 要统计各轮响应，稍慢，后到后显示
  })
    .catch((e) => setErr(String(e)))
  useEffect(() => { load() }, [])

  const run = async (label: string, f: () => Promise<any>, after?: (r: any) => string) => {
    setBusy(label); setErr(''); setMsg('')
    try { const r = await f(); if (after) setMsg(after(r)); await load() } catch (e) { setErr(String(e)) } finally { setBusy('') }
  }

  const extract = () => run('提取中…', async () => { const r = await exp.extract(); setNExtract((n) => n + 1); return r },
    (r) => `提取完成：新草稿 ${r.created.length} 条${r.kept.length ? `，保留已处理的 ${r.kept.length} 条` : ''}`)

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: 0, case: 0, fact: 0 }
    items.forEach((i) => { if (i.type === 'Case') c.case++; else if (i.status === 'fact') c.fact++; else { c.all++; c[i.status] = (c[i.status] ?? 0) + 1 } })
    return c
  }, [items])
  useEffect(() => { const i = items.find((i) => i.id === selId); if (i?.type === 'Case') setTab('case'); else if (i?.status === 'fact') setTab('fact') }, [selId, items.length]) // eslint-disable-line react-hooks/exhaustive-deps
  const shown = items.filter((i) => (tab === 'case') === (i.type === 'Case') && (tab === 'fact') === (i.status === 'fact') && (tab === 'all' || tab === 'case' || i.status === tab) && (tab === 'case' || ((kind === 'all' || i.type === kind) && (scope === 'all' || i.op_scope === scope))))
  const at = (i: ExpItem) => i.attrs.stages ?? [i.attrs.bind_to]
  const order = getStages().flatMap((g) => g.codes).filter((c) => c !== 'PREP')
  const nAt = (c: string) => shown.filter((i) => at(i).includes(c))
  const cur = stage !== 'all' && nAt(stage).length ? stage : 'all'                // 换了筛选后这个阶段没有内容时，退回全部
  const blocks = cur === 'all' ? order.filter((c) => shown.some((i) => at(i)[0] === c)) : [cur]
  const inBlock = (c: string) => (cur === 'all' ? shown.filter((i) => at(i)[0] === c) : nAt(c))
  const pick = (c: string) => { setStage(c); const list = nAt(c); if (c !== 'all' && list.length && !list.some((i) => i.id === selId)) setSelId(GROUPS.flatMap((g) => list.filter((i) => i.type === g))[0].id) }
  const open = (id: string) => { const i = items.find((x) => x.id === id); if (!i) { setErr(`还没有 ${id}，请先点“一键提取”`); return } setTab(i.status === 'fact' ? 'fact' : 'all'); setKind('all'); setScope('all'); setStage('all'); setSelId(id) }
  const sel = items.find((i) => i.id === selId) ?? null
  const panes = { tab: pane.id === selId ? pane.tab : 'sum', onTab: (tab: string) => setPane({ id: selId ?? '', tab }) }
  const nConfirmed = counts.confirmed ?? 0

  return (
    <div className="page">
      <div className="toolbar">
        <h2>经验库</h2>
        <span className="muted">当前发布版本 <b>{ver ?? '—'}</b> · 参考批次 <b>{nRef ?? '—'}</b> 个</span>
        <span className="spacer" />
        <button className={`btn ${showOps ? 'on' : ''}`} aria-pressed={showOps} onClick={() => setShowOps(!showOps)}>操作作用范围</button>
        <button className="btn" disabled={!!busy} title="看哪些变量、看什么变化、统计哪些操作" onClick={() => setSetup('apply')}>提炼设置</button>
        <button className="btn" disabled={!!busy} onClick={extract}>一键提取</button>
        <button className="btn" disabled={!!busy} onClick={() => run('回放验证中（全部批次重新识别，约 20–30 s）…', async () => setReport(await exp.validate()))}>回放验证</button>
        <button className="btn primary" disabled={!!busy || nConfirmed === 0} title={nConfirmed ? '' : '先确认至少一条经验'}
          onClick={() => run('回放验证并发布中…', async () => { const r = await exp.publish(); setReport(r); return r },
            (r) => (r.published ? `已发布新本体版本 ${r.published}` : `未发布：${r.reason}`))}>回放验证并发布</button>
      </div>
      {nRef === 0 && <p className="error">还没有专家确定的参考批次：经验只从参考批次提取，请先在“批次总览”确定批次用途。</p>}
      {busy && <p className="muted">{busy}</p>}
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="error">{err}</p>}

      {setup && <ExtractSetup start={setup} block={LOOPS.includes(cur) ? cur : undefined} onClose={() => setSetup('')} onSaved={(go) => { if (go) extract(); else setMsg('提炼设置已保存，点“一键提取”后按新的设置重新生成。') }} />}
      {showOps && <div className="panel"><h3 className="card-title">操作作用范围与变量清单</h3><ScopePanel version={nExtract} onOpen={open} onChanged={setMsg} /></div>}
      <div className="tabs">
        {['all', 'draft', 'confirmed', 'published', 'rejected'].map((t) => (
          <button key={t} className={`chip ${tab === t ? 'on' : ''}`} onClick={() => setTab(t)}>
            {t === 'all' ? '全部经验' : STATUS[t]} <small className="muted">{counts[t] ?? 0}</small></button>))}
        <button className={`chip ${tab === 'case' ? 'on' : ''}`} title="某一批次某一轮实际发生的事，不是经验" onClick={() => setTab('case')}>历史案例 <small className="muted">{counts.case}</small></button>
        <button className={`chip ${tab === 'fact' ? 'on' : ''}`} title="历史上做过，但没有找到稳定的触发条件" onClick={() => setTab('fact')}>历史操作事实 <small className="muted">{counts.fact}</small></button>
        {tab !== 'case' && <span className="kind-pick">类型
          {['all', 'Experience', 'StateJudgement', 'RiskPattern', 'OpExperience'].map((k) => <button key={k} className={`chip small ${kind === k ? 'on' : ''}`} onClick={() => setKind(k)}>{k === 'all' ? '全部' : KIND[k]}</button>)}</span>}
        {tab !== 'case' && <span className="kind-pick scope-pick">作用范围
          {['all', ...SCOPES].map((k) => <button key={k} className={`chip small ${scope === k ? 'on' : ''}`} onClick={() => setScope(k)}>{k === 'all' ? '全部' : k}</button>)}</span>}
      </div>
      <p className="muted">{tab === 'case' ? '历史案例只记录某一轮实际怎么做、结果如何。至少两个参考批次有相似做法，才能归纳为候选经验。'
        : tab === 'fact' ? '历史上做过，但没有找到稳定的触发条件。只作记录，不能确认，也不会发布；专家补充条件后才成为草稿。'
        : '发布之前都是候选经验，仅供参考；统计值来自历史做法，不是规程，也不代替联锁。'}</p>
      {tab !== 'case' && tab !== 'fact' && <details className="pick-rule">
        <summary>多条经验同时适用时，在线只给 1 条主建议，最多附带 1 条可选做法 <span className="muted">怎么选</span></summary>
        <RankRules />
        <p className="muted">可选做法是排在后面、动作顺序与主建议不同的第一条。选用的理由写在导航页建议卡的“依据”里。风险经验和操作提示不参与排序，符合条件时单独提示。</p>
      </details>}

      <div className="stage-tabs" role="group" aria-label="投料阶段">
        <button className={`stage-tab ${cur === 'all' ? 'on' : ''}`} aria-pressed={cur === 'all'} onClick={() => pick('all')}><b>全部阶段</b><span>{shown.length} 条</span></button>
        {order.map((c) => { const n = nAt(c).length, r = nAt(c).filter((i) => i.type === 'RiskPattern').length
          return <button key={c} data-code={c} className={`stage-tab ${cur === c ? 'on' : ''}`} style={colorOf(c)} aria-pressed={cur === c} disabled={!n} onClick={() => pick(c)}>
            <b>{stepNo(c)}</b><span>{stepName(c)}</span><small>{n ? `${n} 条` : '暂无'}{r > 0 && <em> · 风险 {r}</em>}</small></button> })}
      </div>
      {tab !== 'case' && LOOPS.includes(cur) && <div className="toolbar small stage-ops"><button className="btn primary ai-main" title={ai?.enabled && ai.share_stage ? '通看本阶段的全部经验和批次，给出整理建议' : '还没有开启，点开看怎么开启'} onClick={() => setBrief('ai')}>AI 综合诊断</button>
        <button className="btn" onClick={() => setBrief('overlap')}>本阶段综合分析</button>
        <span className="muted">把本阶段的全部经验和批次放在一起看：哪些重叠或矛盾，哪种做法效果更好，差异可能来自哪里，还缺什么证据。</span></div>}
      {brief && LOOPS.includes(cur) && <StageBrief block={cur} start={brief} onStandard={() => { setBrief(''); setSetup('effect') }} onClose={() => setBrief('')} onOpen={(id) => { setBrief(''); setTab('all'); setKind('all'); setScope('all'); setSelId(id) }} />}
      <div className="exp-main">
        <div className="panel exp-list">
          {!shown.length && <p className="muted">{tab === 'case' ? '还没有历史案例。在批次详情选中一轮，点“提炼成经验”。' : items.length ? '没有符合筛选的经验。' : '还没有经验。先在批次页面识别、标注，然后点“一键提取”。'}</p>}
          {blocks.map((b) => (
            <div key={b} className="stage-group" style={colorOf(b)}>
              <div className="stage-head"><b>步序 {stepNo(b)}</b> {stepName(b)} <small>{inBlock(b).length} 条</small></div>
              {GROUPS.map((g) => { const list = inBlock(b).filter((i) => i.type === g); return !!list.length && <div key={g} className="type-group">
              {tab !== 'case' && <div className="type-title">{KIND[g]} <small>{list.length}</small></div>}
              {list.map((i) => (
                <div key={i.id} className={`exp-card ${selId === i.id ? 'on' : ''} ${i.type === 'RiskPattern' ? 'risk' : ''}`} onClick={() => setSelId(i.id)}>
                  <div className="exp-head">
                    <b>{i.id}</b>
                    <span className={`st st-${i.status}`}>{STATUS[i.status] ?? i.status}</span>
                    {i.type !== 'Case' && <ScopeTag v={i.op_scope} />}
                    {at(i).length > 1 && <span className="tag" title="同一条经验在几个阶段都适用">跨阶段：{at(i).map(stepName).join('、')}</span>}
                    {i.type !== 'Experience' ? i.type !== 'Case' && <span className="tag">{KIND[i.type]}{i.attrs.advice && ` · ${i.attrs.advice}`}</span> :
                      <span className={`tag ${i.attrs.level ? 'lv-set' : ''}`} title={i.attrs.level ? '专家确定的推荐级别' : '系统初值，确认时由专家给定'}>
                        {i.attrs.level ?? `${i.attrs.level_suggested}?`}</span>}
                    {i.attrs.hv_level && <span className="muted">热值 {i.attrs.hv_level}</span>}
                    {i.attrs.origin === 'round' && i.type !== 'Case' && <span className="tag">单轮提炼</span>}
                    {i.attrs.origin === 'case' && <span className="tag">由案例归纳</span>}
                    {rate?.[i.id] && <Credibility a={rate[i.id]} />}
                    {i.attrs.edited && <span className="muted">已编辑</span>}
                  </div>
                  <div className="exp-text">{human(i.attrs.text ?? i.attrs.message)}</div>
                  <div className="exp-sit"><b>{i.type === 'RiskPattern' ? '触发' : i.type === 'StateJudgement' ? '状态' : i.type === 'OpExperience' ? '时机' : '适用'}</b> {i.situation_text}</div>
                </div>))}</div> })}
            </div>))}
        </div>
        <div className="panel exp-detail">
          {sel?.type === 'OpExperience' ? <OpDetail {...panes} key={JSON.stringify([sel.id, sel.status, { ...sel.attrs, answers: null }])} item={sel} rate={rate?.[sel.id]} onChanged={load} setErr={setErr} /> : sel?.type === 'Case' ? <CaseDetail key={sel.id + sel.status} item={sel} onChanged={load} onOpen={(id) => { setTab('all'); setSelId(id) }} setErr={setErr} /> :
            sel ? <Detail {...panes} ai={ai} onOpen={open} key={JSON.stringify([sel.id, sel.status, { ...sel.attrs, answers: null }, sel.auxiliary])} item={sel} rate={rate?.[sel.id]} levels={levels} onChanged={load} setErr={setErr} onRenew={() => run('重新提取中…', async () => { if (sel.status !== 'draft') { if (sel.status !== 'rejected') await exp.status(sel.id, 'rejected'); await exp.status(sel.id, 'draft') } const r = await exp.extract(); setNExtract((n) => n + 1); return r }, () => `${sel.id} 已重新提取为草稿。核对后确认、发布，在线才会换成新的；现在在线仍用已发布的旧版本。`)} /> : <p className="muted">选择左侧一条经验查看详情</p>}
        </div>
      </div>
      {report && <ReportView r={report} />}
    </div>
  )
}

function Detail({ tab, onTab, ai, onOpen, item, rate, levels, onChanged, setErr, onRenew }: { tab: string; onTab: (t: string) => void; ai?: { enabled: boolean; share_stats?: boolean }; onOpen: (id: string) => void; onRenew: () => void; item: ExpItem; rate?: Assess; levels: string[]; onChanged: () => void; setErr: (s: string) => void }) {
  const a = item.attrs
  const text0 = human(a.text ?? a.message)
  const [level, setLevel] = useState(a.level ?? a.level_suggested ?? levels[0])
  const [text, setText] = useState(text0)
  const [cond, setCond] = useState(a.conditions ?? a.trigger ?? '')
  const [sit, setSit] = useState(item.situation ?? null)
  const raw = !item.situation && !!cond                      // 手写表达式，条件组表示不了
  const [params, setParams] = useState<Record<string, Stat>>(a.params ?? {})
  const editable = item.status === 'draft' || item.status === 'confirmed'
  const isRisk = item.type === 'RiskPattern'
  const isDyn = item.type === 'StateJudgement'
  const isExp = item.type === 'Experience'
  const [aux, setAux] = useState(item.auxiliary ?? null)
  const [bound, setBound] = useState(String(a.bound?.value ?? ''))
  const auxDirty = JSON.stringify(aux) !== JSON.stringify(item.auxiliary ?? null)
  const boundDirty = isDyn && bound !== String(a.bound?.value)
  const sitDirty = JSON.stringify(sit) !== JSON.stringify(item.situation ?? null)
  const dirty = auxDirty || boundDirty || text !== text0 || sitDirty || cond !== (a.conditions ?? a.trigger ?? '') || JSON.stringify(params) !== JSON.stringify(a.params ?? {})

  const save = async () => {
    try {
      if (isDyn) await exp.edit(item.id, { ...(text !== text0 ? { text } : {}), ...(boundDirty ? { bound: +bound } : {}) })
      else await exp.edit(item.id, { ...(isRisk ? { message: text } : { text, params }), ...(auxDirty ? { auxiliary: aux } : {}), ...(raw ? { [isRisk ? 'trigger' : 'conditions']: cond } : sitDirty ? { situation: sit } : {}) })
      onChanged()
    } catch (e) { setErr(String(e)) }
  }
  const status = async (s: string, lv?: string) => { try { await exp.status(item.id, s, lv); onChanged() } catch (e) { setErr(String(e)) } }
  const setP = (k: string, f: keyof Stat, v: string) => setParams({ ...params, [k]: { ...params[k], [f]: v === '' ? (null as any) : +v } })
  const srcOf = (k: string, s: Stat) => { const o = s.stat ?? a.params?.[k]; return s.expert || (o && (s.median !== o.median || s.p25 !== o.p25 || s.p75 !== o.p75)) ? '专家确认值' : (rate?.batches ?? a.evidence.length) < 2 ? '单批次实测' : '历史中位数' }

  const hasDiff = isExp && !!rate?.diffs?.length
  const tabs = [{ id: 'sum', label: '概要' }, { id: 'edit', label: isDyn ? '状态与界限' : isRisk ? '触发条件' : '条件与参数' }, ...(hasDiff ? [{ id: 'diff', label: '做法差异' }] : []),
    { id: 'proof', label: '历史证据' }, ...(rate?.questions.length ? [{ id: 'ask', label: '待确认', n: rate.open }] : [])]
  const at = tabs.some((t) => t.id === tab) ? tab : 'sum'
  const res = rate?.result
  const outcome: [string, React.ReactNode][] = res ? [['历史结果', <>{res.steady === res.rounds ? `${res.rounds} 轮全部回稳` : `${res.rounds} 轮中 ${res.steady} 轮回稳`}{a.effect?.settle_min != null && `，约 ${+a.effect.settle_min.toFixed(1)} 分钟`}{a.effect?.cot_drop_max != null && `；COT 通常下跌 ${+a.effect.cot_drop_max.toFixed(1)} ℃`}{res.cot_low > 0 && <b className="warn-text">；{res.cot_low} 轮 COT 曾低于规程下限</b>}{res.abnormal > 0 && <b className="warn-text">；{res.abnormal} 轮标为异常</b>}</>]] : []
  const basis: [string, React.ReactNode] = ['依据', <Basis item={item} rate={rate} onTab={onTab} />]
  const summary: [string, React.ReactNode][] = isExp ? [
    ['什么时候用', item.situation_text],
    ['怎么做', <><b>{(a.skeleton ?? []).map((s) => SYMBOL_TEXT[s] ?? s).join(' → ')}</b>
      <div className="kvs">{Object.entries(a.params ?? {}).filter(([, s]) => s?.median != null).map(([k, s]) => { const [l, v] = paramText(k, s); return <span key={k}><small className="muted">{l}</small> {v}</span> })}</div></>],
    ...outcome, basis] : isDyn ? [
    ['什么时候提示', <>{item.situation_text}，超过 <b>{a.bound?.value} {a.bound?.unit}</b>（{a.bound?.source}）</>], ['提示什么', <b className="advice">{a.advice}</b>], ...outcome, basis] : [
    ['什么时候提示', item.situation_text], ['提醒内容', human(a.message)], basis]

  return (
    <div>
      <div className="exp-head">
        <h3>{item.id}</h3><span className={`st st-${item.status}`}>{STATUS[item.status]}</span>
        {isExp && <span className={`tag ${a.level ? 'lv-set' : ''}`} title={a.level ? '专家确定的推荐级别' : '系统初值，确认时由专家给定'}>{a.level ?? `${a.level_suggested}?`}</span>}
        <span className="muted">{human(item.name)}</span>
      </div>
      <PaneTabs tabs={tabs} tab={at} onTab={onTab} />
      <Pane on={at === 'sum'}>
        <Brief rows={summary} />
        <Heed rate={rate} onTab={onTab} extra={[
          !!rate?.moved_out?.length && <>这条是旧结果：做法里的“{rate.moved_out.join('、')}”现在归为事件级，另成一条。<button className="link" onClick={onRenew}>按新的范围重新提取</button></>,
          a.pooled && <>这一档热值的样本不足，幅度按更大范围统计。</>,
          isExp && !a.chosen && rate?.diffs?.some((d) => d.kind === 'amount') && <>各批次幅度差别大，上面取的是批次较多的一组。<button className="link" onClick={() => onTab('diff')}>{editable ? '去选用' : '看差异'}</button></>,
          ...(sitDirty ? [] : rate?.necessary ?? []).filter((x) => !x.ok).map((x) => <>{x.text}：{x.basis}</>)]} />
        <p className="muted">{isRisk ? '只提醒，不给做法。' : isDyn ? '只提示观察、等待或暂停，不给操作幅度。' : '数值是历史做法的统计，不是规程，也不是工艺限值。'}</p>
      </Pane>
      <Pane on={at === 'edit'}>
      {isDyn && a.bound && <div className="section">
        <div className="section-title">什么状态下提示</div>
        <p>{item.situation_text}，超出界限时提示：<b className="advice">{a.advice}</b></p>
        <div className="toolbar small">界限 <input aria-label="界限" type="number" step="0.1" className="bound" value={bound} disabled={!editable} onChange={(e) => setBound(e.target.value)} /> {a.bound.unit}
          <span className="src">{boundDirty ? '专家确认值' : a.bound.source}</span>{a.bound.by && <span className="muted">{a.bound.by}</span>}</div>
        <p className="muted">参考轮统计（{a.bound.stat.batches} 批 {a.bound.stat.n} 轮）：最小 {a.bound.stat.min}，常见 {a.bound.stat.p25}～{a.bound.stat.p75}，最大 {a.bound.stat.max} {a.bound.unit}。界限是历史范围的边缘，不是工艺限值。</p>
        {a.holdout && <p className="muted">留一批次检验：假如没见过那个批次，{a.holdout.n} 个参考轮里有 {a.holdout.false} 轮会被提示。</p>}
        <p className="muted">只提示观察、等待或暂停，不给操作幅度，也没有执行按钮。</p>
      </div>}
      {!isDyn && <div className="section">
        <div className="section-title">{isRisk ? '什么情况下提示风险' : '什么情况下适用'}</div>
        {isExp && <b className="distill-sub">必要条件 <small className="muted">全部成立才适用</small></b>}
        {raw ? <><p className="muted">手写的条件表达式：</p>
          <input className="code-input" value={cond} disabled={!editable} onChange={(e) => setCond(e.target.value)} /></> :
          <SituationEditor value={sit} onChange={setSit} disabled={!editable} block={a.bind_to} risk={isRisk} links />}
        {isExp && !sitDirty && rate?.necessary.map((x) => <p key={x.q + x.text} className={x.ok ? 'muted' : 'warn-text'}>{x.ok ? '·' : '△'} {x.text}：{x.basis}</p>)}
        {a.pooled && <p className="muted">该工况层样本不足，参数按更大范围统计。</p>}
        {isExp && <><b className="distill-sub">辅助条件 <small className="muted">只影响匹配程度和排序，不满足也可以用</small></b>
          <SituationEditor aux value={aux} onChange={setAux} disabled={!editable} block={a.bind_to} /></>}
      </div>}
      {isExp && <div className="section">
        <div className="section-title">做法骨架</div>
        {(a.skeleton ?? []).map((s, i) => <span key={i}>{i > 0 && <span className="arrow"> → </span>}<span className="tag">{SYMBOL_TEXT[s] ?? s}</span></span>)}
        <span className="muted"> 作用回路类型：{(a.acts_on ?? []).join('、')}</span>
      </div>}
      {isExp && <div className="section">
        <div className="section-title">{a.origin === 'round' ? '参数（取自单轮，样本 1，没有常见范围）' : '参数（每个批次权重相同：批次间的中位数 + 常见范围 P25～P75）'}</div>
        <table className="grid">
          <thead><tr><th>参数</th><th className="num">取值</th><th className="num">P25</th><th className="num">P75</th><th>单位</th><th className="num">样本</th><th>取值来源</th><th>专家确认</th></tr></thead>
          <tbody>{Object.entries(params).map(([k, s]) => (
            <tr key={k}><td>{PARAM[k] ?? k}</td>
              {(['median', 'p25', 'p75'] as const).map((f) => (
                <td key={f} className="num"><input type="number" step="0.1" value={s[f] ?? ''} disabled={!editable} onChange={(e) => setP(k, f, e.target.value)} /></td>))}
              <td className="muted">{s.unit}</td><td className="num">{s.n}</td>
              <td title={s.stat ? `原统计：中位数 ${s.stat.median}，${s.stat.p25}～${s.stat.p75}` : ''}><span className={`src ${srcOf(k, s) === '专家确认值' ? 'expert' : ''}`}>{srcOf(k, s)}</span>{s.stat && s.stat.median !== s.median && <small className="muted"> 原 {s.stat.median}</small>}</td>
              <td><input aria-label={`确认${PARAM[k] ?? k}`} type="checkbox" checked={srcOf(k, s) === '专家确认值'} disabled={!editable}
                onChange={(e) => setParams({ ...params, [k]: e.target.checked ? { ...s, expert: true } : { ...s, ...(s.stat ?? a.params?.[k]), n: s.n, unit: s.unit, expert: false } })} /></td></tr>))}</tbody>
        </table>
        <p className="muted">P25～P75 是统计范围，说明历史上怎么做，不是工艺限值。</p>
        {a.split_why && <p className="muted">由 {a.split_from} 按工况差异分出：{a.split_why}</p>}
      </div>}
      <div className="section">
        <div className="section-title">{a.origin === 'round' ? '操作总结（可修改）' : '文本（模板生成，可修改）'}</div>
        <textarea rows={4} value={text} disabled={!editable} onChange={(e) => setText(e.target.value)} />
      </div>
      </Pane>
      {hasDiff && <Pane on={at === 'diff'}>
      {rate?.diffs && <Differ item={item} diffs={rate.diffs} ai={ai} onChanged={onChanged} onOpen={onOpen} setErr={setErr} />}
      </Pane>}
      <Pane on={at === 'proof'}>
        {rate && <p className="muted">{rate.why.join('；')}{a.cases?.length ? <>；由案例归纳：{a.cases.join('、')}</> : null} · 提取自本体 {a.extracted_from}{a.confirmed_by && ` · 确认人 ${a.confirmed_by}`}</p>}
      <div className="section">
        <div className="section-title">证据批次（点击打开批次并定位到该轮）</div>
        {a.evidence.map((e) => (
          <div key={e.batch} className="rel-row"><b>{e.batch}</b>{' '}
            {e.rounds.map((n) => <Link key={n} className="chip small" to={`/batches/${e.batch}?seg=${a.bind_to}%23${n}`}>第 {n} 轮</Link>)}</div>))}
      </div>
      {!isRisk && rate && <div className="section">
        <div className="section-title">动态响应与操作结果（证据轮实测统计，不决定是否推荐）</div>
        <ResponseTable r={rate.response} />
        {rate.result && <OpResultView r={rate.result} />}
      </div>}
      {isRisk && <div className="section">
        <div className="section-title">历史观测</div>
        <table className="attrs"><tbody>{Object.entries(a.observed ?? {}).map(([k, v]) => (
          <tr key={k}><td>{EFFECT[k] ?? k}</td><td>{v == null ? '—' : String(v)}</td></tr>))}</tbody></table>
      </div>}
        {a.scope && <p className="muted">证据覆盖的工况：{Object.entries(a.scope).map(([k, v]) =>
          `${COND[k] ?? k} ${Object.entries(v).map(([x, n]) => `${x}×${n}`).join('/')}`).join('；')}</p>}
      {rate?.card && <details className="section"><summary>全部 11 项汇总</summary><Card11 rows={rate.card} /></details>}
      </Pane>
      <Pane on={at === 'ask'}>
      {rate && rate.questions.length > 0 && <div className="section">
        <div className="section-title">待专家确认（{rate.open} 项未答复）</div>
        <Questions id={item.id} qs={rate.questions} onSaved={onChanged} setErr={setErr} />
      </div>}
      </Pane>
      {isExp && !sitDirty && !!item.related?.length && item.status !== 'rejected' && <Related item={item} level={level} levels={levels} brief={at !== 'sum'} />}
      <div className="toolbar exp-acts">
        {editable && (dirty || at === 'edit') && <button className="btn" disabled={!dirty} onClick={save}>保存修改</button>}
        {isExp && item.status !== 'published' && <span className="lv-pick">推荐级别
          {levels.map((l) => <button key={l} className={`chip small ${level === l ? 'on' : ''}`} disabled={!editable}
            onClick={() => { setLevel(l); if (item.status === 'confirmed') exp.edit(item.id, { level: l }).then(onChanged).catch((e) => setErr(String(e))) }}>{l}</button>)}
          {a.level_suggested && <small className="muted">系统初值 {a.level_suggested}</small>}</span>}
        {item.status !== 'confirmed' && item.status !== 'published' && <button className="btn primary" disabled={dirty} onClick={() => status('confirmed', isExp ? level : undefined)}>确认</button>}
        {item.status === 'confirmed' && <button className="btn" onClick={() => status('draft')}>退回草稿</button>}
        {item.status !== 'rejected' && <button className="btn" onClick={() => status('rejected')}>{item.status === 'published' ? '驳回（下一版本撤回）' : '驳回'}</button>}
        {item.status === 'rejected' && <button className="btn" onClick={() => status('draft')}>恢复为草稿</button>}
        {dirty && <span className="muted">有未保存的修改</span>}
      </div>
    </div>
  )
}

/** 参数的一句话：提前跟燃料时延时为负，换成“先加燃料” */
function paramText(k: string, s: Stat): [string, string] {
  const early = k === 'fuel_delay_s' && s.median < 0
  const [lo, hi] = early ? [-s.p75, -s.p25] : [s.p25, s.p75]
  const f = (v: number) => (s.unit === 's' ? Math.round(v) : +v.toFixed(2))
  return [early ? '先加燃料' : PARAM[k] ?? k, `${f(early ? -s.median : s.median)} ${s.unit}${s.p25 != null && s.p25 !== s.p75 ? `（常见 ${f(lo)}～${f(hi)}）` : ''}`]
}

/** 与已确认 / 已发布经验的包含关系：按当前所选级别说明在线会先用哪条 */
function Related({ item, level, levels, brief }: { item: ExpItem; level: string; levels: string[]; brief: boolean }) {
  const n = item.attrs.effect?.batches ?? 0
  const rank = (l: string | null) => { const k = levels.indexOf(l ?? ''); return k < 0 ? levels.length : k }
  return <div className="section related">{item.related!.map((r) => {
    const d = rank(level) - rank(r.level)                       // > 0：本条级别较低
    const wins = d < 0 || (d === 0 && r.narrower)
    const lose = r.narrower && !wins
    if (brief && !lose) return null                             // 其他页只留要提醒的
    return <p key={r.id} className={lose ? 'warn-text' : 'muted'}>{lose ? '△' : '·'} {r.narrower ? <>本条比 <b>{r.id}</b> 更具体（多限定：{r.extra}）。</> : <><b>{r.id}</b> 比本条更具体（多限定：{r.extra}）。</>}
      {lose ? `但 ${r.id} 是“${r.level}”，本条是“${level}”，两条都适用时在线仍先用 ${r.id}。要优先用本条，请把级别改为“${r.level}”。`
        : `两条都适用时，在线先用${wins ? '本条' : ` ${r.id}`}${d ? '（推荐级别更高）' : ''}。`}
      {wins && r.narrower && n < r.batches && `本条只有 ${n} 批支撑，${r.id} 有 ${r.batches} 批，请确认值得优先。`}
      {!r.same_practice && '两条做法不同，本次投料已用其中一种做法时，会先保持那种做法。'}</p> })}</div>
}

function ReportView({ r }: { r: Report }) {
  const fmt = (s: any) => (s ? `${s.mae.toFixed(2)}（${s.p25}～${s.p75}）` : '—')
  return (
    <div className="panel">
      <div className="toolbar">
        <b>回放验证报告</b>
        <span className={r.passed ? 'ok' : 'error'}>{r.passed ? '✓ 通过' : '✕ 未通过'}</span>
        <span className="muted">{r.ts} · 基准版本 {r.base_version ?? '—'} · 用时 {r.elapsed_s} s</span>
        {r.published && <span className="ok">已发布 {r.published}</span>}
        {r.published === null && r.reason && <span className="muted">未发布：{r.reason}</span>}
      </div>
      <p>待发布：{r.to_publish.join('、') || '—'}{r.to_withdraw.length > 0 && `；撤回：${r.to_withdraw.join('、')}`}</p>
      <div className="report-grid">
        <div>
          <div className="section-title">1 边界：自动识别 vs 人工边界（无则剧本真值）</div>
          <p>平均偏差 <b>{r.boundary.mean_dev_s} s</b>（限值 {r.boundary.limit_s} s）· 轮数全部一致：{r.boundary.rounds_match ? '是' : '否'}</p>
          <table className="grid"><thead><tr><th>批次</th><th className="num">平均 s</th><th className="num">最大 s</th><th className="num">轮</th><th className="num">人工边界</th><th className="num">与已存结果不同</th></tr></thead>
            <tbody>{r.boundary.batches.map((b) => (
              <tr key={b.batch}><td>{b.batch}{b.aborted && <span className="muted"> 中止</span>}</td><td className="num">{b.mean_dev_s}</td>
                <td className="num">{b.max_dev_s}</td><td className="num">{b.rounds_rec}/{b.rounds_truth}</td><td className="num">{b.manual}</td>
                <td className="num">{b.changed_vs_stored}</td></tr>))}</tbody></table>
        </div>
        <div>
          <div className="section-title">2 建议幅度 vs 历史实际（实际 − 建议；MAE 与 P25～P75）</div>
          <table className="grid"><thead><tr><th>步序</th><th>参数</th><th className="num">候选版本</th><th className="num">当前版本</th><th>候选版本依据</th></tr></thead>
            <tbody>{Object.entries(r.advice.blocks).map(([b, x]) => (
              <tr key={b}><td>{stepLabel(b)}</td><td>{PARAM[x.param] ?? x.param}</td><td className="num">{fmt(x.candidate)}</td><td className="num">{fmt(x.current)}</td>
                <td className="muted">{Object.entries(x.sources_candidate).map(([k, n]) => `${k}×${n}`).join('，') || '无可比'}</td></tr>))}</tbody></table>
          <div className="section-title" style={{ marginTop: 10 }}>3 风险经验对历史问题轮的命中</div>
          <table className="grid"><thead><tr><th>问题轮</th><th>类型</th><th className="num">实际提量</th><th>命中</th></tr></thead>
            <tbody>{r.advice.risk_hits.map((h) => (
              <tr key={h.batch + h.round}><td><Link to={`/batches/${h.batch}?seg=${h.round.replace('#', '%23')}`}>{h.batch} {roundLabel(h.round)}</Link></td>
                <td>{{ trip: '停车', abnormal: '异常', label: '标注过量/不足' }[h.kind] ?? h.kind}</td><td className="num">{h.feed_up}</td>
                <td>{h.hit.length ? h.hit.join('、') : <span className="error">未命中</span>}</td></tr>))}</tbody></table>
          {(r.advice.judgements?.length ?? 0) > 0 && <>
            <div className="section-title" style={{ marginTop: 10 }}>4 动态判断逐秒回放</div>
            <table className="grid"><thead><tr><th>动态判断</th><th>提示</th><th className="num">参考轮</th><th className="num">留一批次误提示</th><th>问题轮</th></tr></thead>
              <tbody>{r.advice.judgements!.map((j) => (
                <tr key={j.id}><td>{j.id}<div className="muted">{human(j.name)}</div></td><td>{j.advice}</td><td className="num">{j.reference.length}/{j.n_reference}</td>
                  <td className="num">{j.holdout ? `${j.holdout.false}/${j.holdout.n}` : '—'}</td>
                  <td>{j.n_problem ? <>{j.problem.length}/{j.n_problem} <span className="muted">{j.problem.slice(0, 3).map((p) => `${p.batch} ${roundLabel(p.round)} ${p.at_s} s`).join('；')}{j.problem.length > 3 && ' 等'}</span></> : <span className="muted">无同类问题轮</span>}</td></tr>))}</tbody></table>
            <p className="muted">界限取自参考轮，所以参考轮基本不会提示；看“留一批次误提示”和问题轮是否命中。</p></>}
          {(r.advice.ops?.length ?? 0) > 0 && <>
            <div className="section-title" style={{ marginTop: 10 }}>5 阶段级 / 事件级操作回放</div>
            <table className="grid"><thead><tr><th>操作</th><th>条件</th><th className="num">操作前条件成立</th><th className="num">条件成立但没操作</th></tr></thead>
              <tbody>{r.advice.ops!.map((o) => <tr key={o.id}><td>{o.id}<div className="muted">{o.name}</div></td><td>{o.trigger || '进入本步后'}</td>
                <td className="num">{o.covered === null ? `${o.batches} 个批次做过` : `${o.covered}/${o.ops} 次`}</td><td className="num" title={o.alone?.slice(0, 8).map((x) => `${x.batch} ${stepLabel(x.stage)} ${x.ts.slice(11, 19)} 持续 ${x.s} s`).join('\n')}>{o.alone ? `${o.alone.length}/${o.episodes} 段` : '—'}</td></tr>)}</tbody></table>
            <p className="muted">“条件成立但没操作”越多，在线多余的提示越多，可以把界限收紧。</p></>}
        </div>
      </div>
    </div>
  )
}
