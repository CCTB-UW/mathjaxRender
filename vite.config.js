import vue from "@vitejs/plugin-vue";
import { resolve } from "path";
import copy from "rollup-plugin-copy";
import { defineConfig } from "vite";

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "~": resolve(__dirname, "./node_modules/"),
      core: resolve(__dirname, "../../themes/core/assets/js/"),
      vue: "@vue/compat",
    },
  },
  build: {
    manifest: "manifest.json",
    outDir: "staticAssets",
    rollupOptions: {
      plugins: [
        copy({
          targets: [
            {
              src: "./node_modules/@fortawesome/fontawesome-free/webfonts/**/*",
              dest: "static/webfonts",
            },
            {
              src: "./node_modules/@ctfdio/ctfd-js/assets/images/**",
              dest: "static/img",
            },
          ],
          hook: "writeBundle",
        }),
      ],
      input: {
        "js/config": resolve(__dirname, "assets/js/config.js"),
      },
    },
  },
});
