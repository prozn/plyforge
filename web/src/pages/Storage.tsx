// PROTOTYPE, never merge. Question: what should Settings › Storage look like once it leads
// with disk usage and shows free space? Three variants via ?variant=A|B|C, with made-up
// data via ?data=typical|full|new. Nothing is read from or saved to the instance.
import { type FormEvent, type ReactNode, useState } from "react";
import { PrototypeSwitcher, useUrlChoice } from "@/components/PrototypeSwitcher";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { statLabel, statValue } from "@/components/ui/stat";
import { cn } from "@/lib/utils";
import { Field, PageHeader } from "./Field";
import { sizeLabel } from "./fileLabels";

const MB = 1024 ** 2;
const GB = 1024 ** 3;

interface Sample {
  total: number;
  free: number;
  books: number;
  networks: number;
  pgns: number;
  orphanedFiles: number;
  orphanedBytes: number;
  days: number | null;
  pgnMaxMb: number | null;
  bookMb: number;
  networkMb: number;
}

const SAMPLES = {
  typical: {
    total: 500 * GB,
    free: 312.4 * GB,
    books: 1.8 * GB,
    networks: 6.4 * GB,
    pgns: 42.7 * GB,
    orphanedFiles: 2,
    orphanedBytes: 310 * MB,
    days: 90,
    pgnMaxMb: 51_200,
    bookMb: 512,
    networkMb: 512,
  },
  full: {
    total: 100 * GB,
    free: 4.1 * GB,
    books: 2.2 * GB,
    networks: 9.6 * GB,
    pgns: 61.3 * GB,
    orphanedFiles: 0,
    orphanedBytes: 0,
    days: null,
    pgnMaxMb: null,
    bookMb: 512,
    networkMb: 512,
  },
  new: {
    total: 80 * GB,
    free: 71.2 * GB,
    books: 3.1 * MB,
    networks: 0,
    pgns: 0,
    orphanedFiles: 0,
    orphanedBytes: 0,
    days: null,
    pgnMaxMb: null,
    bookMb: 512,
    networkMb: 512,
  },
} satisfies Record<string, Sample>;

const VARIANTS = [
  { key: "A", name: "Disk overview" },
  { key: "B", name: "By kind of file" },
  { key: "C", name: "Read first, edit on demand" },
] as const;

export function Storage() {
  const [variant, setVariant] = useUrlChoice("variant", ["A", "B", "C"] as const, "A");
  const [data, setData] = useUrlChoice("data", ["typical", "full", "new"] as const, "typical");
  const sample = SAMPLES[data];
  return (
    <div className="pb-20">
      <PageHeader title="Storage" />
      <div key={variant + data}>
        {variant === "A" && <VariantA s={sample} />}
        {variant === "B" && <VariantB s={sample} />}
        {variant === "C" && <VariantC s={sample} />}
      </div>
      <PrototypeSwitcher
        variants={VARIANTS}
        variant={variant}
        onVariant={setVariant}
        data={["typical", "full", "new"] as const}
        current={data}
        onData={setData}
      />
    </div>
  );
}

// Validated with the dataviz palette script on the light and dark card surfaces. They avoid
// the brand orange and the status green, amber and red.
const FILL = {
  books: "bg-[#2a78d6] dark:bg-[#338ced]",
  networks: "bg-[#d9639f] dark:bg-[#e24d8b]",
  pgns: "bg-[#6a4ce2] dark:bg-[#9887ef]",
  other: "bg-progress/40",
};

const plyforgeBytes = (s: Sample) => s.books + s.networks + s.pgns;
const isLow = (s: Sample) => s.free / s.total < 0.1;

