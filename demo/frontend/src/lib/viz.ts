// 统一的图表颜色（数据可视化参考调色板，固定顺序，不循环）
export const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
export const HEARTH_COLOR: Record<string, string> = { A: SERIES[0], B: SERIES[1], '': '#5d6470' }
export const TEXT2 = '#5d6470'
export const GRID = '#eef0f3'
// 步序颜色（config/ui.yaml 的 stages.color）：总览色条、详情底色与色带共用
export const STAGE_COLOR: Record<string, string> = { green: SERIES[2], blue: SERIES[0], purple: SERIES[6], orange: SERIES[1], gray: '#7d8594' }
export const alpha = (hex: string, a: number) => `rgba(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(',')},${a})`
/** 10px 字号下的大致文字宽度：汉字 10，其余 5.6 */
export const textW = (s: string) => [...s].reduce((n, c) => n + (c.charCodeAt(0) > 0x2e80 ? 10 : 5.6), 0)
export const RESULT_LABEL: Record<string, string> = { normal: '正常', abnormal: '异常', trip: '停车' }
export const fmtTime = (ts: string) => ts.slice(11, 19)
export const minutes = (a: string, b: string) => (Date.parse(b.replace(' ', 'T')) - Date.parse(a.replace(' ', 'T'))) / 60000
