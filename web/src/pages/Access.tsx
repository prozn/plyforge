// PROTOTYPE, never merge. Question: how should Settings › Access lay out Registration,
// Public view and GitHub sign-in? Three variants via ?variant=A|B|C, starting from
// ?data=closed|open. Changes live in memory; nothing reaches the instance.
import { type FormEvent, type ReactNode, useId, useState } from "react";
import { PrototypeSwitcher, useUrlChoice } from "@/components/PrototypeSwitcher";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { Field, PageHeader } from "./Field";

interface State {
  registration: boolean;
  publicView: boolean;
  search: boolean;
  github: boolean;
  clientId: string;
  secretSet: boolean;
}
interface Props {
  s: State;
  set: (change: Partial<State>) => void;
}

const SAMPLES = {
  closed: {
    registration: false,
    publicView: false,
    search: false,
    github: false,
    clientId: "",
    secretSet: false,
  },
  open: {
    registration: true,
    publicView: true,
    search: true,
    github: true,
    clientId: "Ov23liExampleClientId",
    secretSet: true,
  },
} satisfies Record<string, State>;

const VARIANTS = [
  { key: "A", name: "Cards" },
  { key: "B", name: "Switch list" },
  { key: "C", name: "Choices, with a summary" },
] as const;

const REGISTER_URL = `${window.location.origin}/register`;
const CALLBACK_URL = `${window.location.origin}/auth/github/callback`;

const TEXT = {
  registration:
    "People may register without an Invite. You approve each new account before it can be used.",
  publicView: "People without an account can see what a member sees, minus private details.",
  search:
    "Separate from Public view: with Public view off, search engines can still index the sign-in page.",
  github: "People may join and sign in with GitHub as well as a password.",
  githubOff: "Turning it off leaves accounts with no password needing a password-reset link.",
  needsApp: "Save an OAuth app first.",
};

export function Access() {
  const [variant, setVariant] = useUrlChoice("variant", ["A", "B", "C"] as const, "A");
  const [data, setData] = useUrlChoice("data", ["closed", "open"] as const, "closed");
  return (
    <div className="pb-20">
      <PageHeader title="Access" />
      <Page key={variant + data} variant={variant} initial={SAMPLES[data]} />
      <PrototypeSwitcher
        variants={VARIANTS}
        variant={variant}
        onVariant={setVariant}
        data={["closed", "open"] as const}
        current={data}
        onData={setData}
      />
    </div>
  );
}

function Page({ variant, initial }: { variant: "A" | "B" | "C"; initial: State }) {
  const [s, setState] = useState<State>(initial);
  const set = (change: Partial<State>) => setState((old) => ({ ...old, ...change }));
  if (variant === "A") return <VariantA s={s} set={set} />;
  if (variant === "B") return <VariantB s={s} set={set} />;
  return <VariantC s={s} set={set} />;
}

const hasApp = (s: State) => s.clientId !== "" && s.secretSet;

function OAuthForm({ s, set, onSaved }: Props & { onSaved?: () => void }) {
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    set({
      clientId: String(form.get("id")).trim(),
      secretSet: s.secretSet || String(form.get("secret")) !== "",
    });
    onSaved?.();
  }
  return (
    <form onSubmit={save} className="grid gap-4">
      <div className="grid gap-2 text-sm">
        <p className="text-muted-foreground">
          Register an OAuth app at GitHub with this callback URL, then enter its client ID and
          secret.
        </p>
        <pre className="bg-muted overflow-x-auto rounded p-3 font-mono text-xs">{CALLBACK_URL}</pre>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Client ID">
          {(id) => <Input id={id} name="id" defaultValue={s.clientId} autoComplete="off" />}
        </Field>
        <Field label="Client secret">
          {(id) => (
            <Input
              id={id}
              name="secret"
              type="password"
              autoComplete="off"
              placeholder={s.secretSet ? "Saved; type to replace" : ""}
            />
          )}
        </Field>
      </div>
      <div>
        <Button type="submit" variant="outline" size="sm">
          Save OAuth app
        </Button>
      </div>
    </form>
  );
}

