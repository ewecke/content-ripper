import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    // Forward API routes to FastAPI while the React development server runs separately.
    proxy: {
      "/runs": "http://127.0.0.1:8000",
      "/oauth": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
});
