import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import ProtectedRoute from "./components/ProtectedRoute";
import { Spinner } from "./components/ui";
import Login from "./pages/Login";

const Automation = lazy(() => import("./pages/Automation"));
const Backtester = lazy(() => import("./pages/Backtester"));
const Chat = lazy(() => import("./pages/Chat"));
const EasyMode = lazy(() => import("./pages/EasyMode"));
const Glossary = lazy(() => import("./pages/Glossary"));
const Journal = lazy(() => import("./pages/Journal"));
const NoobMode = lazy(() => import("./pages/NoobMode"));
const Overview = lazy(() => import("./pages/Overview"));
const Portfolio = lazy(() => import("./pages/Portfolio"));
const Scanner = lazy(() => import("./pages/Scanner"));
const Settings = lazy(() => import("./pages/Settings"));
const SystemStatus = lazy(() => import("./pages/SystemStatus"));
const StockDetail = lazy(() => import("./pages/StockDetail"));
const Trade = lazy(() => import("./pages/Trade"));
const Watchlist = lazy(() => import("./pages/Watchlist"));

export default function App() {
  return (
    <Suspense fallback={<Spinner />}>
      <Routes>
        <Route path="/login" element={<Login />} />
        <Route
          element={
            <ProtectedRoute>
              <Layout />
            </ProtectedRoute>
          }
        >
          <Route path="/" element={<Overview />} />
          <Route path="/easy" element={<EasyMode />} />
          <Route path="/watchlist" element={<Watchlist />} />
          <Route path="/stocks/:symbol" element={<StockDetail />} />
          <Route path="/scanner" element={<Scanner />} />
          <Route path="/trade" element={<Trade />} />
          <Route path="/portfolio" element={<Portfolio />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/backtester" element={<Backtester />} />
          <Route path="/automation" element={<Automation />} />
          <Route path="/noob-mode" element={<NoobMode />} />
          <Route path="/journal" element={<Journal />} />
          <Route path="/glossary" element={<Glossary />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/system-status" element={<SystemStatus />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
