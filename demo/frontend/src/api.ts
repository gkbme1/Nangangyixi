import { api as request } from './lib/backend'

export type Brief = { id: string; name: string; type: string; category: string; status?: string | null; label?: string }
export type Edge = { rel: string; rel_label: string; phrase: string } & Brief
/** 后端给出的中文说明；原始表达式只在 raw 里 */
export type Crit = { head: string; items: string[]; text: string }
export type OntoView = {
  id: string; label: string; type: string; summary: string | null; criterion: Crit | null
  params: { key: string; label: string; value: string; range: string | null; note: string | null }[]
  facts: { label: string; value: string }[]; roles: { label: string; signals: string[] }[]
  raw: { label: string; text: string }[]; other: { label: string; value: string }[]; steps: string[]
}
export type Obj = { id: string; type: string; name: string; attrs: Record<string, any>; status?: string; view: OntoView }
export type LimitRow = { id: string; name: string; interlock: boolean; limit_text: string; limit_by_furnace: Record<string, number> | null; unit: string
  delay_s: number | null; yellow: number | null; red: number | null; action: string; input: string; sources: { id: string; label: string; quote: string | null }[] }
export type Chain = {
  knowledge: { id: string; label: string; type: string }[]; n_loops: number; n_signals: number
  loops: { kind: string; name: string; items: { id: string; furnace: string | null; read: boolean }[]; via: string[] }[]
  signals: { role: string; name: string; unit: string; items: string[] }[]
}

export type VersionInfo = {
  version: string
  created_ts: string
  status: string
  note: string
  diff: { added: string[]; removed: string[]; modified: string[]; relations_added: number; relations_removed: number }
}

export type ObjectDetail = {
  object: Omit<Obj, 'view'>
  category: string
  type_label: string
  version: string
  view: OntoView
  out: Edge[]
  in: Edge[]
  sfc?: {
    criteria: { id: string; expr: string; purpose: string; label: string; zh: Crit | null }[]
    rules: Obj[]; experiences: Obj[]; risks: Obj[]; judgements: Obj[]; ops: Obj[]
    constraints: (Omit<Obj, 'view'> & { row: LimitRow })[]
    always: LimitRow[]
    chain: Chain
    related_loops: { id: string; kind: string }[]
    related_signals: { id: string; role: string; unit: string }[]
  }
  used_by?: Brief[]
  loops?: Brief[]
  signals?: string[]
  constraints?: LimitRow[]
}

type LoopGroup = { kind: string; name: string; items: string[] }
export type Topology = {
  version: string
  systems: { id: string; label: string; supplies: string[]; signals: { id: string; label: string }[] }[]
  furnaces: { id: string; label: string; main: boolean; design_feed: number | null; loops: LoopGroup[]; n_signals: number; own_signals: number; interlocks: string[]
    hearths: { id: string; short: string; downstream: string | null; coils: { id: string; label: string }[]; burners: string[]
      valves: { id: string; label: string }[]; loops: LoopGroup[]; n_signals: number }[] }[]
}
export type Graph = { nodes: Brief[]; edges: { source: string; target: string; rel: string }[] }

export type TypeInfo = { category: string; label: string; attrs: string[]; count: number }

const get = <T,>(url: string) => request<T>(url)

const q = (v?: string) => (v ? `version=${encodeURIComponent(v)}` : '')

export const api = {
  versions: () => get<{ current: string | null; versions: VersionInfo[] }>('/api/ontology/versions'),
  types: (v?: string) =>
    get<{ types: Record<string, TypeInfo>; relations: Record<string, { label: string }> }>(`/api/ontology/types?${q(v)}`),
  graph: (v?: string) => get<{ version: string } & Graph>(`/api/ontology/graph?${q(v)}`),
  topology: (v?: string) => get<Topology>(`/api/ontology/topology?${q(v)}`),
  sfc: (v?: string) => get<{ version: string; sequence: (Brief & { attrs: any })[] }>(`/api/ontology/sfc?${q(v)}`),
  object: (id: string, v?: string) => get<ObjectDetail>(`/api/ontology/object/${encodeURIComponent(id)}?${q(v)}`),
}

// ------------------------------------------------------------------ 策略与机制（只读）
export type MechMark = 'assumed' | 'calibrate' | null
export type MechTable = { id: string; module: 'segment' | 'distill' | 'online'; title: string; note: string | null; file: string
  rows: { path: string; label: string; value: unknown; text: string; mark: MechMark; unused: boolean }[] }
