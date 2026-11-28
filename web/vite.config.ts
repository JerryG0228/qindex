import path from "path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "./src") } },
  // 개발 중에는 Python 웹 서버(web.py, 8002)로 API 를 넘긴다. 빌드 결과는 web.py 가 직접 서빙한다.
  // serve.sh 는 mkcert 인증서로 https://localhost:8002 에 뜬다(없으면 QI_ORIGIN=http://127.0.0.1:8002). secure: false =
  // mkcert 로컬 CA 를 Node 가 모른다(mkcert -install 을 하지 않으므로)
  server: {
    proxy: Object.fromEntries(["/api", "/oauth"].map((p) => [p, { target: process.env.QI_ORIGIN ?? "https://localhost:8002", secure: false }])),
  },
})
