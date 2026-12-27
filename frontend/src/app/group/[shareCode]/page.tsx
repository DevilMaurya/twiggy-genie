"use client";

import { use, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  Copy,
  Loader2,
  Plus,
  Users,
} from "lucide-react";
import { API_BASE, ApiError, api, clearStoredToken, getStoredToken, streamSSE } from "@/lib/api";
import {
  ALLERGEN_OPTIONS,
  SUPPORTED_DIETS,
  type DietType,
  type GroupOrderView,
} from "@/lib/types";

export default function GroupOrderPage({
  params,
}: {
  params: Promise<{ shareCode: string }>;
}) {
  const { shareCode } = use(params);
  const router = useRouter();
  const [group, setGroup] = useState<GroupOrderView | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const [hostToken, setHostToken] = useState<string | null>(null);
  const [participantToken, setParticipantToken] = useState<string | null>(null);

  // Guest join form
  const [guestName, setGuestName] = useState("");
  const [guestDiet, setGuestDiet] = useState<DietType>("veg");
  const [guestAllergens, setGuestAllergens] = useState<string[]>([]);
  const [joining, setJoining] = useState(false);

  // Quick dish add by dish ID (e.g., D0001)
  const [dishId, setDishId] = useState("D0001");
  const [qty, setQty] = useState(1);
  const [adding, setAdding] = useState(false);
  const [checkingOut, setCheckingOut] = useState(false);

  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    setHostToken(getStoredToken());
    const savedPart = window.localStorage.getItem(`twiggy_grp_${shareCode}`);
    if (savedPart) setParticipantToken(savedPart);

    const ctrl = new AbortController();
    abortRef.current = ctrl;

    api
      .getGroup(shareCode)
      .then((g) => {
        setGroup(g);
        streamSSE(
          `${API_BASE}/api/groups/${shareCode}/stream`,
          {},
          (frame) => {
            if (frame.event === "group_updated") {
              setGroup(JSON.parse(frame.data) as GroupOrderView);
            }
          },
          ctrl.signal
        ).catch(() => {});
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Group not found.");
      })
      .finally(() => setLoading(false));

    return () => ctrl.abort();
  }, [shareCode]);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(window.location.href);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const handleJoin = async (e: React.FormEvent) => {
    e.preventDefault();
    setJoining(true);
    setError(null);
    try {
      const res = await api.joinGroup(shareCode, {
        display_name: guestName,
        diet: guestDiet,
        allergens: guestAllergens,
      });
      setParticipantToken(res.participant_token);
      window.localStorage.setItem(
        `twiggy_grp_${shareCode}`,
        res.participant_token
      );
      api.getGroup(shareCode).then(setGroup).catch(() => {});
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not join group.");
    } finally {
      setJoining(false);
    }
  };

  const handleAddItem = async (e: React.FormEvent) => {
    e.preventDefault();
    setAdding(true);
    setError(null);
    try {
      const updated = await api.mutateGroupItem(
        shareCode,
        { dish_id: dishId.trim().toUpperCase(), quantity: qty, mode: "add" },
        participantToken
          ? { hostToken: null, participantToken }
          : { hostToken, participantToken: null }
      );
      setGroup(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        if (participantToken) {
          setParticipantToken(null);
          window.localStorage.removeItem(`twiggy_grp_${shareCode}`);
        } else if (hostToken) {
          setHostToken(null);
          clearStoredToken();
        }
        setError("Session expired or not joined yet — please join this group order below.");
        return;
      }
      setError(err instanceof Error ? err.message : "Could not add item.");
    } finally {
      setAdding(false);
    }
  };

  const handleCheckout = async () => {
    setCheckingOut(true);
    setError(null);
    try {
      await api.checkoutGroup(shareCode);
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Checkout failed.");
    } finally {
      setCheckingOut(false);
    }
  };

  const canAdd = Boolean(hostToken || participantToken);
  const isOpen = group?.status === "OPEN";

  return (
    <div className="min-h-screen bg-canvas px-4 py-8">
      <div className="mx-auto max-w-3xl space-y-5">
        <div className="flex items-center justify-between">
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted hover:text-ink"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Genie
          </Link>
          <button
            type="button"
            onClick={handleCopy}
            className="inline-flex items-center gap-1.5 rounded-[10px] border border-borderline bg-surface px-3 py-1.5 text-[12px] font-semibold text-ink hover:bg-canvas"
          >
            {copied ? (
              <Check className="h-3.5 w-3.5 text-emeraldok" />
            ) : (
              <Copy className="h-3.5 w-3.5 text-brand" />
            )}
            {copied ? "Link copied!" : "Copy share link"}
          </button>
        </div>

        {loading ? (
          <div className="card-surface flex items-center gap-2 p-8 text-[13px] text-muted">
            <Loader2 className="h-4 w-4 animate-spin text-brand" />
            Loading group order...
          </div>
        ) : !group ? (
          <div className="card-surface p-8 text-center text-[13.5px] text-[#b91c1c]">
            {error || "Group order not found or expired."}
          </div>
        ) : (
          <>
            <div className="card-surface p-6">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <Users className="h-5 w-5 text-brand" />
                    <h1 className="text-[20px] font-bold text-ink">
                      Group Order
                    </h1>
                    <span className="inline-flex items-center gap-1 rounded-full bg-[#f0fdf4] px-2.5 py-0.5 text-[11px] font-semibold text-emeraldok">
                      <span className="h-1.5 w-1.5 rounded-full bg-emeraldok" />
                      {group.status}
                    </span>
                  </div>
                  <p className="mt-1 text-[12.5px] text-muted">
                    {group.city}
                    {group.restaurant_name ? ` • ${group.restaurant_name}` : ""}
                  </p>
                </div>
                <div className="text-right">
                  <div className="text-[11px] text-muted">Group Total</div>
                  <div className="num-tabular text-[22px] font-bold text-ink">
                    ₹{group.total_amount}
                  </div>
                </div>
              </div>

              {group.requires_high_value_confirm && (
                <div className="mt-4 flex items-center gap-2 rounded-[10px] border border-[#fde68a] bg-[#fffbeb] px-3 py-2 text-[12px] font-medium text-[#92400e]">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amberwarn" />
                  Total exceeds ₹2,000 — host will confirm twice before placing.
                </div>
              )}

              {error && (
                <div className="mt-4 rounded-[10px] border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#b91c1c]">
                  {error}
                </div>
              )}

              {/* Participants */}
              <div className="mt-5 flex flex-wrap gap-2">
                {group.participants.map((p) => (
                  <span
                    key={p.id}
                    className="inline-flex items-center gap-1.5 rounded-full border border-borderline bg-canvas px-3 py-1 text-[12px] font-medium text-ink"
                  >
                    {p.display_name}
                    {p.is_host && (
                      <span className="rounded bg-tint px-1.5 py-0.5 text-[9.5px] font-bold text-brand">
                        HOST
                      </span>
                    )}
                    <span className="text-[10.5px] capitalize text-muted">
                      ({p.diet})
                    </span>
                  </span>
                ))}
              </div>
            </div>

            {/* Guest Join Card */}
            {!canAdd && isOpen && (
              <form onSubmit={handleJoin} className="card-reserved space-y-3 p-5">
                <h2 className="text-[14px] font-bold text-ink">
                  Join this group order
                </h2>
                <div className="grid gap-3 sm:grid-cols-2">
                  <input
                    required
                    value={guestName}
                    onChange={(e) => setGuestName(e.target.value)}
                    placeholder="Your display name"
                    className="rounded-[10px] border border-borderline bg-surface px-3 py-2 text-[13px] focus:border-brand focus:outline-none"
                  />
                  <select
                    value={guestDiet}
                    onChange={(e) => setGuestDiet(e.target.value as DietType)}
                    className="rounded-[10px] border border-borderline bg-surface px-3 py-2 text-[13px] focus:border-brand focus:outline-none"
                  >
                    {SUPPORTED_DIETS.map((d) => (
                      <option key={d.value} value={d.value}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {ALLERGEN_OPTIONS.map((a) => {
                    const active = guestAllergens.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() =>
                          setGuestAllergens((prev) =>
                            prev.includes(a)
                              ? prev.filter((x) => x !== a)
                              : [...prev, a]
                          )
                        }
                        className={`rounded-full border px-2.5 py-1 text-[11px] font-medium capitalize ${
                          active
                            ? "border-amberwarn bg-[#fffbeb] text-[#92400e]"
                            : "border-borderline bg-surface text-muted"
                        }`}
                      >
                        {a.replace("_", " ")}
                      </button>
                    );
                  })}
                </div>
                <button
                  type="submit"
                  disabled={joining}
                  className="rounded-[10px] bg-brand px-4 py-2 text-[13px] font-semibold text-white hover:bg-brand-hover disabled:opacity-50"
                >
                  {joining ? "Joining..." : "Join Group"}
                </button>
              </form>
            )}

            {/* Add Item Form */}
            {canAdd && isOpen && (
              <form
                onSubmit={handleAddItem}
                className="card-surface flex flex-wrap items-center gap-2.5 p-4"
              >
                <input
                  required
                  value={dishId}
                  onChange={(e) => setDishId(e.target.value)}
                  placeholder="Dish ID (e.g. D0001)"
                  className="w-40 rounded-[10px] border border-borderline bg-canvas px-3 py-2 font-mono text-[13px] focus:border-brand focus:outline-none"
                />
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={qty}
                  onChange={(e) => setQty(Number(e.target.value))}
                  className="num-tabular w-20 rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] focus:border-brand focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={adding}
                  className="inline-flex items-center gap-1.5 rounded-[10px] bg-brand px-4 py-2 text-[13px] font-semibold text-white hover:bg-brand-hover disabled:opacity-50"
                >
                  <Plus className="h-4 w-4" />
                  {adding ? "Adding..." : "Add Item"}
                </button>
              </form>
            )}

            {/* Items List */}
            <div className="card-surface p-5">
              <h2 className="mb-3 text-[14px] font-bold text-ink">
                Shared Items ({group.items.length})
              </h2>
              {group.items.length === 0 ? (
                <p className="text-[12.5px] text-muted">
                  No items added yet. Share this link with friends to start
                  adding dishes!
                </p>
              ) : (
                <div className="space-y-2">
                  {group.items.map((item) => (
                    <div
                      key={`${item.participant_id}-${item.dish_id}`}
                      className="flex items-center justify-between border-b border-borderline pb-2 last:border-b-0 last:pb-0"
                    >
                      <div>
                        <p className="text-[13px] font-medium text-ink">
                          {item.dish_name}{" "}
                          <span className="num-tabular text-muted">
                            ×{item.quantity}
                          </span>
                        </p>
                        <p className="text-[11px] text-muted">
                          Added by {item.participant_name} ({item.dish_id})
                        </p>
                      </div>
                      <span className="num-tabular text-[13px] font-semibold text-ink">
                        ₹{item.line_total}
                      </span>
                    </div>
                  ))}
                </div>
              )}

              {hostToken && isOpen && group.items.length > 0 && (
                <button
                  type="button"
                  disabled={checkingOut}
                  onClick={handleCheckout}
                  className="mt-5 w-full rounded-[12px] bg-brand py-2.5 text-[13.5px] font-semibold text-white transition hover:bg-brand-hover disabled:opacity-50"
                >
                  {checkingOut
                    ? "Locking & importing..."
                    : "Host Checkout (Import to Cart)"}
                </button>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