/** items 为空表示这个判据的写法无法自动译成中文，到本体浏览看原文 */
export type MechCrit = { id: string; expr: string; head: string; items: string[] }
export type Mechanisms = {
  version: string
  segmentation: {
    steps: { id: string; code: string; loop: boolean; range: { load_min: number; load_max: number } | null; field: boolean; leading: string[]
      criteria: { purpose: 'exit' | 'done' | 'done_manual' | 'done_inferred'; expr: string; text: string | null }[]; permit: { auto: string[]; manual: string[] } | null }[]
    steady: MechCrit | null; abort: MechCrit | null
    symbols: { loop: string; direction: string; symbol: string; text: string; in_block: string[] | null }[]
  }
  tables: MechTable[]
  rules: { id: string; code: string; text: string; loop: boolean; applies_when: string | null; applies_text: string | null }[]
  constraints: { total: number; interlock: number; cross: number; procedure: number
    items: { id: string; name: string; interlock: boolean; cross: boolean; op: string; limit: number | [number, number]; limit_by_furnace: Record<string, number> | null
      yellow: number | null; red: number | null; delay_s: number | null; unit: string; action: string; codes: string[] }[] }
  judgements: { name: string; advice: string; practices: string[]; basis: string }[]
  option_max: number
  assumed: { what: string; text: string | null; file: string; mark: MechMark }[]
}
export const meta = { mechanisms: () => get<Mechanisms>('/api/meta/mechanisms') }

// ------------------------------------------------------------------ offline
export type SegBrief = { kind: string; code: string; s: number; e: number }
export type BatchRow = {
  id: string; furnace: string; start_ts: string; result: string; trip_cause: string | null
  hv: number; hv_level: string; strategy: string | null; total_min: number | null; rounds: number | null
  cot_min: number | null; feed_p_margin_min: number | null; annotated: number; annotatable: number
  segments: SegBrief[]; strategies: { code: string; firsts: Record<string, number> }[]
  conditions: Record<string, string>; prescreen: Prescreen | null; review: Review | null
}
/** 批次用途初筛（系统意见）与专家确定（概要设计 v0.3 §3.2.3） */
export type Prescreen = { suggest: string; reason: string; outcome: string[]; process: string[]; group: Record<string, string>; group_median_min: number | null; issue_round?: string | null }
export type Review = { batch_id: string; usage: string; reason: string; reviewer: string; ts: string; prescreen?: Prescreen | null }
/** 总览页各列链接到的本体对象 */
export type OverviewLinks = {
  steps: Record<string, string>; refs: Record<string, { id: string; type: string; name: string; skeleton: string[] }[]>
  interlocks: Record<string, string>; hv_level: string | null; minimum: Record<string, { group?: string; constraint?: string }>
}
export const STRATEGY_TEXT: Record<string, string> = { feed_first: '先提量', fuel_first: '先提燃料' }
export const USAGE_TEXT: Record<string, string> = { reference: '参考批次', abnormal: '异常批次', excluded: '排除', pending: '待确定' }
export type Segment = {
  id: number; batch_id: string; kind: string; code: string; parent: string | null; start_ts: string
  end_ts: string | null; auto_or_manual: string; instance_of: string; onto_version: string; name: string
  label: string | null
}
export type TrendSeries = { name: string; hearth: string; dashed?: boolean; constraint?: string; data: (number | null)[] }
export type Trend = { t0: string; step_s: number; n: number; groups: { name: string; unit: string; bands?: number[]; series: TrendSeries[] }[] }
export type LogRow = {
  id: number; ts: string; tag: string; action: string; old: number | null; new: number | null; actor: string
  source: string; note: string | null; symbol: string | null; loop: string | null; relevant: boolean; label: string | null
  /** 系统建议的标签，未入库；人工点过的在 label */
  suggest: string | null
}
export type Alarm = { id: number; ts_on: string; ts_off: string | null; tag: string; type: string; limit_value: number; value: number }
export type RoundFeat = {
  batch: string; round: string; block: string; no: number; segment_id: number; start_ts: string; end_ts: string
  skeleton: string[]; skeleton_text: string; feed_step: number; fuel_delta: number; fuel_ratio: number | null
  fuel_delay_s: number | null; wait_min: number | null; settle_min: number; cot_drop_max: number | null
  fg_margin_min: number | null; hv: number; hv_level: string; result: string; label: string | null; n_ops: number
}

const send = <T,>(method: string, url: string, body?: unknown) => request<T>(url, method, body)

