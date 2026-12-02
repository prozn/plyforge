import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getRouteApi, Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import {
  getGetMeQueryKey,
  type RegisterRequest,
  register,
  useGetRegistration,
  usePreviewInvite,
} from "@/api/generated/plyforge";
import { Button } from "@/components/ui/button";
import { NewPasswordFields, newPassword, UsernameField } from "./AccountFields";
import { AuthCard, FormError } from "./AuthCard";
import { ROLE_LABELS } from "./userLabels";

const route = getRouteApi("/register");

/**
 * Joining the instance: with an Invite's link, as its role and straight in; without
 * one, while registration is open, to wait for an admin's approval.
 */
export function Register() {
  const { invite } = route.useSearch();
  const preview = usePreviewInvite(invite ?? "", {
    query: { enabled: invite !== undefined, retry: false },
  });
  const registration = useGetRegistration({ query: { enabled: invite === undefined } });

  if (invite !== undefined) {
    if (preview.error) {
      return (
        <Closed
          title="This Invite can't be used"
          message="It was used or revoked, or it expired. Ask an admin for a new one."
        />
      );
    }
    if (!preview.data) return null;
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
      <Link to="/sign-in" search={{}} className="text-sm underline underline-offset-2">
        Sign in to an existing account
      </Link>
    </AuthCard>
  );
}

function RegisterForm({ invite, description }: { invite?: string; description: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [mismatch, setMismatch] = useState<Error | null>(null);
  const mutation = useMutation({
    mutationFn: (body: RegisterRequest) => register(body),
    onSuccess: async (me) => {
      queryClient.setQueryData(getGetMeQueryKey(), me);
      await navigate({ to: me.status === "pending" ? "/awaiting-approval" : "/" });
    },
  });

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
        <UsernameField />
        <NewPasswordFields />
        <FormError error={mismatch ?? mutation.error} />
        <Button type="submit" disabled={mutation.isPending}>
          Create account
        </Button>
      </form>
    </AuthCard>
  );
}
