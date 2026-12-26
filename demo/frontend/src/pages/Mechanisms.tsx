import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { meta, type MechCrit, type MechMark, type Mechanisms } from '../api'
import { RankRules } from '../components/RankRules'
import { human, stageOf, stepName, stepNo } from '../lib/steps'
import { STAGE_COLOR } from '../lib/viz'

/** 策略与机制：只读说明。数值全部来自 /api/meta/mechanisms，这里不写阈值。 */
const SECTIONS = [
  { id: 'segment', t: '阶段与轮次怎么切分' },
  { id: 'distill', t: '操作经验怎么提炼与审核' },
  { id: 'online', t: '在线怎么推荐、怎么兜底' },
  { id: 'edit', t: '哪些可以改、哪些是固定的' },
]
const PURPOSE = { exit: '退出', done: '完成', done_manual: '完成', done_inferred: '未确认时推断' }
const MARK = { assumed: ['假设', '配置里已注明是演示用的假设值'], calibrate: ['待标定', '按演示数据设定的统计门槛，配置里没有现场依据'] } as const
const Mark = ({ v }: { v: MechMark }) => v ? <span className={`tag mark-${v}`} title={MARK[v][1]}>{MARK[v][0]}</span> : null
const onto = (id: string) => `/ontology?obj=${encodeURIComponent(id)}`
const go = (id: string) => document.getElementById(`mech-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })

const Crit = ({ c }: { c: MechCrit }) => c.items.length
  ? <>{c.head && <p>{c.head}：</p>}<ul>{c.items.map((x) => <li key={x}>{x}</li>)}</ul></>
  : <p className="muted">这个判据的写法无法自动译成文字，请到<Link to={onto(c.id)}>本体浏览</Link>查看原文。</p>

const Flow = ({ steps }: { steps: [string, ReactNode][] }) => <ol className="mech-flow">{steps.map(([t, d]) => <li key={t}><b>{t}</b><span>{d}</span></li>)}</ol>

function Tables({ m, module, open }: { m: Mechanisms; module: string; open: string[] }) {
  return <div className="mech-tables">{m.tables.filter((t) => t.module === module).map((t) => (
    <details key={t.id} open={open.includes(t.id)}>
      <summary><b>{t.title}</b> <span className="muted">{t.rows.length} 项</span></summary>
      {t.note && <p className="muted">{t.note}</p>}
      <table className="grid"><tbody>{t.rows.map((r) => (
        <tr key={r.path}><td>{r.label}</td><td><b>{r.text}</b></td>
          <td>{r.unused ? <span className="tag" title="配置里有这一项，但当前程序没有读取它，改了没有效果">未使用</span> : <Mark v={r.mark} />}</td></tr>))}</tbody></table>
    </details>))}</div>
}

function Segment({ m }: { m: Mechanisms }) {
  const s = m.segmentation
  return <>
    <p>离线识别历史批次和在线导航用的是<b>同一个状态机、同一套判据</b>，所以历史上怎么切分，在线就怎么判断当前位置。</p>
    <div className="toolbar"><h4>步序流转</h4><span className="muted">自上而下依次进行。点步序名，在本体浏览里看判据原文、规则和关联信号</span></div>
    <table className="grid mech-steps"><thead><tr><th>步序</th><th>类型</th><th>主导动作</th><th>什么时候进入下一步</th></tr></thead>
      <tbody>{s.steps.map((x) => (
        <tr key={x.id}>
          <td style={{ boxShadow: `inset 4px 0 0 ${STAGE_COLOR[stageOf(x.code)?.color ?? 'gray']}` }}><Link to={onto(x.id)}><b>{stepNo(x.code)}</b> {stepName(x.code)}</Link></td>
          <td>{x.loop ? '循环，逐轮进行' : '普通步'}{x.field && <span className="muted"> · 外操</span>}</td>
          <td>{x.leading.join('、') || '—'}</td>
          <td>{x.criteria.map((c) => <div key={c.purpose}><span className="muted">{PURPOSE[c.purpose]}</span> {c.text ?? '写法较特殊，点步序名看原文'}</div>)}
            {x.permit && <div className="muted">在线时还要逐项核对 {x.permit.manual.length} 个人工项（{x.permit.manual.join('、')}），再点“进入主流程”</div>}</td>
        </tr>))}</tbody></table>
    <div className="mech-cards">
      <div className="card"><h4>怎样算稳态 <Mark v="assumed" /></h4>{s.steady && <Crit c={s.steady} />}</div>
      <div className="card"><h4>一轮从哪里到哪里</h4><ul>
        <li><b>开始</b>：处于循环步时，出现主导动作的那一刻。</li>
        <li><b>结束</b>：动作打破稳态后，重新达到稳态的起点。动作太小、没打破稳态的，按末次动作的时刻算。</li>
        <li><b>轮与轮之间的微调</b>：单独记录，不算新的一轮。</li>
        <li><b>负荷回退</b>：负荷持续低于本阶段下限时，回到负荷所在的阶段，按那里给建议。</li>
      </ul></div>
      <div className="card"><h4>什么时候中止</h4>{s.abort && <Crit c={s.abort} />}<p className="muted">一旦成立，当前轮和当前步序立即结束，批次记为中止。</p></div>
    </div>
    <Tables m={m} module="segment" open={['round']} />
    <details><summary><b>日志里的操作怎么认成动作</b> <span className="muted">{s.symbols.length} 条对应关系</span></summary>
      <p className="muted">先由位号找到所属回路，再看设定值是增大还是减小。</p>
      <table className="grid"><thead><tr><th>回路</th><th>变化</th><th>所在阶段</th><th>认作</th></tr></thead>
        <tbody>{s.symbols.map((x) => <tr key={x.symbol}><td>{x.loop}</td><td>{x.direction}</td><td>{x.in_block?.map(stepName).join('、') ?? '不限'}</td><td><b>{x.text}</b></td></tr>)}</tbody></table>
    </details>
  </>
}

function Distill({ m }: { m: Mechanisms }) {
  return <>
    <Flow steps={[
      ['批次初筛，专家定性', '系统只提意见；专家定为参考、异常或排除'],
      ['划分作用范围', '单轮级、阶段级、事件级，初判后专家可改'],
      ['提取四类经验', '工况适用型、操作时机型、动态判断型、风险经验'],
      ['评估证据', '给出可信程度，列出冲突和待专家确认的问题'],
      ['确认、回放、发布', '专家确认后用历史批次回放，通过才发布新版本'],
    ]} />
    <table className="grid"><thead><tr><th>经验类型</th><th>回答什么问题</th><th>从哪里来</th></tr></thead><tbody>
      <tr><td><b>工况适用型</b></td><td>什么情况下，每轮怎么做、做多少</td><td>参考批次中做法相同的轮，幅度取中位数和常见范围（P25～P75）</td></tr>
      <tr><td><b>操作时机型</b></td><td>风门这类不是每轮都做的操作，什么时候做</td><td>比较“做了”和“没做”时的状态；找不到稳定条件的只记为历史操作事实</td></tr>
      <tr><td><b>动态判断型</b></td><td>过程变化到什么程度，应观察、等待或暂停</td><td>参考轮统计出的界限，不是工艺限值</td></tr>
      <tr><td><b>风险经验</b></td><td>多大的幅度曾经出过问题</td><td>标为调整过量或不足的轮，以及专家核实过原因的异常批次</td></tr>
    </tbody></table>
    <h4>单轮提炼的流转</h4>
    <Flow steps={[
      ['选中一轮', '系统按实测同时写出规则和总结文字'],
      ['修改', '规则是唯一来源：改规则，文字自动更新；改文字，由 AI 列出差异，人确认后才采用'],
      ['存为历史案例', '只是这一轮的事实，不参与在线建议'],
      ['归纳为草稿', '同样条件、同样做法的参考批次达到最少批次数才可以；参数用全部支持轮重新统计'],
      ['确认、回放、发布', '与其他经验走同一流程'],
    ]} />
    <p className="muted">从异常批次或问题轮提炼的，直接成为风险经验草稿。没有接入 AI 时文字只读，其余功能不受影响。</p>
    <div className="toolbar"><h4>当前生效的门槛</h4><Link to="/experiences">去经验库</Link></div>
    <Tables m={m} module="distill" open={['review', 'extract', 'credibility', 'validate']} />
    <details><summary><b>动态判断看哪些情况</b> <span className="muted">{m.judgements.length} 种</span></summary>
      <table className="grid"><thead><tr><th>情况</th><th>提示</th><th>适用做法</th><th>界限取自</th></tr></thead>
        <tbody>{m.judgements.map((j) => <tr key={j.name}><td>{j.name}</td><td><b>{j.advice}</b></td><td>{j.practices.join('、')}</td><td>{j.basis}</td></tr>)}</tbody></table>
    </details>
  </>
}

function Online({ m }: { m: Mechanisms }) {
  const c = m.constraints, loops = m.rules.filter((r) => r.loop)
  const applies = [...new Set(m.rules.map((r) => r.applies_text).filter(Boolean))] as string[]
  const lim = (i: (typeof c.items)[number]) => Array.isArray(i.limit) ? `${i.limit[0]}～${i.limit[1]}` : `${i.op === 'ge' ? '≥' : '≤'} ${i.limit}`
  return <>
    <div className="mech-cards two">
      <div className="card"><h4>多条经验同时适用时怎么选</h4><RankRules />
        <p>每次只给 <b>1 条主建议</b>{m.option_max > 0 && <>，最多附带 <b>{m.option_max} 条可选做法</b>（动作顺序与主建议不同的下一条）</>}。选用理由写在建议卡的“依据”里。</p></div>
      <div className="card"><h4>没有合适的经验时</h4><ol>
        <li><b>有适用的经验</b>：按排序规则选一条，幅度取中位数。</li>
        <li><b>没有适用的经验</b>：退回该阶段的默认规则。</li>
        <li><b>默认规则也不适用</b>：不给数值建议，只列相似的历史案例供参考；连相似案例也没有，就提示人工判断。</li>
        <li><b>几条默认规则同时适用但动作不同</b>：视为规则冲突，不给建议，提示人工判断。</li>
      </ol></div>
    </div>
    <h4>保护机制</h4>
    <table className="grid"><thead><tr><th>情况</th><th>系统怎么做</th></tr></thead><tbody>
      <tr><td><b>预测会越过约束</b></td><td>压力余量不足或 COT 偏低时，自动生成一份备选并重新预测。前者减小提量、分两步执行；后者多补燃料，仍不够就让燃料与提量同步，再不够就先加燃料。其他越界只标出来，不生成备选</td></tr>
      <tr><td><b>预测不可信</b></td><td>不显示预测曲线，也不做越界校验，只给规则或经验建议，并写明原因</td></tr>
      <tr><td><b>测点坏值或断数</b></td><td>用到这些测点的建议暂停，受影响的判定改为人工确认；数据恢复后自动恢复</td></tr>
      <tr><td><b>建议幅度碰到历史风险</b></td><td>在建议卡上提示当时的后果，不改动建议本身</td></tr>
      <tr><td><b>该做风门等事件级操作了</b></td><td>条件持续成立时单独提示，不混进每轮建议</td></tr>
      <tr><td><b>过程偏离历史常态</b></td><td>提示观察、等待或暂停，不给操作幅度</td></tr>
      <tr><td><b>始终</b></td><td>导航只提建议，没有执行按钮；联锁由安全仪表系统独立动作，不受导航影响</td></tr>
    </tbody></table>
    <div className="toolbar"><h4>当前生效的规则与门槛</h4><Link to="/online">去在线导航</Link></div>
    <details open><summary><b>默认规则</b> <span className="muted">{m.rules.length} 条，其中 {loops.length} 条用于逐轮调整</span></summary>
      {applies.map((t) => <p key={t} className="muted">逐轮调整的适用范围：{t}</p>)}
      <table className="grid"><tbody>{m.rules.map((r) => <tr key={r.id}><td>{stepNo(r.code)} {stepName(r.code)}</td><td>{r.text}</td><td>{r.loop && <Mark v="assumed" />}</td><td><Link to={onto(r.id)}>查看</Link></td></tr>)}</tbody></table>
    </details>
    <details><summary><b>约束</b> <span className="muted">共 {c.total} 条：本炉联锁 {c.interlock}、跨炉 {c.cross}、规程限值 {c.procedure}</span></summary>
      <p className="muted">黄区、红区是离限值还差多少时开始提醒 <Mark v="assumed" />，限值本身来自联锁和规程。</p>
      <table className="grid"><thead><tr><th>约束</th><th>限值</th><th>黄区余量</th><th>红区余量</th><th>越过后</th></tr></thead>
        <tbody>{c.items.map((i) => <tr key={i.id}><td><Link to={onto(i.id)}>{i.codes.length ? `${i.name.split('（')[0]}（${i.codes.map(stepName).join('、')}）` : human(i.name)}</Link></td>
          <td>{lim(i)} {i.unit}{i.limit_by_furnace && Object.entries(i.limit_by_furnace).map(([f, v]) => <span key={f} className="muted"> · {f} 为 {v}</span>)}{!!i.delay_s && <span className="muted"> · 持续 {i.delay_s} 秒</span>}</td>
          <td>{i.yellow ?? '—'}</td><td>{i.red ?? '—'}</td><td>{i.interlock ? i.action : '提示超出规程范围'}</td></tr>)}</tbody></table>
    </details>
    <Tables m={m} module="online" open={['cases', 'quality', 'predictor', 'alternative']} />
  </>
}

const EDIT: { how: string; cls: string; rows: [string, string, string][] }[] = [
  { how: '页面上直接改', cls: 'e1', rows: [
    ['经验的参数、适用条件、辅助条件、推荐级别、文字', '经验库，草稿和已确认的可改', '确认、回放验证并发布后，新开的投料会话使用'],
    ['动态判断的界限', '经验库 → 动态判断型', '同上'],
    ['操作的作用范围', '经验库 → 操作作用范围', '重新“一键提取”后生效'],
    ['批次用途、步序和轮次的边界、日志标注', '批次总览、批次详情', '保存后，下次提取时使用'],
  ] },
  { how: '改本体文件', cls: 'e2', rows: [
    ['设备与位号模板', 'ontology/templates、instances.yaml', '发布新本体版本后生效；进行中的投料仍用启动时的版本'],
    ['步序、稳态判据、轮次口径、动作对应关系', 'ontology/process/sfc.yaml', '同上。△ 只改轮次口径或动作对应关系时，系统目前识别不出变化，不会生成新版本'],
    ['联锁与规程限值、提醒余量', 'ontology/process/constraints.yaml', '同上'],
    ['默认规则及其适用范围', 'ontology/process/rules.yaml', '同上'],
  ] },
  { how: '改业务配置', cls: 'e3', rows: [
    ['初筛、提取、可信程度、动态判断、回放门槛；可选的判定量', 'offline.yaml', '重启服务后生效'],
    ['变量清单、作用范围和触发条件的检验门槛', 'variables.yaml', '下次提取时生效，不用重启'],
    ['预测、备选、数据质量、参照案例', 'online.yaml', '重启服务后生效'],
  ] },
  { how: '程序固定', cls: 'e4', rows: [
    ['状态机怎么推进、怎么起轮和结轮', '程序', '要改程序。离线、在线共用，改后历史批次需重新识别'],
    ['做法归类和统计方法（中位数、常见范围、区分度）', '程序', '要改程序'],
    ['经验的比较顺序、“条件更具体”的判断', '程序', '要改程序'],
    ['预测模型的结构、备选方案的生成步骤', '程序', '要改程序；其中的系数在业务配置里'],
  ] },
]

function Editable({ m }: { m: Mechanisms }) {
  const n = (k: MechMark) => m.assumed.filter((a) => a.mark === k)
  return <>
    <table className="grid mech-edit"><thead><tr><th>维护方式</th><th>内容</th><th>在哪里改</th><th>什么时候生效</th></tr></thead>
      <tbody>{EDIT.map((g) => g.rows.map((r, i) => <tr key={r[0]}>{!i && <th rowSpan={g.rows.length} className={g.cls}>{g.how}</th>}<td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td></tr>))}</tbody></table>
    <h4>上真实装置前要重新标定的数值</h4>
    <p><Mark v="assumed" />{MARK.assumed[1]}，共 {n('assumed').length} 项；<Mark v="calibrate" />{MARK.calibrate[1]}，共 {n('calibrate').length} 项。演示用的历史批次由模拟器生成，由它们统计出的经验参数和动态界限也要用现场数据重新提取。</p>
    {(['assumed', 'calibrate'] as const).map((k) => <details key={k} open={k === 'assumed'}><summary><b>{MARK[k][0]}</b> <span className="muted">{n(k).length} 项</span></summary>
      <table className="grid"><thead><tr><th>内容</th><th>当前值</th><th>所在文件</th></tr></thead>
        <tbody>{n(k).map((a) => <tr key={a.file + a.what + a.text}><td>{a.what}</td><td>{a.text ?? '到本体浏览查看'}</td><td className="muted">{a.file}</td></tr>)}</tbody></table></details>)}
  </>
}

export default function MechanismsPage() {
  const [m, setM] = useState<Mechanisms>()
  const [err, setErr] = useState('')
  useEffect(() => { meta.mechanisms().then(setM).catch((e) => setErr(String(e))) }, [])
  if (!m) return <div className="page"><h2>策略与机制</h2>{err ? <p className="error">{err}</p> : <p className="muted">读取中…</p>}</div>
  const body: Record<string, ReactNode> = { segment: <Segment m={m} />, distill: <Distill m={m} />, online: <Online m={m} />, edit: <Editable m={m} /> }
  return (
    <div className="page mech">
      <div className="toolbar"><h2>策略与机制</h2><span className="tag">本体 {m.version}</span>
        <span className="muted">只读。数值取自当前本体版本和正在生效的配置；选“快速”参数组演示时，时间类数值按比例缩短。</span></div>
      <nav className="mech-nav" aria-label="本页内容">{SECTIONS.map((s, i) => <button key={s.id} className="chip" onClick={() => go(s.id)}>{i + 1} {s.t}</button>)}</nav>
      {SECTIONS.map((s, i) => <section key={s.id} id={`mech-${s.id}`} className="panel mech-sec"><h3>{i + 1} {s.t}</h3>{body[s.id]}</section>)}
    </div>
  )
}