export const offline = {
  batches: () => get<BatchRow[]>('/api/batches'),
  overviewLinks: () => get<OverviewLinks>('/api/display/overview-links'),
  batch: (id: string) => get<{ batch: any; segments: Segment[]; log_window: { pre_min: number; post_min: number } }>(`/api/batches/${id}`),
  trend: (id: string) => get<Trend>(`/api/batches/${id}/trend`),
  logs: (id: string, p: { segment_id?: number; start?: string; end?: string; pre_min?: number; post_min?: number }) => {
    const qs = new URLSearchParams(Object.entries(p).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)]))
    return get<{ window: (string | null)[]; related: { loops: string[]; signals: string[] }; logs: LogRow[]; alarms: Alarm[] }>(
      `/api/batches/${id}/logs?${qs}`)
  },
  annotate: (a: { op_log_id?: number; segment_id?: number; label: string | null; note?: string }) => send('POST', '/api/annotations', a),
  preset: (id: string) => send<{ labeled: number }>('POST', `/api/batches/${id}/annotations/preset`),
  editSegment: (sid: number, start_ts: string, end_ts: string) => send<{ id: number }>('PUT', `/api/segments/${sid}`, { start_ts, end_ts }),
  revertSegment: (sid: number) => send('DELETE', `/api/segments/${sid}/manual`),
  review: (id: string, usage: string, reason: string) => send<Review>('POST', `/api/batches/${id}/review`, { usage, reason }),
  acceptPrescreen: () => send<Record<string, number>>('POST', '/api/batches/review/accept-prescreen'),
  compare: (block: string, batches: string[]) =>
    get<{ block: string; series_meta: { key: string; name: string; unit: string; relative?: boolean }[]
      series: Record<string, { batch: string; round: string; points: [number, number][] }[]>
      rounds: RoundFeat[]; skeletons: { skeleton: string; count: number; rounds: string[] }[] }>(
      `/api/compare?block=${block}&batches=${batches.join(',')}`),
}

// -------------------------------------------------------------- experiences
export type Stat = { median: number; p25: number; p75: number; n?: number; unit?: string
  /** 专家确认过的数值：expert 为真，stat 保留原来的统计值 */
  expert?: boolean; by?: string | null; stat?: { median: number; p25: number; p75: number } }
export type ExpItem = {
  id: string; type: 'Experience' | 'RiskPattern' | 'StateJudgement' | 'Case' | 'OpExperience'; name: string; status: string
  /** 当前情况的条件组；手写表达式还原不了时为 null */
  situation?: Situation | null; situation_text?: string; auxiliary?: Situation | null
  /** 与已确认 / 已发布经验的包含关系：narrower 表示本条更具体 */
  related?: { id: string; narrower: boolean; level: string | null; batches: number; same_practice: boolean; extra: string }[]
  /** 作用范围：阶段级 / 单轮级 / 事件级 */
  op_scope?: string
  attrs: {
    bind_to: string; level?: string | null; level_suggested?: string; acts_on?: string[]; conditions?: string; hv_level?: string; pooled?: boolean
    scope?: Record<string, Record<string, number>>; sources?: string[]
    skeleton?: string[]; params?: Record<string, Stat>; effect?: Record<string, number | null>
    op_scope?: string; stages?: string[]; symbol?: string; trigger_state?: string; found?: unknown
    where?: { stages: Record<string, number>; in_round: number; between: number | null; round_no: RangeStat | null; load: RangeStat | null; into_s: RangeStat | null; after_main_s: RangeStat | null }
    evidence: { batch: string; rounds: number[]; at?: { code: string; ts: string }[] }[]; text?: string; trigger?: string; message?: string
    observed?: Record<string, any>; extracted_from?: string; origin?: string; chosen?: { side: string; by: string }; split_from?: string; split_why?: string; edited?: boolean; confirmed_by?: string
    cases?: string[]; distilled_by?: string; advice?: string; kind?: string; holdout?: { false: number; n: number } | null
    bound?: { value: number; unit: string; source: string; by?: string | null; stat: RangeStat & { batches: number } }
  }
}
export type RangeStat = { min: number; p25: number; median: number; p75: number; max: number; n: number; unit?: string | null; label?: string }
export type Response = { stats: Record<string, RangeStat>; cot_dir: Record<string, number>; n: number }
export type OpResult = { rounds: number; steady: number; next_round: number; cot_low: number; abnormal: number }
export type CardRow = { label: string; text: string }
export type OpCompare = { var: string; label: string; unit: string | null; use: string; side: string; auc: number; batches: number; batches_ok: number; did: RangeStat; not: RangeStat; ok: boolean }
/** 提取设置：判定量代码的清单。cells 为一个变量在各变化场景下的代码 */
export type SetupValue = { layer: string[]; differ: string[]; event: string[]; ops_off: string[]; swing_s: number }
export type SetupRow = { id: string; label: string; unit?: string | null; layer?: string; cells: Record<string, string> }
export type SetupView = {
  forms: { id: string; name: string; how: string }[]; cats: SetupRow[]; signals: SetupRow[]; watch: SetupRow[]; acted: string[]; position: string[]; guard: string[]; unrecorded: string[]
  layer_min_batches: number; swing_range: [number, number]; ops: { id: string; label: string; loop: string; times: number; batches: number; locked: boolean }[]
  other: { times: number; names: string[]; kinds: number }; value: SetupValue; defaults: SetupValue; changed: boolean; by?: string; at?: string
}
export type OpScopes = { scopes: string[]; unrecorded: string[]; groups: { id: string; name: string; note: string; variables: { id: string; label: string }[] }[]
  rows: { key: string; symbol: string; name: string; stages: string[]; scope: string; suggest: string; scope_by: string | null; leading: boolean; near: boolean; why: string; times: number
    batches: number; of_batches: number; per_batch: RangeStat; state: string | null; item: string | null }[] }
