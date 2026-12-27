"use client";

import { Check, Clock, XCircle } from "lucide-react";
import type { OrderStatus } from "@/lib/types";

const STEPS: { key: OrderStatus; label: string }[] = [
  { key: "PLACED", label: "Placed" },
  { key: "ACCEPTED", label: "Accepted" },
  { key: "PREPARING", label: "Preparing" },
  { key: "OUT_FOR_DELIVERY", label: "On the way" },
  { key: "DELIVERED", label: "Delivered" },
];

interface OrderStepperCardProps {
  orderId: string;
  restaurantName?: string;
  status: OrderStatus;
  etaRemainingMins?: number;
  message?: string;
  totalAmount?: number;
  connectionState?: "idle" | "live" | "reconnecting" | "closed";
  onCancel?: () => void;
  cancelling?: boolean;
}

export function OrderStepperCard({
  orderId,
  restaurantName,
  status,
  etaRemainingMins,
  message,
  totalAmount,
  connectionState = "idle",
  onCancel,
  cancelling,
}: OrderStepperCardProps) {
  const isCancelled = status === "CANCELLED";
  const currentIdx = STEPS.findIndex((s) => s.key === status);
  const canCancel = status === "PLACED" || status === "ACCEPTED";

  return (
    <div className="card-surface p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-[13px] font-bold text-ink">
              {restaurantName || "Active Order"}
            </span>
            {connectionState === "live" && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#f0fdf4] px-2 py-0.5 text-[10px] font-semibold text-emeraldok">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emeraldok" />
                Live
              </span>
            )}
          </div>
          <p className="mt-0.5 font-mono text-[10.5px] text-muted">
            #{orderId.slice(0, 8)}
          </p>
        </div>

        <div className="text-right">
          {totalAmount !== undefined && (
            <div className="num-tabular text-[13px] font-bold text-ink">
              ₹{totalAmount}
            </div>
          )}
          {etaRemainingMins !== undefined && !isCancelled && status !== "DELIVERED" && (
            <div className="num-tabular mt-0.5 inline-flex items-center gap-1 text-[11px] font-medium text-muted">
              <Clock className="h-3 w-3 text-amberwarn" />
              {etaRemainingMins} min
            </div>
          )}
        </div>
      </div>

      {isCancelled ? (
        <div className="mt-3 flex items-center gap-2 rounded-[10px] border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12px] font-medium text-[#b91c1c]">
          <XCircle className="h-4 w-4 shrink-0" />
          Order cancelled
        </div>
      ) : (
        <div className="mt-4 flex items-center justify-between gap-1">
          {STEPS.map((step, idx) => {
            const done = idx <= currentIdx;
            const active = idx === currentIdx;
            return (
              <div key={step.key} className="flex flex-1 flex-col items-center">
                <div className="flex w-full items-center">
                  <div
                    className={`h-[2px] flex-1 ${
                      idx === 0
                        ? "bg-transparent"
                        : idx <= currentIdx
                        ? "bg-emeraldok"
                        : "bg-borderline"
                    }`}
                  />
                  <span
                    className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[10px] font-bold transition ${
                      done
                        ? "bg-emeraldok text-white"
                        : "border border-borderline bg-canvas text-muted"
                    } ${active ? "ring-4 ring-[#dcfce7]" : ""}`}
                  >
                    {done ? <Check className="h-3 w-3" /> : idx + 1}
                  </span>
                  <div
                    className={`h-[2px] flex-1 ${
                      idx === STEPS.length - 1
                        ? "bg-transparent"
                        : idx < currentIdx
                        ? "bg-emeraldok"
                        : "bg-borderline"
                    }`}
                  />
                </div>
                <span
                  className={`mt-1.5 text-center text-[10px] ${
                    active ? "font-bold text-ink" : "font-medium text-muted"
                  }`}
                >
                  {step.label}
                </span>
              </div>
            );
          })}
        </div>
      )}

      {message && (
        <p className="mt-3 rounded-[10px] bg-canvas px-3 py-2 text-[12px] text-ink">
          {message}
        </p>
      )}

      {onCancel && !isCancelled && status !== "DELIVERED" && (
        <div className="mt-3 flex justify-end">
          <button
            type="button"
            disabled={!canCancel || cancelling}
            onClick={onCancel}
            className="rounded-[10px] border border-borderline bg-surface px-3 py-1.5 text-[11.5px] font-semibold text-ink transition hover:bg-[#fef2f2] hover:text-[#b91c1c] disabled:cursor-not-allowed disabled:opacity-45"
          >
            {cancelling
              ? "Cancelling..."
              : canCancel
              ? "Cancel Order"
              : "Locked (Preparing)"}
          </button>
        </div>
      )}
    </div>
  );
}
