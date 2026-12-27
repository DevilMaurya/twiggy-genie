"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, ShieldCheck, Sparkles } from "lucide-react";
import { api, setStoredToken } from "@/lib/api";
import {
  ALLERGEN_OPTIONS,
  SUPPORTED_CITIES,
  SUPPORTED_DIETS,
  type DietType,
  type SupportedCity,
} from "@/lib/types";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState<SupportedCity>("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState(500);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (mode === "login") {
        const res = await api.login({ email, password });
        setStoredToken(res.token);
      } else {
        const res = await api.signup({
          email,
          password,
          name,
          city,
          address,
          diet,
          allergens,
          default_budget: budget,
        });
        setStoredToken(res.token);
      }
      router.replace("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-canvas px-4 py-10">
      <div className="grid w-full max-w-4xl overflow-hidden rounded-[18px] border border-borderline bg-surface md:grid-cols-2">
        {/* Left Reserved Brand/Info Panel (#FFF5F0 tint) */}
        <div className="flex flex-col justify-between border-b border-tint-border bg-tint p-8 md:border-b-0 md:border-r">
          <div>
            <div className="inline-flex items-center gap-2">
              <span className="flex h-9 w-9 items-center justify-center rounded-[11px] bg-brand text-white">
                <Sparkles className="h-5 w-5" />
              </span>
              <span className="text-[19px] font-bold tracking-tight text-ink">
                Twiggy <span className="text-brand">Genie</span>
              </span>
            </div>
            <h1 className="mt-6 text-[24px] font-bold leading-snug tracking-tight text-ink">
              AI food ordering that never breaks your diet or allergy rules.
            </h1>
            <p className="mt-3 text-[13.5px] leading-relaxed text-muted">
              Chat in English, Hinglish, or voice across 6 cities. Watch live
              tool calls, collaborate via Group Order links, and track deliveries
              in real time.
            </p>
          </div>

          <div className="mt-8 space-y-2.5 text-[12.5px] text-ink">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-emeraldok" />
              <span>Deterministic allergen &amp; diet blocking in code</span>
            </div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-emeraldok" />
              <span>Mandatory preview &amp; confirmation before every order</span>
            </div>
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-amberwarn" />
              <span>Double-confirmation alert on orders above ₹2,000</span>
            </div>
          </div>
        </div>

        {/* Right Form Panel */}
        <div className="p-8">
          <div className="mb-6 flex rounded-[12px] border border-borderline bg-canvas p-1">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`flex-1 rounded-[9px] py-2 text-[13px] font-semibold transition ${
                mode === "login"
                  ? "bg-surface text-ink border border-borderline"
                  : "text-muted hover:text-ink"
              }`}
            >
              Log in
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("signup");
                setError(null);
              }}
              className={`flex-1 rounded-[9px] py-2 text-[13px] font-semibold transition ${
                mode === "signup"
                  ? "bg-surface text-ink border border-borderline"
                  : "text-muted hover:text-ink"
              }`}
            >
              Create account
            </button>
          </div>

          {error && (
            <div className="mb-4 rounded-[10px] border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12.5px] text-[#b91c1c]">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-3.5">
            {mode === "signup" && (
              <div>
                <label className="mb-1 block text-[12px] font-semibold text-ink">
                  Full Name
                </label>
                <input
                  required
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Asha Verma"
                  className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                />
              </div>
            )}

            <div>
              <label className="mb-1 block text-[12px] font-semibold text-ink">
                Email
              </label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="asha@example.com"
                className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
              />
            </div>

            <div>
              <label className="mb-1 block text-[12px] font-semibold text-ink">
                Password
              </label>
              <input
                type="password"
                required
                minLength={mode === "signup" ? 8 : 1}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "signup" ? "Min 8 characters" : "••••••••"}
                className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
              />
            </div>

            {mode === "signup" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-[12px] font-semibold text-ink">
                      City
                    </label>
                    <select
                      value={city}
                      onChange={(e) => setCity(e.target.value as SupportedCity)}
                      className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                    >
                      {SUPPORTED_CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-[12px] font-semibold text-ink">
                      Default Budget (₹)
                    </label>
                    <input
                      type="number"
                      min={1}
                      value={budget}
                      onChange={(e) => setBudget(Number(e.target.value))}
                      className="num-tabular w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                    />
                  </div>
                </div>

                <div>
                  <label className="mb-1 block text-[12px] font-semibold text-ink">
                    Delivery Address
                  </label>
                  <input
                    required
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder="Indiranagar 100ft Rd, Bengaluru"
                    className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-[12px] font-semibold text-ink">
                    Diet Preference
                  </label>
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as DietType)}
                    className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                  >
                    {SUPPORTED_DIETS.map((d) => (
                      <option key={d.value} value={d.value}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1.5 block text-[12px] font-semibold text-ink">
                    Blocked Allergens
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {ALLERGEN_OPTIONS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className={`rounded-full border px-2.5 py-1 text-[11px] font-medium capitalize transition ${
                            active
                              ? "border-amberwarn bg-[#fffbeb] text-[#92400e]"
                              : "border-borderline bg-canvas text-muted hover:text-ink"
                          }`}
                        >
                          {a.replace("_", " ")}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={loading}
              className="mt-2 flex w-full items-center justify-center gap-2 rounded-[12px] bg-brand py-2.5 text-[13.5px] font-semibold text-white transition hover:bg-brand-hover disabled:opacity-50"
            >
              {loading && <Loader2 className="h-4 w-4 animate-spin" />}
              {mode === "login" ? "Sign in to Genie" : "Create Twiggy Account"}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
