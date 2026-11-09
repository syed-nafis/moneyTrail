import type { Metadata, Viewport } from "next";
import "./globals.css";
import { OrgProvider } from "@/components/org";
import { Shell } from "@/components/shell";

export const metadata: Metadata = {
  title: "Hisab",
  description: "বলুন কী হয়েছে, হিসাব হয়ে যাবে। Voice-first bookkeeping for Bangladeshi businesses.",
};
export const viewport: Viewport = { themeColor: [{ media: "(prefers-color-scheme: dark)", color: "#000" }, { color: "#f5f5f7" }] };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="bn">
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+Bengali:wght@400;500;600;700&display=swap" rel="stylesheet" />
      </head>
      <body>
        <OrgProvider>
          <Shell>{children}</Shell>
        </OrgProvider>
      </body>
    </html>
  );
}
