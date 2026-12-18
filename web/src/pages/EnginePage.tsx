import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { ApiProblem } from "@/api/fetcher";
import {
  addOwner,
  archiveEngine,
  createBuildProfile,
  deleteBuildProfile,
  getGetEngineQueryKey,
  getListEnginesQueryKey,
  removeCredential,
  removeFork,
  removeOwner,
  setCredential,
  setFork,
  unarchiveEngine,
  updateBuildProfile,
  updateEngine,
  useGetEngine,
  useListTests,
} from "@/api/generated";
import type { BuildProfile, Engine, EngineUpdate } from "@/api/generated/model";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { itemLink } from "@/components/ui/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { count } from "@/lib/format";
import { cn } from "@/lib/utils";
import { FormError } from "./AuthCard";
import { CredentialFields } from "./CredentialFields";
import { EngineBadges } from "./EngineBadges";
import { EngineDefaults, Presets } from "./EngineDefaults";
import { EnginePagePrototype } from "./EnginePage.prototype";
import {
  compilersLabel,
  makeCommand,
  mayEditEngine,
  mayRemoveOwner,
  needsConfirming,
  requiresLabel,
  testCountsLabel,
} from "./engineSettings";
import { Field } from "./Field";
import { Networks } from "./Networks";
import { draftOf, NEW_PROFILE, ProfileFields, profileBody } from "./ProfileFields";
import { engineDetailsPath, enginesPath } from "./settingsSections";
import { stateLabel } from "./testLabels";
import { lockedSettings } from "./testSettings";

const appRoute = getRouteApi("/_app");

/**
 * One long page about an Engine: its repository and forks, recent tests, Build profiles,
 * Networks, test defaults and Presets, and Owners. An archived Engine is read-only, apart from
 * Unarchive and deleting its Networks.
 */
export function EnginePage({ slug }: { slug: string }) {
  const { me } = appRoute.useRouteContext();
  const navigate = useNavigate();
  const engine = useGetEngine(slug);
  const renamed = engine.data !== undefined && engine.data.slug !== slug;

  // An old slug redirects to the Engine under its slug now.
  useEffect(() => {
    if (renamed && engine.data) {
      void navigate({
        to: engineDetailsPath(me !== null),
        params: { slug: engine.data.slug },
        replace: true,
      });
    }
  }, [renamed, engine.data, me, navigate]);

  if (engine.error instanceof ApiProblem && engine.error.status === 404) {
    return <p className="text-muted-foreground text-sm">No Engine is called {slug}.</p>;
  }
  if (!engine.data) return null;
  if (import.meta.env.DEV) return <EnginePagePrototype engine={engine.data} />;
  return <EngineDetails engine={engine.data} />;
}

/** Shows a mutation's result on the page and in the Engines list. */
export function useEngineMutation<T>(engine: Engine, call: (value: T) => Promise<Engine>) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: call,
    onSuccess: async (updated) => {
      queryClient.setQueryData(getGetEngineQueryKey(updated.slug), updated);
      await queryClient.invalidateQueries({ queryKey: getListEnginesQueryKey() });
      if (updated.slug !== engine.slug) {
        await navigate({
          to: "/settings/engines/$slug",
          params: { slug: updated.slug },
          replace: true,
        });
      }
    },
  });
}

