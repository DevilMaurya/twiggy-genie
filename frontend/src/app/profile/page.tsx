"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, CheckCircle2, Loader2, Save } from "lucide-react";
import { ApiError, api, clearStoredToken, getStoredToken } from "@/lib/api";
import {
  ALLERGEN_OPTIONS,
  SUPPORTED_CITIES,
  SUPPORTED_DIETS,
  type DietType,
  type SupportedCity,
} from "@/lib/types";

export default function ProfilePage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [city, setCity] = useState<SupportedCity>("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState(500);

  useEffect(() => {
    if (!getStoredToken()) {
      router.replace("/login");
      return;
    }
    api
      .getProfile()
      .then((p) => {
        setName(p.name);
        setCity(p.city);
        setAddress(p.address);
        setDiet(p.diet);
        setAllergens(p.allergens);
        setBudget(p.default_budget);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          clearStoredToken();
          router.replace("/login");
        } else {
          setError("Could not load profile.");
        }
      })
      .finally(() => setLoading(false));
  }, [router]);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setSavedMsg(null);
    try {
      await api.updateProfile({
        name,
        city,
        address,
        diet,
        allergens,
        default_budget: budget,
      });
      setSavedMsg("Profile updated. Guardrails synced immediately.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save profile.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas px-4 py-8">
      <div className="mx-auto max-w-2xl space-y-5">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-muted transition hover:text-ink"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Genie
        </Link>

        <div className="card-surface p-6">
          <h1 className="text-[20px] font-bold tracking-tight text-ink">
            Profile &amp; Safety Guardrails
          </h1>
          <p className="mt-1 text-[13px] text-muted">
            Changes take effect immediately across both Genie and external{" "}
            <code className="font-mono text-[12px]">/mcp</code> clients.
          </p>

          {loading ? (
            <div className="flex items-center gap-2 py-10 text-[13px] text-muted">
              <Loader2 className="h-4 w-4 animate-spin text-brand" />
              Loading profile...
            </div>
          ) : (
            <form onSubmit={handleSave} className="mt-6 space-y-4">
              {error && (
                <div className="rounded-[10px] border border-[#fecaca] bg-[#fef2f2] px-3 py-2 text-[12.5px] text-[#b91c1c]">
                  {error}
                </div>
              )}
              {savedMsg && (
                <div className="flex items-center gap-2 rounded-[10px] border border-[#bbf7d0] bg-[#f0fdf4] px-3 py-2 text-[12.5px] font-medium text-emeraldok">
                  <CheckCircle2 className="h-4 w-4" />
                  {savedMsg}
                </div>
              )}

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-[12px] font-semibold text-ink">
                    Name
                  </label>
                  <input
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                  />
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

              <div className="grid gap-4 sm:grid-cols-2">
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
                    Diet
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
              </div>

              <div>
                <label className="mb-1 block text-[12px] font-semibold text-ink">
                  Delivery Address
                </label>
                <input
                  required
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="w-full rounded-[10px] border border-borderline bg-canvas px-3 py-2 text-[13px] text-ink focus:border-brand focus:outline-none"
                />
              </div>

              <div>
                <label className="mb-1.5 block text-[12px] font-semibold text-ink">
                  Blocked Allergens
                </label>
                <div className="flex flex-wrap gap-2">
                  {ALLERGEN_OPTIONS.map((a) => {
                    const active = allergens.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleAllergen(a)}
                        className={`rounded-full border px-3 py-1.5 text-[12px] font-medium capitalize transition ${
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

              <div className="flex justify-end pt-2">
                <button
                  type="submit"
                  disabled={saving}
                  className="inline-flex items-center gap-2 rounded-[12px] bg-brand px-5 py-2.5 text-[13px] font-semibold text-white transition hover:bg-brand-hover disabled:opacity-50"
                >
                  {saving ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Save className="h-4 w-4" />
                  )}
                  Save Changes
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
