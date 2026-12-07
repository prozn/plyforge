import { useListEngines } from "@/api/generated";
import type { TestType, Webhook, WebhookFormat } from "@/api/generated/model";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Field } from "./Field";
import { fieldErrors } from "./newTestForm";
import { Messages } from "./SettingLine";
import { TEST_TYPE_LABELS } from "./testLabels";
import {
  DEFAULT_EVENTS,
  EVENT_LABELS,
  FORMAT_LABELS,
  FORMATS,
  SUBSCRIBABLE_EVENTS,
  type SubscribableEvent,
  TEST_TYPES,
} from "./webhookLabels";

/** What the webhook form edits. */
export interface WebhookDraft {
  name: string;
  url: string;
  format: WebhookFormat;
  event_types: SubscribableEvent[];
  engines: string[];
  test_types: TestType[];
}

export const NEW_WEBHOOK: WebhookDraft = {
  name: "",
  url: "",
  format: "json",
  event_types: DEFAULT_EVENTS,
  engines: [],
  test_types: [],
};

export function draftOf(webhook: Webhook): WebhookDraft {
  return {
    name: webhook.name,
    url: webhook.url,
    format: webhook.format,
    event_types: SUBSCRIBABLE_EVENTS.filter((type) => webhook.event_types.includes(type)),
    engines: webhook.engines,
    test_types: webhook.test_types,
  };
}

// The fields the form shows, so a message naming another goes with the rest.
const FIELDS = new Set(["name", "url", "format", "event_types", "engines", "test_types"]);

function elsewhere(fields: Record<string, string[]>): string[] {
  return Object.entries(fields).flatMap(([field, messages]) => (FIELDS.has(field) ? [] : messages));
}

function toggled<T>(values: T[], value: T, on: boolean): T[] {
  return on ? [...values.filter((v) => v !== value), value] : values.filter((v) => v !== value);
}

/**
 * A webhook's settings: where it sends, in what form, and which events. The server's
 * refusal of a save, `error`, shows under the fields it names.
 */
export function WebhookFields({
  draft,
  onChange,
  error,
}: {
  draft: WebhookDraft;
  onChange: (draft: WebhookDraft) => void;
  error: Error | null;
}) {
  const engines = useListEngines({ limit: 200 }).data?.items ?? [];
  const set = (changes: Partial<WebhookDraft>) => onChange({ ...draft, ...changes });
  const problems = fieldErrors(error);

  return (
    <>
      <Field label="Name">
        {(id) => (
          <Input
            id={id}
            required
            aria-invalid={problems.fields.name !== undefined}
            value={draft.name}
            onChange={(event) => set({ name: event.target.value })}
          />
        )}
      </Field>
      <Messages errors={problems.fields.name} />
      <Field label="URL" hint="Discord and Slack give one when you add an incoming webhook.">
        {(id) => (
          <Input
            id={id}
            type="url"
            required
            aria-invalid={problems.fields.url !== undefined}
            value={draft.url}
            onChange={(event) => set({ url: event.target.value })}
          />
        )}
      </Field>
      <Messages errors={problems.fields.url} />
      <Field
        label="Format"
        hint={
          draft.format === "json"
            ? "Redacted snapshots, signed per Standard Webhooks with the webhook's secret."
            : "A title, the result line and a link. Unsigned: the URL is the secret."
        }
      >
        {(id) => (
          <NativeSelect
            id={id}
            value={draft.format}
            onChange={(event) => {
              const format = FORMATS.find((f) => f === event.target.value);
              if (format) set({ format });
            }}
          >
            {FORMATS.map((format) => (
              <option key={format} value={format}>
                {FORMAT_LABELS[format]}
              </option>
            ))}
          </NativeSelect>
        )}
      </Field>
      <Messages errors={problems.fields.format} />
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Events</legend>
        <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
          {SUBSCRIBABLE_EVENTS.map((type) => (
            <label key={type} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={draft.event_types.includes(type)}
                onChange={(event) =>
                  set({ event_types: toggled(draft.event_types, type, event.target.checked) })
                }
              />
              {EVENT_LABELS[type]}
            </label>
          ))}
        </div>
        <Messages errors={problems.fields.event_types} />
      </fieldset>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Engines</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
          {engines.map((engine) => (
            <label key={engine.slug} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={draft.engines.includes(engine.slug)}
                onChange={(event) =>
                  set({ engines: toggled(draft.engines, engine.slug, event.target.checked) })
                }
              />
              {engine.name}
            </label>
          ))}
        </div>
        <p className="text-muted-foreground text-xs">
          Test events only. None ticked allows any Engine.
        </p>
        <Messages errors={problems.fields.engines} />
      </fieldset>
      <fieldset className="grid gap-2">
        <legend className="text-sm font-medium">Test types</legend>
        <div className="flex flex-wrap gap-4 text-sm">
          {TEST_TYPES.map((type) => (
            <label key={type} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={draft.test_types.includes(type)}
                onChange={(event) =>
                  set({ test_types: toggled(draft.test_types, type, event.target.checked) })
                }
              />
              {TEST_TYPE_LABELS[type]}
            </label>
          ))}
        </div>
        <p className="text-muted-foreground text-xs">
          Test events only. None ticked allows any type.
        </p>
        <Messages errors={problems.fields.test_types} />
      </fieldset>
      <Messages errors={[...problems.rest, ...elsewhere(problems.fields)]} />
    </>
  );
}

/** Shows a new signing secret once, for the admin to copy into their receiver. */
export function SecretNotice({ secret }: { secret: string }) {
  return (
    <div className="rounded-md border p-4 text-sm" role="status">
      <p className="font-medium">Copy the signing secret now: it won't be shown again.</p>
      <pre className="bg-muted mt-2 overflow-x-auto rounded p-3 font-mono text-xs">{secret}</pre>
    </div>
  );
}
