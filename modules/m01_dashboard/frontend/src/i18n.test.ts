import { describe, expect, it } from "vitest";
import dictionary from "../../i18n/es-ES.json";
import { LOCALE, formatNumber, indicatorValue, label, m00Text, moduleName, moduleShortName, t } from "./i18n";
import { STATUS_META, STATUS_ORDER } from "./logic";

const IDS = ["M00", "M01", "M02", "M03", "M04", "M05", "M07", "M14"]; // CR-0007: 8-module catalog

describe("centralised es-ES dictionary (ADR-018)", () => {
  it("is es-ES and keeps the official platform name", () => {
    expect(LOCALE).toBe("es-ES");
    expect(dictionary.locale).toBe("es-ES");
    expect(dictionary.platform).toEqual({ name: "Cognitive Document Intelligence Platform", acronym: "CDIP" });
  });

  it("names the 8 catalog modules in Spanish, by ID", () => {
    for (const id of IDS) {
      expect(moduleName(id)).not.toBe(id);
      expect(moduleShortName(id).length).toBeLessThanOrEqual(12);
    }
    expect(moduleName("M00")).toBe("Núcleo");
    expect(moduleName("M02")).toBe("Asistente cognitivo");
    expect(moduleName("M07")).toBe("Motor RAG");
    expect(moduleName("M14")).toBe("Seguridad e identidad");
    expect(moduleName("M99", "fallback")).toBe("fallback");
  });

  it("covers every technical value M00 and M01 can emit", () => {
    for (const s of STATUS_ORDER) expect(STATUS_META[s].label).not.toBe(s);
    const expected: Record<string, string[]> = {
      indicator_status: ["AVAILABLE", "NOT_IMPLEMENTED", "UNAVAILABLE"],
      catalog_status: ["implemented", "planned", "unknown"],
      lifecycle: ["discovered", "registered", "starting", "running", "degraded", "stopping", "stopped", "failed", "not_deployed"],
      health: ["ok", "degraded", "down", "unknown", "inactive", "unreachable"],
      registration: ["registered", "pending", "rejected", "disabled", "core_unreachable"],
      safety_mode: ["fail_closed", "enforced"],
      criticality: ["critical", "high", "medium", "low"],
      severity: ["info", "warning", "error"],
      event_type: ["core.reachable", "core.unreachable", "module.status_changed", "module.lifecycle", "dashboard.registration", "dashboard.started"],
      indicator_category: ["documental", "vectorial", "cognitivo", "seguridad", "servicios", "recursos"],
      capability: ["core.registry", "core.discovery", "core.lifecycle", "core.contracts", "core.health", "core.correlation", "core.archcheck", "dashboard.overview", "dashboard.events", "dashboard.ui"],
    };
    for (const [group, keys] of Object.entries(expected)) {
      for (const k of keys) expect(label(group as never, k), `${group}.${k}`).not.toBe(k);
    }
  });

  it("never hides unknown values and interpolates parameters", () => {
    expect(label("lifecycle", "brand_new_state")).toBe("brand_new_state");
    expect(label("lifecycle", null)).toBe("—");
    expect(t("events.summary", { events: 3, healthy: 2 })).toBe("3 eventos · 2 módulos operativos");
  });

  it("translates M00 phrases and quotes unknown ones verbatim", () => {
    expect(m00Text("health ok")).toBe("salud correcta");
    expect(m00Text("registered via self-registration")).toBe("registrado por autorregistro");
    expect(m00Text("timeout after 2.0s")).toBe("tiempo de espera agotado (2.0 s)");
    expect(m00Text("http 200")).toBe("HTTP 200");
    expect(m00Text("something new")).toBe("«something new»");
  });

  it("formats numbers and technical indicator values for es-ES", () => {
    expect(formatNumber(42.5)).toBe("42,5");
    expect(indicatorValue("FAIL_CLOSED")).toBe("Bloqueo preventivo");
    expect(indicatorValue("OK")).toBe("Correcta");
    expect(indicatorValue(25)).toBe("25");
  });
});
