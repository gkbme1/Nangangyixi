import type { ReactNode } from 'react'

/** 加载提示：转圈加一句话；page = 占满页面内容区 */
export const Loading = ({ children = '加载中…', page }: { children?: ReactNode; page?: boolean }) =>
  <div className={`loading ${page ? 'whole' : ''}`} role="status"><i />{children}</div>
