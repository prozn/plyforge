import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { createDatagenRun } from "@/api/generated";
import type { DatagenRunCreate, Engine } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { inlineLink } from "@/components/ui/link";
import { NativeSelect } from "@/components/ui/native-select";
import { count } from "@/lib/format";
import { BenchField } from "./BenchField";
import { parsePositions } from "./datagenLabels";
import { datagenProfile, profileNamed } from "./engineSettings";
import { Field, PageHeader } from "./Field";
import { FILE_STATE_LABELS } from "./fileLabels";
import { fieldErrors } from "./newTestForm";
import { SchedulingFields } from "./SchedulingFields";
import { Messages } from "./SettingLine";
import { networkLabel } from "./testLabels";
import { useEnginesQuery } from "./useEngines";
import { useNetworksQuery } from "./useNetworks";

// About 5 minutes for one thread of a typical engine, as the API defaults to.
const GAMES_PER_CHUNK = 250;
const MAX_GAMES_PER_CHUNK = 10_000;
// A run starts from these whatever the Engine's defaults, which are its tests'.
const PRIORITY = 0;
const THROUGHPUT = 100;

const FIELDS = [
  "engine",
  "ref",
  "bench",
  "network",
  "build_profile",
  "target_positions",
  "games_per_chunk",
  "extra_args",
  "priority",
  "throughput",
];

/** Creating a Datagen run of an Engine that has a datagen command. */
export function NewDatagenRun() {
  // Archived Engines take no new runs.
  const engines = useEnginesQuery({ archived: false }).data;
  const [chosen, setChosen] = useState<string | null>(null);
  if (engines === undefined) return null;
  const able = engines.filter((engine) => engine.datagen_command !== null);
  const engine = able.find((e) => e.slug === chosen) ?? able[0];
  return (
    <>
      <PageHeader title="New Datagen run" />
      {engine === undefined ? (
        <p className="text-sm">
          No Engine has a datagen command. Set one under Default settings on an Engine's page, from{" "}
          <Link to="/settings/engines" className={inlineLink}>
            Engines
          </Link>
          .
        </p>
      ) : (
        // Each Engine has Revisions, Networks and Build profiles of its own, so another
        // Engine starts the form again.
        <RunForm key={engine.slug} engine={engine} engines={engines} onEngine={setChosen} />
      )}
    </>
  );
}

