import { describe, expect, it } from "vitest";
import { stripItemSchema } from "./strip-item-schema";

describe("stripItemSchema", () => {
  it("replaces an SSE itemSchema with a string schema", () => {
    const spec = {
      openapi: "3.1.0",
      paths: {
        "/api/v1/events": {
          get: {
            responses: {
              "200": {
                content: {
                  "text/event-stream": {
                    itemSchema: { properties: { data: { type: "string" } } },
                  },
                },
              },
            },
          },
        },
      },
    };

    expect(stripItemSchema(spec).paths["/api/v1/events"].get.responses["200"].content).toEqual({
      "text/event-stream": { schema: { type: "string" } },
    });
  });

  it("leaves ordinary responses alone", () => {
    const content = { "application/json": { schema: { $ref: "#/components/schemas/User" } } };
    const spec = { paths: { "/api/v1/me": { get: { responses: { "200": { content } } } } } };

    expect(stripItemSchema(structuredClone(spec))).toEqual(spec);
  });
});
