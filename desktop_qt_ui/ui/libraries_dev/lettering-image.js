import {
  PRESETS, createInstance, createReveal, destroyInstance,
  setFrameRate, setMaxDpr, updateInstanceSize,
} from "img-fx";

const shader = document.getElementById("shader");
const image = document.getElementById("image");
let instance;
let state = "idle";
let revision = 0;

setFrameRate(36);
setMaxDpr(1.25);

function resize() {
  if (instance) {
    updateInstanceSize(instance, shader.clientWidth, shader.clientHeight);
  }
}

window.letteringImageReset = () => {
  revision += 1;
  instance?.reveal?.clear();
  try {
    if (!instance) {
      const organic = PRESETS["pixels-organic"].modes.dark;
      const preset = {
        ...organic,
        revealConfig: { ...organic.revealConfig, duration: 0.42, dotDuration: 0.42, pixDuration: 0.28 },
      };
      const cssWidth = shader.clientWidth;
      const cssHeight = shader.clientHeight;
      instance = createInstance({ canvas: shader, cssWidth, cssHeight, preset, cardBg: "#141b25" });
      instance.reveal = createReveal({ canvas: image, cssWidth, cssHeight, shaderCanvas: shader });
    }
    state = "loading";
  } catch {
    state = "unavailable";
  }
  return state;
};

window.letteringImageReveal = (source, width, height) => {
  const current = ++revision;
  try {
    const pixels = Uint8ClampedArray.from(atob(source), byte => byte.charCodeAt(0));
    const draft = document.createElement("canvas");
    draft.width = width;
    draft.height = height;
    draft.getContext("2d").putImageData(new ImageData(pixels, width, height), 0, 0);
    state = "revealing";
    instance.reveal.startReveal({
      image: draft,
      cssWidth: shader.clientWidth,
      cssHeight: shader.clientHeight,
      onRevealComplete: () => {
        if (current === revision) state = "visible";
      },
    });
  } catch {
    state = "unavailable";
  }
  return state;
};

window.letteringImageStatus = () => state;
window.addEventListener("resize", resize);
window.addEventListener("pagehide", () => {
  revision += 1;
  if (instance) {
    instance.reveal?.dispose();
    destroyInstance(instance);
    instance = undefined;
  }
});