function Check({
  label,
  hint,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  hint?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  const id = useId();
  return (
    <div className={cn("grid grid-cols-[auto_1fr] gap-x-3 gap-y-1", disabled && "opacity-60")}>
      <input
        id={id}
        type="checkbox"
        className="accent-brand mt-0.5 size-4"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
      />
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      {hint && <p className="text-muted-foreground col-start-2 text-sm">{hint}</p>}
    </div>
  );
}

/** A: one full-width card per topic, in the order of the page's old sidebar. */
function VariantA({ s, set }: Props) {
  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader>
          <CardTitle>
            <h2>Registration</h2>
          </CardTitle>
        </CardHeader>
        <CardContent>
          <Check
            label="Open registration"
            hint={
              <>
                {TEXT.registration} They register at <code>{REGISTER_URL}</code>.
              </>
            }
            checked={s.registration}
            onChange={(registration) => set({ registration })}
          />
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>
            <h2>Public view</h2>
          </CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4">
          <Check
            label="Enable Public view"
            hint={TEXT.publicView}
            checked={s.publicView}
            onChange={(publicView) => set({ publicView })}
          />
          <Check
            label="Allow search engines"
            hint={TEXT.search}
            checked={s.search}
            onChange={(search) => set({ search })}
          />
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>
            <h2>GitHub sign-in</h2>
          </CardTitle>
          <CardDescription>{TEXT.github}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-6">
          <Check
            label="Allow GitHub sign-in"
            hint={hasApp(s) ? TEXT.githubOff : TEXT.needsApp}
            checked={s.github}
            disabled={!hasApp(s)}
            onChange={(github) => set({ github })}
          />
          <div className="border-t pt-6">
            <OAuthForm s={s} set={set} />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function Switch({
  label,
  on,
  disabled,
  onChange,
}: {
  label: string;
  on: boolean;
  disabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={cn(
        "relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-40",
        on ? "bg-primary" : "bg-border-strong",
      )}
    >
      <span
        className={cn(
          "absolute top-0.5 left-0.5 size-4 rounded-full bg-white transition-transform",
          on && "translate-x-4",
        )}
      />
    </button>
  );
}

function SwitchRow({
  label,
  hint,
  children,
  below,
}: {
  label: string;
  hint: ReactNode;
  children: ReactNode;
  below?: ReactNode;
}) {
  return (
    <div className="p-5">
      <div className="flex items-center gap-6">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-medium">{label}</h2>
          <p className="text-muted-foreground mt-1 max-w-prose text-sm">{hint}</p>
        </div>
        {children}
      </div>
      {below}
    </div>
  );
}

/** B: a single list, every setting a row with its switch on the right. The OAuth app is
 * tucked away until it is being set up. */
function VariantB({ s, set }: Props) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="bg-card divide-y rounded-lg border">
      <SwitchRow
        label="Open registration"
        hint={
          <>
            {TEXT.registration} They register at <code>{REGISTER_URL}</code>.
          </>
        }
      >
        <Switch
          label="Open registration"
          on={s.registration}
          onChange={(registration) => set({ registration })}
        />
      </SwitchRow>
      <SwitchRow label="Public view" hint={TEXT.publicView}>
        <Switch
          label="Public view"
          on={s.publicView}
          onChange={(publicView) => set({ publicView })}
        />
      </SwitchRow>
      <SwitchRow label="Search engines" hint={TEXT.search}>
        <Switch label="Search engines" on={s.search} onChange={(search) => set({ search })} />
      </SwitchRow>
      <SwitchRow
        label="GitHub sign-in"
        hint={
          <>
            {TEXT.github} {hasApp(s) ? TEXT.githubOff : "It needs an OAuth app."}
          </>
        }
        below={
          editing && (
            <div className="bg-muted/50 mt-4 rounded-md p-4">
              <OAuthForm s={s} set={set} onSaved={() => setEditing(false)} />
            </div>
          )
        }
      >
        <Button variant="outline" size="sm" onClick={() => setEditing(!editing)}>
          {editing ? "Cancel" : hasApp(s) ? "Edit OAuth app" : "Set up"}
        </Button>
        <Switch
          label="GitHub sign-in"
          on={s.github}
          disabled={!hasApp(s)}
          onChange={(github) => set({ github })}
        />
      </SwitchRow>
    </div>
  );
}

