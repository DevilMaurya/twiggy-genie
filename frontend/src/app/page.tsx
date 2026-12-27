"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  CloudRain,
  Loader2,
  Mic,
  MicOff,
  Send,
  Sparkles,
  Sun,
  Volume2,
  VolumeX,
} from "lucide-react";
import { AppHeader } from "@/components/AppHeader";
import { CartSidebar } from "@/components/CartSidebar";
import { OrderStepperCard } from "@/components/OrderStepperCard";
import { ToolTraceCard } from "@/components/ToolTraceCard";
import {
  API_BASE,
  ApiError,
  api,
  clearStoredToken,
  getStoredToken,
  streamSSE,
} from "@/lib/api";
import type {
  CartView,
  ChatMessageVM,
  ContextSuggestionHint,
  OrderStatus,
  OrderStreamEvent,
  PublicProfile,
  ToolTraceVM,
} from "@/lib/types";
import {
  WebSpeechVoiceAdapter,
  type VoiceLocale,
  type VoiceState,
} from "@/lib/voice";

export default function GenieWorkspacePage() {
  const router = useRouter();
  const [booting, setBooting] = useState(true);
  const [profile, setProfile] = useState<PublicProfile | null>(null);
  const [cart, setCart] = useState<CartView | null>(null);
  const [cartLoading, setCartLoading] = useState(false);
  const [updatingDishId, setUpdatingDishId] = useState<string | null>(null);
  const [mobileCartOpen, setMobileCartOpen] = useState(false);

  const [sessionId, setSessionId] = useState<string | undefined>(undefined);
  const [messages, setMessages] = useState<ChatMessageVM[]>([]);
  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [chatError, setChatError] = useState<string | null>(null);

  const [hints, setHints] = useState<ContextSuggestionHint | null>(null);
  const [groupLoading, setGroupLoading] = useState(false);

  // Active order live tracking (G3 SSE)
  const [activeOrder, setActiveOrder] = useState<{
    orderId: string;
    restaurantName: string;
    status: OrderStatus;
    etaRemainingMins?: number;
    message?: string;
    totalAmount: number;
  } | null>(null);
  const [orderConnState, setOrderConnState] = useState<
    "idle" | "live" | "reconnecting" | "closed"
  >("idle");
  const [cancellingOrder, setCancellingOrder] = useState(false);
  const seenOrderEventIdsRef = useRef<Set<number>>(new Set());
  const orderAbortRef = useRef<AbortController | null>(null);
  // Synchronous ref guards to prevent fast double-clicks / duplicate voice finals
  const isStreamingRef = useRef(false);
  const voiceFinalHandledRef = useRef(false);
  const groupLoadingRef = useRef(false);
  const updatingDishRef = useRef(false);
  const cancellingOrderRef = useRef(false);

  // Voice state (Mod 10)
  const voiceRef = useRef<WebSpeechVoiceAdapter | null>(null);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [voiceLocale, setVoiceLocale] = useState<VoiceLocale>("en-IN");
  const [voiceState, setVoiceState] = useState<VoiceState>("idle");
  const [ttsEnabled, setTtsEnabled] = useState(true);
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const adapter = new WebSpeechVoiceAdapter();
    voiceRef.current = adapter;
    setVoiceSupported(adapter.isSupported());
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isStreaming]);

  const handleAuthFail = useCallback(() => {
    clearStoredToken();
    router.replace("/login");
  }, [router]);

  const subscribeToOrder = useCallback(
    (orderId: string, restaurantName: string, totalAmount: number) => {
      orderAbortRef.current?.abort();
      const ctrl = new AbortController();
      orderAbortRef.current = ctrl;
      setOrderConnState("live");

      const token = getStoredToken();
      if (!token) return;

      streamSSE(
        `${API_BASE}/api/orders/${orderId}/stream`,
        {
          headers: { Authorization: `Bearer ${token}` },
        },
        (frame) => {
          if (frame.event === "order_status") {
            const ev = JSON.parse(frame.data) as OrderStreamEvent;
            if (seenOrderEventIdsRef.current.has(ev.event_id)) return;
            seenOrderEventIdsRef.current.add(ev.event_id);

            setActiveOrder({
              orderId: ev.order_id,
              restaurantName,
              status: ev.status,
              etaRemainingMins: ev.eta_remaining_mins,
              message: ev.message,
              totalAmount,
            });
            setMessages((prev) => [
              ...prev,
              {
                id: `ord-${ev.event_id}`,
                kind: "order_status_card",
                content: ev.message,
                orderEvent: ev,
              },
            ]);
          } else if (frame.event === "stream_end") {
            setOrderConnState("closed");
          }
        },
        ctrl.signal
      ).catch(() => {
        if (!ctrl.signal.aborted) {
          setOrderConnState("closed");
        }
      });
    },
    []
  );

  useEffect(() => {
    const token = getStoredToken();
    if (!token) {
      router.replace("/login");
      return;
    }

    let cancelled = false;
    (async () => {
      try {
        const [prof, cartData, orders] = await Promise.all([
          api.getProfile(),
          api.getCart(),
          api.listOrders(),
        ]);
        if (cancelled) return;
        setProfile(prof);
        setCart(cartData);
        const latest = orders[0];
        if (latest && latest.status !== "DELIVERED" && latest.status !== "CANCELLED") {
          setActiveOrder({
            orderId: latest.order_id,
            restaurantName: latest.restaurant_name,
            status: latest.status,
            etaRemainingMins: latest.eta_mins,
            totalAmount: latest.total_amount,
          });
          subscribeToOrder(latest.order_id, latest.restaurant_name, latest.total_amount);
        }
        api
          .getContextSuggestions()
          .then((h) => {
            if (!cancelled) setHints(h);
          })
          .catch(() => {
            // Optional hints gracefully hidden on error
          });
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleAuthFail();
          return;
        }
        setChatError("Could not connect to the Twiggy backend.");
      } finally {
        if (!cancelled) setBooting(false);
      }
    })();

    return () => {
      cancelled = true;
      orderAbortRef.current?.abort();
      voiceRef.current?.cancelSpeech();
    };
  }, [handleAuthFail, router, subscribeToOrder]);

  const sendMessage = useCallback(
    async (text: string, viaVoice = false) => {
      const trimmed = text.trim();
      if (!trimmed || isStreamingRef.current) return;
      isStreamingRef.current = true;

      // Barge-in stop if Genie was speaking
      voiceRef.current?.cancelSpeech();
      setVoiceNotice(null);
      setChatError(null);
      setInput("");

      const userMsgId = `u-${Date.now()}`;
      const assistantMsgId = `a-${Date.now()}`;
      setMessages((prev) => [
        ...prev,
        { id: userMsgId, kind: "user", content: trimmed },
        { id: assistantMsgId, kind: "assistant", content: "", toolTraces: [] },
      ]);
      setIsStreaming(true);
      if (viaVoice) setVoiceState("processing");

      let accumulatedText = "";
      let cartMutated = false;
      let cartSyncedViaSse = false;
      let streamErrorMessage: string | null = null;

      try {
        const token = getStoredToken();
        if (!token) {
          handleAuthFail();
          return;
        }

        await streamSSE(
          `${API_BASE}/api/chat`,
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Authorization: `Bearer ${token}`,
            },
            body: JSON.stringify({
              session_id: sessionId,
              message: trimmed,
              voice_mode: viaVoice,
            }),
          },
          (frame) => {
            const payload = JSON.parse(frame.data);
            if (frame.event === "session") {
              setSessionId(payload.session_id);
            } else if (frame.event === "tool_call") {
              const newTrace: ToolTraceVM = {
                callId: payload.call_id,
                toolName: payload.tool_name,
                args: payload.args || {},
                status: "running",
                expanded: false,
              };
              if (payload.tool_name === "add_to_cart") cartMutated = true;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? { ...m, toolTraces: [...(m.toolTraces || []), newTrace] }
                    : m
                )
              );
            } else if (frame.event === "tool_result") {
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId
                    ? {
                        ...m,
                        toolTraces: (m.toolTraces || []).map((t) =>
                          t.callId === payload.call_id
                            ? {
                                ...t,
                                status: payload.is_error ? "error" : "success",
                                result: payload.result,
                              }
                            : t
                        ),
                      }
                    : m
                )
              );
            } else if (frame.event === "cart_sync" && payload.cart) {
              setCart(payload.cart as CartView);
              cartSyncedViaSse = true;
            } else if (frame.event === "error") {
              streamErrorMessage =
                payload.message || "Assistant error. Please try again.";
              setChatError(streamErrorMessage);
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId && !m.content
                    ? { ...m, content: streamErrorMessage! }
                    : m
                )
              );
            } else if (frame.event === "order_placed") {
              const rName = cart?.restaurant?.name || "Restaurant";
              const total = Number(payload.total_amount ?? 0);
              setActiveOrder({
                orderId: payload.order_id,
                restaurantName: rName,
                status: "PLACED",
                etaRemainingMins: payload.eta_mins,
                totalAmount: total,
              });
              subscribeToOrder(payload.order_id, rName, total);
              cartMutated = true;
            } else if (frame.event === "text_delta") {
              accumulatedText += payload.delta || "";
              const snapshot = accumulatedText;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === assistantMsgId ? { ...m, content: snapshot } : m
                )
              );
            }
          }
        );

        if (cartMutated && !cartSyncedViaSse) {
          setCartLoading(true);
          api
            .getCart()
            .then(setCart)
            .finally(() => setCartLoading(false));
        }

        if (viaVoice && ttsEnabled && accumulatedText && !streamErrorMessage && voiceRef.current) {
          setVoiceState("speaking");
          await voiceRef.current.speak(accumulatedText, { locale: voiceLocale });
          setVoiceState("idle");
        } else {
          setVoiceState("idle");
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleAuthFail();
          return;
        }
        const msg =
          err instanceof Error
            ? err.message
            : "Something went wrong talking to Genie.";
        setChatError(msg);
        setVoiceState("idle");
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsgId && !m.content
              ? {
                  ...m,
                  content:
                    "I ran into an issue reaching the assistant. Please check that the backend and LLM API key are configured.",
                }
              : m
          )
        );
      } finally {
        isStreamingRef.current = false;
        setIsStreaming(false);
      }
    },
    [
      cart?.restaurant?.name,
      handleAuthFail,
      sessionId,
      subscribeToOrder,
      ttsEnabled,
      voiceLocale,
    ]
  );

  const handleToggleMic = async () => {
    const adapter = voiceRef.current;
    if (!adapter) return;
    if (voiceState === "speaking") {
      adapter.cancelSpeech();
      setVoiceState("idle");
      return;
    }
    if (voiceState === "listening") {
      const transcript = await adapter.stopListening();
      setVoiceState("idle");
      if (transcript && !voiceFinalHandledRef.current) {
        voiceFinalHandledRef.current = true;
        await sendMessage(transcript, true);
      }
      return;
    }
    setVoiceNotice(null);
    voiceFinalHandledRef.current = false;
    setVoiceState("listening");
    await adapter.startListening({
      locale: voiceLocale,
      onChunk: (chunk) => {
        setInput(chunk.text);
        if (chunk.isFinal && chunk.text && !voiceFinalHandledRef.current) {
          voiceFinalHandledRef.current = true;
          adapter.stopListening().then(() => {
            setVoiceState("idle");
            sendMessage(chunk.text, true);
          });
        }
      },
      onError: (err) => {
        setVoiceState("idle");
        setVoiceNotice(err.message);
      },
      onEnd: (finalTranscript) => {
        if (!voiceFinalHandledRef.current) {
          if (finalTranscript) {
            voiceFinalHandledRef.current = true;
            setVoiceState("idle");
            sendMessage(finalTranscript, true);
          } else {
            setVoiceState((s) => (s === "listening" ? "idle" : s));
          }
        }
      },
    });
  };

  const handleUpdateQty = async (
    dishId: string,
    qty: number,
    mode: "set" | "remove"
  ) => {
    if (updatingDishRef.current) return;
    updatingDishRef.current = true;
    setUpdatingDishId(dishId);
    try {
      const updated = await api.mutateCart({
        dish_id: dishId,
        quantity: Math.max(0, qty),
        mode,
      });
      setCart(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        handleAuthFail();
        return;
      }
      setChatError(err instanceof Error ? err.message : "Could not update cart.");
    } finally {
      updatingDishRef.current = false;
      setUpdatingDishId(null);
    }
  };

  const handleCancelOrder = async () => {
    if (!activeOrder || cancellingOrderRef.current) return;
    cancellingOrderRef.current = true;
    setCancellingOrder(true);
    try {
      await api.cancelOrder(activeOrder.orderId);
      setActiveOrder((prev) =>
        prev ? { ...prev, status: "CANCELLED", etaRemainingMins: 0 } : null
      );
    } catch (err) {
      setChatError(
        err instanceof Error ? err.message : "Could not cancel order."
      );
    } finally {
      cancellingOrderRef.current = false;
      setCancellingOrder(false);
    }
  };

  const handleStartGroup = async () => {
    if (groupLoadingRef.current) return;
    groupLoadingRef.current = true;
    setGroupLoading(true);
    try {
      const res = await api.createGroup(cart?.restaurant?.id);
      router.push(`/group/${res.share_code}`);
    } catch (err) {
      setChatError(
        err instanceof Error ? err.message : "Could not start group order."
      );
    } finally {
      groupLoadingRef.current = false;
      setGroupLoading(false);
    }
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } catch {
      // clear locally anyway
    }
    handleAuthFail();
  };

  const cartCount = cart?.items.reduce((sum, i) => sum + i.quantity, 0) ?? 0;

  if (booting) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-canvas">
        <div className="flex items-center gap-2.5 text-[14px] font-medium text-muted">
          <Loader2 className="h-4 w-4 animate-spin text-brand" />
          Loading Twiggy Genie...
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen flex-col bg-canvas">
      <AppHeader
        profile={profile}
        cartCount={cartCount}
        onStartGroup={handleStartGroup}
        groupLoading={groupLoading}
        onLogout={handleLogout}
        onOpenCartDrawer={() => setMobileCartOpen(true)}
      />

      <div className="mx-auto flex w-full max-w-[1440px] flex-1 overflow-hidden">
        {/* Main Chat Pane */}
        <main className="flex flex-1 flex-col overflow-hidden">
          <div className="flex-1 overflow-y-auto px-4 py-5 md:px-6">
            <div className="mx-auto max-w-3xl space-y-4">
              {messages.length === 0 ? (
                <div className="space-y-4 py-8">
                  <div className="card-reserved p-6 text-center">
                    <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-brand text-white">
                      <Sparkles className="h-6 w-6" />
                    </div>
                    <h1 className="text-[20px] font-bold tracking-tight text-ink">
                      What are you craving, {profile?.name?.split(" ")[0] || "foodie"}?
                    </h1>
                    <p className="mx-auto mt-1.5 max-w-md text-[13.5px] text-muted">
                      Order in English, Hinglish, or voice. Every dish is
                      checked against your{" "}
                      <span className="font-semibold text-emeraldok capitalize">
                        {profile?.diet}
                      </span>{" "}
                      profile before hitting your cart.
                    </p>
                  </div>

                  {hints && (
                    <div className="card-surface p-4">
                      <div className="mb-2.5 flex items-center gap-2 text-[12px] font-semibold text-ink">
                        {hints.weather?.condition === "rainy" ? (
                          <CloudRain className="h-4 w-4 text-amberwarn" />
                        ) : (
                          <Sun className="h-4 w-4 text-amberwarn" />
                        )}
                        <span>{hints.reason}</span>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {hints.chips.map((chip) => (
                          <button
                            key={chip}
                            type="button"
                            onClick={() => sendMessage(chip)}
                            className="rounded-full border border-borderline bg-canvas px-3.5 py-1.5 text-[12px] font-medium text-ink transition hover:border-brand hover:bg-tint hover:text-brand"
                          >
                            {chip}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              ) : (
                messages.map((msg) => {
                  if (msg.kind === "order_status_card" && msg.orderEvent) {
                    return (
                      <div key={msg.id} className="max-w-md">
                        <OrderStepperCard
                          orderId={msg.orderEvent.order_id}
                          restaurantName={activeOrder?.restaurantName}
                          status={msg.orderEvent.status}
                          etaRemainingMins={msg.orderEvent.eta_remaining_mins}
                          message={msg.orderEvent.message}
                        />
                      </div>
                    );
                  }

                  if (msg.kind === "user") {
                    return (
                      <div key={msg.id} className="flex justify-end">
                        <div className="max-w-[80%] rounded-[14px] rounded-br-[4px] bg-brand px-4 py-2.5 text-[13.5px] leading-relaxed text-white">
                          {msg.content}
                        </div>
                      </div>
                    );
                  }

                  return (
                    <div key={msg.id} className="flex items-start gap-2.5">
                      <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-[10px] bg-tint text-brand">
                        <Sparkles className="h-3.5 w-3.5" />
                      </span>
                      <div className="min-w-0 max-w-[85%] flex-1 space-y-2">
                        {msg.toolTraces && msg.toolTraces.length > 0 && (
                          <div className="space-y-1.5">
                            {msg.toolTraces.map((trace) => (
                              <ToolTraceCard key={trace.callId} trace={trace} />
                            ))}
                          </div>
                        )}
                        <div className="card-surface px-4 py-2.5 text-[13.5px] leading-relaxed text-ink">
                          {msg.content ? (
                            <span className="whitespace-pre-wrap">
                              {msg.content}
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1.5 text-muted">
                              <Loader2 className="h-3.5 w-3.5 animate-spin text-brand" />
                              Thinking...
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
              <div ref={bottomRef} />
            </div>
          </div>

          {/* Composer + Context Chips + Voice Controls */}
          <div className="border-t border-borderline bg-surface px-4 py-3 md:px-6">
            <div className="mx-auto max-w-3xl space-y-2">
              {chatError && (
                <div className="rounded-[10px] border border-[#fecaca] bg-[#fef2f2] px-3 py-1.5 text-[12px] text-[#b91c1c]">
                  {chatError}
                </div>
              )}
              {voiceNotice && (
                <div className="rounded-[10px] border border-[#fde68a] bg-[#fffbeb] px-3 py-1.5 text-[12px] text-[#92400e]">
                  {voiceNotice}
                </div>
              )}

              {messages.length > 0 && hints && (
                <div className="flex gap-1.5 overflow-x-auto pb-1">
                  {hints.chips.slice(0, 3).map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      disabled={isStreaming}
                      onClick={() => sendMessage(chip)}
                      className="shrink-0 rounded-full border border-borderline bg-canvas px-2.5 py-1 text-[11px] font-medium text-muted transition hover:border-brand hover:text-brand disabled:opacity-50"
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              )}

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  sendMessage(input, false);
                }}
                className="flex items-center gap-2 rounded-[14px] border border-borderline bg-canvas p-1.5 focus-within:border-brand focus-within:ring-2 focus-within:ring-[#fde2d8]"
              >
                <select
                  value={voiceLocale}
                  onChange={(e) => setVoiceLocale(e.target.value as VoiceLocale)}
                  className="hidden rounded-[8px] border border-borderline bg-surface px-2 py-1.5 text-[11px] font-semibold text-muted focus:outline-none sm:block"
                  aria-label="Voice language"
                >
                  <option value="en-IN">en-IN</option>
                  <option value="hi-IN">hi-IN</option>
                </select>

                <button
                  type="button"
                  onClick={handleToggleMic}
                  disabled={!voiceSupported}
                  title={
                    voiceSupported
                      ? voiceState === "listening"
                        ? "Stop listening"
                        : "Speak your order"
                      : "Voice not supported in this browser"
                  }
                  className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] transition disabled:cursor-not-allowed disabled:opacity-40 ${
                    voiceState === "listening"
                      ? "bg-brand text-white ring-4 ring-[#fde2d8]"
                      : voiceState === "speaking"
                      ? "bg-emeraldok text-white"
                      : "border border-borderline bg-surface text-ink hover:text-brand"
                  }`}
                >
                  {voiceState === "listening" ? (
                    <MicOff className="h-4 w-4" />
                  ) : (
                    <Mic className="h-4 w-4" />
                  )}
                </button>

                <input
                  type="text"
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  placeholder={
                    voiceState === "listening"
                      ? "Listening..."
                      : "Ask Genie: \"spicy veg under ₹300 in 30 mins\" or \"kuch teekha\""
                  }
                  disabled={isStreaming}
                  className="flex-1 bg-transparent px-2 text-[13.5px] text-ink placeholder:text-muted focus:outline-none disabled:opacity-60"
                />

                <button
                  type="button"
                  onClick={() => setTtsEnabled((v) => !v)}
                  className="hidden rounded-[10px] p-2 text-muted transition hover:bg-surface hover:text-ink sm:flex"
                  title={ttsEnabled ? "Mute voice replies" : "Enable voice replies"}
                  aria-label="Toggle voice replies"
                >
                  {ttsEnabled ? (
                    <Volume2 className="h-4 w-4" />
                  ) : (
                    <VolumeX className="h-4 w-4" />
                  )}
                </button>

                <button
                  type="submit"
                  disabled={isStreaming || !input.trim()}
                  className="flex h-9 shrink-0 items-center gap-1.5 rounded-[10px] bg-brand px-3.5 text-[12.5px] font-semibold text-white transition hover:bg-brand-hover disabled:cursor-not-allowed disabled:opacity-45"
                >
                  {isStreaming ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Send className="h-3.5 w-3.5" />
                  )}
                  <span className="hidden sm:inline">Send</span>
                </button>
              </form>
            </div>
          </div>
        </main>

        {/* Desktop Right Cart & Tracker Sidebar */}
        <div className="hidden w-[340px] shrink-0 border-l border-borderline bg-surface lg:block xl:w-[370px]">
          <CartSidebar
            cart={cart}
            loading={cartLoading}
            updatingDishId={updatingDishId}
            onUpdateQty={handleUpdateQty}
            onQuickConfirm={() => sendMessage("Show me the order preview")}
            activeOrder={activeOrder}
            orderConnectionState={orderConnState}
            onCancelOrder={handleCancelOrder}
            cancellingOrder={cancellingOrder}
          />
        </div>
      </div>

      {/* Mobile Cart Drawer */}
      {mobileCartOpen && (
        <div className="fixed inset-0 z-50 flex justify-end bg-black/30 lg:hidden">
          <div className="h-full w-full max-w-[360px] bg-surface">
            <CartSidebar
              cart={cart}
              loading={cartLoading}
              updatingDishId={updatingDishId}
              onUpdateQty={handleUpdateQty}
              onQuickConfirm={() => {
                setMobileCartOpen(false);
                sendMessage("Show me the order preview");
              }}
              activeOrder={activeOrder}
              orderConnectionState={orderConnState}
              onCancelOrder={handleCancelOrder}
              cancellingOrder={cancellingOrder}
              onCloseMobile={() => setMobileCartOpen(false)}
            />
          </div>
        </div>
      )}
    </div>
  );
}
