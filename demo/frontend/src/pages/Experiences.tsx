import { human, roundLabel, stepLabel } from '../lib/steps'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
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
import { Card11, OpDetail, SCOPES } from '../components/OpScope'
import { Help } from '../components/Help'
import { headline, nBatches } from '../lib/exp'
import { RankRules } from '../components/RankRules'
import { CaseDetail, KIND, OpResultView, Questions, ResponseTable } from '../components/Evidence'

export const STATUS: Record<string, string> = { case: '历史案例', fact: '历史操作事实', draft: '待确认', confirmed: '已确认', published: '已发布', rejected: '已驳回', withdrawn: '已撤回' }
export const PARAM: Record<string, string> = { feed_step: '每轮提量', fuel_ratio: '燃料跟进比例', fuel_delay_s: '燃料跟进延时', fuel_delta: 'QIC 调整量', wait_min: '轮后等待' }
const COND: Record<string, string> = { hv_level: '热值', feed_type: '原料', charge_type: '投料类型', other_furnace: '另一台炉' }
const EFFECT: Record<string, string> = { cot_drop_max: 'COT 最大跌幅 ℃', settle_min: '回稳 min', fg_margin_min: '燃料气压力余量 kPa', rounds: '轮数', batches: '批次数' }

/** 经验库（§8.5 第 7 条、§10）：提取 → 编辑 / 确认 / 驳回 → 回放验证并发布。 */
const GROUPS: ExpItem['type'][] = ['Experience', 'OpExperience', 'StateJudgement', 'RiskPattern', 'Case']
/** 有逐轮操作的步序，才有批次间可比的做法 */
const LOOPS = ['A', 'B', 'C', 'D']
const colorOf = (c: string) => ({ '--c': STAGE_COLOR[stageOf(c)?.color ?? 'gray'] }) as React.CSSProperties

