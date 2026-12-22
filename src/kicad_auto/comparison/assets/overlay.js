const viewport = document.querySelector("#viewport");
if (viewport) {
  const art = document.querySelector("#art"),
    zoom = document.querySelector("#zoom");
  const view = document.querySelector("#view"),
    scale = document.querySelector("#scale");
  let drag = null;
  view.onchange = () => (art.className = view.value);
  function zoomAt(value, x, y) {
    const oldWidth = art.getBoundingClientRect().width;
    const left = viewport.scrollLeft,
      top = viewport.scrollTop;
    zoom.value = value;
    art.style.width = Number(zoom.value) * 100 + "%";
    const ratio = art.getBoundingClientRect().width / oldWidth;
    viewport.scrollLeft = (left + x) * ratio - x;
    viewport.scrollTop = (top + y) * ratio - y;
    scale.value = Math.round(zoom.value * 100) + "%";
  }
  zoom.oninput = () => zoomAt(zoom.value, viewport.clientWidth / 2, viewport.clientHeight / 2);
  viewport.addEventListener(
    "wheel",
    (e) => {
      if (!e.deltaY || drag) return;
      e.preventDefault();
      const bounds = viewport.getBoundingClientRect();
      const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? viewport.clientHeight : 1;
      const delta = Math.max(-300, Math.min(300, e.deltaY * unit));
      zoomAt(
        zoom.value * Math.exp(-delta * 0.002),
        e.clientX - bounds.left - viewport.clientLeft,
        e.clientY - bounds.top - viewport.clientTop,
      );
    },
    { passive: false },
  );
  viewport.onpointerdown = (e) => {
    if (e.button !== 0 || !e.isPrimary || drag || e.target !== art) return;
    viewport.setPointerCapture(e.pointerId);
    drag = {
      id: e.pointerId,
      x: e.clientX,
      y: e.clientY,
      left: viewport.scrollLeft,
      top: viewport.scrollTop,
      moved: false,
    };
  };
  function pan(e) {
    const dx = e.clientX - drag.x,
      dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    viewport.classList.add("panning");
    viewport.scrollLeft = drag.left - dx;
    viewport.scrollTop = drag.top - dy;
  }
  viewport.onpointermove = (e) => {
    if (drag && e.pointerId === drag.id) pan(e);
  };
  function stop() {
    drag = null;
    viewport.classList.remove("panning");
  }
  viewport.onpointerup = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    pan(e);
    if (!drag.moved) {
      view.selectedIndex = (view.selectedIndex + 1) % view.options.length;
      view.onchange();
    }
    stop();
  };
  viewport.onlostpointercapture = viewport.onpointercancel = stop;
  const frames = JSON.parse(art.dataset.frames);
  const panel = document.querySelector("#location");
  let selected = null;
  function locate(target) {
    const boxes = JSON.parse(target.dataset.bounds);
    const rects = boxes.map((box, i) => {
      if (!box) return null;
      const [x, y, w, h] = frames[i];
      return [(box[0] - x) / w, (box[1] - y) / h, (box[2] - x) / w, (box[3] - y) / h];
    });
    const points = rects.filter(Boolean);
    const left = Math.min(...points.map((p) => p[0])),
      top = Math.min(...points.map((p) => p[1]));
    const right = Math.max(...points.map((p) => p[2])),
      bottom = Math.max(...points.map((p) => p[3]));
    if (selected) selected.classList.remove("selected");
    selected = target;
    selected.classList.add("selected");
    panel.hidden = false;
    panel.querySelector("strong").textContent = target.dataset.label;
    view.selectedIndex = 0;
    view.onchange();
    const [, , w, h] = frames[0];
    const width = viewport.clientWidth,
      height = Math.min(window.innerHeight * 0.65, (width * h) / w);
    const span = Number(target.dataset.span);
    const fit = Math.min(
      1 / Math.max(span / w, (right - left) * 1.3),
      ((height / width) * w) / h / Math.max(span / h, (bottom - top) * 1.3),
    );
    zoom.min = Math.min(1, Math.max(0.1, Math.floor(fit * 100) / 100));
    zoomAt(fit, 0, 0);
    const size = art.getBoundingClientRect();
    viewport.scrollLeft = ((left + right) * size.width) / 2 - viewport.clientWidth / 2;
    viewport.scrollTop = ((top + bottom) * size.height) / 2 - viewport.clientHeight / 2;
    art.querySelectorAll(".locator").forEach((m) => m.remove());
    const shared = boxes[0] && boxes[1] && boxes[0].every((v, j) => v === boxes[1][j]);
    rects.forEach((p, i) => {
      if (!p || (i && shared)) return;
      const marker = document.createElement("i");
      marker.className = "locator " + (shared ? "both" : i ? "after" : "before");
      Object.assign(marker.style, {
        left: (p[0] + p[2]) * 50 + "%",
        top: (p[1] + p[3]) * 50 + "%",
        width: "calc(" + (p[2] - p[0]) * 100 + "% + 30px)",
        height: "calc(" + (p[3] - p[1]) * 100 + "% + 30px)",
      });
      art.append(marker);
    });
    viewport.focus({ preventScroll: true });
    viewport.scrollIntoView({ block: "center" });
  }
  const table = document.querySelector("tbody");
  table.addEventListener("click", (e) => {
    if (
      e.target.closest("summary:not(.pair summary),.expand") ||
      !window.getSelection().isCollapsed
    )
      return;
    const target = e.target.closest("[data-bounds]");
    if (!target) return;
    e.preventDefault();
    locate(target);
  });
  table.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches("[data-bounds]")) {
      e.preventDefault();
      locate(e.target);
    }
  });
  document.querySelector("#back").onclick = () => {
    selected.focus({ preventScroll: true });
    selected.scrollIntoView({ block: "center" });
  };
}
