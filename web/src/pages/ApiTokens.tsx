import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import {
  createApiToken,
  getListApiTokensQueryKey,
  revokeApiToken,
  useListApiTokens,
} from "@/api/generated";
import type { ApiToken, ApiTokenCreate } from "@/api/generated/model";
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
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";
import { Pager } from "./Pager";
import { expiresInDays, formatTime, SCOPE_LABELS, scopeOf } from "./tokenLabels";

const PAGE = 50;
/** The member's API tokens, for scripts that use the instance as them. A new token's
 * secret is shown once. */
export function ApiTokens() {
  const [offset, setOffset] = useState(0);
  const tokens = useListApiTokens(
    { limit: PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const queryClient = useQueryClient();
  const invalidate = () => queryClient.invalidateQueries({ queryKey: getListApiTokensQueryKey() });
  const create = useMutation({
    mutationFn: (body: ApiTokenCreate) => createApiToken(body),
    onSuccess: invalidate,
  });
  const revoke = useMutation({
    mutationFn: (token: ApiToken) => revokeApiToken(token.id),
    onSuccess: invalidate,
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    create.mutate(
      {
        label: String(form.get("label")),
        scope: scopeOf(form.get("scope")),
        expires_in_days: expiresInDays(form.get("expires_in_days")),
      },
      { onSuccess: () => formElement.reset() },
    );
  }

  const now = Date.now();
  return (
    <>
      <PageHeader title="API tokens" />
      <div className="grid gap-6 lg:grid-cols-[1fr_22rem]">
        <section className="grid content-start gap-4">
          {create.data && (
            <div className="bg-card rounded-md border p-4 text-sm" role="status">
              <p className="font-medium">
                Copy the token for “{create.data.label}” now: it won't be shown again.
              </p>
              <pre className="bg-muted mt-2 overflow-x-auto rounded p-3 font-mono text-xs">
                {create.data.token}
              </pre>
              <p className="text-muted-foreground mt-2 text-xs">
                Send it as <code>Authorization: Bearer &lt;token&gt;</code> to{" "}
                {window.location.origin}/api/v1.
              </p>
            </div>
          )}
          <FormError error={revoke.error} />
          {tokens.data?.items.length === 0 && (
            <p className="text-muted-foreground text-sm">No API tokens yet.</p>
          )}
          {tokens.data && tokens.data.items.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Label</TableHead>
                  <TableHead>Scope</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Expires</TableHead>
                  <TableHead>Last used</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {tokens.data.items.map((token) => {
                  const expired = token.expires_at !== null && Date.parse(token.expires_at) <= now;
                  return (
                    <TableRow key={token.id}>
                      <TableCell className="font-medium">{token.label}</TableCell>
                      <TableCell>{SCOPE_LABELS[token.scope]}</TableCell>
                      <TableCell>{formatTime(token.created_at)}</TableCell>
                      <TableCell className={expired ? "text-negative" : undefined}>
                        {token.expires_at === null
                          ? "Never"
                          : `${expired ? "Expired " : ""}${formatTime(token.expires_at)}`}
                      </TableCell>
                      <TableCell>{formatTime(token.last_used_at)}</TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="outline"
                          size="sm"
                          className="text-negative"
                          disabled={revoke.isPending}
                          onClick={() => {
                            if (
                              window.confirm(
                                `Revoke “${token.label}”? Scripts using it stop working at once.`,
                              )
                            ) {
                              revoke.mutate(token);
                            }
                          }}
                        >
                          Revoke
                        </Button>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
          <Pager page={tokens.data} size={PAGE} onOffset={setOffset} />
        </section>
        <Card>
          <CardHeader>
            <CardTitle>
              <h2>New API token</h2>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="grid gap-4">
              <Field label="Label" hint="What will use it, such as “nightly report”.">
                {(id) => <Input id={id} name="label" required maxLength={100} />}
              </Field>
              <Field
                label="Scope"
                hint="Read may only look. Write may do all your role allows, but never manage tokens, passwords or GitHub links."
              >
                {(id) => (
                  <NativeSelect id={id} name="scope" defaultValue="read">
                    <option value="read">{SCOPE_LABELS.read}</option>
                    <option value="write">{SCOPE_LABELS.write}</option>
                  </NativeSelect>
                )}
              </Field>
              <Field label="Expires after">
                {(id) => (
                  <NativeSelect id={id} name="expires_in_days" defaultValue="90">
                    <option value="30">30 days</option>
                    <option value="90">90 days</option>
                    <option value="365">365 days</option>
                    <option value="never">Never</option>
                  </NativeSelect>
                )}
              </Field>
              <FormError error={create.error} />
              <Button type="submit" disabled={create.isPending}>
                Create token
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
