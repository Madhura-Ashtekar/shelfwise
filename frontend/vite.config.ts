import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the Vite server proxies /api to FastAPI, so the browser sees one origin
// and the SameSite session cookie works exactly as it does behind nginx in Docker.
export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.PORT ?? 5173),
    proxy: { "/api": process.env.API_PROXY ?? "http://localhost:8000" },
  },
});
