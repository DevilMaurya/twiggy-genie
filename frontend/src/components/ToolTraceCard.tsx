"use client";

import { memo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  Wrench,
} from "lucide-react";
import type { ToolTraceVM } from "@/lib/types";

interface ToolTraceCardProps {
  trace: ToolTraceVM;
}

export const ToolTraceCard = memo(function ToolTraceCard({
  trace,
}: ToolTraceCardProps) {
  const [expanded, setExpanded] = useState(trace.expanded);

  const statusIcon =
    trace.status === "running" ? (
      <Loader2 className="h-3.5 w-3.5 animate-spin text-brand" />
    ) : trace.status === "error" ? (
      <AlertCircle className="h-3.5 w-3.5 text-[#dc2626]" />
    ) : (
      <CheckCircle2 className="h-3.5 w-3.5 text-emeraldok" />
    );

  const badgeClass =
    trace.status === "running"
      ? "bg-[#fff5f0] text-brand border-[#fde2d8]"
      : trace.status === "error"
      ? "bg-[#fef2f2] text-[#dc2626] border-[#fecaca]"
      : "bg-[#f0fdf4] text-emeraldok border-[#bbf7d0]";

  return (
    <div className="rounded-[12px] border border-borderline bg-canvas text-[12px]">
      <button
        type="button"
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition hover:bg-[#f1f3f5]"
      >
        <div className="flex min-w-0 items-center gap-2">
          <Wrench className="h-3.5 w-3.5 shrink-0 text-muted" />
          <code className="truncate font-mono text-[11.5px] font-semibold text-ink">
            {trace.toolName}
          </code>
          <span
            className={`inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold capitalize ${badgeClass}`}
          >
            {statusIcon}
            {trace.status}
          </span>
        </div>
        {expanded ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" />
        )}
      </button>

      {expanded && (
        <div className="space-y-2 border-t border-borderline bg-surface px-3 py-2.5">
          <div>
            <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted">
              Arguments
            </div>
            <pre className="max-h-36 overflow-auto rounded-[8px] border border-borderline bg-canvas p-2 font-mono text-[11px] text-ink">
              {JSON.stringify(trace.args, null, 2)}
            </pre>
          </div>
          {trace.result !== undefined && (
            <div>
              <div className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-muted">
                Result
              </div>
              <pre className="max-h-48 overflow-auto rounded-[8px] border border-borderline bg-canvas p-2 font-mono text-[11px] text-ink">
                {JSON.stringify(trace.result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
});
