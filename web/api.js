const headers = { "X-Twiggy-Client": "web", "Content-Type": "application/json" };
async function request(path, method, data, signal) {
  const response = await fetch("/api/" + path, {
    method,
    headers,
    body: data ? JSON.stringify(data) : undefined,
    signal,
    cache: "no-store",
  });
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({}));
    const err = new Error(
      Array.isArray(detail)
        ? detail.map((x) => x.loc.at(-1) + " — " + x.msg).join(". ")
        : String(detail || "Request failed").replaceAll("_", " "),
    );
    err.status = response.status;
    throw err;
  }
  return response;
}
export async function api(path, method = "GET", data) {
  return (await request(path, method, data)).json();
}
// Network chunks can split a UTF-8 character or contain several SSE events.
export async function stream(body, receive, watch) {
  const response = watch
    ? await request("orders/" + watch.id + "/events", "GET", null, watch.signal)
    : await request("chat", "POST", body, AbortSignal.timeout(95000));
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "",
    done = false;
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      buffer += chunk.value;
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) {
        if (part.startsWith(":")) continue;
        const [kind, value] = part.split("\n");
        const name = kind.slice(7);
        receive(name, JSON.parse(value.slice(6)));
        if (name === "done") done = true;
      }
    }
  } finally {
    await reader.cancel();
  }
  if (!done) throw new Error("The stream ended early. Check your cart before trying again.");
}
