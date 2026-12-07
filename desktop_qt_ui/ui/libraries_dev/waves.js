import { WaveController } from "distortion-waves";

const pages = new Map();
let pending = Promise.resolve(false);
let prepared = false;

function position(root, [x, y, width, height]) {
  Object.assign(root.style, {
    left: x + "px", top: y + "px", width: width + "px", height: height + "px",
  });
}

window.prepareReaderWaves = (snapshots) => {
  pending = Promise.all(snapshots.map(async ({ id, bounds, src }) => {
    const root = document.createElement("div");
    root.className = "page";
    position(root, bounds);
    const art = document.createElement("img");
    art.src = src;
    root.append(art);
    document.body.append(root);
    const wave = new WaveController(root, art);
    const page = { root, wave, ready: false, finished: false };
    pages.set(id, page);
    wave.update({
      type: "vertical", palette: "colorful", live: false, prewarm: false,
      capture: () => art, reducedMotion: "system",
      onFinish: () => { page.finished = true; },
    });
    await art.decode();
    await wave.prepare();
    page.ready = wave.debug.webgl && wave.debug.content.ready;
    return page.ready;
  })).catch(() => {}).then(() => {
    prepared = true;
  });
};

window.readerWaveStatus = () => ({
  prepared,
  reducedMotion: matchMedia("(prefers-reduced-motion: reduce)").matches,
  ready: pages.size > 0 && [...pages.values()].every((page) => page.ready),
  active: [...pages].filter(([, page]) => !page.finished).map(([id]) => id),
});

window.playReaderWaves = async () => {
  await pending;
  for (const { root, wave, ready } of pages.values()) {
    if (!ready) continue;
    root.style.opacity = "1";
    wave.play({ source: {
      x: root.clientWidth / 2 - 24, y: root.clientHeight - 18, w: 48, h: 18,
    } });
  }
};

window.positionReaderWaves = (positions) => {
  for (const [id, page] of pages) {
    if (positions[id]) {
      position(page.root, positions[id]);
    } else {
      page.wave.destroy();
      page.root.remove();
      pages.delete(id);
    }
  }
};
