import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { githubStartUrl } from "./githubSignIn";

/** A link that sends the browser through GitHub's sign-in, styled as a button. */
export function GitHubButton({
  children,
  invite,
  link,
  className,
}: {
  children: string;
  invite?: string;
  link?: boolean;
  className?: string;
}) {
  return (
    <a
      href={githubStartUrl({ invite, link })}
      className={cn(buttonVariants({ variant: "outline" }), className)}
    >
      {children}
    </a>
  );
}

/** A GitHub problem sent back to the page, shown beside its form. */
export function GitHubError({ message }: { message: string | undefined }) {
  if (message === undefined) return null;
  return (
    <p role="alert" className="text-destructive text-sm">
      {message}
    </p>
  );
}
