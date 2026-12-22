// 统一的图表颜色（数据可视化参考调色板，固定顺序，不循环）
export const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
export const HEARTH_COLOR: Record<string, string> = { A: SERIES[0], B: SERIES[1], '': '#5d6470' }
export const TEXT2 = '#5d6470'
export const GRID = '#eef0f3'
// 步骤色带：步用中性灰，循环块用浅青色，轮交替深浅
export const bandColor = (kind: string, i = 0) =>
  kind === 'loop' ? 'rgba(0,184,148,0.10)' : kind === 'round' ? (i % 2 ? 'rgba(0,184,148,0.30)' : 'rgba(0,184,148,0.18)') : 'rgba(93,100,112,0.10)'
export const RESULT_LABEL: Record<string, string> = { normal: '正常', abnormal: '异常', trip: '停车' }
export const fmtTime = (ts: string) => ts.slice(11, 19)
export const minutes = (a: string, b: string) => (Date.parse(b.replace(' ', 'T')) - Date.parse(a.replace(' ', 'T'))) / 60000
