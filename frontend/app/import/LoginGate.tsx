"use client";

import { useState } from "react";
import Link from "next/link";
import { LogIn } from "lucide-react";

/**
 * Shows a login hint instead of the import on public sites without a login.
 * Render it inside `AppShell`: `AuthGuard` has dropped expired sessions by the
 * time it mounts its children, and it never does so on the server.
 */
export default function LoginGate({ children }: { children: React.ReactNode }) {
  const [loggedIn] = useState(() => !!localStorage.getItem("ks_token"));
  if (loggedIn) return <>{children}</>;

  return (
    <div className="bg-white dark:bg-zinc-900 rounded-2xl p-6 border border-zinc-200 dark:border-zinc-800 text-center">
      <p className="text-sm text-zinc-500 dark:text-zinc-400 mb-4">
        Zum Importieren von Rezepten musst du angemeldet sein.
      </p>
      <Link
        href="/login"
        className="inline-flex items-center gap-2 bg-amber-500 hover:bg-amber-600 text-white px-4 py-3 rounded-xl text-sm font-medium transition"
      >
        <LogIn size={16} /> Anmelden
      </Link>
    </div>
  );
}
