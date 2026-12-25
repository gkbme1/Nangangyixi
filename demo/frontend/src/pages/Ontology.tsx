import { human, stepLabel } from '../lib/steps'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, type Brief, type ObjectDetail, type TypeInfo, type VersionInfo } from '../api'
import { EChart } from '../components/EChart'

// 类别色：默认调色板前三个槽位（已校验）。类型用形状 + 标签区分，不只靠颜色。
const CAT_COLOR: Record<string, string> = { equipment: '#257de0', knowledge: '#f47230', runtime: '#00b894' }
const CAT_LABEL: Record<string, string> = { equipment: '设备', knowledge: '知识', runtime: '运行' }
const SYMBOL: Record<string, string> = {
  Furnace: 'roundRect', Hearth: 'roundRect', Coil: 'rect', Burner: 'circle', ControlLoop: 'circle', Valve: 'triangle',
  SharedSystem: 'diamond', Signal: 'circle', Derived: 'diamond', Step: 'roundRect', LoopBlock: 'roundRect',
  Criterion: 'triangle', Constraint: 'diamond', Interlock: 'pin', Rule: 'rect', Experience: 'rect',
  RiskPattern: 'triangle', OpExperience: 'rect', StateJudgement: 'triangle', Source: 'circle', Param: 'circle',
}
const SIZE: Record<string, number> = { Furnace: 34, SharedSystem: 28, Hearth: 26, Step: 24, LoopBlock: 28 }
const DEFAULT_HIDDEN = new Set(['Signal', 'Burner', 'Valve', 'Param'])

