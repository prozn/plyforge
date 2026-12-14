import { keepPreviousData, useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { ApiProblem } from "@/api/fetcher";
import {
  deleteWebhook,
  getGetWebhookQueryKey,
  getListWebhookDeliveriesQueryKey,
  getListWebhooksQueryKey,
  redeliverWebhookDelivery,
  regenerateWebhookSecret,
  sendWebhookTestEvent,
  updateWebhook,
  useGetWebhook,
  useListWebhookDeliveries,
} from "@/api/generated";
import type { Webhook, WebhookUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { inlineLink, itemLink } from "@/components/ui/link";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { FormError } from "./AuthCard";
import { Badge } from "./Badge";
import { PageHeader } from "./Field";
import { Pager } from "./Pager";
import { formatTime } from "./tokenLabels";
import { draftOf, SecretNotice, type WebhookDraft, WebhookFields } from "./WebhookFields";
import { deliveryLabel, eventLabel, webhookStatus } from "./webhookLabels";

const route = getRouteApi("/_app/settings/webhooks/$webhookId");
const PAGE = 25;

/** A webhook: its settings, its secret and its delivery log, with Redeliver. */
export function WebhookPage() {
  const webhookId = Number(route.useParams().webhookId);
  const webhook = useGetWebhook(webhookId);
  if (webhook.error instanceof ApiProblem && webhook.error.status === 404) {
    return (
      <section className="py-16 text-center">
        <h1 className="text-2xl font-semibold tracking-tight">No such webhook</h1>
        <Link to="/settings/webhooks" className={cn(inlineLink, "mt-2 inline-block text-sm")}>
          All webhooks
        </Link>
      </section>
    );
  }

  return (
    <>
      <p className="mb-2 text-sm">
        <Link to="/settings/webhooks" className={cn(itemLink, "text-muted-foreground")}>
          ← Webhooks
        </Link>
      </p>
      {webhook.data && <WebhookDetail webhook={webhook.data} />}
    </>
  );
}

function WebhookDetail({ webhook }: { webhook: Webhook }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [draft, setDraft] = useState<WebhookDraft>(() => draftOf(webhook));
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: getGetWebhookQueryKey(webhook.id) });
    await queryClient.invalidateQueries({ queryKey: getListWebhooksQueryKey() });
  };
  const refreshLog = () =>
    queryClient.invalidateQueries({ queryKey: getListWebhookDeliveriesQueryKey(webhook.id) });
  const update = useMutation({
    mutationFn: (body: WebhookUpdate) => updateWebhook(webhook.id, body),
    onSuccess: refresh,
  });
  const secret = useMutation({
    mutationFn: () => regenerateWebhookSecret(webhook.id),
  });
  const test = useMutation({
    mutationFn: () => sendWebhookTestEvent(webhook.id),
    onSuccess: refreshLog,
  });
  const remove = useMutation({
    mutationFn: () => deleteWebhook(webhook.id),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: getListWebhooksQueryKey() });
      await navigate({ to: "/settings/webhooks" });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    update.mutate(draft);
  }

  return (
    <>
      <PageHeader title={webhook.name}>
        <Badge>{webhookStatus(webhook)}</Badge>
        <Button
          variant="outline"
          size="sm"
          disabled={update.isPending}
          onClick={() => update.mutate({ enabled: !webhook.enabled })}
        >
          {webhook.enabled ? "Turn off" : "Turn on"}
        </Button>
        <Button variant="outline" size="sm" disabled={test.isPending} onClick={() => test.mutate()}>
          Send test event
        </Button>
        <Button
          variant="outline"
          size="sm"
          className="text-negative"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(`Delete “${webhook.name}” and its delivery log?`)) remove.mutate();
          }}
        >
          Delete
        </Button>
      </PageHeader>
      {webhook.auto_disabled_at !== null && (
        <p className="mb-4 text-sm text-warning" role="status">
          Turned off by the instance at {formatTime(webhook.auto_disabled_at)} after a day of only
          failed deliveries. Fix the receiver, then turn it back on.
        </p>
      )}
      <FormError error={test.error ?? remove.error} />
      <div className="grid gap-6 lg:grid-cols-[1fr_24rem]">
        <Deliveries webhookId={webhook.id} />
        <div className="grid content-start gap-6">
          <Card>
            <CardHeader>
              <CardTitle>
                <h2>Settings</h2>
              </CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={submit} className="grid gap-4">
                <WebhookFields draft={draft} onChange={setDraft} error={update.error} />
                <Button type="submit" disabled={update.isPending}>
                  Save
                </Button>
              </form>
            </CardContent>
          </Card>
          {webhook.format === "json" && (
            <Card>
              <CardHeader>
                <CardTitle>
                  <h2>Signing secret</h2>
                </CardTitle>
              </CardHeader>
              <CardContent className="grid gap-3">
                {secret.data && <SecretNotice secret={secret.data.secret} />}
                <FormError error={secret.error} />
                <Button
                  variant="outline"
                  disabled={secret.isPending}
                  onClick={() => {
                    const question = "Regenerate the secret? The old one stops working at once.";
                    if (window.confirm(question)) secret.mutate();
                  }}
                >
                  Regenerate secret
                </Button>
              </CardContent>
            </Card>
          )}
        </div>
      </div>
    </>
  );
}

