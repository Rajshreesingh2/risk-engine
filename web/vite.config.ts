import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the site on :5173 and forwards /api to the Python backend on :8080.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": { target: "http://127.0.0.1:8080", changeOrigin: false } } },
  build: { outDir: "dist", sourcemap: false },
  test: { environment: "node" },
});
