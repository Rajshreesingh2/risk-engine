import React from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Route, Routes, Navigate } from "react-router-dom";
import "./styles.css";
import { LiveProvider } from "./api/live";
import { SessionProvider } from "./api/session";
import { Shell } from "./components/Shell";
import Overview from "./pages/Overview";
import LiveMarket from "./pages/LiveMarket";
import RiskAnalytics from "./pages/RiskAnalytics";
import PricingEngine from "./pages/PricingEngine";
import Performance from "./pages/Performance";
import MarketFeed from "./pages/MarketFeed";
import SystemHealth from "./pages/SystemHealth";
import Configuration from "./pages/Configuration";

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <SessionProvider><LiveProvider>
      <HashRouter>
        <Routes>
          <Route element={<Shell />}>
            <Route index element={<Overview />} />
            <Route path="market" element={<LiveMarket />} />
            <Route path="risk" element={<RiskAnalytics />} />
            <Route path="pricing" element={<PricingEngine />} />
            <Route path="performance" element={<Performance />} />
            <Route path="feed" element={<MarketFeed />} />
            <Route path="system" element={<SystemHealth />} />
            <Route path="configuration" element={<Configuration />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </HashRouter>
    </LiveProvider></SessionProvider>
  </React.StrictMode>,
);
