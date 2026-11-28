"use strict";

const endpoints = {
  health: {
    method: "GET",
    path: "/health",
    description:
      "Check service health and available capabilities. No API key required.",
    payload: {},
  },
  scrape: {
    method: "POST",
    path: "/scrape",
    description:
      "Extract a public webpage as Markdown. Edit the URL or add browser actions from the API reference.",
    payload: { url: "https://example.com", format: "markdown", dynamic: false },
  },
  products: {
    method: "GET",
    path: "/products/research",
    description:
      "Search product listings and extract prices. Tracking is off in this example to avoid storing snapshots.",
    payload: {
      query: "Sony WH-1000XM5",
      max_results: 5,
      scrape_top: 2,
      track: false,
    },
  },
  papers: {
    method: "GET",
    path: "/papers/search",
    description:
      "Search OpenAlex, arXiv, Semantic Scholar, Crossref and Europe PMC. Providers may return partial results.",
    payload: { query: "retrieval augmented generation", limit: 5 },
  },
  research: {
    method: "POST",
    path: "/research/deep",
    description:
      "Build a source briefing from web and academic results. This conservative example disables YouTube and automatic indexing.",
    payload: {
      topic: "retrieval augmented generation",
      web_results: 3,
      scrape_top: 1,
      paper_limit: 2,
      youtube_limit: 0,
      include_transcripts: false,
      auto_index: false,
    },
  },
};
const $ = (id) => document.getElementById(id);
let selected = "health";
let controller = null;
let abortedByUser = false;

try {
  $("base-url").value = localStorage.getItem("beastscraper-api-origin") || "";
} catch {
  /* Storage may be disabled. */
}

function getBase() {
  const raw = $("base-url").value.trim();
  if (!raw) throw new Error("Enter your Render public API URL first.");
  let url;
  try {
    url = new URL(raw);
  } catch {
    throw new Error(
      "Enter a complete URL such as https://your-service.onrender.com.",
    );
  }
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && loopback))
    throw new Error(
      "Use HTTPS for a hosted API. HTTP is supported only for localhost development.",
    );
  if (
    url.username ||
    url.password ||
    url.search ||
    url.hash ||
    (url.pathname !== "/" && url.pathname !== "")
  )
    throw new Error(
      "Use only the service origin, without credentials, a path, query parameters or fragment.",
    );
  return url.origin;
}

function updateDocs() {
  const link = $("api-docs");
  try {
    const base = getBase();
    link.href = `${base}/docs`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Open connected API docs ↗";
    try {
      localStorage.setItem("beastscraper-api-origin", base);
    } catch {
      /* Optional persistence. */
    }
  } catch {
    link.href = "#connection-note";
    link.removeAttribute("target");
    link.textContent = "Connect a URL for API docs ↗";
  }
}
$("base-url").addEventListener("change", updateDocs);
updateDocs();

function setEndpoint(key) {
  selected = key;
  const endpoint = endpoints[key];
  document
    .querySelectorAll("[data-endpoint]")
    .forEach((button) =>
      button.setAttribute(
        "aria-pressed",
        String(button.dataset.endpoint === key),
      ),
    );
  $("request-method").textContent = endpoint.method;
  $("request-method").className = `method ${endpoint.method.toLowerCase()}`;
  $("request-path").textContent = endpoint.path;
  $("endpoint-description").textContent = endpoint.description;
  $("payload-label").textContent =
    endpoint.method === "GET"
      ? "Query parameters (JSON object)"
      : "Request body (JSON object)";
  $("payload").value = JSON.stringify(endpoint.payload, null, 2);
  $("feedback").textContent = "";
}
document
  .querySelectorAll("[data-endpoint]")
  .forEach((button) =>
    button.addEventListener("click", () =>
      setEndpoint(button.dataset.endpoint),
    ),
  );

