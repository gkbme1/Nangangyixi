import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// base './'：同一份产物既能由后端挂在根路径，也能由客户端的 app://feednav/ 协议加载。
// 开发时后端地址用环境变量 VITE_BACKEND_URL（默认 http://127.0.0.1:18080）
export default defineConfig({ base: './', plugins: [react()] })
