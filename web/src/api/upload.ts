// Uploads that report their progress, which fetch can't: a Network may be hundreds of MB.
import { ApiProblem, CSRF_HEADER, problemOf } from "./fetcher";

/** What the server answered a successful upload with. */
export interface Uploaded<T> {
  status: number;
  body: T;
}

/**
 * POSTs `file` as the raw body to `url` with the session cookie and the CSRF header, as
 * {@link apiFetch} does, calling `onProgress` with the fraction sent so far. Throws an
 * {@link ApiProblem} for an error response.
 */
export function uploadFile<T>(
  url: string,
  file: Blob,
  onProgress: (fraction: number) => void,
): Promise<Uploaded<T>> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", url);
    request.setRequestHeader(CSRF_HEADER.name, CSRF_HEADER.value);
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) onProgress(event.loaded / event.total);
    };
    request.onload = () => {
      if (request.status >= 200 && request.status < 300) {
        try {
          // The generated client names T from the schema; the body is trusted to match it.
          resolve({ status: request.status, body: JSON.parse(request.responseText || "null") });
        } catch {
          reject(
            new ApiProblem({ title: "The server's answer wasn't JSON.", status: request.status }),
          );
        }
        return;
      }
      const response = new Response(request.responseText, {
        status: request.status,
        statusText: request.statusText,
      });
      problemOf(response).then(reject, reject);
    };
    request.onerror = () =>
      reject(new ApiProblem({ title: "The upload failed before the server answered.", status: 0 }));
    request.send(file);
  });
}
