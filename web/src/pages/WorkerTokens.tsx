import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  createWorkerToken,
  getListWorkerTokensQueryKey,
  revokeWorkerToken,
  useListWorkerTokens,
} from "@/api/generated";
import type { WorkerToken, WorkerTokenCreate } from "@/api/generated/model";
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
import { Field, PageHeader } from "./Field";
import { Pager } from "./Pager";
import { formatTime } from "./tokenLabels";

const PAGE = 50;
/** The member's worker tokens. A new token's secret is shown once, with the command to use
 * it. Revoking one disconnects every worker using it. */
export function WorkerTokens() {
  const [offset, setOffset] = useState(0);
  const tokens = useListWorkerTokens(
    { limit: PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const queryClient = useQueryClient();
  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: getListWorkerTokensQueryKey() });
  const mutation = useMutation({
    mutationFn: (body: WorkerTokenCreate) => createWorkerToken(body),
    onSuccess: invalidate,
  });
  const revoke = useMutation({
    mutationFn: (token: WorkerToken) => revokeWorkerToken(token.id),
    onSuccess: invalidate,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    mutation.mutate({ label: String(form.get("label")) }, { onSuccess: () => formElement.reset() });
  }

  return (
    <>
      <PageHeader title="Worker tokens" />
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section className="grid content-start gap-4">
          {mutation.data && (
            <div className="bg-card rounded-md border p-4 text-sm" role="status">
              <p className="font-medium">
                Copy the token for “{mutation.data.label}” now: it won't be shown again.
              </p>
              <pre className="bg-muted mt-2 overflow-x-auto rounded p-3 font-mono text-xs">
                {`uvx plyforge-worker --url ${window.location.origin} --token ${mutation.data.token}`}
              </pre>
            </div>
          )}
          <FormError error={revoke.error} />
          {tokens.data?.items.length === 0 && (
            <p className="text-muted-foreground text-sm">No worker tokens yet.</p>
          )}
          {tokens.data && tokens.data.items.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Label</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {tokens.data.items.map((token) => (
                  <TableRow key={token.id}>
                    <TableCell className="font-medium">{token.label}</TableCell>
                    <TableCell>{formatTime(token.created_at)}</TableCell>
                    <TableCell>{formatTime(token.last_used_at)}</TableCell>
                    <TableCell className="text-right">
                      <Button
                        variant="outline"
                        size="sm"
                        className="text-negative"
                        disabled={revoke.isPending}
                        onClick={() => {
                          const question = `Revoke “${token.label}”? Every worker using it is disconnected.`;
                          if (window.confirm(question)) revoke.mutate(token);
                        }}
                      >
                        Revoke
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
          <Pager page={tokens.data} size={PAGE} onOffset={setOffset} />
        </section>
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>New worker token</h2>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="grid gap-4">
              <Field label="Label" hint="Which machines will use it, such as “home lab”.">
                {(id) => <Input id={id} name="label" required maxLength={100} />}
              </Field>
              <FormError error={mutation.error} />
              <Button type="submit" disabled={mutation.isPending}>
                Create token
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