export default function ExperiencesPage() {
  const [sp, setSp] = useSearchParams()
  const [items, setItems] = useState<ExpItem[]>([])
  const [ver, setVer] = useState<string | null>(null)
  const [nRef, setNRef] = useState<number | null>(null)
  const [levels, setLevels] = useState<string[]>(['推荐', '可选'])
  const [ai, setAi] = useState<{ enabled: boolean; share_stats?: boolean; share_stage?: boolean }>()
  const [report, setReport] = useState<Report | null>(null)
  const [showMore, setShowMore] = useState(false)
  const [showReport, setShowReport] = useState(false)
  const [tab, setTab] = useState('all')
  const [kind, setKind] = useState('all')
  const [scope, setScope] = useState('all')
  const [stage, setStage] = useState(sp.get('stage') ?? 'all')
  const setup = sp.get('setup') ?? ''                               // 右上角“设置 → 提取设置”打开
  const setSetup = (v: string) => setSp((o) => { const n = new URLSearchParams(o); if (v) n.set('setup', v); else n.delete('setup'); return n }, { replace: true })
  const [nExtract, setNExtract] = useState(0)
  const [rate, setRate] = useState<Record<string, Assess> | null>(null)
  const [selId, setSelId] = useState<string | null>(sp.get('id'))
  const [brief, setBrief] = useState<'' | 'effect' | 'ai'>(sp.get('brief') === '1' ? 'effect' : '')
  const [pane, setPane] = useState({ id: '', tab: 'how' })            // 换一条经验就回到“做法”；保存、刷新后停在原来那页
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
    (r) => `提取完成：待确认 ${r.created.length} 条${r.kept.length ? `，保留已处理的 ${r.kept.length} 条` : ''}`)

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
  const open = (id: string) => { const i = items.find((x) => x.id === id); if (!i) { setErr(`还没有 ${id}，请先提取`); return } setTab(i.status === 'fact' ? 'fact' : 'all'); setKind('all'); setScope('all'); setStage('all'); setSelId(id) }
  const sel = items.find((i) => i.id === selId) ?? null
  const panes = { tab: pane.id === selId ? pane.tab : 'how', onTab: (tab: string) => setPane({ id: selId ?? '', tab }) }
  const nConfirmed = counts.confirmed ?? 0

  const more = kind !== 'all' || scope !== 'all' || ['rejected', 'case', 'fact'].includes(tab)
  const publish = () => run('回放验证中，通过后发布（约 30 s）…', async () => { const r = await exp.publish(); setReport(r); setShowReport(!r.published); return r },
    (r) => (r.published ? `已发布新版本 ${r.published}` : `未发布：${r.reason}`))

  return (
    <div className="page">
      <div className="toolbar">
        <h2>经验库</h2>
        <Link to="/scenes">按工况场景看</Link>
        <span className="muted">数值来自历史统计，不是规程</span>
        <span className="spacer" />
        <span className="muted">在线使用 {ver ?? '—'}</span>
        <button className="btn" disabled={!!busy} title={`从 ${nRef ?? '—'} 个参考批次提取`} onClick={extract}>提取</button>
        <button className="btn primary" disabled={!!busy || nConfirmed === 0} title={nConfirmed ? '先自动做回放验证，通过后发布' : '先确认至少一条经验'} onClick={publish}>发布{nConfirmed > 0 && ` ${nConfirmed} 条`}</button>
      </div>
      {nRef === 0 && <p className="error">还没有参考批次。请先到“历史批次”确定批次用途。</p>}
      {busy && <p className="muted">{busy}</p>}
      {msg && <p className="ok">{msg}</p>}
      {err && <p className="error">{err}</p>}

      {setup && <ExtractSetup key={setup} start={setup} version={nExtract} block={LOOPS.includes(cur) ? cur : undefined} onOpen={(id) => { setSetup(''); open(id) }} onClose={() => setSetup('')} onSaved={(go) => { if (go) extract(); else setMsg('提取设置已保存，下次提取时生效。') }} />}
      <div className="stage-tabs" role="group" aria-label="投料阶段">
        <button className={`stage-tab ${cur === 'all' ? 'on' : ''}`} aria-pressed={cur === 'all'} onClick={() => pick('all')}><b>全部阶段</b><span>{shown.length} 条</span></button>
        {order.map((c) => { const n = nAt(c).length, r = nAt(c).filter((i) => i.type === 'RiskPattern').length
          return <button key={c} data-code={c} className={`stage-tab ${cur === c ? 'on' : ''}`} style={colorOf(c)} aria-pressed={cur === c} disabled={!n} onClick={() => pick(c)}>
            <b>{stepNo(c)}</b><span>{stepName(c)}</span><small>{n ? `${n} 条` : '暂无'}{r > 0 && <em> · 风险 {r}</em>}</small></button> })}
      </div>
      <div className="toolbar small exp-filter pills">
        {['all', 'draft', 'confirmed', 'published'].map((t) => <button key={t} className={`chip ${tab === t ? 'on' : ''}`} onClick={() => setTab(t)}>{t === 'all' ? '全部' : STATUS[t]} <small className="muted">{counts[t] ?? 0}</small></button>)}
        <button className={`chip ${showMore || more ? 'on' : ''}`} aria-expanded={showMore} onClick={() => setShowMore(!showMore)}>更多筛选</button>
        <Help label="在线怎么选" className="pick-rule">在线只给 1 条主建议，最多附带 1 条动作顺序不同的可选做法。<RankRules />风险经验和操作时机不参与排序，符合条件时单独提示。</Help>
        <span className="spacer" />
        {tab !== 'case' && LOOPS.includes(cur) && <><button className="btn" onClick={() => setBrief('effect')}>本阶段综合分析</button>
          <button className="btn primary ai-main" onClick={() => setBrief('ai')}>AI 综合诊断</button></>}
      </div>
      {showMore && <div className="toolbar small more-filter pills">
        <span className="kind-pick">类型 {['all', 'Experience', 'StateJudgement', 'RiskPattern', 'OpExperience'].map((k) => <button key={k} className={`chip small ${kind === k ? 'on' : ''}`} disabled={tab === 'case'} onClick={() => setKind(k)}>{k === 'all' ? '全部' : KIND[k]}</button>)}</span>
        <span className="kind-pick scope-pick">作用范围 {['all', ...SCOPES].map((k) => <button key={k} className={`chip small ${scope === k ? 'on' : ''}`} disabled={tab === 'case'} onClick={() => setScope(k)}>{k === 'all' ? '全部' : k}</button>)}</span>
        <span className="kind-pick">其他记录 {(['rejected', 'case', 'fact'] as const).map((t) => <button key={t} className={`chip small ${tab === t ? 'on' : ''}`} title={{ rejected: '', case: '某一轮实际怎么做、结果如何，不是经验', fact: '历史上做过，但没有找到稳定的触发条件，不会发布' }[t]} onClick={() => setTab(tab === t ? 'all' : t)}>{STATUS[t]} <small className="muted">{counts[t] ?? 0}</small></button>)}</span>
      </div>}
      {brief && LOOPS.includes(cur) && <StageBrief block={cur} start={brief} onStandard={() => { setBrief(''); setSetup('effect') }} onClose={() => setBrief('')} onOpen={(id) => { setBrief(''); setTab('all'); setKind('all'); setScope('all'); setSelId(id) }} />}
      <div className="exp-main">
        <div className="panel exp-list">
          {!shown.length && <p className="muted">{tab === 'case' ? '还没有历史案例。在批次详情选中一轮，点“提取成经验”。' : items.length ? '没有符合筛选的经验。' : '还没有经验。先在批次页面识别、标注，然后点“提取”。'}</p>}
          {blocks.map((b) => (
            <div key={b} className="stage-group" style={colorOf(b)}>
              <div className="stage-head"><b>步序 {stepNo(b)}</b> {stepName(b)}</div>
              {GROUPS.map((g) => { const list = inBlock(b).filter((i) => i.type === g); return !!list.length && <div key={g} className="type-group">
              {tab !== 'case' && <div className="type-title">{KIND[g]} <small>{list.length}</small></div>}
              {list.map((i) => (
                <div key={i.id} data-id={i.id} className={`exp-card ${selId === i.id ? 'on' : ''} ${i.type === 'RiskPattern' ? 'risk' : ''}`} onClick={() => setSelId(i.id)}>
                  <div className="exp-line">{headline(i)}</div>
                  <div className="exp-meta">{nBatches(i, rate?.[i.id])} 批 · <span className={`st st-${i.status}`}>{STATUS[i.status] ?? i.status}</span>
                    {!!rate?.[i.id]?.conflicts.length && <span className="warn-text">做法冲突</span>}{i.type === 'Experience' && !!i.attrs.cases?.length && <span className="muted">由案例归纳</span>}<small className="exp-id">{i.id}</small></div>
                </div>))}</div> })}
            </div>))}
        </div>
        <div className="panel exp-detail">
          {sel?.type === 'OpExperience' ? <OpDetail {...panes} key={JSON.stringify([sel.id, sel.status, { ...sel.attrs, answers: null }])} item={sel} rate={rate?.[sel.id]} onChanged={load} setErr={setErr} /> : sel?.type === 'Case' ? <CaseDetail key={sel.id + sel.status} item={sel} onChanged={load} onOpen={(id) => { setTab('all'); setSelId(id) }} setErr={setErr} /> :
            sel ? <Detail {...panes} ai={ai} onOpen={open} key={JSON.stringify([sel.id, sel.status, { ...sel.attrs, answers: null }, sel.auxiliary])} item={sel} rate={rate?.[sel.id]} levels={levels} onChanged={load} setErr={setErr} onRenew={() => run('重新提取中…', async () => { if (sel.status !== 'draft') { if (sel.status !== 'rejected') await exp.status(sel.id, 'rejected'); await exp.status(sel.id, 'draft') } const r = await exp.extract(); setNExtract((n) => n + 1); return r }, () => `${sel.id} 已重新提取，待确认。发布前在线仍用旧版本。`)} /> : <p className="muted">选择左侧一条经验查看详情</p>}
        </div>
      </div>
      <details className="panel report" open={showReport} onToggle={(e) => setShowReport(e.currentTarget.open)}>
        <summary>回放验证报告 {report ? <span className={report.passed ? 'ok' : 'error'}>{report.passed ? '✓ 通过' : '✕ 未通过'} {report.ts.replace('T', ' ')}</span> : <span className="muted">还没有</span>}</summary>
        <button className="btn small" disabled={!!busy} onClick={() => run('回放验证中（约 20–30 s）…', async () => { setReport(await exp.validate()); setShowReport(true) })}>只验证，不发布</button>
        {report && <ReportView r={report} />}
      </details>
    </div>
  )
}

