import { useId } from "react";
import {
  type AcceptedCompiler,
  type BuildProfile,
  Compiler,
  CpuFlag,
  OperatingSystem,
} from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { parseMakeWords } from "./engineSettings";
import { Field } from "./Field";

/** A Build profile as the form holds it; blank Reference NPS falls back to the Engine's.
 * `network` says whether a worker sets a make variable to the Network's path; the name
 * typed stays while "none" is chosen, in case the choice is undone. */
export type ProfileDraft = {
  build_dir: string;
  make_targets: string;
  make_variables: string;
  network: "variable" | "none";
  network_make_variable: string;
  compilers: AcceptedCompiler[];
  cpu_flags: CpuFlag[];
  oses: OperatingSystem[];
  reference_nps: string;
  check_bench: boolean;
};

/** The make variable most engines read their network's path from. */
const DEFAULT_NETWORK_MAKE_VARIABLE = "EVALFILE";

export const NEW_PROFILE: ProfileDraft = {
  build_dir: ".",
  make_targets: "",
  make_variables: "",
  network: "variable",
  network_make_variable: DEFAULT_NETWORK_MAKE_VARIABLE,
  compilers: [
    { compiler: "gcc", min_version: null },
    { compiler: "clang", min_version: null },
  ],
  cpu_flags: [],
  oses: [],
  reference_nps: "",
  check_bench: true,
};

export function draftOf(profile: BuildProfile): ProfileDraft {
  return {
    build_dir: profile.build_dir,
    make_targets: profile.make_targets.join(" "),
    make_variables: profile.make_variables.join(" "),
    network: profile.network_make_variable === null ? "none" : "variable",
    network_make_variable: profile.network_make_variable ?? DEFAULT_NETWORK_MAKE_VARIABLE,
    compilers: profile.compilers,
    cpu_flags: profile.cpu_flags,
    oses: profile.oses,
    reference_nps: profile.reference_nps === null ? "" : String(profile.reference_nps),
    check_bench: profile.check_bench,
  };
}

/** The draft as the API takes it. */
export function profileBody(draft: ProfileDraft) {
  return {
    build_dir: draft.build_dir,
    make_targets: parseMakeWords(draft.make_targets),
    make_variables: parseMakeWords(draft.make_variables),
    network_make_variable: draft.network === "none" ? null : draft.network_make_variable,
    compilers: draft.compilers.map((c) => ({
      compiler: c.compiler,
      min_version: c.min_version?.trim() || null,
    })),
    cpu_flags: draft.cpu_flags,
    oses: draft.oses,
    reference_nps: draft.reference_nps === "" ? null : Number(draft.reference_nps),
    check_bench: draft.check_bench,
  };
}

const COMPILERS = Object.values(Compiler);
const CPU_FLAGS = Object.values(CpuFlag);
const OSES = Object.values(OperatingSystem);
const OS_LABELS: Record<OperatingSystem, string> = {
  linux: "Linux",
  macos: "macOS",
  windows: "Windows",
};

function toggled<T>(values: T[], value: T, on: boolean): T[] {
  return on ? [...values.filter((v) => v !== value), value] : values.filter((v) => v !== value);
}

/**
 * How a Build profile builds and what it needs of a worker. `referenceNps` shows the
 * Reference NPS field, which registering an Engine sets on the Engine instead.
 */
