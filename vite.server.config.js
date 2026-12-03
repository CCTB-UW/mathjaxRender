import { resolve } from "path";
import { defineConfig } from "vite";

// Server side bundle (not served to browsers): MathJax for mini-racer.
export default defineConfig({
  define: { "process.env.NODE_ENV": '"production"' },
  build: {
    outDir: "server",
    emptyOutDir: true,
    lib: {
      entry: resolve(__dirname, "assets/server/mathjax.js"),
      formats: ["iife"],
      name: "MathJaxServer",
      fileName: () => "mathjax.js",
    },
  },
});
