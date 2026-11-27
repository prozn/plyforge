// PROTOTYPE, throwaway. State updates shared by all variants.
import { ENGINES, type EngineId, type FormState, type Side, type TestType } from "./model";

export interface Api {
  s: FormState;
  setOverride: (key: string, v: string | undefined) => void;
  setEngine: (side: Side, e: EngineId) => void;
  setRevision: (side: Side, v: string) => void;
  setBench: (side: Side, v: string) => void;
  setPreset: (p: string) => void;
  setType: (t: TestType) => void;
  setTitle: (t: string) => void;
  resetAll: () => void;
}

export function makeApi(s: FormState, set: (f: (s: FormState) => FormState) => void): Api {
  return {
    s,
    setOverride: (key, v) => set((s) => {
      const o = { ...s.overrides };
      if (v === undefined) delete o[key]; else o[key] = v;
      return { ...s, overrides: o };
    }),
    // Changing a side's engine drops that side's Build profile / Network overrides (they belong to the old engine).
    // Changing Dev's engine drops the Preset if the new engine doesn't have it.
    setEngine: (side, e) => set((s) => {
      const o = { ...s.overrides };
      delete o[`${side}.profile`]; delete o[`${side}.network`];
      const preset = side === "dev" && !(ENGINES[e].presets as readonly string[]).includes(s.preset) ? "" : s.preset;
      return { ...s, engine: { ...s.engine, [side]: e }, overrides: o, preset };
    }),
    setRevision: (side, v) => set((s) => ({ ...s, revision: { ...s.revision, [side]: v } })),
    setBench: (side, v) => set((s) => ({ ...s, bench: { ...s.bench, [side]: v } })),
    setPreset: (p) => set((s) => ({ ...s, preset: p })),
    setType: (t) => set((s) => ({ ...s, type: t })),
    setTitle: (t) => set((s) => ({ ...s, title: t })),
    resetAll: () => set((s) => ({ ...s, overrides: {} })),
  };
}
