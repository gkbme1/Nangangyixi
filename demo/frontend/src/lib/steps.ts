// 步序显示名：编号按规程“投料 21 项”，定义在 config/ui.yaml；内部 SFC 代码（A/B/C/D）不直接给用户看。
import { api } from './backend'

export interface StepName { no: string; name: string }
export interface Stage extends StepName { codes: string[]; color: string; note: string }

let stages: Stage[] = []
let codes: Record<string, StepName> = {}

export async function loadSteps() {
  const d = await api<{ stages: Stage[]; codes: Record<string, StepName> }>('/api/display/steps')
  stages = d.stages; codes = d.codes
}
export const getStages = () => stages
export const stageOf = (c: string) => stages.find((s) => s.codes.includes(c))
export const stepNo = (c: string) => codes[c]?.no ?? c
export const stepName = (c: string) => codes[c]?.name ?? c
/** “13–16 负荷 0–70%” */
export const stepLabel = (c: string) => (codes[c] ? `${codes[c].no} ${codes[c].name}` : c)
/** “A#3” → “负荷 0–70% 第 3 轮” */
export const roundLabel = (r: string) => { const [c, n] = r.split('#'); return n ? `${stepName(c)} 第 ${n} 轮` : stepLabel(c) }

/** 后端文案与已入库的经验文本里的循环块代码 → 显示名。只替换明确指循环块的写法，不动“炉膛 A”。 */
export function human(text: string | null | undefined): string {
  if (!text) return ''
  const many = (s: string) => s.split('/').map(stepName).join('、')
  return text
    .replace(/循环块 ?([A-D](?:\/[A-D])*)(?![A-Za-z0-9])/g, (_, s) => many(s))
    .replace(/块 ?([A-D])(?![A-Za-z0-9])/g, (_, c) => `“${stepName(c)}”`)
    .replace(/(?<![A-Za-z0-9-])([A-D]#\d+)/g, (_, r) => roundLabel(r))
    .replace(/(?<![A-Za-z0-9-])([A-D]) (跳出|退出)判定/g, (_, c, w) => `“${stepName(c)}”${w}判定`)
    .replace(/回到 ([A-D])(?![A-Za-z0-9])/g, (_, c) => `回到“${stepName(c)}”`)
    .replace(/由 ([A-D]) 负荷回退/g, (_, c) => `由“${stepName(c)}”负荷回退`)
    .replace(/^D 升 COT：/, '升 COT：')
    .replace(/^([A-D]) (热值|单轮|案例|先|升)/, (_, c, w) => `${stepName(c)} ${w}`)
}
