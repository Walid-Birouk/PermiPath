import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  devIndicators: false,
  // Dev server on a LAN IP (http://192.168.x.x:3000 etc.): Next.js 16 blocks
  // cross-origin requests to /_next/* dev assets unless the Origin/Referer
  // hostname matches an entry here, which would 403 the hydration chunks and
  // leave navbar/starter buttons unclickable on phones. Entries match the
  // hostname only (no scheme/port); `*` stands for exactly one label.
  allowedDevOrigins: ["192.168.*.*", "10.*.*.*", "172.16.*.*"],
  cacheComponents: true,
  partialPrefetching: true,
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
