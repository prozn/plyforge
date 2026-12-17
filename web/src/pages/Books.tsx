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
import type { Book, BookDefault, BookVariant } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { itemLink } from "@/components/ui/link";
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
import { Badge } from "./Badge";
import {
  type BookForm,
  blockedReason,
  defaultLabel,
  isInstanceDefault,
  mayDeleteBook,
  savedMessage,
  uploadParams,
  VARIANT_LABELS,
} from "./bookLabels";
import { Field, PageHeader } from "./Field";
import { FILE_STATE_LABELS, shortHash, sizeLabel } from "./fileLabels";
import { Pager } from "./Pager";
import { engineDetailsPath } from "./settingsSections";
import { TEST_STATE_LABELS } from "./testLabels";

const appRoute = getRouteApi("/_app");
const PAGE_SIZE = 50;

/** The upload behind Add Book, kept by the page so its result shows once the form closes. */
function useUploadBook(onAdded: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ file, fields }: { file: File; fields: BookForm }) =>
      uploadBook(file, uploadParams(fields, file.name)),
    onSuccess: () => {
      onAdded();
      return queryClient.invalidateQueries({ queryKey: getListBooksQueryKey() });
    },
  });
}

type UploadBook = ReturnType<typeof useUploadBook>;

/** Settings › Books: the instance's Books, adding one, and deleting those nothing uses. */
export function Books() {
  const { me } = appRoute.useRouteContext();
  const [offset, setOffset] = useState(0);
  const [adding, setAdding] = useState(false);
  const upload = useUploadBook(() => setAdding(false));
  const books = useListBooks(
    { limit: PAGE_SIZE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const shown = books.data?.items ?? [];

  return (
    <>
      <PageHeader title="Books">
        {me && (
          <Button
            variant="outline"
            onClick={() => {
              setAdding(!adding);
              upload.reset();
            }}
          >
            {adding ? "Close" : "Add Book"}
          </Button>
        )}
      </PageHeader>
      <div className="grid gap-4">
        {me && adding && <AddBook upload={upload} />}
        {upload.data && upload.variables && (
          <p className="text-sm" role="status">
            {savedMessage(upload.data, upload.variables.fields.name)}
          </p>
        )}
        {books.data?.total === 0 && (
          <p className="text-muted-foreground text-sm">
            No Books yet.{me && " Add one to open tests from it."}
          </p>
        )}
        {shown.length > 0 && (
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
        )}
        <Pager page={books.data} size={PAGE_SIZE} onOffset={setOffset} />
      </div>
    </>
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

  return (
    <>
      <TableRow className={book.state === "deleted" ? "text-muted-foreground" : undefined}>
        <TableCell>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{book.name}</span>
            {isInstanceDefault(book) && <Badge>Default</Badge>}
            {book.state !== "live" && <Badge>{FILE_STATE_LABELS[book.state]}</Badge>}
          </div>
          <div className="text-muted-foreground text-xs">
            {book.format.toUpperCase()}, {VARIANT_LABELS[book.variant]}
            {book.plies !== null && `, ${book.plies} plies`}
          </div>
        </TableCell>
        <TableCell className="font-mono text-xs" title={book.sha256}>
          {shortHash(book.sha256)}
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
          {me && mayDeleteBook(book, me) && (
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
              <Link to="/tests/$testId" params={{ testId: test.id }} className={itemLink}>
                {test.title === "" ? `#${test.id}` : `#${test.id} ${test.title}`}
              </Link>{" "}
              <span className="text-muted-foreground">
                ({TEST_STATE_LABELS[test.state].toLowerCase()})
              </span>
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
  const { me } = appRoute.useRouteContext();
  if (use.engine === null) return <>{defaultLabel(use)}</>;
  return (
    <Link to={engineDetailsPath(me !== null)} params={{ slug: use.engine }} className={itemLink}>
      {defaultLabel(use)}
    </Link>
  );
}

/** Upload a Book: a plain or compressed EPD or PGN file, with its name and variant. */
function AddBook({ upload }: { upload: UploadBook }) {
  const [variant, setVariant] = useState<BookVariant>("standard");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const file = form.get("file");
    if (!(file instanceof File)) return;
    upload.mutate({
      file,
      fields: { name: String(form.get("name")), variant, plies: String(form.get("plies") ?? "") },
    });
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Add a Book</h2>
        </CardTitle>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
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
                  onChange={(event) =>
                    setVariant(event.target.value === "frc" ? "frc" : "standard")
                  }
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
          </div>
          <FormError error={upload.error} labels={{ name: "Name", plies: "Plies" }} />
          <div>
            <Button type="submit" disabled={upload.isPending}>
              {upload.isPending ? "Uploading…" : "Add Book"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
