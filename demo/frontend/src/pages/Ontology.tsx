import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, type Brief, type Graph, type ObjectDetail, type Topology, type TypeInfo, type VersionInfo } from '../api'
import { Detail } from '../components/onto/Detail'
import { GraphView } from '../components/onto/GraphView'
import { Knowledge } from '../components/onto/Knowledge'
import { TopologyView } from '../components/onto/TopologyView'
import { STATUS } from '../components/onto/common'
import { stepLabel } from '../lib/steps'

const VIEWS = [
  { id: 'process', t: '工艺与经验', d: '每个步序挂载的判据、规则、经验和约束' },
  { id: 'plant', t: '装置拓扑', d: '公用系统、裂解炉、炉膛和控制回路' },
  { id: 'graph', t: '关系图谱', d: '以选中对象为中心的关系' },
]
const isStep = (d?: ObjectDetail) => d?.object.type === 'Step' || d?.object.type === 'LoopBlock'

/** 本体浏览（只读）。选中对象与视图都记在地址里：?obj= 定位对象，没写 view 时按对象类型选视图。 */
export default function OntologyPage() {
  const [versions, setVersions] = useState<VersionInfo[]>([])
  const [version, setVersion] = useState<string>()
  const [types, setTypes] = useState<Record<string, TypeInfo>>({})
  const [rels, setRels] = useState<Record<string, { label: string }>>({})
  const [sfc, setSfc] = useState<(Brief & { attrs: any })[]>([])
  const [graph, setGraph] = useState<Graph>()
  const [topo, setTopo] = useState<Topology>()
  const [detail, setDetail] = useState<ObjectDetail>()
  const [stepD, setStepD] = useState<ObjectDetail>()
  const [step, setStep] = useState('SFC:A')
  const [err, setErr] = useState('')
  const [sp, setSp] = useSearchParams()
  const sel = sp.get('obj') ?? 'SFC:A'
  const [auto, setAuto] = useState('')                          // 地址里没写 view 时，按第一个定位到的对象决定，之后不再自动切换
  const view = VIEWS.find((v) => v.id === sp.get('view'))?.id ?? auto

  const put = (obj: string, v: string) => setSp({ obj, view: v }, { replace: true })
  const pick = (id: string) => put(id, view || 'process')

  useEffect(() => { api.versions().then((r) => { setVersions(r.versions); setVersion(r.current ?? undefined) }).catch((e) => setErr(String(e))) }, [])
  useEffect(() => {
    if (!version) return
    let live = true
    setGraph(undefined); setTopo(undefined); setStepD(undefined)
    Promise.all([api.types(version), api.sfc(version), api.graph(version), api.topology(version)]).then(([t, s, g, p]) => {
      if (live) { setTypes(t.types); setRels(t.relations); setSfc(s.sequence); setGraph(g); setTopo(p) }
    }).catch((e) => live && setErr(String(e)))
    return () => { live = false }
  }, [version])
  useEffect(() => {
    if (!version) return
    let live = true
    api.object(sel, version).then((d) => {
      if (!live) return
      setErr(''); setDetail(d)
      const at = isStep(d) ? [sel] : d.view.steps
      setStep((s) => at.length && !at.includes(s) ? at[0] : s)
      setAuto((a) => a || (at.length ? 'process' : d.category === 'equipment' ? 'plant' : 'graph'))
    }).catch(() => { if (live) { setDetail(undefined); setErr(`${version} 版本里没有 ${sel}`); setAuto((a) => a || 'process') } })
    return () => { live = false }
  }, [version, sel])
  useEffect(() => {
    if (!version) return
    let live = true
    api.object(step, version).then((d) => live && setStepD(d)).catch((e) => live && setErr(String(e)))
    return () => { live = false }
  }, [version, step])

  // 拓扑里顺带标出与选中对象直接相关的设备和回路；选步序时标出自动推出的回路
  const near = useMemo(() => new Set(detail ? [...detail.out, ...detail.in].map((e) => e.id).concat(detail.sfc?.related_loops.map((l) => l.id) ?? []) : []), [detail])

  return <div className="onto">
    <div className="toolbar"><h2>本体浏览</h2>
      <label>版本&nbsp;<select value={version ?? ''} onChange={(e) => setVersion(e.target.value)}>{versions.map((v) => <option key={v.version} value={v.version}>{v.version} · {v.created_ts.slice(0, 16).replace('T', ' ')}</option>)}</select></label>
      <span className="onto-note muted" title={versions.find((v) => v.version === version)?.note}>{versions.find((v) => v.version === version)?.note}</span>
      <span className="muted">只读；修改本体请编辑 config/ontology 后执行发布</span></div>
    <div className="sfc-strip"><span className="muted">步序</span>{sfc.map((s, i) => <span key={s.id} className="sfc-item">{i > 0 && <span className="arrow">→</span>}
      <button data-code={s.attrs.code} className={`chip ${s.type === 'LoopBlock' ? 'loop' : ''} ${(view === 'process' ? step : sel) === s.id ? 'on' : ''}`} title={stepLabel(s.attrs.code)} onClick={() => pick(s.id)}>
        {stepLabel(s.attrs.code)}{s.type === 'LoopBlock' && <small> 循环</small>}</button></span>)}</div>
    <div className="onto-tabs tabs" role="tablist" aria-label="视图">{VIEWS.map((v) => <button key={v.id} role="tab" data-view={v.id} aria-selected={v.id === view} title={v.d} className={`chip ${v.id === view ? 'on' : ''}`} onClick={() => put(sel, v.id)}>{v.t}</button>)}
      <span className="muted">{VIEWS.find((v) => v.id === view)?.d}</span></div>
    <div className="onto-main">
      <section className="onto-body" role="tabpanel">
        {view === 'process' && (stepD?.sfc ? <Knowledge d={stepD} sel={sel} pick={pick} /> : <p className="muted">读取中…</p>)}
        {view === 'plant' && (topo ? <TopologyView t={topo} sel={sel} near={near} pick={pick} /> : <p className="muted">读取中…</p>)}
        {view === 'graph' && (graph ? <GraphView graph={graph} types={types} rels={rels} sel={sel} pick={pick} /> : <p className="muted">读取中…</p>)}
      </section>
      <aside className="detail">{err && <p className="error">{err}</p>}{detail ? <Detail key={detail.object.id + detail.version} d={detail} pick={pick} /> : !err && <p className="muted">点击对象查看详情</p>}</aside>
    </div>
    <details className="versions"><summary>版本记录（{versions.length}）</summary><table>
      <thead><tr><th>版本</th><th>时间</th><th>状态</th><th>说明</th><th>新增</th><th>修改</th><th>删除</th><th>关系 ±</th></tr></thead>
      <tbody>{versions.map((v) => <tr key={v.version} className={v.version === version ? 'cur' : ''}><td>{v.version}</td><td>{v.created_ts}</td><td>{STATUS[v.status] ?? v.status}</td><td>{v.note}</td>
        <td title={v.diff.added.join(', ')}>{v.diff.added.length}</td><td title={v.diff.modified.join(', ')}>{v.diff.modified.length}</td><td title={v.diff.removed.join(', ')}>{v.diff.removed.length}</td>
        <td>+{v.diff.relations_added} / −{v.diff.relations_removed}</td></tr>)}</tbody></table></details>
  </div>
}