/** 证据评估：条件分类、可信程度、冲突、待专家确认的问题 */
export type Assess = { card?: CardRow[]; moved_out?: string[]
  op?: { compare: OpCompare[]; stale: boolean; fit: { did_ok: number; did: number; not_hit: number; not: number; by_batch: Record<string, number[]> } | null }
  batches: number; rounds: number; credibility: string; why: string[]; open: number; diffs?: Diff[]
  necessary: { q: string; text: string; basis: string; ok: boolean }[]
  auxiliary: { key: string; label: string; seen: Record<string, number> }[]
  conflicts: { id: string; text: string }[]; ranges: Record<string, RangeStat>; response: Response; result: OpResult | null
  questions: { key: string; text: string; answer: { text: string; by: string; ts: string } | null }[] }
/** 做法差异：同一阶段、同样热值下各批次做法不同，比较操作开始之前的工况 */
export type Diff = { kind: 'amount' | 'order'; title: string; unit: string; param: string; verdict: 'stable' | 'maybe' | 'none' | 'few'; text: string; suggest: string[] | null; n_vars: number
  groups: { name: string; batches: { id: string; rounds: number; value: number | null }[]; params: Record<string, Stat> }[]
  compare: { var: string; label: string; unit: string | null; strength: number; chance: number; a: string; b: string }[] }
export type DiffRead = { reading: string; reasons: string[]; questions: string[]; unknown: string[]; model: string }
/** 阶段综合分析：程序统计的四份底稿，AI 诊断可选 */
export type BriefBatch = { id: string; usage: 'reference' | 'abnormal'; state: Record<string, number | string | null>; hv_level: string; rounds: number; order: string; mixed: boolean
  amount: number | null; amount_max: number; fuel_delay_s: number | null; cot_drop_max: number | null; settle_min: number | null; rework: number; over: number; under: number; trip: boolean; problem: boolean; items: string[] }
export type Standard = { good: number; bad: number; weight: number }
export type Metric = { id: string; label: string; what: string; unit: string }
export type EffectStandards = { metrics: Metric[]; blocks: string[]; ranges: Record<string, Record<string, [number, number] | null>>; value: Record<string, Record<string, Standard>>; by?: string; at?: string }
export type EffectPractice = {
  name: string; amount: string; batches: string[]; items: string[]; state: 'ok' | 'plain' | 'lack' | 'few' | 'broke'; mark?: 'best' | 'near'; total: number | null
  broke: { batch: string; why: string[] }[]; values: Record<string, number | null>; spread: Record<string, [number, number] | null>; scores: Record<string, number>
}
export type EffectView = {
  block: string; metrics: Metric[]; standard: Record<string, Standard>; floor: { name: string; value: number } | null; min_batches: number
  groups: { hv: string; verdict: 'plain' | 'few' | 'near' | 'best'; text: string; practices: EffectPractice[] }[]
}
export type StageDrafts = { block: string; name: string; amount: { param: string; unit: string; name: string }
  items: { id: string; type: ExpItem['type']; status: string; level: string | null; level_set: boolean; credibility: string | null; batches: number }[]
  overlaps: { rows: { items: string[]; type: string; relation: string; kind: string; rounds: number | null; text: string }[]; apart: string[][]; compared: number }
  batches: BriefBatch[]; vars: { id: string; label: string; unit: string | null }[]
  factors: { kind: string; title: string; verdict: string; text: string; groups: { name: string; batches: string[] }[]
    rows: { var: string; label: string; unit: string | null; strength: number; chance: number; a: string; b: string; flag: string; used: boolean }[] }[]
  gaps: { dims: { label: string; values: { value: string; batches: number; short: boolean }[] }[]; same: string[]; lost: string[]; ranges: { label: string; unit: string | null; min: number; max: number }[]
    unrecorded: string[]; min_batches: number; questions: { text: string; items: string[] }[] }
  ai: DistillSummary['ai']; diagnosis: Diagnosis | null }
export type Diagnosis = { overall: string; overlaps: { items: string[]; advice: string; name: string; keep: string | null; reason: string; warn: string | null }[]
  causes: { type: string; name: string; text: string; tests: { var: string; title: string; flag: string; strength: number; chance: number }[]; warn: string | null }[]
  levels: { item: string; level: string; reason: string }[]; checks: string[]; unknown: string[]; dropped: number; model: string; ts: string; stale: boolean }