/** The webhook's delivery log, newest first, refreshed while deliveries are pending. */
function Deliveries({ webhookId }: { webhookId: number }) {
  const [offset, setOffset] = useState(0);
  const queryClient = useQueryClient();
  const deliveries = useListWebhookDeliveries(
    webhookId,
    { limit: PAGE, offset },
    {
      query: {
        placeholderData: keepPreviousData,
        refetchInterval: (query) =>
          query.state.data?.items.some((d) => d.state === "pending") ? 5_000 : false,
      },
    },
  );
  const redeliver = useMutation({
    mutationFn: (deliveryId: number) => redeliverWebhookDelivery(webhookId, deliveryId),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: getListWebhookDeliveriesQueryKey(webhookId) }),
  });

  return (
    <section className="grid content-start gap-3">
      <h2 className="font-semibold">Deliveries</h2>
      <p className="text-muted-foreground text-xs">
        Sent within about 10 seconds and kept for 14 days. A failed delivery is retried up to 6
        times over about an hour.
      </p>
      <FormError error={redeliver.error} />
      {deliveries.data?.items.length === 0 && (
        <p className="text-muted-foreground text-sm">No deliveries yet.</p>
      )}
      {deliveries.data && deliveries.data.items.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Event</TableHead>
              <TableHead>Queued</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Response</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {deliveries.data.items.map((delivery) => (
              <TableRow key={delivery.id}>
                <TableCell>{eventLabel(delivery.type)}</TableCell>
                <TableCell>{formatTime(delivery.created_at)}</TableCell>
                <TableCell>
                  {deliveryLabel(delivery)}
                  {delivery.next_attempt_at && (
                    <span className="text-muted-foreground block text-xs">
                      Next try {formatTime(delivery.next_attempt_at)}
                    </span>
                  )}
                </TableCell>
                <TableCell className="max-w-64">
                  {delivery.status_code !== null && (
                    <span className="font-mono text-xs">{delivery.status_code} </span>
                  )}
                  <span className="text-muted-foreground block truncate text-xs">
                    {delivery.snippet}
                  </span>
                  {delivery.attempts.length > 1 && (
                    <details className="text-xs">
                      <summary className="text-muted-foreground cursor-pointer">
                        Every attempt
                      </summary>
                      <ol className="mt-1 grid gap-1">
                        {delivery.attempts.map((attempt) => (
                          <li key={attempt.at}>
                            {formatTime(attempt.at)}:{" "}
                            <span className="font-mono">
                              {attempt.status_code ?? "no response"}
                            </span>{" "}
                            <span className="text-muted-foreground break-words">
                              {attempt.snippet}
                            </span>
                          </li>
                        ))}
                      </ol>
                    </details>
                  )}
                </TableCell>
                <TableCell className="text-right">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={redeliver.isPending}
                    onClick={() => redeliver.mutate(delivery.id)}
                  >
                    Redeliver
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <Pager page={deliveries.data} size={PAGE} onOffset={setOffset} />
    </section>
  );
}