function fmt(v: any): string {
  if (v == null) return ''
  if (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') return String(v)
  return JSON.stringify(v)
}

export default function OntologyPage() {
  const [versions, setVersions] = useState<VersionInfo[]>([])
  const [version, setVersion] = useState<string>()
  const [types, setTypes] = useState<Record<string, TypeInfo>>({})
  const [shown, setShown] = useState<Set<string>>(new Set())
  const [graph, setGraph] = useState<{ nodes: Brief[]; edges: { source: string; target: string; rel: string }[] }>()
  const [relLabels, setRelLabels] = useState<Record<string, { label: string }>>({})
  const [sfc, setSfc] = useState<(Brief & { attrs: any })[]>([])
  const [sp] = useSearchParams()
  const [sel, setSel] = useState<string>(sp.get('obj') ?? 'SFC:A')     // ?obj= 可直接定位对象
  const [detail, setDetail] = useState<ObjectDetail>()
  const [err, setErr] = useState<string>()

  useEffect(() => {
    api.versions().then((r) => {
      setVersions(r.versions)
      setVersion(r.current ?? undefined)
    }).catch((e) => setErr(String(e)))
  }, [])

  useEffect(() => {
    if (!version) return
    api.types(version).then((r) => {
      setTypes(r.types)
      setRelLabels(r.relations)
      setShown((prev) => (prev.size ? prev : new Set(Object.keys(r.types).filter((t) => !DEFAULT_HIDDEN.has(t)))))
    })
    api.sfc(version).then((r) => setSfc(r.sequence))
  }, [version])

  useEffect(() => {
    if (!version || !shown.size) return
    api.graph([...shown], version).then(setGraph)
  }, [version, shown])

  useEffect(() => {
    if (!version || !sel) return
    api.object(sel, version).then(setDetail).catch((e) => setErr(String(e)))
  }, [version, sel])

  const option = useMemo(() => {
    if (!graph) return {}
    const nb = new Map<string, number>()
    graph.edges.forEach((e) => {
      nb.set(e.source, (nb.get(e.source) ?? 0) + 1)
      nb.set(e.target, (nb.get(e.target) ?? 0) + 1)
    })
    const many = graph.nodes.length > 120
    return {
      tooltip: {
        formatter: (p: any) =>
          p.dataType === 'edge'
            ? `${p.data.source} —${relLabels[p.data.rel]?.label ?? p.data.rel}→ ${p.data.target}`
            : `<b>${p.data.name}</b><br/>${types[p.data.type]?.label ?? p.data.type} · ${p.data.id}`,
      },
      animationDuration: 600,
      series: [
        {
          type: 'graph',
          layout: 'force',
          roam: true,
          zoom: 0.9,
          draggable: true,
          force: { repulsion: many ? 90 : 200, edgeLength: [40, 100], gravity: 0.12 },
          emphasis: { focus: 'adjacency', lineStyle: { width: 2 } },
          label: { show: true, position: 'right', fontSize: 11, color: '#3b4250' },
          labelLayout: { hideOverlap: true },
          edgeSymbol: ['none', 'arrow'],
          edgeSymbolSize: 5,
          lineStyle: { color: '#b8bec9', width: 1, curveness: 0.08, opacity: 0.8 },
          data: graph.nodes.map((n) => ({
            id: n.id,
            name: n.type === 'Signal' ? n.id : human(n.name),
            type: n.type,
            symbol: SYMBOL[n.type] ?? 'circle',
            symbolSize: SIZE[n.type] ?? Math.min(18, 9 + (nb.get(n.id) ?? 0)),
            itemStyle: {
              color: CAT_COLOR[n.category] ?? '#888',
              borderColor: n.id === sel ? '#111' : '#fff',
              borderWidth: n.id === sel ? 3 : 1.5,
            },
            label: { show: !many || (SIZE[n.type] ?? 0) > 0 || n.id === sel },
          })),
          links: graph.edges.map((e) => ({ source: e.source, target: e.target, rel: e.rel })),
        },
      ],
    }
  }, [graph, sel, types, relLabels])

  const byCat = useMemo(() => {
    const g: Record<string, [string, TypeInfo][]> = {}
    Object.entries(types).forEach(([t, info]) => (g[info.category] ??= []).push([t, info]))
    return g
  }, [types])

  const toggle = (t: string) =>
    setShown((s) => {
      const n = new Set(s)
      if (n.has(t)) n.delete(t)
      else n.add(t)
      return n
    })

  return (
    <div className="onto">
      <div className="toolbar">
        <h2>本体浏览</h2>
        <label>
          版本&nbsp;
          <select value={version} onChange={(e) => setVersion(e.target.value)}>
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                {v.version} · {v.note || v.created_ts}
              </option>
            ))}
          </select>
        </label>
        <span className="muted">只读；修改本体请编辑 config/ontology 后执行发布</span>
        {err && <span className="error">{err}</span>}
      </div>

      <div className="sfc-strip">
        <span className="muted">SFC</span>
        {sfc.map((s, i) => (
          <span key={s.id} className="sfc-item">
            {i > 0 && <span className="arrow">→</span>}
            <button data-code={s.attrs.code} className={`chip ${s.type === 'LoopBlock' ? 'loop' : ''} ${sel === s.id ? 'on' : ''}`}
              title={s.name} onClick={() => setSel(s.id)}>
              {stepLabel(s.attrs.code)}
              {s.type === 'LoopBlock' && <small> 循环</small>}
            </button>
          </span>
        ))}
      </div>

      <div className="onto-main">
        <aside className="filters">
          {Object.entries(byCat).map(([cat, list]) => (
            <div key={cat}>
              <div className="cat-head">
                <span className="swatch" style={{ background: CAT_COLOR[cat] }} />
                {CAT_LABEL[cat] ?? cat}
              </div>
              {list.map(([t, info]) => (
                <label key={t} className="type-row">
                  <input type="checkbox" checked={shown.has(t)} onChange={() => toggle(t)} />
                  {info.label}
                  <span className="muted">{info.count}</span>
                </label>
              ))}
            </div>
          ))}
        </aside>

        <section className="graph-box">
          <EChart option={option} onClick={(p) => p.dataType === 'node' && setSel(p.data.id)} />
          <div className="graph-note muted">
            {graph ? `${graph.nodes.length} 个对象 · ${graph.edges.length} 条关系` : '加载中…'} · 滚轮缩放、拖动；悬停高亮相邻
          </div>
        </section>

        <aside className="detail">{detail ? <Detail d={detail} onPick={setSel} /> : <p className="muted">点击对象查看详情</p>}</aside>
      </div>

      <section className="versions">
        <h3>版本</h3>
        <table>
          <thead>
            <tr><th>版本</th><th>时间</th><th>状态</th><th>说明</th><th>新增</th><th>修改</th><th>删除</th><th>关系 ±</th></tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <tr key={v.version} className={v.version === version ? 'cur' : ''}>
                <td>{v.version}</td><td>{v.created_ts}</td><td>{v.status}</td><td>{v.note}</td>
                <td title={v.diff.added.join(', ')}>{v.diff.added.length}</td>
                <td title={v.diff.modified.join(', ')}>{v.diff.modified.length}</td>
                <td title={v.diff.removed.join(', ')}>{v.diff.removed.length}</td>
                <td>+{v.diff.relations_added} / −{v.diff.relations_removed}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}

function Chip({ id, label, onPick, title }: { id: string; label?: string; onPick: (id: string) => void; title?: string }) {
  return (
    <button className="chip small" title={title ?? id} onClick={() => onPick(id)}>
      {label ?? id}
    </button>
  )
}