function DiskBar({ s, className }: { s: Sample; className?: string }) {
  const parts = [
    { name: "Books", bytes: s.books, fill: FILL.books },
    { name: "Networks", bytes: s.networks, fill: FILL.networks },
    { name: "PGNs", bytes: s.pgns, fill: FILL.pgns },
    { name: "Everything else", bytes: s.total - s.free - plyforgeBytes(s), fill: FILL.other },
  ];
  return (
    <div
      role="img"
      aria-label={`${sizeLabel(s.free)} free of ${sizeLabel(s.total)}`}
      className={cn("bg-progress-track flex h-3 gap-0.5 overflow-hidden rounded", className)}
    >
      {parts
        .filter(({ bytes }) => bytes > 0)
        .map(({ name, bytes, fill }) => (
          <div
            key={name}
            title={`${name}: ${sizeLabel(bytes)}`}
            className={cn("min-w-1 transition-opacity hover:opacity-75", fill)}
            style={{ width: `${(bytes / s.total) * 100}%` }}
          />
        ))}
    </div>
  );
}

function Swatch({ fill }: { fill: string }) {
  return <span aria-hidden className={cn("inline-block size-2.5 rounded-sm", fill)} />;
}

function Orphans({ s }: { s: Sample }) {
  if (s.orphanedFiles === 0) return null;
  return (
    <div className="bg-warning-soft rounded-md px-3 py-2 text-sm">
      <span className="text-warning font-medium">
        {s.orphanedFiles} orphaned files, {sizeLabel(s.orphanedBytes)}.
      </span>{" "}
      <span className="text-muted-foreground">
        They are in <code>/data</code>, but no live Book, Network or test uses them.
      </span>
    </div>
  );
}

/** A number with its unit inside the box. */
function Amount({
  id,
  unit,
  value,
  placeholder,
}: {
  id: string;
  unit: string;
  value: number | null;
  placeholder?: string;
}) {
  return (
    <div className="relative max-w-48">
      <Input
        id={id}
        type="number"
        min={1}
        defaultValue={value ?? ""}
        placeholder={placeholder}
        className="w-full pr-14"
      />
      <span className="text-muted-foreground pointer-events-none absolute inset-y-0 right-3 flex items-center text-sm">
        {unit}
      </span>
    </div>
  );
}

/** A form whose Save only says so. */
function StubForm({
  label,
  className,
  onSaved,
  children,
}: {
  label: string;
  className?: string;
  onSaved?: () => void;
  children: ReactNode;
}) {
  const [saved, setSaved] = useState(false);
  function submit(event: FormEvent) {
    event.preventDefault();
    setSaved(true);
    onSaved?.();
  }
  return (
    <form onSubmit={submit} onChange={() => setSaved(false)} className={cn("grid gap-4", className)}>
      {children}
      <div className="flex items-center gap-3">
        <Button type="submit" variant="outline" size="sm">
          {label}
        </Button>
        {saved && <span className="text-muted-foreground text-sm">Saved (prototype only)</span>}
      </div>
    </form>
  );
}

