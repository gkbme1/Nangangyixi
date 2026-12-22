export type Brief = { id: string; name: string; type: string; category: string; status?: string | null }
export type Edge = { rel: string; rel_label: string } & Brief
export type Obj = { id: string; type: string; name: string; attrs: Record<string, any>; status?: string }

export type VersionInfo = {
  version: string
  created_ts: string
  status: string
  note: string
  diff: { added: string[]; removed: string[]; modified: string[]; relations_added: number; relations_removed: number }
}

export type ObjectDetail = {
  object: Obj
  category: string
  type_label: string
  version: string
  out: Edge[]
  in: Edge[]
  sfc?: {
    criteria: ({ id: string; expr: string; purpose: string } & Record<string, any>)[]
    rules: Obj[]
    experiences: Obj[]
    risks: Obj[]
    constraints: Obj[]
    related_loops: ({ id: string; kind: string } & Record<string, any>)[]
    related_signals: ({ id: string; role: string; unit: string } & Record<string, any>)[]
  }
  used_by?: Brief[]
  loops?: Brief[]
  signals?: string[]
}

export type TypeInfo = { category: string; label: string; attrs: string[]; count: number }

async function get<T>(url: string): Promise<T> {
  const r = await fetch(url)
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json()
}

const q = (v?: string) => (v ? `version=${encodeURIComponent(v)}` : '')

export const api = {
  versions: () => get<{ current: string | null; versions: VersionInfo[] }>('/api/ontology/versions'),
  types: (v?: string) =>
    get<{ types: Record<string, TypeInfo>; relations: Record<string, { label: string }> }>(`/api/ontology/types?${q(v)}`),
  graph: (types: string[], v?: string) =>
    get<{ version: string; nodes: Brief[]; edges: { source: string; target: string; rel: string }[] }>(
      `/api/ontology/graph?types=${encodeURIComponent(types.join(','))}&${q(v)}`,
    ),
  sfc: (v?: string) => get<{ version: string; sequence: (Brief & { attrs: any })[] }>(`/api/ontology/sfc?${q(v)}`),
  object: (id: string, v?: string) => get<ObjectDetail>(`/api/ontology/object/${encodeURIComponent(id)}?${q(v)}`),
}

// ------------------------------------------------------------------ offline
export type SegBrief = { kind: string; code: string; s: number; e: number }
export type BatchRow = {
  id: string; furnace: string; start_ts: string; result: string; trip_cause: string | null
  hv: number; hv_level: string; strategy: string | null; total_min: number | null; rounds: number | null
  cot_min: number | null; feed_p_margin_min: number | null; annotated: number; annotatable: number
  segments: SegBrief[]
}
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
}
export type Alarm = { id: number; ts_on: string; ts_off: string | null; tag: string; type: string; limit_value: number; value: number }
export type RoundFeat = {
  batch: string; round: string; block: string; no: number; segment_id: number; start_ts: string; end_ts: string
  skeleton: string[]; skeleton_text: string; feed_step: number; fuel_delta: number; fuel_ratio: number | null
  fuel_delay_s: number | null; wait_min: number; settle_min: number; cot_drop_max: number | null
  fg_margin_min: number | null; hv: number; hv_level: string; result: string; label: string | null; n_ops: number
}

async function send<T>(method: string, url: string, body?: any): Promise<T> {
  const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`)
  return r.json()
}

export const offline = {
  batches: () => get<BatchRow[]>('/api/batches'),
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
  compare: (block: string, batches: string[]) =>
    get<{ block: string; series_meta: { key: string; name: string; unit: string; relative?: boolean }[]
      series: Record<string, { batch: string; round: string; points: [number, number][] }[]>
      rounds: RoundFeat[]; skeletons: { skeleton: string; count: number; rounds: string[] }[] }>(
      `/api/compare?block=${block}&batches=${batches.join(',')}`),
}

// -------------------------------------------------------------- experiences
export type Stat = { median: number; p25: number; p75: number; n?: number; unit?: string }
export type ExpItem = {
  id: string; type: 'Experience' | 'RiskPattern'; name: string; status: string
  attrs: {
    bind_to: string; role?: string; acts_on?: string[]; conditions?: string; hv_level?: string; pooled?: boolean
    skeleton?: string[]; params?: Record<string, Stat>; effect?: Record<string, number | null>
    evidence: { batch: string; rounds: number[] }[]; text?: string; trigger?: string; message?: string
    observed?: Record<string, any>; extracted_from?: string; edited?: boolean; confirmed_by?: string
  }
}
export type BlockAdvice = { param: string; candidate: Stat & { mae: number } | null; current: Stat & { mae: number } | null
  sources_candidate: Record<string, number>; sources_current: Record<string, number> }
export type Report = {
  ts: string; base_version: string | null; to_publish: string[]; to_withdraw: string[]; experiences_in_candidate: string[]
  boundary: { mean_dev_s: number; limit_s: number; rounds_match: boolean
    batches: { batch: string; mean_dev_s: number; max_dev_s: number; worst: string; manual: number; changed_vs_stored: number; aborted: boolean
      rounds_rec: number; rounds_truth: number }[] }
  advice: { blocks: Record<string, BlockAdvice>; risk_hits: { batch: string; round: string; kind: string; feed_up: number; hit: string[] }[] }
  elapsed_s: number; passed: boolean; can_publish: boolean; published?: string | null; reason?: string
}

export const exp = {
  list: () => get<{ items: ExpItem[]; current_version: string | null; last_report: Report | null }>('/api/experiences'),
  extract: () => send<{ created: string[]; kept: string[] }>('POST', '/api/experiences/extract'),
  edit: (id: string, changes: Record<string, any>) => send<ExpItem>('PUT', `/api/experiences/${id}`, changes),
  status: (id: string, status: string) => send('POST', `/api/experiences/${id}/status`, { status }),
  validate: () => send<Report>('POST', '/api/experiences/validate'),
  publish: () => send<Report>('POST', '/api/experiences/publish'),
}
