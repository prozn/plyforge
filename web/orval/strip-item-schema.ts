// FastAPI writes OpenAPI 3.2 `itemSchema` for SSE routes under a 3.1 header, and
// Orval's validator rejects it. Replace it with a plain string schema: SSE
// payloads are typed by the hand-written subscribe<T>() wrapper instead.

type Json = { [key: string]: unknown };

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function children(value: unknown): Json[] {
  return isObject(value) ? Object.values(value).filter(isObject) : [];
}

export function stripItemSchema<T>(spec: T): T {
  if (!isObject(spec)) return spec;
  for (const pathItem of children(spec.paths)) {
    for (const operation of children(pathItem)) {
      for (const response of children(operation.responses)) {
        for (const media of children(response.content)) {
          if ("itemSchema" in media) {
            delete media.itemSchema;
            media.schema = { type: "string" };
          }
        }
      }
    }
  }
  return spec;
}
