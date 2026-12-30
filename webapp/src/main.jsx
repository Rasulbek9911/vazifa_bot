import React from "react";
import ReactDOM from "react-dom/client";
import { createBrowserRouter, RouterProvider, Navigate } from "react-router-dom";
import { ToastContainer } from "react-toastify";
import "react-toastify/dist/ReactToastify.css";
import "./index.css";
import VazifaTest from "./pages/VazifaTest.jsx";
import VazifaProfile from "./pages/VazifaProfile.jsx";

const router = createBrowserRouter([
  { path: "/vazifa-test", element: <VazifaTest /> },
  { path: "/vazifa-profile", element: <VazifaProfile /> },
  { path: "*", element: <Navigate to="/vazifa-test" replace /> },
]);

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <RouterProvider router={router} />
    <ToastContainer position="top-center" autoClose={2500} />
  </React.StrictMode>
);