function EngineDetails({ engine }: { engine: Engine }) {
  const { me } = appRoute.useRouteContext();
  const archived = engine.archived_at !== null;
  const canEdit = me !== null && mayEditEngine(engine, me);
  const editable = canEdit && !archived;
  // An Owner who isn't an approver keeps the priority and throughput an approver set.
  const layerAccess = { editable, locked: lockedSettings(me) };
  const [editing, setEditing] = useState(false);
  const archive = useEngineMutation(engine, (on: boolean) =>
    on ? archiveEngine(engine.slug) : unarchiveEngine(engine.slug),
  );

  return (
    <div className="grid max-w-5xl grid-cols-[minmax(0,1fr)] gap-6">
      <Link to={enginesPath(me !== null)} className={cn(itemLink, "text-muted-foreground text-sm")}>
        ← Engines
      </Link>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h1 className="min-w-0 text-2xl font-semibold tracking-tight [overflow-wrap:anywhere]">
            {engine.name}
          </h1>
          <EngineBadges engine={engine} />
        </div>
        <div className="flex flex-wrap gap-2">
          {me && !archived && (
            <Link to="/tests/new" search={{ engine: engine.slug }} className={buttonVariants()}>
              New test
            </Link>
          )}
          {editable && (
            <Button variant="outline" onClick={() => setEditing(!editing)}>
              {editing ? "Close" : "Edit"}
            </Button>
          )}
          {canEdit && (
            <Button
              variant="outline"
              disabled={archive.isPending}
              onClick={() => {
                if (
                  archived ||
                  window.confirm(
                    `Archive ${engine.name}? It leaves the test form and becomes read-only; its tests stay.`,
                  )
                ) {
                  archive.mutate(!archived);
                }
              }}
            >
              {archived ? "Unarchive" : "Archive"}
            </Button>
          )}
        </div>
      </div>
      <FormError error={archive.error} />
      <p className="text-muted-foreground text-sm">
        {testCountsLabel(engine.tests)} · owners {engine.owners.join(", ")}
      </p>
      {editing && editable && <EngineSettings engine={engine} onDone={() => setEditing(false)} />}
      <div className="grid gap-6 md:grid-cols-2">
        <Panel title="Repository">
          <Repository engine={engine} editable={editable} />
        </Panel>
        <Panel title="Recent tests">
          <RecentTests engine={engine} />
        </Panel>
      </div>
      <Panel title="Build profiles">
        <Profiles engine={engine} editable={editable} />
      </Panel>
      <Panel title="Networks">
        <Networks engine={engine} editable={editable} deletable={canEdit} />
      </Panel>
      <Panel title="Test defaults">
        <EngineDefaults engine={engine} access={layerAccess} />
      </Panel>
      <Panel title="Presets">
        <Presets engine={engine} access={layerAccess} />
      </Panel>
      <Panel title="Owners">
        <Owners engine={engine} editable={editable} />
      </Panel>
    </div>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>{title}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid gap-1 sm:grid-cols-[8rem_1fr] sm:gap-3">
      <dt className="text-muted-foreground text-sm">{label}</dt>
      <dd className="min-w-0 text-sm">{children}</dd>
    </div>
  );
}

/** The Engine's name, slug, repo URL, default Base ref and Reference NPS. */
function EngineSettings({ engine, onDone }: { engine: Engine; onDone: () => void }) {
  return (
    <Panel title="Edit Engine">
      <EngineSettingsForm engine={engine} onDone={onDone} />
    </Panel>
  );
}

