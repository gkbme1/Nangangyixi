import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { Brief, Graph, TypeInfo } from '../../api'
import { human } from '../../lib/steps'
import { EChart } from '../EChart'
import { CAT_COLOR, CAT_LABEL, typeName, type Pick } from './common'

const SYMBOL: Record<string, string> = {
  Furnace: 'roundRect', Hearth: 'roundRect', Coil: 'rect', Burner: 'circle', ControlLoop: 'circle', Valve: 'triangle',
  SharedSystem: 'diamond', Signal: 'circle', Derived: 'diamond', Step: 'roundRect', LoopBlock: 'roundRect',
  Criterion: 'triangle', Constraint: 'diamond', Interlock: 'pin', Rule: 'rect', Experience: 'rect',
  RiskPattern: 'triangle', OpExperience: 'rect', StateJudgement: 'triangle', Source: 'circle', Param: 'circle',
}
const SIZE: Record<string, number> = { Furnace: 34, SharedSystem: 28, Hearth: 26, Step: 24, LoopBlock: 28 }
const HIDDEN = new Set(['Signal', 'Burner', 'Valve', 'Param'])
const MAX = 4                                                  // 同一关系、同一类型的对象超过它就合并成一个“另有 N 个”
type Props = { graph: Graph; types: Record<string, TypeInfo>; rels: Record<string, { label: string }>; sel: string; pick: Pick }

export function GraphView(p: Props) {
  const [all, setAll] = useState(false)
  const modes = <><button className={`chip ${all ? '' : 'on'}`} onClick={() => setAll(false)}>当前对象的关系</button>
      <button className={`chip ${all ? 'on' : ''}`} onClick={() => setAll(true)}>查看全局图谱</button></>
  return <div className="onto-graph">{all ? <><div className="toolbar">{modes}</div><Whole {...p} /></> : <Local {...p} modes={modes} />}</div>
}

/** 按显示宽度截断：汉字算 1，字母数字约 0.55 */
const fit = (s: string, em: number) => {
  let w = 0
  for (let i = 0; i < s.length; i++) { w += s.charCodeAt(i) > 0xff ? 1 : 0.55; if (w > em) return s.slice(0, i) + '…' }
  return s
}
type Node = { key: string; id?: string; col: number; name: string; sub: string; cat: string; open?: string }

