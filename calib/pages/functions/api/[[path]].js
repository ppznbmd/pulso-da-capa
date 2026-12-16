// Pages Function: all /api/* requests use the same handler as the Worker.
// Static assets are served by Pages itself.

import { handleApi } from "../../../worker/src/index.js";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  return handleApi(context.request, context.env, url);
}
