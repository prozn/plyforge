import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { FormEvent } from "react";
import {
  getGetInstanceSettingsQueryKey,
  getGetInstanceStorageQueryKey,
  updateInstanceSettings,
  useGetInstanceSettings,
  useGetInstanceStorage,
} from "@/api/generated";
import type { InstanceSettingsUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";
import { orphanedLabel, sizeLabel } from "./fileLabels";

/**
 * Storage, for admins: how long PGNs are kept, the disk each kind of file takes and the
 * largest Book and Network.
 */
export function Storage() {
  return (
    <div className="grid max-w-3xl gap-4">
      <PageHeader title="Storage" />
      <PgnRetention />
      <DiskUsage />
      <UploadLimits />
    </div>
  );
}

/**
 * Saving instance settings. Every save applies PGN retention, which may delete PGNs, so
 * the storage totals are read again.
 */
function useUpdateSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: InstanceSettingsUpdate) => updateInstanceSettings(body),
    onSuccess: async (updated) => {
      queryClient.setQueryData(getGetInstanceSettingsQueryKey(), updated);
      await queryClient.invalidateQueries({ queryKey: getGetInstanceStorageQueryKey() });
    },
  });
}

/** A retention limit as typed: a whole number, or null for none when left blank. */
function limitOf(text: FormDataEntryValue | null): number | null {
  const trimmed = String(text ?? "").trim();
  return trimmed === "" ? null : Number(trimmed);
}

/** The two PGN retention rules, each off when left blank. */
function PgnRetention() {
  const settings = useGetInstanceSettings().data;
  const mutation = useUpdateSettings();
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      pgn_retention_days: limitOf(form.get("pgn_retention_days")),
      pgn_max_mb: limitOf(form.get("pgn_max_mb")),
    });
  }

  return (
    <section className="grid gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-medium">PGN retention</h2>
        <p className="text-muted-foreground text-sm">
          Tests that save PGNs keep them until these delete them, finished tests' only, oldest
          first. Leave one blank to keep PGNs regardless.
        </p>
      </div>
      <form onSubmit={save} className="grid max-w-sm gap-3">
        <Field label="Delete PGNs this many days after a test finishes">
          {(id) => (
            <Input
              id={id}
              name="pgn_retention_days"
              type="number"
              min={1}
              defaultValue={settings.pgn_retention_days ?? ""}
            />
          )}
        </Field>
        <Field label="Keep all PGNs within this many MB">
          {(id) => (
            <Input
              id={id}
              name="pgn_max_mb"
              type="number"
              min={1}
              defaultValue={settings.pgn_max_mb ?? ""}
            />
          )}
        </Field>
        <Button type="submit" variant="outline" disabled={mutation.isPending}>
          Save retention
        </Button>
        <FormError error={mutation.error} />
      </form>
    </section>
  );
}

/**
 * The disk each kind of file takes under `/data`, each file counted once, with the orphaned
 * files no live record names.
 */
function DiskUsage() {
  const storage = useGetInstanceStorage().data;
  if (!storage) return null;
  const kinds = [
    { label: "Books", stored: storage.books, note: "plain text" },
    { label: "Networks", stored: storage.networks, note: "as uploaded" },
    { label: "PGNs", stored: storage.pgns, note: "compressed" },
  ];
  const orphaned = kinds.some(({ stored }) => stored.orphaned_files > 0);
  return (
    <section className="grid gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-medium">Disk usage</h2>
        <p className="text-muted-foreground text-sm">
          The disk the instance's files take, each file once however many use it.
        </p>
      </div>
      <dl className="grid max-w-md grid-cols-[auto_1fr_auto] gap-x-4 gap-y-1 text-sm">
        {kinds.map(({ label, stored, note }) => {
          const orphans = orphanedLabel(stored);
          return (
            <div key={label} className="contents">
              <dt className="font-medium">{label}</dt>
              <dd className="text-muted-foreground">{note}</dd>
              <dd className="text-right tabular-nums">{sizeLabel(stored.bytes)}</dd>
              {orphans && (
                <dd className="col-span-3 text-amber-600 dark:text-amber-400">{orphans}</dd>
              )}
            </div>
          );
        })}
      </dl>
      {orphaned && (
        <p className="text-muted-foreground max-w-md text-sm">
          Orphaned files are in <code>/data</code> but no live Book, Network or test names them,
          such as a deleted Book's file that could not be removed. They are not in the totals above.
        </p>
      )}
    </section>
  );
}

/** The largest a Book's plain text, and a Network as uploaded, may be. */
function UploadLimits() {
  const settings = useGetInstanceSettings().data;
  const mutation = useUpdateSettings();
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({
      max_book_mb: Number(form.get("max_book_mb")),
      max_network_mb: Number(form.get("max_network_mb")),
    });
  }

  return (
    <section className="grid gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="font-medium">Upload limits</h2>
        <p className="text-muted-foreground text-sm">
          The largest file of each kind members may add. Files already added stay.
        </p>
      </div>
      <form onSubmit={save} className="grid max-w-sm gap-3">
        <Field label="Largest Book, in MB of plain text">
          {(id) => (
            <Input
              id={id}
              name="max_book_mb"
              type="number"
              min={1}
              required
              defaultValue={settings.max_book_mb}
            />
          )}
        </Field>
        <Field label="Largest Network, in MB as uploaded">
          {(id) => (
            <Input
              id={id}
              name="max_network_mb"
              type="number"
              min={1}
              required
              defaultValue={settings.max_network_mb}
            />
          )}
        </Field>
        <Button type="submit" variant="outline" disabled={mutation.isPending}>
          Save upload limits
        </Button>
        <FormError error={mutation.error} />
      </form>
    </section>
  );
}