export type CaseSupport = { batches: number; need: number; ok: boolean; others: number; list: { batch: string; no: number; feed_step: number; own: boolean }[] }
export type CaseRecord = { initial: Record<string, number | string | null>; ops: { at_s: number; tag: string; action: string; old: number; new: number }[]
  measured: Record<string, number | null>; response: Response; result: OpResult; cot_min: number | null; support: CaseSupport; induced: string[] }
export type Scene = { id: string; cat: string; name: string; definition: string; basis: string; when: string | null; pending: string[]
  batches: number; rounds: number; problem_rounds: number; by_batch: Record<string, number>; state: string
  items: { id: string; type: ExpItem['type']; status: string; n: number; of: number; credibility?: string | null }[] }
export type Scenes = { note?: string; categories: { id: string; name: string; note: string }[]; scenes: Scene[]; dims: string[]
  combos: { values: string[]; batches: number; rounds: number }[]; ranges: Record<string, RangeStat>; pending: string[]
  questions: { text: string; items: string[] }[]; fields: { group: string; items: string }[]; sources: { name: string; note: string }[]
  credibility: Record<string, { batches: number; rounds: number }>; min_batches: number; min_rounds: number; counts: Record<string, number> }
/** 当前情况：条件组（与 / 或，可嵌套）。只在页面与接口间使用，保存时转成本体表达式 */
export type SitLeaf = { q: string; op: 'gt' | 'ge' | 'lt' | 'le' | 'between' | 'eq' | 'ne'
  value: number | string | null | (number | null)[] | { limit: string; offset: number }; scope?: 'both' | 'any'; hold_s?: number
  window_s?: number | null }                  // 统计时长（秒），只有波动类的量有
export type SitGroup = { join: 'and' | 'or'; items: (SitGroup | SitLeaf)[] }
export type Situation = SitGroup
export type SitQuantity = { id: string; group: string; label: string; unit: string | null; per: string | null; values: string[] | null
  note: string | null; risk: boolean; hold: boolean; limits: Record<string, number>; window_s: number | null }   // window_s：默认统计时长
export type SitValues = Record<string, { values: (number | string | null)[] | null; ref: [number, number] | null }>
export type SitHit = { batch: string; no: number; hit: boolean; short: boolean }   // short：波动的统计时长内数据不全
export type SitTrial = { text: string; reference: SitHit[]; problem: SitHit[]
  self: { hit: boolean; leaves: { ok: boolean; values: (number | string | null)[] }[] } | null }
export const situation = {
  catalog: () => get<{ quantities: SitQuantity[]; max_hold_s: number; max_depth: number; window_range: [number, number] }>('/api/situation/catalog'),
  values: (block: string, seg?: number, window?: number) => get<SitValues>(`/api/situation/values?block=${block}${seg ? `&segment_id=${seg}` : ''}${window ? `&window_s=${window}` : ''}`),
  trial: (b: { block: string; situation?: Situation | null; expr?: string; segment_id?: number; risk?: boolean }) => send<SitTrial>('POST', '/api/situation/trial', b),
}
/** 单轮提取：事实、总结、结构化规则 */
export type DistillRule = { kind: 'experience' | 'risk'; situation: Situation | null; skeleton?: string[]
  params?: Record<string, number | null>; feed_limit?: number | null }
export type DistillFacts = { batch: string; round: string; kind: 'experience' | 'risk'; blocked: string | null; need_reference: boolean; others?: string[]; feed: boolean; measured: Record<string, number>
  units: Record<string, string>; feed_up: number; feed_limit: number | null; n_ops: number; n_used: number; n_unlabeled: number
  peers: { rounds: number; batches: number; params: Record<string, Stat | null> } }
export type DistillSummary = { facts: DistillFacts; rule: DistillRule; text: string | null; errors: string[]; warnings: string[]; ai: { enabled: boolean; model?: string; host?: string; share_stats?: boolean; share_stage?: boolean } }
/** 文字总由规则写出；条件没填完时 text 为 null */
export type DistillResult = { rule: DistillRule; errors: string[]; warnings: string[]; text: string | null }
/** AI 从改过的文字解析出的规则，确认后才采用 */
export type DistillReview = DistillResult & { changes: { label: string; old: string | null; new: string | null }[]; missing: string[] }
export const distill = {
  facts: (sid: number) => get<DistillFacts>(`/api/segments/${sid}/distill/facts`),
  summary: (sid: number) => send<DistillSummary>('POST', `/api/segments/${sid}/distill/summary`),
  review: (sid: number, text: string, rule: DistillRule) => send<DistillReview>('POST', `/api/segments/${sid}/distill/rule`, { text, rule }),
  check: (sid: number, rule: DistillRule) => send<DistillResult>('POST', `/api/segments/${sid}/distill/check`, { rule }),
  save: (sid: number, rule: DistillRule) => send<ExpItem & { support: CaseSupport | null }>('POST', `/api/segments/${sid}/distill/save`, { rule }),
}
/** AI 设置：密钥只提交不回显；key 为 null 沿用已保存的，空串清除 */
export type AiSettings = { enabled: boolean; base_url: string; model: string; timeout_s: number; share_stats: boolean; share_stage: boolean; key_state: 'saved' | 'env' | 'unreadable' | 'none'; api_key_env: string }
export type AiInput = Pick<AiSettings, 'enabled' | 'base_url' | 'model' | 'timeout_s' | 'share_stats' | 'share_stage'> & { key: string | null }
export const ai = {
  get: () => get<AiSettings>('/api/admin/ai'),
  save: (d: AiInput) => send<AiSettings & { ai: DistillSummary['ai'] }>('POST', '/api/admin/ai', d),
  test: (d: AiInput) => send<{ ok: boolean; message: string }>('POST', '/api/admin/ai/test', d),
}
export type BlockAdvice = { param: string; candidate: Stat & { mae: number } | null; current: Stat & { mae: number } | null
  sources_candidate: Record<string, number>; sources_current: Record<string, number> }
