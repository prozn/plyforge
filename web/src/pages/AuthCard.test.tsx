// @vitest-environment happy-dom
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { problemOf } from "@/api/fetcher";
import { FormError } from "./AuthCard";

it("explains a throttled sign-in with the server's wait time", async () => {
  const error = await problemOf(
    Response.json(
      {
        type: "sign-in-throttled",
        title: "Too Many Requests",
        status: 429,
        detail: "Too many sign-in attempts from this address. Try again in 50 seconds.",
      },
      { status: 429, headers: { "Retry-After": "50" } },
    ),
  );
  const container = document.createElement("div");
  container.innerHTML = renderToStaticMarkup(<FormError error={error} />);

  expect(container.querySelector('[role="alert"]')?.textContent).toBe(
    "Too many sign-in attempts from this address. Try again in 50 seconds.",
  );
});
