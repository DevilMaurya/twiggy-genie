"use client";

import {
  AlertTriangle,
  Clock,
  Minus,
  Plus,
  ShoppingBag,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type { CartView, OrderStatus, OrderStreamEvent } from "@/lib/types";
import { OrderStepperCard } from "./OrderStepperCard";

interface CartSidebarProps {
  cart: CartView | null;
  loading?: boolean;
  updatingDishId?: string | null;
  onUpdateQty: (dishId: string, qty: number, mode: "set" | "remove") => void;
  onQuickConfirm?: () => void;
  activeOrder?: {
    orderId: string;
    restaurantName: string;
    status: OrderStatus;
    etaRemainingMins?: number;
    message?: string;
    totalAmount: number;
  } | null;
  orderConnectionState?: "idle" | "live" | "reconnecting" | "closed";
  onCancelOrder?: () => void;
  cancellingOrder?: boolean;
  lastOrderEvent?: OrderStreamEvent | null;
  onCloseMobile?: () => void;
}

export function CartSidebar({
  cart,
  loading,
  updatingDishId,
  onUpdateQty,
  onQuickConfirm,
  activeOrder,
  orderConnectionState,
  onCancelOrder,
  cancellingOrder,
  onCloseMobile,
}: CartSidebarProps) {
  const hasItems = Boolean(cart && cart.items.length > 0 && cart.restaurant);

  return (
    <aside className="flex h-full flex-col gap-4 overflow-y-auto p-4">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <ShoppingBag className="h-4 w-4 text-brand" />
          <h2 className="text-[14px] font-bold text-ink">Live Cart</h2>
        </div>
        {onCloseMobile && (
          <button
            type="button"
            onClick={onCloseMobile}
            className="rounded-lg p-1 text-muted hover:bg-canvas hover:text-ink lg:hidden"
            aria-label="Close cart"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      {/* Active Order Tracker (G3 Live) */}
      {activeOrder && (
        <OrderStepperCard
          orderId={activeOrder.orderId}
          restaurantName={activeOrder.restaurantName}
          status={activeOrder.status}
          etaRemainingMins={activeOrder.etaRemainingMins}
          message={activeOrder.message}
          totalAmount={activeOrder.totalAmount}
          connectionState={orderConnectionState}
          onCancel={onCancelOrder}
          cancelling={cancellingOrder}
        />
      )}

      {/* Cart Card */}
      <div className="card-surface p-4">
        {loading ? (
          <div className="space-y-3">
            <div className="h-4 w-2/3 animate-pulse rounded bg-canvas" />
            <div className="h-12 w-full animate-pulse rounded-[10px] bg-canvas" />
            <div className="h-12 w-full animate-pulse rounded-[10px] bg-canvas" />
          </div>
        ) : !hasItems || !cart || !cart.restaurant ? (
          <div className="py-6 text-center">
            <div className="mx-auto mb-2.5 flex h-10 w-10 items-center justify-center rounded-full bg-tint text-brand">
              <ShoppingBag className="h-5 w-5" />
            </div>
            <p className="text-[13px] font-semibold text-ink">
              Your cart is empty
            </p>
            <p className="mt-1 text-[12px] text-muted">
              Ask Genie in English or Hinglish to discover safe dishes nearby.
            </p>
          </div>
        ) : (
          <div className="space-y-3.5">
            <div className="flex items-start justify-between border-b border-borderline pb-3">
              <div>
                <p className="text-[13.5px] font-bold text-ink">
                  {cart.restaurant.name}
                </p>
                <p className="text-[11.5px] text-muted">
                  {cart.restaurant.cuisine}
                </p>
              </div>
              <span className="num-tabular inline-flex items-center gap-1 rounded-full border border-borderline bg-canvas px-2 py-0.5 text-[11px] font-medium text-ink">
                <Clock className="h-3 w-3 text-amberwarn" />
                {cart.eta_mins} min
              </span>
            </div>

            <div className="space-y-2.5">
              {cart.items.map((item) => {
                const busy = updatingDishId === item.dish_id;
                return (
                  <div
                    key={item.dish_id}
                    className="flex items-center justify-between gap-2"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5">
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${
                            item.veg_type === "veg"
                              ? "bg-emeraldok"
                              : item.veg_type === "egg"
                              ? "bg-amberwarn"
                              : "bg-[#dc2626]"
                          }`}
                          title={item.veg_type}
                        />
                        <p className="truncate text-[12.5px] font-medium text-ink">
                          {item.name}
                        </p>
                      </div>
                      <p className="num-tabular pl-3.5 text-[11px] text-muted">
                        ₹{item.unit_price} each
                      </p>
                    </div>

                    <div className="flex items-center gap-2">
                      <div className="flex items-center rounded-[10px] border border-borderline bg-canvas">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() =>
                            onUpdateQty(
                              item.dish_id,
                              item.quantity - 1,
                              item.quantity <= 1 ? "remove" : "set"
                            )
                          }
                          className="p-1.5 text-ink transition hover:text-brand disabled:opacity-40"
                          aria-label={`Decrease ${item.name}`}
                        >
                          {item.quantity <= 1 ? (
                            <Trash2 className="h-3 w-3 text-muted" />
                          ) : (
                            <Minus className="h-3 w-3" />
                          )}
                        </button>
                        <span className="num-tabular min-w-[20px] text-center text-[12px] font-semibold text-ink">
                          {item.quantity}
                        </span>
                        <button
                          type="button"
                          disabled={busy || item.quantity >= 50}
                          onClick={() =>
                            onUpdateQty(item.dish_id, item.quantity + 1, "set")
                          }
                          className="p-1.5 text-ink transition hover:text-brand disabled:opacity-40"
                          aria-label={`Increase ${item.name}`}
                        >
                          <Plus className="h-3 w-3" />
                        </button>
                      </div>
                      <span className="num-tabular w-12 text-right text-[12.5px] font-semibold text-ink">
                        ₹{item.line_total}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Warnings: > ₹2,000 & Budget */}
            {cart.requires_high_value_confirm && (
              <div className="flex items-start gap-2 rounded-[10px] border border-[#fde68a] bg-[#fffbeb] px-3 py-2 text-[11.5px] font-medium text-[#92400e]">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amberwarn" />
                <span>
                  Order exceeds <strong className="num-tabular">₹2,000</strong>.
                  Genie will require a second confirmation before placing.
                </span>
              </div>
            )}
            {!cart.requires_high_value_confirm && cart.over_budget && (
              <div className="flex items-start gap-2 rounded-[10px] border border-[#fde68a] bg-[#fffbeb] px-3 py-2 text-[11.5px] font-medium text-[#92400e]">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amberwarn" />
                <span className="num-tabular">
                  Above your ₹{cart.user_budget} budget by ₹
                  {cart.total_amount - cart.user_budget}.
                </span>
              </div>
            )}

            {/* Totals */}
            <div className="space-y-1.5 border-t border-borderline pt-3 text-[12.5px]">
              <div className="flex justify-between text-muted">
                <span>Subtotal</span>
                <span className="num-tabular">₹{cart.subtotal}</span>
              </div>
              <div className="flex justify-between text-muted">
                <span>Delivery</span>
                <span className="num-tabular font-medium text-emeraldok">
                  {cart.delivery_fee === 0 ? "FREE" : `₹${cart.delivery_fee}`}
                </span>
              </div>
              <div className="flex justify-between pt-1 text-[14px] font-bold text-ink">
                <span>Total</span>
                <span className="num-tabular">₹{cart.total_amount}</span>
              </div>
            </div>

            {onQuickConfirm && (
              <button
                type="button"
                onClick={onQuickConfirm}
                className="w-full rounded-[12px] bg-brand px-4 py-2.5 text-[13px] font-semibold text-white transition hover:bg-brand-hover"
              >
                Preview &amp; Order via Genie
              </button>
            )}
          </div>
        )}
      </div>

      {/* Reserved Static Content Zone (exact palette spec: #FFF5F0 bg / #FDE2D8 border) */}
      <div className="card-reserved p-3.5">
        <div className="flex items-center gap-1.5 text-[11.5px] font-semibold text-brand">
          <Sparkles className="h-3.5 w-3.5" />
          Safety Guarantee
        </div>
        <p className="mt-1 text-[11.5px] leading-relaxed text-muted">
          Diet, allergen, closed-restaurant, and{" "}
          <span className="num-tabular font-semibold text-ink">₹2,000+</span>{" "}
          checks are enforced deterministically on the server—never just in the
          prompt.
        </p>
      </div>
    </aside>
  );
}
