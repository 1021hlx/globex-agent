import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { evaluationPlugin } from "./evaluationPlugin";

export default defineConfig(({ mode }) => {
  const demo = mode === "demo";
  const target = process.env.API_PROXY_TARGET ?? (demo ? "http://127.0.0.1:8000" : "http://127.0.0.1:8200");
  return {
    plugins: [react(), mode === "development" && evaluationPlugin()],
    build: {
      rollupOptions: {
        output: {
          manualChunks(id) {
            if (!id.includes("node_modules")) return;
            if (/\/(?:@ag-ui|rxjs|zod|fast-json-patch)\//.test(id))
              return "agent";
            return "ui-vendor";
          },
        },
      },
    },
    server: {
      host: "127.0.0.1",
      port: demo ? 5173 : 5283,
      strictPort: true,
      proxy: {
        "/commerce": {
          target,
          changeOrigin: true,
          ws: true,
        },
        "/health": {
          target,
          changeOrigin: true,
        },
      },
    },
  };
});
