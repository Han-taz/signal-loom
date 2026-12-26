import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: "standalone",
  // Old routes. Query strings such as `?stock=AAPL` carry over.
  async redirects() {
    return [
      { source: "/studio", destination: "/strategies/new", permanent: false },
      { source: "/gurus", destination: "/discover?tab=people", permanent: false },
    ];
  },
};

export default nextConfig;
