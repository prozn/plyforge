import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  getListNetworksQueryKey,
  getUploadNetworkUrl,
  listNetworks,
  setDefaultNetwork,
  useListNetworks,
} from "@/api/generated";
import type { Engine, Network } from "@/api/generated/model";
import { uploadFile } from "@/api/upload";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { FormError } from "./AuthCard";
import { Field } from "./Field";
import { FILE_STATE_LABELS, shortHash, sizeLabel } from "./fileLabels";
import { Pager } from "./Pager";

const PAGE_SIZE = 50;
// The most Networks the API returns at once.
const MOST = 200;
const NONE: readonly Network[] = [];

function Badge({ children }: { children: string }) {
  return (
    <span className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-xs">{children}</span>
  );
}

/** What the form says once an upload is saved: a file the Engine already has keeps its
 * Network, which is live again if it was deleted or missing. */
function uploadedMessage(saved: Pick<Network, "name">, status: number): string {
  if (status !== 200) return `Added ${saved.name}.`;
  return `This file is already the Network ${saved.name}, which is live again if it was deleted or missing.`;
}

/**
 * The Engine's Networks: live and missing ones in a table, where its Owners and approvers
 * choose the default and upload more, and deleted ones apart, which nothing may choose.
 */
export function Networks({ engine, editable }: { engine: Engine; editable: boolean }) {
  const [offset, setOffset] = useState(0);
  const networks = useListNetworks(
    engine.slug,
    { deleted: false, limit: PAGE_SIZE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const shown = networks.data?.items ?? [];

  return (
    <div className="grid gap-4">
      {editable && <DefaultNetworkPicker engine={engine} />}
      {networks.data?.total === 0 && (
        <p className="text-muted-foreground text-sm">
          No Networks yet.
          {editable && " Upload one for tests to load as the engine's weights."}
        </p>
      )}
      {shown.length > 0 && (
        <div className="overflow-x-auto">
          <Table className="min-w-[40rem]">
            <TableHeader>
              <TableRow>
                <TableHead>Network</TableHead>
                <TableHead>Hash</TableHead>
                <TableHead className="text-right">Size</TableHead>
                <TableHead>Added by</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((network) => (
                <TableRow key={network.sha256}>
                  <TableCell>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{network.name}</span>
                      {network.is_default && <Badge>Default</Badge>}
                      {network.state !== "live" && (
                        <Badge>{FILE_STATE_LABELS[network.state]}</Badge>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-xs" title={network.sha256}>
                    {shortHash(network.sha256)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {sizeLabel(network.size)}
                  </TableCell>
                  <TableCell>
                    <div>{network.added_by}</div>
                    <div className="text-muted-foreground text-xs">
                      {new Date(network.added_at).toLocaleDateString()}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <Pager page={networks.data} size={PAGE_SIZE} onOffset={setOffset} />
      <DeletedNetworks engine={engine} />
      {editable && <UploadNetwork engine={engine} />}
    </div>
  );
}

/** The Engine's Networks that aren't deleted, read a page at a time. */
async function listAllNetworks(slug: string, signal?: AbortSignal): Promise<Network[]> {
  const networks: Network[] = [];
  for (;;) {
    const page = await listNetworks(
      slug,
      { deleted: false, limit: MOST, offset: networks.length },
      { signal },
    );
    networks.push(...page.items);
    if (page.items.length === 0 || networks.length >= page.total) return networks;
  }
}

/**
 * The Engine's default Network, chosen from its live ones, or none. A default whose file
 * went missing stays shown as chosen, but can't be chosen again until it is uploaded.
 */
function DefaultNetworkPicker({ engine }: { engine: Engine }) {
  const queryClient = useQueryClient();
  // Under the list's key, so whatever refreshes the table refreshes these.
  const all = useQuery({
    queryKey: [...getListNetworksQueryKey(engine.slug), "all"],
    queryFn: ({ signal }) => listAllNetworks(engine.slug, signal),
  });
  const networks = all.data ?? NONE;
  const current = networks.find((network) => network.is_default);
  const choices = networks.filter((network) => network.state === "live" || network.is_default);
  const choose = useMutation({
    mutationFn: (sha256: string | null) => setDefaultNetwork(engine.slug, { sha256 }),
    // Chosen or refused, the list shows each Network as it is now.
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: getListNetworksQueryKey(engine.slug) }),
  });
  // While a choice is on its way, show it rather than the default it replaces.
  const shown = choose.isPending ? (choose.variables ?? "") : (current?.sha256 ?? "");

  return (
    <div className="grid gap-2">
      <Field
        label="Default Network"
        hint="What each side of a new test uses unless something else picks a Network. Tests already created keep theirs."
      >
        {(id) => (
          <NativeSelect
            id={id}
            name="default-network"
            className="max-w-sm"
            value={shown}
            disabled={all.data === undefined || choose.isPending}
            onChange={(event) =>
              choose.mutate(event.target.value === "" ? null : event.target.value)
            }
          >
            <option value="">None</option>
            {choices.map((network) => (
              <option
                key={network.sha256}
                value={network.sha256}
                disabled={network.state !== "live"}
              >
                {network.state === "live"
                  ? network.name
                  : `${network.name} (${FILE_STATE_LABELS[network.state]})`}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <FormError error={choose.error} />
    </div>
  );
}

/** Deleted Networks, shown apart from the table: old tests still name them, but nothing
 * may choose them. Hidden while there are none. */
function DeletedNetworks({ engine }: { engine: Engine }) {
  const [offset, setOffset] = useState(0);
  const deleted = useListNetworks(
    engine.slug,
    { deleted: true, limit: PAGE_SIZE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  // Hidden only once there are none: an empty page past the last goes back a page.
  if (!deleted.data || deleted.data.total === 0) return null;
  const items = deleted.data.items;
  return (
    <div className="grid gap-1 text-sm" data-deleted-networks>
      <h3 className="text-muted-foreground font-medium">Deleted</h3>
      <ul className="text-muted-foreground grid gap-1">
        {items.map((network) => (
          <li key={network.sha256}>
            {network.name}{" "}
            <span className="font-mono text-xs" title={network.sha256}>
              {shortHash(network.sha256)}
            </span>
            {network.deleted_by !== null && network.deleted_at !== null && (
              <span className="text-xs">
                {" · "}Deleted by {network.deleted_by},{" "}
                {new Date(network.deleted_at).toLocaleDateString()}
              </span>
            )}
          </li>
        ))}
      </ul>
      <Pager page={deleted.data} size={PAGE_SIZE} onOffset={setOffset} />
    </div>
  );
}

/** Upload a Network, sent as it is, with its name; shows how much has gone. */
function UploadNetwork({ engine }: { engine: Engine }) {
  const queryClient = useQueryClient();
  // The fraction of the file sent so far, while an upload is under way.
  const [progress, setProgress] = useState(0);
  const upload = useMutation({
    mutationFn: ({ file, name }: { file: File; name: string }) => {
      setProgress(0);
      const url = getUploadNetworkUrl(engine.slug, { name, filename: file.name });
      return uploadFile<Network>(url, file, setProgress);
    },
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: getListNetworksQueryKey(engine.slug) }),
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const file = form.get("file");
    if (!(file instanceof File)) return;
    const name = String(form.get("name")).trim();
    upload.mutate({ file, name }, { onSuccess: () => formElement.reset() });
  }

  return (
    <form onSubmit={submit} className="grid gap-4 rounded-md border p-4">
      <h3 className="text-sm font-semibold">Upload a Network</h3>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="File" hint="Kept exactly as it is, identified by its SHA-256.">
          {(id) => <Input id={id} name="file" type="file" required />}
        </Field>
        <Field label="Name" hint="Unique within the Engine.">
          {(id) => <Input id={id} name="name" required maxLength={64} />}
        </Field>
      </div>
      {upload.isPending && (
        <div className="flex items-center gap-3 text-sm">
          <progress className="w-full" max={100} value={Math.round(progress * 100)} />
          <span className="tabular-nums">{Math.round(progress * 100)}%</span>
        </div>
      )}
      {upload.data && (
        <p className="text-sm" role="status">
          {uploadedMessage(upload.data.body, upload.data.status)}
        </p>
      )}
      <FormError error={upload.error} labels={{ name: "Name" }} />
      <div>
        <Button type="submit" size="sm" disabled={upload.isPending}>
          {upload.isPending ? "Uploading…" : "Upload Network"}
        </Button>
      </div>
    </form>
  );
}