export function ProfileFields({
  draft,
  onChange,
  referenceNps = true,
}: {
  draft: ProfileDraft;
  onChange: (draft: ProfileDraft) => void;
  referenceNps?: boolean;
}) {
  const set = (changes: Partial<ProfileDraft>) => onChange({ ...draft, ...changes });
  const checkId = useId();
  const networkId = useId();
  return (
    <div className="grid gap-4">
      <Field label="Build directory" hint="Where make runs, relative to the repository.">
        {(id) => (
          <Input
            id={id}
            required
            value={draft.build_dir}
            onChange={(event) => set({ build_dir: event.target.value })}
            className="font-mono"
          />
        )}
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field
          label="Make targets"
          hint="Words such as profile-build; empty runs the default target. Must still write the binary named by EXE."
        >
          {(id) => (
            <Input
              id={id}
              value={draft.make_targets}
              onChange={(event) => set({ make_targets: event.target.value })}
              className="font-mono"
            />
          )}
        </Field>
        <Field label="Make variables" hint="NAME=value words, such as TUNE=1.">
          {(id) => (
            <Input
              id={id}
              value={draft.make_variables}
              onChange={(event) => set({ make_variables: event.target.value })}
              className="font-mono"
            />
          )}
        </Field>
      </div>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Network</legend>
        <p className="text-muted-foreground text-xs">
          How a worker tells make where the test's Network is.
        </p>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-1.5">
            <input
              type="radio"
              name={networkId}
              checked={draft.network === "variable"}
              onChange={() => set({ network: "variable" })}
            />
            Set the make variable
          </label>
          <Input
            aria-label="Network make variable"
            required={draft.network === "variable"}
            disabled={draft.network === "none"}
            pattern="[A-Za-z_][A-Za-z0-9_]*"
            title="A make variable name, such as EVALFILE."
            value={draft.network_make_variable}
            onChange={(event) => set({ network_make_variable: event.target.value })}
            className="w-40 font-mono"
          />
          <span className="text-muted-foreground text-xs">to its path</span>
        </div>
        <label className="flex items-center gap-1.5 text-sm">
          <input
            type="radio"
            name={networkId}
            checked={draft.network === "none"}
            onChange={() => set({ network: "none" })}
          />
          None: the engine bundles or downloads its own network
        </label>
      </fieldset>
      <CompilersField compilers={draft.compilers} onChange={(compilers) => set({ compilers })} />
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Required CPU flags</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          {CPU_FLAGS.map((flag) => (
            <label key={flag} className="flex items-center gap-1.5 font-mono text-xs">
              <input
                type="checkbox"
                checked={draft.cpu_flags.includes(flag)}
                onChange={(event) =>
                  set({ cpu_flags: toggled(draft.cpu_flags, flag, event.target.checked) })
                }
              />
              {flag}
            </label>
          ))}
        </div>
      </fieldset>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Operating systems</legend>
        <div className="flex flex-wrap gap-4 text-sm">
          {OSES.map((os) => (
            <label key={os} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={draft.oses.includes(os)}
                onChange={(event) => set({ oses: toggled(draft.oses, os, event.target.checked) })}
              />
              {OS_LABELS[os]}
            </label>
          ))}
        </div>
        <p className="text-muted-foreground text-xs">None ticked allows any.</p>
      </fieldset>
      {referenceNps && (
        <Field label="Reference NPS" hint="Blank uses the Engine's.">
          {(id) => (
            <Input
              id={id}
              type="number"
              min={1}
              value={draft.reference_nps}
              onChange={(event) => set({ reference_nps: event.target.value })}
            />
          )}
        </Field>
      )}
      <div className="flex items-start gap-2">
        <input
          id={checkId}
          type="checkbox"
          checked={draft.check_bench}
          onChange={(event) => set({ check_bench: event.target.checked })}
          className="mt-0.5 size-4"
        />
        <div className="grid gap-1">
          <Label htmlFor={checkId}>Check bench against the commit</Label>
          <p className="text-muted-foreground text-xs">
            Tests then need each side's bench, typed or from its commit's Bench: line. Off, the
            first bench a worker reports is the one expected.
          </p>
        </div>
      </div>
    </div>
  );
}

/** Accepted compilers in order of preference, each with an optional minimum version. */
function CompilersField({
  compilers,
  onChange,
}: {
  compilers: AcceptedCompiler[];
  onChange: (compilers: AcceptedCompiler[]) => void;
}) {
  const unused = COMPILERS.filter((name) => !compilers.some((c) => c.compiler === name));
  const replace = (index: number, compiler: AcceptedCompiler) =>
    onChange(compilers.map((c, i) => (i === index ? compiler : c)));
  const moveUp = (index: number) => {
    const before = compilers[index - 1];
    const current = compilers[index];
    if (before === undefined || current === undefined) return;
    onChange([...compilers.slice(0, index - 1), current, before, ...compilers.slice(index + 1)]);
  };
  return (
    <fieldset className="grid gap-2">
      <legend className="text-sm font-medium">Compilers</legend>
      <p className="text-muted-foreground text-xs">
        In order of preference: a worker builds with the first it has.
      </p>
      <ol className="grid gap-2">
        {compilers.map((compiler, index) => (
          <li key={compiler.compiler} className="flex items-center gap-2">
            <span className="text-muted-foreground w-4 text-xs tabular-nums">{index + 1}.</span>
            <NativeSelect
              aria-label={`Compiler ${index + 1}`}
              value={compiler.compiler}
              onChange={(event) => {
                const chosen = COMPILERS.find((name) => name === event.target.value);
                if (chosen) replace(index, { ...compiler, compiler: chosen });
              }}
              className="w-28"
            >
              {[compiler.compiler, ...unused].map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </NativeSelect>
            <Input
              aria-label={`Minimum ${compiler.compiler} version`}
              placeholder="any version"
              value={compiler.min_version ?? ""}
              onChange={(event) => replace(index, { ...compiler, min_version: event.target.value })}
              className="w-32 font-mono"
            />
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={index === 0}
              onClick={() => moveUp(index)}
              aria-label={`Prefer ${compiler.compiler}`}
            >
              ↑
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={compilers.length === 1}
              onClick={() => onChange(compilers.filter((_, i) => i !== index))}
              aria-label={`Remove ${compiler.compiler}`}
            >
              ×
            </Button>
          </li>
        ))}
      </ol>
      {unused.length > 0 && (
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() =>
              onChange([...compilers, { compiler: unused[0] ?? Compiler.gcc, min_version: null }])
            }
          >
            Add compiler
          </Button>
        </div>
      )}
    </fieldset>
  );
}
