import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useId, useState } from "react";
import {
  getGetInstanceSettingsQueryKey,
  updateInstanceSettings,
  useGetInstanceSettings,
} from "@/api/generated";
import type { InstanceSettings, InstanceSettingsUpdate } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { FormError } from "./AuthCard";
import { Field, PageHeader } from "./Field";

/** Changes instance settings, keeping every row's copy of them current. */
function useUpdateInstanceSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: InstanceSettingsUpdate) => updateInstanceSettings(body),
    onSuccess: (updated) => {
      queryClient.setQueryData(getGetInstanceSettingsQueryKey(), updated);
    },
  });
}

/** Whether GitHub sign-in has an OAuth app to sign in through. */
function hasOAuthApp(settings: InstanceSettings): boolean {
  return settings.github_client_id !== null && settings.github_client_secret_set;
}

/**
 * Access, for admins: who may join, whether people without an account may look around,
 * and whether people may sign in with GitHub. Each switch saves as it is flipped.
 */
export function Access() {
  const settings = useGetInstanceSettings().data;
  const change = useUpdateInstanceSettings();
  if (!settings) return <PageHeader title="Access" />;
  const flip = (body: InstanceSettingsUpdate) => change.mutate(body);
  const busy = change.isPending;

  return (
    <>
      <PageHeader title="Access" />
      <div className="grid gap-4">
        <FormError error={change.error} />
        <div className="bg-card divide-y rounded-lg border">
          <SettingRow
            title="Open registration"
            hint={
              <>
                People may register without an Invite, at{" "}
                <code className="break-all">{window.location.origin}/register</code>. You approve
                each new account before it can be used.
              </>
            }
            control={(id) => (
              <Switch
                aria-labelledby={id}
                checked={settings.open_registration}
                disabled={busy}
                onCheckedChange={(on) => flip({ open_registration: on })}
              />
            )}
          />
          <SettingRow
            title="Public view"
            hint="People without an account can see what a member sees, minus private details."
            control={(id) => (
              <Switch
                aria-labelledby={id}
                checked={settings.public_view}
                disabled={busy}
                onCheckedChange={(on) => flip({ public_view: on })}
              />
            )}
          />
          <SettingRow
            title="Search engines"
            hint="Search engines may index the instance. This is separate from Public view: with Public view off, they can still index the sign-in page."
            control={(id) => (
              <Switch
                aria-labelledby={id}
                checked={settings.allow_search_engines}
                disabled={busy}
                onCheckedChange={(on) => flip({ allow_search_engines: on })}
              />
            )}
          />
          <GitHubSignIn settings={settings} busy={busy} onFlip={flip} />
        </div>
      </div>
    </>
  );
}

/** A setting's title and what it does, with its switch on the right, any `action` button
 * beside the switch, and anything else, such as a form, below. `control` gets the id of
 * the title, which names the switch. */
function SettingRow({
  title,
  hint,
  control,
  action,
  children,
}: {
  title: string;
  hint: ReactNode;
  control: (titleId: string) => ReactNode;
  action?: ReactNode;
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <section className="grid gap-3 p-5">
      {/* The switch keeps to the right on every row; on a phone the action, too wide to
          sit beside it, goes below the text instead. */}
      <div
        className={cn(
          "grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-6 gap-y-3",
          action && "sm:grid-cols-[minmax(0,1fr)_auto_auto] sm:gap-x-3",
        )}
      >
        <div className="sm:mr-3">
          <h2 id={id} className="text-sm font-medium">
            {title}
          </h2>
          <p className="text-muted-foreground mt-1 max-w-prose text-sm">{hint}</p>
        </div>
        {action && (
          <div className="col-start-1 row-start-2 sm:col-start-2 sm:row-start-1">{action}</div>
        )}
        <div className={cn("col-start-2 row-start-1 pt-0.5", action && "sm:col-start-3")}>
          {control(id)}
        </div>
      </div>
      {children}
    </section>
  );
}

/** GitHub sign-in: its switch, which needs an OAuth app, and the app's form behind a
 * button. The secret is write-only. */
function GitHubSignIn({
  settings,
  busy,
  onFlip,
}: {
  settings: InstanceSettings;
  busy: boolean;
  onFlip: (body: InstanceSettingsUpdate) => void;
}) {
  const [editing, setEditing] = useState(false);
  const hasApp = hasOAuthApp(settings);
  return (
    <SettingRow
      title="GitHub sign-in"
      hint={
        hasApp
          ? "People may join and sign in with GitHub as well as a password. Turning it off leaves accounts that sign in only with GitHub needing a password-reset link."
          : "People may join and sign in with GitHub as well as a password. It needs an OAuth app at GitHub first."
      }
      action={
        <Button variant="outline" size="sm" onClick={() => setEditing(!editing)}>
          {editing ? "Cancel" : hasApp ? "Edit OAuth app" : "Set up OAuth app"}
        </Button>
      }
      control={(id) => (
        <Switch
          aria-labelledby={id}
          checked={settings.github_sign_in}
          // Without an app it can't be switched on, but it can always be switched off.
          disabled={busy || (!hasApp && !settings.github_sign_in)}
          onCheckedChange={(on) => onFlip({ github_sign_in: on })}
        />
      )}
    >
      {editing && (
        <div className="bg-muted/50 rounded-md p-4">
          <OAuthAppForm settings={settings} onSaved={() => setEditing(false)} />
        </div>
      )}
    </SettingRow>
  );
}

/** The OAuth app GitHub sign-in uses. An admin registers it at GitHub with the callback
 * URL shown, then enters its client ID and secret here. */
function OAuthAppForm({ settings, onSaved }: { settings: InstanceSettings; onSaved: () => void }) {
  const change = useUpdateInstanceSettings();

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const clientId = String(form.get("github_client_id")).trim();
    const secret = String(form.get("github_client_secret"));
    change.mutate(
      { github_client_id: clientId || undefined, github_client_secret: secret || undefined },
      { onSuccess: onSaved },
    );
  }

  return (
    <form onSubmit={save} className="grid gap-4 text-sm">
      <div className="grid gap-2">
        <p className="text-muted-foreground">
          Register an OAuth app at GitHub with this callback URL, then enter its client ID and
          secret.
        </p>
        <pre className="bg-muted overflow-x-auto rounded p-3 font-mono text-xs">
          {settings.github_callback_url}
        </pre>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Client ID">
          {(id) => (
            <Input
              id={id}
              name="github_client_id"
              defaultValue={settings.github_client_id ?? ""}
              autoComplete="off"
            />
          )}
        </Field>
        <Field label="Client secret">
          {(id) => (
            <Input
              id={id}
              name="github_client_secret"
              type="password"
              autoComplete="off"
              placeholder={settings.github_client_secret_set ? "Saved; type to replace" : ""}
            />
          )}
        </Field>
      </div>
      <FormError
        error={change.error}
        labels={{ github_client_id: "Client ID", github_client_secret: "Client secret" }}
      />
      <div>
        <Button type="submit" size="sm" disabled={change.isPending}>
          Save OAuth app
        </Button>
      </div>
    </form>
  );
}
