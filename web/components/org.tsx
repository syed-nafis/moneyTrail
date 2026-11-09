"use client";
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, Org } from "@/lib/api";

type Ctx = {
  org: Org | null;
  orgs: Org[];
  setOrg: (id: string) => void;
  pending: number;
  refreshPending: () => void;
  toast: (msg: string) => void;
  error: string | null;
};
const OrgContext = createContext<Ctx | null>(null);

export function useOrg() {
  const c = useContext(OrgContext);
  if (!c) throw new Error("useOrg outside provider");
  return c;
}

const KEY = "hisab.org";

export function OrgProvider({ children }: { children: React.ReactNode }) {
  const [orgs, setOrgs] = useState<Org[]>([]);
  const [org, setOrgState] = useState<Org | null>(null);
  const [pending, setPending] = useState(0);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        let list = await api.orgs();
        if (list.length === 0) {
          await api.demo();
          list = await api.orgs();
        }
        setOrgs(list);
        let saved: string | null = null;
        try { saved = localStorage.getItem(KEY); } catch {}
        setOrgState(list.find((o) => o.id === saved) || list[0]);
      } catch (e) {
        setError("Can't reach the Hisab server. Start the backend on port 8000, then reload.");
      }
    })();
  }, []);

  const refreshPending = useCallback(() => {
    if (!org) return;
    api.drafts(org.id).then((d) => setPending(d.length)).catch(() => {});
  }, [org]);

  useEffect(() => { refreshPending(); }, [refreshPending]);

  const setOrg = (id: string) => {
    const o = orgs.find((x) => x.id === id);
    if (!o) return;
    setOrgState(o);
    try { localStorage.setItem(KEY, id); } catch {}
  };

  const toast = useCallback((msg: string) => {
    setToastMsg(msg);
    window.setTimeout(() => setToastMsg(null), 2400);
  }, []);

  return (
    <OrgContext.Provider value={{ org, orgs, setOrg, pending, refreshPending, toast, error }}>
      {children}
      {toastMsg && <div className="toast" role="status">{toastMsg}</div>}
    </OrgContext.Provider>
  );
}
