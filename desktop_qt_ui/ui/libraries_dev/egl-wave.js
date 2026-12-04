// Run the upstream renderer against OpenGL ES on an EGL surface instead of a browser canvas.
import "./qt-js.js";
import {
  WaveRenderer, defaultStyle, duration, makeParticles, particleAt, rimLumps, waveFront,
} from "distortion-waves";

const enums = {
  ARRAY_BUFFER: 0x8892, BLEND: 0x0be2, CLAMP_TO_EDGE: 0x812f,
  COLOR_ATTACHMENT0: 0x8ce0, COLOR_BUFFER_BIT: 0x4000, DYNAMIC_DRAW: 0x88e8,
  FLOAT: 0x1406, FRAGMENT_SHADER: 0x8b30, FRAMEBUFFER: 0x8d40,
  LINEAR: 0x2601, LINEAR_MIPMAP_LINEAR: 0x2703, LINK_STATUS: 0x8b82,
  COMPILE_STATUS: 0x8b81, MAX_TEXTURE_SIZE: 0x0d33, NEAREST: 0x2600,
  ONE: 1, ONE_MINUS_SRC_ALPHA: 0x0303, POINTS: 0, RGBA: 0x1908,
  SCISSOR_TEST: 0x0c11, STATIC_DRAW: 0x88e4, TEXTURE0: 0x84c0,
  TEXTURE_2D: 0x0de1, TEXTURE_MAG_FILTER: 0x2800, TEXTURE_MIN_FILTER: 0x2801,
  TEXTURE_WRAP_S: 0x2802, TEXTURE_WRAP_T: 0x2803, TRIANGLE_STRIP: 5,
  UNSIGNED_BYTE: 0x1401, UNPACK_PREMULTIPLY_ALPHA_WEBGL: 0x9241, VERTEX_SHADER: 0x8b31,
};

const commands = [];
let nextHandle = 1;
const gl = { ...enums };

function send(name, args) {
  commands.push([name, ...args]);
}

for (const name of [
  "activeTexture", "attachShader", "bindAttribLocation", "bindBuffer", "bindFramebuffer", "bindTexture",
  "blendFunc", "clear", "clearColor", "compileShader", "deleteBuffer", "deleteFramebuffer",
  "deleteProgram", "deleteTexture", "disable", "drawArrays", "enable", "enableVertexAttribArray",
  "framebufferTexture2D", "generateMipmap", "linkProgram", "scissor", "shaderSource",
  "texParameteri", "uniform1f", "uniform1i", "uniform2f", "useProgram", "vertexAttribPointer", "viewport",
]) {
  gl[name] = (...args) => send(name, args);
}
for (const name of [
  "createBuffer", "createFramebuffer", "createProgram", "createShader", "createTexture", "getUniformLocation",
]) {
  gl[name] = (...args) => {
    const handle = nextHandle++;
    send(name, [handle, ...args]);
    return handle;
  };
}

Object.assign(gl, {
  getProgramParameter: () => true, // The native backend checks compilation and linking.
  getShaderParameter: () => true,
  getParameter: () => 4096,
  isContextLost: () => false,
  pixelStorei: () => {}, // The renderer requests WebGL's default of straight-alpha upload.
  texImage2D: (...args) => send("texImage2D", args.length === 6 ? [] : args),
  bufferData: (target, values, usage) => send("bufferData", [
    target, typeof values === "number" ? values : Array.from(values), usage,
  ]),
  bufferSubData: (target, offset, values, start, length) =>
    send("bufferSubData", [target, offset, Array.from(values.subarray(start, start + length))]),
  uniform1fv: (location, values) => send("uniform1fv", [location, Array.from(values)]),
  uniform3fv: (location, values) => send("uniform3fv", [location, Array.from(values)]),
});

let renderer;
let size;
let style;
let origin;
let total;
let particles;
let dots;

export function startWave(width, height, rasterWidth, rasterHeight) {
  const scale = Math.min(2.2, Math.max(0.6, Math.sqrt(width * height / (393 * 852))));
  size = { width: width / scale, height: height / scale };
  style = defaultStyle("vertical");
  style.cornerRadius = 0;
  style.hairlineWidth /= Math.sqrt(scale);
  style.particleSize /= Math.sqrt(scale);
  // Same source rectangle as MangaT's browser WaveController.
  origin = { x: (width / 2 - 24) / scale, y: (height - 18) / scale,
    w: 48 / scale, h: 18 / scale };
  total = duration(style);
  particles = makeParticles(style);
  dots = { data: new Float32Array(particles.length * 3), count: 0 };
  const canvas = { width: rasterWidth, height: rasterHeight, getContext: () => gl };
  renderer = new WaveRenderer(canvas, { alpha: true });
  renderer.setScreen(canvas, size.width, size.height, style.blur);
  return { duration: total, commands: commands.splice(0) };
}

export function drawWave(elapsed) {
  const progress = Math.min(1, elapsed / total);
  const front = waveFront(progress, origin, size.width, size.height, style);
  const rims = rimLumps(front.time, size.width, size.height, style.cornerRadius, style.rimPulse);
  dots.count = 0;
  const spot = { x: 0, y: 0, a: 0 };
  for (const particle of particles) {
    particleAt(particle, front, origin, style, spot);
    if (spot.a <= 0.002) continue;
    const index = dots.count++ * 3;
    dots.data[index] = spot.x;
    dots.data[index + 1] = spot.y;
    dots.data[index + 2] = Math.floor(particle.size * 10) + Math.min(spot.a, 0.999);
  }
  renderer.render(front, style, rims, dots, { gain: 1, floor: 0, round: true, same: true });
  return { cleared: front.hasCleared, commands: commands.splice(0) };
}
