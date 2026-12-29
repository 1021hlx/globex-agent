import React from "react";
import ReactDOM from "react-dom/client";
import AccountGateway from "./components/AccountGateway";
import "./styles.css";
import "./freshTheme.css";
import "./components/freshCommerce.css";
import "./components/freshWorkspace.css";
import "./components/freshModel.css";
import "./mobileApp.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AccountGateway />
  </React.StrictMode>,
);
