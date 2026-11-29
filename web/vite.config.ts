import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const server = process.env.PLYFORGE_DEV_SERVER ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    proxy: { "/api": server, "/auth": server, "/healthz": server },
  },
  test: { include: ["src/**/*.test.{ts,tsx}", "orval/**/*.test.ts"] },
});