export type Report = {
  ts: string; base_version: string | null; to_publish: string[]; to_withdraw: string[]; experiences_in_candidate: string[]
  boundary: { mean_dev_s: number; limit_s: number; rounds_match: boolean
    batches: { batch: string; mean_dev_s: number; max_dev_s: number; worst: string; manual: number; changed_vs_stored: number; aborted: boolean
      rounds_rec: number; rounds_truth: number }[] }
  advice: { ops?: { id: string; name: string; scope: string; trigger: string; ops: number; batches: number; covered: number | null; episodes: number | null; alone: { batch: string; stage: string; ts: string; s: number }[] | null }[]
    blocks: Record<string, BlockAdvice>; risk_hits: { batch: string; round: string; kind: string; feed_up: number; hit: string[] }[]
    judgements?: { id: string; name: string; advice: string; holdout: { false: number; n: number } | null; reference: { batch: string; round: string; at_s: number }[]; n_reference: number
      problem: { batch: string; round: string; at_s: number }[]; n_problem: number }[] }
  elapsed_s: number; passed: boolean; can_publish: boolean; published?: string | null; reason?: string
}

export const exp = {
  list: () => get<{ items: ExpItem[]; current_version: string | null; last_report: Report | null; n_reference: number; levels: string[]; ai: DistillSummary['ai'] }>('/api/experiences'),
  extract: () => send<{ created: string[]; kept: string[] }>('POST', '/api/experiences/extract'),
  edit: (id: string, changes: Record<string, any>) => send<ExpItem>('PUT', `/api/experiences/${id}`, changes),
  assess: () => get<Record<string, Assess>>('/api/experiences/assess'),
  ops: () => get<OpScopes>('/api/experiences/ops'),
  setup: () => get<SetupView>('/api/extract-setup'),
  saveSetup: (v: SetupValue) => send<SetupView>('PUT', '/api/extract-setup', v),
  resetSetup: () => send<SetupView>('DELETE', '/api/extract-setup'),
  setScope: (key: string, scope: string | null) => send('PUT', `/api/experiences/ops/${encodeURIComponent(key)}`, { scope }),
  caseOf: (id: string) => get<CaseRecord>(`/api/experiences/${id}/case`),
  induce: (id: string) => send<ExpItem>('POST', `/api/experiences/${id}/induce`),
  answer: (id: string, key: string, text: string) => send('POST', `/api/experiences/${id}/answer`, { key, text }),
  choose: (id: string, group: number) => send<ExpItem>('POST', `/api/experiences/${id}/differ/choose`, { group }),
  split: (id: string, kind: string) => send<{ created: string[] }>('POST', `/api/experiences/${id}/differ/${kind}/split`),
  explain: (id: string, kind: string) => send<DiffRead>('POST', `/api/experiences/${id}/differ/${kind}/explain`),
  standards: () => get<EffectStandards>('/api/effect-standards'),
  saveStandards: (value: Record<string, Record<string, Record<string, number | null>>>) => send<EffectStandards>('PUT', '/api/effect-standards', { value }),
  effect: (block: string) => get<EffectView>(`/api/stages/${block}/effect`),
  brief: (block: string) => get<StageDrafts>(`/api/stages/${block}/brief`),
  diagnose: (block: string) => send<Diagnosis>('POST', `/api/stages/${block}/diagnose`),
  scenes: () => get<Scenes>('/api/scenes'),
  status: (id: string, status: string, level?: string) => send('POST', `/api/experiences/${id}/status`, { status, level }),
  validate: () => send<Report>('POST', '/api/experiences/validate'),
  publish: () => send<Report>('POST', '/api/experiences/publish'),
}

