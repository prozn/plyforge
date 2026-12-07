import { useId } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** A new account's username, as the server accepts it. */
export function UsernameField({ defaultValue }: { defaultValue?: string }) {
  const id = useId();
  return (
    <div className="grid gap-2">
      <Label htmlFor={id}>Username</Label>
      <Input
        id={id}
        name="username"
        autoComplete="username"
        defaultValue={defaultValue}
        required
        maxLength={39}
        pattern="[A-Za-z0-9][A-Za-z0-9_\-]*"
        autoFocus
      />
    </div>
  );
}

/** A new password, typed twice. Read it with `newPassword`. */
export function NewPasswordFields({
  autoFocus = false,
  label = "Password",
  confirmLabel = "Confirm password",
}: {
  autoFocus?: boolean;
  label?: string;
  confirmLabel?: string;
}) {
  const passwordId = useId();
  const confirmId = useId();
  return (
    <>
      <div className="grid gap-2">
        <Label htmlFor={passwordId}>{label}</Label>
        <Input
          id={passwordId}
          name="password"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
          autoFocus={autoFocus}
        />
      </div>
      <div className="grid gap-2">
        <Label htmlFor={confirmId}>{confirmLabel}</Label>
        <Input
          id={confirmId}
          name="confirm"
          type="password"
          autoComplete="new-password"
          minLength={8}
          required
        />
      </div>
    </>
  );
}

/** The password from `NewPasswordFields`, or an error when the two don't match. */
export function newPassword(form: FormData): string | Error {
  const password = String(form.get("password"));
  return password === String(form.get("confirm"))
    ? password
    : new Error("The passwords don't match.");
}
