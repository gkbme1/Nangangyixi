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