function Detail({ d, onPick }: { d: ObjectDetail; onPick: (id: string) => void }) {
  const o = d.object
  const group = (edges: ObjectDetail['out']) => {
    const g: Record<string, ObjectDetail['out']> = {}
    edges.forEach((e) => (g[e.rel_label] ??= []).push(e))
    return g
  }
  const attrs = Object.entries(o.attrs).filter(([k]) => k !== 'roles')
  return (
    <div>
      <div className="det-type">
        <span className="swatch" style={{ background: CAT_COLOR[d.category] }} />
        {d.type_label} · <code>{o.id}</code>
        {o.status && <span className="badge">{o.status}</span>}
      </div>
      <h3 className="det-name">{o.type === 'LoopBlock' || o.type === 'Step' ? `步序 ${stepLabel(o.attrs.code)}` : human(o.name)}</h3>

      {d.sfc && (
        <>
          <Section title="判据">
            {d.sfc.criteria.map((c) => (
              <div key={c.id} className="crit">
                <span className="tag">{c.purpose}</span>
                <code className="expr">{c.expr}</code>
              </div>
            ))}
            {!d.sfc.criteria.length && <p className="muted">循环步的“轮”由稳态判据与主导动作切分</p>}
          </Section>
          <Section title="默认规则">
            {d.sfc.rules.map((r) => (
              <div key={r.id} className="card">
                <b>{r.id}</b> {r.attrs.skeleton && <code>{r.attrs.skeleton.join(' → ')}</code>}
                {r.attrs.action && <div>{r.attrs.action}</div>}
                {r.attrs.params && <div className="muted">{fmt(r.attrs.params)}</div>}
                {r.attrs.damper_rule && <div className="muted">风门（事件级，氧含量越过界限时提示，不随某一轮执行）：{typeof r.attrs.damper_rule === 'object' ? r.attrs.damper_rule.text : r.attrs.damper_rule}</div>}
              </div>
            ))}
            {!d.sfc.rules.length && <p className="muted">无</p>}
          </Section>
          <Section title="操作经验 / 风险经验 / 动态判断">
            {[...d.sfc.experiences, ...d.sfc.risks, ...(d.sfc.judgements ?? []), ...(d.sfc.ops ?? [])].map((e) => (
              <div key={e.id} className="card"><b>{e.id}</b> <span className="badge">{e.status}</span><div>{human(e.attrs.text ?? e.attrs.message)}</div></div>
            ))}
            {!d.sfc.experiences.length && !d.sfc.risks.length && !d.sfc.judgements?.length && !d.sfc.ops?.length && <p className="muted">尚无已发布经验（离线提取并发布后出现）</p>}
          </Section>
          {d.sfc.constraints.length > 0 && (
            <Section title="适用约束">
              {d.sfc.constraints.map((c) => <Chip key={c.id} id={c.id} label={`${c.id} ${human(c.name)}`} onPick={onPick} />)}
            </Section>
          )}
          <Section title={`相关回路（自动推出，${d.sfc.related_loops.length}）`}>
            {d.sfc.related_loops.map((l) => <Chip key={l.id} id={l.id} label={`${l.id} · ${l.kind}`} onPick={onPick} />)}
          </Section>
          <Section title={`相关信号（自动推出，${d.sfc.related_signals.length}）`}>
            {d.sfc.related_signals.map((s) => <Chip key={s.id} id={s.id} title={`${s.role} ${s.unit}`} onPick={onPick} />)}
          </Section>
        </>
      )}

      {d.used_by && (
        <Section title={`被以下对象使用（${d.used_by.length}）`}>
          {d.used_by.map((u) => <Chip key={u.id} id={u.id} label={`${u.id}`} title={u.name} onPick={onPick} />)}
          {!d.used_by.length && <p className="muted">没有判据、约束或规则用到它</p>}
        </Section>
      )}
      {d.signals && d.signals.length > 0 && (
        <Section title={`用到的信号（${d.signals.length}）`}>
          {d.signals.map((s) => <Chip key={s} id={s} onPick={onPick} />)}
        </Section>
      )}

      {attrs.length > 0 && (
        <Section title="属性">
          <table className="attrs">
            <tbody>
              {attrs.map(([k, v]) => (
                <tr key={k}><td>{k}</td><td><code>{fmt(v)}</code></td></tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      {o.attrs.roles && (
        <Section title="信号角色">
          <table className="attrs">
            <tbody>
              {Object.entries(o.attrs.roles).map(([k, v]) => (
                <tr key={k}><td>{k}</td><td>{([] as string[]).concat(v as any).map((t) => <Chip key={t} id={t} onPick={onPick} />)}</td></tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}

      {(['out', 'in'] as const).map((dir) => (
        <Section key={dir} title={dir === 'out' ? '关系（出）' : '关系（入）'}>
          {Object.entries(group(d[dir])).map(([rel, es]) => (
            <div key={rel} className="rel-row">
              <span className="tag">{rel}</span>
              {es.slice(0, 40).map((e) => <Chip key={e.id} id={e.id} label={e.type === 'Signal' ? e.id : human(e.name)} onPick={onPick} />)}
              {es.length > 40 && <span className="muted">…共 {es.length}</span>}
            </div>
          ))}
          {!d[dir].length && <p className="muted">无</p>}
        </Section>
      ))}
    </div>
  )
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="section">
      <div className="section-title">{title}</div>
      {children}
    </div>
  )
}
