/// <reference types="vitest/config" />

import tailwindcss from "@tailwindcss/vite";
import { lingui } from "@lingui/vite-plugin";
import { sveltekit } from "@sveltejs/kit/vite";
import { defineConfig } from "vite";

export default defineConfig(({ mode }) => ({
  plugins: [tailwindcss(), sveltekit(), lingui()],
  resolve: process.env.VITEST ? { conditions: ["browser"] } : undefined,
  test: {
    exclude: ["e2e/**", "**/node_modules/**", "**/.git/**"],
    setupFiles: [
      "src/test/setup.ts",
      ...(mode === "marked" ? ["src/test/marked.ts"] : []),
    ],
  },
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
}));
