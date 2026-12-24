import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  getGetInstanceSettingsQueryKey,
  getGetInstanceStorageQueryKey,
  updateInstanceSettings,
  useGetInstanceSettings,
  useGetInstanceStorage,
} from "@/api/generated";
import type { DiskSpace, InstanceSettingsUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { statLabel, statValue } from "@/components/ui/stat";
import { cn } from "@/lib/utils";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";
import { orphanedLabel, sizeLabel } from "./fileLabels";
import {
  allOrphans,
  type DiskPart,
  type DiskShare,
  diskShares,
  isLowOnSpace,
  mbEquivalent,
  plyforgeBytes,
  tightensRetention,
} from "./storageLabels";

/**
 * Storage, for admins: the disk `/data` is on and what uses it, how long PGNs and Training
 * data are kept, and the largest Book and Network members may add.
 */
export function Storage() {
  return (
    <>
      <PageHeader title="Storage" />
      <div className="grid gap-6">
        <DiskOverview />
        <div className="grid gap-6 lg:grid-cols-2">
          <PgnRetention />
          <TrainingDataRetention />
          <UploadLimits />
        </div>
      </div>
    </>
  );
}

/**
 * Saving instance settings. Every save applies the retention limits, which may delete
 * files, so the storage totals are read again.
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

const FILLS: Record<DiskPart, string> = {
  books: "bg-series-1",
  networks: "bg-series-2",
  pgns: "bg-series-3",
  other: "bg-progress/40",
};

/** Free space on the disk holding `/data`, a bar of what uses the rest, and the orphaned
 * files no live record names. */
function DiskOverview() {
  const storage = useGetInstanceStorage();
  if (storage.isError) {
    return (
      <p className="text-negative text-sm" role="alert">
        Couldn't read the disk usage. Reload the page to try again.
      </p>
    );
  }
  if (!storage.data) return null;
  const stored = storage.data;
  const { disk } = stored;
  const low = isLowOnSpace(disk);
  const shares = diskShares(stored);
  const orphans = orphanedLabel(allOrphans(stored));

  return (
    <Card>
      <CardContent className="grid gap-5">
        <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-2">
          <div>
            <h2 className={statLabel}>Free disk space</h2>
            <p className={cn(statValue, low && "text-negative")}>
              {sizeLabel(disk.free_bytes)}{" "}
              <span className="text-muted-foreground text-sm font-normal tracking-normal">
                of {sizeLabel(disk.total_bytes)}
                {low && " · running low"}
              </span>
            </p>
          </div>
          <p className="text-muted-foreground text-sm">
            Plyforge's files take{" "}
            <span className="text-foreground font-medium">{sizeLabel(plyforgeBytes(stored))}</span>
          </p>
        </div>
        <DiskBar disk={disk} shares={shares} />
        <dl className="grid grid-cols-2 gap-x-6 gap-y-4 lg:grid-cols-4">
          {shares.map(({ part, label, note, bytes }) => (
            <div key={part}>
              <dt className="flex items-center gap-2 text-sm">
                <span aria-hidden className={cn("inline-block size-2.5 rounded-sm", FILLS[part])} />
                {label}
              </dt>
              <dd className="mt-1 text-lg font-semibold tabular-nums">{sizeLabel(bytes)}</dd>
              <dd className="text-muted-foreground text-xs">{note}</dd>
            </div>
          ))}
        </dl>
        {orphans && (
          <p className="bg-warning-soft rounded-md px-3 py-2 text-sm">
            <span className="text-warning font-medium">{orphans}.</span>{" "}
            <span className="text-muted-foreground">
              They are in <code>/data</code>, but no live Book, Network or test names them, such as
              a deleted Book's file that could not be removed.
            </span>
          </p>
        )}
      </CardContent>
    </Card>
  );
}

/** The disk as a bar: each share of the used space, then the free space as the track. */
function DiskBar({ disk, shares }: { disk: DiskSpace; shares: DiskShare[] }) {
  const total = disk.total_bytes;
  if (total === 0) return null;
  return (
    <div
      role="img"
      aria-label={`${sizeLabel(disk.free_bytes)} free of ${sizeLabel(total)}`}
      className="bg-progress-track flex h-4 gap-0.5 overflow-hidden rounded"
    >
      {shares
        .filter(({ bytes }) => bytes > 0)
        .map(({ part, label, bytes }) => (
          <div
            key={part}
            title={`${label}: ${sizeLabel(bytes)}`}
            // At least a sliver, so a small share still shows.
            className={cn("min-w-1", FILLS[part])}
            style={{ width: `${(bytes / total) * 100}%` }}
          />
        ))}
    </div>
  );
}

/** A retention limit as typed: a whole number, or null for none when left blank. */
function limitOf(text: FormDataEntryValue | null): number | null {
  const trimmed = String(text ?? "").trim();
  return trimmed === "" ? null : Number(trimmed);
}

/** A number input with its unit inside the box and, for MB, its size in GB beside it. */
function Amount({
  id,
  name,
  unit,
  defaultValue,
  placeholder,
  required,
}: {
  id: string;
  name: string;
  unit: "days" | "MB";
  defaultValue: number | null;
  placeholder?: string;
  required?: boolean;
}) {
  const [text, setText] = useState(String(defaultValue ?? ""));
  const equivalent = unit === "MB" ? mbEquivalent(text) : null;
  return (
    <div className="flex items-center gap-3">
      <div className="relative w-44">
        <Input
          id={id}
          name={name}
          type="number"
          min={1}
          required={required}
          defaultValue={defaultValue ?? ""}
          placeholder={placeholder}
          onChange={(event) => setText(event.target.value)}
          className="pr-14"
        />
        <span className="text-muted-foreground pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm">
          {unit}
        </span>
      </div>
      {equivalent && <span className="text-muted-foreground text-sm">{equivalent}</span>}
    </div>
  );
}

/** The two PGN retention rules, each off when left blank. Adding or lowering one deletes
 * PGNs as soon as it is saved, so that asks first. */
function PgnRetention() {
  const settings = useGetInstanceSettings().data;
  const mutation = useUpdateSettings();
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings) return;
    const form = new FormData(event.currentTarget);
    const after = {
      pgn_retention_days: limitOf(form.get("pgn_retention_days")),
      pgn_max_mb: limitOf(form.get("pgn_max_mb")),
    };
    if (
      tightensRetention(
        { days: settings.pgn_retention_days, maxMb: settings.pgn_max_mb },
        { days: after.pgn_retention_days, maxMb: after.pgn_max_mb },
      ) &&
      !window.confirm("This deletes the PGNs outside the new limits now. It can't be undone.")
    ) {
      return;
    }
    mutation.mutate(after);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>PGN retention</h2>
        </CardTitle>
        <CardDescription>
          Deletes the PGNs of ended tests, oldest first. Running tests keep theirs.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={save} className="grid gap-4">
          <Field label="Delete after a test ends" hint="Blank keeps them whatever their age.">
            {(id) => (
              <Amount
                id={id}
                name="pgn_retention_days"
                unit="days"
                defaultValue={settings.pgn_retention_days}
                placeholder="Never"
              />
            )}
          </Field>
          <Field label="Keep all PGNs within" hint="Blank sets no limit.">
            {(id) => (
              <Amount
                id={id}
                name="pgn_max_mb"
                unit="MB"
                defaultValue={settings.pgn_max_mb}
                placeholder="No limit"
              />
            )}
          </Field>
          <FormError error={mutation.error} />
          <div>
            <Button type="submit" variant="outline" disabled={mutation.isPending}>
              Save retention
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

/** The two limits that delete ended Datagen runs' Training data, each off when left blank,
 * and the cap that pauses runs instead. Like PGN retention, it asks before it deletes. */
function TrainingDataRetention() {
  const settings = useGetInstanceSettings().data;
  const mutation = useUpdateSettings();
  if (!settings) return null;

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!settings) return;
    const form = new FormData(event.currentTarget);
    const after = {
      training_data_retention_days: limitOf(form.get("training_data_retention_days")),
      training_data_max_mb: limitOf(form.get("training_data_max_mb")),
      training_data_cap_mb: Number(form.get("training_data_cap_mb")),
    };
    if (
      tightensRetention(
        { days: settings.training_data_retention_days, maxMb: settings.training_data_max_mb },
        { days: after.training_data_retention_days, maxMb: after.training_data_max_mb },
      ) &&
      !window.confirm(
        "This deletes the Training data outside the new limits now. It can't be undone.",
      )
    ) {
      return;
    }
    mutation.mutate(after);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Training data retention</h2>
        </CardTitle>
        <CardDescription>
          Deletes the Training data of ended Datagen runs, oldest first. Runs still going keep
          theirs.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={save} className="grid gap-4">
          <Field label="Delete after a Datagen run ends" hint="Blank keeps it whatever its age.">
            {(id) => (
              <Amount
                id={id}
                name="training_data_retention_days"
                unit="days"
                defaultValue={settings.training_data_retention_days}
                placeholder="Never"
              />
            )}
          </Field>
          <Field label="Keep all Training data within" hint="Blank sets no limit.">
            {(id) => (
              <Amount
                id={id}
                name="training_data_max_mb"
                unit="MB"
                defaultValue={settings.training_data_max_mb}
                placeholder="No limit"
              />
            )}
          </Field>
          <Field
            label="Pause Datagen runs at"
            hint="A cap on all Training data. Reaching it deletes nothing. By default, half the disk space that was free when the instance first set it."
          >
            {(id) => (
              <Amount
                id={id}
                name="training_data_cap_mb"
                unit="MB"
                required
                defaultValue={settings.training_data_cap_mb}
              />
            )}
          </Field>
          <FormError error={mutation.error} />
          <div>
            <Button type="submit" variant="outline" disabled={mutation.isPending}>
              Save Training data limits
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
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
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Upload limits</h2>
        </CardTitle>
        <CardDescription>
          The largest file of each kind members may add. Files already added stay.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={save} className="grid gap-4">
          <Field label="Largest Book" hint="Measured as plain text.">
            {(id) => (
              <Amount
                id={id}
                name="max_book_mb"
                unit="MB"
                required
                defaultValue={settings.max_book_mb}
              />
            )}
          </Field>
          <Field label="Largest Network" hint="Measured as uploaded.">
            {(id) => (
              <Amount
                id={id}
                name="max_network_mb"
                unit="MB"
                required
                defaultValue={settings.max_network_mb}
              />
            )}
          </Field>
          <FormError error={mutation.error} />
          <div>
            <Button type="submit" variant="outline" disabled={mutation.isPending}>
              Save upload limits
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
