import { defineConfig } from "vite";

// Relative base so the built site works from any folder or GitHub Pages path.
// MapLibre loads its web worker by a URL relative to its own module, which
// dependency pre-bundling would break, so it is excluded from optimizeDeps.
export default defineConfig({
  base: "./",
  build: { target: "es2022", chunkSizeWarningLimit: 1500 },
  optimizeDeps: { exclude: ["maplibre-gl"] },
  server: { port: 5173 },
});
