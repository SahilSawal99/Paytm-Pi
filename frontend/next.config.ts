import type { NextConfig } from "next";

import { BACKEND_URL } from "./lib/backend-url";

const nextConfig: NextConfig = {
  // Browser tests build into their own folder, so they never replace your build.
  distDir: process.env.NEXT_DIST_DIR ?? ".next",
  // For the container, only the files that the server needs.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
  poweredByHeader: false,
  // Account IDs stay out of the terminal, as they do in the API's log.
  logging: {
    incomingRequests: { ignore: [/\/accounts\/./, /[?&](account|customer)=/] },
  },
  // The default corner covers the Sign out button.
  devIndicators: { position: "bottom-right" },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // The browser only talks to this site, so the login cookie stays on one origin.
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${BACKEND_URL}/api/:path*` },
    ];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
        ],
      },
    ];
  },
};

export default nextConfig;