const PANES = [{ id: 'how', label: '做法' }, { id: 'proof', label: '依据' }]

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
  const at = tab === 'proof' ? tab : 'how'
  const res = rate?.result
  const outcome: [string, ReactNode][] = res ? [['历史结果', <>{res.steady === res.rounds ? `${res.rounds} 轮全部回稳` : `${res.rounds} 轮中 ${res.steady} 轮回稳`}{a.effect?.settle_min != null && `，约 ${+a.effect.settle_min.toFixed(1)} 分钟`}{a.effect?.cot_drop_max != null && `；COT 通常下跌 ${+a.effect.cot_drop_max.toFixed(1)} ℃`}{res.cot_low > 0 && <b className="warn-text">；{res.cot_low} 轮 COT 曾低于规程下限</b>}{res.abnormal > 0 && <b className="warn-text">；{res.abnormal} 轮标为异常</b>}</>]] : []
  const basis: [string, ReactNode] = ['依据', <Basis item={item} rate={rate} onTab={onTab} />]
  const summary: [string, ReactNode][] = isExp ? [
    ['什么时候用', item.situation_text],
    ['怎么做', <><b>{(a.skeleton ?? []).map((s) => SYMBOL_TEXT[s] ?? s).join(' → ')}</b>
      <div className="kvs">{Object.entries(a.params ?? {}).filter(([, s]) => s?.median != null).map(([k, s]) => { const [l, v] = paramText(k, s); return <span key={k}><small className="muted">{l}</small> {v}</span> })}</div></>],
    ...outcome, basis] : isDyn ? [
    ['什么时候提示', <>{item.situation_text}，超过 <b>{a.bound?.value} {a.bound?.unit}</b>（{a.bound?.source}）</>], ['提示什么', <b className="advice">{a.advice}</b>], ...outcome, basis] : [
    ['什么时候提示', item.situation_text], ['提醒内容', human(a.message)], basis]

  return (
    <div>
      <div className="exp-head">
        <h3>{headline(item)}</h3><span className={`st st-${item.status}`}>{STATUS[item.status]}</span><small className="exp-id">{item.id}</small>
      </div>
      <PaneTabs tabs={PANES} tab={at} onTab={onTab} />
      <Pane on={at === 'how'}>
        <Brief rows={summary} />
        <Heed rate={rate} extra={[
          !!rate?.moved_out?.length && <>这条是旧结果：做法里的“{rate.moved_out.join('、')}”现在归为事件级，另成一条。<button className="link" onClick={onRenew}>按新的范围重新提取</button></>,
          a.pooled && <>这一档热值的样本不足，幅度按更大范围统计。</>,
          isExp && !a.chosen && rate?.diffs?.some((d) => d.kind === 'amount') && <>各批次幅度差别大，上面取的是批次较多的一组。<button className="link" onClick={() => onTab('proof')}>{editable ? '去选用' : '看差异'}</button></>,
          ...(sitDirty ? [] : rate?.necessary ?? []).filter((x) => !x.ok).map((x) => <>{x.text}：{x.basis}</>)]} />
        {rate && <Questions id={item.id} qs={rate.questions} onSaved={onChanged} setErr={setErr} />}
      <details className="exp-edit"><summary>{editable ? '修改条件和数值' : '查看条件和数值'}</summary>
      {isDyn && a.bound && <div className="section">
        <div className="section-title">什么状态下提示</div>
        <p>{item.situation_text}，超出界限时提示：<b className="advice">{a.advice}</b></p>
        <div className="toolbar small">界限 <input aria-label="界限" type="number" step="0.1" className="bound" value={bound} disabled={!editable} onChange={(e) => setBound(e.target.value)} /> {a.bound.unit}
          <span className="src">{boundDirty ? '专家确认值' : a.bound.source}</span>{a.bound.by && <span className="muted">{a.bound.by}</span>}</div>
        <p className="muted">参考轮统计（{a.bound.stat.batches} 批 {a.bound.stat.n} 轮）：最小 {a.bound.stat.min}，常见 {a.bound.stat.p25}～{a.bound.stat.p75}，最大 {a.bound.stat.max} {a.bound.unit}。界限是历史范围的边缘，不是工艺限值。</p>
        {a.holdout && <p className="muted">留一批次检验：假如没见过那个批次，{a.holdout.n} 个参考轮里有 {a.holdout.false} 轮会被提示。</p>}
      </div>}
      {!isDyn && <div className="section">
        <div className="section-title">{isRisk ? '什么情况下提示风险' : '什么情况下适用'}</div>
        {isExp && <b className="distill-sub">必要条件 <Help>全部成立才适用。</Help></b>}
        {raw ? <><p className="muted">手写的条件表达式：</p>
          <input className="code-input" value={cond} disabled={!editable} onChange={(e) => setCond(e.target.value)} /></> :
          <SituationEditor value={sit} onChange={setSit} disabled={!editable} block={a.bind_to} risk={isRisk} links />}
        {isExp && !sitDirty && rate?.necessary.map((x) => <p key={x.q + x.text} className={x.ok ? 'muted' : 'warn-text'}>{x.ok ? '·' : '△'} {x.text}：{x.basis}</p>)}
        {a.pooled && <p className="muted">该工况层样本不足，参数按更大范围统计。</p>}
        {isExp && <><b className="distill-sub">辅助条件 <Help>只影响匹配程度和排序，不满足也可以用。</Help></b>
          <SituationEditor aux value={aux} onChange={setAux} disabled={!editable} block={a.bind_to} /></>}
      </div>}
      {isExp && <div className="section">
        <div className="section-title">参数 <Help>{a.origin === 'round' ? '取自单轮，样本 1，没有常见范围。' : '各批次权重相同，取批次间的中位数。P25～P75 是历史上常见的范围，不是工艺限值。'}</Help></div>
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
        {a.split_why && <p className="muted">由 {a.split_from} 按工况差异分出：{a.split_why}</p>}
      </div>}
      <div className="section">
        <div className="section-title">{isRisk ? '提醒内容' : '文字'}</div>
        <textarea rows={4} value={text} disabled={!editable} onChange={(e) => setText(e.target.value)} />
      </div>
      </details>
      </Pane>
      <Pane on={at === 'proof'}>
      {hasDiff && rate?.diffs && <Differ item={item} diffs={rate.diffs} ai={ai} onChanged={onChanged} onOpen={onOpen} setErr={setErr} />}
        {rate && <p className="muted">{rate.why.join('；')}{a.cases?.length ? <>；由案例归纳：{a.cases.join('、')}</> : null} · 提取自本体 {a.extracted_from}{a.confirmed_by && ` · 确认人 ${a.confirmed_by}`}</p>}
      <div className="section">
        <div className="section-title">证据批次</div>
        {a.evidence.map((e) => (
          <div key={e.batch} className="rel-row"><b>{e.batch}</b>{' '}
            {e.rounds.map((n) => <Link key={n} className="chip small" to={`/batches/${e.batch}?seg=${a.bind_to}%23${n}`}>第 {n} 轮</Link>)}</div>))}
      </div>
      {!isRisk && rate && <div className="section">
        <div className="section-title">操作后的变化与结果</div>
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
      {isExp && !sitDirty && !!item.related?.length && item.status !== 'rejected' && <Related item={item} level={level} levels={levels} brief={at !== 'how'} />}
      <div className="toolbar exp-acts">
        {dirty && editable && <button className="btn" onClick={save}>保存修改</button>}
        {isExp && item.status !== 'published' && <span className="lv-pick">推荐级别
          {levels.map((l) => <button key={l} className={`chip small ${level === l ? 'on' : ''}`} disabled={!editable}
            onClick={() => { setLevel(l); if (item.status === 'confirmed') exp.edit(item.id, { level: l }).then(onChanged).catch((e) => setErr(String(e))) }}>{l}</button>)}
</span>}
        {item.status !== 'confirmed' && item.status !== 'published' && <button className="btn primary" disabled={dirty} onClick={() => status('confirmed', isExp ? level : undefined)}>确认</button>}
        {item.status === 'confirmed' && <button className="btn" onClick={() => status('draft')}>退回待确认</button>}
        {item.status !== 'rejected' && <button className="btn" onClick={() => status('rejected')}>{item.status === 'published' ? '撤回（下次发布生效）' : '驳回'}</button>}
        {item.status === 'rejected' && <button className="btn" onClick={() => status('draft')}>恢复</button>}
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
    <div>
      <div className="toolbar small">
        <span className="muted">基准版本 {r.base_version ?? '—'} · 用时 {r.elapsed_s} s</span>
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
