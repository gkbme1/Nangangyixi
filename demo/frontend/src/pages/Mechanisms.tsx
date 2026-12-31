import { Loading } from '../components/Loading'
import { useEffect, useState, type ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { meta, type MechCrit, type MechMark, type Mechanisms } from '../api'
import { RankRules } from '../components/RankRules'
import { human, stageOf, stepName, stepNo } from '../lib/steps'
import { STAGE_COLOR } from '../lib/viz'

/** 策略与机制：只读说明。数值全部来自 /api/meta/mechanisms，这里不写阈值。 */
const SECTIONS = [
  { id: 'segment', t: '阶段与轮次怎么切分' },
  { id: 'distill', t: '操作经验怎么提取与审核' },
  { id: 'online', t: '在线怎么推荐、怎么兜底' },
  { id: 'edit', t: '哪些可以改、哪些是固定的' },
]
const PURPOSE = { exit: '退出', done: '完成', done_manual: '完成', done_inferred: '未确认时推断' }
const MARK = { assumed: ['假设', '配置里已注明是演示用的假设值'], calibrate: ['待标定', '按演示数据设定的统计门槛，配置里没有现场依据'] } as const
const Mark = ({ v }: { v: MechMark }) => v ? <span className={`tag mark-${v}`} title={MARK[v][1]}>{MARK[v][0]}</span> : null
/** 来源标签：这条规则定义在哪里。配色与第 4 页的维护方式表一致。 */
const SRC = {
  onto: ['本体', '在本体文件里定义，带版本管理，发布新版本后生效'],
  conf: ['配置', '在业务配置文件里定义，门槛和清单可以改'],
  code: ['程序', '程序里的固定算法，要改代码'],
} as const
const Src = ({ k, f, tip }: { k: keyof typeof SRC; f?: string; tip?: string }) =>
  <em className={`mech-src src-${k}`} title={`${SRC[k][1]}${tip ? `（${tip}）` : ''}`}>{SRC[k][0]}{f && ` · ${f}`}</em>
const FileSrc = ({ file }: { file: string }) => <Src k={file.startsWith('ontology/') ? 'onto' : 'conf'} f={file.split('/').pop()} />
const onto = (id: string) => `/ontology?obj=${encodeURIComponent(id)}`

const Crit = ({ c }: { c: MechCrit }) => c.items.length
  ? <>{c.head && <p>{c.head}：</p>}<ul>{c.items.map((x) => <li key={x}>{x}</li>)}</ul></>
  : <p className="muted">这个判据的写法无法自动译成文字，请到<Link to={onto(c.id)}>本体浏览</Link>查看原文。</p>

const Flow = ({ steps }: { steps: [string, ReactNode][] }) => <ol className="mech-flow">{steps.map(([t, d], i) => <li key={t}><b><i>{i + 1}</i>{t}</b><span>{d}</span></li>)}</ol>

/** 第 2 页主干：三步，每步几张短卡片。 */
const Step = ({ n, t, d, src, foot, children }: { n: string; t: string; d: string; src?: ReactNode; foot?: string; children: ReactNode }) => <section className="mech-step">
  <h3><span>第{n}步</span>{t}<small>{d}</small>{src}</h3><div className="mech-items">{children}</div>{foot && <p className="muted">{foot}</p>}</section>
const Item = ({ n, t, src, children }: { n: number; t: string; src?: ReactNode; children: ReactNode }) => <div className="mech-item"><b><i>{n}</i>{t}{src}</b><p>{children}</p></div>

/** 具体门槛一律默认收起，页面先露出主干逻辑。 */
function Tables({ m, module, children }: { m: Mechanisms; module: string; children?: ReactNode }) {
  return <div className="mech-tables">{m.tables.filter((t) => t.module === module).map((t) => (
    <details key={t.id}>
      <summary><b>{t.title}</b> <span className="muted">{t.rows.length} 项</span><FileSrc file={t.file} /></summary>
      {t.note && <p className="muted">{t.note}</p>}
      <table className="grid"><tbody>{t.rows.map((r) => (
        <tr key={r.path}><td>{r.label}</td><td><b>{r.text}</b></td>
          <td>{r.unused ? <span className="tag" title="配置里有这一项，但当前程序没有读取它，改了没有效果">未使用</span> : <Mark v={r.mark} />}</td></tr>))}</tbody></table>
    </details>))}{children}</div>
}

function Segment({ m }: { m: Mechanisms }) {
  const s = m.segmentation
  return <>
    <p>离线识别历史批次和在线导航用的是<b>同一个状态机、同一套判据</b>，所以历史上怎么切分，在线就怎么判断当前位置。</p>
    <div className="toolbar"><h4>步序流转<Src k="onto" f="sfc.yaml" /></h4><span className="muted">自上而下依次进行。点步序名，在本体浏览里看判据原文、规则和关联信号</span></div>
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
      <div className="card"><h4>怎样算稳态 <Mark v="assumed" /><Src k="onto" f="sfc.yaml" /></h4>{s.steady && <Crit c={s.steady} />}</div>
      <div className="card"><h4>一轮从哪里到哪里<Src k="code" /></h4><ul>
        <li><b>开始</b>：处于循环步时，出现主导动作的那一刻。</li>
        <li><b>结束</b>：动作打破稳态后，重新达到稳态的起点。动作太小、没打破稳态的，按末次动作的时刻算。</li>
        <li><b>轮与轮之间的微调</b>：单独记录，不算新的一轮。</li>
        <li><b>负荷回退</b>：负荷持续低于本阶段下限时，回到负荷所在的阶段，按那里给建议。</li>
      </ul></div>
      <div className="card"><h4>什么时候中止<Src k="onto" f="sfc.yaml" /></h4>{s.abort && <Crit c={s.abort} />}<p className="muted">一旦成立，当前轮和当前步序立即结束，批次记为中止。</p></div>
    </div>
    <Tables m={m} module="segment" />
    <details><summary><b>日志里的操作怎么认成动作</b> <span className="muted">{s.symbols.length} 条对应关系</span><Src k="onto" f="sfc.yaml" /></summary>
      <p className="muted">先由位号找到所属回路，再看设定值是增大还是减小。</p>
      <table className="grid"><thead><tr><th>回路</th><th>变化</th><th>所在阶段</th><th>认作</th></tr></thead>
        <tbody>{s.symbols.map((x) => <tr key={x.symbol}><td>{x.loop}</td><td>{x.direction}</td><td>{x.in_block?.map(stepName).join('、') ?? '不限'}</td><td><b>{x.text}</b></td></tr>)}</tbody></table>
    </details>
  </>
}

/** 单轮各数字的算法，与 backend/offline/data.py 的 round_features 一致；提取和单轮提取都用它。 */
const CALC: [string, ReactNode, string][] = [
  ['每轮提量', <>每个炉膛把本轮进料设定值的变化相加（提量减去减量），<b>两炉膛取平均</b></>, '操作日志。只有一个炉膛动过时，就取那个炉膛的值'],
  ['燃料跟进比例', <><b>燃料净增量 ÷ 每轮提量</b>。燃料净增量是燃料输出变化的相加，同样两炉膛取平均</>, '操作日志。升 COT 的轮没有提量，改为直接记燃料的净调整量'],
  ['燃料跟进延时', <><b>首次加燃料的时刻 − 首次提量的时刻</b></>, '操作日志。负数表示先加燃料、后提量'],
  ['轮后等待', <><b>下一轮开始 − 本轮结束</b>（本轮结束就是重新达到稳态的时刻）</>, '识别出的轮次边界。阶段内最后一轮没有下一轮，不算'],
  ['回稳时间', <><b>本轮结束 − 本轮开始</b></>, '识别出的轮次边界'],
  ['COT 最大跌幅', <><b>动作开始时的 COT − 本轮内最低 COT</b>，两炉膛取较大的</>, '曲线'],
]

function Distill({ m }: { m: Mechanisms }) {
  const skip = m.tables.flatMap((t) => t.rows).find((r) => r.path === 'extract.exclude_log_labels')?.text.split('、').map((x) => `“${x}”`).join('')
  return <>
    <p className="mech-key"><b>经验提取全程由固定的统计程序完成，不依赖大模型。</b>同样的数据得到同样的结果。AI 是可选的辅助，默认关闭，只用在三处：把手工改写的文字译成规则改动，交人确认；把做法差异的统计结果讲成工艺语言；通看一个阶段的统计底稿，给出整理建议。后两处只供专家参考，不改经验。</p>

    <Step n="一" t="事先有什么" d="人工先给好 3 样东西" foot="程序只在这些给定的工艺积木里分析，不会凭空造出清单外的阶段或变量。具体位号由本体自动对应，不写死。">
      <Item n={1} t="历史数据">投料批次的秒级曲线，加上 DCS 操作日志。</Item>
      <Item n={2} t="工艺底座" src={<Src k="onto" />}>设备、回路和位号的对应关系，投料阶段划分，稳态判据，以及哪些回路动作算提量、跟燃料、调风门、调 DS。</Item>
      <Item n={3} t="候选变量和门槛" src={<Src k="conf" tip="variables.yaml、offline.yaml" />}>要考察哪些工艺量（热值、负荷、COT、氧含量、压力等），以及最少要几个批次、几轮才算数。</Item>
    </Step>

    <Step n="二" t="提取的时候怎么做" d="做法由程序从数据里发现，不是在写死的模板里填空" src={<Src k="code" tip="其中的门槛在配置里" />}>
      <Item n={1} t="切段切轮">按阶段划分和稳态判据，把历史数据切成步序和一轮一轮的操作：主导动作开始，到重新稳定为止。</Item>
      <Item n={2} t="筛好坏">系统初筛，专家定性。做法只从<b>参考批次</b>学，风险从问题轮学，异常批次要先核实原因。</Item>
      <Item n={3} t="算实测、分性质">算出每轮的动作顺序、提量、燃料比例、延时、等待和 COT 跌幅，再按操作出现的频率和位置分三种：每轮必做（单轮级）、每阶段做一两次（阶段级）、遇到情况才做（事件级）。</Item>
      <div className="mech-item wide"><b><i>4</i>统计归纳，得到 4 类结果，并分析做法差异</b>
        <dl className="mech-kinds">
          <div><dt>单轮做法</dt><dd>动作顺序相同的轮自动归成一类，按热值等工况分层。每个批次权重相同，取批次间的中位数和常见范围（P25～P75）。</dd></div>
          <div><dt>做法差异</dt><dd>同样热值、同一阶段做法却不同的批次，比较操作开始前的工况。差异稳定的，建议加条件分成两条；看不出原因的，把几种做法并列给专家选，不混成一个中位数。</dd></div>
          <div><dt>事件级操作</dt><dd>同一批次内对比“做了”和“没做”，自动找出最能区分的变量和界限，例如“氧含量低于 2.05%”。找不到的，只记为历史事实。</dd></div>
          <div><dt>动态判断</dt><dd>取参考轮的历史边缘值，作为提示观察、等待或暂停的界限。</dd></div>
          <div><dt>风险经验</dt><dd>问题轮的提量<b>超过同阶段全部正常参考轮的最大提量</b>时，生成“提量过大”预警。</dd></div>
        </dl></div>
    </Step>

    <Step n="三" t="怎么出来结果" d="从待确认到在线生效">
      <Item n={1} t="生成待确认的经验"><b>批量提取</b>直接生成。<b>单轮提取</b>先存为历史案例，系统查找其他参考批次的相同做法，批次够了才能归纳成经验。规则在前，文字由规则按模板生成，两者始终一致。</Item>
      <Item n={2} t="体检和确认">程序标出可信程度、做法冲突、做法差异和没覆盖到的工况。专家核对，定“推荐”或“可选”，再确认。</Item>
      <Item n={3} t="回放和发布">用历史批次回放，通过后发布为新的本体版本。之后新开的在线导航，就按已发布的经验给建议。</Item>
    </Step>

    <div className="toolbar"><h4>细节和门槛</h4><span className="muted">点开查看，数值取自当前配置</span><Link to="/experiences">去经验库</Link></div>
    <details className="mech-calc"><summary><b>单轮的核心数字怎么算出来</b> <span className="muted">动作顺序、提量、燃料跟进比例、跟进延时、轮后等待。提取用的是同一套算法</span><Src k="code" /></summary>
      <p><b>先得到动作顺序：</b></p>
      <ol>
        <li>取本轮开始到结束之间的操作日志，去掉对应不上任何动作的记录（如报警确认、其他单元的操作）。</li>
        <li>去掉人工标为{skip}的记录。没有标注的照常计入；系统建议的标注要确认后才起作用。</li>
        <li>相邻的相同动作合并成一个。例如两个炉膛先后提量，只算一次“提量”。</li>
        <li>风门微调这类不属于单轮级的操作移出去，单独分析什么时候做。</li>
      </ol>
      <p><b>再算各个数字：</b></p>
      <table className="grid"><thead><tr><th>数字</th><th>算法</th><th>依据与说明</th></tr></thead>
        <tbody>{CALC.map(([n, how, src]) => <tr key={n}><td>{n}</td><td>{how}</td><td className="muted">{src}</td></tr>)}</tbody></table>
      <p><b>最后写总结：</b>规则在前，文字在后。总结由固定句式填入规则里的数值拼成，不是读文字猜出来的，所以两者始终一致。</p>
      <p><b>要修改时：</b>改规则，文字自动更新；改文字，由 AI 列出差异，人确认后才采用。没接 AI 时改规则即可。</p>
      <p><b>归纳时：</b>参数用全部相同做法的轮重新统计，不沿用这一轮的数值。</p>
    </details>
    <details className="mech-risk"><summary><b>风险经验在什么条件下生成</b> <span className="muted">批量提取和单轮提取的条件略有不同</span><Src k="code" /></summary>
      <ol>
        <li><b>找出问题轮</b>：参考或异常批次中标为“调整过量”“调整不足”的轮。异常批次没有这样的标注、但专家已核实原因时，停车的取最后一轮，其余取 COT 最低的那一轮。</li>
        <li><b>找出正常的上限</b>：同一阶段全部正常参考轮中，最大的单轮提量。</li>
        <li><b>比较</b>：问题轮的提量超过这个上限，才生成风险经验，提示界限由这个上限取整得到；没超过，或该阶段没有正常参考轮，就不生成。</li>
      </ol>
      <p><b>单轮提取的区别：</b>人工已标为“调整过量”的轮，可以直接提取成风险经验，不要求超过上限，界限由专家核对；异常批次里没有这样标注的轮，仍要超过上限。</p>
      <p className="muted">风险经验同样要经专家确认、回放和发布后才在线提示，而且只提示，不改动建议。</p>
    </details>
    <Tables m={m} module="distill">
      <details><summary><b>动态判断看哪些情况</b> <span className="muted">{m.judgements.length} 种</span><Src k="conf" f="offline.yaml" /></summary>
        <table className="grid"><thead><tr><th>情况</th><th>提示</th><th>适用做法</th><th>界限取自</th></tr></thead>
          <tbody>{m.judgements.map((j) => <tr key={j.name}><td>{j.name}</td><td><b>{j.advice}</b></td><td>{j.practices.join('、')}</td><td>{j.basis}</td></tr>)}</tbody></table>
      </details>
    </Tables>
  </>
}

function Online({ m }: { m: Mechanisms }) {
  const c = m.constraints, loops = m.rules.filter((r) => r.loop)
  const applies = [...new Set(m.rules.map((r) => r.applies_text).filter(Boolean))] as string[]
  const lim = (i: (typeof c.items)[number]) => Array.isArray(i.limit) ? `${i.limit[0]}～${i.limit[1]}` : `${i.op === 'ge' ? '≥' : '≤'} ${i.limit}`
  return <>
    <Flow steps={[
      ['认位置、认工况', '状态机判断当前在哪个步序，实时读取热值、负荷、压力等工况。'],
      ['挑做法', '优先用已发布的经验，按 5 级排序选 1 条；没有适用的经验，退回默认规则；默认规则也不适用，只给历史参照案例。'],
      ['做预测、防越界', '推演动作之后 COT 和压力的走势。预测压力余量不足或 COT 偏低时，自动生成备选方案。'],
      ['独立监护', '后台一直盯着历史风险、事件级操作的时机和动态偏离。全程只提建议，不自动执行。'],
    ]} />
    <div className="mech-cards two">
      <div className="card"><h4>多条经验同时适用时怎么选<Src k="code" /></h4><RankRules />
        <p>每次只给 <b>1 条主建议</b>{m.option_max > 0 && <>，最多附带 <b>{m.option_max} 条可选做法</b>（动作顺序与主建议不同的下一条）</>}。选用理由写在建议卡的“依据”里。</p></div>
      <div className="card"><h4>没有合适的经验时<Src k="code" /></h4><ol>
        <li><b>有适用的经验</b>：按排序规则选一条，幅度取中位数。</li>
        <li><b>没有适用的经验</b>：退回该阶段的默认规则。</li>
        <li><b>默认规则也不适用</b>：不给数值建议，只列相似的历史案例供参考；连相似案例也没有，就提示人工判断。</li>
        <li><b>几条默认规则同时适用但动作不同</b>：视为规则冲突，不给建议，提示人工判断。</li>
      </ol></div>
    </div>
    <h4>保护机制<Src k="code" /></h4>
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
    <details><summary><b>默认规则</b> <span className="muted">{m.rules.length} 条，其中 {loops.length} 条用于逐轮调整</span><Src k="onto" f="rules.yaml" /></summary>
      {applies.map((t) => <p key={t} className="muted">逐轮调整的适用范围：{t}</p>)}
      <table className="grid"><tbody>{m.rules.map((r) => <tr key={r.id}><td>{stepNo(r.code)} {stepName(r.code)}</td><td>{r.text}</td><td>{r.loop && <Mark v="assumed" />}</td><td><Link to={onto(r.id)}>查看</Link></td></tr>)}</tbody></table>
    </details>
    <details><summary><b>约束</b> <span className="muted">共 {c.total} 条：本炉联锁 {c.interlock}、跨炉 {c.cross}、规程限值 {c.procedure}</span><Src k="onto" f="constraints.yaml" /></summary>
      <p className="muted">黄区、红区是离限值还差多少时开始提醒 <Mark v="assumed" />，限值本身来自联锁和规程。</p>
      <table className="grid"><thead><tr><th>约束</th><th>限值</th><th>黄区余量</th><th>红区余量</th><th>越过后</th></tr></thead>
        <tbody>{c.items.map((i) => <tr key={i.id}><td><Link to={onto(i.id)}>{i.codes.length ? `${i.name.split('（')[0]}（${i.codes.map(stepName).join('、')}）` : human(i.name)}</Link></td>
          <td>{lim(i)} {i.unit}{i.limit_by_furnace && Object.entries(i.limit_by_furnace).map(([f, v]) => <span key={f} className="muted"> · {f} 为 {v}</span>)}{!!i.delay_s && <span className="muted"> · 持续 {i.delay_s} 秒</span>}</td>
          <td>{i.yellow ?? '—'}</td><td>{i.red ?? '—'}</td><td>{i.interlock ? i.action : '提示超出规程范围'}</td></tr>)}</tbody></table>
    </details>
    <Tables m={m} module="online" />
  </>
}

const EDIT: { how: string; cls: string; rows: [string, string, string][] }[] = [
  { how: '页面上直接改', cls: 'e1', rows: [
    ['经验的参数、适用条件、辅助条件、推荐级别、文字', '经验库，待确认和已确认的可改', '确认、发布后，新开的投料会话使用'],
    ['动态判断的界限', '经验库 → 动态判断', '同上'],
    ['提取时看哪些变量、哪种变化，统计哪些操作', '设置 → 提取设置', '重新提取后生效'],
    ['操作的作用范围', '设置 → 提取设置 → 作用范围', '重新提取后生效'],
    ['批次用途、步序和轮次的边界、日志标注', '历史批次、批次详情', '保存后，下次提取时使用'],
  ] },
  { how: '改本体文件', cls: 'e2', rows: [
    ['设备与位号模板', 'ontology/templates、instances.yaml', '发布新本体版本后生效；进行中的投料仍用启动时的版本'],
    ['步序、稳态判据、轮次口径、动作对应关系', 'ontology/process/sfc.yaml', '同上。△ 只改轮次口径或动作对应关系时，系统目前识别不出变化，不会生成新版本'],
    ['联锁与规程限值、提醒余量', 'ontology/process/constraints.yaml', '同上'],
    ['默认规则及其适用范围', 'ontology/process/rules.yaml', '同上'],
  ] },
  { how: '改业务配置', cls: 'e3', rows: [
    ['初筛、提取、可信程度、动态判断、回放门槛；可选的判定量', 'offline.yaml', '重启服务后生效'],
    ['变量清单的默认值，作用范围、触发条件和做法差异的检验门槛', 'variables.yaml', '下次提取时生效，不用重启'],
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
    <p className="mech-key"><b>本体管工艺知识与经验（带版本管理），业务配置管统计与预测门槛，程序固定通用引擎与算法。</b></p>
    <table className="grid mech-edit"><thead><tr><th>维护方式</th><th>内容</th><th>在哪里改</th><th>什么时候生效</th></tr></thead>
      <tbody>{EDIT.map((g) => g.rows.map((r, i) => <tr key={r[0]}>{!i && <th rowSpan={g.rows.length} className={g.cls}>{g.how}</th>}<td>{r[0]}</td><td>{r[1]}</td><td>{r[2]}</td></tr>))}</tbody></table>
    <h4>上真实装置前要重新标定的数值</h4>
    <p>演示用的历史批次由模拟器生成，由它们统计出的经验参数和动态界限也要用现场数据重新提取。</p>
    <details className="mech-assumed"><summary><b>共 {n('assumed').length} 项假设、{n('calibrate').length} 项待标定</b> <span className="muted">点开看明细</span></summary>
      {(['assumed', 'calibrate'] as const).map((k) => <div key={k}><p><Mark v={k} /> {MARK[k][1]}</p>
      <table className="grid"><thead><tr><th>内容</th><th>当前值</th><th>所在文件</th></tr></thead>
        <tbody>{n(k).map((a) => <tr key={a.file + a.what + a.text}><td>{a.what}</td><td>{a.text ?? '到本体浏览查看'}</td><td className="muted">{a.file}</td></tr>)}</tbody></table></div>)}
    </details>
  </>
}

export default function MechanismsPage() {
  const [m, setM] = useState<Mechanisms>()
  const [err, setErr] = useState('')
  const [sp, setSp] = useSearchParams()                       // 标签记在地址里：从本体浏览返回时仍在原来那一页
  const cur = SECTIONS.find((s) => s.id === sp.get('tab')) ?? SECTIONS[0]
  useEffect(() => { meta.mechanisms().then(setM).catch((e) => setErr(String(e))) }, [])
  if (!m) return <div className="page"><h2>策略与机制</h2>{err ? <p className="error">{err}</p> : <Loading>读取中…</Loading>}</div>
  const body: Record<string, ReactNode> = { segment: <Segment m={m} />, distill: <Distill m={m} />, online: <Online m={m} />, edit: <Editable m={m} /> }
  return (
    <div className="page mech">
      <div className="toolbar"><h2>策略与机制</h2><span className="tag">本体 {m.version}</span>
        <span className="muted">只读。数值取自当前本体版本和正在生效的配置；选“快速”参数组演示时，时间类数值按比例缩短。</span></div>
      <div className="mech-nav tabs" role="tablist" aria-label="本页内容">{SECTIONS.map((s, i) => (
        <button key={s.id} role="tab" aria-selected={s === cur} className={`chip ${s === cur ? 'on' : ''}`} onClick={() => setSp({ tab: s.id }, { replace: true })}>{i + 1} {s.t}</button>))}</div>
      <section key={cur.id} id={`mech-${cur.id}`} role="tabpanel" aria-label={cur.t} className="panel mech-sec">{body[cur.id]}</section>
    </div>
  )
}
