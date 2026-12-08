import type { ReactNode } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { problemMessages } from "@/lib/problems";

/** The centred card the signed-out pages share. */
export function AuthCard({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <main className="flex min-h-svh items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex justify-center">
          <img
            src="/rook-wordmark-adaptive.svg"
            alt="Plyforge"
            width={133.37}
            height={32}
            className="h-12 w-auto"
          />
        </div>
        <Card>
          <CardHeader>
            <CardTitle>
              <h1>{title}</h1>
            </CardTitle>
            <CardDescription>{description}</CardDescription>
          </CardHeader>
          <CardContent>{children}</CardContent>
        </Card>
      </div>
    </main>
  );
}

/** What the server rejected, naming each field by `labels`, its form label. */
export function FormError({
  error,
  labels,
}: {
  error: Error | null;
  labels?: Record<string, string>;
}) {
  if (error === null) return null;
  return (
    <div role="alert" className="text-destructive grid gap-1 text-sm">
      {problemMessages(error, labels).map((message) => (
        <p key={message}>{message}</p>
      ))}
    </div>
  );
}
