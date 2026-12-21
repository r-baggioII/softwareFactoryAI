import type { NextConfig } from "next";

// The portal renders in the browser: sign-in (Keycloak, PKCE) and every API call happen
// there, with the user's token (ADR 21).
const nextConfig: NextConfig = {
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
