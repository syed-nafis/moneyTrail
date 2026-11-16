"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { track } from "./log";

/**
 * Browser speech recognition (bn-BD) for prototyping. Production swaps this for
 * server-side STT (see design doc) behind the same hook shape.
 */
export function useSpeech(onFinal: (text: string) => void) {
  const [supported, setSupported] = useState(true);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [finalText, setFinalText] = useState("");
  const [level, setLevel] = useState(0);
  const rec = useRef<any>(null);
  const audio = useRef<{ ctx: AudioContext; stream: MediaStream; raf: number } | null>(null);
  const finalRef = useRef("");
  const startedAt = useRef(0);

  useEffect(() => {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) { setSupported(false); track("speech.unsupported"); return; }
    const r = new SR();
    r.lang = "bn-BD";
    r.interimResults = true;
    r.continuous = true;
    r.onresult = (e: any) => {
      let fin = "", mid = "";
      for (let i = 0; i < e.results.length; i++) {
        const t = e.results[i][0].transcript;
        if (e.results[i].isFinal) fin += t; else mid += t;
      }
      finalRef.current = fin;
      setFinalText(fin);
      setInterim(mid);
    };
    r.onend = () => {
      setListening(false);
      stopMeter();
      const text = (finalRef.current + " ").trim();
      track("speech.end", { chars: text.length, ms: Math.round(performance.now() - startedAt.current), empty: !text });
      if (text) onFinal(text);
      finalRef.current = "";
      setFinalText("");
      setInterim("");
    };
    r.onerror = (e: any) => { track("speech.error", { error: e?.error, message: e?.message }); setListening(false); stopMeter(); };
    rec.current = r;
    return () => { try { r.abort(); } catch {} stopMeter(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function stopMeter() {
    if (!audio.current) return;
    cancelAnimationFrame(audio.current.raf);
    audio.current.stream.getTracks().forEach((t) => t.stop());
    audio.current.ctx.close().catch(() => {});
    audio.current = null;
    setLevel(0);
  }

  async function startMeter() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const ctx = new AudioContext();
      const an = ctx.createAnalyser();
      an.fftSize = 512;
      ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Uint8Array(an.fftSize);
      const tick = () => {
        an.getByteTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) sum += ((v - 128) / 128) ** 2;
        setLevel(Math.min(1, Math.sqrt(sum / buf.length) * 4));
        if (audio.current) audio.current.raf = requestAnimationFrame(tick);
      };
      audio.current = { ctx, stream, raf: requestAnimationFrame(tick) };
    } catch (e) {
      /* meter is decoration; recognition still works */
      track("speech.meter_error", { message: (e as Error).message });
    }
  }

  const toggle = useCallback(() => {
    if (!rec.current) return;
    if (listening) { track("speech.stop"); rec.current.stop(); return; }
    finalRef.current = "";
    startedAt.current = performance.now();
    track("speech.start", { lang: "bn-BD" });
    rec.current.start();
    setListening(true);
    startMeter();
  }, [listening]);

  return { supported, listening, interim, finalText, level, toggle };
}