/** 局部子图：中心在中间，被指向的在右、指过来的在左，逐层向外排开，不会重叠。 */
function Local({ graph, types, rels, sel, pick, modes }: Props & { modes: ReactNode }) {
  const [deep, setDeep] = useState<boolean | null>(null)       // null：直接关系太少时自动看两层
  const [open, setOpen] = useState<Set<string>>(new Set())
  useEffect(() => { setDeep(null); setOpen(new Set()) }, [sel])
  const by = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph])
  const { nodes, links, two, rows } = useMemo(() => {
    const me = by.get(sel)
    if (!me) return { nodes: [], links: [], two: false, rows: 0 }
    const kind = (t: string) => typeName(t, types[t]?.label)
    const build = (two: boolean, max = MAX) => {
      const nodes: Node[] = [{ key: sel, id: sel, col: 0, name: human(me.label ?? me.name), sub: kind(me.type), cat: me.category }]
      const links: { source: string; target: string; rel: string }[] = []
      const seen = new Set([sel])
      const grow = (from: string, side: -1 | 1, col: number, max: number) => {
        const g = new Map<string, { rel: string; items: Brief[] }>()
        graph.edges.forEach((e) => {
          const o = side > 0 ? (e.source === from ? e.target : null) : (e.target === from ? e.source : null)
          const n = o && !seen.has(o) ? by.get(o) : null
          if (!n) return
          const k = `${from}|${side}|${e.rel}|${n.type}`
          if (!g.has(k)) g.set(k, { rel: e.rel, items: [] })
          g.get(k)!.items.push(n)
        })
        g.forEach(({ rel, items }, k) => {
          const cut = open.has(k) || items.length <= max + 1 ? items.length : max
          const link = (key: string) => links.push(side > 0 ? { source: from, target: key, rel } : { source: key, target: from, rel })
          items.slice(0, cut).forEach((n) => {
            if (seen.has(n.id)) return
            seen.add(n.id)
            nodes.push({ key: n.id, id: n.id, col, name: human(n.label ?? n.name), sub: kind(n.type), cat: n.category })
            link(n.id)
          })
          if (cut < items.length) { nodes.push({ key: k, col, name: `${max ? '另有' : '共'} ${items.length - cut} 个，点开`, sub: kind(items[0].type), cat: items[0].category, open: k }); link(k) }
        })
      }
      grow(sel, -1, -1, max); grow(sel, 1, 1, max)
      if (two) nodes.slice(1).forEach((n) => n.id && grow(n.id, n.col < 0 ? -1 : 1, n.col * 2, 1))
      const cnt: Record<number, number> = {}
      nodes.forEach((n) => (cnt[n.col] = (cnt[n.col] ?? 0) + 1))
      return { nodes, links, two, rows: Math.max(1, ...Object.values(cnt)) }
    }
    // 默认控制在 20 个节点以内：放不下就多合并一些
    let g = build(deep ?? false)
    for (let m = MAX - 1; m > 0 && !open.size && g.nodes.length > 20; m--) g = build(deep ?? false, m)
    if (deep != null || g.nodes.length >= 9) return g
    const wide = build(true)
    return wide.nodes.length <= 20 ? wide : g
  }, [by, graph, types, sel, deep, open])

  const option = useMemo(() => {
    const cnt: Record<number, number> = {}, at: Record<number, number> = {}
    nodes.forEach((n) => (cnt[n.col] = (cnt[n.col] ?? 0) + 1))
    const y = (n: Node) => { at[n.col] = (at[n.col] ?? 0) + 1; return 1 - (at[n.col] - 0.5) / cnt[n.col] }
    const edge = two ? 2 : 1, w = two ? 138 : 210
    const at2 = new Map(nodes.map((n) => [n.key, [n.col, y(n)]]))
    const name = (k: string) => nodes.find((n) => n.key === k)?.name ?? k
    const rel = (r: string) => rels[r]?.label ?? r
    const H = 36
    // 连线从左框的右边连到右框的左边；关系名写在线中间
    const line = (_: any, api: any) => {
      const [x1, y1] = api.coord([api.value(0), api.value(1)]), [x2, y2] = api.coord([api.value(2), api.value(3)])
      const a = x1 + w / 2, b = x2 - w / 2, m = (a + b) / 2, stroke = { stroke: '#a0a7b3', fill: 'none', lineWidth: 1.2 }
      const children: any[] = [
        { type: 'bezierCurve', shape: { x1: a, y1, x2: b - 6, y2, cpx1: m, cpy1: y1, cpx2: m, cpy2: y2 }, style: stroke, emphasis: { style: { stroke: '#257de0', lineWidth: 2.5 } } },
        { type: 'bezierCurve', shape: { x1: a, y1, x2: b - 6, y2, cpx1: m, cpy1: y1, cpx2: m, cpy2: y2 }, style: { stroke: 'rgba(0,0,0,0)', fill: 'none', lineWidth: 12 } },     // 加宽悬停范围
        { type: 'polygon', shape: { points: [[b, y2], [b - 7, y2 - 4], [b - 7, y2 + 4]] }, style: { fill: '#a0a7b3' } },
      ]
      if (!two) children.push({ type: 'text', x: api.value(0) === 0 ? b - 44 : a + 44, y: api.value(0) === 0 ? y2 : y1,
        style: { text: rel(links[api.value(4)].rel), fontSize: 11, fill: '#59606e', align: 'center', verticalAlign: 'middle', backgroundColor: '#fff', padding: [1, 3] } })
      return { type: 'group', children }
    }
    const box = (_: any, api: any) => {
      const n = nodes[api.value(2)], on = n.key === sel, [cx, cy] = api.coord([api.value(0), api.value(1)]), c = CAT_COLOR[n.cat]
      return { type: 'group', children: [
        { type: 'rect', shape: { x: cx - w / 2, y: cy - H / 2, width: w, height: H, r: 6 }, style: { fill: on ? c : '#fff', stroke: c, lineWidth: 1.5, lineDash: n.open ? [5, 4] : null }, emphasis: { style: { lineWidth: 2.5 } } },
        { type: 'text', x: cx, y: cy - 8, silent: true, style: { text: n.sub, fontSize: 10, fill: on ? '#fff' : '#59606e', align: 'center', verticalAlign: 'middle' } },
        { type: 'text', x: cx, y: cy + 7, silent: true, style: { text: fit(n.name, (w - 14) / 12), fontSize: 12, fill: on ? '#fff' : '#1d2129', align: 'center', verticalAlign: 'middle' } },
      ] }
    }
    return {
      animation: false,
      grid: { left: w / 2 + 6, right: w / 2 + 6, top: 4, bottom: 4 },
      xAxis: { min: -edge, max: edge, show: false }, yAxis: { min: 0, max: 1, show: false },
      tooltip: { confine: true, formatter: (q: any) => q.data.link ? `${name(q.data.link.source)}<br/>—<b>${rel(q.data.link.rel)}</b>→ ${name(q.data.link.target)}` : `<b>${q.data.node.name}</b><br/>${q.data.node.sub}` },
      series: [
        { type: 'custom', clip: false, renderItem: line, data: links.map((l, k) => ({ link: l, value: [...at2.get(l.source)!, ...at2.get(l.target)!, k] })) },
        { type: 'custom', clip: false, renderItem: box, data: nodes.map((n, k) => ({ node: n, value: [...at2.get(n.key)!, k] })) },
      ],
    }
  }, [nodes, links, two, rels, sel])

  return <>
    <div className="toolbar pills">{modes}<span className="muted onto-hop">范围</span>
      <button className={`chip small ${two ? '' : 'on'}`} onClick={() => setDeep(false)}>直接关系</button>
      <button className={`chip small ${two ? 'on' : ''}`} onClick={() => setDeep(true)}>两层关系</button>
      <span className="muted" data-nodes={nodes.length}>{nodes.length} 个节点</span></div>
    <p className="muted">关系都从左指向右{two ? '，悬停连线看关系名' : ''}。点节点以它为中心，点虚线框展开同类对象。</p>
    <div className="onto-local"><EChart option={option} style={{ height: `max(100%, ${rows * 44}px)` }} onClick={(q) => {
      const n: Node | undefined = q.data?.node
      if (n?.open) setOpen((s) => new Set(s).add(n.open!)); else if (n?.id) pick(n.id)
    }} /></div>
  </>
}

