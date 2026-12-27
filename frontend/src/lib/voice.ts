export type VoiceLocale = "en-IN" | "hi-IN";
export type VoiceState = "idle" | "listening" | "processing" | "speaking" | "error";

export interface TranscriptChunk {
  text: string;
  isFinal: boolean;
  confidence?: number;
}

export interface VoiceError {
  code: "MIC_PERMISSION_DENIED" | "VOICE_NOT_SUPPORTED" | "RECOGNITION_ERROR";
  message: string;
}

export interface IVoiceAdapter {
  isSupported(): boolean;
  startListening(opts: {
    locale: VoiceLocale;
    onChunk: (chunk: TranscriptChunk) => void;
    onError: (err: VoiceError) => void;
    onEnd?: (finalTranscript: string) => void;
  }): Promise<void>;
  stopListening(): Promise<string>;
  speak(text: string, opts: { locale: VoiceLocale; rate?: number }): Promise<void>;
  cancelSpeech(): void;
}

export function formatForSpeech(markdownText: string): string {
  return markdownText
    .replace(/```[\s\S]*?```/g, "")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\*\*([^*]*)\*\*/g, "$1")
    .replace(/\*([^*]*)\*/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

interface SpeechRecognitionInstance {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((ev: SpeechRecognitionEventLike) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}

interface SpeechRecognitionEventLike {
  results: ArrayLike<{
    isFinal: boolean;
    0: { transcript: string; confidence?: number };
  }>;
}

type SpeechCtor = new () => SpeechRecognitionInstance;

const PREFERRED_INDIAN_FEMALE_VOICE_HINTS = [
  "neerja",
  "heera",
  "swara",
  "veena",
  "lekha",
  "aditi",
  "raveena",
  "google हिन्दी",
  "google hindi",
  "google english india",
  "indian english",
  "india",
  "female",
];

const KNOWN_MALE_VOICE_HINTS = ["prabhat", "ravi", "madhur", "rishi", "male"];

function pickIndianFemaleVoice(
  voices: SpeechSynthesisVoice[],
  locale: VoiceLocale
): SpeechSynthesisVoice | null {
  if (!voices.length) return null;

  const normLang = (v: SpeechSynthesisVoice) =>
    v.lang.toLowerCase().replace("_", "-");
  const normName = (v: SpeechSynthesisVoice) => v.name.toLowerCase();
  const isNotMale = (v: SpeechSynthesisVoice) =>
    !KNOWN_MALE_VOICE_HINTS.some((h) => normName(v).includes(h));

  const targetLang = locale.toLowerCase();
  const indianLocales = ["en-in", "hi-in"];

  const score = (v: SpeechSynthesisVoice): number => {
    const lang = normLang(v);
    const name = normName(v);
    let s = 0;
    if (lang === targetLang) s += 100;
    else if (indianLocales.includes(lang)) s += 80;
    else if (lang.endsWith("-in")) s += 70;
    else if (lang.startsWith("hi")) s += 55;
    else return -1;

    if (!isNotMale(v)) s -= 40;
    const hintIdx = PREFERRED_INDIAN_FEMALE_VOICE_HINTS.findIndex((h) =>
      name.includes(h)
    );
    if (hintIdx !== -1) s += 40 - hintIdx;
    return s;
  };

  let best: SpeechSynthesisVoice | null = null;
  let bestScore = -1;
  for (const v of voices) {
    const s = score(v);
    if (s > bestScore) {
      bestScore = s;
      best = v;
    }
  }
  return best;
}

async function getAvailableVoices(): Promise<SpeechSynthesisVoice[]> {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return [];
  const existing = window.speechSynthesis.getVoices();
  if (existing.length > 0) return existing;

  return new Promise<SpeechSynthesisVoice[]>((resolve) => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      window.speechSynthesis.removeEventListener("voiceschanged", finish);
      resolve(window.speechSynthesis.getVoices());
    };
    window.speechSynthesis.addEventListener("voiceschanged", finish);
    window.setTimeout(finish, 350);
  });
}

export class WebSpeechVoiceAdapter implements IVoiceAdapter {
  private recognition: SpeechRecognitionInstance | null = null;
  private latestTranscript = "";

  private getRecognitionCtor(): SpeechCtor | null {
    if (typeof window === "undefined") return null;
    const w = window as unknown as {
      SpeechRecognition?: SpeechCtor;
      webkitSpeechRecognition?: SpeechCtor;
    };
    return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
  }

  isSupported(): boolean {
    return this.getRecognitionCtor() !== null;
  }

  async startListening(opts: {
    locale: VoiceLocale;
    onChunk: (chunk: TranscriptChunk) => void;
    onError: (err: VoiceError) => void;
    onEnd?: (finalTranscript: string) => void;
  }): Promise<void> {
    const Ctor = this.getRecognitionCtor();
    if (!Ctor) {
      opts.onError({
        code: "VOICE_NOT_SUPPORTED",
        message: "Voice recognition is not supported in this browser.",
      });
      return;
    }
    this.cancelSpeech();
    this.latestTranscript = "";
    const rec = new Ctor();
    rec.lang = opts.locale;
    rec.continuous = false;
    rec.interimResults = true;

    rec.onresult = (ev) => {
      let full = "";
      let isFinal = false;
      for (let i = 0; i < ev.results.length; i++) {
        const res = ev.results[i];
        full += res[0].transcript;
        if (res.isFinal) isFinal = true;
      }
      this.latestTranscript = full.trim();
      opts.onChunk({ text: this.latestTranscript, isFinal });
    };

    rec.onerror = (ev) => {
      if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
        opts.onError({
          code: "MIC_PERMISSION_DENIED",
          message: "Microphone permission was denied. You can continue typing below.",
        });
      } else {
        opts.onError({
          code: "RECOGNITION_ERROR",
          message: `Voice capture issue (${ev.error ?? "unknown"}).`,
        });
      }
    };

    rec.onend = () => {
      if (this.recognition === rec) {
        this.recognition = null;
      }
      opts.onEnd?.(this.latestTranscript);
    };

    this.recognition = rec;
    try {
      rec.start();
    } catch {
      opts.onError({
        code: "RECOGNITION_ERROR",
        message: "Could not start microphone.",
      });
    }
  }

  async stopListening(): Promise<string> {
    const rec = this.recognition;
    this.recognition = null;
    if (rec) {
      try {
        rec.stop();
      } catch {
        // already stopped
      }
    }
    return this.latestTranscript;
  }

  async speak(
    text: string,
    opts: { locale: VoiceLocale; rate?: number }
  ): Promise<void> {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    const clean = formatForSpeech(text);
    if (!clean) return;

    this.cancelSpeech();
    const voices = await getAvailableVoices();
    const selectedVoice = pickIndianFemaleVoice(voices, opts.locale);

    await new Promise<void>((resolve) => {
      const utter = new SpeechSynthesisUtterance(clean);
      if (selectedVoice) {
        utter.voice = selectedVoice;
        utter.lang = selectedVoice.lang;
      } else {
        utter.lang = opts.locale;
      }
      utter.rate = opts.rate ?? 1.0;
      utter.pitch = 1.0;
      utter.onend = () => resolve();
      utter.onerror = () => resolve();
      window.speechSynthesis.speak(utter);
    });
  }

  cancelSpeech(): void {
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }
}
