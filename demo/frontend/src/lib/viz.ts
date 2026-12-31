// 颜色分工：红、橙黄只用于报警和注意；蓝用于可点击和选中；步序、炉膛各用一组专用色，互不重复。
// 批次对比等多条曲线用的颜色（固定顺序，不循环）
export const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
export const HEARTH_COLOR: Record<string, string> = { A: '#4b2fb8', B: '#d6409f', '': '#5d6470' }
/** 深色底（模拟 DCS）上的炉膛颜色 */
export const HEARTH_DARK: Record<string, string> = { A: '#ada1ff', B: '#ff8fcf' }
export const TEXT2 = '#5d6470'
export const GRID = '#eef0f3'
// 步序颜色（config/ui.yaml 的 stages.color，键名沿用配置里的叫法）：总览色条、详情底色与色带共用
export const STAGE_COLOR: Record<string, string> = { green: '#007f7a', blue: '#2c4f8f', purple: '#9661bd', orange: '#80591c', gray: '#66707e' }
export const alpha = (hex: string, a: number) => `rgba(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(',')},${a})`
/** 12px 字号下的大致文字宽度：汉字 12，其余 6.8 */
export const textW = (s: string) => [...s].reduce((n, c) => n + (c.charCodeAt(0) > 0x2e80 ? 12 : 6.8), 0)
/** 导航会话的结果 */
export const NAV_RESULT: Record<string, string> = { completed: '投料完成', aborted: '中止', stopped: '手动结束', timeout: '超时结束' }
export const RESULT_LABEL: Record<string, string> = { normal: '正常', abnormal: '异常', trip: '停车' }
export const fmtTime = (ts: string) => ts.slice(11, 19)
export const minutes = (a: string, b: string) => (Date.parse(b.replace(' ', 'T')) - Date.parse(a.replace(' ', 'T'))) / 60000
