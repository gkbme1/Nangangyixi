import { Loading } from '../components/Loading'
import { roundLabel, stepLabel } from '../lib/steps'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { STRATEGY_TEXT, offline, type BatchRow, type RoundFeat } from '../api'
import { Help } from '../components/Help'
import { EChart } from '../components/EChart'
import { SYMBOL_TEXT } from '../lib/useNav'
import { GRID, RESULT_LABEL, SERIES, TEXT2 } from '../lib/viz'

type Data = Awaited<ReturnType<typeof offline.compare>>

/** 批次对比（§8.4）：同一循环块各轮按起点对齐叠加；动作骨架归类；每轮参数与效果。 */
export default function ComparePage() {
  const [sp, setSp] = useSearchParams()
  const [all, setAll] = useState<BatchRow[]>([])
  const [data, setData] = useState<Data | null>(null)
  const [hiSkel, setHiSkel] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const block = sp.get('block') ?? 'A'
  const sel = (sp.get('batches') ?? '').split(',').filter(Boolean)

  useEffect(() => { let gone = false; offline.batches().then((b) => {
    if (gone) return                                            // 已经切到别的页面，不要再改地址把人拉回来
    setAll(b)
    if (!sp.get('batches')) setSp({ block, batches: b.filter((x) => x.result !== 'trip').slice(0, 4).map((x) => x.id).join(',') }, { replace: true })
  }); return () => { gone = true } }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!sel.length) { setData(null); return }
    setLoading(true)
    offline.compare(block, sel).then(setData).catch((e) => setErr(String(e))).finally(() => setLoading(false))
  }, [block, sel.join(',')]) // eslint-disable-line react-hooks/exhaustive-deps

  const colorOf = (bid: string) => SERIES[Math.max(0, all.findIndex((b) => b.id === bid)) % SERIES.length]
  const toggle = (id: string) => {
    const n = sel.includes(id) ? sel.filter((x) => x !== id) : [...sel, id]
    if (n.length > 8) return
    setSp({ block, batches: n.join(',') })
  }
  const inSkel = (r: { batch: string; round: string }) =>
    !hiSkel || data?.rounds.find((x) => x.batch === r.batch && x.round === r.round)?.skeleton_text === hiSkel

  const charts = useMemo(() => (data?.series_meta ?? []).map((m) => ({
    meta: m,
    option: {
      animation: false,
      title: { text: `${m.name}（${m.unit}${m.relative ? '，相对轮起点' : ''}）`, textStyle: { fontSize: 12, color: '#1f2328' }, left: 4, top: 0 },
      grid: { left: 48, right: 12, top: 28, bottom: 28 },
      tooltip: { trigger: 'item', formatter: (p: any) => `${p.seriesName}<br/>${p.value[0].toFixed(0)} s：${p.value[1].toFixed(2)} ${m.unit}` },
      xAxis: { type: 'value', name: 's', nameGap: 4, axisLabel: { color: TEXT2, fontSize: 10 }, splitLine: { lineStyle: { color: GRID } } },
      yAxis: { type: 'value', scale: true, axisLabel: { color: TEXT2, fontSize: 10 }, splitLine: { lineStyle: { color: GRID } } },
      series: data!.series[m.key].map((s) => ({
        name: `${s.batch} ${roundLabel(s.round)}`, type: 'line', showSymbol: false, data: s.points, color: colorOf(s.batch),
        lineStyle: { width: inSkel(s) ? 1.5 : 1, opacity: inSkel(s) ? 0.85 : 0.08 }, z: inSkel(s) ? 3 : 1,
        emphasis: { focus: 'series', lineStyle: { width: 2.5 } },
      })),
    },
  })), [data, hiSkel, all]) // eslint-disable-line react-hooks/exhaustive-deps

  const rounds: RoundFeat[] = (data?.rounds ?? []).filter((r) => inSkel(r))
  const blocks = ['A', 'B', 'C', 'D']

  return (
    <div className="page">
      <div className="toolbar">
        <Link to="/batches" className="muted">← 历史批次</Link>
        <h2>批次对比</h2>
        <span className="pills"><span className="muted">步序</span>{blocks.map((b) => <button key={b} className={`chip ${b === block ? 'on' : ''}`} onClick={() => setSp({ block: b, batches: sel.join(',') })}>{stepLabel(b)}</button>)}</span>
        {loading && data && <Loading>计算中…</Loading>}
        <span className="spacer" /><Link className="btn" to={`/experiences?stage=${block}&brief=1`}>本阶段综合分析</Link>
      </div>
      <div className="panel batch-pick pills">
        <span className="muted">批次（最多 8 个）</span>
        {all.map((b) => (
          <button key={b.id} className={`chip small ${sel.includes(b.id) ? 'on' : ''}`} onClick={() => toggle(b.id)}>
            {sel.includes(b.id) && <i className="swatch" style={{ background: colorOf(b.id) }} />} {b.id}
            <span className="muted"> {RESULT_LABEL[b.result]}·{STRATEGY_TEXT[b.strategy ?? ''] ?? '—'}</span>
          </button>))}
      </div>
      {err && <p className="error">{err}</p>}
      {loading && !data && <Loading page>正在对齐各批次的曲线…</Loading>}
      {data && <>
        <div className="cmp-charts">
          {charts.map((c) => <div key={c.meta.key} className="panel" style={{ height: 240 }}><EChart option={c.option} /></div>)}
        </div>
        <div className="cmp-bottom">
          <div className="panel">
            <b>动作顺序</b> <Help>一轮内的动作去掉重复后的先后顺序。点一行，只看这一类。</Help>
            <table className="grid">
              <thead><tr><th>顺序</th><th className="num">轮数</th></tr></thead>
              <tbody>{data.skeletons.map((s) => (
                <tr key={s.skeleton} className={`clickable ${hiSkel === s.skeleton ? 'cur' : ''}`} onClick={() => setHiSkel(hiSkel === s.skeleton ? null : s.skeleton)}>
                  <td>{s.skeleton.split('→').map((x, i) => <span key={i}>{i > 0 && <span className="arrow"> → </span>}<span className="tag">{SYMBOL_TEXT[x] ?? x}</span></span>)}</td>
                  <td className="num">{s.count}</td></tr>))}</tbody>
            </table>
          </div>
          <div className="panel">
            <b>每轮参数与效果</b> <Help>跟进 s：首个燃料动作相对首个提量动作的时间，负值表示先加燃料。</Help> <span className="muted">（{rounds.length} 轮）</span>
            <table className="grid">
              <thead><tr><th>批次</th><th>轮</th><th>顺序</th><th className="num">提量 t/h</th><th className="num">燃料 %</th><th className="num">燃料/提量</th>
                <th className="num">跟进 s</th><th className="num">回稳 min</th><th className="num">轮后等待 min</th><th className="num">COT 最大跌幅</th>
                <th className="num">燃料气压力余量</th><th>热值</th><th>标注</th></tr></thead>
              <tbody>{rounds.map((r) => (
                <tr key={r.batch + r.round}>
                  <td><i className="swatch" style={{ background: colorOf(r.batch) }} /> <Link to={`/batches/${r.batch}`}>{r.batch}</Link></td>
                  <td>{r.no}</td><td className="muted">{r.skeleton_text?.split('→').map((x) => SYMBOL_TEXT[x] ?? x).join(' → ')}</td>
                  <td className="num">{r.feed_step.toFixed(2)}</td><td className="num">{r.fuel_delta.toFixed(2)}</td>
                  <td className="num">{r.fuel_ratio?.toFixed(2) ?? '—'}</td><td className="num">{r.fuel_delay_s?.toFixed(0) ?? '—'}</td>
                  <td className="num">{r.settle_min.toFixed(1)}</td><td className="num">{r.wait_min?.toFixed(1) ?? '—'}</td>
                  <td className="num">{r.cot_drop_max?.toFixed(1) ?? '—'}</td><td className="num">{r.fg_margin_min?.toFixed(1) ?? '—'}</td>
                  <td>{r.hv_level}</td><td>{r.label ? { normal: '正常', over: '调整过量', under: '调整不足' }[r.label] : ''}</td>
                </tr>))}</tbody>
            </table>
          </div>
        </div>
      </>}
    </div>
  )
}
