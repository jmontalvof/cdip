import { describe, expect, it } from "vitest";
import { correlationId } from "./api";
import {
  INITIAL_VIEW, RING_RADIUS, STATUS_META, STATUS_ORDER, THEMES, ZOOM_MAX, ZOOM_MIN,
  clampRefresh, layoutNodes, normalizeTheme, pan, routeFromHash, zoomAt,
} from "./logic";

const IDS = ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]; // CR-0007: 8-module catalog

describe("refresh interval", () => {
  it("is always an integer between 1 and 10 seconds", () => {
    expect(clampRefresh(0)).toBe(1);
    expect(clampRefresh(-5)).toBe(1);
    expect(clampRefresh(11)).toBe(10);
    expect(clampRefresh(999)).toBe(10);
    expect(clampRefresh(3.6)).toBe(4);
    expect(clampRefresh("7")).toBe(7);
    expect(clampRefresh("abc")).toBe(5);
    expect(clampRefresh(null, 3)).toBe(3);
    for (let s = 1; s <= 10; s++) expect(clampRefresh(s)).toBe(s);
  });
});

describe("themes", () => {
  it("offers exactly light, dark and tech-blue", () => {
    expect(THEMES.map((t) => t.id)).toEqual(["light", "dark", "tech"]);
    expect(THEMES.map((t) => t.label)).toEqual(["Claro", "Oscuro", "Azul tecnológico"]);
  });
  it("normalises unknown values to the tech theme", () => {
    expect(normalizeTheme("dark")).toBe("dark");
    expect(normalizeTheme("<script>")).toBe("tech");
    expect(normalizeTheme(null)).toBe("tech");
  });
});

describe("status presentation", () => {
  it("maps the five required states to their colours", () => {
    expect(STATUS_META.HEALTHY.cssVar).toBe("--st-green");
    expect(STATUS_META.PROCESSING.cssVar).toBe("--st-blue");
    expect(STATUS_META.DEGRADED.cssVar).toBe("--st-yellow");
    expect(STATUS_META.ERROR.cssVar).toBe("--st-red");
    expect(STATUS_META.NOT_IMPLEMENTED.cssVar).toBe("--st-grey");
    expect(STATUS_META.NOT_IMPLEMENTED.label).toBe("No implementado");
    expect(STATUS_ORDER).toHaveLength(6);
  });
});

describe("graph layout", () => {
  it("places exactly one node per catalog module with M00 once, at the centre", () => {
    const nodes = layoutNodes([...IDS, "M00", "M05"]);
    expect(nodes).toHaveLength(8);
    expect(new Set(nodes.map((n) => n.id)).size).toBe(8);
    const core = nodes.filter((n) => n.id === "M00");
    expect(core).toHaveLength(1);
    expect(core[0]).toMatchObject({ x: 0, y: 0, central: true });
  });
  it("puts the other 7 modules equidistant on a ring", () => {
    const ring = layoutNodes(IDS).filter((n) => !n.central);
    expect(ring).toHaveLength(7);
    for (const n of ring) expect(Math.hypot(n.x, n.y)).toBeCloseTo(RING_RADIUS, 0);
  });
});

describe("viewport", () => {
  it("zooms within bounds", () => {
    let v = INITIAL_VIEW;
    for (let i = 0; i < 50; i++) v = zoomAt(v, 1.5);
    expect(v.scale).toBe(ZOOM_MAX);
    for (let i = 0; i < 50; i++) v = zoomAt(v, 0.5);
    expect(v.scale).toBe(ZOOM_MIN);
  });
  it("keeps the zoom focus point fixed", () => {
    const v = zoomAt(INITIAL_VIEW, 2, 100, 50);
    // screen point p = t + s*g: the graph point under (100,50) is still (100,50) after zooming x2
    expect(v.scale).toBe(2);
    expect(v.tx + v.scale * 100).toBeCloseTo(100, 5);
    expect(v.ty + v.scale * 50).toBeCloseTo(50, 5);
  });
  it("pans by the given delta", () => {
    expect(pan(INITIAL_VIEW, 12, -7)).toEqual({ scale: 1, tx: 12, ty: -7 });
  });
});

describe("routing", () => {
  it("parses module routes and defaults to the dashboard", () => {
    expect(routeFromHash("#/module/M07")).toEqual({ view: "module", id: "M07" });
    expect(routeFromHash("#/")).toEqual({ view: "dashboard" });
    expect(routeFromHash("#/module/../../etc")).toEqual({ view: "dashboard" });
  });
});

describe("correlation id", () => {
  it("does not depend on crypto.randomUUID (unavailable outside secure contexts)", () => {
    const original = crypto.randomUUID;
    Object.defineProperty(crypto, "randomUUID", { value: undefined, configurable: true });
    try {
      const ids = new Set(Array.from({ length: 50 }, () => correlationId()));
      expect(ids.size).toBe(50);
      for (const id of ids) expect(id).toMatch(/^ui-[0-9a-f]{32}$/);
    } finally {
      Object.defineProperty(crypto, "randomUUID", { value: original, configurable: true });
    }
  });
});
