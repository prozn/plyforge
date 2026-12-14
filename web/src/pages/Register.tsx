import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  getGetMeQueryKey,
  register,
  useGetGithubIdentity,
  useGetRegistration,
  usePreviewInvite,
} from "@/api/generated";
import type { RegisterRequest } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { inlineLink } from "@/components/ui/link";
import { cn } from "@/lib/utils";
import { NewPasswordFields, newPassword, UsernameField } from "./AccountFields";
import { AuthCard, FormError } from "./AuthCard";
import { GitHubButton, GitHubError } from "./GitHubButton";
import { githubErrorMessage } from "./githubSignIn";
import { ROLE_LABELS } from "./userLabels";

const route = getRouteApi("/register");

/**
 * Joining the instance: with an Invite's link, as its role and straight in; without
 * one, while registration is open, to wait for an admin's approval. People sign up
 * with a password or, where the instance offers it, with GitHub.
 */
export function Register() {
  const { invite } = route.useSearch();
  const preview = usePreviewInvite(invite ?? "", {
    query: { enabled: invite !== undefined, retry: false },
  });
  const registration = useGetRegistration();

  if (invite !== undefined) {
    if (preview.error) {
      return (
        <Closed
          title="This Invite can't be used"
          message="It was used or revoked, or it expired. Ask an admin for a new one."
        />
      );
    }
    if (!preview.data || !registration.data) return null;
    return (
      <RegisterForm
        invite={invite}
        description={`You're invited to join this instance as ${ROLE_LABELS[preview.data.role].toLowerCase()}.`}
      />
    );
  }
  if (!registration.data) return null;
  if (!registration.data.open) {
    return (
      <Closed
        title="Registration is closed"
        message="This instance takes new members by Invite only. Ask an admin for one."
      />
    );
  }
  return <RegisterForm description="An admin approves new accounts before they can be used." />;
}

function Closed({ title, message }: { title: string; message: string }) {
  return (
    <AuthCard title={title} description={message}>
      <Link to="/sign-in" search={{}} className={cn(inlineLink, "text-sm")}>
        Sign in to an existing account
      </Link>
    </AuthCard>
  );
}

type FormProps = { invite?: string; description: string };

function RegisterForm(props: FormProps) {
  const { github } = route.useSearch();
  const offersGitHub = useGetRegistration().data?.github ?? false;
  if (github && offersGitHub) return <GitHubRegisterForm {...props} />;
  return <PasswordRegisterForm {...props} offersGitHub={offersGitHub} />;
}

/** Joins, signs the new account in and shows it its first page. */
function useRegister() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: RegisterRequest) => register(body),
    onSuccess: async (me) => {
      queryClient.setQueryData(getGetMeQueryKey(), me);
      await navigate({ to: me.status === "pending" ? "/awaiting-approval" : "/" });
    },
  });
}

function PasswordRegisterForm({
  invite,
  description,
  offersGitHub,
}: FormProps & { offersGitHub: boolean }) {
  const { github_error } = route.useSearch();
  const [mismatch, setMismatch] = useState<Error | null>(null);
  const mutation = useRegister();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const password = newPassword(form);
    if (password instanceof Error) {
      setMismatch(password);
      return;
    }
    setMismatch(null);
    mutation.mutate({ username: String(form.get("username")), password, invite });
  }

  return (
    <AuthCard title="Create your account" description={description}>
      <form onSubmit={submit} className="grid gap-4">
        <GitHubError message={githubErrorMessage(github_error)} />
        <UsernameField />
        <NewPasswordFields />
        <FormError error={mismatch ?? mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Create account
        </Button>
        {offersGitHub && <GitHubButton invite={invite}>Sign up with GitHub</GitHubButton>}
      </form>
    </AuthCard>
  );
}

/** Joining with the GitHub account GitHub just sent back, which links to no account. */
function GitHubRegisterForm({ invite, description }: FormProps) {
  const identity = useGetGithubIdentity({ query: { retry: false } });
  const mutation = useRegister();

  if (identity.error) {
    return (
      <AuthCard
        title="Sign in with GitHub again"
        description="It has been too long since you signed in with GitHub."
      >
        <GitHubButton invite={invite} className="w-full">
          Sign up with GitHub
        </GitHubButton>
      </AuthCard>
    );
  }
  if (!identity.data) return null;
  const { login } = identity.data;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    mutation.mutate({ username: String(form.get("username")), github: true, invite });
  }

  return (
    <AuthCard title="Create your account" description={description}>
      <form onSubmit={submit} className="grid gap-4">
        <p className="text-sm">
          You'll sign in with the GitHub account <span className="font-medium">{login}</span>.
        </p>
        <UsernameField defaultValue={login} />
        <FormError error={mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Create account
        </Button>
      </form>
    </AuthCard>
  );
}
