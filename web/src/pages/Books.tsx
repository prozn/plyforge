import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  deleteBook,
  getBook,
  getListBooksQueryKey,
  uploadBook,
  useListBooks,
} from "@/api/generated";
import type { Book, BookDefault, BookPage, BookVariant, TestState } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import { count } from "@/lib/format";
import { FormError } from "./AuthCard";
import {
  blockedReason,
  defaultLabel,
  isInstanceDefault,
  mayDeleteBook,
  savedMessage,
  sizeLabel,
  uploadParams,
  VARIANT_LABELS,
} from "./bookLabels";
import { Field } from "./Field";
import { shortBookHash } from "./newTestForm";

const appRoute = getRouteApi("/_app");
const PAGE_SIZE = 50;
const STATE_LABELS = { live: null, missing: "File missing", deleted: "Deleted" } as const;
const TEST_STATE_LABELS: Record<TestState, string> = {
  pending: "queued",
  running: "running",
  paused: "paused",
  finished: "finished",
  cancelled: "cancelled",
};

function Badge({ children }: { children: string }) {
  return (
    <span className="bg-muted text-muted-foreground rounded px-1.5 py-0.5 text-xs">{children}</span>
  );
}

/** Engines › Books: the instance's Books, adding one, and deleting those nothing uses. */
export function Books() {
  const [offset, setOffset] = useState(0);
  const books = useListBooks(
    { limit: PAGE_SIZE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const shown = books.data?.items ?? [];

  return (
    <div className="grid gap-6">
      <Link to="/engines" className="text-muted-foreground text-sm hover:underline">
        ← Engines
      </Link>
      <h1 className="text-xl font-semibold">Books</h1>
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section className="grid min-w-0 content-start gap-4">
          {books.data?.total === 0 && (
            <p className="text-muted-foreground text-sm">
              No Books yet. Add one to open tests from it.
            </p>
          )}
          {shown.length > 0 && (
            <div className="overflow-x-auto">
              <Table className="min-w-[56rem]">
                <TableHeader>
                  <TableRow>
                    <TableHead>Book</TableHead>
                    <TableHead>Hash</TableHead>
                    <TableHead className="text-right">Positions</TableHead>
                    <TableHead className="text-right">Size</TableHead>
                    <TableHead>Source</TableHead>
                    <TableHead>Added by</TableHead>
                    <TableHead>Default in</TableHead>
                    <TableHead />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((book) => (
                    <BookRow key={book.sha256} book={book} />
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          <Pager page={books.data} onOffset={setOffset} />
        </section>
        <AddBook />
      </div>
    </div>
  );
}

function BookRow({ book }: { book: Book }) {
  const { me } = appRoute.useRouteContext();
  const queryClient = useQueryClient();
  // The Book as it was read afresh on the last Delete: the list may be out of date.
  const [checked, setChecked] = useState<Book | null>(null);
  const remove = useMutation({
    mutationFn: async () => {
      const fresh = await getBook(book.sha256);
      setChecked(fresh);
      if (blockedReason(fresh) !== null) return;
      if (window.confirm(`Delete ${book.name}? Its file goes; old tests still show it.`)) {
        await deleteBook(book.sha256);
      }
    },
    // Deleted, refused or not, the list shows what uses each Book now.
    onSettled: () => queryClient.invalidateQueries({ queryKey: getListBooksQueryKey() }),
  });
  const blocked = checked === null ? null : blockedReason(checked);
  const state = STATE_LABELS[book.state];

  return (
    <>
      <TableRow className={book.state === "deleted" ? "text-muted-foreground" : undefined}>
        <TableCell>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{book.name}</span>
            {isInstanceDefault(book) && <Badge>Default</Badge>}
            {state !== null && <Badge>{state}</Badge>}
          </div>
          <div className="text-muted-foreground text-xs">
            {book.format.toUpperCase()}, {VARIANT_LABELS[book.variant]}
            {book.plies !== null && `, ${book.plies} plies`}
          </div>
        </TableCell>
        <TableCell className="font-mono text-xs" title={book.sha256}>
          {shortBookHash(book.sha256)}
        </TableCell>
        <TableCell className="text-right tabular-nums">{count(book.positions)}</TableCell>
        <TableCell className="text-right tabular-nums">{sizeLabel(book.size)}</TableCell>
        <TableCell className="max-w-48 truncate" title={book.filename ?? undefined}>
          {book.filename ?? "—"}
        </TableCell>
        <TableCell>
          <div>{book.added_by}</div>
          <div className="text-muted-foreground text-xs">
            {new Date(book.added_at).toLocaleDateString()}
          </div>
          {book.deleted_by !== null && book.deleted_at !== null && (
            <div className="text-muted-foreground text-xs">
              Deleted by {book.deleted_by}, {new Date(book.deleted_at).toLocaleDateString()}
            </div>
          )}
        </TableCell>
        <TableCell>
          <ul className="grid gap-0.5 text-sm">
            {book.defaults.map((use) => (
              <li key={defaultLabel(use)}>
                <DefaultLink use={use} />
              </li>
            ))}
          </ul>
        </TableCell>
        <TableCell className="text-right">
          {mayDeleteBook(book, me) && (
            <Button
              variant="outline"
              size="sm"
              disabled={remove.isPending}
              onClick={() => remove.mutate()}
            >
              Delete
            </Button>
          )}
        </TableCell>
      </TableRow>
      {(blocked !== null || remove.error !== null) && (
        <TableRow>
          <TableCell colSpan={8} className="bg-muted/40 whitespace-normal">
            <InUse book={checked ?? book} reason={blocked} error={remove.error} />
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

/** Why the Book can't be deleted yet: the live tests that use it and the defaults that
 * name it, each a link to where it can be changed. */
function InUse({
  book,
  reason,
  error,
}: {
  book: Book;
  reason: string | null;
  error: Error | null;
}) {
  return (
    <div className="grid gap-2 text-sm" role="status">
      {reason !== null && <p className="font-medium">{reason}</p>}
      <FormError error={error} />
      {book.in_use_by.length > 0 && (
        <div>
          <span className="text-muted-foreground">Tests: </span>
          {book.in_use_by.map((test, index) => (
            <span key={test.id}>
              {index > 0 && ", "}
              <Link
                to="/tests/$testId"
                params={{ testId: test.id }}
                className="underline-offset-2 hover:underline"
              >
                {test.title === "" ? `#${test.id}` : `#${test.id} ${test.title}`}
              </Link>{" "}
              <span className="text-muted-foreground">({TEST_STATE_LABELS[test.state]})</span>
            </span>
          ))}
        </div>
      )}
      {book.defaults.length > 0 && (
        <div>
          <span className="text-muted-foreground">Defaults: </span>
          {book.defaults.map((use, index) => (
            <span key={defaultLabel(use)}>
              {index > 0 && ", "}
              <DefaultLink use={use} />
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

/** Where a Book is a default, linking to the Engine whose defaults or Preset name it. The
 * instance's defaults are on Settings, which only admins see, so they are plain text. */
function DefaultLink({ use }: { use: BookDefault }) {
  if (use.engine === null) return <>{defaultLabel(use)}</>;
  return (
    <Link
      to="/engines/$slug"
      params={{ slug: use.engine }}
      className="underline-offset-2 hover:underline"
    >
      {defaultLabel(use)}
    </Link>
  );
}

/** Upload a Book: a plain or compressed EPD or PGN file, with its name and variant. */
function AddBook() {
  const queryClient = useQueryClient();
  const [variant, setVariant] = useState<BookVariant>("standard");
  const upload = useMutation({
    mutationFn: ({ file, form }: { file: File; form: FormData }) =>
      uploadBook(
        file,
        uploadParams(
          { name: String(form.get("name")), variant, plies: String(form.get("plies") ?? "") },
          file.name,
        ),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: getListBooksQueryKey() }),
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const file = form.get("file");
    if (!(file instanceof File)) return;
    upload.mutate({ file, form }, { onSuccess: () => formElement.reset() });
  }

  return (
    <Card className="content-start self-start">
      <CardHeader>
        <CardTitle>
          <h2>Add a Book</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4">
          <Field label="File" hint="EPD or PGN, plain or compressed with gzip, ZIP or Zstandard.">
            {(id) => (
              <Input id={id} name="file" type="file" required accept=".epd,.pgn,.gz,.zip,.zst" />
            )}
          </Field>
          <Field label="Name" hint="Unique on the instance.">
            {(id) => <Input id={id} name="name" required maxLength={64} />}
          </Field>
          <Field label="Variant">
            {(id) => (
              <NativeSelect
                id={id}
                value={variant}
                onChange={(event) => setVariant(event.target.value === "frc" ? "frc" : "standard")}
              >
                <option value="standard">Standard</option>
                <option value="frc">FRC</option>
              </NativeSelect>
            )}
          </Field>
          <Field
            label="Plies"
            hint="PGN only: how many plies of each game to play. Empty plays every move."
          >
            {(id) => <Input id={id} name="plies" type="number" min={1} max={1000} />}
          </Field>
          {upload.data && upload.variables && (
            <p className="text-sm" role="status">
              {savedMessage(upload.data, String(upload.variables.form.get("name")))}
            </p>
          )}
          <FormError error={upload.error} labels={{ name: "Name", plies: "Plies" }} />
          <Button type="submit" disabled={upload.isPending}>
            {upload.isPending ? "Uploading…" : "Add Book"}
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

/** Previous and Next buttons, once the Books don't fit on one page. */
function Pager({
  page,
  onOffset,
}: {
  page: BookPage | undefined;
  onOffset: (offset: number) => void;
}) {
  if (!page || page.total <= PAGE_SIZE) return null;
  const { offset } = page;
  const last = Math.min(offset + PAGE_SIZE, page.total);
  return (
    <div className="flex items-center justify-end gap-2 text-sm">
      <span className="text-muted-foreground tabular-nums">
        {offset + 1}–{last} of {page.total}
      </span>
      <Button
        variant="outline"
        size="sm"
        disabled={offset === 0}
        onClick={() => onOffset(Math.max(0, offset - PAGE_SIZE))}
      >
        Previous
      </Button>
      <Button
        variant="outline"
        size="sm"
        disabled={last >= page.total}
        onClick={() => onOffset(offset + PAGE_SIZE)}
      >
        Next
      </Button>
    </div>
  );
}