function RunForm({
  engine,
  engines,
  onEngine,
}: {
  engine: Engine;
  engines: Engine[];
  onEngine: (slug: string) => void;
}) {
  const navigate = useNavigate();
  const networksQuery = useNetworksQuery(engine.slug);
  const networks = networksQuery.data ?? [];
  // The Revision as of leaving its field, to look its Bench up.
  const [gitRef, setGitRef] = useState("");
  const [bench, setBench] = useState("");
  const [target, setTarget] = useState("");
  // Undefined until picked: the server then takes the Engine's own.
  const [profileName, setProfileName] = useState<string>();
  const [network, setNetwork] = useState<string | null>();

  const profile = profileName ? profileNamed(engine, profileName) : datagenProfile(engine);
  const takesNetwork = profile?.network_make_variable !== null;
  const defaultNetwork = networks.find((n) => n.is_default)?.sha256;
  const targetPositions = parsePositions(target);

  const create = useMutation({
    mutationFn: (body: DatagenRunCreate) => createDatagenRun(body),
    onSuccess: (run) => navigate({ to: "/datagen/$runId", params: { runId: run.id } }),
  });
  const problems = fieldErrors(create.error);
  const elsewhere = Object.entries(problems.fields)
    .filter(([field]) => !FIELDS.includes(field))
    .flatMap(([field, messages]) => messages.map((message) => `${field}: ${message}`));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (targetPositions === null) return;
    // Enter submits before a field is left, so take the Revision and Bench as they stand.
    const form = new FormData(event.currentTarget);
    const typedBench = String(form.get("bench")).trim();
    create.mutate({
      engine: engine.slug,
      ref: String(form.get("ref")).trim(),
      ...(typedBench && { bench: Number(typedBench) }),
      ...(profileName !== undefined && { build_profile: profileName }),
      ...(takesNetwork && network !== undefined && { network }),
      target_positions: targetPositions,
      games_per_chunk: Number(form.get("games_per_chunk")),
      extra_args: String(form.get("extra_args")).trim(),
      priority: Number(form.get("priority")),
      throughput: Number(form.get("throughput")),
    });
  }

  const invalid = (field: string) => problems.fields[field] !== undefined;
  return (
    <form onSubmit={submit} className="grid max-w-xl gap-4" aria-label="New Datagen run">
      <Field label="Engine">
        {(id) => (
          <NativeSelect
            id={id}
            value={engine.slug}
            onChange={(event) => onEngine(event.target.value)}
            aria-invalid={invalid("engine")}
          >
            {engines.map((e) => (
              <option key={e.slug} value={e.slug} disabled={e.datagen_command === null}>
                {e.datagen_command === null ? `${e.name} (no datagen command)` : e.name}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={problems.fields.engine} />
      <Field label="Revision" hint="A branch, tag or commit, pinned to its commit now.">
        {(id) => (
          <Input
            id={id}
            name="ref"
            required
            className="font-mono"
            aria-invalid={invalid("ref")}
            onBlur={(event) => setGitRef(event.target.value.trim())}
          />
        )}
      </Field>
      <Messages errors={problems.fields.ref} />
      <BenchField
        label="Bench"
        name="bench"
        engine={engine.slug}
        gitRef={gitRef}
        fork
        value={bench}
        onChange={setBench}
        invalid={invalid("bench")}
      />
      <Messages errors={problems.fields.bench} />
      <Field label="Build profile">
        {(id) => (
          <NativeSelect
            id={id}
            value={profile?.name}
            onChange={(event) => setProfileName(event.target.value)}
            aria-invalid={invalid("build_profile")}
          >
            {engine.build_profiles.map((p) => (
              <option key={p.name} value={p.name}>
                {p.name}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={problems.fields.build_profile} />
      <Field
        label="Network"
        {...(!takesNetwork && { hint: "This Build profile builds without a Network." })}
      >
        {(id) => (
          <NativeSelect
            id={id}
            value={takesNetwork ? ((network === undefined ? defaultNetwork : network) ?? "") : ""}
            disabled={!takesNetwork}
            onChange={(event) => setNetwork(event.target.value || null)}
            aria-invalid={invalid("network")}
          >
            <option value="">None</option>
            {networks
              // A default that lost its file still shows, as the run would be refused for it.
              .filter((n) => n.state === "live" || n.is_default)
              .map((n) => (
                <option key={n.sha256} value={n.sha256}>
                  {n.state === "live"
                    ? networkLabel(n)
                    : `${networkLabel(n)}: ${FILE_STATE_LABELS[n.state]}`}
                </option>
              ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={problems.fields.network} />
      <Messages
        errors={networksQuery.isError ? ["Couldn't load the Engine's Networks."] : undefined}
      />
      <Field
        label="Target positions"
        hint={
          targetPositions === null
            ? "Such as 500M or 1.5B. The run finishes once it has this many."
            : `${count(targetPositions)} positions.`
        }
        {...(target.trim() !== "" &&
          targetPositions === null && { warning: "Type a number, such as 500M or 2,000,000." })}
      >
        {(id) => (
          <Input
            id={id}
            required
            value={target}
            onChange={(event) => setTarget(event.target.value)}
            aria-invalid={invalid("target_positions")}
          />
        )}
      </Field>
      <Messages errors={problems.fields.target_positions} />
      <Field
        label="Games per Chunk"
        hint="What a worker's thread plays and uploads at a time. Aim for a few minutes; it can't be changed later."
      >
        {(id) => (
          <Input
            id={id}
            name="games_per_chunk"
            type="number"
            min={1}
            max={MAX_GAMES_PER_CHUNK}
            required
            defaultValue={GAMES_PER_CHUNK}
            aria-invalid={invalid("games_per_chunk")}
          />
        )}
      </Field>
      <Messages errors={problems.fields.games_per_chunk} />
      <Field label="Extra arguments" hint="For the Engine's datagen command. Starts as its own.">
        {(id) => (
          <Input
            id={id}
            name="extra_args"
            defaultValue={engine.datagen_extra_args}
            className="font-mono"
            aria-invalid={invalid("extra_args")}
          />
        )}
      </Field>
      <Messages errors={problems.fields.extra_args} />
      <SchedulingFields priority={PRIORITY} throughput={THROUGHPUT} errors={problems.fields} />
      <Messages errors={[...problems.rest, ...elsewhere]} />
      <Button
        type="submit"
        className="justify-self-start"
        disabled={create.isPending || networksQuery.data === undefined}
      >
        Create Datagen run
      </Button>
    </form>
  );
}
