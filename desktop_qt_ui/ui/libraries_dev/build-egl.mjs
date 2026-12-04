import { build } from "esbuild";
import { readFile } from "node:fs/promises";

const full = await readFile(new URL("./node_modules/distortion-waves/dist/index.es.js", import.meta.url), "utf8");
// The pinned npm artifact places its canvas renderer before its DOM capture
// code. Keep the original render implementation and GLSL as published.
const begin = full.indexOf("const ct =");
const end = full.indexOf('const it = "http://www.w3.org/1999/xhtml"');
if (begin < 0 || end <= begin || !full.includes("Bt as WaveRenderer")) {
  throw new Error("Review the Distortion Waves renderer exports after upgrading");
}
const renderer = full.slice(begin, end) + `
export { Bt as WaveRenderer, Ct as defaultStyle, tt as duration, Fe as makeParticles,
  Le as particleAt, Dt as rimLumps, dt as waveFront };
`;

await build({
  entryPoints: ["egl-wave.js"],
  bundle: true,
  minify: true,
  target: "es2017",
  format: "iife",
  globalName: "DistortionWaveEgl",
  outfile: "dist/egl-wave.js",
  plugins: [{
    name: "distortion-waves-renderer",
    setup(plugin) {
      plugin.onResolve({ filter: /^distortion-waves$/ }, () => ({
        path: "distortion-waves", namespace: "renderer-only",
      }));
      plugin.onLoad({ filter: /.*/, namespace: "renderer-only" }, () => ({
        contents: renderer, loader: "js",
      }));
    },
  }],
});
