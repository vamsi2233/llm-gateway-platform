// The line chart of the dashboard, drawn as SVG.
import { add, ms } from "./common.js";

const WIDTH = 760, HEIGHT = 240, LEFT = 56, RIGHT = 12, TOP = 12, BOTTOM = 26;
const LINES = [["p95_ms", "p95", "var(--p95)"], ["p50_ms", "p50", "var(--p50)"]];

function draw(parent, tag, attributes, text) {
  const shape = document.createElementNS("http://www.w3.org/2000/svg", tag);
  Object.entries(attributes).forEach(([name, value]) => shape.setAttribute(name, value));
  if (text) shape.textContent = text;
  parent.append(shape);
  return shape;
}

// The next round number, so that the axis says 500 ms and not 487 ms.
function roundUp(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 4, 5, 10].map(step => step * power).find(step => step >= value);
}

export function showLatency(chart, { since, step_seconds, points }) {
  chart.replaceChildren();
  if (!points.length) return add(chart, "p", "No calls in this time.", "hint");

  const svg = draw(chart, "svg", { viewBox: `0 0 ${WIDTH} ${HEIGHT}`, role: "img", "aria-label": "p50 and p95 latency over time" });
  const step = step_seconds * 1000;
  const start = Math.min(Date.parse(since), Date.parse(points[0].time)), end = Date.now();
  const highest = roundUp(Math.max(...points.map(point => point.p95_ms), 1));
  const x = value => LEFT + (Date.parse(value) - start) / (end - start) * (WIDTH - LEFT - RIGHT);
  const y = value => HEIGHT - BOTTOM - value / highest * (HEIGHT - TOP - BOTTOM);
  const when = value => new Date(value).toLocaleString([], step >= 86400e3 ? { dateStyle: "medium" } : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

  for (const value of [0, highest / 2, highest]) {
    draw(svg, "line", { x1: LEFT, x2: WIDTH - RIGHT, y1: y(value), y2: y(value), stroke: "#eee4de" });
    draw(svg, "text", { x: LEFT - 8, y: y(value) + 4, "text-anchor": "end" }, value ? ms(value) : "0");
  }
  draw(svg, "text", { x: LEFT, y: HEIGHT - 6 }, when(start));
  draw(svg, "text", { x: WIDTH - RIGHT, y: HEIGHT - 6, "text-anchor": "end" }, "now");

  for (const [name, , color] of LINES) {
    // A time without calls leaves a gap: "M" starts a new line, "L" continues it.
    const path = points.map((point, i) => {
      const continues = i && Date.parse(point.time) - Date.parse(points[i - 1].time) <= step;
      return `${continues ? "L" : "M"}${x(point.time)} ${y(point[name])}`;
    }).join("");
    draw(svg, "path", { d: path, fill: "none", stroke: color, "stroke-width": 2, "stroke-linejoin": "round" });
    points.forEach(point => draw(svg, "circle", { cx: x(point.time), cy: y(point[name]), r: 4, fill: color, stroke: "white", "stroke-width": 2 }));
  }

  // The mouse only has to be near a point, not on it.
  const cursor = draw(svg, "line", { y1: TOP, y2: HEIGHT - BOTTOM, stroke: "#b9a89e", visibility: "hidden" });
  const tooltip = add(chart, "div", "", "tooltip");
  tooltip.hidden = true;
  svg.onpointermove = event => {
    const box = svg.getBoundingClientRect();
    const mouse = svg.createSVGPoint();
    mouse.x = event.clientX;
    const at = mouse.matrixTransform(svg.getScreenCTM().inverse()).x;
    const nearest = points.reduce((best, point) => Math.abs(x(point.time) - at) < Math.abs(x(best.time) - at) ? point : best);
    cursor.setAttribute("x1", x(nearest.time));
    cursor.setAttribute("x2", x(nearest.time));
    cursor.setAttribute("visibility", "visible");
    tooltip.replaceChildren();
    LINES.forEach(([name, title]) => add(add(tooltip, "div", `${title} `), "b", ms(nearest[name])));
    add(tooltip, "div", when(nearest.time), "hint");
    tooltip.hidden = false;
    const left = event.clientX - box.left + 14;
    tooltip.style.left = `${Math.min(left, box.width - tooltip.offsetWidth)}px`;
  };
  svg.onpointerleave = () => {
    tooltip.hidden = true;
    cursor.setAttribute("visibility", "hidden");
  };
}