function Radio({
  name,
  label,
  hint,
  checked,
  onChoose,
}: {
  name: string;
  label: string;
  hint: ReactNode;
  checked: boolean;
  onChoose: () => void;
}) {
  return (
    <label
      className={cn(
        "bg-card grid cursor-pointer grid-cols-[auto_1fr] content-start gap-x-3 gap-y-1 rounded-lg border p-4",
        checked && "border-brand bg-brand-soft",
      )}
    >
      <input
        type="radio"
        name={name}
        className="accent-brand mt-0.5 size-4"
        checked={checked}
        onChange={onChoose}
      />
      <span className="text-sm font-medium">{label}</span>
      <span className="text-muted-foreground col-start-2 text-sm">{hint}</span>
    </label>
  );
}

function Question({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <section className="grid gap-4 border-t pt-6 lg:grid-cols-[14rem_1fr]">
      <div>
        <h2 className="font-semibold">{title}</h2>
        <p className="text-muted-foreground mt-1 text-sm">{note}</p>
      </div>
      <div className="grid gap-4">{children}</div>
    </section>
  );
}

/** C: three questions answered by choosing, under a sentence saying how things stand now. */
function VariantC({ s, set }: Props) {
  return (
    <div className="grid gap-6">
      <p className="text-lg">
        <strong className="font-semibold">{s.publicView ? "Anyone" : "Only members"}</strong> can
        see this instance. People join{" "}
        <strong className="font-semibold">
          {s.registration ? "by Invite, or by registering and waiting for approval" : "by Invite"}
        </strong>
        , and sign in with{" "}
        <strong className="font-semibold">{s.github ? "a password or GitHub" : "a password"}</strong>
        .
      </p>
      <Question title="Who can look around" note="Public view">
        <div className="grid gap-4 sm:grid-cols-2">
          <Radio
            name="view"
            label="Members only"
            hint="Everyone else sees the sign-in page."
            checked={!s.publicView}
            onChoose={() => set({ publicView: false })}
          />
          <Radio
            name="view"
            label="Anyone"
            hint={TEXT.publicView}
            checked={s.publicView}
            onChoose={() => set({ publicView: true })}
          />
        </div>
        <Check
          label="Allow search engines"
          hint={TEXT.search}
          checked={s.search}
          onChange={(search) => set({ search })}
        />
      </Question>
      <Question title="Who can join" note="Registration">
        <div className="grid gap-4 sm:grid-cols-2">
          <Radio
            name="join"
            label="Invite only"
            hint="People need an Invite link from an admin."
            checked={!s.registration}
            onChoose={() => set({ registration: false })}
          />
          <Radio
            name="join"
            label="Open, with approval"
            hint="Anyone may register. You approve each account before it can be used."
            checked={s.registration}
            onChoose={() => set({ registration: true })}
          />
        </div>
      </Question>
      <Question title="How they sign in" note="Passwords always work. GitHub is optional.">
        <Check
          label="Allow GitHub sign-in"
          hint={hasApp(s) ? TEXT.githubOff : TEXT.needsApp}
          checked={s.github}
          disabled={!hasApp(s)}
          onChange={(github) => set({ github })}
        />
        <div className="bg-card rounded-lg border p-4">
          <OAuthForm s={s} set={set} />
        </div>
      </Question>
    </div>
  );
}
