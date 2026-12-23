import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { applyLanguage, applyTheme, useUi } from "./stores/ui";
import "./index.css";

// Apply the persisted theme/language before first paint. This must stay a
// module-side effect (not an inline <script> in index.html) — the production
// CSP only allows script-src 'self'.
applyTheme(useUi.getState().theme);
applyLanguage(useUi.getState().language);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>,
);