function buildRequest() {
  const endpoint = endpoints[selected];
  const base = getBase();
  let payload;
  try {
    payload = JSON.parse($("payload").value);
  } catch {
    throw new Error("The request editor must contain valid JSON.");
  }
  if (!payload || Array.isArray(payload) || typeof payload !== "object")
    throw new Error('Use a JSON object, such as {"query": "your topic"}.');
  const url = new URL(endpoint.path, base);
  const options = {
    method: endpoint.method,
    headers: { Accept: "application/json" },
    credentials: "omit",
    redirect: "error",
    referrerPolicy: "no-referrer",
  };
  const apiKey = $("api-key").value.trim();
  if (selected !== "health" && apiKey) options.headers["X-API-Key"] = apiKey;
  if (endpoint.method === "GET") {
    for (const [key, value] of Object.entries(payload)) {
      if (
        value === null ||
        !["string", "number", "boolean"].includes(typeof value)
      )
        throw new Error(
          "GET query values must be strings, numbers or booleans.",
        );
      if (/^(api_key|x-api-key)$/i.test(key))
        throw new Error(
          "Enter credentials in the X-API-Key field, not the query editor.",
        );
      url.searchParams.set(key, String(value));
    }
  } else {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  return { url, options, endpoint };
}

function setStatus(message, tone = "") {
  $("status").textContent = message;
  $("status").dataset.tone = tone;
}

function setBusy(busy) {
  $("send").disabled = busy;
  $("send").textContent = busy ? "Request in progress…" : "Send request →";
  $("cancel").hidden = !busy;
  document
    .querySelectorAll("[data-endpoint], #base-url, #api-key, #payload, #copy")
    .forEach((element) => {
      element.disabled = busy;
    });
}

$("request-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (controller) return;
  $("feedback").textContent = "";
  let request;
  try {
    request = buildRequest();
  } catch (error) {
    setStatus("Check request", "error");
    $("feedback").textContent = error.message;
    return;
  }
  updateDocs();
  controller = new AbortController();
  abortedByUser = false;
  const started = performance.now();
  const timer = setTimeout(() => controller?.abort(), 120000);
  setBusy(true);
  setStatus(`Connecting to ${request.url.host}…`);
  $("response").textContent = "// Waiting for the API…";
  try {
    const response = await fetch(request.url, {
      ...request.options,
      signal: controller.signal,
    });
    const body = await response.text();
    try {
      $("response").textContent = JSON.stringify(JSON.parse(body), null, 2);
    } catch {
      $("response").textContent = body || "(Empty response)";
    }
    const seconds = ((performance.now() - started) / 1000).toFixed(2);
    setStatus(
      `HTTP ${response.status} · ${seconds}s`,
      response.ok ? "success" : "error",
    );
    if (response.status === 401)
      $("feedback").textContent =
        "This service requires a valid X-API-Key. Find API_KEY in the Render service environment; /health works without it.";
    else if (response.status === 422)
      $("feedback").textContent =
        "The backend rejected these parameters. Check the validation details above or open its API docs.";
    else if (!response.ok)
      $("feedback").textContent =
        "The API returned an error. Inspect the response and the Render service logs.";
  } catch (error) {
    const message =
      error.name === "AbortError"
        ? abortedByUser
          ? "Request cancelled in this browser. The server may still be processing it."
          : "Timed out after 120 seconds. A sleeping service may need to wake; try /health again."
        : "Unable to reach the API. Check the URL, HTTPS, service status and CORS_ORIGINS. For this site allow " +
          location.origin +
          ". Redirects are refused to keep credentials on your chosen origin.";
    setStatus(
      error.name === "AbortError" && abortedByUser
        ? "Cancelled"
        : "Request failed",
      "error",
    );
    $("response").textContent = "// No response received.";
    $("feedback").textContent = message;
  } finally {
    clearTimeout(timer);
    controller = null;
    setBusy(false);
  }
});
$("cancel").addEventListener("click", () => {
  abortedByUser = true;
  controller?.abort();
});

function shellQuote(value) {
  return "'" + value.replaceAll("'", "'\"'\"'") + "'";
}
$("copy").addEventListener("click", async () => {
  try {
    const { url, options } = buildRequest();
    const args = ["curl", "-X", options.method, shellQuote(url.href)];
    for (const [header, value] of Object.entries(options.headers))
      args.push(
        "-H",
        shellQuote(
          `${header}: ${header === "X-API-Key" ? "YOUR_API_KEY" : value}`,
        ),
      );
    if (options.body) args.push("--data-raw", shellQuote(options.body));
    const command = args.join(" ");
    try {
      if (!navigator.clipboard?.writeText)
        throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(command);
      $("feedback").textContent =
        "Copied a POSIX-shell curl command. The key is replaced with YOUR_API_KEY. On PowerShell use curl.exe and adapt quoting, or use the deployment guide.";
    } catch {
      $("response").textContent = command;
      $("feedback").textContent =
        "Clipboard unavailable. Select the command above to copy it. The key is replaced with YOUR_API_KEY.";
    }
  } catch (error) {
    $("feedback").textContent = error.message;
  }
});
