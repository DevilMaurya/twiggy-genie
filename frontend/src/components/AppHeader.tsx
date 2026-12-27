"use client";

import Link from "next/link";
import { LogOut, ShoppingBag, Sparkles, User, Users } from "lucide-react";
import type { PublicProfile } from "@/lib/types";

interface AppHeaderProps {
  profile: PublicProfile | null;
  cartCount: number;
  onStartGroup?: () => void;
  groupLoading?: boolean;
  onLogout?: () => void;
  onOpenCartDrawer?: () => void;
}

export function AppHeader({
  profile,
  cartCount,
  onStartGroup,
  groupLoading,
  onLogout,
  onOpenCartDrawer,
}: AppHeaderProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-borderline bg-surface">
      <div className="mx-auto flex h-14 max-w-[1440px] items-center justify-between px-4 md:px-6">
        <div className="flex items-center gap-3">
          <Link href="/" className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-[10px] bg-brand text-white">
              <Sparkles className="h-4 w-4" />
            </span>
            <span className="text-[16px] font-bold tracking-tight text-ink">
              Twiggy <span className="text-brand">Genie</span>
            </span>
          </Link>

          {profile && (
            <div className="hidden items-center gap-2 sm:flex">
              <span className="inline-flex items-center gap-1 rounded-full border border-borderline bg-canvas px-2.5 py-0.5 text-[11px] font-medium text-muted">
                {profile.city}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-[#bbf7d0] bg-[#f0fdf4] px-2.5 py-0.5 text-[11px] font-semibold text-emeraldok capitalize">
                <span className="h-1.5 w-1.5 rounded-full bg-emeraldok" />
                {profile.diet}
              </span>
              {profile.allergens.length > 0 && (
                <span className="inline-flex items-center gap-1 rounded-full border border-[#fde68a] bg-[#fffbeb] px-2.5 py-0.5 text-[11px] font-medium text-[#92400e]">
                  No {profile.allergens.join(", ")}
                </span>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          {onStartGroup && (
            <button
              type="button"
              onClick={onStartGroup}
              disabled={groupLoading}
              className="inline-flex items-center gap-1.5 rounded-[10px] border border-borderline bg-surface px-3 py-1.5 text-[12px] font-semibold text-ink transition hover:bg-canvas disabled:opacity-50"
            >
              <Users className="h-3.5 w-3.5 text-brand" />
              <span className="hidden sm:inline">
                {groupLoading ? "Creating..." : "Group Order"}
              </span>
            </button>
          )}

          {onOpenCartDrawer && (
            <button
              type="button"
              onClick={onOpenCartDrawer}
              className="relative inline-flex items-center gap-1.5 rounded-[10px] border border-borderline bg-surface px-3 py-1.5 text-[12px] font-semibold text-ink transition hover:bg-canvas lg:hidden"
              aria-label="Open cart"
            >
              <ShoppingBag className="h-4 w-4 text-brand" />
              {cartCount > 0 && (
                <span className="num-tabular flex h-4 min-w-[16px] items-center justify-center rounded-full bg-brand px-1 text-[10px] font-bold text-white">
                  {cartCount}
                </span>
              )}
            </button>
          )}

          <Link
            href="/profile"
            className="inline-flex items-center gap-1.5 rounded-[10px] border border-borderline bg-surface px-3 py-1.5 text-[12px] font-semibold text-ink transition hover:bg-canvas"
          >
            <User className="h-3.5 w-3.5 text-muted" />
            <span className="hidden sm:inline">Profile</span>
          </Link>

          {onLogout && (
            <button
              type="button"
              onClick={onLogout}
              className="inline-flex items-center gap-1 rounded-[10px] border border-borderline bg-surface p-1.5 text-muted transition hover:bg-canvas hover:text-ink"
              title="Log out"
              aria-label="Log out"
            >
              <LogOut className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </header>
  );
}