/** 全局力导向图：左侧按类型筛选。 */
function Whole({ graph, types, rels, sel, pick }: Props) {
  const [shown, setShown] = useState(() => new Set(Object.keys(types).filter((t) => !HIDDEN.has(t))))
  const nodes = useMemo(() => graph.nodes.filter((n) => shown.has(n.type)), [graph, shown])
  const edges = useMemo(() => { const ids = new Set(nodes.map((n) => n.id)); return graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)) }, [graph, nodes])
  const option = useMemo(() => {
    const nb = new Map<string, number>()
    edges.forEach((e) => [e.source, e.target].forEach((x) => nb.set(x, (nb.get(x) ?? 0) + 1)))
    const names = new Map(nodes.map((n) => [n.id, human(n.label ?? n.name)]))
    const many = nodes.length > 120
    return {
      tooltip: { formatter: (p: any) => p.dataType === 'edge' ? `${names.get(p.data.source)} —${rels[p.data.rel]?.label ?? p.data.rel}→ ${names.get(p.data.target)}` : `<b>${p.data.name}</b><br/>${typeName(p.data.type, types[p.data.type]?.label)}` },
      animationDuration: 600,
      series: [{
        type: 'graph', layout: 'force', roam: true, zoom: 0.9, draggable: true,
        force: { repulsion: many ? 90 : 200, edgeLength: [40, 100], gravity: 0.12 },
        emphasis: { focus: 'adjacency', lineStyle: { width: 2 } },
        label: { show: true, position: 'right', fontSize: 11, color: '#3b4250' }, labelLayout: { hideOverlap: true },
        edgeSymbol: ['none', 'arrow'], edgeSymbolSize: 5, lineStyle: { color: '#b8bec9', width: 1, curveness: 0.08, opacity: 0.8 },
        data: nodes.map((n) => ({
          id: n.id, name: names.get(n.id), type: n.type, symbol: SYMBOL[n.type] ?? 'circle', symbolSize: SIZE[n.type] ?? Math.min(18, 9 + (nb.get(n.id) ?? 0)),
          itemStyle: { color: CAT_COLOR[n.category] ?? '#888', borderColor: n.id === sel ? '#111' : '#fff', borderWidth: n.id === sel ? 3 : 1.5 },
          label: { show: !many || (SIZE[n.type] ?? 0) > 0 || n.id === sel },
        })),
        links: edges.map((e) => ({ ...e })),
      }],
    }
  }, [nodes, edges, sel, types, rels])
  const cats = [...new Set(Object.values(types).map((t) => t.category))]
  const toggle = (t: string) => setShown((s) => { const n = new Set(s); if (!n.delete(t)) n.add(t); return n })
  return <div className="onto-whole">
    <aside className="filters">{cats.map((c) => <div key={c}><div className="cat-head"><span className="swatch" style={{ background: CAT_COLOR[c] }} />{CAT_LABEL[c] ?? c}</div>
      {Object.entries(types).filter(([, i]) => i.category === c).map(([t, i]) => <label key={t} className="type-row"><input type="checkbox" checked={shown.has(t)} onChange={() => toggle(t)} />{typeName(t, i.label)}<span className="muted">{i.count}</span></label>)}</div>)}</aside>
    <section className="graph-box"><EChart option={option} onClick={(p) => p.dataType === 'node' && pick(p.data.id)} />
      <div className="graph-note muted">{nodes.length} 个对象 · {edges.length} 条关系 · 滚轮缩放、拖动；悬停高亮相邻</div></section>
  </div>
}
