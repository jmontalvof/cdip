import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ModuleView } from "../types";
import { GRAPH_SIZE, INITIAL_VIEW, STATUS_META, STATUS_ORDER, layoutNodes, pan, zoomAt, type Viewport } from "../logic";
import { moduleName, moduleShortName, t } from "../i18n";

interface Props {
  modules: ModuleView[];
  onSelect: (id: string) => void;
}

const HALF = GRAPH_SIZE / 2;

export function ModuleGraph({ modules, onSelect }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const dragRef = useRef<{ x: number; y: number } | null>(null);
  const [view, setView] = useState<Viewport>(INITIAL_VIEW);
  const [fullscreen, setFullscreen] = useState(false);
  const [hover, setHover] = useState<string | null>(null);

  const byId = useMemo(() => new Map(modules.map((m) => [m.id, m])), [modules]);
  const nodes = useMemo(() => layoutNodes(modules.map((m) => m.id)), [modules]);
  const core = nodes.find((n) => n.central);

  // Convert a client point to graph coordinates (origin at the centre, before the viewport transform).
  const toGraph = useCallback((clientX: number, clientY: number) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0) return { x: 0, y: 0 };
    const s = GRAPH_SIZE / Math.min(rect.width, rect.height);
    return { x: (clientX - rect.left - rect.width / 2) * s, y: (clientY - rect.top - rect.height / 2) * s };
  }, []);

  useEffect(() => {
    const svg = svgRef.current;
    if (!svg) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const p = toGraph(e.clientX, e.clientY);
      setView((v) => zoomAt(v, e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y));
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [toGraph]);

  useEffect(() => {
    const onChange = () => setFullscreen(document.fullscreenElement === containerRef.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  const toggleFullscreen = async () => {
    const el = containerRef.current;
    if (!el) return;
    if (document.fullscreenElement) {
      await document.exitFullscreen();
    } else if (el.requestFullscreen) {
      try {
        await el.requestFullscreen();
      } catch {
        setFullscreen((f) => !f); // fallback: CSS-expanded overlay
      }
    } else {
      setFullscreen((f) => !f);
    }
  };

  const onPointerDown = (e: React.PointerEvent) => {
    if ((e.target as Element).closest("[data-node]")) return;
    dragRef.current = { x: e.clientX, y: e.clientY };
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const start = dragRef.current;
    if (!start) return;
    const a = toGraph(start.x, start.y);
    const b = toGraph(e.clientX, e.clientY);
    dragRef.current = { x: e.clientX, y: e.clientY };
    setView((v) => pan(v, b.x - a.x, b.y - a.y));
  };
  const endDrag = () => { dragRef.current = null; };

  const onKey = (e: React.KeyboardEvent) => {
    const step = 40;
    const actions: Record<string, () => void> = {
      "+": () => setView((v) => zoomAt(v, 1.2)), "=": () => setView((v) => zoomAt(v, 1.2)),
      "-": () => setView((v) => zoomAt(v, 1 / 1.2)), "0": () => setView(INITIAL_VIEW),
      ArrowLeft: () => setView((v) => pan(v, step, 0)), ArrowRight: () => setView((v) => pan(v, -step, 0)),
      ArrowUp: () => setView((v) => pan(v, 0, step)), ArrowDown: () => setView((v) => pan(v, 0, -step)),
    };
    if (actions[e.key]) { e.preventDefault(); actions[e.key](); }
  };

  const hovered = hover ? byId.get(hover) : undefined;

  return (
    <div ref={containerRef} className={`graph-card card ${fullscreen ? "is-fullscreen" : ""}`} data-testid="module-graph"
         data-fullscreen={fullscreen ? "true" : "false"}>
      <div className="card-head">
        <div>
          <h2>{t("graph.title")}</h2>
          <p className="muted">{t("graph.subtitle", { count: nodes.length })}</p>
        </div>
        <div className="graph-tools" role="toolbar" aria-label={t("graph.tools")}>
          <button type="button" data-testid="zoom-in" title={t("graph.zoomIn")} aria-label={t("graph.zoomIn")} onClick={() => setView((v) => zoomAt(v, 1.2))}>＋</button>
          <button type="button" data-testid="zoom-out" title={t("graph.zoomOut")} aria-label={t("graph.zoomOut")} onClick={() => setView((v) => zoomAt(v, 1 / 1.2))}>－</button>
          <button type="button" data-testid="zoom-reset" title={t("graph.reset")} aria-label={t("graph.reset")} onClick={() => setView(INITIAL_VIEW)}>⟲</button>
          <span className="zoom-level" data-testid="zoom-level">{Math.round(view.scale * 100)}%</span>
          <button type="button" data-testid="fullscreen" title={fullscreen ? t("graph.exitFullscreen") : t("graph.fullscreen")} aria-label={fullscreen ? t("graph.exitFullscreen") : t("graph.fullscreen")} onClick={toggleFullscreen}>
            {fullscreen ? "⤡" : "⤢"}
          </button>
        </div>
      </div>
      <svg ref={svgRef} className="graph-svg" viewBox={`${-HALF} ${-HALF} ${GRAPH_SIZE} ${GRAPH_SIZE}`}
           role="img" aria-label={t("graph.aria")} tabIndex={0}
           onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={endDrag} onPointerLeave={endDrag}
           onKeyDown={onKey} data-scale={view.scale} data-tx={view.tx} data-ty={view.ty}>
        <defs>
          <radialGradient id="coreGlow">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.35" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </radialGradient>
        </defs>
        <g transform={`translate(${view.tx} ${view.ty}) scale(${view.scale})`}>
          <circle r={300} className="ring" />
          <circle r={130} fill="url(#coreGlow)" />
          {core && nodes.filter((n) => !n.central).map((n) => (
            <line key={`e-${n.id}`} x1={core.x} y1={core.y} x2={n.x} y2={n.y}
                  className={`edge st-${(byId.get(n.id)?.visual_status ?? "UNKNOWN").toLowerCase()}`} />
          ))}
          {nodes.map((n) => {
            const m = byId.get(n.id);
            const status = m?.visual_status ?? "UNKNOWN";
            return (
              <g key={n.id} data-node={n.id} data-status={status} className={`node st-${status.toLowerCase()}`}
                 transform={`translate(${n.x} ${n.y})`} tabIndex={0} role="button"
                 aria-label={`${n.id} ${moduleName(n.id, m?.name)}: ${STATUS_META[status].label}`}
                 onClick={() => onSelect(n.id)} onKeyDown={(e) => { if (e.key === "Enter") onSelect(n.id); }}
                 onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)}>
                <circle r={n.r} className="node-circle" style={{ stroke: `var(${STATUS_META[status].cssVar})` }} />
                <circle r={n.r - 7} className="node-core" style={{ fill: `var(${STATUS_META[status].cssVar})` }} />
                <text className="node-id" y={n.central ? -4 : -2}>{n.id}</text>
                <text className="node-name" y={n.central ? 14 : 12}>{shortName(moduleShortName(n.id, m?.name), n.central)}</text>
              </g>
            );
          })}
        </g>
      </svg>
      {hovered && (
        <div className="graph-tooltip" data-testid="graph-tooltip">
          <strong>{hovered.id} · {moduleName(hovered.id, hovered.name)}</strong>
          <span className={`badge st-${hovered.visual_status.toLowerCase()}`}>{STATUS_META[hovered.visual_status].label}</span>
          <span className="muted">{hovered.detail}</span>
        </div>
      )}
      <ul className="legend" aria-label={t("graph.legend")}>
        {STATUS_ORDER.map((s) => (
          <li key={s}><span className="dot" style={{ background: `var(${STATUS_META[s].cssVar})` }} />{STATUS_META[s].description}</li>
        ))}
      </ul>
    </div>
  );
}

function shortName(name: string, central: boolean): string {
  const max = central ? 14 : 12;
  return name.length > max ? `${name.slice(0, max - 1)}…` : name;
}
