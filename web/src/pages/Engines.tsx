import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  createEngine,
  type Engine,
  type EngineCreate,
  getListEnginesQueryKey,
  useListEngines,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FormError } from "./AuthCard";
import { CredentialFields } from "./CredentialFields";
import { EngineBadges } from "./EngineBadges";
import { needsConfirming, testCountsLabel } from "./engineSettings";
import { Field, PageHeader } from "./Field";
import { NEW_PROFILE, ProfileFields, profileBody } from "./ProfileFields";

/** The Engines list, with archived Engines behind "Show archived", and registering one. */
export function Engines() {
  const engines = useListEngines({ limit: 200 });
  const [showArchived, setShowArchived] = useState(false);
  const [registering, setRegistering] = useState(false);
  const items = engines.data?.items ?? [];
  const archived = items.filter((engine) => engine.archived_at !== null);
  const shown = showArchived ? items : items.filter((engine) => engine.archived_at === null);

  return (
    <>
      <PageHeader title="Engines">
        <Button onClick={() => setRegistering(!registering)} variant="outline">
          {registering ? "Close" : "Register Engine"}
        </Button>
      </PageHeader>
      {registering && <RegisterEngine />}
      {engines.data && items.length === 0 && (
        <p className="text-muted-foreground text-sm">No Engines yet. Register one to start.</p>
      )}
      {shown.length > 0 && (
        <div className="overflow-x-auto">
          <Table className="min-w-[48rem]">
            <TableHeader>
              <TableRow>
                <TableHead>Engine</TableHead>
                <TableHead>Repository</TableHead>
                <TableHead>Owners</TableHead>
                <TableHead>Build profiles</TableHead>
                <TableHead>Tests</TableHead>
                <TableHead>Last test</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((engine) => (
                <EngineRow key={engine.slug} engine={engine} />
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {archived.length > 0 && (
        <Button variant="ghost" size="sm" onClick={() => setShowArchived(!showArchived)}>
          {showArchived ? "Hide archived" : `Show archived (${archived.length})`}
        </Button>
      )}
    </>
  );
}

function EngineRow({ engine }: { engine: Engine }) {
  return (
    <TableRow className={engine.archived_at === null ? undefined : "opacity-60"}>
      <TableCell className="font-medium">
        <Link to="/engines/$slug" params={{ slug: engine.slug }} className="hover:underline">
          {engine.name}
        </Link>
      </TableCell>
      <TableCell className="font-mono text-xs break-all">
        {engine.repo_url}
        {engine.credential_set_at !== null && (
          <span title="Private repo, read with a credential" role="img" aria-label="Private">
            {" "}
            🔒
          </span>
        )}
      </TableCell>
      <TableCell>{engine.owners.join(", ")}</TableCell>
      <TableCell className="text-muted-foreground">
        {engine.build_profiles.map((p) => p.name).join(", ")}
      </TableCell>
      <TableCell className="tabular-nums">{testCountsLabel(engine.tests)}</TableCell>
      <TableCell className="text-muted-foreground">
        {engine.tests.last_created_at?.slice(0, 10) ?? "–"}
      </TableCell>
      <TableCell>
        <EngineBadges engine={engine} />
      </TableCell>
    </TableRow>
  );
}

/** Registering an Engine: its repo, default Base ref, Reference NPS and default profile. */
function RegisterEngine() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [profile, setProfile] = useState(NEW_PROFILE);
  const [credential, setCredential] = useState("");
  const mutation = useMutation({
    mutationFn: (body: EngineCreate) => createEngine(body),
    onSuccess: async (engine) => {
      await queryClient.invalidateQueries({ queryKey: getListEnginesQueryKey() });
      await navigate({ to: "/engines/$slug", params: { slug: engine.slug } });
    },
  });
  const confirming = needsConfirming(mutation.error);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const { reference_nps: _profileNps, ...build } = profileBody(profile);
    mutation.mutate({
      name: String(form.get("name")),
      repo_url: String(form.get("repo_url")),
      default_base_ref: String(form.get("default_base_ref")),
      reference_nps: Number(form.get("reference_nps")),
      ...build,
      credential: credential || null,
      confirm_unverified: confirming,
    });
  }

  return (
    <Card className="mb-6">
      <CardHeader>
        <CardTitle>
          <h2>Register an Engine</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name">
              {(id) => <Input id={id} name="name" required maxLength={64} />}
            </Field>
            <Field label="Repository URL" hint="Any git URL the instance can clone.">
              {(id) => (
                <Input
                  id={id}
                  name="repo_url"
                  required
                  placeholder="https://github.com/you/engine"
                />
              )}
            </Field>
            <Field label="Default Base ref">
              {(id) => <Input id={id} name="default_base_ref" required defaultValue="main" />}
            </Field>
            <Field
              label="Reference NPS"
              hint="The bench speed time controls are scaled to, per game slot."
            >
              {(id) => (
                <Input
                  id={id}
                  name="reference_nps"
                  type="number"
                  required
                  min={1}
                  defaultValue={1_000_000}
                />
              )}
            </Field>
          </div>
          <CredentialFields
            value={credential}
            onChange={setCredential}
            confirming={confirming}
            hint="Only for a private repo. Leave blank for a public one."
          />
          <h3 className="text-sm font-semibold">Default Build profile</h3>
          <ProfileFields draft={profile} onChange={setProfile} referenceNps={false} />
          {!confirming && <FormError error={mutation.error} />}
          <Button type="submit" disabled={mutation.isPending}>
            {mutation.isPending ? "Cloning…" : confirming ? "Register anyway" : "Register Engine"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
