import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { createWebhook, getListWebhooksQueryKey, useListWebhooks } from "@/api/generated";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { itemLink } from "@/components/ui/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { Badge } from "./Badge";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import { testTypeLabel } from "./testLabels";
import { NEW_WEBHOOK, SecretNotice, type WebhookDraft, WebhookFields } from "./WebhookFields";
import { FORMAT_LABELS, filterSummary, webhookStatus } from "./webhookLabels";

const PAGE = 50;

/** Settings → Webhooks: where the instance sends its events, and a form for a new one
 * behind New webhook. */
export function Webhooks() {
  const [offset, setOffset] = useState(0);
  const [draft, setDraft] = useState<WebhookDraft>(NEW_WEBHOOK);
  const [creating, setCreating] = useState(false);
  const webhooks = useListWebhooks(
    { limit: PAGE, offset },
    { query: { placeholderData: keepPreviousData } },
  );
  const queryClient = useQueryClient();
  const create = useMutation({
    mutationFn: (body: WebhookDraft) => createWebhook(body),
    onSuccess: () => {
      setDraft(NEW_WEBHOOK);
      setCreating(false);
      return queryClient.invalidateQueries({ queryKey: getListWebhooksQueryKey() });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate(draft);
  }

  return (
    <>
      <PageHeader title="Webhooks">
        <Button
          variant="outline"
          onClick={() => {
            setCreating(!creating);
            create.reset();
          }}
        >
          {creating ? "Close" : "New webhook"}
        </Button>
      </PageHeader>
      <div className="grid gap-4">
        {creating && (
          <Card className="max-w-3xl">
            <CardHeader>
              <CardTitle>
                <h2>New webhook</h2>
              </CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={submit} className="grid gap-4">
                <WebhookFields draft={draft} onChange={setDraft} error={create.error} />
                <div>
                  <Button type="submit" disabled={create.isPending}>
                    Create webhook
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        )}
        {create.data && (
          <>
            <p className="text-sm" role="status">
              Created{" "}
              <Link
                to="/settings/webhooks/$webhookId"
                params={{ webhookId: String(create.data.id) }}
                className={cn(itemLink, "font-medium")}
              >
                {create.data.name}
              </Link>
              .
            </p>
            {create.data.format === "json" && <SecretNotice secret={create.data.secret} />}
          </>
        )}
        {webhooks.data?.items.length === 0 && (
          <p className="text-muted-foreground text-sm">No webhooks yet.</p>
        )}
        {webhooks.data && webhooks.data.items.length > 0 && (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Format</TableHead>
                <TableHead>Sends</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {webhooks.data.items.map((webhook) => (
                <TableRow key={webhook.id}>
                  <TableCell className="font-medium">
                    <Link
                      to="/settings/webhooks/$webhookId"
                      params={{ webhookId: String(webhook.id) }}
                      className={itemLink}
                    >
                      {webhook.name}
                    </Link>
                  </TableCell>
                  <TableCell>{FORMAT_LABELS[webhook.format]}</TableCell>
                  <TableCell>{filterSummary(webhook, testTypeLabel)}</TableCell>
                  <TableCell>
                    <Badge>{webhookStatus(webhook)}</Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        <Pager page={webhooks.data} size={PAGE} onOffset={setOffset} />
      </div>
    </>
  );
}
