import "./qt-js.js";
import { MODE_FRAMES, resolvePreset } from "thinking-orbs/engine";

const size = 64;
const preset = resolvePreset("working", size);
export function workingOrb(seconds) {
  const frame = MODE_FRAMES[preset.mode](size, seconds * preset.speed, preset.opts);
  return frame.dots.map(({ x, y, r, white, a = 1 }) => {
    const gray = Math.round(255 * (1 - Math.min(1, Math.max(0, white))));
    return [x, y, r, gray, a];
  });
}
