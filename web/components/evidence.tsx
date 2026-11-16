"use client";
import { api } from "@/lib/api";
import { useOrg } from "./org";

/** The original voice clip or receipt photo behind a draft or journal entry. */
export function Evidence({ sourceId, kind, compact = false }: { sourceId: string; kind: string; compact?: boolean }) {
  const { org } = useOrg();
  if (!org) return null;
  const url = api.sourceFile(org.id, sourceId);
  if (kind === "image") {
    return (
      <a href={url} target="_blank" rel="noreferrer" className="evidence-image" aria-label="Open the original photo">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={url} alt="Original receipt" style={{ maxHeight: compact ? 120 : 320 }} />
      </a>
    );
  }
  return <audio className="evidence-audio" controls preload="none" src={url} aria-label="Original voice clip" />;
}
