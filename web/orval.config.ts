import { defineConfig } from "orval";
import { stripItemSchema } from "./orval/strip-item-schema";

// The client is regenerated from openapi.json, never edited by hand. `just lint`
// regenerates both and fails when the committed copies differ.
export default defineConfig({
  plyforge: {
    input: {
      target: "./openapi.json",
      override: { transformer: stripItemSchema },
    },
    output: {
      target: "./src/api/generated",
      schemas: { path: "./src/api/generated/model", mode: "single" },
      client: "react-query",
      httpClient: "fetch",
      mode: "tags-split",
      clean: true,
      formatter: "biome",
      override: {
        mutator: { path: "./src/api/fetcher.ts", name: "apiFetch" },
        fetch: { includeHttpResponseReturnType: false },
      },
    },
  },
});