/** A: one wide overview card for the disk, then the two sets of limits side by side. */
function VariantA({ s }: { s: Sample }) {
  const kinds = [
    { name: "Books", note: "Plain text", bytes: s.books, fill: FILL.books },
    { name: "Networks", note: "As uploaded", bytes: s.networks, fill: FILL.networks },
    { name: "PGNs", note: "Compressed", bytes: s.pgns, fill: FILL.pgns },
    {
      name: "Everything else",
      note: "Not Plyforge's files",
      bytes: s.total - s.free - plyforgeBytes(s),
      fill: FILL.other,
    },
  ];
  return (
    <div className="grid gap-6">
      <Card>
        <CardContent className="grid gap-5">
          <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
            <div>
              <h2 className={statLabel}>Free disk space</h2>
              <p className={cn(statValue, isLow(s) && "text-negative")}>
                {sizeLabel(s.free)}{" "}
                <span className="text-muted-foreground text-sm font-normal tracking-normal">
                  of {sizeLabel(s.total)}
                  {isLow(s) && " · running low"}
                </span>
              </p>
            </div>
            <p className="text-muted-foreground text-sm">
              Plyforge uses{" "}
              <span className="text-foreground font-medium">{sizeLabel(plyforgeBytes(s))}</span>
            </p>
          </div>
          <DiskBar s={s} className="h-4" />
          <dl className="grid grid-cols-2 gap-x-6 gap-y-4 lg:grid-cols-4">
            {kinds.map(({ name, note, bytes, fill }) => (
              <div key={name}>
                <dt className="flex items-center gap-2 text-sm">
                  <Swatch fill={fill} />
                  {name}
                </dt>
                <dd className="mt-1 text-lg font-semibold tabular-nums">{sizeLabel(bytes)}</dd>
                <dd className="text-muted-foreground text-xs">{note}</dd>
              </div>
            ))}
          </dl>
          <Orphans s={s} />
        </CardContent>
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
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
            <StubForm label="Save retention">
              <Field label="Delete after a test ends" hint="Blank keeps them whatever their age.">
                {(id) => <Amount id={id} unit="days" value={s.days} placeholder="Never" />}
              </Field>
              <Field label="Keep all PGNs within" hint="Blank sets no limit.">
                {(id) => <Amount id={id} unit="MB" value={s.pgnMaxMb} placeholder="No limit" />}
              </Field>
            </StubForm>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>Upload limits</h2>
            </CardTitle>
            <CardDescription>
              The largest file members may add. Files already added stay.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <StubForm label="Save upload limits">
              <Field label="Largest Book" hint="Measured as plain text.">
                {(id) => <Amount id={id} unit="MB" value={s.bookMb} />}
              </Field>
              <Field label="Largest Network" hint="Measured as uploaded.">
                {(id) => <Amount id={id} unit="MB" value={s.networkMb} />}
              </Field>
            </StubForm>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

/** B: no settings cards. Each kind of file is a band holding its usage and its own limits. */
function VariantB({ s }: { s: Sample }) {
  return (
    <div className="grid gap-6">
      <div className="grid gap-2">
        <div className="flex flex-wrap justify-between gap-x-6 text-sm">
          <span>
            Plyforge uses <strong>{sizeLabel(plyforgeBytes(s))}</strong>
          </span>
          <span className={isLow(s) ? "text-negative" : "text-muted-foreground"}>
            {sizeLabel(s.free)} free of {sizeLabel(s.total)}
            {isLow(s) && ", running low"}
          </span>
        </div>
        <DiskBar s={s} />
      </div>
      <Orphans s={s} />
      <div className="bg-card divide-y rounded-lg border">
        <Kind
          name="PGNs"
          note="Games saved by tests, compressed."
          bytes={s.pgns}
          fill={FILL.pgns}
          cap={s.pgnMaxMb}
        >
          <StubForm label="Save">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Delete after a test ends" hint="Blank: never.">
                {(id) => <Amount id={id} unit="days" value={s.days} placeholder="Never" />}
              </Field>
              <Field label="Keep all within" hint="Oldest ended tests' go first.">
                {(id) => <Amount id={id} unit="MB" value={s.pgnMaxMb} placeholder="No limit" />}
              </Field>
            </div>
          </StubForm>
        </Kind>
        <Kind
          name="Networks"
          note="Kept exactly as uploaded."
          bytes={s.networks}
          fill={FILL.networks}
        >
          <StubForm label="Save">
            <Field label="Largest upload" hint="Networks already added stay.">
              {(id) => <Amount id={id} unit="MB" value={s.networkMb} />}
            </Field>
          </StubForm>
        </Kind>
        <Kind name="Books" note="Kept as plain text." bytes={s.books} fill={FILL.books}>
          <StubForm label="Save">
            <Field label="Largest upload, as plain text" hint="Books already added stay.">
              {(id) => <Amount id={id} unit="MB" value={s.bookMb} />}
            </Field>
          </StubForm>
        </Kind>
      </div>
    </div>
  );
}

function Kind({
  name,
  note,
  bytes,
  fill,
  cap,
  children,
}: {
  name: string;
  note: string;
  bytes: number;
  fill: string;
  cap?: number | null;
  children: ReactNode;
}) {
  return (
    <section className="grid gap-6 p-6 md:grid-cols-[16rem_1fr]">
      <div className="grid content-start gap-1">
        <h2 className="flex items-center gap-2 font-semibold">
          <Swatch fill={fill} />
          {name}
        </h2>
        <p className={statValue}>{sizeLabel(bytes)}</p>
        <p className="text-muted-foreground text-xs">{note}</p>
        {cap != null && (
          <p className="text-muted-foreground text-xs">
            {Math.round((bytes / (cap * MB)) * 100)}% of its {sizeLabel(cap * MB)} limit
          </p>
        )}
      </div>
      {children}
    </section>
  );
}

/** C: a report in plain sentences. Nothing is a form until Edit is pressed. */
function VariantC({ s }: { s: Sample }) {
  const other = s.total - s.free - plyforgeBytes(s);
  const days = s.days === null ? "Never deleted for age" : `Deleted ${s.days} days after a test ends`;
  const cap =
    s.pgnMaxMb === null ? "No limit on their total" : `Kept within ${sizeLabel(s.pgnMaxMb * MB)}`;
  return (
    <div className="grid gap-8 lg:grid-cols-[15rem_1fr]">
      <aside className="grid content-start gap-4">
        <div>
          <h2 className={statLabel}>Free</h2>
          <p className={cn("text-4xl font-semibold tracking-tight", isLow(s) && "text-negative")}>
            {sizeLabel(s.free)}
          </p>
          <p className="text-muted-foreground text-sm">
            of {sizeLabel(s.total)}
            {isLow(s) && ", running low"}
          </p>
        </div>
        <DiskBar s={s} />
        <p className="text-muted-foreground text-sm">
          Plyforge uses {sizeLabel(plyforgeBytes(s))}; everything else on the disk uses{" "}
          {sizeLabel(other)}.
        </p>
        <Orphans s={s} />
      </aside>
      <div className="grid content-start">
        <Line
          name="PGNs"
          fill={FILL.pgns}
          bytes={s.pgns}
          lines={[days, cap]}
          form={(close) => (
            <StubForm label="Save" onSaved={close}>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Delete after a test ends">
                  {(id) => <Amount id={id} unit="days" value={s.days} placeholder="Never" />}
                </Field>
                <Field label="Keep all within">
                  {(id) => <Amount id={id} unit="MB" value={s.pgnMaxMb} placeholder="No limit" />}
                </Field>
              </div>
            </StubForm>
          )}
        />
        <Line
          name="Networks"
          fill={FILL.networks}
          bytes={s.networks}
          lines={[`Uploads up to ${s.networkMb} MB`]}
          form={(close) => (
            <StubForm label="Save" onSaved={close}>
              <Field label="Largest upload">
                {(id) => <Amount id={id} unit="MB" value={s.networkMb} />}
              </Field>
            </StubForm>
          )}
        />
        <Line
          name="Books"
          fill={FILL.books}
          bytes={s.books}
          lines={[`Uploads up to ${s.bookMb} MB of plain text`]}
          form={(close) => (
            <StubForm label="Save" onSaved={close}>
              <Field label="Largest upload, as plain text">
                {(id) => <Amount id={id} unit="MB" value={s.bookMb} />}
              </Field>
            </StubForm>
          )}
        />
      </div>
    </div>
  );
}

function Line({
  name,
  fill,
  bytes,
  lines,
  form,
}: {
  name: string;
  fill: string;
  bytes: number;
  lines: string[];
  form: (close: () => void) => ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <section className="border-b py-5 first:pt-0 last:border-0">
      <div className="flex items-start gap-4">
        <div className="min-w-0 flex-1">
          <h2 className="flex items-center gap-2 font-semibold">
            <Swatch fill={fill} />
            {name}
          </h2>
          {lines.map((line) => (
            <p key={line} className="text-muted-foreground mt-1 text-sm">
              {line}
            </p>
          ))}
        </div>
        <p className="text-lg font-semibold tabular-nums">{sizeLabel(bytes)}</p>
        <Button variant="outline" size="sm" onClick={() => setEditing(!editing)}>
          {editing ? "Cancel" : "Edit"}
        </Button>
      </div>
      {editing && <div className="bg-muted/50 mt-4 rounded-md p-4">{form(() => setEditing(false))}</div>}
    </section>
  );
}
