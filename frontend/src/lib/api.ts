import type {
  CartView,
  CatalogRestaurantResult,
  ContextSuggestionHint,
  DietType,
  GroupOrderView,
  OrderStatusView,
  PublicProfile,
  SupportedCity,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

const TOKEN_STORAGE_KEY = "twiggy_bearer_token";

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string): void {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  }
}

export function clearStoredToken(): void {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
  tokenOverride?: string | null
): Promise<T> {
  const token = tokenOverride !== undefined ? tokenOverride : getStoredToken();
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
  });

  if (res.status === 204) {
    return undefined as T;
  }

  if (!res.ok) {
    let code = `HTTP_${res.status}`;
    let msg = `Request failed (${res.status})`;
    try {
      const errBody = await res.json();
      if (errBody?.error_code) code = errBody.error_code;
      if (errBody?.message) msg = errBody.message;
    } catch {
      // ignore non-JSON error
    }
    throw new ApiError(res.status, code, msg);
  }

  return res.json() as Promise<T>;
}

export interface SSEFrame {
  id?: string;
  event: string;
  data: string;
}

/**
 * Fetch-based SSE line parser so Authorization: Bearer stays strictly in HTTP headers
 * (never leaked in query strings via native EventSource).
 */
export async function streamSSE(
  url: string,
  init: RequestInit,
  onFrame: (frame: SSEFrame) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(url, { ...init, signal });
  if (!res.ok) {
    let code = `HTTP_${res.status}`;
    let msg = `Stream failed (${res.status})`;
    try {
      const errBody = await res.json();
      if (errBody?.error_code) code = errBody.error_code;
      if (errBody?.message) msg = errBody.message;
    } catch {
      // ignore
    }
    throw new ApiError(res.status, code, msg);
  }
  if (!res.body) return;

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split("\n\n");
    buffer = parts.pop() ?? "";

    for (const block of parts) {
      if (!block.trim() || block.startsWith(":")) continue;
      let event = "message";
      let id: string | undefined;
      const dataLines: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("id:")) id = line.slice(3).trim();
        else if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (dataLines.length > 0) {
        onFrame({ id, event, data: dataLines.join("\n") });
      }
    }
  }
}

export const api = {
  signup: (payload: {
    email: string;
    password: string;
    name: string;
    city: SupportedCity;
    address: string;
    diet: DietType;
    allergens: string[];
    default_budget: number;
  }) =>
    apiFetch<{ token: string; user: PublicProfile }>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify(payload),
    }, null),

  login: (payload: { email: string; password: string }) =>
    apiFetch<{ token: string; user: PublicProfile }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }, null),

  logout: () => apiFetch<void>("/api/auth/logout", { method: "POST" }),

  getProfile: () => apiFetch<PublicProfile>("/api/profile"),

  updateProfile: (payload: Partial<Pick<PublicProfile, "name" | "city" | "address" | "diet" | "allergens" | "default_budget">>) =>
    apiFetch<PublicProfile>("/api/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),

  getCart: () => apiFetch<CartView>("/api/cart"),

  mutateCart: (payload: {
    dish_id: string;
    quantity: number;
    mode: "add" | "set" | "remove";
    replace_cart?: boolean;
  }) =>
    apiFetch<CartView>("/api/cart/items", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listOrders: () => apiFetch<OrderStatusView[]>("/api/orders"),

  cancelOrder: (orderId: string) =>
    apiFetch<{ order_id: string; status: "CANCELLED" }>(
      `/api/orders/${orderId}/cancel`,
      { method: "POST" }
    ),

  getContextSuggestions: () =>
    apiFetch<ContextSuggestionHint>("/api/suggestions/context"),

  searchRestaurants: (params: Record<string, string | number | undefined>) => {
    const sp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    });
    return apiFetch<{ restaurants: CatalogRestaurantResult[]; total_matches: number }>(
      `/api/restaurants?${sp.toString()}`
    );
  },

  createGroup: (restaurantId?: string) =>
    apiFetch<{
      group_id: string;
      share_code: string;
      share_url: string;
      status: string;
      expires_at: string;
    }>("/api/groups", {
      method: "POST",
      body: JSON.stringify(restaurantId ? { restaurant_id: restaurantId } : {}),
    }),

  getGroup: (shareCode: string) =>
    apiFetch<GroupOrderView>(`/api/groups/${shareCode}`, {}, null),

  joinGroup: (
    shareCode: string,
    payload: { display_name: string; diet: DietType; allergens: string[] }
  ) =>
    apiFetch<{
      participant_id: string;
      participant_token: string;
      display_name: string;
      diet: DietType;
      allergens: string[];
    }>(
      `/api/groups/${shareCode}/join`,
      { method: "POST", body: JSON.stringify(payload) },
      null
    ),

  mutateGroupItem: (
    shareCode: string,
    payload: { dish_id: string; quantity: number; mode: "add" | "set" | "remove" },
    opts: { hostToken?: string | null; participantToken?: string | null }
  ) => {
    const headers: Record<string, string> = {};
    if (opts.participantToken) {
      headers["X-Participant-Token"] = opts.participantToken;
    }
    return apiFetch<GroupOrderView>(
      `/api/groups/${shareCode}/items`,
      { method: "POST", body: JSON.stringify(payload), headers },
      opts.hostToken ?? null
    );
  },

  checkoutGroup: (shareCode: string) =>
    apiFetch<CartView>(`/api/groups/${shareCode}/checkout`, { method: "POST" }),
};
