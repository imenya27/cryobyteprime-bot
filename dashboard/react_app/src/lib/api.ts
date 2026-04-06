export type SessionInfo = {
  csrf_token?: string;
  user?: {
    username?: string;
    display_name?: string;
    email?: string;
    role?: string;
    initials?: string;
  } | null;
  control_state?: {
    execution_mode?: string | null;
    execution_effective?: string | null;
    execution_enabled?: boolean | null;
    pause?: boolean | null;
    kill_switch?: boolean | null;
  };
  env?: string;
  symbol?: string;
  strategy_code?: string;
};

let cachedSession: SessionInfo | null = null;
let sessionPromise: Promise<SessionInfo> | null = null;

function redirectToLogin() {
  const next = encodeURIComponent(window.location.pathname + window.location.search);
  window.location.href = `/login?next=${next}`;
}

async function parseJson(response: Response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export async function fetchSession(force = false): Promise<SessionInfo> {
  if (cachedSession && !force) return cachedSession;
  if (sessionPromise && !force) return sessionPromise;

  sessionPromise = fetch("/api/session", { credentials: "include" })
    .then(async (response) => {
      if (response.status === 401) {
        redirectToLogin();
        return {};
      }
      const data = (await response.json()) as SessionInfo;
      cachedSession = data;
      return data;
    })
    .finally(() => {
      sessionPromise = null;
    });

  return sessionPromise;
}

export async function apiGet<T>(path: string): Promise<T> {
  const response = await fetch(path, { credentials: "include" });
  if (response.status === 401) {
    redirectToLogin();
    throw new Error("Authentication required");
  }
  if (!response.ok) {
    const payload = await parseJson(response);
    throw new Error(typeof payload === "string" ? payload : JSON.stringify(payload));
  }
  return response.json() as Promise<T>;
}

export async function apiPost<T>(path: string, payload: Record<string, unknown> = {}): Promise<T> {
  const session = await fetchSession();
  const csrf = session?.csrf_token;
  const response = await fetch(path, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    },
    body: JSON.stringify({ ...payload, csrf_token: csrf }),
  });
  if (response.status === 401) {
    redirectToLogin();
    throw new Error("Authentication required");
  }
  if (!response.ok) {
    const payload = await parseJson(response);
    throw new Error(typeof payload === "string" ? payload : JSON.stringify(payload));
  }
  return response.json() as Promise<T>;
}