// PROTOTYPE: the form alone, so the Repository panel can turn into it.
export function EngineSettingsForm({
  engine,
  onDone,
  onCancel,
}: {
  engine: Engine;
  onDone: () => void;
  onCancel?: () => void;
}) {
  const mutation = useEngineMutation(engine, (body: EngineUpdate) =>
    updateEngine(engine.slug, body),
  );

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate(
      {
        name: String(form.get("name")),
        slug: String(form.get("slug")),
        repo_url: String(form.get("repo_url")),
        default_base_ref: String(form.get("default_base_ref")),
        reference_nps: Number(form.get("reference_nps")),
      },
      { onSuccess: onDone },
    );
  }

  return (
    <form onSubmit={submit} className="grid gap-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          {(id) => <Input id={id} name="name" required maxLength={64} defaultValue={engine.name} />}
        </Field>
        <Field label="Slug" hint="Its URLs. The old slug keeps leading here.">
          {(id) => (
            <Input
              id={id}
              name="slug"
              required
              pattern="[a-z0-9]+(-[a-z0-9]+)*"
              defaultValue={engine.slug}
              className="font-mono"
            />
          )}
        </Field>
        <Field
          label="Repository URL"
          hint="The canonical URL, from any git host. Another host drops the read credential."
        >
          {(id) => (
            <Input
              id={id}
              name="repo_url"
              required
              defaultValue={engine.repo_url ?? undefined}
              className="font-mono"
            />
          )}
        </Field>
        <Field label="Default Base ref">
          {(id) => (
            <Input
              id={id}
              name="default_base_ref"
              required
              defaultValue={engine.default_base_ref}
              className="font-mono"
            />
          )}
        </Field>
        <Field label="Reference NPS" hint="Used by profiles that don't set their own.">
          {(id) => (
            <Input
              id={id}
              name="reference_nps"
              type="number"
              min={1}
              required
              defaultValue={engine.reference_nps}
            />
          )}
        </Field>
      </div>
      <FormError error={mutation.error} />
      <div className="flex gap-2">
        <Button type="submit" disabled={mutation.isPending}>
          Save
        </Button>
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

export function Repository({ engine, editable }: { engine: Engine; editable: boolean }) {
  const { me } = appRoute.useRouteContext();
  return (
    <dl className="grid gap-3">
      <Row label="Repository">
        <span className="font-mono text-xs break-all">
          {engine.repo_url ?? "Private repository"}
        </span>
      </Row>
      <Row label="Default Base">
        <span className="font-mono text-xs">{engine.default_base_ref}</span>
      </Row>
      <Row label="Reference NPS">{count(engine.reference_nps)}</Row>
      {me && (
        <Row label="Read credential">
          <Credential engine={engine} editable={editable} />
        </Row>
      )}
      {engine.repo_url !== null && (
        <Row label="Forks">
          <Forks engine={engine} />
        </Row>
      )}
    </dl>
  );
}

/** Whether a credential is set and when; never the credential itself. */
function Credential({ engine, editable }: { engine: Engine; editable: boolean }) {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const save = useEngineMutation(engine, (confirm: boolean) =>
    setCredential(engine.slug, { credential: value, confirm_unverified: confirm }),
  );
  const remove = useEngineMutation(engine, () => removeCredential(engine.slug));
  const confirming = needsConfirming(save.error);
  const set = engine.credential_set_at;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    save.mutate(confirming, {
      onSuccess: () => {
        setOpen(false);
        setValue("");
      },
    });
  }

  return (
    <div className="grid gap-2">
      <p>
        {set === null ? (
          <span className="text-muted-foreground">None (public repo)</span>
        ) : (
          <>Set · changed {set.slice(0, 10)}</>
        )}
        {editable && !open && (
          <>
            {" · "}
            <button type="button" className="underline" onClick={() => setOpen(true)}>
              {set === null ? "Add credential" : "Replace"}
            </button>
            {set !== null && (
              <>
                {" · "}
                <button
                  type="button"
                  className="underline"
                  disabled={remove.isPending}
                  onClick={() => {
                    if (
                      window.confirm(
                        "Remove the read credential? Builds of a private repo will fail.",
                      )
                    ) {
                      remove.mutate(undefined);
                    }
                  }}
                >
                  Remove
                </button>
              </>
            )}
          </>
        )}
      </p>
      {open && (
        <form onSubmit={submit} className="grid gap-2">
          <CredentialFields
            value={value}
            onChange={setValue}
            confirming={confirming}
            hint="A token that can read the repo; workers receive it with their Batches."
          />
          {!confirming && <FormError error={save.error} />}
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={save.isPending || value === ""}>
              {confirming ? "Save anyway" : "Save"}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      <FormError error={remove.error} />
    </div>
  );
}

/** Every member's fork, and the viewer's own, which their Dev Revisions come from. */
function Forks({ engine }: { engine: Engine }) {
  const { me } = appRoute.useRouteContext();
  const mine = engine.forks.find((fork) => fork.username === me?.username);
  const [open, setOpen] = useState(false);
  const save = useEngineMutation(engine, (url: string) => setFork(engine.slug, { url }));
  const remove = useEngineMutation(engine, () => removeFork(engine.slug));
  const archived = engine.archived_at !== null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const url = String(new FormData(event.currentTarget).get("url"));
    save.mutate(url, { onSuccess: () => setOpen(false) });
  }

  return (
    <div className="grid gap-2">
      {engine.forks.length === 0 ? (
        <p className="text-muted-foreground">None</p>
      ) : (
        <ul className="grid gap-1">
          {engine.forks.map((fork) => (
            <li key={fork.username} className="font-mono text-xs break-all">
              {fork.username}: {fork.url}
            </li>
          ))}
        </ul>
      )}
      {me && !archived && !open && (
        <p>
          <button type="button" className="underline" onClick={() => setOpen(true)}>
            {mine ? "Change your fork" : "Add your fork"}
          </button>
          {mine && (
            <>
              {" · "}
              <button
                type="button"
                className="underline"
                disabled={remove.isPending}
                onClick={() => remove.mutate(undefined)}
              >
                Remove your fork
              </button>
            </>
          )}
        </p>
      )}
      {me && open && (
        <form onSubmit={submit} className="grid gap-2">
          <Field label="Your fork" hint="Your Dev Revisions come from it when it has them.">
            {(id) => (
              <Input id={id} name="url" required defaultValue={mine?.url} className="font-mono" />
            )}
          </Field>
          <FormError error={save.error} />
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={save.isPending}>
              {save.isPending ? "Cloning…" : "Save"}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      <FormError error={remove.error} />
    </div>
  );
}

function RecentTests({ engine }: { engine: Engine }) {
  const tests = useListTests({ engine: engine.slug, limit: 8 });
  const items = tests.data?.items ?? [];
  if (tests.data && items.length === 0) {
    return <p className="text-muted-foreground text-sm">No tests yet.</p>;
  }
  return (
    <ul className="grid gap-1 text-sm">
      {items.map((test) => (
        <li key={test.id} className="flex justify-between gap-3">
          <Link
            to="/tests/$testId"
            params={{ testId: test.id }}
            className={cn(itemLink, "truncate font-mono text-xs")}
          >
            {test.dev.ref} vs {test.base.ref}
          </Link>
          <span className="text-muted-foreground shrink-0">{stateLabel(test)}</span>
        </li>
      ))}
    </ul>
  );
}

export function Profiles({
  engine,
  editable,
  adding,
  onAddDone,
}: {
  engine: Engine;
  editable: boolean;
  // PROTOTYPE: when given, the heading's "Add profile" opens the form above the table.
  adding?: boolean;
  onAddDone?: () => void;
}) {
  // The profile being edited, by name, or "" for a new one.
  const [ownEditing, setEditing] = useState<string | null>(null);
  const controlled = adding !== undefined;
  const editing = controlled && adding ? "" : ownEditing;
  const done = () => {
    setEditing(null);
    onAddDone?.();
  };
  const makeDefault = useEngineMutation(engine, (name: string) =>
    updateBuildProfile(engine.slug, name, { is_default: true }),
  );
  const remove = useEngineMutation(engine, (name: string) => deleteBuildProfile(engine.slug, name));
  const editedProfile = engine.build_profiles.find((p) => p.name === editing);

  return (
    <div className="grid gap-4">
      {controlled && editable && editing !== null && (
        <ProfileForm key={editing} engine={engine} profile={editedProfile} onDone={done} />
      )}
      <div className="overflow-x-auto">
        <Table className="min-w-[44rem]">
          <TableHeader>
            <TableRow>
              <TableHead>Profile</TableHead>
              <TableHead>Build</TableHead>
              <TableHead>Compilers</TableHead>
              <TableHead>Requires</TableHead>
              <TableHead className="text-right">Reference NPS</TableHead>
              <TableHead>Bench check</TableHead>
              {editable && <TableHead />}
            </TableRow>
          </TableHeader>
          <TableBody>
            {engine.build_profiles.map((profile) => (
              <TableRow key={profile.name}>
                <TableCell className="font-medium">
                  {profile.name}
                  {profile.is_default && (
                    <span className="text-muted-foreground ml-1 text-xs">default</span>
                  )}
                </TableCell>
                <TableCell className="font-mono text-xs">{makeCommand(profile)}</TableCell>
                <TableCell className="text-xs">{compilersLabel(profile.compilers)}</TableCell>
                <TableCell className="text-muted-foreground text-xs">
                  {requiresLabel(profile)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {profile.reference_nps === null ? (
                    <span className="text-muted-foreground">
                      {count(engine.reference_nps)} (Engine's)
                    </span>
                  ) : (
                    count(profile.reference_nps)
                  )}
                </TableCell>
                <TableCell>{profile.check_bench ? "On" : "Off"}</TableCell>
                {editable && (
                  <TableCell className="space-x-3 text-right text-xs whitespace-nowrap">
                    <button
                      type="button"
                      className="underline"
                      onClick={() => setEditing(profile.name)}
                    >
                      Edit
                    </button>
                    {!profile.is_default && (
                      <>
                        <button
                          type="button"
                          className="underline"
                          onClick={() => makeDefault.mutate(profile.name)}
                        >
                          Make default
                        </button>
                        <button
                          type="button"
                          className="underline"
                          onClick={() => {
                            if (window.confirm(`Delete the Build profile ${profile.name}?`)) {
                              remove.mutate(profile.name);
                            }
                          }}
                        >
                          Delete
                        </button>
                      </>
                    )}
                  </TableCell>
                )}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <FormError error={makeDefault.error ?? remove.error} />
      {!controlled && editable && editing === null && (
        <div>
          <Button variant="outline" size="sm" onClick={() => setEditing("")}>
            Add profile
          </Button>
        </div>
      )}
      {!controlled && editable && editing !== null && (
        <ProfileForm
          key={editing}
          engine={engine}
          profile={editedProfile}
          onDone={() => setEditing(null)}
        />
      )}
    </div>
  );
}

/** Adding a Build profile, or editing `profile`. */
function ProfileForm({
  engine,
  profile,
  onDone,
}: {
  engine: Engine;
  profile: BuildProfile | undefined;
  onDone: () => void;
}) {
  const [name, setName] = useState(profile?.name ?? "");
  const [draft, setDraft] = useState(profile ? draftOf(profile) : NEW_PROFILE);
  const mutation = useEngineMutation(engine, () =>
    profile
      ? updateBuildProfile(engine.slug, profile.name, { name, ...profileBody(draft) })
      : createBuildProfile(engine.slug, { name, ...profileBody(draft) }),
  );

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    mutation.mutate(undefined, { onSuccess: onDone });
  }

  return (
    <form onSubmit={submit} className="bg-card grid gap-4 rounded-md border p-4">
      <h3 className="text-sm font-semibold">
        {profile ? `Edit ${profile.name}` : "New Build profile"}
      </h3>
      <Field label="Name" hint="Such as release or tune.">
        {(id) => (
          <Input
            id={id}
            required
            maxLength={64}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        )}
      </Field>
      <ProfileFields draft={draft} onChange={setDraft} />
      <FormError error={mutation.error} />
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={mutation.isPending}>
          Save
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

export function Owners({ engine, editable }: { engine: Engine; editable: boolean }) {
  const { me } = appRoute.useRouteContext();
  const add = useEngineMutation(engine, (username: string) => addOwner(engine.slug, { username }));
  const remove = useEngineMutation(engine, (username: string) =>
    removeOwner(engine.slug, username),
  );
  const archived = engine.archived_at !== null;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const username = String(new FormData(formElement).get("username")).trim();
    add.mutate(username, { onSuccess: () => formElement.reset() });
  }

  return (
    <div className="grid gap-3">
      <ul className="flex flex-wrap items-center gap-2 text-sm">
        {engine.owners.map((owner, index) => (
          <li key={owner} className="bg-muted flex items-center gap-1 rounded-full px-2.5 py-0.5">
            {owner}
            {index === 0 && <span className="text-muted-foreground text-xs">(first)</span>}
            {!archived && mayRemoveOwner(engine, owner, me) && (
              <button
                type="button"
                aria-label={`Remove ${owner}`}
                className="text-muted-foreground hover:text-foreground ml-1"
                onClick={() => {
                  if (window.confirm(`Stop ${owner} owning ${engine.name}?`)) remove.mutate(owner);
                }}
              >
                ×
              </button>
            )}
          </li>
        ))}
      </ul>
      {editable && (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <Field label="Add co-owner">
            {(id) => <Input id={id} name="username" required className="w-48" />}
          </Field>
          <Button type="submit" size="sm" disabled={add.isPending}>
            Add
          </Button>
        </form>
      )}
      <FormError error={add.error ?? remove.error} />
    </div>
  );
}
