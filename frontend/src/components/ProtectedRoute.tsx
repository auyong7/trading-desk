import { ReactNode, useEffect } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { refreshSession } from "../api/client";
import { Spinner } from "./ui";
import { useAuth } from "../stores/auth";
import { useWatchlists } from "../stores/watchlist";

export default function ProtectedRoute({ children }: { children: ReactNode }) {
  const token = useAuth((s) => s.token);
  const email = useAuth((s) => s.email);
  const restoring = !token && email !== null;
  const location = useLocation();

  useEffect(() => {
    if (token) {
      useWatchlists.getState().load();
      useAuth.getState().loadProfile();
    }
  }, [token]);

  // The access token is in memory only, so a page load starts without one.
  useEffect(() => {
    if (!restoring) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const attempt = async () => {
      const result = await refreshSession();
      if (stopped) return;
      if (result === "denied") useAuth.getState().logout();
      if (result === "unavailable") timer = setTimeout(attempt, 3000);  // e.g. during a deploy
    };
    void attempt();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [restoring]);

  if (restoring) return <Spinner />;
  if (!token) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }
  return <>{children}</>;
}
