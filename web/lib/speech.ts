"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { track } from "./log";

export type Clip = { blob: Blob; ms: number };

/**
 * Voice input. Records the clip (MediaRecorder) so the server can store and transcribe it.
 *
 * `liveText`: also run the browser's own speech recognition (bn-BD) for on-screen text and as a
 * fallback transcript. Turn it on only when the server has no speech-to-text provider: on some
 * phones the recogniser and the recorder cannot share the microphone.
 *
 * onDone(clip, browserText): clip is null only if recording failed; browserText is "" without liveText.
 */
export function useVoice(onDone: (clip: Clip | null, browserText: string) => void, liveText: boolean) {
  const [supported, setSupported] = useState(true);
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [finalText, setFinalText] = useState("");
  const [level, setLevel] = useState(0);
  const rec = useRef<any>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const audio = useRef<{ ctx: AudioContext; stream: MediaStream; raf: number } | null>(null);
  const finalRef = useRef("");
  const startedAt = useRef(0);
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    const canRecord = typeof MediaRecorder !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
    if (!canRecord) { setSupported(false); track("voice.unsupported"); }
    return () => { try { rec.current?.abort(); } catch {} try { recorder.current?.stop(); } catch {} stopMeter(); };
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

  function startRecognition() {
    const SR = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SR) return;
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
    r.onerror = (e: any) => track("voice.recognition_error", { error: e?.error, message: e?.message });
    rec.current = r;
    try { r.start(); } catch {}
  }

  const start = useCallback(async () => {
    finalRef.current = "";
    setFinalText("");
    setInterim("");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      track("voice.mic_error", { message: (e as Error).message });
      done.current(null, "");
      return;
    }
    startedAt.current = performance.now();
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => MediaRecorder.isTypeSupported(m));
    const mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    const chunks: Blob[] = [];
    mr.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    mr.onstop = () => {
      const ms = Math.round(performance.now() - startedAt.current);
      const blob = new Blob(chunks, { type: (mr.mimeType || mime || "audio/webm").split(";")[0] });
      stopMeter();
      setListening(false);
      // Give the recogniser a moment to deliver its last words.
      window.setTimeout(() => {
        const text = finalRef.current.trim();
        track("voice.end", { ms, bytes: blob.size, mime: blob.type, browser_chars: text.length });
        done.current(blob.size ? { blob, ms } : null, text);
        setFinalText("");
        setInterim("");
      }, rec.current ? 600 : 0);
    };
    recorder.current = mr;
    mr.start();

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

    rec.current = null;
    if (liveText) startRecognition();
    setListening(true);
    track("voice.start", { mime: mr.mimeType, live_text: liveText });
  }, [liveText]);

  const stop = useCallback(() => {
    track("voice.stop");
    try { rec.current?.stop(); } catch {}
    try { recorder.current?.stop(); } catch { stopMeter(); setListening(false); }
  }, []);

  const toggle = useCallback(() => { if (listening) stop(); else start(); }, [listening, start, stop]);

  return { supported, listening, interim, finalText, level, toggle };
}