// ------------------------------------------------------------------- online
export type NavAction = {
  t_s: number; hearth: string; loop: string; tags: string[]; symbol: string; role: string
  from: number; to: number; delta: number; note?: string
}
export type Violation = { id: string; name: string; group: string; value: number; bound: number; margin: number; t_s: number; level: string; kind: string; interlock?: string | null }
export type Prediction = { t: number[]; header: number[]; settle_s: number | null; hearths: Record<string, { cot: number[]; fg_p: number[]; feed_p: number[]; feed_pv: number[] }>
  band?: { hearths: Record<string, Record<string, [number[], number[]]>>; header: [number[], number[]] } }
export type Suggestion = {
  id: number; step: string; kind: 'loop' | 'step'; round_no: number | null; status: string; t: number; ts: string
  generated_by: { id: string; type: string; kind: string; version: string; name: string; text?: string; batches?: number | null; params?: Record<string, any>; ranges?: Record<string, number[]> } | null
  actions: NavAction[]; feed_step?: number; wait_min?: number; text?: string; hint?: string; confirm?: { id: string; text: string } | null
  risk_hits: { id: string; message: string; trigger: string }[]; checked_by: string[]
  prediction: Prediction | null; violations: Violation[]; settle_s?: number | null
  alternative: { note: string; actions: NavAction[]; feed_step: number; prediction: Prediction; violations: Violation[]; settle_s: number | null } | null
  context?: Record<string, any>; reject_reason?: string
  /** 预测置信度（v0.3 §3.3.4）：low 时不显示预测 */
  confidence?: { level: 'ok' | 'low'; reasons?: string[]; text?: string; ci?: Record<string, number> }
  /** 可选做法：最多一条，一句话说明差异 */
  option?: { id: string; level: string; batches: number | null; text: string; full_text?: string } | null
  practice?: { symbol: string | null; kept: boolean }
  /** 多条已发布经验同时适用时的择优说明；只有一条时为空 */
  selection?: { n: number; by: 'practice' | 'level' | 'specific' | 'match' | 'batches' | 'id'; next: string; text: string; note?: string | null } | null   // note：条件更具体但样本少时的提醒
  /** 覆盖情况（v0.3 §3.3.5、表 3-6）：uncovered = 无规则 / 经验覆盖（只给参照案例）；conflict = 规则冲突 */
  coverage?: { status: 'ok' | 'uncovered' | 'conflict'; text?: string; rules?: { id: string; applies: string | null }[] }
  cases?: RefCase[]
  feed_groups?: FeedGroup[]
}
export type FeedGroup = { hearth: string; coil: number; tag: string; t_s: number; now: number | null; share: number; target: number; delta: number }
export type RefCase = {
  batch: string; round: string; block: string; no: number; segment_id: number; start_ts: string; similarity: number
  state: { load: number; hv: number; hv_level: string; cot: number; fg_p: number; feed_p: number; [k: string]: any }
  did: { skeleton: string; feed_step: number | null; fuel_delta: number | null; fuel_delay_s: number | null }
  response: { cot_drop_max: number | null; cot_min: number | null; settle_min: number | null; post_cot: number[] }
  distance: { cond: number; trend: number; load: number }
}
export type DataQuality = {
  bad: { tag: string; kind: string; name: string }[]
  degraded: { id: string; text: string; tags: string[]; current: boolean; manual: boolean }[]
  paused: string[]; injected: Record<string, string>
}
export type CondItem = { name: string; value: any; key?: string; tag?: string; source: string }
export type CheckItem = { id: string; text: string; ok: boolean; ready?: boolean; wait_s?: number; expr?: string }
export type PostStatus = { auto: CheckItem[]; manual: CheckItem[]; elapsed_s: number; active: boolean; all_ok: boolean }
export type ConstraintRow = {
  id: string; name: string; group: string; scope: string; value: number; limit: number | number[]; op: string
  margin: number | null; level: string; n_beyond: number; n_inputs: number; eta_s: number | null; consequence: string | null
  interlock: string | null; interlock_name: string | null; applies_to: string[]; kind: string; yellow: number | null; red: number | null; bar_scale: number
  input: string; unit: string | null
  delay_s?: number; delay_elapsed?: number | null; n_bad?: number; degraded?: boolean; all_bad?: boolean; limit_note?: string | null
}
export type NavEvent = { t: number; ts: string; kind: string; [k: string]: any }
export type SfcItem = { code: string; name: string; type: string; status: string; start: number | null; end: number | null; note: string; rounds: { code: string; start: number; end: number | null }[] }
export type Deviation = {
  rows: { symbol: string; hearth: string; suggested: number | null; actual: number | null; diff: number | null; status: string }[]
  order_suggested: string[]; order_actual: string[]; order_ok: boolean; missing: string[]; extra: string[]
}
export type Snapshot = {
  id: number; scenario: string; scenario_name: string; onto_version: string; t: number; ts: string; speed: number; paused: boolean
  stage: string | null; round_no: number; round: string | null; steady: { ok: boolean; elapsed: number; required: number }
  sfc: SfcItem[]; permit: { auto: { id: string; text: string; ok: boolean }[]; manual: { id: string; text: string; ok: boolean }[]; all_ok: boolean; entered: boolean } | null
  suggestion: Suggestion | null; constraints: ConstraintRow[]; events: NavEvent[]; n_events: number
  trend: Record<string, number | null>[]; values: Record<string, number>
  autopilot: { on: boolean; delay_s: number; scale: number; confirm_field: boolean }
  lit: Record<string, number>; burners: number; finished: boolean; result: string | null; summary: any
  last_done: { id: number; step: string; round: string; round_no: number; deviation: Deviation; generated_by: any; feed_step: number } | null
  confirm_pending: { id: string; text: string } | null
  recent_ops: { t: number; ts: string; tag: string; old: number; new: number; symbol: string | null; role: string; round: string | null; note: string }[]
  status: { kind: string; text: string }
  furnace: string; other_furnace: string | null; conditions: CondItem[]
  profile?: { name: string; time_scale: number; text: string }
  post: PostStatus | null; post_active: boolean; pred_checks: { round: string; cot_err: number; t: number }[]
  data_quality?: DataQuality
  op_hints?: { id: string; name: string; scope: string; action: string; condition: string; now: string | null; done: number; usual: string | null; batches: number | null; of_batches: number | null; source: string; since: number }[]
  hints?: { id: string; name: string; advice: string; text: string; value: number; bound: number; unit: string; source: string; batches: number; since: number }[]
  first_out?: { code: number; constraint: string | null; name: string; interlock: string | null; interlock_name: string | null } | null
  full?: boolean; error?: string
}
export type DcsTag = {
  tag: string; name: string; role: string | null; hearth: string | null; coil: number | null; kind: string; kind_name: string
  loop: string | null; value: number; pv: string | null; unit: string | null; options: [number, string][] | null; step: number
}
export type OnlineConfig = {
  scenarios: { id: string; name: string; hv: number; header_base?: number; disturbance?: any }[]
  speeds: number[]; reject_reasons: string[]; autopilot: { delay_s: number; scale: number; confirm_field: boolean }
  symbol_text: Record<string, string>; furnaces: { id: string; name: string }[]
  profiles: { name: string; time_scale: number; text: string; default: boolean }[]
}

