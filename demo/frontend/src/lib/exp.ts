import type { Assess, ExpItem } from '../api'
import { human, stepName } from './steps'

const digits = (s: string) => (s.match(/\d+/g) ?? []).join()
const FIRST: Record<string, string> = { FEED_UP: '先提量', FUEL_UP: '先加燃料', COT_UP: '升 COT' }

/** 适用条件里和步序重复的负荷范围不再写一遍 */
const brief = (i: ExpItem) => (i.situation_text ?? '').split(/、(?![^（]*）)/).filter((x) => !(x.startsWith('负荷') && digits(x) === digits(stepName(i.attrs.bind_to)))).join('、').replace(/^（([^（）]*)）$/, '$1').replace(/热值(\S+) 或 热值(\S+)/, '热值$1或$2')

/** 一条经验的一句话：什么情况，怎么做。列表和详情标题共用。 */
export function headline(i: ExpItem): string {
  const a = i.attrs
  if (i.type === 'Experience') {
    const p = a.params?.feed_step ?? a.params?.fuel_delta, first = a.skeleton?.[0] ?? ''
    return `${brief(i) || '不分工况'}：${FIRST[first] ?? first}${p?.median != null ? `，${a.params?.feed_step ? '每轮' : 'QIC 每轮调'} ${p.median} ${p.unit === 't/h/炉膛' ? 't/h' : p.unit}` : ''}`
  }
  if (i.type === 'StateJudgement') {
    const [order, what] = human(i.name).replace(new RegExp(`^${stepName(a.bind_to)} `), '').replace(/^[A-D] /, '').split('：')
    const b = a.bound && `${a.bound.value} ${a.bound.unit}`
    return `${order}：${what ?? ''}${b ? `（界限 ${b}）` : ''}，提示${a.advice ?? ''}`
  }
  if (i.type === 'RiskPattern') return `${i.situation_text?.replace(/^本次/, '') || human(i.name)}：提示风险`
  if (i.type === 'OpExperience') return `${i.name.replace(/（.*）$/, '')}：${i.situation_text === '待分析' ? '触发条件待分析' : `${i.situation_text}${i.situation_text?.endsWith('后') ? '' : ' 时'}提示核对`}`
  return human(i.name)
}
export const nBatches = (i: ExpItem, rate?: Assess) => rate?.batches ?? new Set(i.attrs.evidence.map((e) => e.batch)).size