const S = (id: number) => `/api/online/sessions/${id}`
export const online = {
  config: () => get<OnlineConfig>('/api/online/config'),
  sessions: () => get<any[]>('/api/online/sessions'),
  create: (b: { scenario: string; speed: number; autopilot: boolean; furnace?: string; profile?: string }) => send<{ id: number; onto_version: string }>('POST', '/api/online/sessions', b),
  state: (id: number) => get<Snapshot>(S(id)),
  record: (id: number) => get<{ session: any; suggestions: any[]; events: any[] }>(`${S(id)}/record`),
  control: (id: number, action: string, speed?: number) => send('POST', `${S(id)}/control`, { action, speed }),
  permit: (id: number, item: string, checked: boolean) => send('POST', `${S(id)}/permit`, { item, checked }),
  postCheck: (id: number, item: string, checked: boolean) => send('POST', `${S(id)}/post_check`, { item, checked }),
  degradedConfirm: (id: number, item: string) => send('POST', `${S(id)}/degraded_confirm`, { item, checked: true }),
  measurements: (id: number) => get<{ tag: string; name: string; redundant: boolean }[]>(`/api/dcs/${id}/measurements`),
  inject: (id: number, tag: string, kind: string | null) => send('POST', `/api/dcs/${id}/inject`, { tag, kind }),
  enterMain: (id: number) => send('POST', `${S(id)}/enter_main`),
  confirmField: (id: number) => send('POST', `${S(id)}/confirm_field`),
  ack: (id: number, sid: number) => send('POST', `${S(id)}/suggestions/${sid}/ack`),
  reject: (id: number, sid: number, reason: string) => send('POST', `${S(id)}/suggestions/${sid}/reject`, { reason }),
  trace: (id: number, sid: number) => get<any>(`${S(id)}/suggestions/${sid}/trace`),
  autopilot: (id: number, b: { on: boolean; delay_s?: number; scale?: number; confirm_field?: boolean }) => send('POST', `${S(id)}/autopilot`, b),
  dcsTags: (id: number) => get<DcsTag[]>(`/api/dcs/${id}/tags`),
  dcsWrite: (id: number, tag: string, value: number) => send('POST', `/api/dcs/${id}/write`, { tag, value }),
  dcsLight: (id: number, hearth: string) => send<{ ok: boolean }>('POST', `/api/dcs/${id}/light`, { hearth }),
}
